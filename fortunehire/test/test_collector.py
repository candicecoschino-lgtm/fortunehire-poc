"""Synthetic lifecycle fixtures: never published as real jobs."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import copy
import json
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock, MagicMock, patch
import collect_jobs as c

NOW=datetime(2026,11,13,15,tzinfo=timezone.utc)
URL='https://jobs.boeing.com/job/test-city/test-engineer/185/12345'


def body(**changes):
    j={'@type':'JobPosting','title':'Synthetic lifecycle test','identifier':{'value':'TEST-1'},'url':URL,'datePosted':'2026-11-12','description':'<p>This position is expected to be 100% onsite.</p>','jobLocation':[{'address':{'addressCountry':'US','addressRegion':'FL','addressLocality':'Test City'}}]}
    j.update(changes)
    return '<script type="application/ld+json">'+json.dumps(j)+'</script>'


class CollectorTests(unittest.TestCase):
    def test_deel_requires_exact_overview_identity_and_remote_evidence(self):
        req = "10000000-0000-0000-0000-000000000001"
        url = f"https://jobs.deel.com/deel/job-details/{req}/overview"
        title = "Synthetic Deel role"
        posting = {
            "id": req, "jobId": "internal", "title": title,
            "job": {"id": "internal", "workArrangementEnum": "REMOTE"},
        }
        html = body(
            url=url, title=title, identifier={"value": req}, hiringOrganization={"name": "Deel"},
            jobLocation=[{"address": {"addressLocality": "United States"}}],
            description="Eligible candidates must be based in the Pacific time zone.",
        ) + f'<link rel="canonical" href="{url}">' + (
            "<script>self.__next_f.push(" + json.dumps([1, json.dumps({"jobPosting": posting})]) + ")</script>"
        )
        job = c.normalize_posting(html, url, "deel", NOW)
        self.assertEqual(job["requisitionId"], req)
        self.assertEqual(job["arrangement"], "remote")
        self.assertEqual(job["remoteScope"], "unknown")
        self.assertIsNone(c.normalize_posting(html.replace("United States", "Canada"), url, "deel", NOW))
        with self.assertRaisesRegex(ValueError, "Conflicting Deel overview identity"):
            c.normalize_posting(html.replace('"name": "Deel"', '"name": "Unaffiliated"'), url, "deel", NOW)
        for path in ("application", "overview?utm=example", "overview#apply"):
            with self.assertRaises(ValueError):
                c.job_url(url.removesuffix("overview") + path, c.deel.HOST)

        denied = Mock(side_effect=c.SourceError("Deel security challenge"))
        retained, state, report = c.reconcile("deel", [job], {}, {}, denied, NOW + timedelta(hours=1))
        self.assertEqual(retained, [job])
        self.assertFalse(state["missing"])
        self.assertEqual(len(report["errors"]), 1)
        missing, state, _ = c.reconcile("deel", [job], {}, {}, lambda _: (404, ""), NOW + timedelta(hours=1))
        self.assertTrue(missing[0]["postingUnavailable"])
        closed, _, _ = c.reconcile("deel", missing, state, {}, lambda _: (404, ""), NOW + timedelta(hours=7))
        self.assertEqual(closed[0]["status"], "closed")

    def test_abbott_locale_switch_keeps_original_date_with_same_role(self):
        prefix = 'https://www.jobs.abbott'
        role = '/job/31160508/Clinical-Associate'
        prior = {'companyId':'abbott', 'id':'abbott-31160508', 'requisitionId':'31160508',
                 'status':'reviewed', 'title':'Clinical Associate', 'locations':[{'state':'Florida'}],
                 'postedAt':'2026-11-24', 'originalPostedAt':'2026-11-20',
                 'url':prefix+'/global/fr'+role, 'functionContext':{'duties':['French copy']}}
        latest = {key:value for key,value in prior.items() if key != 'originalPostedAt'}
        latest.update(url=prefix+'/us/en'+role, functionContext={'duties':['English copy']})
        c.preserve_original_search_date(prior, latest)
        self.assertEqual(latest.pop('originalPostedAt'), '2026-11-20')
        other = {**latest, 'url':prefix+'/us/en/job/31160509/Clinical-Associate'}
        c.preserve_original_search_date(prior, other)
        self.assertNotIn('originalPostedAt', other)
        c.preserve_original_search_date({**prior, 'status':'closed'}, latest)
        self.assertNotIn('originalPostedAt', latest)

    def test_refresh_preserves_earlier_search_date_for_the_same_active_role(self):
        previous = c.normalize_posting(body(datePosted='2026-11-06'), URL, 'boeing', NOW)
        refreshed = body(datePosted='2026-11-12')
        jobs, state, report = c.reconcile('boeing', [previous], {}, {}, lambda _: (200, refreshed), NOW)
        self.assertFalse(report['errors'])
        self.assertEqual(jobs[0]['postedAt'], '2026-11-12')
        self.assertEqual(jobs[0]['originalPostedAt'], '2026-11-06')
        next_jobs, _, _ = c.reconcile('boeing', jobs, state, {}, lambda _: (200, refreshed), NOW)
        self.assertEqual(next_jobs[0]['originalPostedAt'], '2026-11-06')
        revived, _, _ = c.reconcile('boeing', [{**jobs[0], 'status':'closed'}], state,
                                     {c.posting_key(URL):URL}, lambda _: (200, refreshed), NOW)
        self.assertNotIn('originalPostedAt', revived[0])

    def test_cencora_uses_matching_original_post_date_and_keeps_it_on_refresh(self):
        url = 'https://careers.cencora.com/us/en/job/R2617265/example'
        now = datetime(2026, 11, 27, 15, tzinfo=timezone.utc)
        structured = body(url=url, identifier={'value':'R2617265'}, datePosted='2026-11-27')
        detail = {'jobDetail':{'data':{'job':{
            'jobRequisitionId':'R2617265', 'postedDate':'2026-11-19T00:00:00.000+0000',
            'dateCreated':'2026-10-21T16:37:57.578+0000',
        }}}}
        raw = structured + '<script>phApp.ddo = ' + json.dumps(detail) + ';</script>'
        previous = c.normalize_posting(raw, url, 'cencora', now)
        self.assertEqual(previous['postedAt'], '2026-11-18')
        self.assertEqual(previous['reviewedAt'], '2026-11-27')
        refreshed, _, report = c.reconcile('cencora', [previous], {}, {},
                                           lambda _: (200, structured), now)
        self.assertFalse(report['errors'])
        self.assertEqual(refreshed[0]['postedAt'], '2026-11-18')
        unrelated = raw.replace('"jobRequisitionId": "R2617265"', '"jobRequisitionId": "R0000000"')
        self.assertEqual(c.normalize_posting(unrelated, url, 'cencora', now)['postedAt'], '2026-11-27')

    def test_fetch_error_never_reuses_previous_unavailable_job_body(self):
        a=c.normalize_posting(body(),URL,'boeing',NOW)
        other=URL.replace('12345','12346');b=c.normalize_posting(body(url=other,identifier={'value':'TEST-2'}),other,'boeing',NOW)
        def fetch(url):
            if url==URL:return 200,'This job is no longer available.'
            raise ValueError('Identity verification failed before response returned')
        jobs,state,report=c.reconcile('boeing',[a,b],{}, {},fetch,NOW)
        self.assertIn(a['id'],state['missing']);self.assertNotIn(b['id'],state['missing']);self.assertEqual(len(report['errors']),1)

    def client_without_network(self):
        client=c.Client.__new__(c.Client)
        client.host='jobs.boeing.com';client.delay=0;client.last=0
        client.robots=c.urllib.robotparser.RobotFileParser();client.robots.parse([])
        client.opener=Mock()
        return client

    def test_interrupted_download_retries_then_succeeds(self):
        client=self.client_without_network()
        response=MagicMock();response.__enter__.return_value.status=200
        response.__enter__.return_value.read.return_value=b'complete response'
        client.opener.open.side_effect=[c.http.client.IncompleteRead(b'partial'),response]
        with patch('collect_jobs.time.sleep'):
            self.assertEqual(client.get(URL),(200,'complete response'))
        self.assertEqual(client.opener.open.call_count,2)

    def test_retry_limit_and_access_denials(self):
        client=self.client_without_network()
        client.opener.open.side_effect=c.http.client.IncompleteRead(b'partial')
        with patch('collect_jobs.time.sleep'),self.assertRaises(c.SourceError): client.get(URL)
        self.assertEqual(client.opener.open.call_count,3)
        client=self.client_without_network()
        client.opener.open.side_effect=c.urllib.error.HTTPError(URL,403,'Denied',{},None)
        with patch('collect_jobs.time.sleep'),self.assertRaises(c.SourceError): client.get(URL)
        self.assertEqual(client.opener.open.call_count,1)

    def test_initial_import(self):
        jobs,state,r=c.reconcile('boeing',[],{}, {'12345':URL},lambda u:(200,body()),NOW)
        self.assertEqual(r['added'],1)
        self.assertEqual(jobs[0]['arrangement'],'on-site')
        self.assertEqual(jobs[0]['locations'][0]['state'],'Florida')

    def test_changed_title_updates_in_place_and_no_duplicates_on_repeat(self):
        old=c.normalize_posting(body(),URL,'boeing',NOW)
        out,state,r=c.reconcile('boeing',[old],{}, {'12345':URL},lambda u:(200,body(title='Changed synthetic title')),NOW)
        self.assertEqual(len(out),1);self.assertEqual(r['changed'],1)
        self.assertEqual(out[0]['title'],'Changed synthetic title')
        out,state,r=c.reconcile('boeing',out,state,{'12345':URL},lambda u:(200,body(title='Changed synthetic title')),NOW)
        self.assertEqual(len(out),1);self.assertEqual(r['added'],0);self.assertEqual(r['changed'],0)

    def test_absence_from_discovery_still_checks_existing_url(self):
        old=c.normalize_posting(body(),URL,'boeing',NOW)
        fetch=Mock(return_value=(200,body()))
        out,state,r=c.reconcile('boeing',[old],{}, {},fetch,NOW)
        fetch.assert_called_once_with(URL);self.assertEqual(out[0]['status'],'reviewed')

    def test_closed_only_after_two_missing_checks_six_hours_apart(self):
        old=c.normalize_posting(body(),URL,'boeing',NOW)
        out,state,r=c.reconcile('boeing',[old],{}, {},lambda u:(404,''),NOW)
        self.assertEqual(out[0]['status'],'reviewed')
        self.assertTrue(out[0]['postingUnavailable'])
        out,state,r=c.reconcile('boeing',out,state,{},lambda u:(410,''),NOW+timedelta(hours=7))
        self.assertEqual(out[0]['status'],'closed');self.assertEqual(r['closed'],1)

    def test_explicit_soft_closed_page_needs_two_checks(self):
        old=c.normalize_posting(body(),URL,'boeing',NOW)
        fetch=lambda u:(200,'<main>Sorry, this job is no longer available.</main>')
        out,state,r=c.reconcile('boeing',[old],{}, {},fetch,NOW)
        self.assertEqual(out[0]['status'],'reviewed');self.assertFalse(r['errors'])
        self.assertEqual(r['pendingClosureChecks'],1)
        out,state,r=c.reconcile('boeing',out,state,{},fetch,NOW+timedelta(hours=7))
        self.assertEqual(out[0]['status'],'closed')

    def test_canonical_slug_change_keeps_posting_identity(self):
        canonical=URL.replace('test-engineer','renamed-engineer')
        j=c.normalize_posting(body(url=canonical),URL,'boeing',NOW)
        self.assertEqual(j['url'],canonical);self.assertEqual(j['requisitionId'],'TEST-1')

    def test_missing_signal_clears_when_job_returns(self):
        old=c.normalize_posting(body(),URL,'boeing',NOW)
        out,state,r=c.reconcile('boeing',[old],{}, {},lambda u:(404,''),NOW)
        out,state,r=c.reconcile('boeing',out,state,{},lambda u:(200,body()),NOW+timedelta(hours=7))
        self.assertFalse(state['missing']);self.assertEqual(out[0]['status'],'reviewed')
        self.assertNotIn('postingUnavailable', out[0])

    def test_access_denial_or_bad_html_does_not_refresh_or_delete(self):
        old=c.normalize_posting(body(),URL,'boeing',NOW)
        for result in [(200,'<html>Maintenance</html>'),(503,'')]:
            out,state,r=c.reconcile('boeing',[old],{}, {},lambda u:result,NOW+timedelta(days=1))
            self.assertEqual(out,[old]);self.assertTrue(r['errors'])

    def test_new_unparseable_candidate_quarantined_without_publication(self):
        out,state,r=c.reconcile('boeing',[],{}, {'12345':URL},lambda u:(200,'<html>Unsupported format</html>'),NOW)
        self.assertFalse(out);self.assertFalse(r['errors']);self.assertTrue(r['warnings'])
        self.assertIn('12345',state['quarantined'])
        fetch=Mock(return_value=(200,body()))
        c.reconcile('boeing',[],state,{'12345':URL},fetch,NOW+timedelta(hours=1))
        fetch.assert_not_called()

    def test_citi_job_type_label_and_visible_changes_affect_hash(self):
        hybrid=c.normalize_posting(body()+'<h2>Job Type:</h2><span>Hybrid</span>',URL,'boeing',NOW)
        onsite=c.normalize_posting(body()+'<h2>Job Type:</h2><span>On-site</span>',URL,'boeing',NOW)
        self.assertEqual(hybrid['arrangement'],'hybrid');self.assertNotEqual(hybrid['sourceHash'],onsite['sourceHash'])

    def test_mass_closure_guard(self):
        jobs=[]
        for i in range(8):
            u=URL[:-5]+str(12345+i)
            jobs.append(c.normalize_posting(body(url=u,identifier={'value':'TEST-'+str(i)}),u,'boeing',NOW))
        state={'missing':{j['id']:NOW.isoformat() for j in jobs}}
        out,state,r=c.reconcile('boeing',jobs,state,{},lambda u:(404,''),NOW+timedelta(hours=7))
        self.assertTrue(all(j['status']=='reviewed' for j in out));self.assertTrue(r['errors'])

    def test_office_address_or_remote_title_does_not_invent_arrangement(self):
        j=c.normalize_posting(body(title='Remote synthetic title',description='Office benefits include hybrid options for some roles.'),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'unknown');self.assertEqual(j['eligibleStates'],[])
        self.assertIsNone(j['salary']);self.assertIsNone(j['travelRequired'])

    def test_explicit_remote_eligibility_and_labeled_hybrid(self):
        j=c.normalize_posting(body(jobLocationType='TELECOMMUTE',applicantLocationRequirements=[{'name':'Florida'}]),URL,'boeing',NOW)
        self.assertEqual(j['remoteScope'],'states');self.assertEqual(j['eligibleStates'],['Florida'])
        j=c.normalize_posting(body()+'<p>Remote Job: Hybrid</p>',URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'hybrid');self.assertEqual(j['remoteScope'],'unknown')

    def test_wrong_host_identity_or_incomplete_data_rejected(self):
        with self.assertRaises(ValueError): c.normalize_posting(body(),URL.replace('jobs.boeing.com','evil.example'),'boeing',NOW)
        with self.assertRaises(ValueError): c.normalize_posting(body(url='https://jobs.boeing.com/job/test/other/185/456'),URL,'boeing',NOW)
        with self.assertRaises(ValueError): c.normalize_posting(body(identifier={}),URL,'boeing',NOW)
        self.assertIsNone(c.normalize_posting(body(jobLocation=[{'address':{'addressCountry':'CA','addressRegion':'ON','addressLocality':'Toronto'}}]),URL,'boeing',NOW))

    def test_explicit_deadline_closes_job(self):
        j=c.normalize_posting(body(validThrough='2026-11-12',datePosted='2026-11-10'),URL,'boeing',NOW)
        self.assertEqual(j['status'],'closed')

    def test_deadline_before_posting_is_not_a_confirmed_closure(self):
        j=c.normalize_posting(body(validThrough='2026-10-08',datePosted='2026-11-12'),URL,'boeing',NOW)
        self.assertIsNone(j['closesAt']);self.assertEqual(j['status'],'reviewed')
        self.assertIn('predates',j['evidence']['deadline'])

    def test_description_deadline_and_employer_remote_statement(self):
        j=c.normalize_posting(body(description="You'll enjoy the flexibility to work remotely * from anywhere within the U.S. Applications for this position will be accepted until Nov. 12, 2026"),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'remote');self.assertEqual(j['remoteScope'],'nationwide')
        self.assertEqual(j['status'],'closed');self.assertEqual(j['closesAt'],'2026-11-12')

    def test_closed_job_can_reopen_on_positive_posting(self):
        old=c.normalize_posting(body(validThrough='2026-11-12'),URL,'boeing',NOW)
        out,state,r=c.reconcile('boeing',[old],{}, {'12345':URL},lambda u:(200,body()),NOW)
        self.assertEqual(len(out),1);self.assertEqual(out[0]['status'],'reviewed')

    def test_graph_and_ampersands(self):
        parsed=json.loads(c.Page(body(title='Research & Development')).scripts[0])
        wrapped='<script type="application/ld+json">'+json.dumps({'@graph':[parsed]})+'</script>'
        self.assertEqual(c.normalize_posting(wrapped,URL,'boeing',NOW)['title'],'Research & Development')

    def test_robot_rules_and_sitemap_validation(self):
        rp=c.urllib.robotparser.RobotFileParser();rp.parse(['User-agent: *','Disallow: /search-jobs/'])
        self.assertFalse(rp.can_fetch(c.UA,'https://jobs.boeing.com/search-jobs/results'))
        self.assertTrue(rp.can_fetch(c.UA,URL))
        client=Mock(host='jobs.boeing.com');client.robots=rp;client.get.return_value=(200,'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>'+URL+'</loc></url></urlset>')
        self.assertEqual(c.discover(client),{'12345':URL})
        client.get.return_value=(200,'<html>Maintenance</html>')
        with self.assertRaises(c.SourceError): c.discover(client)

    def test_no_location_pay_assumptions(self):
        base={'currency':'USD','value':{'minValue':20,'maxValue':30,'unitText':'HOUR'}}
        j=c.normalize_posting(body(baseSalary=base),URL,'boeing',NOW)
        self.assertEqual(j['salary']['scopeStates'],['Florida'])
        loc=[{'address':{'addressCountry':'US','addressRegion':'FL','addressLocality':'A'}},{'address':{'addressCountry':'US','addressRegion':'NY','addressLocality':'B'}}]
        self.assertIsNone(c.normalize_posting(body(baseSalary=base,jobLocation=loc),URL,'boeing',NOW)['salary'])

    def test_published_hourly_pay_is_extracted_and_updates(self):
        text='The hourly pay for this role will range from $18 - $32 per hour based on full-time employment.'
        j=c.normalize_posting(body(description=text),URL,'boeing',NOW)
        self.assertEqual(j['salary']['min'],18);self.assertEqual(j['salary']['period'],'hour')
        self.assertEqual(j['salary']['scopeStates'],['Florida'])
        changed=c.normalize_posting(body(description=text.replace('$18','$20')),URL,'boeing',NOW)
        self.assertEqual(changed['salary']['min'],20)
        self.assertNotEqual(j['sourceHash'],changed['sourceHash'])

    def test_hourly_unit_between_both_amounts(self):
        j=c.normalize_posting(body(description='Summary pay range $24.00/hr - $45.13/hr'),URL,'boeing',NOW)
        self.assertEqual(j['salary']['min'],24);self.assertEqual(j['salary']['max'],45.13)
        self.assertEqual(j['salary']['period'],'hour')

    def test_annual_pay_and_ambiguous_multiple_bands(self):
        text='The annual pay for this role will range from $90,000 - $120,000 per year.'
        j=c.normalize_posting(body(description=text),URL,'boeing',NOW)
        self.assertEqual(j['salary']['period'],'year');self.assertEqual(j['salary']['max'],120000)
        text='Summary pay range Level 2: $90,000 - $120,000\nSummary pay range Level 3: $110,000 - $140,000'
        # HTML paragraphs preserve independent published band labels.
        j=c.normalize_posting(body(description='<p>'+text.replace('\n','</p><p>')+'</p>'),URL,'boeing',NOW)
        self.assertIsNone(j['salary']);self.assertIn('$140,000',j['publishedPay']['text'])

    def test_citi_primary_pay_is_not_applied_to_secondary_state(self):
        locations=[{'city':'New York','state':'New York'},{'city':'Irving','state':'Texas'}]
        text='Primary Location:\nNew York New York United States\nPrimary Location Full Time Salary Range:\n$170,000.00 - $300,000.00'
        salary,published=c.extract_published_pay(text,locations,'citigroup')
        self.assertIsNone(salary);self.assertEqual(published['scopeStates'],['New York'])
        self.assertIn('$170,000.00',published['text']);self.assertIn('period',published['note'])

    def test_citi_primary_street_address_matches_listed_city(self):
        locations=[{'city':'Jersey City','state':'New Jersey'},{'city':'Tampa','state':'Florida'}]
        text='Primary Location:\n480 WASHINGTON BOULEVARD JERSEY CITY\nPrimary Location Full Time Salary Range:\n$250,000.00 - $500,000.00'
        salary,published=c.extract_published_pay(text,locations,'citigroup')
        self.assertEqual(published['scopeStates'],['New Jersey'])

    def test_reported_uhg_wording_extracts_pay_travel_and_national_remote(self):
        description="<p>You'll enjoy the flexibility to telecommute* from anywhere within the U.S.</p><p>This position is full-time (40 hours per week).</p><p>Must live in a location that can receive an approved internet connection.</p><p>The salary for this role will range from $112,700 - $193,200 annually based on full-time employment.</p>"
        j=c.normalize_posting(body(description=description)+'<div>Travel: Yes, 50 % of the Time</div>',URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'remote');self.assertEqual(j['remoteScope'],'nationwide')
        self.assertEqual(j['salary']['min'],112700);self.assertEqual(j['salary']['max'],193200)
        self.assertEqual(j['salary']['period'],'year');self.assertEqual(j['salary']['scopeStates'],[])
        self.assertTrue(j['travelRequired']);self.assertIn('50',j['travelNote'])
        self.assertEqual(j['employmentType'],'Full-time')

    def test_nationwide_phrase_with_actual_residency_restriction_stays_unknown(self):
        text="<p>You'll enjoy the flexibility to work remotely from anywhere within the U.S.</p><p>Must reside in California.</p>"
        j=c.normalize_posting(body(description=text),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'remote');self.assertEqual(j['remoteScope'],'unknown')

    def test_posting_window_exact_boundary_and_unknown_dates(self):
        for posted,expected in [('2026-10-30',True),('2026-10-29',False),('2026-11-14',False),(None,False)]:
            self.assertEqual(c.recent_posting({'postedAt':posted},NOW),expected)

    def test_old_posting_is_not_rejuvenated_by_successful_fetch(self):
        out,state,r=c.reconcile('boeing',[],{}, {'12345':URL},lambda u:(200,body(datePosted='2026-10-23')),NOW)
        self.assertEqual(out,[]);self.assertEqual(r['outsidePostingWindow'],1);self.assertFalse(r['errors'])
        old=c.normalize_posting(body(datePosted='2026-10-23'),URL,'boeing',NOW)
        fetch=Mock(return_value=(200,body()))
        out,state,r=c.reconcile('boeing',[old],{}, {},fetch,NOW)
        self.assertEqual(out,[]);fetch.assert_not_called()

    def test_multiple_job_url_formats_and_stable_keys(self):
        for url,key in [
            ('https://jobs.boeing.com/en/job/test-city/title/185/12345','12345'),
            ('https://jobs.boeing.com/us/en/job/JR-12345/test-title','JR-12345'),
            ('https://jobs.boeing.com/test-title/job/ABCD1234ABCD1234','ABCD1234ABCD1234')]:
            self.assertEqual(c.posting_key(url),key)
            j=c.normalize_posting(body(url=url),url,'boeing',NOW)
            self.assertEqual(j['requisitionId'],'TEST-1')

    def test_sitemap_index_deduplicates_locales_and_prefers_english(self):
        client=Mock(host='jobs.boeing.com');client.robots=None
        root='https://jobs.boeing.com/sitemap.xml';child='https://jobs.boeing.com/jobs.xml'
        fr='https://jobs.boeing.com/ca/fr/job/JR-12345/title'
        en='https://jobs.boeing.com/us/en/job/JR-12345/title'
        ns='http://www.sitemaps.org/schemas/sitemap/0.9'
        documents={root:'<sitemapindex xmlns="'+ns+'"><sitemap><loc>'+child+'</loc></sitemap><sitemap><loc>https://unrelated.example/jobs.xml</loc></sitemap></sitemapindex>',child:'<urlset xmlns="'+ns+'"><url><loc>'+fr+'</loc></url><url><loc>'+en+'</loc><lastmod>2026-11-12</lastmod></url></urlset>'}
        client.get.side_effect=lambda u:(200,documents[u])
        self.assertEqual(c.discover(client),{'JR-12345':en})
        self.assertEqual(client.get.call_count,2)

    def test_opaque_job_keys_can_be_imported_without_integer_conversion(self):
        url='https://jobs.boeing.com/test-role/job/ABCD1234'
        out,state,r=c.reconcile('boeing',[],{}, {'ABCD1234':url},lambda u:(200,body(url=url)),NOW)
        self.assertEqual(r['added'],1);self.assertEqual(len(out),1)

    def test_structured_country_remote_eligibility_and_restrictions(self):
        j=c.normalize_posting(body(jobLocationType='TELECOMMUTE',applicantLocationRequirements={'@type':'Country','name':'United States'}),URL,'boeing',NOW)
        self.assertEqual(j['remoteScope'],'nationwide')
        j=c.normalize_posting(body(jobLocationType='TELECOMMUTE',applicantLocationRequirements={'@type':'Country','name':'United States'},description='This remote role is not available in CA.'),URL,'boeing',NOW)
        self.assertEqual(j['remoteScope'],'unknown')

    def test_escaped_description_keeps_pay_period_unverified(self):
        description='&lt;p&gt;The base pay range for this role is $112,480.00 to $146,540.00.&lt;/p&gt;&lt;p&gt;The base salary range/hourly rate listed depends on experience.&lt;/p&gt;'
        j=c.normalize_posting(body(description=description),URL,'boeing',NOW)
        self.assertIsNone(j['salary'])
        self.assertIn('$112,480.00',j['publishedPay']['text'])
        self.assertNotIn('/ hour',j['publishedPay']['text'])

    def test_explicit_work_type_and_locale_identity(self):
        j=c.normalize_posting(body(description='&lt;p&gt;Work Type: Hybrid&lt;/p&gt;'),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'hybrid')
        self.assertEqual(c.posting_key('https://careers.elevancehealth.com/es-mx/title/job/ABC123__es-mx'),'ABC123')
        self.assertIn('%C3%A4',c.job_url('https://jobs.boeing.com/job/verkäufer/185/12345','jobs.boeing.com'))

    def test_employer_title_qualifier_does_not_invent_remote_eligibility(self):
        j=c.normalize_posting(body(title='Analyst - Fraud Operations (Remote)',description='Investigate fraud.'),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'remote')
        self.assertEqual(j['remoteScope'],'unknown')
        self.assertEqual(j['eligibleStates'],[])
        self.assertIn('Eligible states not verified',j['locationNote'])
        for title,expected in [('Remote Sensing Engineer','unknown'),('Engineer - Onsite','on-site'),('Director - Hybrid, Seattle','hybrid')]:
            self.assertEqual(c.normalize_posting(body(title=title,description='Role description.'),URL,'boeing',NOW)['arrangement'],expected)
        j=c.normalize_posting(body(title='Engineer (Remote)',description='Work Type: Hybrid'),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'hybrid')

    def test_role_remote_declaration_and_explicit_national_scope(self):
        j=c.normalize_posting(body(description='This is a remote role open to candidates located anywhere in the United States.'),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'remote');self.assertEqual(j['remoteScope'],'nationwide')
        for text in ['This is a virtual position.','This position will be remote.']:
            j=c.normalize_posting(body(description=text),URL,'boeing',NOW)
            self.assertEqual(j['arrangement'],'remote');self.assertEqual(j['remoteScope'],'unknown')
        for text in ['We use a virtual assistant for recruiting.','Build hybrid cloud and remote access services.','Employees may meet remotely for interviews.','We prefer onsite work unless a team is designated virtual.']:
            self.assertEqual(c.normalize_posting(body(description=text),URL,'boeing',NOW)['arrangement'],'unknown')

    def test_structured_remote_location_label_does_not_invent_states(self):
        locations=[{'address':{'addressCountry':'US','addressRegion':'VA','addressLocality':'Reston'}},{'address':{'addressCountry':'Remote'}}]
        j=c.normalize_posting(body(description='Job description.',jobLocation=locations),URL,'boeing',NOW)
        self.assertEqual(j['arrangement'],'remote');self.assertEqual(j['remoteScope'],'unknown')
        self.assertEqual(j['eligibleStates'],[])

    def test_role_office_and_virtual_schedule_is_hybrid(self):
        for text in ['This is a Chicago-based, hybrid role requiring 2-3 days in office.','Location: This role requires associates to be in-office 3 days per week, combining office engagement with the autonomy of virtual work.']:
            self.assertEqual(c.normalize_posting(body(description=text),URL,'boeing',NOW)['arrangement'],'hybrid')
        self.assertEqual(c.normalize_posting(body(description='This role requires associates to be in-office 3 days per week.'),URL,'boeing',NOW)['arrangement'],'unknown')

    def test_remote_discovery_hint_is_bounded_and_not_classification(self):
        urls={str(i):'https://jobs.boeing.com/job/test/general/185/'+str(i) for i in range(100,110)}
        remote='https://jobs.boeing.com/job/test/remote-engineer/185/1';urls['1']=remote
        checked=[]
        def fetch(url):
            checked.append(url)
            return 200,body(url=url,identifier={'value':url.rsplit('/',1)[-1]},description='Role description.')
        jobs,state,report=c.reconcile('boeing',[],{},urls,fetch,NOW,max_new=4)
        self.assertEqual(len(checked),4);self.assertIn(remote,checked)
        self.assertTrue(all(j['arrangement']=='on-site' and j['arrangementBasis']=='listed-location' for j in jobs))

    def test_plural_routes_have_stable_noncolliding_keys(self):
        first='https://corporate.target.com/jobs/w06/25/designer'
        second='https://corporate.target.com/jobs/w06/25/different-designer'
        self.assertEqual(c.job_url(first,'corporate.target.com'),first)
        self.assertNotEqual(c.posting_key(first),c.posting_key(second))
        self.assertEqual(c.posting_key('https://search-careers.gm.com/en/jobs/jr-123/engineer/'),'jr-123')
        with self.assertRaises(ValueError): c.job_url('https://jobs.boeing.com/jobs/','jobs.boeing.com')

    def test_address_array_and_explicit_remote_state_scope(self):
        j=c.normalize_posting(body(jobLocation={'address':[{'addressCountry':'US','addressRegion':'IN','addressLocality':'Roanoke'}]}),URL,'boeing',NOW)
        self.assertEqual(j['locations'],[{'city':'Roanoke','state':'Indiana'}])
        j=c.normalize_posting(body(jobLocationType='TELECOMMUTE',applicantLocationRequirements={'@type':'Country','name':'United States of America'},jobLocation={'address':{'addressCountry':'US','addressRegion':'AZ','addressLocality':'Remote-AZ'}}),URL,'boeing',NOW)
        self.assertEqual(j['remoteScope'],'states');self.assertEqual(j['eligibleStates'],['Arizona'])

    def test_reviewed_target_deadline_format(self):
        with patch.dict(c.SOURCES,{'target':('corporate.target.com','Retail')}):
            url='https://corporate.target.com/jobs/w06/25/test'
            j=c.normalize_posting(body(url=url,validThrough='11/12/2026'),url,'target',NOW)
            self.assertEqual(j['closesAt'],'2026-11-12');self.assertEqual(j['status'],'closed')

    def test_reviewed_centene_pay_and_gm_work_policy(self):
        salary,published=c.extract_published_pay('Pay Range: $100,000.00 - $150,000.00 per year',[{'city':'Remote-AZ','state':'Arizona'}],'centene')
        self.assertEqual(salary['period'],'year');self.assertEqual(salary['min'],100000)
        self.assertEqual(salary['scopeStates'],['Arizona'])
        with patch.dict(c.SOURCES,{'general-motors':('search-careers.gm.com','Automotive')}):
            url='https://search-careers.gm.com/en/jobs/jr-123/engineer'
            j=c.normalize_posting(body(url=url,description='Duties. Hybrid Work Policy - 3 days In-office, 2days remote - Must report to local office.'),url,'general-motors',NOW)
            self.assertEqual(j['arrangement'],'hybrid')

    def test_gm_categorized_roles_and_target_flex_are_explicit(self):
        cases=[('general-motors','search-careers.gm.com','This role is categorized as hybrid.','hybrid'),('general-motors','search-careers.gm.com','On-site 5x days per week, Mountain View, CA','on-site'),('target','corporate.target.com','This position will operate as a Hybrid/Flex for Your Day work arrangement based on business needs.','hybrid'),('target','corporate.target.com','This position may be considered for a Remote or Hybrid work arrangement.','unknown')]
        for company,host,description,expected in cases:
            with patch.dict(c.SOURCES,{company:(host,'Test sector')}):
                url='https://'+host+'/jobs/test-id/test-role'
                self.assertEqual(c.normalize_posting(body(url=url,description=description),url,company,NOW)['arrangement'],expected)

    def test_missing_schema_url_requires_matching_canonical_page(self):
        document=body(url=None)+'<link rel="canonical" href="'+URL+'">'
        self.assertEqual(c.normalize_posting(document,URL,'boeing',NOW)['url'],URL)
        with self.assertRaises(ValueError): c.normalize_posting(body(url=None),URL,'boeing',NOW)


if __name__=='__main__': unittest.main()
