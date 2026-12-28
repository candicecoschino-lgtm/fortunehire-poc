import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from contextlib import redirect_stdout
from datetime import timedelta
from io import StringIO
import json
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import collect_jobs as c
from collection_health import availability_failures, reconcile_totals, source_health, source_status
from test_collector import body, NOW, URL
def report(*messages):return {'sources':{'synthetic':{'errors':[{'error':message} for message in messages]}}}
class CollectionHealthTests(unittest.TestCase):
    def test_only_explicit_upstream_service_errors_are_availability_warnings(self):
        self.assertEqual(len(availability_failures(report('Employer request failed: HTTP 503','Employer request failed: HTTP 521','Employer service unavailable: Workday outage redirect'))),3)
    def test_access_identity_and_mixed_failures_still_require_investigation(self):
        for error in ['Employer request failed: HTTP 403','Employer request failed: HTTP 429','Requisition identity changed','Crawler rules exclude requested URL','Reviewed discovery contains no individual job URLs']:
            self.assertIsNone(availability_failures(report('Employer request failed: HTTP 503',error)))
    def test_missing_diagnostics_cannot_hide_collector_crashes(self):
        self.assertIsNone(availability_failures({}));self.assertIsNone(availability_failures(report()))

class CollectionEvidenceTests(unittest.TestCase):
    def test_amazon_discovery_with_no_checked_postings_is_degraded(self):
        url = 'https://www.amazon.jobs/en/jobs/10637111/synthetic-role'
        client = Mock(host='www.amazon.jobs', discovery_dates={}, discovery_limited=True, discovery_warnings=[])
        key = c.posting_key(url)
        prior = {'lastSuccessfulAt': NOW.isoformat()}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            c.atomic_json(root/'public/data/jobs.json', {'jobs': [], 'automation': {'sources': {'amazon': prior}}})
            with patch.object(c, 'Client', return_value=client), patch.object(c, 'discover', return_value={key:url}), \
                    patch.object(c, 'public_fetch', side_effect=ValueError('Unexpected source host or protocol')), \
                    patch.object(c.subprocess, 'run'), redirect_stdout(StringIO()):
                self.assertTrue(c.run(root=root, now=NOW, companies=('amazon',)))
            row = json.loads((root/'public/data/collection-status.json').read_text())['sources']['amazon']
        self.assertEqual((row['discovered'], row['checked'], row['verifiedPostings'],
                          row['quarantinedCandidates'], row['activeTracked']), (1, 0, 0, 1, 0))
        self.assertEqual(row['health'], 'degraded')
        self.assertIn('Unexpected source host', row['healthReason'])
        self.assertIsNone(row['lastSuccessfulVerifiedAt'])
        self.assertEqual(row['legacyReportedSuccessAt'], NOW.isoformat())
        self.assertEqual(row['lastAttemptAt'], NOW.isoformat())
        self.assertEqual(row['lastCompletedAt'], NOW.isoformat())

    def test_only_authoritative_empty_discovery_or_exhaustive_exclusions_verify_zero(self):
        client = Mock(host='www.amazon.jobs')
        client.get.return_value = (200, '{"jobs":[],"hits":0}')
        self.assertEqual(c.discover(client), {})
        self.assertTrue(client.verified_empty_discovery)
        result = {'discovered':0, 'resolvedCandidates':0, 'verifiedEmptyDiscovery':True}
        self.assertEqual(source_health(result)[0], 'verified-zero-eligible')
        client.get.return_value = (200, '{"jobs":[],"hits":20}')
        with self.assertRaises(c.SourceError):
            c.discover(client)
        past = body(datePosted='2026-10-28')
        _, _, result = c.reconcile('boeing', [], {}, {c.posting_key(URL):URL}, lambda _: (200, past), NOW)
        self.assertEqual(result['rejectedNewCandidates'], 1)
        self.assertEqual(source_health(result)[0], 'verified-zero-eligible')
        self.assertEqual(source_health({**result, 'discoveryLimited':True})[0], 'degraded')

    def test_cached_rejections_do_not_verify_an_empty_collection(self):
        key = c.posting_key(URL)
        earlier = (NOW-timedelta(days=1)).isoformat()
        fetch = Mock()
        _, _, result = c.reconcile('boeing', [], {'rejected':{key:earlier}}, {key:URL}, fetch, NOW)
        fetch.assert_not_called()
        self.assertEqual((result['discovered'], result['checked'], result['cachedRejectedCandidates']), (1, 0, 1))
        self.assertEqual(source_health(result), ('degraded', 'All discovered candidates were skipped using cached rejections'))

    def test_partial_refresh_retains_success_timestamp_and_does_not_commit_closures(self):
        job = c.normalize_posting(body(), URL, 'boeing', NOW)
        missing_url = URL.replace('12345', '12346')
        other = {**job, 'id':'boeing-missing', 'url':missing_url}
        broken_url = URL.replace('12345', '12347')
        broken = {**job, 'id':'boeing-broken', 'url':broken_url}
        responses = {URL:(200,body()), missing_url:(404,''), broken_url:(503,'')}
        updated, _, result = c.reconcile('boeing', [job, other, broken],
            {'missing':{other['id']:(NOW-timedelta(hours=7)).isoformat()}}, {},
            responses.__getitem__, NOW)
        self.assertEqual(result['verifiedPostings'], 1)
        self.assertEqual(result['closed'], 0)
        self.assertTrue(all(row['status']=='reviewed' for row in updated))
        health, reason = source_health(result)
        self.assertEqual(health, 'degraded')
        earlier = (NOW-timedelta(days=1)).isoformat()
        timestamps = source_status({'lastSuccessfulVerifiedAt':earlier}, health, reason,
                                   attempted=NOW.isoformat(), completed=NOW.isoformat())
        self.assertEqual(timestamps['lastSuccessfulVerifiedAt'], earlier)
        self.assertEqual(timestamps['lastCompletedAt'], NOW.isoformat())

    def test_bulk_closure_protection_preserves_records(self):
        job = c.normalize_posting(body(), URL, 'boeing', NOW)
        jobs = [{**job, 'id':f'boeing-test-{i}', 'url':URL.replace('12345', str(12345+i))}
                for i in range(5)]
        since = (NOW-timedelta(hours=7)).isoformat()
        state = {'missing':{row['id']:since for row in jobs}}
        refreshed, _, result = c.reconcile('boeing', jobs, state, {}, lambda _: (404,''), NOW)
        self.assertEqual(len(refreshed), len(jobs))
        self.assertTrue(all(row['status']=='reviewed' for row in refreshed))
        self.assertEqual(result['closed'], 0)
        self.assertIn('Bulk closure guard', source_health(result)[1])

    def test_failed_runs_keep_verification_until_normal_date_retention(self):
        job = c.normalize_posting(body(), URL, 'boeing', NOW)
        when = (NOW-timedelta(days=10)).isoformat()
        prior = {'lastSuccessfulVerifiedAt':when, 'lastCompletedAt':when}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root/'public/data/jobs.json'
            checkpoint = root/'checkpoint.json'
            c.atomic_json(path, {'jobs':[job], 'automation':{'sources':{'boeing':prior}}})

            checkpoints = []

            def fail_discovery(*args, **kwargs):
                checkpoints.append(json.loads(checkpoint.read_text()))
                raise c.SourceError('Source unavailable')

            with patch.object(c, 'Client', return_value=Mock()), patch.object(c, 'discover', side_effect=fail_discovery) as discover, \
                    patch.object(c.subprocess, 'run'), redirect_stdout(StringIO()):
                self.assertFalse(c.run(root, NOW+timedelta(days=8), companies=('boeing',), progress_report=checkpoint))
                first = json.loads(path.read_text())
                self.assertEqual(first['jobs'][0]['status'], 'reviewed')
                self.assertEqual(first['jobs'][0]['checkedAt'], job['checkedAt'])
                first_source = first['automation']['sources']['boeing']
                self.assertEqual((first_source['activeTracked'], first_source['outdatedVerification']), (0, 1))
                self.assertEqual(first_source['lastSuccessfulVerifiedAt'], when)
                self.assertFalse(c.run(root, NOW+timedelta(days=15), companies=('boeing',), progress_report=checkpoint))
            self.assertEqual(discover.call_count, 2)
            for progress in checkpoints:
                pending = progress['sources']['boeing']
                self.assertEqual(pending['health'], 'missing-completion')
                self.assertEqual(pending['lastSuccessfulVerifiedAt'], when)
                self.assertNotEqual(pending['lastCompletedAt'], pending['lastAttemptAt'])
                self.assertIsNone(progress['completedAt'])
            final = json.loads(path.read_text())
            self.assertEqual(final['jobs'], [])
            self.assertEqual(final['automation']['sources']['boeing']['health'], 'failed')
            self.assertEqual(final['automation']['sources']['boeing']['lastSuccessfulVerifiedAt'], when)
            self.assertEqual(final['automation']['reconciliation'], {
                'previousTotal':1, 'newlyAdded':0, 'confirmedClosures':0,
                'expiredPreviouslyPublished':1, 'expiredRecordRemovals':1,
                'rejectedNewCandidates':0, 'retentionRemovals':0, 'finalTotal':0,
            })

    def test_totals_treat_closures_and_retained_expiry_as_transitions(self):
        def record(key, status='reviewed'):
            return {'id':key, 'status':status}

        before = [record('closure'), record('expired'), record('expired-kept'), record('retention','closed')]
        after = [record('closure','closed'), record('expired-kept'), record('new')]
        self.assertEqual(reconcile_totals(before, after, {'expired','expired-kept'}, 3), {
            'previousTotal':4, 'newlyAdded':1, 'confirmedClosures':1, 'expiredPreviouslyPublished':2,
            'expiredRecordRemovals':1, 'rejectedNewCandidates':3, 'retentionRemovals':1, 'finalTotal':3,
        })
