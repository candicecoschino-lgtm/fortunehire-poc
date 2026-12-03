import assert from 'node:assert/strict';
import {test} from 'node:test';
import {deflateRawSync} from 'node:zlib';
import {docxXml, fileKind, ResumeFileError} from '../public/resume-files.js';
import {qualificationIndex, rankMatches, readProfile} from '../public/resume-match.js';

const today = '2026-11-22';
const job = (id, duties, overrides = {}) => ({
  id, title: id, postedAt: today, reviewedAt: today, status: 'reviewed',
  arrangement: 'on-site', locations: [{state: 'Washington'}],
  functionContext: {version: 2, duties, requiredSkills: [], preferredSkills: []},
  ...overrides,
});

test('matching uses current qualifications and falls back to verified duties when evidence is stale or missing', () => {
  const amazon = job('amazon-123', [], {sourceHash: 'current'});
  const stale = job('stale', ['Develop Python tools for data pipelines.'], {sourceHash: 'changed'});
  const uncovered = job('uncovered', ['Develop Python tools for data pipelines.']);
  const jobs = [amazon, stale, uncovered];
  const degree = 'Bachelor’s degree in computer science or equivalent professional experience building data pipelines.';
  const evidence = [
    {kind: 'required', text: degree},
    {kind: 'required', text: '5 years of enterprise experience'},
    {kind: 'preferred', text: 'Python'},
    {kind: 'ambiguous', text: 'Data pipelines'},
  ];
  const qualifications = qualificationIndex({version: 1, jobs: {
    [amazon.id]: {catalogSourceHash: 'current', evidence},
    [stale.id]: {catalogSourceHash: 'old', evidence},
  }}, jobs);
  const results = rankMatches(jobs, readProfile('Built data pipelines using Python.'), {qualifications}, today);
  const match = results.find(result => result.job.id === amazon.id);
  const dutyMatches = results.filter(result => result.job.id !== amazon.id);
  assert.deepEqual(dutyMatches.map(result => result.job.id), ['stale', 'uncovered']);
  for (const result of dutyMatches) {
    assert.equal(result.category, 'Needs verification');
    assert.deepEqual(result.requirements, []);
    assert.equal(result.duties.length, 1);
  }
  assert.deepEqual(match.requirements.map(({status}) => status), ['Related experience', 'Unverified']);
  assert.equal(match.requirements[0].posting, degree);
  assert.equal(match.preferred[0].posting, 'Python');
  assert.equal(match.category, 'Needs verification');
  assert.deepEqual(rankMatches(jobs, readProfile('Earned a Bachelor’s degree in computer science.'), {qualifications}, today), []);
});

test('baseline logistics and eligibility do not count as qualifications while role-specific transportation skills do', () => {
  const posting = job('amazon-456', [], {sourceHash: 'current'});
  const statements = [
    'Valid driver’s license', 'High school diploma or equivalent', 'Microsoft Office products and applications',
    'Can read and write fluently', 'Can bend or twist the body into unusual positions',
    'Can use hands to manipulate small wires', 'Can walk on uneven terrain',
    'Can work at heights and from ladders', 'Ability to lift 50 pounds', 'Fast-paced team environment',
    'Ability to travel up to 40%', 'Current RN license and ability to travel', 'Offsite training', 'U.S. citizen or permanent resident',
    'U.S. national or green card holder', 'Active Top Secret clearance', 'Reliable transportation',
    'Transportation planning experience', 'Commercial Driver’s License (CDL)',
  ];
  const qualifications = qualificationIndex({version: 1, jobs: {
    [posting.id]: {catalogSourceHash: 'current', evidence: statements.map(text => ({kind: 'required', text}))},
  }}, [posting]);
  assert.deepEqual(qualifications.get(posting.id).map(({text}) => text), statements.slice(-2));
  const profile = readProfile('Led transportation planning for regional distribution.\nDo not have: Valid driver’s license.');
  assert.deepEqual(rankMatches([posting], profile, {qualifications}, today), []);
  const licensed = readProfile('Led transportation planning for regional distribution.\nCommercial Driver’s License (CDL)');
  const [match] = rankMatches([posting], licensed, {qualifications}, today);
  assert.equal(match.requirements[0].status, 'Related experience');
});

