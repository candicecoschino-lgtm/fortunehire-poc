"""Bounded public search interfaces explicitly linked by the employer portals."""
import json
import html
from urllib.parse import urlencode, urlsplit, parse_qs, unquote
import re
from employer_adapters import Document, text
import requested_ats_feeds as ats
import verified_career_portals as portals
import stripe_public as stripe
from datetime import datetime,timezone,timedelta

def salesforce_rows(body):
    data=json.loads(body);rows=data.get('Report_Entry')
    if not isinstance(rows,list) or data.get('Count')!=len(rows) or data.get('Total_Jobs')!=len(rows):raise ValueError('Incomplete Salesforce public job snapshot')
    stamp=datetime.fromisoformat(data.get('Fetch_Timestamp',''))
    if stamp.tzinfo is None or not timedelta(0)<=datetime.now(timezone.utc)-stamp<=timedelta(hours=24):raise ValueError('Salesforce public job snapshot is stale or future-dated')
    return rows

def amazon_rows(body):
    data=json.loads(body)
    if data.get('error') or not isinstance(data.get('jobs'),list):raise ValueError('Invalid Amazon public search result')
    return data

def amazon_id(path):
    match=re.fullmatch(r'/en/jobs/(\d+)/[^/?]+/?',path)
    return match[1] if match else None


AMAZON_ATOZ_HOST = 'atoz.amazon'


class AmazonPostingMoved(ValueError):
    """An exact Amazon role moved to the employer's AtoZ careers site."""


def amazon_moved_posting(source, destination):
    route = urlsplit(source)
    req = amazon_id(route.path)
    if not req or route.scheme != 'https' or route.netloc != 'www.amazon.jobs' or route.query or route.fragment:
        return None
    target = urlsplit(destination)
    canonical = f'https://{AMAZON_ATOZ_HOST}/en-us/jobs/job/{req}'
    if target._replace(fragment='').geturl() != canonical or target.query:
        return None
    # Amazon adds this provenance fragment. It is checked and never requested.
    if target.fragment and (not target.fragment.startswith('origurl=')
                            or unquote(target.fragment.removeprefix('origurl=')) != source):
        return None
    return canonical


def amazon_record(client, req):
    record = getattr(client, 'amazon_records', {}).get(req)
    if record is not None:
        return record
    status, body = client.get('https://www.amazon.jobs/en/search.json?' + urlencode({'base_query': req}))
    if status != 200:
        raise ValueError('Amazon posting lookup unavailable')
    matches = [row for row in amazon_rows(body)['jobs']
               if str(row.get('id_icims', '')) == req and amazon_id(row.get('job_path', '')) == req]
    if len(matches) != 1:
        raise ValueError('Missing or ambiguous Amazon posting lookup')
    return matches[0]


