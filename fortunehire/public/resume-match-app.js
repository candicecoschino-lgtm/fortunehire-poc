import {ARRANGEMENTS, US_STATES, validateJobs} from './jobs.js';
import {locationSummary} from './job-presentation.js';
import {extractResume, ResumeFileError} from './resume-files.js';
import {MAX_PROFILE_LENGTH, qualificationIndex, rankMatches, readProfile} from './resume-match.js';

const get = id => document.getElementById(id);
const create = (tag, text) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  return element;
};
const fileInput = get('resume-file');
const profileInput = get('profile');
const stateInput = get('match-state');
const arrangementInput = get('match-arrangement');
const findButton = get('find-matches');
let catalog;
let extraction;
let run = 0;
let matching = false;
for (const state of US_STATES) {
  const option = create('option', state);
  option.value = state;
  stateInput.append(option);
}

async function readCatalogFile(name) {
  const response = await fetch(new URL(`./data/${name}.json`, import.meta.url), {credentials: 'omit'});
  if (!response.ok) throw new Error('Catalog unavailable');
  return response.json();
}

function loadCatalog() {
  catalog ??= Promise.all(['jobs', 'companies'].map(readCatalogFile))
    .then(([payload, companies]) => validateJobs(payload, companies.companies))
    .catch(error => {
      catalog = undefined;
      throw error;
    });
  return catalog;
}

let qualificationFile;
function loadQualifications() {
  qualificationFile ??= readCatalogFile('resume-qualifications').catch(() => {
    qualificationFile = undefined;
    return null;
  });
  return qualificationFile;
}

function evidenceList(items, render) {
  const list = create('ul');
  list.className = 'match-evidence';
  for (const item of items) {
    const li = create('li');
    render(item, li);
    list.append(li);
  }
  return list;
}

function matchCard({job, category, duties, requirements, preferred, hasDuties}) {
  const li = create('li');
  const card = create('article');
  card.className = 'match-card';
  const title = create('h3', job.title);
  const arrangement = job.arrangementBasis === 'listed-location'
    ? 'On-site inferred from the listed location'
    : ARRANGEMENTS[job.arrangement];
  const badge = create('p', requirements.length ? category : 'Required qualifications unavailable here');
  badge.className = 'match-category';
  card.append(title, create('p', job.companyName), create('p', locationSummary(job, stateInput.value)),
    create('p', arrangement), badge, create('h4', 'Why this matches'));
  card.append(evidenceList(duties, (pair, item) => {
    const labels = [...pair.shared, ...pair.phrases];
    item.append(create('strong', labels.slice(0, 3).join(' · ')),
      create('span', `Your experience — ${pair.fact}`),
      create('span', `${hasDuties ? 'Employer duty' : 'Employer qualification'} — ${pair.posting}`));
  }));
  const details = create('details');
  details.append(create('summary', 'Qualifications to review'));
  if (requirements.length) {
    details.append(evidenceList(requirements, (requirement, item) => {
      item.append(create('strong', requirement.status + ' — '), requirement.posting);
      if (requirement.fact) item.append(create('span', `Your profile — ${requirement.fact}`));
    }));
  } else {
    details.append(create('p', 'Employer requirements are unclear in the available listing data.'));
  }
  if (preferred.length) {
    details.append(create('h4', 'Relevant preferred qualifications'),
      evidenceList(preferred, (item, li) => li.append(item.posting, create('span', `Your profile — ${item.fact}`))));
  }
  details.append(create('p', 'Review the official posting for the full requirements.'));
  const apply = create('a', job.companyId === 'deel' ? 'View job on Deel' : 'View posting and apply at employer ↗');
  apply.href = job.url;
  apply.target = '_blank';
  apply.rel = 'noopener noreferrer';
  const link = create('p');
  link.append(apply);
  card.append(details, link);
  li.append(card);
  return li;
}

function clearResults() {
  get('match-list').replaceChildren();
  get('match-results').hidden = true;
}

function clearSession() {
  run++;
  matching = false;
  extraction?.abort();
  extraction = undefined;
  fileInput.value = '';
  profileInput.value = '';
  stateInput.value = '';
  arrangementInput.value = '';
  findButton.disabled = false;
  get('file-status').textContent = '';
  get('match-status').textContent = '';
  clearResults();
}

for (const input of [profileInput, stateInput, arrangementInput]) {
  input.addEventListener('input', () => {
    if (!matching) return;
    run++;
    matching = false;
    findButton.disabled = Boolean(extraction);
    get('match-status').textContent = 'Your résumé or filters changed. Run the match again.';
  });
}

fileInput.addEventListener('change', async () => {
  extraction?.abort();
  const file = fileInput.files[0];
  fileInput.value = '';
  if (!file) return;
  run++;
  matching = false;
  clearResults();
  get('match-status').textContent = '';
  const controller = new AbortController();
  extraction = controller;
  const timeout = setTimeout(() => controller.abort(new DOMException('Read timed out', 'TimeoutError')), 15_000);
  get('file-status').textContent = 'Reading the file on this device…';
  findButton.disabled = true;
  try {
    const text = await extractResume(file, controller.signal);
    if (controller.signal.aborted || extraction !== controller) return;
    profileInput.value = text.slice(0, MAX_PROFILE_LENGTH);
    get('file-status').textContent = text.length > MAX_PROFILE_LENGTH
      ? 'Only the first 60,000 characters are shown. Check the text before matching.'
      : 'Text extracted. Check it for missing text or lines out of order before matching.';
    profileInput.focus();
  } catch (error) {
    if (extraction !== controller) return;
    get('file-status').textContent = error.name === 'TimeoutError'
      ? 'Reading took too long. Paste your experience below.'
      : error instanceof ResumeFileError ? error.message : 'This file could not be read. Paste your experience below.';
  } finally {
    clearTimeout(timeout);
    if (extraction === controller) {
      extraction = undefined;
      findButton.disabled = false;
    }
  }
});

findButton.addEventListener('click', async () => {
  if (!profileInput.value.trim()) {
    get('match-status').textContent = 'Choose a résumé or paste your experience first.';
    profileInput.focus();
    return;
  }
  const current = ++run;
  matching = true;
  clearResults();
  findButton.disabled = true;
  get('match-status').textContent = 'Checking the verified job catalog…';
  try {
    const [jobs, qualificationData] = await Promise.all([loadCatalog(), loadQualifications()]);
    if (current !== run) return;
    const matches = rankMatches(jobs, readProfile(profileInput.value), {
      state: stateInput.value, arrangement: arrangementInput.value,
      qualifications: qualificationIndex(qualificationData, jobs),
    });
    if (!matches.length) {
      get('match-status').textContent = 'No current postings had enough evidence of similar work for your selected filters.';
      return;
    }
    get('match-status').textContent = `${matches.length} ${matches.length === 1 ? 'posting shows' : 'postings show'} similar work.`;
    get('match-list').append(...matches.map(matchCard));
    get('match-results').hidden = false;
    get('results-heading').focus();
  } catch {
    if (current === run) get('match-status').textContent = 'The job catalog could not be loaded. Try again.';
  } finally {
    if (current === run) {
      matching = false;
      findButton.disabled = Boolean(extraction);
    }
  }
});

get('clear-session').addEventListener('click', () => {
  clearSession();
  get('file-status').textContent = 'Session cleared.';
  fileInput.focus();
});
window.addEventListener('pagehide', clearSession);
window.addEventListener('pageshow', event => {
  if (event.persisted) clearSession();
});