test('shared work across industries outranks a familiar title with unrelated duties', () => {
  const profile = readProfile('Warehouse supervisor\nReconciled stock and coordinated shipments.\nTrained warehouse staff.');
  const matches = rankMatches([
    job('same-title', ['Administer patient care.'], {title: 'Warehouse supervisor'}),
    job('adjacent', ['Manage inventory reconciliation.', 'Train client teams.']),
  ], profile, {}, today);
  assert.deepEqual(matches.map(result => result.job.id), ['adjacent']);
  assert.deepEqual(matches[0].duties.flatMap(pair => pair.shared).sort(), ['Inventory and logistics', 'Training and coaching']);
});

test('adoption evidence transfers to a new role, with credentials and durations unverified', () => {
  const profile = readProfile('Led a CRM rollout and trained store employees.\nStandardized workflows to reduce cycle time.');
  const context = {version: 2, duties: ['Drive customer adoption and train users.', 'Improve workflows.'],
    requiredSkills: ['PMP certification', '5 years of SaaS experience', 'CRM'], preferredSkills: ['Kubernetes']};
  const [result] = rankMatches([job('implementation', [], {functionContext: context})], profile, {}, today);
  assert.deepEqual(result.requirements.map(({status}) => status), ['Unverified', 'Unverified', 'Supported by your profile']);
  assert.equal(result.preferred.length, 0);
  assert.ok(result.duties.some(pair => pair.shared.includes('Technology rollout and adoption')));
});

test('mentions, qualifications in progress, negative evidence, and titles do not prove experience', () => {
  const profile = readProfile('Software Engineer\nDid not develop REST APIs.\nLearning about software architecture.\nManaged budgets.');
  assert.deepEqual(rankMatches([job('software', ['Develop REST APIs.'])], profile, {}, today), []);
});

test('rolling out software does not establish software engineering experience', () => {
  const profile = readProfile('Implemented new software and trained users.');
  const results = rankMatches([
    job('engineer', ['Develop APIs and debug application code.']),
    job('rollout', ['Implement new software and train customers.']),
  ], profile, {}, today);
  assert.deepEqual(results.map(result => result.job.id), ['rollout']);
});

test('CRM rollout and record updates do not qualify as Apex development or VMware migration', () => {
  const profile = readProfile([
    'Led a Salesforce CRM rollout and configured custom fields with developers.',
    'Managed CRM data integrity and large-scale record updates using Salesforce Data Loader.',
    'Coordinated projects and trained users.',
    'Coached sales representatives and built sales forecasts.',
    'Managed customer relationships and owned account renewals.',
  ].join('\n'));
  const developer = job('developer', ['Develop Apex triggers and write automated tests.', 'Train users.'], {
    title: 'Sr. Salesforce Developer', primaryJobFunction: 'other',
  });
  const cloud = job('cloud', ['Design VMware data center infrastructure and lead large-scale migrations.', 'Coordinate projects.'], {
    title: 'Senior VMware Delivery Consultant', primaryJobFunction: 'software',
  });
  const sales = job('sales', ['Coach sales representatives.', 'Build sales forecasts and manage account renewals.']);
  const qualifications = new Map([
    [developer.id, [{kind: 'required', text: 'Salesforce'}, {kind: 'required', text: '3 years writing Apex code in Salesforce.'}]],
    [cloud.id, [{kind: 'required', text: 'Lead large-scale cloud migrations using VMware.'}]],
    [sales.id, [{kind: 'required', text: 'Experience integrating Salesforce with external APIs.'},
      {kind: 'preferred', text: 'Salesforce Certified Platform Developer certification.'}]],
  ]);
  const matches = rankMatches([developer, cloud, sales], profile, {qualifications}, today);
  assert.deepEqual(matches.map(result => result.job.id), ['sales']);
  assert.equal(matches[0].requirements[0].status, 'Unverified');
  assert.deepEqual(matches[0].preferred, []);

  const engineer = readProfile('Developed Apex triggers and wrote automated tests.\nDesigned VMware data center infrastructure.');
  assert.deepEqual(rankMatches([developer, cloud], engineer, {qualifications}, today).map(result => result.job.id).sort(),
    ['cloud', 'developer']);
});

