"""Keep upstream service outages visible without treating them as code failures."""
import json,re
from pathlib import Path

VERIFIED_HEALTH = {'successful', 'verified-zero-eligible'}


def source_health(result):
    """Classify evidence from this run, independent of retained inventory."""
    verified = result.get('verifiedPostings', 0)
    errors = result.get('errors', [])
    if errors:
        return ('degraded' if verified or result.get('resolvedCandidates') else 'failed'), errors[0]['error']
    warnings = result.get('warnings', []) + result.get('discoveryWarnings', [])
    if warnings:
        return 'degraded', warnings[0]['error']
    if result.get('quarantinedCandidates', 0):
        return 'degraded', 'Discovered candidates remain quarantined'
    if verified:
        return 'successful', None
    if (result.get('discovered') == result.get('resolvedCandidates')
            and not result.get('discoveryLimited')
            and (result.get('discovered') or result.get('verifiedEmptyDiscovery'))
            and not result.get('pendingClosureChecks')):
        return 'verified-zero-eligible', None
    if not result.get('checked'):
        if result.get('discovered') and result.get('cachedRejectedCandidates') == result['discovered']:
            return 'degraded', 'All discovered candidates were skipped using cached rejections'
        return 'degraded', 'Discovery produced no posting checks that could establish eligibility'
    return 'degraded', 'No eligible postings verified and discovery or verification coverage was incomplete'


def source_status(previous, health, reason, *, attempted=None, completed=None):
    verified = previous.get('lastSuccessfulVerifiedAt')
    if health in VERIFIED_HEALTH:
        verified = completed
    return {
        'health': health,
        'healthReason': reason,
        'lastAttemptAt': attempted or previous.get('lastAttemptAt'),
        'lastCompletedAt': completed or previous.get('lastCompletedAt'),
        'lastSuccessfulVerifiedAt': verified,
        'lastSuccessfulAt': verified,
        **({'legacyReportedSuccessAt': previous['legacyReportedSuccessAt']}
           if previous.get('legacyReportedSuccessAt') else {}),
    }


def reconcile_totals(before, after, expired_ids, rejected):
    """Closure and expiry describe records; only ID differences change dataset size."""
    previous = {job['id']: job for job in before}
    final = {job['id']: job for job in after}
    shared = previous.keys() & final.keys()
    removed = previous.keys() - final.keys()
    return {
        'previousTotal': len(previous),
        'newlyAdded': len(final.keys() - previous.keys()),
        'confirmedClosures': sum(previous[key]['status'] == 'reviewed' and final[key]['status'] == 'closed'
                                 for key in shared),
        'expiredPreviouslyPublished': len(expired_ids),
        'expiredRecordRemovals': len(removed & expired_ids),
        'rejectedNewCandidates': rejected,
        'retentionRemovals': len(removed - expired_ids),
        'finalTotal': len(final),
    }


def availability_failures(report):
    failures=[(company,error.get('error','')) for company,result in report.get('sources',{}).items() for error in result.get('errors',[])]
    return failures if failures and all(re.fullmatch(r'Employer request failed: HTTP 5\d\d|Employer service unavailable: Workday outage redirect',message) for company,message in failures) else None

def check(path):
    report=json.loads(Path(path).read_text(encoding='utf-8'))
    failures=availability_failures(report)
    if failures is None:
        print('Collection failed for a reason requiring investigation. See collection-status.json.');return 1
    for company,message in failures:
        print(f'::warning title=Employer service unavailable::{company}: {message}. Previous check dates are retained; source health remains visible on the website.')
    print('Partial refresh completed. Employer availability errors remain in the published status report.')
    return 0

if __name__=='__main__':raise SystemExit(check('public/data/collection-status.json'))
