import {dutyRules} from './function-duties.js';
import {isSearchCurrent, matchesState, todayInNewYork} from './jobs.js';

export const MATCH_LIMIT = 20;
export const MAX_PROFILE_LENGTH = 60_000;

// Task concepts describe work that can carry across occupations and industries.
const activities = {
  'Training and coaching': /\b(?:train\w* (?:\w+ ){0,3}(?:staff|employees|teams?|users?|customers?|clients?|personnel)|coach\w* (?:\w+ ){0,3}(?:teams?|staff|employees|reps|individuals|managers)|staff training|user training|training programs?|mentor\w* (?:\w+ ){0,3}(?:teams?|colleagues|staff|employees|engineers))\b/i,
  'People management': /\b(?:direct reports?|people management|supervis\w* (?:\w+ ){0,4}(?:staff|employees|personnel|associates)|manag\w* (?:\w+ ){0,3}teams? of \d+|performance reviews? for (?:\w+ ){0,3}(?:staff|employees|team members))\b/i,
  'Project delivery': /\b(?:project (?:plans?|delivery|milestones?|schedules?|timelines?)|coordinat\w* (?:\w+ ){0,3}(?:projects?|milestones?)|led (?:\w+ ){0,3}(?:projects?|initiatives)|cross-functional (?:projects?|delivery))\b/i,
  'Process improvement': /\b(?:process improvement|continuous improvement|workflow (?:improvement|redesign|optimization)|improv\w* (?:\w+ ){0,3}(?:processes|workflows|cycle time)|reduc\w* (?:\w+ ){0,3}(?:bottlenecks|rework|cycle times?)|standardiz\w* (?:\w+ ){0,3}(?:processes|workflows|procedures)|streamlin\w* (?:\w+ ){0,3}(?:processes|workflows|operations))\b/i,
  'Technology rollout and adoption': /\b(?:(?:software|systems?|technology|platform|CRM) rollout|technology adoption|product adoption|platform adoption|user adoption|customer adoption|roll(?:ed|ing)? out (?:\w+ ){0,4}(?:software|tools?|systems?|platforms?|CRM|technology)|implement\w* (?:\w+ ){0,4}(?:software|platforms?|CRM|systems?)|change management|go-live readiness)\b/i,
  'Customer relationship ownership': /\b(?:own\w*|manag\w*|build\w*|built|develop\w*|maintain\w*|improv\w*|grow\w*|grew|lead\w*|led|retain\w*)\s+(?:(?:a|the|existing|key|strategic|strong|long[- ]term|ongoing|internal|external|your|all|overall|day-to-day|direct|our|and|with)\s+){0,6}(?:(?:customer|client|account) (?:relationships?|accounts?|retention|renewals?|outcomes?)|account (?:plans?|portfolios?)|(?:portfolio|book) of (?:customer |client )?accounts?)\b|\b(?:own|lead|conduct|ran|conducted|led)\s+(?:quarterly )?business reviews?\s+(?:with|for)\s+(?:customers?|clients?)\b/i,
  'Commercial partnerships': /\b(?:manage|managed|build|built|lead|led|grow|grew|develop|developed|own|owned)\b.{0,45}\b(?:partner ecosystems?|partner portfolios?|strategic partnerships?|vendor partnerships?|broker partnerships?|commercial partnerships?|co-selling|joint go-to-market)\b|\bnegotia\w*\b.{0,40}\b(?:partner agreements?|commercial agreements?)\b/i,
  'Sales execution': dutyRules.sales,
  'Sales leadership': /\b(?:lead\w*|led|manag\w*|oversaw|coach\w*|supervis\w*|build\w*|built|develop\w*)\b.{0,65}\b(?:sales teams?|sales managers?|sales reps?|sales representatives?|sales agents?|account executives?|licensed agents?)\b/i,
  'Revenue operations': /\b(?:revenue operations|sales operations|sales forecast\w*|revenue forecast\w*|quota planning|pipeline forecast\w*|pipeline management|lead rout\w*|sales performance|sales analytics|sales reporting|sales funnel metrics?|pipeline health|pipeline reviews?|territory and coverage models?)\b|\bforecasting\b.{0,45}\b(?:pipeline|sales|revenue)\b/i,
  'CRM administration': /\b(?:custom fields|CRM workflows?|CRM configuration|CRM administration|Salesforce Data Loader|CRM data integrity)\b/i,
  'Service onboarding': /\b(?:(?:customer|client|user|merchant|partner) onboarding|onboard\w* (?:\w+ ){0,3}(?:customers?|clients?|users?|merchants?|partners?)|implementation plans?)\b/i,
  'Operational performance': /\b(?:operational (?:metrics|performance|KPIs?)|performance metrics|key performance indicators|track\w* (?:\w+ ){0,3}(?:KPIs?|metrics|service levels?)|manag\w* (?:\w+ ){0,3}(?:daily operations|workflows|service levels?))\b/i,
  'Inventory and logistics': /\b(?:inventory (?:management|control|reconciliation|planning)|reconcil\w* (?:\w+ ){0,3}(?:inventory|stock)|coordinat\w* (?:\w+ ){0,3}(?:shipments?|deliveries|freight)|material planning|transportation planning)\b/i,
  'Marketing': /\b(?:plan\w*|lead\w*|led|develop\w*|launch\w*|deliver\w*|manage\w*|execut\w*|creat\w*|design\w*|optimiz\w*)\s+(?:[\w-]+\s+){0,3}(?:campaigns?|demand generation|brand strategy|campaign materials?|marketing programs?|co-branded webinars?)\b/i,
  'Legal practice': /\b(?:advis\w*|counsel\w*|interpret\w*|draft\w*|review\w*|negotia\w*)\b.{0,75}\b(?:legal risks?|legal opinions?|legal terms?|contractual terms?|MSAs|DPAs|privacy law|regulatory filings|litigation|pleadings|legal (?:advice|counsel))\b/i,
  'Clinical consulting': /\b(?:clinical (?:consultation|consulting|advisory|account management)|formulary (?:management|strategy|compliance)|(?:clinical|hospital|ambulatory|inpatient) (?:EHR|electronic health record) (?:consulting|implementations?|workflows?|integrations?)|(?:pharmacy practice|medication adherence) (?:programs?|experience))\b/i,
  'Scientific research': /\b(?:conduct\w*|design\w*|perform\w*|publish\w*|analy[sz]\w*|lead\w*|led|develop\w*|validat\w*)\b.{0,70}\b(?:scientific research|original research|laboratory experiments?|clinical research trials?|genomic data|biological data|chemical data|molecular assays?|experimental protocols?)\b/i,
  'Health economics and reimbursement': /\b(?:develop\w*|design\w*|manage\w*|lead\w*|led|model\w*|evaluat\w*|implement\w*)\b.{0,70}\b(?:health economics|payer reimbursement polic(?:y|ies)|market access strateg(?:y|ies)|pharmacoeconomic (?:models?|studies)|payment policy)\b/i,
  'Electrical infrastructure': /\b(?:design\w*|lead\w*|led|deliver\w*|sell\w*|sold|deploy\w*|operat\w*|maintain\w*|engineer\w*|manage\w*|manag(?:ed|ing))\b.{0,85}\b(?:electrical systems?|power distribution|power stability|medium voltage|grid infrastructure|battery energy storage|uninterruptible power suppl(?:y|ies))\b/i,
  'Cost analysis': /\b(?:analy[sz]\w*|estimat\w*|forecast\w*|model\w*|manag\w*|monito\w*|track\w*|assess\w*)\b.{0,65}\b(?:unit costs?|project costs?|cost overruns?|cost curves?|budget variances?|change order costs?|cost baselines?|cost control)\b/i,
  'Quality assurance': /\b(?:quality (?:audits?|assurance|control|checks?)|root cause analysis|corrective actions?|inspect\w* (?:\w+ ){0,3}(?:equipment|products?|components?))\b/i,
  'Budget oversight': /\b(?:budget (?:planning|management|tracking|variance)|manag\w* (?:\w+ ){0,4}budgets?|forecast\w* (?:\w+ ){0,3}(?:costs?|expenses|spend))\b/i,
  'Safety procedures': /\b(?:safety (?:audits?|inspections?|training|procedures)|hazard assessments?|incident investigations?)\b/i,
  'Software engineering': /\b(?:writ\w*|wrote|cod\w*|debug\w*|develop\w*|build\w*|built|test\w*)\b.{0,45}\b(?:code|source code|software (?:components?|services?)|APIs?|web services?|firmware|backend|front[- ]?end|applications?|Apex triggers?|Lightning Web Components?)\b|\b(?:code reviews?|software architecture|CI\/CD|software development)\b/i,
};

