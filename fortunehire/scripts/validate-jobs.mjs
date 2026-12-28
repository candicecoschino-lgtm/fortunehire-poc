import {readFile} from 'node:fs/promises';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {parseArgs} from 'node:util';
import {validateJobs} from '../public/jobs.js';

const {values} = parseArgs({options: {root: {type: 'string'}, 'progress-report': {type: 'string'}}});
const root = values.root ? pathToFileURL(resolve(values.root, 'public/data') + '/')
  : new URL('../public/data/', import.meta.url);
const read = async path => JSON.parse(await readFile(path, 'utf8'));
const data = await read(new URL('jobs.json', root));
const companies = (await read(new URL('companies.json', root))).companies;
const jobs = validateJobs(data, companies);

if (data.automation?.schemaVersion === 2) {
  const report = data.automation;
  const counts = report.reconciliation;
  const total = counts.previousTotal + counts.newlyAdded - counts.expiredRecordRemovals - counts.retentionRemovals;
  if (!report.completedAt || total !== counts.finalTotal || total !== jobs.length) {
    throw Error('Collection report does not reconcile with the publication dataset');
  }
}
if (values['progress-report']) {
  const progress = await read(values['progress-report']);
  const report = await read(new URL('collection-status.json', root));
  if (!progress.completedAt || progress.completedAt !== report.completedAt || progress.attemptedAt !== report.attemptedAt
    || JSON.stringify(report) !== JSON.stringify(data.automation)) {
    throw Error('Collection did not finish preparing a consistent publication dataset');
  }
}
console.log(`Validated ${jobs.length} official job records.`);