test('repeated résumé bullets and matching preferred tools cannot inflate rank', () => {
  const fact = 'Managed customer relationships and improved customer outcomes.';
  const profile = readProfile(`${fact}\n${fact.toUpperCase()}\nConfigured custom fields in Salesforce.`);
  const target = job('success', ['Manage customer relationships.', 'Improve customer outcomes.']);
  const qualifications = new Map([[target.id, Array.from({length: 8}, () => ({kind: 'preferred', text: 'Salesforce'}))]]);
  const [single] = rankMatches([target], readProfile(fact), {}, today);
  const [repeated] = rankMatches([target], profile, {qualifications}, today);
  assert.equal(repeated.strength, single.strength);
  assert.equal(repeated.duties.length, 1);
  assert.deepEqual(rankMatches([job('tool-only', [], {functionContext: undefined})],
    profile, {qualifications: new Map([['tool-only', [{kind: 'required', text: 'Salesforce'}]]])}, today), []);
});

test('a shared relationship or dashboard cannot substitute for regulated or scientific work', () => {
  const clinical = job('pharmacist', ['Provide clinical consultation with a focus on client retention.'], {
    title: 'Senior Clinical Consultant', primaryJobFunction: 'other',
  });
  const scientist = job('scientist', ['Build and curate scientific datasets and analyze biological data.'], {
    title: 'Applied Scientist, Life Sciences', primaryJobFunction: 'data',
  });
  const account = job('account', ['Develop account plans and manage a portfolio of customer accounts.']);
  const qualifications = new Map([[clinical.id, [{kind: 'required', text: 'Active, unrestricted state pharmacist license'}]]]);
  const commercial = readProfile('Tracked revenue and client retention rates.\nBuilt Salesforce dashboards to track sales.\nManaged a portfolio of customer accounts.');
  assert.deepEqual(rankMatches([clinical, scientist, account], commercial, {qualifications}, today)
    .map(result => result.job.id), ['account']);
  const pharmacist = readProfile('Delivered clinical consultation and improved formulary management.\nActive pharmacist license');
  assert.equal(rankMatches([clinical], pharmacist, {qualifications}, today)[0].job.id, clinical.id);
  const researcher = readProfile('Analyzed biological data and built scientific datasets for validation.');
  assert.equal(rankMatches([scientist], researcher, {qualifications}, today)[0].job.id, scientist.id);
});

test('tracking client retention alone does not demonstrate account ownership', () => {
  const profile = readProfile('Tracked acquisition costs and client retention across multiple sales channels.');
  const account = job('account', ['Manage a portfolio of accounts and develop account plans.'], {primaryJobFunction: 'sales'});
  assert.deepEqual(rankMatches([account], profile, {}, today), []);
});

test('required named tools and exclusive industry experience outweigh a dashboard overlap', () => {
  const analyst = job('analyst', ['Build dashboards for operational reporting.'], {primaryJobFunction: 'data'});
  const industry = job('industry', ['Manage a portfolio of accounts.'], {primaryJobFunction: 'sales'});
  const qualifications = new Map([
    [analyst.id, [{kind: 'required', text: 'Must also have two years of experience in Tableau.'}]],
    [industry.id, [{kind: 'required', text: 'Minimum of 4 years of experience in the electrical or utility industry.'}]],
  ]);
  const adjacent = readProfile('Built Salesforce dashboards for sales.\nManaged a portfolio of accounts in insurance.');
  assert.deepEqual(rankMatches([analyst, industry], adjacent, {qualifications}, today), []);
  const direct = readProfile('Built Tableau dashboards for operational reporting.\nManaged a portfolio of accounts in the utility industry.');
  assert.equal(rankMatches([analyst, industry], direct, {qualifications}, today).length, 2);
});

