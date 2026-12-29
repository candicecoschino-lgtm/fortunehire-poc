"""Synthetic public search fixtures; not published as employer data."""
import sys,json,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from unittest.mock import Mock,patch
from datetime import datetime,timezone
import collect_jobs as c
from employer_sources import AmazonPostingMoved, public_search, public_fetch
from employer_adapters import ups_opening_pay
URL='https://www.amazon.jobs/en/jobs/12345/test-role'
NOW=datetime(2026,11,14,15,tzinfo=timezone.utc)
def record(**kw):
 d={'id_icims':'12345','job_path':'/en/jobs/12345/test-role','title':'Synthetic support engineer','country_code':'USA','posted_date':'November 14, 2026','job_schedule_type':'full-time','locations':[json.dumps({'countryIso2a':'US','normalizedStateName':'California','city':'Test City','type':'ONSITE'})]};d.update(kw);return d
def page(**kw):
 return '<meta property="og:url" content="'+kw.get('url',URL)+'"><h1 class="title">'+kw.get('title','Synthetic support engineer')+'</h1><div id="job-detail-body"><div class="content"><p>'+kw.get('description','Role duties.')+'</p></div></div><aside>Work Type: Remote</aside>'
class PublicSearchTests(unittest.TestCase):
 def test_ups_opening_rate_requires_matching_posting_country_and_explicit_hour(self):
  def doc(**kw):
   job={'jobId':'test-id','country':'United States of America','openingPayRate':'$21.00/hour'};job.update(kw)
   return '<script>phApp.ddo = '+json.dumps({'jobDetail':{'data':{'job':job}}})+';</script>'
  self.assertEqual(ups_opening_pay(doc(),'test-id'),(21.0,'$21.00/hour'))
  for changes in [{'jobId':'other'},{'country':'Canada'},{'openingPayRate':'$21'},{'openingPayRate':'$0/hour'},{'openingPayRate':'$21/hour plus bonus'}]:self.assertIsNone(ups_opening_pay(doc(**changes),'test-id'))
 def test_ups_current_search_uses_posting_date_and_real_route_id(self):
  req='1ece6f35-c3ec-40e5-acc6-5546a27d1eae';cl=Mock(host='www.jobs-ups.com')
  payload={'eagerLoadRefineSearch':{'totalHits':200,'data':{'jobs':[{'jobId':req,'title':'Synthetic Driver Helper','country':'United States of America','postedDate':'2026-11-13','dateCreated':'2025-01-01'}]}}}
  cl.get.return_value=(200,'<script>phApp.ddo = '+json.dumps(payload)+';</script>')
  self.assertEqual(public_search(cl,Mock()),{req:'https://www.jobs-ups.com/us/en/job/'+req+'/Synthetic-Driver-Helper'})
  self.assertEqual(cl.discovery_dates[req],'2026-11-13');self.assertTrue(cl.discovery_limited)
 def test_ups_canonical_global_id_and_search_uuid_refer_to_same_posting(self):
  req='a60ee55e-ca1a-45cc-869d-d81b579f39f8';raw='https://www.jobs-ups.com/us/en/job/'+req+'/Synthetic-Helper'
  canonical='https://www.jobs-ups.com/us/en/job/UPBUPSGLOBAL'+req.replace('-','').upper()+'EXTERNALENUS/Synthetic-Helper'
  self.assertEqual(c.posting_key(raw),c.posting_key(canonical))
  source={'@type':'JobPosting','title':'Synthetic Helper','datePosted':'2026-11-13','employmentType':'part_time','description':'Role description.','jobLocation':{'address':{'addressCountry':'United States of America','addressRegion':'Virginia','addressLocality':'Reston'}}}
  doc='<link rel="canonical" href="'+canonical+'"><script type="application/ld+json">'+json.dumps(source)+'</script>'
  with patch.dict(c.SOURCES,{'ups':('www.jobs-ups.com','Transportation')}):
   job=c.normalize_posting(doc,raw,'ups',NOW);self.assertEqual(job['identifierType'],'posting-id');self.assertEqual(job['requisitionId'],req);self.assertEqual(job['employmentType'],'Part-time')
 def test_ups_workday_requisition_requires_exact_live_application_and_uses_earliest_date(self):
  req='R26045520'
  title='Synthetic Driver'
  apply='https://hcmportal.wd5.myworkdayjobs.com/Search/job/Test-City/Synthetic-Driver_'+req+'/apply'
  canonical='https://www.jobs-ups.com/us/en/job/UPBUPSGLOBAL'+req+'EXTERNALENUS/Synthetic-Driver'
  route='https://www.jobs-ups.com/us/en/job/'+req+'/Synthetic-Driver'
  row={'jobId':req,'reqId':req,'title':title,'applyUrl':apply,'country':'United States',
       'postedDate':'2026-11-12T00:00:00.000+0000'}
  search='<script>phApp.ddo = '+json.dumps({'eagerLoadRefineSearch':{'totalHits':1,'data':{'jobs':[row]}}})+';</script>'
  role={'@type':'JobPosting','title':title,'identifier':{'value':req},'hiringOrganization':{'name':'UPS'},
        'datePosted':'2026-11-14','description':'Verified driving duties.',
        'jobLocation':{'address':{'addressCountry':'US','addressRegion':'MI','addressLocality':'Test City'}}}
  detail=(f'<link rel="canonical" href="{canonical}"><script type="application/ld+json">{json.dumps(role)}</script>'
          '<script>phApp.ddo = '+json.dumps({'jobDetail':{'data':{'job':row}}})+';</script>')
  linked={**role,'datePosted':'2026-11-11'}
  application=(f'<meta property="og:url" content="{apply}"><script type="application/ld+json">{json.dumps(linked)}</script>'
               '<script>window.workday = {tenant: "hcmportal", siteId: "Search", appName: "cxs", isExternal: true, postingAvailable: true};</script>')
  client=Mock(host='www.jobs-ups.com',ups_application_client=None)
  client.get.return_value=(200,search)
  self.assertEqual(public_search(client,Mock()),{req:route})
  client.get.return_value=(200,detail)
  app=Mock();app.get.return_value=(200,application)
  factory=Mock(return_value=app)
  _, data=public_fetch(client,route,factory)
  result=c.normalize_posting(data,route,'ups',NOW)
  self.assertEqual((result['url'],result['requisitionId'],result['postedAt']),(canonical,req,'2026-11-11'))
  self.assertEqual(c.posting_key(canonical),c.posting_key(route))
  factory.assert_called_once_with('hcmportal.wd5.myworkdayjobs.com')
  app.get.assert_called_once_with(apply)
  app.get.return_value=(200,application.replace('postingAvailable: true','postingAvailable: false'))
  with self.assertRaisesRegex(ValueError,'same open requisition'):public_fetch(client,route,factory)
  app.get.reset_mock()
  client.get.return_value=(200,detail.replace('hcmportal.wd5.myworkdayjobs.com','tenant.example'))
  with self.assertRaisesRegex(ValueError,'Conflicting UPS'):public_fetch(client,route,factory)
  app.get.assert_not_called()

 def test_reviewed_policy_redirect_does_not_allow_foreign_job_redirects(self):
  redirect=c.RestrictedRedirect('careers.salesforce.com');target='https://www.salesforce.com/404/'
  req=c.urllib.request.Request('https://careers.salesforce.com/robots.txt')
  self.assertEqual(redirect.redirect_request(req,None,301,'Moved',{},target).full_url,target)
  for url in ['https://careers.salesforce.com/en/jobs/123/role','https://careers.salesforce.com/']:
   with self.assertRaises(ValueError):redirect.redirect_request(c.urllib.request.Request(url),None,301,'Moved',{},target)
  with self.assertRaises(ValueError):redirect.redirect_request(req,None,301,'Moved',{},'https://other.example/robots.txt')
 def test_amazon_search_is_bounded_us_only_and_uses_real_posting_dates(self):
  cl=Mock(host='www.amazon.jobs');cl.get.return_value=(200,json.dumps({'error':None,'hits':200,'jobs':[record(),record(id_icims='999',job_path='/en/jobs/999/foreign',country_code='IND'),record(id_icims='OTHER')]}))
  self.assertEqual(public_search(cl,Mock()),{'12345':URL});self.assertEqual(cl.discovery_dates['12345'],'2026-11-14');self.assertTrue(cl.discovery_limited)
  self.assertEqual(c.urllib.parse.parse_qs(c.urllib.parse.urlsplit(cl.get.call_args.args[0]).query),
                   {'sort':['recent'],'result_limit':['20'],'country':['USA']})
 def test_oracle_company_limits_search_to_us_before_pagination(self):
  cl=Mock(host='careers.oracle.com')
  details=Mock()
  details.get.return_value=(200,json.dumps({'items':[{
      'SiteNumber':'CX_45001','TotalJobsCount':2,
      'requisitionList':[{'Id':'123','PrimaryLocationCountry':'US','PostedDate':'2026-11-14'},
                         {'Id':'999','PrimaryLocationCountry':'CA'}],
  }]}))
  self.assertEqual(public_search(cl,Mock(return_value=details)),
                   {'123':'https://careers.oracle.com/en/sites/jobsearch/job/123'})
  query=c.urllib.parse.parse_qs(c.urllib.parse.urlsplit(details.get.call_args.args[0]).query)
  self.assertEqual(query['finder'],
                   ['findReqs;siteNumber=CX_45001,limit=20,offset=0,sortBy=POSTING_DATES_DESC,location=United States'])
 def test_bank_of_america_uses_same_host_search_when_sitemap_has_no_job_links(self):
  base='https://careers.bankofamerica.com'
  cl=Mock(host='careers.bankofamerica.com')
  cl.robots.site_maps.return_value=[base+'/sitemap_index.xml']
  cl.get.side_effect=[
      (200,'<sitemapindex><sitemap><loc>https://careers-sit1.bankofamerica.com/sitemap_main.xml</loc></sitemap></sitemapindex>'),
      (200,'<a href="/en-us/job-detail/26043991/example">Synthetic role</a>'
           '<a href="https://example.com/en-us/job-detail/26043992/other">Unverified role</a>'),
  ]
  self.assertEqual(c.discover(cl),{'26043991':base+'/en-us/job-detail/26043991/example'})
  self.assertTrue(cl.discovery_limited)
  self.assertEqual(cl.get.call_args.args[0],base+'/en-us/job-search.html?ref=search&search=getAllJobs&rows=10&start=0')
 def test_amazon_existing_job_id_lookup_and_page_identity_are_verified(self):
  cl=Mock(host='www.amazon.jobs');cl.amazon_records={};cl.get.side_effect=[(200,page()),(200,json.dumps({'jobs':[record()],'error':None}))]
  status,body=public_fetch(cl,URL,Mock());self.assertIn('base_query=12345',cl.get.call_args.args[0])
  with patch.dict(c.SOURCES,{'amazon':('www.amazon.jobs','Consumer Discretionary')}):
   job=c.normalize_posting(body,URL,'amazon',NOW)
   self.assertEqual(job['postedAt'],'2026-11-14');self.assertEqual(job['arrangement'],'unknown');self.assertEqual(job['remoteScope'],'unknown');self.assertEqual(job['identifierType'],'posting-id')
 def test_amazon_never_fills_missing_identity_or_date_and_preserves_404(self):
  cl=Mock(host='www.amazon.jobs');cl.amazon_records={'12345':record()};cl.get.return_value=(200,page(title='Another role'))
  with self.assertRaises(ValueError):public_fetch(cl,URL,Mock())
  cl.get.return_value=(404,'');self.assertEqual(public_fetch(cl,URL,Mock()),(404,''))
  cl.get.return_value=(200,page());cl.amazon_records={'12345':record(posted_date='unknown')}
  status,body=public_fetch(cl,URL,Mock())
  with patch.dict(c.SOURCES,{'amazon':('www.amazon.jobs','Consumer Discretionary')}):
   with self.assertRaises(ValueError):c.normalize_posting(body,URL,'amazon',NOW)
 def test_amazon_migration_checks_only_the_same_id_on_the_official_destination(self):
  target='https://atoz.amazon/en-us/jobs/job/12345'
  redirect=c.RestrictedRedirect('www.amazon.jobs')
  request=c.urllib.request.Request(URL)
  with self.assertRaisesRegex(AmazonPostingMoved,target):
   redirect.redirect_request(request,None,301,'Moved',{},target)
  origin_fragment='#origurl='+c.urllib.parse.quote(URL,safe='')
  with self.assertRaises(AmazonPostingMoved) as moved:
   redirect.redirect_request(request,None,301,'Moved',{},target+origin_fragment)
  self.assertEqual(str(moved.exception),target)
  for wrong in [target.replace('12345','12346'),target+'?redirect=other',target+'#origurl=https://other.example',
                target.replace('atoz.amazon','example.com'),target.replace('https:','http:')]:
   with self.assertRaises(ValueError) as error:
    redirect.redirect_request(request,None,301,'Moved',{},wrong)
   self.assertNotIsInstance(error.exception,AmazonPostingMoved)
  with self.assertRaises(ValueError) as error:
   redirect.redirect_request(c.urllib.request.Request('https://www.amazon.jobs/robots.txt'),None,301,'Moved',{},target)
  self.assertNotIsInstance(error.exception,AmazonPostingMoved)

 def test_amazon_migration_requires_public_role_identity_and_apply_action(self):
  target='https://atoz.amazon/en-us/jobs/job/12345'
  title='Synthetic support engineer'
  timestamp='2026-11-14T10:00:00Z'
  details={'id':'12345','title':title,'company':'Amazon','isPostedExternally':True,'postedDate':timestamp}
  state={'loaderData':{'role':{'jobId':'12345','jobDetails':{'job':details}}}}
  posting={'@type':'JobPosting','identifier':{'value':'12345'},'title':title,'datePosted':timestamp,
           'hiringOrganization':{'name':'Amazon'},'description':'Role duties.',
           'jobLocation':[{'address':{'addressCountry':'US','addressRegion':'CA','addressLocality':'Test City'}}]}
  body=(f'<link rel="canonical" href="{target}"><meta property="og:url" content="{target}">'
        f'<h1>{title}</h1><button>Apply now</button>'
        f'<script type="application/ld+json">{json.dumps(posting)}</script>'
        f'<script>window.__SSR_DATA__={json.dumps(state)};</script>')
  source=Mock(host='www.amazon.jobs',amazon_atoz_client=None,amazon_records={'12345':record(company_name='Amazon')})
  source.get.side_effect=AmazonPostingMoved(target)
  destination=Mock();factory=Mock(return_value=destination)
  destination.get.return_value=(200,body)
  _, payload=public_fetch(source,URL,factory)
  job=c.normalize_posting(payload,URL,'amazon',NOW)
  self.assertEqual((job['url'],job['requisitionId'],job['postedAt']),(URL,'12345','2026-11-14'))
  factory.assert_called_once_with('atoz.amazon')
  for invalid in [body.replace('Apply now','Saved'),body.replace('isPostedExternally": true','isPostedExternally": false'),
                  body.replace('2026-11-14','2026-11-15'),body.replace('atoz.amazon','wrong.example')]:
   destination.get.return_value=(200,invalid)
   with self.assertRaises(ValueError):public_fetch(source,URL,factory)
  destination.get.return_value=(404,'')
  with self.assertRaisesRegex(ValueError,'unavailable'):public_fetch(source,URL,factory)
  factory.assert_called_once_with('atoz.amazon')

 def test_amazon_title_whitespace_is_not_a_different_posting(self):
  cl=Mock(host='www.amazon.jobs');cl.amazon_records={'12345':record(title='Synthetic support engineer ')};cl.get.return_value=(200,page())
  status,body=public_fetch(cl,URL,Mock());self.assertEqual(json.loads(body)['amazonPosting']['title'],'Synthetic support engineer')
 def test_amazon_location_pay_periods_and_multiple_bands_remain_distinct(self):
  location=[{'city':'Test City','state':'California'}];label='The base salary range for this position is listed below.\n'
  salary,pay=c.extract_published_pay(label+'USA, CA, Test City - 33.26 - 49.51 USD hourly',location,'amazon')
  self.assertEqual(salary['period'],'hour');self.assertEqual(salary['min'],33.26)
  salary,pay=c.extract_published_pay(label+'USA, CA, Test City - 80,000 - 120,000 USD annually',location,'amazon');self.assertEqual(salary['period'],'year')
  salary,pay=c.extract_published_pay(label+'USA, CA, Test City - 80,000 - 120,000 USD annually\nUSA, WA, Other City - 90,000 - 140,000 USD annually',location,'amazon');self.assertIsNone(salary);self.assertIn('Other City',pay['text'])
 def test_costco_search_prioritizes_posted_date_not_sitemap_changes(self):
  cl=Mock(host='careers.costco.com');cl.get.return_value=(200,json.dumps({'totalCount':19000,'jobs':[{'data':{'req_id':'123','slug':'123','country':'United States','posted_date':'2026-11-12'}},{'data':{'req_id':'456','slug':'789','country':'United States'}}]}))
  self.assertEqual(public_search(cl,Mock()),{'123':'https://careers.costco.com/jobs/123'});self.assertEqual(cl.discovery_dates['123'],'2026-11-12');self.assertTrue(cl.discovery_limited)
  self.assertIn('posted_date',cl.get.call_args.args[0])
 def test_costco_explicit_hourly_range_supports_pay_filter_but_year_bands_do_not(self):
  loc=[{'city':'Test City','state':'Washington'}]
  salary,pay=c.extract_published_pay('Salary Range: $21.00/hr - $32.90/hr',loc,'costco');self.assertEqual(salary['period'],'hour');self.assertEqual(salary['min'],21)
  salary,pay=c.extract_published_pay('Salary Range: 1st year intern $25/hr',loc,'costco');self.assertIsNone(salary)
if __name__=='__main__':unittest.main()
