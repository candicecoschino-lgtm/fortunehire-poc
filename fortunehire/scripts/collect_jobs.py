"""Bounded, first-party career-site pilot. Python standard library only."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import gzip
import io
import hashlib
import http.client
import html
from html.parser import HTMLParser
import json
from pathlib import Path
from threading import Lock
import re
import subprocess
import time
from datetime import datetime, timezone
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
import uuid
import zlib
from employer_adapters import extract as extract_employer_page, Document, ups_opening_pay
from employer_sources import AmazonPostingMoved, amazon_moved_posting, public_search, public_fetch, ups_requisition
from zoneinfo import ZoneInfo
from crawler_rules import CrawlerRules
from collection_health import VERIFIED_HEALTH, reconcile_totals, source_health, source_status
from function_context import extract_function_context
import requested_ats_feeds as ats
import verified_career_portals as portals
import stripe_public as stripe
import deel_public as deel
from refresh_progress import SourceProgress, emit as emit_progress, request_event
from public_listing_feeds import (
    FEEDS as PUBLIC_LISTING_FEEDS, has_application, role_id as public_listing_role_id,
    spectrum_posting_date,
)

EVIDENCE_ONLY_HOSTS = PUBLIC_LISTING_FEEDS.keys() | ats.HOSTS | portals.HOSTS | {stripe.HOST, deel.HOST}

ROOT = Path(__file__).resolve().parents[1]
REGISTRY=json.loads((ROOT/'public/data/job-sources.json').read_text(encoding='utf-8'))
SOURCES={key:(value['host'],value['sector']) for key,value in REGISTRY['sources'].items()}
UA = 'FortuneHirePilot/0.1 (+https://fortunehire.netlify.app/)'
POSTING_MAX_AGE_DAYS = 14
VERIFICATION_MAX_AGE_DAYS = 7
STATES = dict(zip(
    'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split(),
    'Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming'.split('|')))


def state_name(value):
    value = str(value or '').strip()
    return STATES.get(value.upper(), value if value in STATES.values() else None)


def safe_url(url, host):
    p = urllib.parse.urlsplit(url)
    if p.scheme != 'https' or p.netloc != host or p.username or p.password:
        raise ValueError('Unexpected source host or protocol')
    return urllib.parse.urlunsplit(('https', host, urllib.parse.quote(p.path,safe='/%:@!$&\'()*+,;=-._~'), '', ''))


def job_url(url, host):
    if host==deel.HOST:
        if not deel.role_id(url): raise ValueError('Not an individual Deel overview URL')
        return url
    if host==stripe.HOST:
        if not stripe.role_id(url): raise ValueError("Not an individual Stripe application URL")
        return url
    if host in portals.HOSTS:
        if not portals.role_id(url,host):raise ValueError("Not an individual employer portal job URL")
        return safe_url(url,host)
    if host in ats.HOSTS:
        if urllib.parse.urlsplit(url).netloc != host or not ats.role(url):
            raise ValueError('Not an individual employer ATS job URL')
        return url.rstrip('/')
    if host in PUBLIC_LISTING_FEEDS:
        if not public_listing_role_id(url, host):
            raise ValueError('Not an individual employer job URL')
        return safe_url(url, host)
    if host=='www.metacareers.com':
        from meta_public import role_id
        if not role_id(url):raise ValueError('Not an individual Meta job URL')
        return url
    if host=='jobs.apple.com':
        from apple_public import role_id
        url=safe_url(url,host)
        if not role_id(url):raise ValueError('Not an individual Apple job URL')
        return url
    if host=='valero.taleo.net':
        parsed=urllib.parse.urlsplit(url);base=safe_url(url,host)
        query=urllib.parse.parse_qs(parsed.query,keep_blank_values=True)
        identifiers=query.get('job',[])
        if parsed.path!='/careersection/2/jobdetail.ftl' or len(identifiers)!=1 or not re.fullmatch(r'[A-Za-z0-9]{5,12}',identifiers[0]):
            raise ValueError('Not an individual Valero job URL')
        return base+'?'+urllib.parse.urlencode({'job':identifiers[0]})
    url = safe_url(url, host)
    if not re.search(r'/jobs?/[^/]+|/search/jobdetails/[^/]+/[0-9a-fA-F-]{36}$|/en-us/job-detail/[^/]+',urllib.parse.urlsplit(url).path.rstrip('/')) or len(url)>2000:
        raise ValueError('Not an individual employer job URL')
    return url


def posting_key(url):
    if urllib.parse.urlsplit(url).hostname==deel.HOST:
        return deel.role_id(url) or ''
    if urllib.parse.urlsplit(url).hostname==stripe.HOST:
        return stripe.role_id(url) or ""
    if urllib.parse.urlsplit(url).hostname == portals.SLALOM:
        return portals.role_id(url, portals.SLALOM) or ""
    if urllib.parse.urlsplit(url).hostname in ats.HOSTS:
        return (ats.role(url) or ('', ''))[1]
    if urllib.parse.urlsplit(url).hostname=='www.metacareers.com':
        from meta_public import role_id
        return role_id(url) or ''
    if urllib.parse.urlsplit(url).hostname=='jobs.apple.com':
        from apple_public import role_id
        return role_id(url) or ''
    if urllib.parse.urlsplit(url).hostname=='valero.taleo.net':
        return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get('job',[''])[0].upper()
    path=urllib.parse.urlsplit(url).path
    if urllib.parse.urlsplit(url).hostname.endswith('.myworkdayjobs.com') and '/job/' in path:
        req=path.rstrip('/').rsplit('_',1)[-1]
        if re.fullmatch(r'(?:JR\d+|R-\d+)-\d+',req,re.I):req=req.rsplit('-',1)[0]
        return req
    if '/search/jobdetails/' in path:return path.rstrip('/').rsplit('/',1)[-1]
    if '/en-us/job-detail/' in path:return path.split('/en-us/job-detail/',1)[1].split('/')[0]
    tail=re.split(r'/jobs?/',urllib.parse.urlsplit(url).path,maxsplit=1)[-1].strip('/').split('/')
    if urllib.parse.urlsplit(url).hostname=='www.jobs-ups.com':
        requisition = ups_requisition(url)
        if requisition:
            return requisition
        encoded=re.fullmatch(r'UPBUPSGLOBAL([0-9A-Fa-f]{32})EXTERNALENUS',tail[0])
        try:return str(uuid.UUID(encoded[1] if encoded else tail[0]))
        except ValueError:pass
    if urllib.parse.urlsplit(url).hostname=='careers.phillips66.com' and len(tail)==2 and tail[-1].isdigit():return tail[-1]
    cisco=re.fullmatch(r'CISCISGLOBAL(\d+)EXTERNAL[A-Z]+',tail[0],re.I)
    if cisco:return cisco[1]
    if re.fullmatch(r'w\d+',tail[0],re.I): return '/'.join(tail)
    if len(tail)>=4 and tail[-1].isdigit() and tail[-2].isdigit(): return tail[-1]
    return re.sub(r'__[a-z]{2}(?:-[a-z]{2})?$','',tail[0],flags=re.I)


def part_time_title(title):
    return re.search(r'\bpart[\s\u2010-\u2015-]+time\b',title,re.I)


def discovery_priority(key):
    # Only a discovery preference; the actual employer date controls eligibility.
    if re.fullmatch(r'[0-9A-Fa-f]{24,}',key): return (0,key)
    if re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',key): return (0,'')
    digits=re.findall(r'\d+',key)
    return (1,int(digits[-1])) if digits else (0,key)


def language_priority(url):
    path=urllib.parse.urlsplit(url).path
    if re.search(r'/(?:us|global)/en/',path): return 4
    if path.startswith(('/en/','/en-us/')): return 3
    if re.match(r'/[a-z]{2}(?:-[a-z]{2})?/',path): return 0
    return 2


class Page(HTMLParser):
    def __init__(self, body):
        super().__init__(convert_charrefs=True)
        self.scripts, self.parts, self.script, self.hidden = [], [], None, 0
        self.canonical=None
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag=='link' and attrs.get('rel','').lower()=='canonical': self.canonical=attrs.get('href')
        if tag == 'script':
            self.script = [] if attrs.get('type', '').lower() == 'application/ld+json' else None
        if tag in ('script', 'style'): self.hidden += 1
        if tag in ('p', 'div', 'li', 'br', 'h1', 'h2', 'h3', 'dt', 'dd'): self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag == 'script' and self.script is not None:
            self.scripts.append(''.join(self.script)); self.script = None
        if tag in ('script', 'style'): self.hidden = max(0, self.hidden - 1)
        if tag in ('p', 'div', 'li', 'h1', 'h2', 'h3', 'dt', 'dd'): self.parts.append('\n')

    def handle_data(self, data):
        if self.script is not None: self.script.append(data)
        if not self.hidden: self.parts.append(data)

    @property
    def text(self):
        return re.sub(r'[ \t\r\f\v]+', ' ', ''.join(self.parts))


def postings(value):
    if isinstance(value, list):
        for item in value: yield from postings(item)
    elif isinstance(value, dict):
        kind = value.get('@type', [])
        if kind == 'JobPosting' or isinstance(kind, list) and 'JobPosting' in kind:
            yield value
        yield from postings(value.get('@graph', []))


def as_list(value):
    return value if isinstance(value, list) else [value] if value else []


def date_only(value):
    try: return datetime.strptime(str(value)[:10], '%Y-%m-%d').date().isoformat()
    except ValueError: return None


def age_days(value, now):
    value = date_only(value)
    if value is None:
        return None
    today = now.astimezone(ZoneInfo('America/New_York')).date()
    return (today-datetime.fromisoformat(value).date()).days


def recent_posting(job, now):
    age = age_days(job.get('postedAt'), now)
    return age is not None and 0 <= age <= POSTING_MAX_AGE_DAYS


def in_search_window(job, now):
    original = job.get('originalPostedAt')
    return recent_posting(job, now) and (not original or recent_posting({'postedAt': original}, now))


def old_verification(job, now):
    age = age_days(job.get('reviewedAt'), now)
    return job['status'] == 'reviewed' and age is not None and age > VERIFICATION_MAX_AGE_DAYS


def expired_posting(job, now):
    return any(age is not None and age > POSTING_MAX_AGE_DAYS
               for age in (age_days(job.get('postedAt'), now), age_days(job.get('originalPostedAt'), now)))


def active_tracked(job, now):
    age = age_days(job.get('reviewedAt'), now)
    deadline = age_days(job.get('closesAt'), now)
    return (job['status'] == 'reviewed' and not job.get('postingUnavailable')
            and age is not None and 0 <= age <= VERIFICATION_MAX_AGE_DAYS
            and in_search_window(job, now) and (deadline is None or deadline <= 0))


MONEY = r'\$\s*\d[\d,]*(?:\.\d{1,2})?'
PAY_UNIT = r'(?:\s*(?:/\s*(?:hr|hour|yr|year)|per\s+(?:hour|year))\.?)?'
PAY_RANGE = re.compile('('+MONEY+')'+PAY_UNIT+r'\s*(?:[-\u2013\u2014]|to)\s*('+MONEY+')'+PAY_UNIT, re.I)


def extract_published_pay(description, locations, company, nationwide=False):
    """Preserve published ranges even when period/scope cannot support filtering."""
    states = sorted({loc['state'] for loc in locations})
    lines = [re.sub(r'\s+',' ',line).strip() for line in description.splitlines() if line.strip()]
    flat = ' '.join(lines)
    if company=='fannie-mae':
        bands=[]
        for line in lines:
            match=re.search(r'\b(?:Target\s+)?Pay Range:\s*\$([\d,]+(?:\.\d{1,2})?)\s*[-\u2013\u2014]\s*\$?([\d,]+(?:\.\d{1,2})?)\s+(?:a|per)\s+year\b',line,re.I)
            if match:
                low,high=float(match[1].replace(',','')),float(match[2].replace(',',''))
                if 0<low<=high:bands.append((low,high,match[0]))
        if bands:
            published={'text':' | '.join(dict.fromkeys(b[2] for b in bands))[:1000],'scopeStates':states,'note':'Employer-published annual hiring-pay range for the listed office; incentives may be separate.'}
            unique={(low,high) for low,high,label in bands}
            if len(unique)==1 and len(states)==1:
                low,high=next(iter(unique));return {'min':low,'max':high,'period':'year','currency':'USD','scopeStates':states},published
            return None,published
    if company=='amazon' and re.search(r'The base salary range for this position is listed below',flat,re.I):
        records=[]
        for line in lines:
            match=re.fullmatch(r'USA,\s*([A-Z]{2}),\s*(.+?)\s*[-\u2013]\s*([\d,]+(?:\.\d{1,2})?)\s*[-\u2013]\s*([\d,]+(?:\.\d{1,2})?)\s+USD\s+(hourly|annually)',line,re.I)
            if not match:continue
            low,high=float(match[3].replace(',','')),float(match[4].replace(',',''))
            if 0<low<=high:records.append((match,line,low,high))
        if records:
            published={'text':' | '.join(line for match,line,low,high in records)[:1000],'scopeStates':sorted({state_name(m[1]) for m,line,low,high in records if state_name(m[1])}),'note':'Employer-published base-pay bands for the named locations; other locations may differ.'}
            salary=None
            if len(records)==1:
                match,line,low,high=records[0];scope=state_name(match[1])
                if states==[scope] and any(loc['city'].casefold()==match[2].strip().casefold() for loc in locations):salary={'min':low,'max':high,'period':'hour' if match[5].lower()=='hourly' else 'year','currency':'USD','scopeStates':[scope]}
            return salary,published
    if company=='cardinal-health' and len(states)==1:
        fixed=[(line,re.fullmatch(r'Pay rate:\s*('+MONEY+r')\s+per hour\.?',line,re.I)) for line in lines]
        fixed=[(line,match) for line,match in fixed if match]
        rates={float(re.sub(r'[$,\s]','',match[1])) for line,match in fixed}
        if len(rates)==1:
            value=next(iter(rates))
            return {'min':value,'max':value,'period':'hour','currency':'USD','scopeStates':states},{'text':fixed[0][0],'scopeStates':states,'note':'Employer-published fixed hourly rate for the listed state.'}
    if company == 'citigroup':
        primary = re.search(r'Primary Location\s*:\s*([^\n]+)',description,re.I)
        primary_states = [s for s in sorted(STATES.values(),key=len,reverse=True) if primary and re.search(r'\b'+re.escape(s)+r'\b',primary[1],re.I)]
        scoped = [s for s in primary_states if s in states]
        if not scoped and primary:
            scoped=sorted({loc['state'] for loc in locations if re.search(r'\b'+re.escape(loc['city'])+r'\b',primary[1],re.I)})
        bands = re.findall(r'Primary Location Full Time Salary Range\s*:\s*('+MONEY+r'\s*[-\u2013\u2014]\s*'+MONEY+')',flat,re.I)
        bands = list(dict.fromkeys(bands))
        if bands and len(scoped)==1:
            # This label does not explicitly state the period. Display verbatim;
            # do not invent an hourly/annual value for the numerical pay filter.
            return None, {'text':'Primary-location salary range: '+'; '.join(bands),'scopeStates':scoped,'note':'Employer range for '+scoped[0]+'. Other locations may differ. Pay period is not specified in this label.'}
    evidence = []
    for i,line in enumerate(lines):
        employer_label=(company=='verizon' and re.match(r'^The annual salary range for the location',line,re.I) or company=='humana' and not re.search(r'Pay Per Visit/Unit Rate',description,re.I) and re.match(r'^The compensation range below reflects a good faith estimate of starting base pay',line,re.I) or company=='costco' and re.match(r'^Salary Range:\s*\$',line,re.I))
        if employer_label or re.search(r'\b(?:summary pay range|(?:annual|hourly) pay for this role|(?:salary|pay)(?: range)? for (?:this|the) (?:role|position))\b',line,re.I) or company=='centene' and re.match(r'^Pay Range:\s*\$',line,re.I) or company in ('bank-of-america','cardinal-health') and re.match(r'^(?:Anticipated\s+)?Pay range\b',line,re.I):
            context = line
            if not PAY_RANGE.search(context) and i+1<len(lines): context += ' '+lines[i+1]
            if PAY_RANGE.search(context): evidence.append(context)
    evidence = list(dict.fromkeys(evidence))
    if not evidence:
        # Keep published bands visible even when period or geography cannot
        # safely drive a numeric filter. Never turn target cash into base pay.
        displayed=[]
        for i,line in enumerate(lines):
            if not re.search(r'\b(?:pay|salary|compensation|earn)\b',line,re.I): continue
            context=line
            if not re.search(r'\$\s*\d|\d[\d,]*(?:\.\d+)?\s+USD\b',context) and i+1<len(lines): context+=' '+lines[i+1]
            if re.search(r'\$\s*\d|\d[\d,]*(?:\.\d+)?\s+USD\b',context):
                if len(context)>800:
                    for money in re.finditer(r'\$\s*\d[\d,.]*|\d[\d,]*(?:\.\d+)?\s+USD\b',context):
                        prefix=context[max(0,money.start()-140):money.start()]
                        anchors=list(re.finditer(r'\b(?:pay|salary|compensation|earn)\b',prefix,re.I))
                        if anchors:
                            start=max(0,money.start()-140)+anchors[-1].start()
                            displayed.append(context[start:money.start()+400]);break
                else:displayed.append(context)
        if displayed:
            return None,{'text':' | '.join(dict.fromkeys(displayed))[:1000],'scopeStates':states,'note':'Employer-published pay text. Period, pay components, or location-specific bands require confirmation; this text is not used for numeric pay filtering.'}
        return None,None
    records=[]
    for text in evidence:
        hourly=bool(re.search(r'\b(?:hourly|per hour|an hour)\b|/\s*(?:hr|hour)\b',text,re.I))
        annual=bool(re.search(r'\b(?:annual|annually|per year|per annum|a year)\b|/\s*(?:yr|year)\b',text,re.I))
        period='hour' if hourly and not annual else 'year' if annual and not hourly else None
        for match in PAY_RANGE.finditer(text):
            low, high = [float(re.sub(r'[$,\s]','',v)) for v in match.groups()]
            if not 0<low<=high: continue
            suffix = ' / hour' if period=='hour' else ' / year' if period=='year' else ''
            if re.search(r'/\s*(?:hr|hour|yr|year)\b|per\s+(?:hour|year)',match[0],re.I): suffix=''
            anchors=list(re.finditer(r'\b(?:Salary Range|Summary pay range|(?:annual|hourly) pay for this role|(?:salary|pay)(?: range)? for (?:this|the) (?:role|position))\b',text[:match.start()],re.I))
            start=anchors[-1].start() if anchors else match.start()
            label = text[start:match.start()].strip()[-100:]
            records.append((low,high,period,(label+' '+match[0]+suffix).strip()))
    if not records: return None,None
    unique = {(low,high,period) for low,high,period,text in records}
    published={'text':' | '.join(dict.fromkeys(r[3] for r in records))[:1000],'scopeStates':states,'note':'Employer-published range for listed locations; pay may vary by level or location.'}
    salary=None
    if len(unique)==1:
        low,high,period=next(iter(unique))
        # Explicit state-specific qualifiers need manual scope review. A generic
        # role-wide statement can be scoped conservatively to listed states.
        mentioned={s for s in STATES.values() if any(re.search(r'\b'+re.escape(s)+r'\b',t,re.I) for t in evidence)}
        if period and states and (not mentioned or mentioned.issubset(set(states))):
            scope=sorted(mentioned) if mentioned else [] if nationwide else states
            salary={'min':low,'max':high,'period':period,'currency':'USD','scopeStates':scope}
            published['scopeStates']=scope
            if nationwide and not mentioned: published['note']='Employer-published range for this U.S. remote role; actual pay may vary by location.'
    if any(r[2] is None for r in records): published['note']+=' Pay period is not specified for every range.'
    return salary,published


def cencora_posting_date(body, requisition):
    from qualification_inputs import matching_phenom_job
    detail = matching_phenom_job(body, requisition)
    value = detail.get('postedDate') if detail else None
    if not isinstance(value, str):
        return None
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        return date_only(value)
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return timestamp.astimezone(ZoneInfo('America/New_York')).date().isoformat() if timestamp.tzinfo else None


def normalize_posting(body, url, company, now, *, include_source=False):
    """Only explicit evidence populates filters; uncertainty is preserved."""
    host, sector = SOURCES[company]
    url = job_url(url, host)
    requested_url=url
    if host in ats.HOSTS and ats.role(url)[0] != company:
        raise ValueError('Unexpected employer ATS tenant')
    page = Page(body)
    if company=='amazon':page.scripts=[]
    candidates = []
    for script in page.scripts:
        try: candidates.extend(postings(json.loads(script)))
        except (ValueError, TypeError):
            # The reviewed BofA publisher emits literal control characters
            # inside JSON strings. This accepts those strings without edits.
            if company=='bank-of-america':
                try:candidates.extend(postings(json.loads(script,strict=False)))
                except (ValueError,TypeError):pass
    if not candidates:
        adapted=extract_employer_page(company,body,url)
        if adapted:candidates.append(adapted)
    matched=[]
    for candidate in candidates:
        try:
            candidate_url=candidate.get('url') or page.canonical
            if not candidate_url and host.endswith('.myworkdayjobs.com'):
                identifier=candidate.get('identifier',{})
                identifier=str(identifier.get('value','') if isinstance(identifier,dict) else identifier)
                if identifier and re.search(r'_'+re.escape(identifier)+r'(?:-\d+)?/?$',urllib.parse.urlsplit(url).path,re.I):
                    candidate={**candidate,'url':url,'_adapter':'workday-public-jobposting'};candidate_url=url
            if posting_key(job_url(str(candidate_url or '').rstrip('/'),host))==posting_key(url): matched.append(candidate)
        except ValueError: pass
    if len(matched) != 1: raise ValueError('Missing or ambiguous matching JobPosting data; '+str(len(candidates))+' structured candidates found')
    source = matched[0]
    if company=='deel':
        source=deel.enrich(source,body,url,page.canonical)
        if source is None: return None
    if company=='meta':
        from meta_public import enrich
        source=enrich(source,body,url)
    if company=='home-depot':
        from home_depot_public import enrich
        source=enrich(source,body,url)
    url=job_url((source.get('url') or page.canonical).rstrip('/'),host)
    if not isinstance(source.get('title'),str): raise ValueError('Invalid posting title')
    title = html.unescape(source['title']).strip()
    req = source.get('identifier') or {}
    req = str((req.get('value') or '') if isinstance(req, dict) else (req or '')).strip()
    identifier_type=source.get('_identifierType','requisition')
    if host=='jobs.uber.com' and req!=posting_key(url):
        raise ValueError('Uber requisition does not match the individual posting URL')
    employer_identifier=req
    if company=='home-depot':
        # Some store openings reuse an ATS requisition across distinct locations.
        # Their reviewed public posting IDs are unique per individual page.
        req=posting_key(url);identifier_type='posting-id'
        if not req.isdigit():raise ValueError('Missing Home Depot public posting ID')
    if company=='cardinal-health':
        # Cardinal repeats its tenant identifier across different postings.
        # The reviewed canonical job URL provides the distinct public ID.
        req=posting_key(url);identifier_type='posting-id'
    if not req and company in ('pepsico','costco') and posting_key(url).isdigit():
        req=posting_key(url);identifier_type='posting-id'
    if not req and company=='ups' and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',posting_key(url)):
        req=posting_key(url);identifier_type='posting-id'
    if not title or not req: raise ValueError('Missing title or requisition')
    description = Page(html.unescape(str(source.get('description', '')))).text
    if company=='home-depot' or source.get('_adapter') in ('meta-public-jobposting-and-matched-details','verizon-public-page-data','oracle-public-requisition-details','valero-public-taleo-display-data','amazon-public-search-and-role-page','ups-public-role-and-application','apple-public-location-posting','salesforce-public-role-details','employer-pcsx-page-and-public-details','greenhouse-public-first-published','ashby-public-jobposting','verified-employer-portal','deel-public-overview'):
        # These readers already isolate the individual role. Navigation,
        # suggested jobs and footer labels cannot populate its filters.
        page.parts=[description]
    locations = [];remote_location_states=[];location_evidence=''
    expanded_locations=[]
    for loc in as_list(source.get('jobLocation')):
        if isinstance(loc,dict):
            expanded_locations.extend({**loc,'address':address} for address in as_list(loc.get('address')) if isinstance(address,dict))
    for loc in expanded_locations:
        address = loc.get('address', {}) if isinstance(loc, dict) else {}
        if not isinstance(address,dict): continue
        country = address.get('addressCountry', '')
        if isinstance(country, dict): country = country.get('name', '')
        state = state_name(address.get('addressRegion'))
        city = address.get('addressLocality') or ''
        if not isinstance(city,str): continue
        city=city.strip()
        if company=='salesforce' and city.startswith('Washington D.C. - '):city='District of Columbia - '+city.split(' - ',1)[1]
        if company=='salesforce' and not state and str(country).upper() in ('US','USA','UNITED STATES','UNITED STATES OF AMERICA'):
            for named_state in sorted(STATES.values(),key=len,reverse=True):
                prefix=named_state+' - '
                if city.startswith(prefix) and city[len(prefix):].strip():
                    state=named_state;city=city[len(prefix):].strip()
                    location_evidence='Employer JobPosting U.S. location label: '+address['addressLocality']
                    if city.casefold()=='remote':remote_location_states.append(state)
                    break
        if not state and host.endswith('.myworkdayjobs.com'):
            explicit=re.fullmatch(r'US\s*-\s*([A-Z]{2})\s*-\s*(.+)',city)
            if explicit and state_name(explicit[1]):state=state_name(explicit[1]);city=explicit[2]
            elif str(country).upper() in ('US','USA','UNITED STATES','UNITED STATES OF AMERICA') and len(expanded_locations)==1:
                geography_url=requested_url if company=='fannie-mae' else url
                location_part=urllib.parse.urlsplit(geography_url).path.split('/job/',1)[-1].split('/')[0]
                explicit=re.fullmatch(r'(.+)-([A-Z]{2})',location_part)
                if explicit and state_name(explicit[2]):
                    state=state_name(explicit[2])
                    location_evidence='Single employer-listed U.S. office; state from employer posting URL: '+geography_url
        if str(country).upper() in ('US', 'USA', 'UNITED STATES', 'UNITED STATES OF AMERICA') and state and city:
            item = {'city': city, 'state': state}
            if item not in locations: locations.append(item)
            if re.fullmatch(r'Remote[-, ]+(?:'+re.escape(address.get('addressRegion',''))+'|'+re.escape(state)+r'|'+next((code for code,name in STATES.items() if name==state),'')+r')',city,re.I):
                if state not in remote_location_states: remote_location_states.append(state)
    eligible = [];country_requirements=[]
    for loc in as_list(source.get('applicantLocationRequirements')):
        if not isinstance(loc, dict): continue
        if loc.get('@type')=='Country':
            country_requirements.append(str(loc.get('name','')).upper());continue
        state = state_name(loc.get('name'))
        if state and state not in eligible: eligible.append(state)
    arrangement, arrangement_evidence = 'unknown', ''
    national_remote=re.search(r'You[\u2019\']ll enjoy the flexibility to (?:work remotely|telecommute)\s*\*?\s*from anywhere within the U\.?S\.?',description,re.I)
    if not national_remote:
        national_remote=re.search(r'\b(?:remote|virtual)\s+(?:role|position|job)\s+open to candidates (?:located |residing )?anywhere (?:in|within) (?:the )?(?:United States|U\.?S\.?)\b',description,re.I)
    labeled = re.search(r'(?:Remote\s+(?:Job|Type)|Job\s+Type|Workplace\s+Type|Work\s+(?:Arrangement|Location|Type)|Location\s+Type|Role\s+Type)\s*:?\s*(Hybrid|On[- ]?site|Remote)\b', description+'\n'+page.text, re.I)
    if labeled:
        arrangement = {'hybrid':'hybrid','onsite':'on-site','remote':'remote'}[re.sub(r'[- ]','',labeled[1].lower())]
        arrangement_evidence = labeled[0]
    elif company not in ('fannie-mae','salesforce') and str(source.get('jobLocationType','')).upper() in ('TELECOMMUTE','REMOTE','HYBRID','ON_SITE','ONSITE'):
        kind=str(source['jobLocationType']).upper()
        arrangement = 'remote' if kind in ('TELECOMMUTE','REMOTE') else 'hybrid' if kind=='HYBRID' else 'on-site'
        arrangement_evidence='JobPosting.jobLocationType='+kind
    else:
        onsite = re.search(r'This (?:position|role) is (?:expected to be 100%|a full[- ]time) on[- ]?site|This is a full[- ]time on[- ]?site role|Required Onsite \d days per week|^Onsite,\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday)', description, re.I|re.M)
        if onsite: arrangement, arrangement_evidence = 'on-site', onsite[0]
        hybrid=re.search(r'\bThis (?:is a hybrid (?:position|role)|(?:position|role) is hybrid|(?:position|role) (?:follows|provides) a hybrid work (?:schedule|arrangement))\b|\bHybrid Work Model\s*:|\bHybrid:\s*This role requires associates to be in-office',description,re.I)
        if hybrid: arrangement,arrangement_evidence='hybrid',hybrid[0]
        tag=re.search(r'#LI-(Onsite|Hybrid|Remote)\b',description,re.I)
        if tag:
            arrangement={'onsite':'on-site','hybrid':'hybrid','remote':'remote'}[tag[1].lower()]
            arrangement_evidence=tag[0]
        remote = national_remote
        if remote: arrangement, arrangement_evidence = 'remote', remote[0]
    if company in ats.ROLE_TEXT_BOARDS:
        role_worksite=ats.role_text_worksite(description)
        if role_worksite:
            arrangement,arrangement_evidence=role_worksite
    if arrangement=='unknown' and company=='verizon':
        role=re.search(r"\bIn this (remote|hybrid) role\b|\bIn this (worksite-based) role, you[\u2019']ll work onsite at a defined location",description,re.I)
        if role:
            kind=next(group for group in role.groups() if group)
            arrangement={'remote':'remote','hybrid':'hybrid','worksite-based':'on-site'}[kind.lower()]
            arrangement_evidence=role[0]
    if arrangement=='unknown' and company=='general-motors':
        gm_hybrid=re.search(r'\bHybrid Work Policy\s*[-:]\s*[^\n]{0,160}\bin-office\b[^\n]{0,80}\bremote\b',description,re.I)
        if gm_hybrid: arrangement,arrangement_evidence='hybrid',gm_hybrid[0]
        categorized=re.search(r'\bThis role is categorized as (hybrid|remote|on[- ]?site)\b',description,re.I)
        if categorized:
            arrangement={'hybrid':'hybrid','remote':'remote','onsite':'on-site'}[re.sub(r'[- ]','',categorized[1].lower())];arrangement_evidence=categorized[0]
        onsite=re.search(r'\bThis is an onsite manufacturing engineering role\b|\bOn[- ]?site 5x? days per week\b',description,re.I)
        if onsite and arrangement=='unknown': arrangement,arrangement_evidence='on-site',onsite[0]
    if arrangement=='unknown' and company=='target':
        target_hybrid=re.search(r'\bThis position will operate as a Hybrid/Flex for Your Day work arrangement\b',description,re.I)
        if target_hybrid: arrangement,arrangement_evidence='hybrid',target_hybrid[0]
    if arrangement=='unknown':
        # Role declarations, rather than general company policy, technical
        # skills, recruiting assistants, or remote interviewing language.
        declaration=re.search(r'\b(?:this|the)\s+(?:(?:position|role|job)\s+(?:is|will be|offers|provides|follows)\s+|is\s+(?:an?\s+)?)(?:(?:an?|fully|100%)\s+)?(remote|hybrid|on[- ]?site|virtual)\s+(?:role|position|job|work (?:arrangement|schedule))\b|\b(?:this|the)\s+(?:position|role|job)\s+(?:is|will be)\s+(?:fully\s+|100%\s+)?(remote|hybrid|on[- ]?site|virtual)(?=[.,;\s]*$|[.,;\n])|\b(On[- ]?site) role in\b',description,re.I|re.M)
        if declaration:
            kind=next(group for group in declaration.groups() if group)
            arrangement={'remote':'remote','virtual':'remote','hybrid':'hybrid','onsite':'on-site'}[re.sub(r'[- ]','',kind.lower())]
            arrangement_evidence=declaration[0]
        elif re.search(r'\bThis is a [^.\n]{1,50}-based,\s*hybrid role\b',description,re.I):
            arrangement='hybrid';arrangement_evidence=re.search(r'\bThis is a [^.\n]{1,50}-based,\s*hybrid role\b',description,re.I)[0]
        elif re.search(r'\bThis role requires associates to be in-office [1-4] days per week[^\n]*\bvirtual work\b',description,re.I):
            arrangement='hybrid';arrangement_evidence=re.search(r'\bThis role requires associates to be in-office [1-4] days per week[^\n]*\bvirtual work\b',description,re.I)[0]
        elif national_remote:
            arrangement,arrangement_evidence='remote',national_remote[0]
        else:
            # Comcast publishes Remote as the job's structured location label.
            # It is arrangement evidence, not an eligible-state declaration.
            for loc in as_list(source.get('jobLocation')):
                address=loc.get('address',{}) if isinstance(loc,dict) else {}
                if isinstance(address,dict) and str(address.get('addressCountry','')).strip().lower()=='remote':
                    arrangement,arrangement_evidence='remote','Employer JobPosting jobLocation label: Remote'
                    break
    # An explicit employer title qualifier is arrangement evidence, but does
    # not establish nationwide or state eligibility. Description labels win.
    if arrangement=='unknown':
        qualifier=re.search(r'[\(\[]\s*(?:US[- ]?)?(Remote|Hybrid|On[- ]?site|Work From Home)(?:\s*,[^)\]]+)?\s*[\)\]]|(?:^|\s[-\u2013\u2014]\s)(Remote|Hybrid|On[- ]?site|Work From Home)(?:\s*,[^\n]+)?\s*[-\u2013\u2014]?\s*$',title,re.I)
        if qualifier:
            kind=next(group for group in qualifier.groups() if group)
            arrangement={'remote':'remote','hybrid':'hybrid','onsite':'on-site','workfromhome':'remote'}[re.sub(r'[- ]','',kind.lower())]
            arrangement_evidence='Explicit employer title qualifier: '+qualifier[0].strip()
        elif company=='cvs-health' and re.match(r'^Remote Call Center\b',title,re.I):
            arrangement,arrangement_evidence='remote','Explicit employer role title: Remote Call Center'
    if company=='salesforce':
        model=source.get('_salesforceRemoteType','')
        mapped={'Office - Flexible':'hybrid','Office - Assigned':'on-site','Office - Based':'on-site','Remote - Home Based':'remote','Remote Home-Based':'remote'}.get(model)
        if mapped:
            if arrangement in ('unknown',mapped):arrangement,arrangement_evidence=mapped,'Employer role remoteType='+model
            else:arrangement,arrangement_evidence='unknown','Conflicting employer work setting '+model+' and role declaration: '+arrangement_evidence
    if source.get('_ambiguousWorksite'):
        arrangement = 'unknown'
        arrangement_evidence = 'Employer lists more than one work persona: '+source['_ambiguousWorksite']
    elif source.get('_verifiedWorksiteLabel') and arrangement!='unknown':
        arrangement_evidence = 'Employer work persona: '+source['_verifiedWorksiteLabel']
    ramp_us_remote = source.get('_rampUsRemote') is True
    if ramp_us_remote:
        office_only = re.search(
            r'\b(?:this|the) (?:role|position|job) (?:is|will be) (?:strictly |exclusively )?'
            r'(hybrid|on[- ]?site)(?:[- ]only| only)\b|'
            r'\b(?:this|the) (?:role|position|job) (?:does not offer remote work|cannot be performed remotely)\b',
            description, re.I)
        if office_only:
            ramp_us_remote = False
            arrangement = 'on-site' if office_only[1] and re.sub(r'[- ]', '', office_only[1].lower()) == 'onsite' else 'hybrid' if office_only[1] else arrangement
            if arrangement == 'remote':
                arrangement = 'unknown'
            arrangement_evidence = office_only[0]
        else:
            arrangement, arrangement_evidence = 'remote', 'Ramp explicitly lists Remote (US).'
    if arrangement=='remote' and remote_location_states:
        eligible=sorted(set(eligible+remote_location_states))
    if company in ('microsoft','nvidia') and source.get('_pcsxWorksite') and arrangement!='unknown':arrangement_evidence='Employer role work setting: '+source['_pcsxWorksite']
    # A posted office address is not evidence of remote eligibility.
    unresolved_worksite=arrangement=='unknown' and bool(source.get('_ambiguousWorksite') or source.get('_salesforceRemoteType') or source.get('_pcsxWorksite') or re.search(r'\b(?:This|The) (?:role|position|job)\b[^.\n]{0,140}\b(?:remote or hybrid|hybrid or remote|on[- ]?site or remote|remote or on[- ]?site)\b',description,re.I))
    if arrangement != 'remote': eligible = []
    remote_restriction = ''
    if arrangement == 'remote' and company in ('cresta','ramp','slalom','stripe','supabase','reddit','chainguard','temporal','cribl','clickhouse','grafana-labs','tailscale','ashby','huntress','deel','gitlab','trm-labs','elevenlabs'):
        from location_worksite import explicit_remote_states
        allowed, excluded, remote_restriction = explicit_remote_states(description, STATES)
        if allowed:
            eligible = sorted(set(allowed).intersection(eligible)) if eligible else allowed
        if excluded:
            eligible = sorted(set(eligible).difference(excluded))
    if arrangement == 'remote' and company in ('clickhouse','grafana-labs','tailscale','ashby','huntress','deel','gitlab','trm-labs','elevenlabs'):
        from location_worksite import regional_remote_restriction
        regional = regional_remote_restriction(description)
        if company in ats.ROLE_TEXT_BOARDS:
            regional = ats.role_text_restriction(description) or (
                regional if not ats.work_hours_without_residency(regional) else ''
            )
        if regional:
            remote_restriction = ' '.join(filter(None, (remote_restriction, regional)))
    # Generic internet/home-office requirements do not impose state residency.
    residency_restricted=bool(remote_restriction or source.get('_remoteLocationNote')) or bool(re.search(r'\bwithin\s+\d+\s+miles\b',description,re.I))
    state_words='|'.join(re.escape(s) for s in STATES.values())
    for line in description.splitlines():
        restriction=re.search(r'\b(?:must(?: not)?|required to|need to)\s+(?:currently\s+)?(?:live|reside|be located|be based)\b|\b(?:limited to|restricted to|excluding|except|not available in|not eligible in|may not be performed in)\b',line,re.I)
        named_state=re.search(r'\b(?:'+state_words+r')\b',line,re.I) or re.search(r'\b(?:'+'|'.join(STATES)+r')\b',line)
        if restriction and named_state: residency_restricted=True
    us_allowed=any(value in ('US','USA','UNITED STATES','UNITED STATES OF AMERICA') for value in country_requirements)
    explicit_national=ramp_us_remote or us_allowed and not host.endswith('.myworkdayjobs.com') or bool(national_remote and (not country_requirements or us_allowed))
    remote_scope='states' if eligible else 'nationwide' if arrangement=='remote' and explicit_national and not residency_restricted else 'unknown'
    verified_us_remote = arrangement=='remote' and (ramp_us_remote or source.get('_verifiedUsRemoteLocation') is True or us_allowed and bool(remote_restriction))
    if not locations and not eligible and remote_scope!='nationwide' and not verified_us_remote: return None
    if host in PUBLIC_LISTING_FEEDS and not has_application(body, host, req):
        raise ValueError('Missing matching direct employer application')
    travel, travel_evidence = None, ''
    no_travel = re.search(r'\b(?:Travel\s*(?:Required)?\s*:\s*(?:None|No)(?!\s+more)|No travel (?:is )?required)\b|\bTravel\s*:\s*0\s*%',page.text,re.I)
    yes_travel = re.search(r'\bTravel\s*:\s*(?:Yes\s*,?\s*)?(?:Up to\s*)?([1-9]\d?(?:\.\d+)?|100)\s*%[^\n]{0,50}',page.text,re.I)
    if not yes_travel: yes_travel=re.search(r'\b(?:Willing(?:ness)?|Ability|Required)\s+to\s+travel\s+(?:nationally\s+)?(?:up to\s+)?([1-9]\d?(?:\.\d+)?|100)\s*%[^\n]{0,50}|\b(?:up to\s+)?(?:[1-9]\d?|100)\s*%\s+(?:business\s+)?travel\b|\bthis (?:role|position) (?:may need to|requires? you to|requires? occasional) travel\b',description,re.I)
    if no_travel: travel, travel_evidence = False, no_travel[0]
    elif yes_travel: travel, travel_evidence = True, yes_travel[0]
    if company in ('microsoft','nvidia') and isinstance(source.get('_pcsxTravel'),bool):travel,travel_evidence=source['_pcsxTravel'],'Employer role travel setting: '+source.get('_pcsxTravelLabel','')
    raw_type = ' '.join(str(x) for x in as_list(source.get('employmentType'))).lower().replace('_','-')
    from employment_type import resolve_employment
    employment,employment_evidence=resolve_employment(title,description,raw_type=raw_type)
    if source.get('_employmentTypeEvidence') and employment_evidence.startswith('Employer employmentType'):employment_evidence=source['_employmentTypeEvidence']
    # Pay from descriptions can have location-specific ranges. Do not guess scope.
    salary, salary_evidence = None, ''
    base = source.get('baseSalary') or {}
    if not isinstance(base, dict): base = {}
    value = base.get('value') or {}
    if not isinstance(value, dict): value = {}
    period = {'YEAR':'year','HOUR':'hour'}.get(value.get('unitText')) if isinstance(value, dict) else None
    low, high = value.get('minValue'), value.get('maxValue')
    if base.get('currency') == 'USD' and period and all(isinstance(v,(float,int)) and not isinstance(v,bool) and v>0 for v in [low,high]) and high>=low and len({l['state'] for l in locations})==1:
        salary = {'min':low,'max':high,'period':period,'currency':'USD','scopeStates':[locations[0]['state']]}
        salary_evidence = 'JobPosting.baseSalary; single published state'
    text_salary, published_pay = extract_published_pay(description,locations,company,nationwide=remote_scope=='nationwide' and not ramp_us_remote)
    if salary is None and company=='ups' and len({loc['state'] for loc in locations})==1:
        opening=ups_opening_pay(body,req)
        if opening:
            rate,raw=opening;scope=[locations[0]['state']]
            salary={'min':rate,'max':rate,'period':'hour','currency':'USD','scopeStates':scope}
            salary_evidence='UPS public jobDetail.openingPayRate; matching public posting ID and single U.S. state'
            published_pay={'text':'Employer opening pay rate: '+raw,'scopeStates':scope,'note':'Employer-published starting hourly rate for the listed location.'}
    if salary is None and text_salary:
        salary=text_salary
        salary_evidence='Explicit employer pay text with stated period; scoped to listed or explicitly named states'
    today = now.astimezone(ZoneInfo('America/New_York')).date().isoformat()
    deadline = date_only(source.get('validThrough'))
    if not deadline and company in ('target','cardinal-health','bank-of-america') and source.get('validThrough'):
        try: deadline=datetime.strptime(str(source['validThrough']),'%m/%d/%Y').date().isoformat()
        except ValueError: pass
    deadlines = [deadline] if deadline else []
    for match in re.finditer(r'(?:Applications for this position will be accepted until|Anticipated Posting Close Date\s*:)\s*([A-Za-z]+\.?)\s+(\d{1,2}),?\s+(\d{4})', description+'\n'+page.text, re.I):
        value = match[1].rstrip('.')+' '+match[2]+' '+match[3]
        for fmt in ('%B %d %Y','%b %d %Y'):
            try: deadlines.append(datetime.strptime(value,fmt).date().isoformat()); break
            except ValueError: pass
    deadline = min(deadlines) if deadlines else None
    posted = date_only(source.get('datePosted'))
    if company=='cencora':
        original = cencora_posting_date(body, req)
        if original:
            posted = min(posted, original) if posted else original
    if host=='jobs.spectrum.com':
        visible_date = spectrum_posting_date(body)
        posted = min(posted, visible_date) if posted else visible_date
        source = {**source, '_spectrumVisibleDate': visible_date}
    if not posted and company in ('cardinal-health','bank-of-america'):
        try:posted=datetime.strptime(str(source.get('datePosted','')),'%m/%d/%Y').date().isoformat()
        except ValueError:pass
    deadline_note = ''
    if deadline and posted and deadline<posted:
        deadline_note = 'Employer deadline '+deadline+' predates its posting date '+posted+'; deadline requires confirmation.'
        deadline = None
    key = re.sub(r'[^a-z0-9]+','-',req.lower()).strip('-')
    listed_locations='; '.join(l['city']+', '+l['state'] for l in locations)
    if remote_scope=='nationwide':location_note='Remote within the U.S.'+(' · Employer-listed locations: '+listed_locations if listed_locations else '')
    elif arrangement=='remote' and remote_scope=='unknown':location_note='Remote · Eligible states not verified'+(' · Employer-listed locations: '+listed_locations if listed_locations else '')
    else:location_note=listed_locations or 'Employer specifies eligible states: '+', '.join(eligible)
    if source.get('_remoteLocationNote'):
        location_note += ' · ' + source['_remoteLocationNote']
    if remote_restriction:
        location_note += ' · ' + remote_restriction
    job = {
        'id':company+'-'+key, 'companyId':company, 'requisitionId':req, 'identifierType':identifier_type, 'title':title, 'url':url,
        'arrangement':arrangement, 'locations':locations,
        **({'arrangements':['on-site','hybrid','remote']} if ramp_us_remote and locations else {}),
        **({'arrangementReviewRequired':True} if unresolved_worksite else {}),
        'remoteScope':remote_scope, 'eligibleStates':eligible,
        'locationNote':location_note,
        'employmentType':employment, 'salary':salary,
        'publishedPay':published_pay,
        'functionContext':extract_function_context(description,source),
        'salaryNote':published_pay['note'] if published_pay else 'Structured employer pay for the listed state.' if salary else 'Pay or geographic scope not verified automatically. See employer posting.',
        'travelRequired':travel, 'travelNote':travel_evidence or 'Travel not verified automatically.',
        'postedAt':posted, 'closesAt':deadline,
        'reviewedAt':today, 'status':'closed' if source.get('_employerClosed') or deadline and deadline<today else 'reviewed', 'sector':sector,
        'sourceNote':('Verified against Deel’s official job overview. The application form was not checked.' if company=='deel' else 'Automatically checked against the official individual posting. Missing fields remain unknown; pilot coverage is limited.')+(' Employer requisition reference: '+employer_identifier[:100]+'.' if company=='home-depot' and employer_identifier else '')+(' '+source['_homeDepotWorksite'] if company=='home-depot' and source.get('_homeDepotWorksite') else '')+(' Employer work setting: '+source['_salesforceRemoteType']+'. Location labels containing Remote do not override this setting.' if company=='salesforce' and source.get('_salesforceRemoteType') else '')+(' '+deadline_note if deadline_note else ''),
        'checkedAt':now.isoformat(), 'collectionMethod':source.get('_adapter') or 'official-jobposting-jsonld',
        'sourceHash':hashlib.sha256(json.dumps({'structured':source,'locations':locations,'arrangement':arrangement_evidence,'remoteScope':remote_scope,'travel':travel_evidence,'employmentType':employment,'deadline':deadline,'publishedPay':published_pay},sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
        'evidence':{'arrangement':arrangement_evidence,'travel':travel_evidence,'salary':salary_evidence,'deadline':deadline_note,**({'location':location_evidence} if location_evidence else {}),**({'remoteRestriction':remote_restriction} if remote_restriction else {}),**({'employmentType':employment_evidence} if employment_evidence else {})},
    }
    return (job, source) if include_source else job


def security_challenge(body):
    return bool(re.search(
        r'<title>\s*(?:just a moment|access denied|attention required|security verification)|'
        r'(?:id=["\x27]cf-challenge-running|/cdn-cgi/challenge-platform/)', body, re.I
    ))


class SourceError(RuntimeError): pass


class RestrictedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, host): self.host = host
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.host==deel.HOST:
            raise SourceError('Deel request redirected; destination was not fetched: '+req.full_url)
        apple_policy={('https://jobs.apple.com/robots.txt','https://apple.com/pagenotfound'),('https://apple.com/pagenotfound','https://www.apple.com/pagenotfound')}
        if self.host=='jobs.apple.com' and (req.full_url,newurl) in apple_policy:
            # Exact published robots chain terminates at a corporate HTTP 404.
            # Individual job requests retain source-host restrictions.
            return super().redirect_request(req,fp,code,msg,headers,newurl)
        if self.host=='careers.salesforce.com' and req.full_url=='https://careers.salesforce.com/robots.txt' and newurl=='https://www.salesforce.com/404/':
            # RFC 9309 2.3.1.2: follow the published policy redirect.
            # This exact corporate destination returns HTTP 404; job-page
            # requests retain the strict source-host restriction.
            return super().redirect_request(req,fp,code,msg,headers,newurl)
        target=urllib.parse.urlsplit(newurl)
        tenant=self.host.split('.')[0]
        if self.host.endswith('.myworkdayjobs.com') and target.scheme=='https' and target.netloc=='www.myworkday.com' and target.path=='/wday/drs/outage' and urllib.parse.parse_qs(target.query).get('t')==[tenant]:
            # Recognize the vendor's explicit outage destination without
            # following it or relaxing the source-host restriction.
            raise SourceError('Employer service unavailable: Workday outage redirect')
        amazon_route = amazon_moved_posting(req.full_url, newurl) if self.host == 'www.amazon.jobs' else None
        if amazon_route:
            # Hand off the exact public role to a client that checks AtoZ's
            # own crawler policy before making any request there.
            raise AmazonPostingMoved(amazon_route)
        safe_url(newurl, self.host)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Client:
    def __init__(self, host, delay=1):
        self.host, self.delay, self.last = host, delay, 0
        self.opener = urllib.request.build_opener(RestrictedRedirect(host))
        self.robots = None
        status, body = self.get('https://'+host+'/robots.txt', check=False)
        if status == 404 and host!=deel.HOST: body = ''
        elif status != 200: raise SourceError('Cannot establish crawler rules: HTTP '+str(status)+(': '+deel.ROBOTS if host==deel.HOST else ''))
        self.robots = CrawlerRules()
        self.robots.parse(body.splitlines())
        self.delay = max(delay, self.robots.crawl_delay(UA) or self.robots.crawl_delay('*') or 0)

    def get(self, url, check=True):
        try:
            return self._get(url, check)
        except (SourceError, ValueError, urllib.error.URLError, TimeoutError) as error:
            request_event("request_error", url=url, error=str(error)[:500])
            raise

    def _get(self, url, check):
        safe_url(url, self.host)
        if self.host==deel.HOST and not deel.allowed_url(url):
            raise SourceError('Deel URL outside the reviewed overview and sitemap routes: '+url)
        if check and not self.robots.can_fetch(UA, url):
            raise SourceError('Crawler rules exclude requested URL'+(': '+url if self.host in ats.HOSTS | {ats.GREENHOUSE_API, deel.HOST} else ''))
        time.sleep(max(0, self.last+self.delay-time.monotonic()))
        self.last = time.monotonic()
        checked_ats=self.host in ats.HOSTS | {ats.GREENHOUSE_API}
        req = urllib.request.Request(url, headers={'User-Agent':UA,'Accept':'text/html, application/xml;q=0.9, */*;q=0.8'})
        for attempt in range(3):
            try:
                with self.opener.open(req, timeout=30) as response:
                    limit=32_000_000 if urllib.parse.urlsplit(url).path.endswith('.xml') else 25_000_000
                    raw = response.read(limit+1)
                    if len(raw)>limit: raise SourceError('Response exceeds size limit')
                    if (response.headers.get('Content-Encoding') or '').lower() == 'gzip':
                        try:
                            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
                                raw = stream.read(limit + 1)
                        except (OSError, EOFError, zlib.error) as error:
                            raise SourceError('Invalid gzip employer response') from error
                        if len(raw) > limit:
                            raise SourceError('Response exceeds size limit')
                    body=raw.decode('utf-8-sig')
                    if (checked_ats or self.host==deel.HOST) and (response.headers.get('Cf-Mitigated') or security_challenge(body)):
                        raise SourceError('Employer security challenge at '+url+' (HTTP '+str(response.status)+')')
                    return response.status, body
            except urllib.error.HTTPError as error:
                if self.host==deel.HOST or checked_ats:
                    challenge=(error.headers or {}).get('Cf-Mitigated')
                    if not challenge and error.code in (404,410,502,503,504):
                        challenge=security_challenge(error.read(65536).decode('utf-8',errors='replace'))
                    if challenge:
                        raise SourceError('Employer security challenge at '+url+' (HTTP '+str(error.code)+')') from error
                if error.code in (404,410): return error.code, ''
                # Brief gateway/service failures may recover. Denials, rate limits
                # and challenges are never retried, including challenges with 5xx.
                headers=error.headers or {}
                if error.code in (502,503,504) and attempt<2 and not headers.get('Cf-Mitigated'):
                    retry_after=headers.get('Retry-After')
                    wait=2*(attempt+1)
                    if retry_after:
                        from email.utils import parsedate_to_datetime
                        if re.fullmatch(r'\d+',retry_after.strip()):wait=max(wait,int(retry_after))
                        else:
                            try:wait=max(wait,(parsedate_to_datetime(retry_after)-datetime.now(timezone.utc)).total_seconds())
                            except (TypeError,ValueError,OverflowError):wait=None
                    if wait is not None and wait<=60:
                        delay = max(self.delay, wait)
                        request_event("request_retry", url=url, attempt=attempt+1,
                                      delaySeconds=round(delay, 3), error=f"HTTP {error.code}")
                        time.sleep(delay);self.last=time.monotonic()
                        continue
                # Never retry access denial or rate limiting.
                issue = SourceError('Employer request failed: HTTP '+str(error.code)+(' at '+url if self.host in ats.HOSTS | {ats.GREENHOUSE_API, deel.HOST} else ''))
                if 300 <= error.code < 400:
                    origin = urllib.parse.urlsplit(url)
                    issue = SourceError(f'Employer request failed: HTTP {error.code} at {origin.netloc}{origin.path}')
                raise issue from error
            except (http.client.IncompleteRead,http.client.RemoteDisconnected,TimeoutError,ConnectionResetError,urllib.error.URLError) as error:
                if attempt==2: raise SourceError('Interrupted employer download after three attempts: '+str(error)) from error
                delay = 2*(attempt+1)
                request_event("request_retry", url=url, attempt=attempt+1, delaySeconds=delay,
                              error=str(error)[:500])
                time.sleep(delay)


def discover(client, client_factory=None, *, now=None):
    client_factory = client_factory or Client
    if client.host==stripe.HOST:
        return stripe.discover(client, client_factory, now or datetime.now(timezone.utc), POSTING_MAX_AGE_DAYS)
    special=public_search(client,client_factory)
    if special is not None:
        if not special and not getattr(client, 'verified_empty_discovery', False):
            raise SourceError('Public employer search contains no verified U.S. job URLs')
        return special
    ns = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
    def sitemap_url(url):
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme=='http' and parsed.hostname==client.host and not parsed.username and parsed.port in (None,80):
            return urllib.parse.urlunsplit(('https',client.host,parsed.path,parsed.query,''))
        return url
    # Sitemaps are published discovery documents, not excluded search endpoints.
    published=client.robots.site_maps() if client.robots else None
    if client.host==deel.HOST:
        published=[deel.SITEMAP]
    queue=[sitemap_url(u) for u in (published or ['https://'+client.host+'/sitemap.xml']) if urllib.parse.urlsplit(u).hostname==client.host]
    seen=set();found={};dates={};client.discovery_warnings=[]
    while queue and len(seen)<20:
        sitemap=queue.pop(0)
        if sitemap in seen: continue
        seen.add(sitemap)
        try:status,body=client.get(sitemap)
        except ValueError as error:
            if str(error)!='Unexpected source host or protocol':raise
            client.discovery_warnings.append({'url':sitemap,'error':'Published map redirects outside the reviewed host; not followed.'})
            continue
        if status!=200: continue
        try: root=ET.fromstring(body)
        except ET.ParseError as error:
            request_event("discovery_error", url=sitemap, error="Invalid employer sitemap response")
            raise SourceError('Invalid employer sitemap response') from error
        ns=root.tag.split('}',1)[0]+'}' if root.tag.startswith('{') else ''
        if root.tag==ns+'sitemapindex':
            children=[entry.findtext(ns+'loc') for entry in root.findall(ns+'sitemap')]
            children=[sitemap_url(u) for u in children if u and urllib.parse.urlsplit(u).hostname==client.host]
            children.sort(key=lambda u:('job' not in u.lower(),-language_priority(u),u))
            queue.extend(children)
        elif root.tag==ns+'urlset':
            for entry in root.findall(ns+'url'):
                url=entry.findtext(ns+'loc') or ''
                try:url=job_url(url,client.host)
                except ValueError:continue
                key=posting_key(url)
                if key not in found or language_priority(url)>language_priority(found[key]): found[key]=url
                modified=entry.findtext(ns+'lastmod') or ''
                dates[key]=max(dates.get(key,''),modified)
        else: raise SourceError('Unexpected sitemap format; manual adapter review required')
    used_bank_search=False
    if not found and client.host in ('jobs.cardinalhealth.com','careers.bankofamerica.com','careers.homedepot.com'):
        landing='https://'+client.host+'/'
        if client.host=='careers.bankofamerica.com':
            # The employer landing page links this public search. Its sitemap
            # currently points to a separate host outside the reviewed scope.
            landing+='en-us/job-search.html?ref=search&search=getAllJobs&rows=10&start=0'
            used_bank_search=True
        status,body=client.get(landing)
        if status==200:
            for node in Document(body).nodes:
                if node['tag']!='a':continue
                try:url=job_url(urllib.parse.urljoin(landing,node['attrs'].get('href','')),client.host)
                except ValueError:continue
                found[posting_key(url)]=url
    if not found: raise SourceError('Reviewed discovery contains no individual job URLs')
    client.discovery_dates=dates
    client.discovery_limited=bool(queue) or used_bank_search
    return found


def preserve_original_search_date(previous, job):
    if not previous or previous['status'] != 'reviewed' or job['status'] != 'reviewed':
        return
    if any(previous.get(key) != job.get(key) for key in ('companyId', 'id', 'title', 'requisitionId')):
        return
    same_listing = previous['url'] == job['url'] and previous.get('functionContext') == job.get('functionContext')
    if not same_listing and not same_abbott_posting_in_another_locale(previous, job):
        return
    original = previous.get('originalPostedAt') or previous.get('postedAt')
    if original and job.get('postedAt') and original < job['postedAt']:
        job['originalPostedAt'] = original


def same_abbott_posting_in_another_locale(previous, job):
    if job['companyId'] != 'abbott' or previous['url'] == job['url']:
        return False
    old, new = (urllib.parse.urlsplit(item['url']) for item in (previous, job))
    route = re.compile(r'^/(?:global|us)/[a-z]{2}(/job/\d+/[^/]+)$', re.I)
    a, b = (route.fullmatch(url.path.rstrip('/')) for url in (old, new))
    return bool(a and b and a[1] == b[1] and old.hostname == new.hostname == 'www.jobs.abbott'
                and old.query == new.query and previous.get('locations') == job.get('locations'))


def reconcile(company, old_jobs, state, discovered, fetch, now, max_new=20, cap=100, discovery_dates=None,
              *, capture_qualification=None, progress=None):
    """Never close by absence from a sitemap or partial crawl."""
    host = SOURCES[company][0]
    previous = [j for j in old_jobs if j['companyId']==company]
    by_id = {j['id']:copy.deepcopy(j) for j in previous if recent_posting(j,now)}
    old_urls = {posting_key(j['url']):j for j in previous}
    source_state = copy.deepcopy(state)
    rejected = source_state.setdefault('rejected', {})
    quarantined = {k:v for k,v in source_state.setdefault('quarantined',{}).items() if (now-datetime.fromisoformat(v)).total_seconds()<86400}
    source_state['quarantined']=quarantined
    missing = source_state.setdefault('missing', {})
    # Drop expired rejection entries before using the cache to plan this run.
    rejected = {key: stamp for key, stamp in rejected.items()
                if (now-datetime.fromisoformat(stamp)).days < 7}
    report = {'discovered':len(discovered),'checked':0,'added':0,'changed':0,'closed':0,'skipped':0,'outsidePostingWindow':len(previous)-len(by_id),'warnings':[],'errors':[]}
    report.update(verifiedPostings=0, checksAttempted=0, resolvedCandidates=0, rejectedNewCandidates=0,
                  cachedRejectedCandidates=len(discovered.keys() & rejected.keys()))
    active = [j for j in previous if j['status']!='closed' and recent_posting(j,now)]
    # Existing records are checked even when sitemap discovery stops mentioning them.
    queue = [(discovered.get(k,j['url']),j) for k,j in old_urls.items() if j['status']!='closed' and recent_posting(j,now)]
    room = max(0, cap-len(active))
    candidates = [(k,u) for k,u in discovered.items() if k not in old_urls and k not in rejected and k not in quarantined]
    candidates.sort(key=lambda pair:((discovery_dates or {}).get(pair[0],''),discovery_priority(pair[0])), reverse=True)
    # A small discovery allowance prevents the newest general roles from
    # crowding out remote-labeled routes. URLs only prioritize inspection;
    # fetched employer evidence still determines arrangement and posting age.
    hint_count=min(5,max_new//4)
    hinted=[pair for pair in candidates if re.search(r'(?:/|[-_])remote(?:/|[-_]|$)',urllib.parse.urlsplit(pair[1]).path,re.I)][:hint_count]
    hinted_keys={pair[0] for pair in hinted}
    candidates=hinted+[pair for pair in candidates if pair[0] not in hinted_keys]
    reopen = [(discovered[k],j) for k,j in old_urls.items() if j['status']=='closed' and k in discovered and recent_posting(j,now)]
    existing_count = len(queue)
    queue += (reopen+[(u,None) for k,u in candidates])[:min(max_new,room)]
    if progress:
        progress.emit("posting_plan", existing=existing_count, new=len(queue)-existing_count)
    closures = {}
    resolved = set()
    for index, (url, old) in enumerate(queue):
        if progress and (index == 0 or index == existing_count):
            checking_existing = index < existing_count
            progress.begin("revalidate" if checking_existing else "new_candidates",
                           planned=existing_count if checking_existing else len(queue)-existing_count)
        candidate_key = posting_key(url)
        body='' # Never inspect a previous role's response after a fetch failure.
        try:
            job_url(url,host)
            report['checksAttempted'] += 1
            status, body = fetch(url)
            report['checked'] += 1
            if status in (404,410):
                report['unavailable'] = report.get('unavailable', 0) + 1
                if old and old['id'] in by_id:
                    by_id[old['id']]['postingUnavailable'] = True
                    first = missing.get(old['id'])
                    if first and (now-datetime.fromisoformat(first)).total_seconds()>=21600:
                        closures[old['id']] = {**by_id[old['id']], 'status':'closed', 'closedAt':now.isoformat()}
                        resolved.add(candidate_key)
                    elif not first: missing[old['id']] = now.isoformat()
                else:
                    report['rejectedNewCandidates'] += 1
                    resolved.add(candidate_key)
                continue
            if status != 200: raise SourceError('Unexpected HTTP '+str(status))
            normalized = normalize_posting(body,url,company,now,include_source=capture_qualification is not None)
            if normalized is None:
                if old: raise ValueError('Previously published job no longer has verified US geography')
                rejected[candidate_key] = now.isoformat(); report['skipped'] += 1
                report['rejectedNewCandidates'] += 1
                resolved.add(candidate_key)
                continue
            job, source = normalized if capture_qualification is not None else (normalized, None)
            from location_worksite import apply_location_policy
            job=apply_location_policy(job, assume_on_site=host not in EVIDENCE_ONLY_HOSTS)
            # Requisition identity is stable across title/slug changes.
            if old and old['requisitionId'] != job['requisitionId']: raise ValueError('Requisition identity changed')
            if company=='cencora' and old and old['status']=='reviewed' and old.get('postedAt') and job.get('postedAt'):
                # Cencora's structured date can advance on an unchanged active requisition.
                job['postedAt'] = min(old['postedAt'], job['postedAt'])
            preserve_original_search_date(old, job)
            existing = by_id.get(job['id'])
            if existing and old is None and posting_key(existing['url']) != candidate_key:
                report['warnings'].append({'url':url,'error':'Conflicting employer identifier on distinct posting URLs; candidate quarantined without replacing the existing job.'})
                quarantined[candidate_key] = now.isoformat()
                continue
            outside_window = not recent_posting(job, now)
            if outside_window and not expired_posting(job, now) and job['status'] != 'closed':
                raise ValueError('Posting date could not be verified within the publication window')
            if old is None and (outside_window or job['status'] == 'closed'):
                rejected[candidate_key] = now.isoformat()
                report['rejectedNewCandidates'] += 1
                report['outsidePostingWindow'] += outside_window
                resolved.add(candidate_key)
                continue
            if outside_window and expired_posting(job, now):
                by_id.pop(job['id'],None)
                report['outsidePostingWindow'] += 1
                resolved.add(candidate_key)
                continue
            missing.pop(job['id'],None)
            if job['status'] == 'closed' and existing and existing['status'] != 'closed':
                if outside_window:
                    job['postedAt'] = existing['postedAt']
                closures[job['id']] = job
                resolved.add(candidate_key)
                continue
            if outside_window:
                continue
            if active_tracked(job, now):
                report['verifiedPostings'] += 1
            resolved.add(candidate_key)
            if existing:
                if existing.get('sourceHash') != job['sourceHash'] or any(existing.get(key)!=job.get(key) for key in ('arrangement','arrangementBasis','functionContext')): report['changed'] += 1
            else: report['added'] += 1
            by_id[job['id']] = job
            if capture_qualification is not None and job['status']=='reviewed':
                capture_qualification(job, source, body)
        except (ValueError,SourceError,urllib.error.URLError,TimeoutError) as error:
            if old is not None and isinstance(error,ValueError) and re.search(r'\b(?:Sorry[,!]?\s+(?:this|the)\s+(?:job|position)\s+is\s+no longer available|This\s+(?:job|position)\s+(?:has expired|has been filled|is no longer available))\b',Page(body).text,re.I):
                first=missing.get(old['id'])
                if old['id'] in by_id:
                    by_id[old['id']]['postingUnavailable'] = True
                    if first and (now-datetime.fromisoformat(first)).total_seconds()>=21600:
                        closures[old['id']] = {**by_id[old['id']], 'status':'closed', 'closedAt':now.isoformat()}
                        resolved.add(candidate_key)
                    elif not first: missing[old['id']]=now.isoformat()
                continue
            if old is None and isinstance(error,ValueError):
                warning = {"url":url, "error":"Candidate quarantined: "+str(error)[:180]}
                report['warnings'].append(warning)
                if progress:
                    progress.emit("source_warning", **warning)
                quarantined[candidate_key] = now.isoformat()
                continue
            issue = {"url":url, "error":str(error)[:200]}
            report['errors'].append(issue)
            if progress:
                progress.emit("source_error", **issue)
            # Access denial/rate limiting stops this employer; no retries or bypass.
            if isinstance(error,SourceError): break
        finally:
            if progress:
                progress.posting_finished()
    if progress:
        progress.begin("reconcile")
    # Refuse bulk closure signals; outages must not empty the board.
    if len(closures)>max(2,len(active)*0.25):
        message = "Bulk closure guard: previous records retained"
        report['errors'].append({"error":message})
        if progress:
            progress.emit("source_error", error=message, potentialClosures=len(closures))
    elif not report['errors']:
        by_id.update(closures)
        report['closed'] = len(closures)
    # Retry out-of-scope locations after a week; retain no full descriptions.
    source_state['rejected'] = rejected
    source_state['missing'] = {k:v for k,v in missing.items() if k in by_id and by_id[k]['status']!='closed'}
    report['resolvedCandidates'] = len(discovered.keys() & resolved)
    report['quarantinedCandidates'] = len(discovered.keys() & quarantined.keys())
    report['activeTracked'] = sum(active_tracked(j, now) for j in by_id.values())
    report['pendingClosureChecks']=len(source_state['missing'])
    return list(by_id.values()), source_state, report


def atomic_json(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    temp.replace(path)


def run(root=ROOT, now=None, max_new=20, companies=None, progress_report=None):
    clock = (lambda: now) if now is not None else (lambda: datetime.now(timezone.utc))
    now = clock()
    path = root/'public/data/jobs.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    selected = tuple(dict.fromkeys(companies)) if companies else tuple(SOURCES)
    scoped = companies is not None
    emit_progress("run_started", sources=selected, maxNew=max_new,
                  postingWindowDays=POSTING_MAX_AGE_DAYS)
    qualification_path = root/'public/data/resume-qualifications.json'
    qualified = {}
    if not scoped:
        from build_resume_qualifications import matching_records, qualification_record
        try:
            existing_qualifications = json.loads(qualification_path.read_text(encoding='utf-8'))
        except (FileNotFoundError, ValueError):
            existing_qualifications = {}
        if isinstance(existing_qualifications, dict) and existing_qualifications.get('version') == 1:
            qualified = existing_qualifications.get('jobs', {})
        if not isinstance(qualified, dict):
            qualified = {}
    qualification_lock = Lock()

    def capture_qualification(job, source, body):
        try:
            record = qualification_record(job, source, body)
        except Exception as error:
            # A qualification parser failure must not alter job collection or search.
            print(f"Qualification capture failed for {job['id']}: {type(error).__name__}", flush=True)
            return
        with qualification_lock:
            qualified[job['id']] = record
    state_path = root/'automation/state.json'
    state = json.loads(state_path.read_text(encoding='utf-8')) if state_path.exists() else {}
    previous_report = data.get('automation', {})
    previous_sources = previous_report.get('sources', {})
    jobs = data['jobs']
    previous_jobs = {}
    for job in jobs:
        previous_jobs.setdefault(job['companyId'], []).append(job)

    def with_inventory(result, inventory):
        return {**result, 'activeTracked': sum(active_tracked(job, now) for job in inventory),
                'outdatedVerification': sum(old_verification(job, now) for job in inventory)}

    def previous_status(company):
        prior = previous_sources.get(company, {})
        if 'lastSuccessfulVerifiedAt' in prior:
            return prior
        # Legacy success could mean zero verifications. Recover only timestamps
        # corroborated by a matching check on a published posting.
        legacy = prior.get('lastSuccessfulAt')
        if legacy and any(job.get('checkedAt') == legacy and job['status'] == 'reviewed'
                          for job in previous_jobs.get(company, [])):
            return {**prior, 'lastSuccessfulVerifiedAt': legacy}
        return {**prior, 'legacyReportedSuccessAt': legacy}

    report = {
        'schemaVersion': 2, 'attemptedAt': now.isoformat(), 'completedAt': None,
        'postingWindowDays': POSTING_MAX_AGE_DAYS, 'verificationWindowDays': VERIFICATION_MAX_AGE_DAYS,
        'coverage': 'Sampled U.S. postings from official employer sources. Posting and per-employer collection limits apply.',
        'sources': {},
    }
    empty_counts = {'discovered': None, 'checksAttempted': None, 'checked': None, 'verifiedPostings': None,
                    'quarantinedCandidates': None, 'errors': []}
    for company in selected:
        report['sources'][company] = with_inventory(
            {**empty_counts, **source_status(previous_status(company), 'missing-completion',
             'No completion recorded for this refresh attempt', attempted=now.isoformat())},
            previous_jobs.get(company, []))
    if not scoped:
        feed_path = root/'public/data/company-feed-status.json'
        feeds = json.loads(feed_path.read_text(encoding='utf-8'))['companies'] if feed_path.exists() else []
        for feed in feeds:
            company = feed['companyId']
            if company not in SOURCES:
                report['sources'][company] = with_inventory(
                    {**empty_counts, **source_status(previous_status(company), 'disabled',
                     feed.get('reason') or 'Directory-only employer')}, previous_jobs.get(company, []))
    if progress_report:
        atomic_json(progress_report, report)
    successes = 0
    shared_hosts = {ats.ASHBY, ats.GREENHOUSE, ats.GREENHOUSE_API}
    shared_clients = {}
    ats_locks = {host: Lock() for host in (ats.ASHBY, ats.GREENHOUSE)}
    denied = {}

    def source_client(host):
        if host not in shared_hosts:
            return Client(host)
        if host not in shared_clients:
            shared_clients[host] = Client(host)
        return shared_clients[host]

    def failure(company, error, progress, discovered=None):
        progress.emit("source_error", error=str(error)[:300])
        return company, None, None, {
            'discovered': discovered, 'checksAttempted': None, 'checked': None, 'verifiedPostings': 0,
            'quarantinedCandidates': None,
            'errors': [{'error': str(error)[:300]}],
        }

    def collect(company, progress):
        discovered = None
        host,sector=SOURCES[company]
        try:
            progress.begin("setup", host=host)
            if company=='jpmorgan-chase':
                from jpm_public import create
                client=create(Client,SourceError,approved=REGISTRY['sources'].get(company,{}).get('approvedPublicJobPolicy') is True)
                source_max_new=min(max_new,5);source_cap=20
            else:
                client = source_client(host)
                source_max_new = max_new
                source_cap = ats.ACTIVE_CAP if host in ats.HOSTS else 100
            if host in ats.HOSTS:
                client.ats_company = company
            progress.begin("discovery")
            discovered = discover(client, source_client, now=now)
            if company=='meta' or host==ats.ASHBY and company not in ('ramp','supabase'):
                from meta_public import discovery_order
                client.discovery_dates=discovery_order(discovered,state.get(company,{}).get('discoveryFirstSeen',{}),now)
            progress.emit("discovery_result", discovered=len(discovered))
            progress.begin("plan")
            refreshed, source_state, result = reconcile(company,data['jobs'],state.get(company,{}),discovered,
                lambda url:public_fetch(client,url,source_client),now,max_new=source_max_new,cap=source_cap,
                discovery_dates=client.discovery_dates,capture_qualification=None if scoped else capture_qualification,
                progress=progress)
            if company=='meta' or host==ats.ASHBY and company not in ('ramp','supabase'):source_state['discoveryFirstSeen']=client.discovery_dates
            result['discoveryLimited']=client.discovery_limited
            result['verifiedEmptyDiscovery'] = getattr(client, 'verified_empty_discovery', False) is True
            if company in ats.ROLE_TEXT_BOARDS | {'clickhouse','grafana-labs','tailscale','ashby','huntress'}:
                result['boardPostingsObserved']=client.board_postings_observed
            if company=='stripe': result['inventory']=client.stripe_discovery
            if client.discovery_warnings:result['discoveryWarnings']=client.discovery_warnings
            return company,refreshed,source_state,result
        except Exception as error:
            return failure(company, error, progress, len(discovered) if discovered is not None else None)

    def collect_with_host_pacing(company, submitted_at):
        host = ats.GREENHOUSE if company in ('stripe','cribl') else SOURCES[company][0]
        with SourceProgress(company, submitted_at) as progress:
            if host not in ats_locks:
                result = collect(company, progress)
            else:
                progress.begin("shared_host_wait", host=host)
                with ats_locks[host]:
                    if host in denied:
                        result = failure(company, f'Shared ATS host blocked collection: {denied[host]}', progress)
                    else:
                        result = collect(company, progress)
                        error = next((row['error'] for row in result[3]['errors']
                                      if re.search(r'\bHTTP (?:401|403|429)\b|Employer security challenge', row['error'])), None)
                        if error and (company not in ('stripe','cribl') or ats.GREENHOUSE_API in error):
                            denied[host] = error
            progress.end()
            totals = result[3]
            health, reason = source_health(totals)
            totals.update(source_status(previous_status(company), health, reason,
                                        attempted=now.isoformat(), completed=clock().isoformat()))
            progress.emit("source_finished", outcome=health,
                          errors=len(totals["errors"]), **{key:totals[key] for key in (
                              "discovered", "checked", "verifiedPostings", "quarantinedCandidates",
                              "added", "changed", "closed", "skipped",
                              "outsidePostingWindow", "unavailable") if key in totals})
            return result

    with ThreadPoolExecutor(max_workers=3) as pool:
        for future in as_completed([pool.submit(collect_with_host_pacing,key,time.monotonic()) for key in selected]):
            company,refreshed,source_state,result=future.result()
            inventory = refreshed if refreshed is not None else previous_jobs.get(company, [])
            # The existing posting-date retention policy also applies when
            # discovery or verification fails before reconciliation.
            inventory = [job for job in inventory if recent_posting(job, now)]
            jobs = [job for job in jobs if job['companyId'] != company] + inventory
            if source_state is not None:
                state[company] = source_state
            if result['health'] in VERIFIED_HEALTH:
                successes += 1
            report['sources'][company] = with_inventory(result, inventory)
            if progress_report:
                atomic_json(progress_report, report)
            print(f"{company}: {result['health']}; {report['sources'][company]['activeTracked']} active", flush=True)
    emit_progress("data_preparation_started", completedSources=len(selected))
    from location_worksite import apply_location_policy
    from employment_type import apply_employment_policy
    prepared=[]
    for job in jobs:
        if scoped and job['companyId'] not in selected:
            prepared.append(job)
            continue
        host=SOURCES.get(job['companyId'], ('', ''))[0]
        if host in EVIDENCE_ONLY_HOSTS:
            prepared.append(apply_location_policy(job, assume_on_site=False))
        else:
            prepared.append(apply_location_policy(apply_employment_policy(job)))
    data['jobs'] = sorted(prepared, key=lambda job: job['id'])
    final_by_id = {job['id']: job for job in data['jobs']}
    expired_ids = set()
    for company in selected:
        previous_attempt = previous_sources.get(company, {}).get('lastAttemptAt')
        previous_as_of = datetime.fromisoformat(previous_attempt) if previous_attempt else None
        for job in previous_jobs.get(company, []):
            if job['status'] != 'reviewed':
                continue
            final = final_by_id.get(job['id'])
            if final is None and (expired_posting(job, now) or recent_posting(job, now)):
                # A removed current record had an employer date corrected outside
                # the window. Previously aged-out history is ordinary retention.
                if previous_as_of is None or not expired_posting(job, previous_as_of):
                    expired_ids.add(job['id'])
            elif (final is not None and final['status'] == 'reviewed' and expired_posting(final, now)
                  and (previous_as_of is None or not expired_posting(job, previous_as_of))):
                expired_ids.add(job['id'])
    report['reconciliation'] = reconcile_totals(
        [job for inventory in previous_jobs.values() for job in inventory], data['jobs'], expired_ids,
        sum(report['sources'][company].get('rejectedNewCandidates', 0) for company in selected))
    report['completedAt'] = clock().isoformat()
    data['automation'] = {**report, 'sources': {**previous_sources, **report['sources']}} if scoped else report
    data['method']='Official employer career-page, sitemap, and public-search checks; bounded employer pilot.'
    if successes: data['updatedAt']=now.astimezone(ZoneInfo('America/New_York')).date().isoformat()
    atomic_json(path,data)
    subprocess.run(['node',str(ROOT/'scripts/classify-jobs.mjs'),'--write','--root',str(root)],cwd=ROOT,check=True,capture_output=True,text=True)
    if not scoped:
        atomic_json(qualification_path, {'version': 1, 'jobs': matching_records(data['jobs'], qualified)})
    atomic_json(state_path,state)
    atomic_json(root/'public/data/collection-status.json', data['automation'])
    if progress_report:
        atomic_json(progress_report, report)
    emit_progress('report_written', completedSources=len(selected))
    print(json.dumps(report,indent=2))
    return not any(s.get('errors') for s in report['sources'].values())


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--max-new',type=int,default=20)
    parser.add_argument('--company', action='append', choices=sorted(SOURCES),
                        help='Refresh only the selected employer in a local preview; can be repeated.')
    parser.add_argument('--progress-report', type=Path, help='Checkpoint per-employer completion for workflow reporting.')
    args=parser.parse_args()
    if not 0<=args.max_new<=20: parser.error('--max-new must be between 0 and 20')
    raise SystemExit(0 if run(args.root,max_new=args.max_new,companies=args.company,progress_report=args.progress_report) else 1)