def amazon_atoz_payload(body, url, destination, record):
    doc = Document(body)
    req = amazon_id(urlsplit(url).path)
    canonical = doc.find('link', rel='canonical')
    identity = doc.find('meta', property='og:url')
    heading = doc.find('h1')
    application = any(node['tag'] == 'button' and 'disabled' not in node['attrs']
                      and node['attrs'].get('aria-disabled') != 'true'
                      and ' '.join(text(node).split()).casefold() == 'apply now' for node in doc.nodes)
    if (not canonical or canonical['attrs'].get('href') != destination
            or not identity or identity['attrs'].get('content') != destination or not heading or not application):
        raise ValueError('Missing exact AtoZ job identity or application action')
    postings, router_data = [], []
    for node in doc.nodes:
        if node['tag'] != 'script':
            continue
        script = ''.join(part for part in node['children'] if isinstance(part, str)).strip()
        if node['attrs'].get('type') == 'application/ld+json':
            row = json.loads(script)
            if isinstance(row, dict) and row.get('@type') == 'JobPosting':
                postings.append(row)
        elif script.startswith('window.__SSR_DATA__='):
            data, _ = json.JSONDecoder().raw_decode(script.removeprefix('window.__SSR_DATA__=').lstrip())
            for value in (data.get('loaderData') or {}).values():
                if isinstance(value, dict) and str(value.get('jobId')) == req:
                    router_data.append((value.get('jobDetails') or {}).get('job'))
    if len(postings) != 1 or len(router_data) != 1 or not isinstance(router_data[0], dict):
        raise ValueError('Missing unique AtoZ job details')
    posting, details = postings[0], router_data[0]
    titles = {' '.join(html.unescape(str(value or '')).split()) for value in
              (record.get('title'), posting.get('title'), details.get('title'), text(heading))}
    publisher = (posting.get('hiringOrganization') or {}).get('name')
    if (str(record.get('id_icims')) != req or str((posting.get('identifier') or {}).get('value')) != req
            or str(details.get('id')) != req or details.get('isPostedExternally') is not True
            or len(titles) != 1 or '' in titles or not publisher
            or publisher != record.get('company_name') or publisher != details.get('company')):
        raise ValueError('Conflicting AtoZ and Amazon posting identity')
    date = datetime.fromisoformat(posting.get('datePosted', ''))
    if (date.tzinfo is None or datetime.fromisoformat(details.get('postedDate', '')) != date
            or date.date() != datetime.strptime(record.get('posted_date', ''), '%B %d, %Y').date()):
        raise ValueError('Conflicting AtoZ and Amazon publication date')
    locations = []
    for location in posting.get('jobLocation') or []:
        address = location.get('address') or {}
        if address.get('addressCountry') == 'US' and address.get('addressRegion') and address.get('addressLocality'):
            locations.append({'countryIso2a': 'US', 'region': address['addressRegion'], 'city': address['addressLocality']})
    if not locations:
        raise ValueError('Missing verified AtoZ U.S. posting location')
    title = titles.pop()
    return json.dumps({'amazonPosting': {**record, 'title': title, 'locations': locations},
                       'pageDescription': posting.get('description', ''), 'pageTitle': title, 'pageUrl': url})


UPS_HOST = 'www.jobs-ups.com'
UPS_APPLICATION_HOST = 'hcmportal.wd5.myworkdayjobs.com'