const technicalActivities = {
  data: 'Data and analysis', it: 'IT systems',
  healthcare: 'Clinical care', engineering: 'Engineering design and validation',
  finance: 'Financial operations',
  healthcareAdmin: 'Healthcare administration', hr: 'Human resources', service: 'Customer support',
  product: 'Product management', procurement: 'Procurement', trades: 'Skilled trades',
  manufacturing: 'Manufacturing', research: 'Research', logistics: 'Inventory and logistics',
  legal: 'Legal work', cyber: 'Security operations',
  communications: 'Communications', creative: 'Design and creative production',
};

const action = /\b(?:accountable|responsible|led|built|ran|grew|oversaw|taught|drove|wrote|tracked|deployed|trained|coached|managed|improved|launched|implemented|administered|designed|developed|delivered|supervised|organized|coordinated|supported|analyzed|reconciled|prepared|maintained|reduced|increased|created|operated|performed|standardized|mentored|negotiated|resolved|inspected|audited|owned|tested|executed|forecasted|processed|conducted|facilitated|partnered|worked|assessed|reported|rolling out|onboarded)\b/i;
const unverified = /\b(?:aspiring|interested in|seeking to|learning about|familiar with|exposure to|observed|no experience|never|not responsible|did not|didn.t|not certified|not licensed|in progress|expired)\b/i;
const ignoreLine = /https?:\/\/|www\.|[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b(?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]\d{3}[ .-]\d{4}\b/i;
const stopwords = new Set('about across after and applicable business company effectively from have into must other relevant required related strong support team teams that their them these they this through time under using will with work working years your ability skills experience preferred including within demonstrated knowledge position role responsibilities manage management lead leading provide develop ensure'.split(' '));
const baseVerbs = {
  led: 'lead', built: 'build', wrote: 'write', deployed: 'deploy', managed: 'manage', administered: 'administer',
  designed: 'design', developed: 'develop', delivered: 'deliver', coordinated: 'coordinate', supported: 'support',
  analyzed: 'analyze', reconciled: 'reconcile', prepared: 'prepare', maintained: 'maintain', created: 'create',
  operated: 'operate', performed: 'perform', negotiated: 'negotiate', resolved: 'resolve',
  audited: 'audit', tested: 'test', executed: 'execute', forecasted: 'forecast', processed: 'process',
  conducted: 'conduct', assessed: 'assess', implemented: 'implement',
  building: 'build', developing: 'develop', managing: 'manage',
};

const eligibilityOnly = /\b(?:citizen(?:ship)?|nationality|(?:u\.?s\.?|foreign) nationals?|nationals? of|permanent residen(?:ts?|cy)|green[- ]?card|immigration status|clearance|work authori[sz]ation|authori[sz]ed to work|eligible to work|visa sponsorship|export control)\b/i;
const baselineOnly = /\b(?:driver[’']?s? licen[cs]e|reliable transportation|high school (?:diploma|education)|ged|microsoft (?:office|365)|fast[- ]paced team environment|work(?:ing)? with (?:your )?hands|read and write fluently|off[- ]?site training|overnight travel)\b/i;
const logisticsOnly = /^(?:(?:must |(?:demonstrated |proven )?ability to |willingness (?:and ability )?to |be (?:able|willing) to |can )*(?:travel|commute|relocate|reside|lift|bend|twist|stand for|work (?:at heights|on[- ]call|overtime|off[- ]?site|weekends|from ladders)|walk (?:on |across )?(?:job sites|uneven terrain)|use (?:your )?hands|manipulate small|attend (?:off[- ]?site )?training|read and write|speak,? write,? and read)\b|up to \d+% (?:of )?travel|(?:off[- ]?site|out[- ]of[- ]town) training\b|(?:designated )?home[- ]office workspace\b|high[- ]speed internet (?:at home|in (?:the home|place of residence))\b)/i;
const commercialDriving = /\b(?:cdl|commercial driver[’']?s? licen[cs]e)\b/i;
const travelWork = /\btravel (?:booking|industry|management (?:software|system)|and expense management)\b/i;
const travelAvailability = /\b(?:(?:ability|willingness) to travel|(?:must|expected to) travel|(?:frequent|occasional|overnight) travel|travel (?:up to|as required)|\d+\s*%\s+(?:of )?travel)\b/i;
const degree = /\b(?:degree|bachelor|master|doctorate|phd|bs|ba|ms|mba)\b/i;
const educationAlternative = /\b(?:or|in[- ]lieu of)\b[^.;]*\b(?:equivalent|comparable|substitute|(?:relevant|professional|work|practical) experience|\d+\s*(?:\+|or more)?\s*years?)\b|\bequivalent combination\b/i;
const technicalSubjects = /\b(?:sql|python|rust|java(?:script)?|typescript|kubernetes|terraform|linux|aws|azure|gcp|ccnp|ccna|pmp|cdl|autocad|tableau|snowflake|hris|devops|ci\/cd|vmware|vsphere|vcenter|vsan|esxi|apex|soql|sosl|lwc|lightning web components|rest|soap)\b|\bc\+\+/gi;
const subjectAliases = {'lightning web components': 'lwc'};
const generalActivities = new Set(['Training and coaching', 'People management', 'Project delivery',
  'Process improvement', 'Operational performance', 'Budget oversight', 'Safety procedures']);
const roleActivities = {
  software: ['Software engineering'],
  it: ['IT systems'],
  cyber: ['Security operations'],
  data: ['Data and analysis'],
  engineering: ['Engineering design and validation'],
  healthcare: ['Clinical care'],
  legal: ['Legal work', 'Legal practice'],
  trades: ['Skilled trades'],
  research: ['Research'],
  sales: ['Sales execution', 'Sales leadership', 'Revenue operations', 'Customer relationship ownership'],
  success: ['Customer relationship ownership', 'Service onboarding', 'Technology rollout and adoption', 'Commercial partnerships'],
  marketing: ['Marketing'],
  finance: ['Financial operations', 'Cost analysis'],
  logistics: ['Inventory and logistics'],
  projects: ['Project delivery'],
  operations: ['Operational performance', 'Process improvement'],
};

const titleActivities = [
  [/\b(?:counsel|attorney|lawyer)\b/i, ['Legal work', 'Legal practice']],
  [/\bclinical consultant\b/i, ['Clinical consulting']],
  [/\b(?:applied|research|clinical|principal|staff|senior) scientist\b/i, ['Scientific research', 'Research']],
  [/\b(?:health economics|health economist)\b/i, ['Health economics and reimbursement']],
  [/\b(?:power stability|electrical systems director|director.{0,60}electrical systems)\b/i, ['Electrical infrastructure']],
  [/\b(?:cost analyst|cost engineer|cost estimator)\b/i, ['Cost analysis']],
  [/\b(?:GTM|go-to-market|revenue|sales) (?:strategy and |strategy & )?operations\b/i, ['Revenue operations']],
  [/\bpartnerships?\b.*\b(?:lead|director|manager)\b|\b(?:lead|director|manager)\b.*\bpartnerships?\b/i,
    ['Commercial partnerships']],
  [/\bprogram(?:me)? (?:management advisor|manager|director)\b/i, ['Project delivery']],
  [/\bVMware\b|\bvSphere\b/i, ['IT systems']],
  [/\b(?:salesforce|software|full[- ]?stack|back[- ]?end|front[- ]?end|application)\s+(?:developer|engineer)\b/i,
    ['Software engineering']],
];

const licenseTypes = [
  [/\b(?:bar admission|bar membership|licensed attorney|admi\w+ to (?:the )?bar)\b/i,
    /\b(?:active bar (?:admission|membership)|admitted to (?:the )?bar|licensed attorney|bar member in good standing)\b/i],
  [/\bpharmacist\b/i, /\b(?:licensed|registered) pharmacist\b|\bpharmacist licen[cs]e\b|^RPh$/i],
  [/\b(?:registered nurse|RN)\b/i, /\b(?:RN|registered nurs(?:e|ing)) licen[cs]e\b|\blicensed registered nurse\b|^RN$/i],
  [/\b(?:LPN|licensed practical nurs(?:e|ing))\b/i, /\b(?:LPN licen[cs]e|licensed practical nurse)\b|^LPN$/i],
  [/\b(?:CDL|commercial driver)\b/i, /\b(?:CDL|commercial driver[’']?s? licen[cs]e)\b/i],
];
const mandatoryExperience = /\b(?:must (?:also )?have|minimum (?:of )?|\d+\+?\s+years?)\b/i;
const capitalEquipmentSales = /\bcapital equipment (?:transactions?|sales|deals?)\b/i;
const namedIndustry = /\b(?:in|within) the ([a-z-]+(?: [a-z-]+){0,4}) industr(?:y|ies)\b/i;
const exclusiveIndustry = /\bonly candidates with experience in (?:the following industries\s+will be considered\s*:|the following industries\s*:)/i;

const genericPhrases = new Set(['best practices', 'equivalent practical', 'equivalent professional',
  'oral communication', 'written communication', 'attention detail', 'fast paced', 'high school']);

function normalized(text) {
  return text.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}+#]+/gu, ' ').trim();
}

function terms(text) {
  const words = normalized(text).split(' ');
  const pairs = new Set();
  for (let i = 1; i < words.length; i++) {
    const pair = [words[i - 1], words[i]];
    if (pair.every(word => word.length >= 3 && !/^\d+$/.test(word) && !stopwords.has(word))) {
      pairs.add(pair.join(' '));
    }
  }
  return pairs;
}

function concepts(text) {
  const matches = new Set(Object.keys(activities).filter(key => activities[key].test(text)));
  const baseText = text.replace(/\b\w+\b/g, word => Object.hasOwn(baseVerbs, word.toLowerCase()) ? baseVerbs[word.toLowerCase()] : word);
  for (const [key, label] of Object.entries(technicalActivities)) {
    if (dutyRules[key]?.test(baseText)) matches.add(label);
  }
  return [...matches];
}

function profileLines(text) {
  const lines = [];
  for (const raw of text.slice(0, MAX_PROFILE_LENGTH).replace(/•/g, '\n• ').split(/\r?\n|\r/u)) {
    const line = raw.trim();
    const previous = lines.at(-1);
    if (previous && previous.length > 60 && !/[.!?;:]$/.test(previous)
        && /^[a-z]/.test(line) && !action.test(line.split(/\s+/, 1)[0])) {
      lines[lines.length - 1] = previous + ' ' + line;
    } else {
      lines.push(line);
    }
  }
  return lines;
}

export function readProfile(text) {
  const facts = [];
  const knownGaps = new Set();
  for (const line of profileLines(text)) {
    const fact = line.replace(/^[-*•\s]+/, '').trim().slice(0, 500);
    if (fact.length < 5 || ignoreLine.test(fact)) continue;
    const gap = fact.match(/^do not have:\s*(.+)/i);
    if (gap) {
      knownGaps.add(normalized(gap[1]));
    } else if (!unverified.test(fact)) {
      const demonstrated = action.test(fact);
      facts.push({fact, normalized: normalized(fact), demonstrated, concepts: demonstrated ? concepts(fact) : [], terms: demonstrated ? terms(fact) : new Set(), subjects: subjects(fact)});
    }
  }
  return {facts, knownGaps};
}

function requirementStatus(posting, profile) {
  const phrase = normalized(posting);
  if (profile.knownGaps.has(phrase)) return {posting, status: 'Gap'};
  // Confirm simple skills named explicitly in the reviewed profile. Compound
  // requirements, credentials, and duration claims need fuller source evidence.
  const simple = phrase.split(' ').length <= 5
    && !/\d|\b(?:or|and|license|licensure|certified|certification|degree|equivalent|years?|authorization|clearance|registration|experience|proficiency)\b/i.test(phrase);
  const fact = simple && phrase.length >= 3 && profile.facts.find(item => {
    const text = item.normalized;
    return text === phrase || (item.demonstrated && (' ' + text + ' ').includes(' ' + phrase + ' '));
  });
  return fact ? {posting, status: 'Supported by your profile', fact: fact.fact} : {posting, status: 'Unverified'};
}

function inMatchScope(statement) {
  return !/^(?:when you join|benefits and resources|successful completion of (?:an? )?interview|reliable,? punctual attendance)\b/i.test(statement)
    && !eligibilityOnly.test(statement)
    && (!travelAvailability.test(statement) || travelWork.test(statement))
    && (!logisticsOnly.test(statement) || travelWork.test(statement))
    && (!baselineOnly.test(statement) || commercialDriving.test(statement)
      && !/\b(?:reliable transportation|ability to travel|willingness to travel)\b/i.test(statement));
}

export function qualificationIndex(payload, jobs) {
  const result = new Map();
  if (payload?.version !== 1 || !payload.jobs || typeof payload.jobs !== 'object') return result;
  for (const job of jobs) {
    const entry = Object.hasOwn(payload.jobs, job.id) ? payload.jobs[job.id] : undefined;
    if (!job.sourceHash || entry?.catalogSourceHash !== job.sourceHash || !Array.isArray(entry.evidence)) continue;
    const usable = entry.evidence.filter(item => item && ['required', 'preferred'].includes(item.kind)
      && typeof item.text === 'string' && item.text.trim() && inMatchScope(item.text.trim()));
    if (usable.length) result.set(job.id, usable);
  }
  return result;
}

function subjects(text) {
  return [...new Set([...text.matchAll(technicalSubjects)].map(([match]) => {
    const subject = normalized(match);
    return subjectAliases[subject] || subject;
  }))];
}

function postingActivity(text) {
  return {text, concepts: concepts(text), terms: [...terms(text)].filter(value => !genericPhrases.has(value)),
    subjects: subjects(text)};
}

function compareActivity(posting, item) {
  if (!item.demonstrated || (posting.subjects.length && !posting.subjects.some(subject => item.subjects.includes(subject)))) return;
  const shared = posting.concepts.filter(concept => item.concepts.includes(concept));
  const phrases = posting.terms.filter(term => item.terms.has(term));
  const specific = shared.filter(concept => !generalActivities.has(concept));
  if (!shared.length && phrases.length < 2) return;
  return {shared, phrases, specific, weight: Math.min(2, specific.length) * 4
    + Math.min(2, shared.length - specific.length) + Math.min(2, phrases.length) * 2};
}

function qualificationStatus({text, types = []}, profile) {
  const alternative = degree.test(text) && educationAlternative.test(text);
  const credential = (Array.isArray(types) && (types.includes('license') || types.includes('certification')))
    || /\b(?:certification|licensure|certificate|[a-z]+ license)\b/i.test(text);
  const criterion = text.replace(/\s*(?:\((?:required|preferred)\)|(?:is |are )?(?:required|preferred))\.?$/i, '').trim();
  const exact = requirementStatus(criterion, profile);
  if (exact.status === 'Gap' && !alternative) return {...exact, posting: text};
  if (credential || degree.test(text) && !alternative) {
    const named = profile.facts.find(item => item.normalized === normalized(criterion));
    return named ? {posting: text, status: 'Named in résumé', fact: named.fact}
      : {posting: text, status: 'Unverified'};
  }
  if (exact.status === 'Supported by your profile' && !alternative) return {...exact, posting: text};
  const posting = postingActivity(text);
  let best;
  for (const item of profile.facts) {
    const pair = compareActivity(posting, item);
    if (!pair || (!pair.specific.length && pair.phrases.length < 2)) continue;
    if (!best || pair.weight > best.weight) best = {...pair, fact: item.fact};
  }
  return best ? {posting: text, status: 'Related experience', fact: best.fact}
    : {posting: text, status: 'Unverified'};
}

function coreActivities(job, postings) {
  // Specialty titles can be more precise than the catalog's job-function classification.
  const titleMatch = titleActivities.find(([pattern]) => pattern.test(job.title));
  if (titleMatch) return titleMatch[1];
  if (Object.hasOwn(roleActivities, job.primaryJobFunction)) return roleActivities[job.primaryJobFunction];
  return [...new Set(postings.flatMap(posting => posting.concepts))].filter(value => !generalActivities.has(value));
}

function pairEvidence(job, statements, profile, frequency, catalogSize) {
  const postings = statements.map(postingActivity);
  const core = coreActivities(job, postings);
  const candidates = [];
  for (const posting of postings) {
    posting.terms = posting.terms.filter(term => (frequency.get(term) || 0) <= Math.max(5, catalogSize / 12));
    for (const item of profile.facts) {
      const match = compareActivity(posting, item);
      if (!match) continue;
      const coreMatch = core.length ? core.some(concept => match.shared.includes(concept)) : true;
      candidates.push({...match, core: coreMatch, fact: item.fact, factKey: item.normalized, posting: posting.text});
    }
  }

  const pairs = [];
  const usedFacts = new Set();
  const usedPostings = new Set();
  const usedSignals = new Set();
  for (const pair of candidates.sort((a, b) => Number(b.core) - Number(a.core) || b.weight - a.weight)) {
    const signals = [...pair.shared, ...pair.phrases];
    if (usedFacts.has(pair.factKey) || usedPostings.has(pair.posting) || signals.every(signal => usedSignals.has(signal))) continue;
    pairs.push(pair);
    usedFacts.add(pair.factKey);
    usedPostings.add(pair.posting);
    for (const signal of signals) usedSignals.add(signal);
    if (pairs.length === 3) break;
  }
  return pairs.some(pair => pair.core) ? pairs : [];
}

function missingRequiredEvidence(requirement, profile) {
  const {text} = requirement;
  if (/\b(?:licen[cs]e|licensure|licensed|bar admission|bar membership|admi\w+ to (?:the )?bar)\b/i.test(text)) {
    const licenses = licenseTypes.filter(([pattern]) => pattern.test(text));
    if (licenses.length && !/\b(?:obtain|eligible for|within \d+)\b/i.test(text)) {
      return !profile.facts.some(fact => licenses.some(([, held]) => held.test(fact.fact)));
    }
  }
  const industries = exclusiveIndustry.test(text) ? text.split(exclusiveIndustry).at(-1)
    : mandatoryExperience.test(text) ? text.match(namedIndustry)?.[1] : null;
  if (industries) {
    const alternatives = industries.split(/\s*(?:[,;/]|\bor\b)\s*/i)
      .map(normalized).filter(industry => industry.trim() && industry !== 'related');
    if (alternatives.length && !/\b(?:related|equivalent|comparable) industr/i.test(text)) {
      return !profile.facts.some(fact => alternatives.some(industry => (' ' + fact.normalized + ' ').includes(' ' + industry + ' ')));
    }
  }
  if (mandatoryExperience.test(text) && capitalEquipmentSales.test(text)) {
    return !profile.facts.some(fact => fact.demonstrated && capitalEquipmentSales.test(fact.fact));
  }
  const tools = subjects(text);
  if (mandatoryExperience.test(text) && tools.length && !/\bor\b|\bequivalent\b/i.test(text)) {
    return tools.some(tool => !profile.facts.some(fact => fact.demonstrated && fact.subjects.includes(tool)));
  }
  return false;
}

function eligible(job, options, today) {
  if (job.organizerUnavailable || !isSearchCurrent(job, today)) return false;
  if (options.arrangement === 'on-site' && job.arrangementBasis === 'listed-location') return false;
  return matchesState(job, options.state, options.arrangement);
}

export function rankMatches(jobs, profile, options = {}, today = todayInNewYork()) {
  const candidates = [...new Map(jobs.filter(job => eligible(job, options, today)).map(job => [job.id, job])).values()];
  const frequency = new Map();
  for (const job of candidates) {
    const phrases = new Set((job.functionContext?.duties || []).flatMap(duty => [...terms(duty)]));
    for (const phrase of phrases) frequency.set(phrase, (frequency.get(phrase) || 0) + 1);
  }
  const matches = [];
  for (const job of candidates) {
    const context = job.functionContext;
    const evidence = options.qualifications?.get(job.id) || [];
    const required = evidence.filter(item => item.kind === 'required');
    if (required.some(item => missingRequiredEvidence(item, profile))) continue;
    const hasDuties = Boolean(context?.duties?.length);
    // Some listings only expose qualifications. Require the same work evidence
    // for those listings and disclose where the evidence came from.
    const statements = hasDuties ? context.duties : required
      .map(item => item.text)
      .filter(text => !degree.test(text) || educationAlternative.test(text));
    const duties = pairEvidence(job, statements, profile, frequency, candidates.length);
    if (!duties.length) continue;
    const requirements = evidence.length
      ? required.map(item => qualificationStatus(item, profile))
      : (context?.requiredSkills || []).map(item => requirementStatus(item, profile));
    const preferred = evidence.length
      ? evidence.filter(item => item.kind === 'preferred').map(item => qualificationStatus(item, profile)).filter(item => item.fact)
      : (context?.preferredSkills || []).map(item => requirementStatus(item, profile))
        .filter(item => item.status === 'Supported by your profile');
    // With no required qualifications to review, a loose match to one duty
    // is too little evidence to recommend a posting.
    if (!requirements.length && duties.length < 2
        && !duties[0].phrases.length) continue;
    const gaps = requirements.filter(item => item.status === 'Gap').length;
    const strong = evidence.length && requirements.length
      && requirements.every(item => item.status === 'Supported by your profile');
    const category = strong ? 'Strong evidence' : 'Needs verification';
    const core = duties.filter(duty => duty.core);
    const direct = core.filter(duty => duty.specific.length || duty.phrases.length).length;
    if (!direct && !/^(?:projects|operations)$/.test(job.primaryJobFunction || '') && job.primaryJobFunction) continue;
    const strength = core.reduce((sum, duty) => sum + duty.weight, 0);
    matches.push({job, duties, requirements, preferred, category, gaps, strength, direct, hasDuties});
  }
  return matches.sort((a, b) => a.gaps - b.gaps || b.direct - a.direct || b.strength - a.strength
    || Number(b.hasDuties) - Number(a.hasDuties)
    || b.job.postedAt.localeCompare(a.job.postedAt) || a.job.id.localeCompare(b.job.id)).slice(0, MATCH_LIMIT);
}
