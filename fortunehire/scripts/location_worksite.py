"""User-selected fallback after employer statements and U.S. geography validation."""
import re

LOCATION_BASIS='listed-location'
LOCATION_REASON='On-site classification based on the employer-listed city/state; the employer did not state a work arrangement.'

def remote_location_states(locations):
    """Only explicit remote location labels establish remote eligibility."""
    return sorted({loc['state'] for loc in locations if re.fullmatch(r'remote(?:\s*[-,]\s*[^,]+)?|work\s+at\s+home|.+\s+-\s+remote',loc.get('city','').strip(),re.I)})

def use_listed_location(arrangement,locations,evidence=''):
    if arrangement!='unknown' or evidence or not locations:return False
    for location in locations:
        city=location.get('city','').strip();state=location.get('state','').strip()
        if not city or not state:return False
        if city.casefold()==state.casefold() and state!='New York':return False
        if re.search(r'\b(?:remote|virtual|multiple|various|nationwide|anywhere)\b',city,re.I):return False
        if re.search(r'\b(?:work\s+(?:at|from)\s+home|home\s*(?:office|based))\b',city,re.I):return False
        if re.fullmatch(r'(?:US|USA|United States(?: of America)?|all(?: locations)?|home(?: office| based)?|not specified|not available|unknown|unspecified|n/?a)',city,re.I):return False
    return True

def apply_location_policy(job, *, assume_on_site=True):
    if job.get('arrangementReviewRequired'):return job
    if job['arrangement']=='remote' and job.get('remoteScope')!='nationwide' and not job.get('evidence',{}).get('remoteRestriction'):
        states=sorted(set(job.get('eligibleStates',[]))|set(remote_location_states(job['locations'])))
        if states:
            return {**job,'remoteScope':'states','eligibleStates':states}
    if job['arrangement']=='unknown' and not job.get('evidence',{}).get('arrangement') and job.get('companyId') not in ('salesforce','microsoft','nvidia'):
        remote_states=remote_location_states(job['locations'])
        if remote_states:
            return {**job,'arrangement':'remote','remoteScope':'states','eligibleStates':remote_states,'locationNote':'Remote in '+', '.join(remote_states)+'; employer-listed locations: '+job['locationNote'],'evidence':{**job.get('evidence',{}),'arrangement':'Employer-listed job location is Remote; eligibility is limited to its named states.'}}
    if not assume_on_site or not use_listed_location(job['arrangement'],job['locations'],job.get('evidence',{}).get('arrangement','')):return job
    # Keep the employer-evidence object and real check dates intact. This is
    # a disclosed classification policy, not an employer worksite statement.
    return {**job,'arrangement':'on-site','arrangementBasis':LOCATION_BASIS,'arrangementNote':LOCATION_REASON}

def apply_publication_policy(jobs):
    # Retained records also receive classification fixes, without renewing dates.
    return [apply_location_policy(job) for job in jobs]


def explicit_remote_states(description, state_names):
    """Read complete state lists from explicit remote hiring restrictions."""
    names = {name.casefold(): name for name in state_names.values()}
    state_list = r"(?:one of the following states:\s*)?([^.!?\n]+)"
    patterns = (
        (False, r"\b(?:(?:this|the) remote (?:role|position|job) is (?:only available|only open) in|"
                r"(?:remote )?(?:applicants|candidates) must (?:live|reside|be based|be located) in)\s+" + state_list),
        (True, r"\b(?:(?:this|the) (?:remote )?(?:role|position|job) (?:is not available|may not be performed) in|"
               r"(?:remote )?(?:applicants|candidates) (?:may|must) not (?:live|reside|be based|be located) in)\s+" + state_list),
        (False, r"\b(?:this|the) (?:remote )?(?:role|position|job) is "
                r"(?:open|available) to (?:applicants|candidates) in\s+" + state_list + r"\s+only(?=[.!?\n]|$)"),
    )
    allowed, excluded, evidence = set(), set(), []
    for is_exclusion, pattern in patterns:
        for match in re.finditer(pattern, description, re.I):
            entries = re.split(r"\s*(?:[,;]|\band\b|\bor\b)\s*", match[1])
            states = [state_names.get(part) or names.get(part.casefold()) for part in map(str.strip, entries) if part]
            if states and all(states):
                (excluded if is_exclusion else allowed).update(states)
                evidence.append(match[0].strip())
    return sorted(allowed), sorted(excluded), " ".join(dict.fromkeys(evidence))


def regional_remote_restriction(description):
    """Preserve hard regional or time-zone limits without expanding them to states."""
    geography = r"(?:\b(?:time\s*zones?|East Coast|West Coast|Midwest|Northeast|Southeast|Southwest|Pacific Northwest)\b|"
    geography += r"\b(?:Eastern|Central|Mountain|Pacific|Western) (?:hours|states|U\.?S\.?|United States)\b)"
    requirement = r"\b(?:only|must|require[sd]?|located in|based in|reside in|live in|within|limited to)\b"
    accepts_candidates = r"\b(?:applicants?|candidates?|remote|location|live|reside|(?:be )?based|work(?:ing)? hours)\b"
    for line in description.splitlines():
        if len(line) <= 650 and all(re.search(pattern, line, re.I)
                                    for pattern in (geography, requirement, accepts_candidates)):
            return line.strip()
    return ''