test('commercial negotiation does not establish authority to practice law', () => {
  const posting = job('counsel', ['Negotiate commercial partner agreements and advise on DPAs.'], {
    title: 'Commercial Counsel', primaryJobFunction: 'other',
  });
  const qualifications = new Map([[posting.id, [{kind: 'required', text: 'J.D. and active bar admission in good standing.'}]]]);
  assert.deepEqual(rankMatches([posting], readProfile('Negotiated commercial agreements with vendors.'),
    {qualifications}, today), []);
  const counsel = readProfile('Negotiated commercial agreements and advised on privacy law.\nActive bar admission in good standing.');
  assert.equal(rankMatches([posting], counsel, {qualifications}, today)[0].job.id, posting.id);
});

test('wrapped résumé text retains its work object and preserves explicit bullets', () => {
  const profile = readProfile('Led an initiative involving business stakeholders and the field sales organization to improve\n'
    + 'sales forecasting.\nManaged multiple customer projects through delivery and implementation over three years\n'
    + '• collaborated with vendors');
  assert.equal(profile.facts.length, 3);
  assert.match(profile.facts[0].fact, /improve sales forecasting\.$/);
  assert.equal(profile.facts[2].fact, 'collaborated with vendors');
});

test('an explicit lack of a credential is a gap, while leading a project does not prove people management', () => {
  const profile = readProfile('Coordinated projects.\nDo not have: electrical license');
  const duties = ['Coordinate projects.', 'Supervise employees and conduct performance reviews.'];
  const [result] = rankMatches([job('coordinator', duties, {
    functionContext: {duties, requiredSkills: ['Electrical license']},
  })], profile, {}, today);
  assert.equal(result.requirements[0].status, 'Gap');
  assert.equal(result.category, 'Needs verification');
  assert.equal(result.duties.length, 1);
  assert.ok(!result.duties.flatMap(pair => pair.shared).includes('People management'));
});

test('missing employer requirements remain uncertain and title-only listings never pad the results', () => {
  const profile = readProfile('Coordinated freight deliveries.');
  const results = rankMatches([
    job('evidence-only', ['Coordinate freight deliveries.']),
    job('title-only', [], {functionContext: undefined, title: 'Freight logistics manager'}),
  ], profile, {}, today);
  assert.equal(results.length, 1);
  assert.equal(results[0].category, 'Needs verification');
  assert.deepEqual(results[0].requirements, []);
});

test('one broad transfer signal is insufficient when required qualifications are unavailable', () => {
  const profile = readProfile('Managed vendor partnerships.\nBuilt sales forecasts.');
  const jobs = [
    job('loose', ['Develop strategic partnerships.']),
    job('related', ['Develop strategic partnerships.', 'Build sales forecasts.']),
  ];
  const matches = rankMatches(jobs, profile, {}, today);
  assert.deepEqual(matches.map(result => result.job.id), ['related']);
});

