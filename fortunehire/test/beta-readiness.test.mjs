import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {filterJobs, matchesState, readJobFilters, validateJobs} from '../public/jobs.js';
import {trackedJobs} from '../public/job-activity.js';
import {collectionFreshness} from '../public/job-presentation.js';
import {rankMatches, readProfile} from '../public/resume-match.js';

const json = path => JSON.parse(readFileSync(new URL(path, import.meta.url)));

test('the exact Comcast 404 survives in saved records but not in live search or matching', () => {
  const snapshot = json('./fixtures/comcast-unlisted.json');
  const data = json('../public/data/jobs.json');
  const {companies} = json('../public/data/companies.json');
  const qualifications = json('../public/data/resume-qualifications.json');
  assert.ok(!data.jobs.some(job => job.id === snapshot.id));
  assert.equal(data.unlistedPostings[snapshot.id], snapshot.url);
  assert.equal(qualifications.jobs[snapshot.id], undefined);

  const today = '2026-11-29';
  const previouslySaved = {...snapshot, status: 'reviewed'};
  const [saved] = trackedJobs([], [{id: snapshot.id, saved: true, job: previouslySaved}],
    job => validateJobs({schemaVersion: 1, jobs: [job]}, companies)[0], today, data.unlistedPostings);
  assert.equal(saved.status, 'not-listed');
  assert.equal(saved.organizerUnavailable, true);
  assert.deepEqual(filterJobs([saved], readJobFilters(''), today), []);
  assert.equal(filterJobs([saved], readJobFilters(''), today, true)[0].id, snapshot.id);
  assert.deepEqual(rankMatches([saved], readProfile('Designed dashboards and built forecasts.'), {}, today), []);
  const [relisted] = trackedJobs([{...previouslySaved, url: snapshot.url + '/new-posting'}], [],
    () => assert.fail('no snapshot expected'), today, data.unlistedPostings);
  assert.equal(relisted.status, 'reviewed');
});

test('bare Remote and a listed Michigan office do not establish Michigan eligibility', () => {
  const remote = {arrangement: 'remote', remoteScope: 'unknown', eligibleStates: [],
    locations: [{city: 'Detroit', state: 'Michigan'}]};
  assert.equal(matchesState(remote, 'Michigan'), false);
  assert.equal(matchesState({...remote, remoteScope: 'states', eligibleStates: ['Michigan']}, 'Michigan'), true);
});

test('freshness uses successful checks and flags an aging or failed represented employer', () => {
  const first = '2026-11-27T01:00:00Z';
  const latest = '2026-11-29T01:00:00Z';
  const now = Date.parse('2026-11-29T10:00:00Z');
  const report = {attemptedAt: '2026-11-29T09:00:00Z', sources: {
    fresh: {lastSuccessfulAt: latest},
    old: {lastSuccessfulAt: first},
    failed: {lastSuccessfulAt: latest, errors: [{error: 'HTTP 429'}]},
  }};
  assert.deepEqual(collectionFreshness(report, new Set(['fresh']), now), {latest: Date.parse(latest), warning: ''});
  assert.match(collectionFreshness(report, new Set(['fresh', 'old', 'failed']), now).warning, /2 of the employers/);
  assert.match(collectionFreshness(report, new Set(['fresh']), now + 48*3600000).warning, /36 hours/);
});
