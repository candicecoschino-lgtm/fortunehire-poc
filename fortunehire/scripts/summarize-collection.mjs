import {readFile} from 'node:fs/promises';

const report = JSON.parse(await readFile(process.argv[2], 'utf8'));
const cell = value => String(value ?? '—').replaceAll('|', '\|').replace(/[\r\n]+/g, ' ');
console.log(report.completedAt ? 'Collection execution completed.' : 'Collection execution has no recorded completion.');
console.log('\n| Employer | Health | Discovered | Checked | Verified | Quarantined | Active | Check older than 7 days | Reason |');
console.log('| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |');
for (const [employer, source] of Object.entries(report.sources)) {
  const values = [employer, source.health, source.discovered, source.checked, source.verifiedPostings,
    source.quarantinedCandidates, source.activeTracked, source.outdatedVerification, source.healthReason];
  console.log(`| ${values.map(cell).join(' | ')} |`);
}
if (report.reconciliation) {
  console.log('\n### Dataset reconciliation\n');
  const totals = report.reconciliation;
  console.log(`- Previous total: ${totals.previousTotal}`);
  console.log(`- Newly added records: ${totals.newlyAdded}`);
  console.log(`- Confirmed closures: ${totals.confirmedClosures}`);
  console.log(`- Previously published records expired: ${totals.expiredPreviouslyPublished} (${totals.expiredRecordRemovals} removed)`);
  console.log(`- Rejected new candidates: ${totals.rejectedNewCandidates}`);
  console.log(`- Other retention removals: ${totals.retentionRemovals}`);
  console.log(`- Final total: ${totals.finalTotal}`);
}