test('current verified catalog rules apply and strict state selection excludes unknown remote eligibility', () => {
  const duty = ['Perform inventory reconciliation.'];
  const profile = readProfile('Performed inventory reconciliation.');
  const remote = {arrangement: 'remote', eligibleStates: []};
  const jobs = [
    job('verified-wa', duty),
    job('stale', duty, {reviewedAt: '2026-11-14'}),
    job('closed-status', duty, {status: 'closed'}),
    job('closed-date', duty, {closesAt: '2026-11-21'}),
    job('future', duty, {postedAt: '2026-11-23'}),
    job('saved-history', duty, {organizerUnavailable: true}),
    job('unknown-remote', duty, {...remote, remoteScope: 'unknown'}),
    job('other-remote', duty, {...remote, remoteScope: 'states', eligibleStates: ['Texas']}),
    job('nationwide', duty, {...remote, remoteScope: 'nationwide'}),
    job('inferred-wa', duty, {arrangementBasis: 'listed-location'}),
  ];
  assert.deepEqual(rankMatches(jobs, profile, {state: 'Washington'}, today).map(result => result.job.id),
    ['inferred-wa', 'nationwide', 'verified-wa']);
  assert.deepEqual(rankMatches(jobs, profile, {state: 'Texas', arrangement: 'remote-state'}, today).map(result => result.job.id),
    ['other-remote']);
  assert.deepEqual(rankMatches(jobs, profile, {state: 'Texas', arrangement: 'remote'}, today).map(result => result.job.id),
    ['nationwide']);
  assert.deepEqual(rankMatches(jobs, profile, {state: 'Washington', arrangement: 'on-site'}, today).map(result => result.job.id),
    ['verified-wa']);
});

test('ranking returns at most 20 unique jobs in a deterministic order', () => {
  const profile = readProfile('Prepared financial statements.\nPerformed inventory reconciliation.');
  const jobs = Array.from({length: 25}, (_, i) => job(`accounting-${i}`, ['Prepare financial statements.', 'Perform inventory reconciliation.']));
  const matches = rankMatches([...jobs, jobs[0]], profile, {}, today);
  assert.equal(matches.length, 20);
  assert.equal(new Set(matches.map(result => result.job.id)).size, 20);
  assert.deepEqual(rankMatches(jobs, profile, {}, today), matches);
});

test('file selection rejects unsupported or oversized files', () => {
  assert.equal(fileKind({name: 'RESUME.PDF', size: 100}), 'pdf');
  assert.throws(() => fileKind({name: 'resume.docm', size: 100}), ResumeFileError);
  assert.throws(() => fileKind({name: 'resume.docx', size: 12 * 1024 * 1024}), ResumeFileError);
});

function docxFixture(xml, declaredSize = Buffer.byteLength(xml)) {
  const records = [];
  const directory = [];
  let offset = 0;
  for (const [name, text] of [['[Content_Types].xml', '<Types/>'], ['word/document.xml', xml]]) {
    const filename = Buffer.from(name);
    const body = deflateRawSync(text);
    const size = name.startsWith('word/') ? declaredSize : Buffer.byteLength(text);
    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50);
    local.writeUInt16LE(8, 8);
    local.writeUInt32LE(body.length, 18);
    local.writeUInt32LE(size, 22);
    local.writeUInt16LE(filename.length, 26);
    records.push(local, filename, body);
    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50);
    central.writeUInt16LE(8, 10);
    central.writeUInt32LE(body.length, 20);
    central.writeUInt32LE(size, 24);
    central.writeUInt16LE(filename.length, 28);
    central.writeUInt32LE(offset, 42);
    directory.push(central, filename);
    offset += local.length + filename.length + body.length;
  }
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50);
  end.writeUInt16LE(2, 8);
  end.writeUInt16LE(2, 10);
  end.writeUInt32LE(directory.reduce((size, buffer) => size + buffer.length, 0), 12);
  end.writeUInt32LE(offset, 16);
  return Uint8Array.from(Buffer.concat([...records, ...directory, end])).buffer;
}

test('DOCX reader inflates only the bounded document body and rejects bad archives', async () => {
  const xml = '<w:document><w:p>Created financial reports</w:p></w:document>';
  assert.equal(await docxXml(docxFixture(xml)), xml);
  await assert.rejects(docxXml(docxFixture(xml, 12)), ResumeFileError);
  await assert.rejects(docxXml(docxFixture(xml, 3 * 1024 * 1024)), ResumeFileError);
  await assert.rejects(docxXml(new ArrayBuffer(4)), ResumeFileError);
});