def ups_requisition(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc != UPS_HOST or parsed.query or parsed.fragment:
        return None
    match = re.fullmatch(r'/us/en/job/(?:UPBUPSGLOBAL(R[0-9]+)EXTERNALENUS|(R[0-9]+))/[^/]+/?', parsed.path)
    return (match[1] or match[2]) if match else None


def ups_application_route(url, req):
    parsed = urlsplit(url)
    return (parsed.scheme == 'https' and parsed.netloc == UPS_APPLICATION_HOST and not parsed.query
            and not parsed.fragment and re.fullmatch(r'/Search/job/[^/]+/[^/]+_' + re.escape(req) + r'/apply', parsed.path))


def ups_page_data(body):
    marker = re.search(r'phApp\.ddo\s*=\s*', body)
    if not marker:
        raise ValueError('Missing UPS public page data')
    data, _ = json.JSONDecoder().raw_decode(body[marker.end():])
    if not isinstance(data, dict):
        raise ValueError('Invalid UPS public page data')
    return data


def matching_ups_schema(doc, req):
    rows = []
    for n in doc.nodes:
        if n['tag'] == 'script' and n['attrs'].get('type') == 'application/ld+json':
            item = json.loads(''.join(part for part in n['children'] if isinstance(part, str)))
            if (isinstance(item, dict) and item.get('@type') == 'JobPosting'
                    and (item.get('identifier') or {}).get('value') == req):
                rows.append(item)
    if len(rows) != 1:
        raise ValueError('Missing unique UPS requisition details')
    return rows[0]


def ups_date(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).date()


def ups_posting(client, url, body, req, client_factory):
    page = Document(body)
    canonical = page.find('link', rel='canonical')
    role_url = canonical['attrs'].get('href', '') if canonical else ''
    row = ups_page_data(body).get('jobDetail', {}).get('data', {}).get('job') or {}
    apply = row.get('applyUrl', '')
    source = matching_ups_schema(page, req)
    discovered = getattr(client, 'ups_search_records', {}).get(req)
    if (ups_requisition(role_url) != req or row.get('jobId') != req or row.get('reqId') != req
            or row.get('country') not in ('US', 'USA', 'United States', 'United States of America')
            or (source.get('hiringOrganization') or {}).get('name') != 'UPS'
            or source.get('title') != row.get('title') or not ups_application_route(apply, req)
            or discovered and (discovered['applyUrl'] != apply or discovered['title'] != row['title'])):
        raise ValueError('Conflicting UPS posting and application identity')
    application_client = getattr(client, 'ups_application_client', None)
    if application_client is None:
        application_client = client.ups_application_client = client_factory(UPS_APPLICATION_HOST)
    status, application_body = application_client.get(apply)
    if status != 200:
        raise ValueError(f'UPS linked Workday application unavailable (HTTP {status})')
    doc = Document(application_body)
    og = doc.find('meta', property='og:url')
    application = matching_ups_schema(doc, req)
    workday_scope = {'tenant': '"hcmportal"', 'siteId': '"Search"', 'appName': '"cxs"',
                     'isExternal': 'true', 'postingAvailable': 'true'}
    confirmed_scope = all(re.findall(r'\b' + key + r'\s*:\s*("[^"]*"|true|false)\s*[,}]', application_body) == [value]
                          for key, value in workday_scope.items())
    if not og or og['attrs'].get('content') != apply or application.get('title') != row['title'] or not confirmed_scope:
        raise ValueError('UPS Workday application did not verify the same open requisition')
    dates = [source.get('datePosted'), row.get('postedDate'), application.get('datePosted')]
    if discovered:
        dates.append(discovered.get('postedDate'))
    if not all(isinstance(value, str) and value for value in dates):
        raise ValueError('Missing UPS employer publication date')
    source.update(url=role_url, datePosted=min(map(ups_date, dates)).isoformat(),
                  _adapter='ups-public-role-and-application')
    evidence = {'jobDetail': {'data': {'job': row}}}
    return ('<script type="application/ld+json">' + json.dumps(source).replace("<", "\\u003c") + '</script>'
            '<script>phApp.ddo = ' + json.dumps(evidence).replace("<", "\\u003c") + ';</script>')

ORACLE = {
    'jpmc.fa.oraclecloud.com': ('jpmc.fa.oraclecloud.com','CX_1001','/hcmUI/CandidateExperience/en/sites/CX_1001'),
    'careers.oracle.com': ('eeho.fa.us2.oraclecloud.com','CX_45001','/en/sites/jobsearch'),
    'enterpriseplatform.dell.com': ('enterpriseplatform.dell.com','CX_1001','/hcmUI/CandidateExperience/en/sites/CX_1001'),
    'www.krogerfamilycareers.com': ('eluq.fa.us2.oraclecloud.com','CX_2001','/en/sites/CX_2001'),
}
API='/hcmRestApi/resources/11.13.18.05/'

def public_search(client, client_factory):
    """Inspect at most 60 recent results; publishing still checks each job."""
    if client.host in portals.HOSTS:
        return portals.discover(client)
    if client.host in ats.HOSTS:
        return ats.discover(client, client_factory)
    from public_listing_feeds import FEEDS, discover
    if client.host in FEEDS:
        return discover(client)
    if client.host=='www.metacareers.com':
        from meta_public import discover
        return discover(client)
    if client.host=='careers.homedepot.com':
        from home_depot_public import discover
        return discover(client,client_factory)
    if client.host in ('apply.careers.microsoft.com','jobs.nvidia.com'):
        from pcsx_public import discover
        return discover(client)
    if client.host=='salesforce.wd12.myworkdayjobs.com':
        data_client=client_factory('a.sfdcstatic.com')
        status,body=data_client.get('https://a.sfdcstatic.com/digital/xsf/careers/prod/jobs_1.json')
        if status!=200:raise ValueError('Salesforce public job snapshot unavailable')
        found={};dates={}
        for row in salesforce_rows(body):
            if not isinstance(row,dict) or not any(country in ('United States','United States of America','US','USA') for country in row.get('Countries',[])):continue
            req=row.get('Job_Requisition_Ref_ID','');url=row.get('External_Job_Posting_Site','');p=urlsplit(url)
            if not re.fullmatch(r'JR\d+',req) or p.scheme!='https' or p.netloc!=client.host or p.query or p.fragment or not re.fullmatch(r'/External_Career_Site/job/[^/]+/[^/]+_'+re.escape(req),p.path):continue
            if req in found and found[req]!=url:raise ValueError('Conflicting Salesforce public posting identity')
            found[req]=url;dates[req]=row.get('External_Job_Posting_Start_Date','')
        client.discovery_dates=dates;client.discovery_limited=False;client.discovery_warnings=[]
        return found
    if client.host=='jobs.apple.com':
        from apple_public import role_id
        from urllib.parse import urljoin
        status,body=client.get('https://jobs.apple.com/en-us/search')
        if status!=200:raise ValueError('Apple public search unavailable')
        found={}
        for n in Document(body).nodes:
            if n['tag']!='a':continue
            url=urljoin('https://jobs.apple.com',n['attrs'].get('href',''));req=role_id(url)
            if req and len(found)<20:found.setdefault(req,url.split('?')[0])
        if not found:raise ValueError('No Apple individual job links in public search')
        client.discovery_dates={};client.discovery_limited=True;client.discovery_warnings=[]
        return found
    if client.host==UPS_HOST:
        status,body=client.get('https://www.jobs-ups.com/us/en/search-results')
        if status!=200:
            raise ValueError('UPS public search unavailable')
        data=ups_page_data(body).get('eagerLoadRefineSearch',{})
        rows=data.get('data',{}).get('jobs')
        if not isinstance(rows,list):raise ValueError('Invalid UPS public search data')
        found={};dates={};records={}
        for row in rows[:20]:
            req=str(row.get('jobId',''));title=row.get('title','')
            if row.get('country') not in ('US','USA','United States','United States of America') or not isinstance(title,str):
                continue
            if re.fullmatch(r'R[0-9]+',req):
                if row.get('reqId') != req or not ups_application_route(row.get('applyUrl',''),req):
                    continue
                records[req]=row
            elif not re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',req):
                continue
            slug=re.sub(r'[^A-Za-z0-9]+','-',title).strip('-')
            if not slug:continue
            found[req]='https://'+client.host+'/us/en/job/'+req+'/'+slug;dates[req]=row.get('postedDate') or ''
        client.ups_search_records=records;client.discovery_dates=dates
        client.discovery_limited=data.get('totalHits',0)>len(found);client.discovery_warnings=[]
        return found
    if client.host=='www.amazon.jobs':
        status,body=client.get('https://www.amazon.jobs/en/search.json?'+urlencode({'sort':'recent','result_limit':20,'country':'USA'}))
        if status!=200:raise ValueError('Amazon public search unavailable')
        data=amazon_rows(body);found={};dates={};records={}
        client.verified_empty_discovery = type(data.get('hits')) is int and data['hits'] == 0 and not data['jobs']
        for row in data['jobs'][:20]:
            req=str(row.get('id_icims',''));path=row.get('job_path','')
            if row.get('country_code') not in ('US','USA') or amazon_id(path)!=req:continue
            found[req]='https://'+client.host+path;records[req]=row
            try:dates[req]=datetime.strptime(row.get('posted_date',''),'%B %d, %Y').date().isoformat()
            except ValueError:dates[req]=''
        client.amazon_records=records;client.discovery_dates=dates;client.discovery_limited=data.get('hits',0)>len(found);client.discovery_warnings=[]
        return found
    if client.host=='careers.costco.com':
        status,body=client.get('https://careers.costco.com/api/jobs?'+urlencode({'sortBy':'posted_date','descending':'true','limit':20,'page':1}))
        if status!=200:raise ValueError('Costco public search unavailable')
        data=json.loads(body)
        if not isinstance(data.get('jobs'),list):raise ValueError('Invalid Costco public search result')
        found={};dates={}
        for wrapper in data['jobs'][:20]:
            row=wrapper.get('data',{});req=str(row.get('req_id',''));slug=str(row.get('slug',''))
            if not req.isdigit() or req!=slug or row.get('country') not in ('United States','USA','US'):continue
            found[req]='https://'+client.host+'/jobs/'+req;dates[req]=row.get('posted_date') or ''
        client.discovery_dates=dates;client.discovery_limited=data.get('totalCount',0)>len(found);client.discovery_warnings=[]
        return found
    if client.host=='valero.taleo.net':
        landing=client_factory('www.valero.com')
        status,body=landing.get('https://www.valero.com/careers')
        if status!=200:raise ValueError('Valero public career links unavailable')
        found={}
        for node in Document(body).nodes:
            if node['tag']!='a':continue
            parsed=urlsplit(node['attrs'].get('href',''))
            if parsed.scheme!='https' or parsed.netloc!=client.host or parsed.path!='/careersection/2/jobdetail.ftl':continue
            values=parse_qs(parsed.query).get('job',[])
            if len(values)==1 and re.fullmatch(r'[A-Za-z0-9]{5,12}',values[0]):found[values[0].upper()]='https://'+client.host+parsed.path+'?'+urlencode({'job':values[0]})
        client.discovery_dates={};client.discovery_limited=True;client.discovery_warnings=[]
        return found
    config=ORACLE.get(client.host)
    if not config:return None
    datahost,site,jobbase=config
    data_client=client if datahost==client.host else client_factory(datahost)
    client.oracle_data_client=data_client
    found={};dates={};limited=False
    for offset in (0,20,40):
        finder=f'findReqs;siteNumber={site},limit=20,offset={offset},sortBy=POSTING_DATES_DESC'
        if client.host=='careers.oracle.com':
            finder+=',location=United States'
        params={'onlyData':'true','expand':'requisitionList','finder':finder}
        status,body=data_client.get('https://'+datahost+API+'recruitingCEJobRequisitions?'+urlencode(params))
        if status!=200:raise ValueError('Public Oracle search is unavailable')
        items=json.loads(body).get('items',[])
        if len(items)!=1 or items[0].get('SiteNumber')!=site:raise ValueError('Unexpected Oracle career site')
        result=items[0];rows=result.get('requisitionList')
        if not isinstance(rows,list):raise ValueError('Missing Oracle public requisition list')
        for row in rows:
            req=str(row.get('Id',''))
            if row.get('PrimaryLocationCountry')!='US' or not req or not req.replace('-','').isalnum():continue
            found[req]='https://'+client.host+jobbase+'/job/'+req
            dates[req]=row.get('PostedDate') or ''
        limited=offset+len(rows)<result.get('TotalJobsCount',0)
        if len(found)>=20 or len(rows)<20:break
    client.discovery_dates=dates;client.discovery_limited=limited;client.discovery_warnings=[]
    return found

def workday_unavailable(body,url):
    """Exact employer unavailable flag; ambiguous shells are never closure evidence."""
    config={'salesforce.wd12.myworkdayjobs.com':('salesforce','External_Career_Site'),
            'coke.wd1.myworkdayjobs.com':('coke','coca-cola-careers'),
            'fanniemae.wd1.myworkdayjobs.com':('fanniemae','FannieMaeCareers')}
    parsed=urlsplit(url);scope=config.get(parsed.hostname)
    if not scope or parsed.scheme!='https' or parsed.netloc!=parsed.hostname or parsed.query or parsed.fragment:return False
    tenant,site=scope
    if not re.fullmatch(r'/(?:en-US/)?'+re.escape(site)+r'/job/(?:[^/]+/)?[^/]+_(?:JR\d+|R-\d+)(?:-\d+)?',parsed.path):return False
    doc=Document(body)
    if any(n['tag']=='script' and n['attrs'].get('type')=='application/ld+json' for n in doc.nodes):return False
    identities=[n['attrs'].get('content') for n in doc.nodes if n['tag']=='meta' and n['attrs'].get('property')=='og:url']
    if identities!=[url]:return False
    scripts=[''.join(v for v in n['children'] if isinstance(v,str)) for n in doc.nodes if n['tag']=='script']
    configs=[]
    for script in scripts:
        match=re.search(r'window\.workday\s*=\s*window\.workday\s*\|\|\s*\{',script)
        if match:
            # Reviewed properties precede arrays/nested branding in the published literal.
            end=script.find('allowedFileTypes:',match.end())
            if end<0:return False
            configs.append(script[match.end():end])
    if len(configs)!=1:return False
    data=configs[0]
    for key,value in [('tenant','"'+tenant+'"'),('siteId','"'+site+'"'),('appName','"cxs"'),('isExternal','true'),('postingAvailable','false')]:
        values=re.findall(r'\b'+key+r'\s*:\s*("[^"]*"|true|false|null)\s*[,}]',data)
        if values!=[value]:return False
    return True


def public_fetch(client, url, client_factory):
    """Check the public job URL, then read its employer-published details."""
    try:
        status,body=client.get(url)
    except AmazonPostingMoved as moved:
        destination = str(moved)
        if client.host != 'www.amazon.jobs' or not amazon_moved_posting(url, destination):
            raise
        target = getattr(client, 'amazon_atoz_client', None)
        if target is None:
            target = client.amazon_atoz_client = client_factory(AMAZON_ATOZ_HOST)
        status, body = target.get(destination)
        if status != 200:
            # A missing page on the replacement platform cannot confirm old closure.
            raise ValueError(f'AtoZ application role unavailable (HTTP {status})')
        record = amazon_record(client, amazon_id(urlsplit(url).path))
        return status, amazon_atoz_payload(body, url, destination, record)
    if status == 200 and client.host == UPS_HOST and (req := ups_requisition(url)):
        return 200, ups_posting(client, url, body, req, client_factory)
    if status==200 and client.host==stripe.HOST:
        return stripe.fetch(client,url,body)
    if status==200 and client.host in portals.HOSTS:
        def fetch_application(app_url):
            app_client = getattr(client, 'servicenow_application_client', None)
            if app_client is None:
                app_client = client.servicenow_application_client = client_factory(portals.SERVICENOW_APPLICATION)
            return app_client.get(app_url)

        return 200,portals.enrich(body,url,client.host,application_fetch=fetch_application)
    if status==200 and client.host in ats.HOSTS:
        return ats.fetch(client,url,body)
    if status==200 and workday_unavailable(body,url):
        return 404,'' # Exact unavailable posting; repeated-missing and bulk-closure guards still apply.
    if client.host=='careers.walmart.com' and status==200:
        doc=Document(body);main=doc.find('main',id='main-content');node=doc.find('script',id='__NEXT_DATA__')
        if main and node and re.search(r'\b404\s+Sorry, but it looks like this page no longer exists\.',text(main)):
            data=json.loads(''.join(v for v in node['children'] if isinstance(v,str)))
            props=data.get('props',{}).get('pageProps',{})
            if data.get('query',{}).get('page')==['job-not-found'] and props.get('pagePath')=='/content/careers/us/en/job-not-found' and not props.get('jobDetails'):
                return 404,'' # Employer soft-404; reconciliation still requires two checks six hours apart.
    if client.host in ('apply.careers.microsoft.com','jobs.nvidia.com') and status==200:
        from pcsx_public import fetch
        return fetch(client,url,body)
    if client.host=='salesforce.wd12.myworkdayjobs.com' and status==200:
        from salesforce_details import enrich
        canonical=Document(body).find('link',rel='canonical')
        target=urlsplit(canonical['attrs'].get('href','') if canonical else '')
        if target.scheme!='https' or target.netloc!=client.host or '/job/' not in target.path:raise ValueError('Missing Salesforce canonical role URL')
        stem=target.path.split('/job/',1)[1]
        if not re.fullmatch(r'[^/]+_JR\d+(?:-\d+)?',stem):raise ValueError('Unexpected Salesforce canonical posting ID')
        detail_status,details=client.get('https://'+client.host+'/wday/cxs/salesforce/External_Career_Site/job/'+stem)
        if detail_status!=200:raise ValueError('Salesforce public role details unavailable')
        return status,enrich(body,details)
    if client.host=='www.amazon.jobs' and status==200:
        req=amazon_id(urlsplit(url).path)
        if not req:raise ValueError('Invalid Amazon individual posting route')
        record=amazon_record(client,req)
        record={**record,'title':html.unescape(str(record.get('title',''))).strip()}
        doc=Document(body);title=doc.find('h1',**{'class':'title'});identity=doc.find('meta',property='og:url');scope=doc.find(id='job-detail-body')
        def descendants(node):
            if isinstance(node,dict):
                yield node
                for child in node['children']:yield from descendants(child)
        contents=[node for node in descendants(scope) if node['attrs'].get('class')=='content']
        if not title or not identity or amazon_id(urlsplit(identity['attrs'].get('content','')).path)!=req or text(title).strip()!=record.get('title') or len(contents)!=1:
            raise ValueError('Conflicting Amazon page and public search identity')
        return 200,json.dumps({'amazonPosting':record,'pageDescription':text(contents[0]),'pageTitle':text(title).strip(),'pageUrl':identity['attrs']['content']})
    config=ORACLE.get(client.host)
    if not config or status!=200:return status,body
    datahost,site,jobbase=config
    path=urlsplit(url).path
    if not path.startswith(jobbase+'/job/'):raise ValueError('Unexpected Oracle individual-job route')
    req=path[len(jobbase+'/job/'):]
    if not req or not req.replace('-','').isalnum():raise ValueError('Invalid Oracle posting identifier')
    data_client=getattr(client,'oracle_data_client',None)
    if data_client is None:
        data_client=client if datahost==client.host else client_factory(datahost)
        client.oracle_data_client=data_client
    params={'onlyData':'true','expand':'workLocation,otherWorkLocations,secondaryLocations','finder':f'ById;siteNumber={site},Id={req}'}
    status,body=data_client.get('https://'+datahost+API+'recruitingCEJobRequisitionDetails?'+urlencode(params))
    if status!=200:raise ValueError('Public Oracle job details are unavailable')
    data=json.loads(body)
    if data.get('items')==[] and data.get('count')==0 and data.get('hasMore') is False and not data.get('error'):
        return 404,'' # Exact per-ID lookup has no posting; the normal repeated-missing guard applies.
    rows=data.get('items')
    if not data.get('error') and isinstance(rows,list) and len(rows)==1 and isinstance(rows[0],dict):
        row=rows[0]
        # Oracle can keep an apply-enabled requisition accessible after removing its external posting.
        if (str(row.get('Id'))==req and row.get('ApplyWhenNotPostedFlag') is True
                and all(key in row and row[key] is None for key in ('ExternalPostedStartDate','ExternalPostedEndDate'))):
            return 404,''
    return status,body
