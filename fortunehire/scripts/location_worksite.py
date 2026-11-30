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
    if job.get('arrangementReviewRequired') or job.get('evidence',{}).get('remoteTerritory'):return job
    if job['arrangement']=='remote' and job.get('remoteScope')!='nationwide':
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


def role_remote_territory(company, description, locations, state_names):
    """Return an explicitly stated hiring territory and the employer text."""
    location_states = sorted({loc['state'] for loc in locations})
    names = {name.casefold(): name for name in state_names.values()}
    state_pattern = '|'.join(re.escape(name) for name in sorted(names, key=len, reverse=True))

    def states_in(text):
        named = {names[match.casefold()] for match in re.findall(r'\b(?:'+state_pattern+r')\b', text, re.I)}
        coded = {state_names[code] for code in re.findall(r'\b[A-Z]{2}\b', text) if code in state_names}
        return sorted(named | coded)

    if company=='mckesson':
        residence = re.search(r'^Must reside in territory\b', description, re.M|re.I)
        if residence:
            heading = re.search(r'^Looking for (?:a candidate|candidates) located(?: in)?:[^\n]*', description, re.M|re.I)
            evidence = residence[0]
            if heading:
                lines = [heading[0].strip()]
                if lines[0].endswith(':'):
                    for line in filter(None, map(str.strip, description[heading.end():].splitlines())):
                        if not re.search(r',\s*[A-Z]{2}\b', line):
                            break
                        lines.append(line)
                evidence += '. ' + ' '.join(lines)
            codes = re.findall(r',\s*([A-Z]{2})\b', evidence)
            return sorted({state_names[code] for code in codes if code in state_names}), evidence
        richmond = re.search(r'\bCustomer Implementation Coordinator located in the Richmond, Virginia area\b', description, re.I)
        if richmond:
            return ['Virginia'], richmond[0]

    if company=='humana':
        residence = re.search(r'\bMust reside in the designated local territory to effectively serve the community\.', description, re.I)
        if residence and location_states:
            area = re.search(r'^We are looking for candidates[^\n]*', description, re.M|re.I)
            return location_states, (area[0]+' ' if area else '')+residence[0]

    patterns = {
        'cisco': r'\bThis role can be performed remote within ([^\n]+)',
        'ge-vernova': r'\bthis role is based in (Missouri or Kansas)[^\n.]*',
        'unitedhealth-group': r'\bIf you (?:are located in|live in) (.{1,120}?),\s+you will have the flexibility to (?:work remotely|telecommute)\b',
    }
    if company in patterns:
        statement = re.search(patterns[company], description, re.I)
        if company=='unitedhealth-group':
            market = re.search(r'\bPermanent residence within a commutable distance to one of the following markets[^\n]+', description, re.I)
            if market:
                return states_in(market[0]), market[0]
            if not statement:
                statement = re.search(r'\bReside within the state of ([A-Za-z ]+?)(?=[.\n]|$)', description, re.I)
        if statement:
            states = states_in(statement[1])
            if company=='unitedhealth-group':
                metro_states = {'Boston':'Massachusetts', 'Houston':'Texas', 'Indianapolis':'Indiana', 'So Cal':'California'}
                states = sorted(set(states) | {state for city,state in metro_states.items()
                                               if re.search(r'\b'+city+r'\b',statement[1],re.I)})
            if states:
                return states, statement[0]
    explicit = re.search(
        r'^(?:(?:This|The) remote (?:role|position|job) is (?:only available|only open) in|'
        r'Remote (?:applicants|candidates) must (?:live|reside) in)\s+'
        r'(?:one of the following states:\s*)?([^\n.]+)', description, re.M|re.I)
    if explicit:
        entries = re.split(r'\s*(?:[,;]|\band\b|\bor\b)\s*', explicit[1])
        possible = [state_names.get(entry.strip()) or names.get(entry.strip().casefold())
                    for entry in entries if entry.strip()]
        if possible and all(possible):
            return sorted(set(possible)), explicit[0]
    return [], ''
