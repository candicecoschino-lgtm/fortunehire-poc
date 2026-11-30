"""Location-based defaults are disclosed and never override stated work models."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import collect_jobs as c
from location_worksite import use_listed_location,apply_location_policy,apply_publication_policy,LOCATION_REASON
from test_collector import body,URL,NOW

class LocationWorksiteTests(unittest.TestCase):
 def test_multiple_offices_preserve_every_location_and_real_dates(self):
  old={'arrangement':'unknown','locations':[{'city':'Austin','state':'Texas'},{'city':'Raleigh','state':'North Carolina'}],'evidence':{'arrangement':''},'postedAt':'2026-11-12','reviewedAt':'2026-11-13','sourceHash':'unchanged'}
  new=apply_publication_policy([old])[0]
  self.assertEqual(new['arrangement'],'on-site')
  for key in ('locations','evidence','postedAt','reviewedAt','sourceHash'):self.assertEqual(new[key],old[key])
  self.assertEqual(apply_publication_policy([new]),[new])
 def test_all_remote_labels_contribute_states_without_adding_office_states(self):
  old={'arrangement':'remote','remoteScope':'states','eligibleStates':['California'],'locations':[{'city':'Remote','state':'California'},{'city':'Chicago Metro - Remote','state':'Illinois'},{'city':'Work at Home','state':'Virginia'},{'city':'Remote-TX','state':'Texas'},{'city':'Phoenix','state':'Arizona'}]}
  new=apply_location_policy(old)
  self.assertEqual(new['eligibleStates'],['California','Illinois','Texas','Virginia'])
  self.assertEqual(old['eligibleStates'],['California'])
  self.assertEqual(apply_location_policy({**old,'remoteScope':'nationwide','eligibleStates':[]})['remoteScope'],'nationwide')
 def test_home_location_labels_do_not_become_offices(self):
  for city in ['Work At Home','Work\u00a0at Home','Work From Home','Home Office']:
   self.assertFalse(use_listed_location('unknown',[{'city':city,'state':'Florida'}]))
 def test_city_and_state_supply_the_user_selected_onsite_default(self):
  j=apply_location_policy(c.normalize_posting(body(description='Role responsibilities and qualifications.'),URL,'boeing',NOW))
  self.assertEqual(j['arrangement'],'on-site');self.assertEqual(j['arrangementBasis'],'listed-location')
  self.assertEqual(j['evidence']['arrangement'],'');self.assertEqual(j['arrangementNote'],LOCATION_REASON)
  self.assertEqual(j['postedAt'],'2026-11-12');self.assertEqual(j['locations'],[{'city':'Test City','state':'Florida'}])
 def test_explicit_work_arrangements_are_never_replaced_by_the_default(self):
  for description,expected in [('This is a remote role.','remote'),('This is a hybrid role.','hybrid'),('This position is expected to be 100% onsite.','on-site')]:
   j=apply_location_policy(c.normalize_posting(body(description=description),URL,'boeing',NOW))
   self.assertEqual(j['arrangement'],expected);self.assertNotIn('arrangementBasis',j)
 def test_remote_placeholders_state_only_and_conflicting_evidence_do_not_become_onsite(self):
  for city in ['Remote','Remote - TX','Multiple Locations','Various Cities','Nationwide','Virtual','United States','Florida','Unknown','']:
   self.assertFalse(use_listed_location('unknown',[{'city':city,'state':'Florida'}]))
  self.assertFalse(use_listed_location('unknown',[{'city':'Miami','state':'Florida'}],'Conflicting employer work settings'))
  self.assertFalse(use_listed_location('unknown',[]))
 def test_existing_hybrid_and_remote_evidence_stays_authoritative(self):
  locations=[{'city':'Miami','state':'Florida'}]
  for arrangement in ['hybrid','remote','on-site']:self.assertFalse(use_listed_location(arrangement,locations))
 def test_new_york_city_is_a_real_city_even_though_it_matches_the_state_name(self):
  self.assertTrue(use_listed_location('unknown',[{'city':'New York','state':'New York'}]))
 def test_literal_remote_location_is_not_an_office_or_nationwide_eligibility(self):
  old={'companyId':'cencora','arrangement':'unknown','locations':[{'city':'Remote','state':'Florida'},{'city':'Philadelphia','state':'Pennsylvania'}],'locationNote':'Remote, Florida; Philadelphia, Pennsylvania','evidence':{'arrangement':''},'reviewedAt':'2026-11-12'}
  job=apply_location_policy(old)
  self.assertEqual(job['arrangement'],'remote');self.assertEqual(job['eligibleStates'],['Florida']);self.assertEqual(job['remoteScope'],'states');self.assertEqual(job['reviewedAt'],old['reviewedAt'])
  self.assertEqual(old['arrangement'],'unknown')
  self.assertEqual(apply_location_policy({**old,'companyId':'salesforce'})['arrangement'],'unknown')
 def test_work_at_home_location_is_remote_only_in_named_states(self):
  for city in ['Work At Home','Work\u00a0at Home']:
   old={'companyId':'cvs-health','arrangement':'unknown','remoteScope':'unknown','eligibleStates':[],'locations':[{'city':city,'state':'Michigan'},{'city':city,'state':'Ohio'}],'locationNote':'Employer-listed locations','evidence':{'arrangement':''},'postedAt':'2026-11-12','reviewedAt':'2026-11-13'}
   new=apply_location_policy(old)
   self.assertEqual(new['arrangement'],'remote')
   self.assertEqual(new['remoteScope'],'states')
   self.assertEqual(new['eligibleStates'],['Michigan','Ohio'])
   self.assertEqual((new['postedAt'],new['reviewedAt']),(old['postedAt'],old['reviewedAt']))
   self.assertEqual(apply_location_policy(new),new)
 def test_ambiguous_remote_hybrid_options_stay_unresolved(self):
  j=apply_location_policy(c.normalize_posting(body(description='This position may be considered for a Remote or Hybrid work arrangement.'),URL,'boeing',NOW))
  self.assertEqual(j['arrangement'],'unknown');self.assertTrue(j['arrangementReviewRequired'])

 def test_centene_role_specific_hybrid_overrides_telecommute_metadata(self):
  url='https://jobs.centene.com/us/en/jobs/1234567/synthetic-care-manager'
  remote={'address':{'addressCountry':'US','addressRegion':'TX','addressLocality':'Remote-TX'}}
  prose='Key Details: Hybrid role working 3 days in the field and 2 days remotely from home. Dallas County is the Service Delivery Area.'
  job=c.normalize_posting(body(url=url, description=prose, jobLocationType='TELECOMMUTE', jobLocation=[remote]),url,'centene',NOW)
  self.assertEqual((job['arrangement'],job['remoteScope'],job['eligibleStates']),('hybrid','unknown',[]))
  self.assertEqual(job['locations'],[{'city':'Dallas County','state':'Texas'}])
  self.assertEqual(job['evidence']['arrangement'],prose)
  prose='Centene offers flexible remote, hybrid, field or office work schedules.'
  job=c.normalize_posting(body(url=url, description=prose, jobLocationType='TELECOMMUTE', jobLocation=[remote]),url,'centene',NOW)
  self.assertEqual((job['arrangement'],job['eligibleStates']),('remote',['Texas']))

 def test_dell_five_day_office_requirement_overrides_remote_metadata(self):
  url='https://enterpriseplatform.dell.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/123456'
  remote={'address':{'addressCountry':'US','addressRegion':'VA','addressLocality':'Remote'}}
  job=c.normalize_posting(body(url=url, title='Synthetic analyst (Chantilly, VA)', description='(On-site 5 days per week: clearance required)', jobLocationType='REMOTE', jobLocation=[remote]),url,'dell',NOW)
  self.assertEqual((job['arrangement'],job['remoteScope'],job['eligibleStates']),('on-site','unknown',[]))
  self.assertEqual(job['locations'],[{'city':'Chantilly','state':'Virginia'}])


 def test_cvs_spokane_in_home_clinician_is_in_person(self):
  url='https://jobs.cvshealth.com/us/en/job/R123456/Synthetic-In-Home-Clinician-Spokane'
  location={'address':{'addressCountry':'US','addressRegion':'WA','addressLocality':'Work At Home'}}
  description='As an in-home clinician, your primary workplace is the private residence of health plan members.'
  job=c.normalize_posting(body(url=url,title='In-Home Clinician -Spokane',description=description,jobLocation=[location]),url,'cvs-health',NOW)
  self.assertEqual((job['arrangement'],job['remoteScope'],job['eligibleStates']),('on-site','unknown',[]))
  self.assertEqual(job['locations'],[{'city':'Spokane','state':'Washington'}])
  self.assertEqual(job['evidence']['fieldWork'],description)

 def test_conditional_office_schedule_preserves_remote_option(self):
  url='https://careers.unitedhealthgroup.com/job/test-city/synthetic-role/34088/123456789'
  office='For all hires in the Minneapolis or Washington, D.C. area, you will be required to work in the office a minimum of four days per week.'
  prose="You'll enjoy the flexibility to work remotely from anywhere within the U.S. "+office
  job=c.normalize_posting(body(url=url, description=prose),url,'unitedhealth-group',NOW)
  self.assertEqual((job['arrangement'],job['remoteScope']),('remote','nationwide'))
  self.assertEqual(job['evidence']['officeCondition'],office)
  self.assertIn(office,job['locationNote'])


 def test_published_remote_state_beats_nationwide_metadata(self):
  url='https://jobs.centene.com/us/en/jobs/1234567/synthetic-remote-role'
  location={'address':{'addressCountry':'US','addressRegion':'WA','addressLocality':'Remote-WA State'}}
  job=c.normalize_posting(body(url=url, jobLocation=[location], jobLocationType='TELECOMMUTE',
      applicantLocationRequirements={'@type':'Country','name':'United States'}),url,'centene',NOW)
  self.assertEqual((job['remoteScope'],job['eligibleStates']),('states',['Washington']))


 def test_explicit_remote_location_list_excludes_unlisted_states(self):
  job=c.normalize_posting(body(jobLocationType='TELECOMMUTE',
      applicantLocationRequirements={'@type':'Country','name':'United States'},
      description='This remote role is only available in Illinois, Wisconsin or Washington.'),URL,'boeing',NOW)
  self.assertEqual((job['remoteScope'],job['eligibleStates']),('states',['Illinois','Washington','Wisconsin']))
  job=c.normalize_posting(body(jobLocationType='TELECOMMUTE',
      description='Remote candidates must reside in IL, OR and WA.'),URL,'boeing',NOW)
  self.assertEqual(job['eligibleStates'],['Illinois','Oregon','Washington'])

 def test_remote_territory_overrides_nationwide_boilerplate(self):
  url='https://careers.unitedhealthgroup.com/job/test-city/synthetic-role/34088/123456789'
  prose="You'll enjoy the flexibility to work remotely from anywhere within the U.S. If you are located in PA, NJ, NY or CT, you will have the flexibility to work remotely."
  job=c.normalize_posting(body(url=url,description=prose),url,'unitedhealth-group',NOW)
  self.assertEqual((job['remoteScope'],job['eligibleStates']),('states',['Connecticut','New Jersey','New York','Pennsylvania']))
  self.assertIn('PA, NJ, NY or CT',job['locationNote'])

 def test_mckesson_territory_requires_residence_and_never_guesses_the_state(self):
  url='https://careers.mckesson.com/en/job/test-city/synthetic-role/733/123456789'
  schema={'url':url,'jobLocation':[],'jobLocationType':'TELECOMMUTE',
          'applicantLocationRequirements':{'@type':'Country','name':'United States'}}
  for prose,scope,states in [
      ('<p>Looking for a candidate located in: Orlando, FL - Montgomery, AL.</p><p>Must reside in territory</p>', 'states', ['Alabama','Florida']),
      ('<p>Must reside in territory</p>', 'unknown', []),
      ('<p>Preference for candidates in Florida. Must hold a Florida license.</p>', 'nationwide', []),
  ]:
   job=c.normalize_posting(body(description=prose,**schema),url,'mckesson',NOW)
   self.assertEqual((job['remoteScope'],job['eligibleStates']),(scope,states))

 def test_refresh_applies_policy_without_changing_employer_source_evidence(self):
  old=c.normalize_posting(body(description='Role duties.'),URL,'boeing',NOW)
  jobs,state,report=c.reconcile('boeing',[old],{}, {},lambda u:(200,body(description='Role duties.')),NOW,max_new=0)
  self.assertEqual(jobs[0]['arrangement'],'on-site');self.assertEqual(report['changed'],1)
  self.assertEqual(jobs[0]['sourceHash'],old['sourceHash']);self.assertEqual(jobs[0]['evidence']['arrangement'],'')
