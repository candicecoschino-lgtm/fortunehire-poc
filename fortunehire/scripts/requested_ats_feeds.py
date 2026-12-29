"""Read only the reviewed, employer-linked public ATS tenants."""

from datetime import date, datetime
import html
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from employer_adapters import Document, text


ASHBY = "jobs.ashbyhq.com"
GREENHOUSE = "job-boards.greenhouse.io"
CRIBL = "cribl.io"
GREENHOUSE_API = "boards-api.greenhouse.io"
BOARDS = {
    "gitlab": (GREENHOUSE, "gitlab", "GitLab", "about.gitlab.com"),
    "trm-labs": (ASHBY, "trm-labs", "TRM Labs", "www.trmlabs.com"),
    "elevenlabs": (ASHBY, "ElevenLabs", "ElevenLabs", "elevenlabs.io"),
    "chainguard": (GREENHOUSE, "chainguard", "Chainguard", "www.chainguard.dev"),
    "cribl": (CRIBL, "cribl", "Cribl", CRIBL),
    "temporal": (ASHBY, "temporal", "Temporal Technologies", "temporal.io"),
    "clickhouse": (ASHBY, "clickhouse", "ClickHouse", "clickhouse.com"),
    "grafana-labs": (GREENHOUSE, "grafanalabs", "Grafana Labs", "grafana.com"),
    "tailscale": (GREENHOUSE, "tailscale", "Tailscale", "tailscale.com"),
    "ashby": (ASHBY, "Ashby", "Ashby", "www.ashbyhq.com"),
    "huntress": (GREENHOUSE, "huntress", "Huntress Labs", "www.huntress.com"),
    "cresta": (GREENHOUSE, "cresta", "Cresta", "cresta.com"),
    "chime": (GREENHOUSE, "chime", "Chime Financial, Inc", "chime.com"),
    "reddit": (GREENHOUSE, "reddit", "Reddit", "redditinc.com"),
    "anthropic": (GREENHOUSE, "anthropic", "Anthropic", "www.anthropic.com"),
    "ramp": (ASHBY, "ramp", "Ramp", "ramp.com"),
    "supabase": (ASHBY, "supabase", "Supabase", "supabase.com"),
    "openai": (ASHBY, "openai", "OpenAI", "openai.com"),
    "perplexity": (ASHBY, "Perplexity", "Perplexity", "www.perplexity.ai"),
}
HOSTS = {board[0] for board in BOARDS.values()}
ROLE_TEXT_BOARDS = {"gitlab", "trm-labs", "elevenlabs"}
ACTIVE_CAP = 40
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
US_OFFICES = {
    "Austin": "TX", "Boston": "MA", "New York": "NY", "New York City": "NY",
    "Palo Alto": "CA", "San Francisco": "CA", "Seattle": "WA",
    "San Diego": "CA", "Chicago": "IL", "Los Angeles": "CA",
    "Washington": "DC", "Washington DC": "DC", "Washington D.C.": "DC",
}
US_COUNTRIES = {"US", "USA", "UNITED STATES", "UNITED STATES OF AMERICA"}
US_HINTS = {*map(str.casefold, US_OFFICES), "us remote", "united states"}
CLICKHOUSE_US_METROS = US_HINTS | {"charlotte", "dallas", "denver", "houston"}
CLICKHOUSE_US_REGIONS = {"NAMER and LatAm", "Europe or US", "Western US"}


def role(url):
    target = urlsplit(url)
    if target.scheme != "https" or target.fragment:
        return None
    if target.netloc == CRIBL and target.path == "/job-detail/":
        match = re.fullmatch(r"gh_jid=([0-9]+)", target.query)
        return ("cribl", match[1]) if match else None
    if target.query:
        return None
    for company, (host, board, _, _) in BOARDS.items():
        if target.netloc != host:
            continue
        parts = target.path.removeprefix("/").removesuffix("/").split("/")
        if host == GREENHOUSE and len(parts) == 3 and parts[:2] == [board, "jobs"]:
            if re.fullmatch(r"[0-9]+", parts[2]):
                return company, parts[2]
        if host == ASHBY and len(parts) == 2 and parts[0].casefold() == board.casefold():
            if re.fullmatch(UUID, parts[1]):
                return company, parts[1]
    return None


def original_date(value):
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is not None:
            return moment.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    except (TypeError, ValueError):
        pass
    return ""


def greenhouse_role_url(url, company, req):
    """Normalize reviewed aliases for exact Greenhouse-backed postings."""
    if company == "chime" and url in (
        f"https://boards.greenhouse.io/chime/jobs/{req}?gh_jid={req}",
        f"https://{GREENHOUSE}/chime/jobs/{req}?gh_jid={req}",
    ):
        return f"https://{GREENHOUSE}/chime/jobs/{req}"
    return url


def greenhouse_json(client, board, suffix=""):
    status, body = client.get(f"https://{GREENHOUSE_API}/v1/boards/{board}/jobs{suffix}")
    return status, json.loads(body) if status == 200 else None


def ashby_data(body, company):
    _, board, name, corporate = BOARDS[company]
    marker = re.search(r"window\.__appData\s*=\s*", body)
    if not marker:
        raise ValueError("Missing public Ashby page data")
    data, _ = json.JSONDecoder().raw_decode(body[marker.end():])
    organization = data.get("organization") or {}
    website = urlsplit(organization.get("publicWebsite") or "")
    if (organization.get("name") != name or organization.get("hostedJobsPageSlug") != board
            or website.scheme != "https" or website.netloc != corporate):
        raise ValueError("Unexpected Ashby employer tenant")
    return data


def ramp_inventory(client):
    status, body = client.get("https://ramp.com/careers")
    if status != 200:
        raise ValueError("Ramp careers inventory unavailable")
    scripts = re.findall(r'<script>self\.__next_f\.push\((\[.*?\])\)</script>', body, re.S)
    for script in scripts:
        if r'\"initialJobs\"' not in script:
            continue
        payload = json.loads(script)[1]
        marker = re.search(r'"initialJobs":\s*', payload)
        if marker:
            rows, _ = json.JSONDecoder().raw_decode(payload[marker.end():])
            if isinstance(rows, list) and rows:
                return rows
    raise ValueError("Missing public Ramp careers inventory")


def ramp_discovery(client, board_client):
    rows = ramp_inventory(board_client)
    client.ramp_postings = {}
    found, dates = {}, {}
    for row in rows:
        req, url = row.get("id"), row.get("jobUrl", "")
        if row.get("isListed") is not True or role(url) != ("ramp", req) or row.get("applyUrl") != url + "/application":
            continue
        locations = [row, *(row.get("secondaryLocations") or [])]
        countries = {str(((loc.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")).upper()
                     for loc in locations}
        if countries.intersection(US_COUNTRIES) or any(loc.get("location") == "Remote (US)" for loc in locations):
            client.ramp_postings[req] = row
            found[req] = url
            dates[req] = original_date(row.get("publishedAt"))
    return found, dates


def supabase_discovery(client):
    status, body = client.get("https://supabase.com/careers")
    node = Document(body).find("script", id="__NEXT_DATA__") if status == 200 else None
    if not node:
        raise ValueError("Supabase careers inventory unavailable")
    data = json.loads("".join(part for part in node["children"] if isinstance(part, str)))
    groups = data.get("props", {}).get("pageProps", {}).get("jobs")
    if not isinstance(groups, dict) or not all(isinstance(rows, list) for rows in groups.values()):
        raise ValueError("Missing public Supabase careers inventory")
    found, dates = {}, {}
    for rows in groups.values():
        for row in rows:
            req, url = row.get("id"), row.get("jobUrl", "")
            if (row.get("isListed") is not True or role(url) != ("supabase", req)
                    or row.get("applyUrl") != url + "/application"):
                continue
            found[req] = url
            # Ashby's publishedAt is a discovery hint. Only the verified role's
            # JobPosting date controls eligibility for display.
            dates[req] = original_date(row.get("publishedAt"))
    return found, dates


def supabase_location(row, posting):
    label = str(posting.get("locationName") or "").strip()
    if not label.casefold().startswith("remote, ") or posting.get("workplaceType") not in (None, "Remote"):
        return
    if not row.get("jobLocationType"):
        row["jobLocationType"] = "TELECOMMUTE"
    if label.casefold() == "remote, usa":
        requirements = row.get("applicantLocationRequirements") or []
        requirements = [requirements] if isinstance(requirements, dict) else requirements
        countries = {str(item.get("name", "")).upper() for item in requirements if item.get("@type") == "Country"}
        if not countries:
            row["applicantLocationRequirements"] = [*requirements, {"@type": "Country", "name": "United States"}]
        if not countries or countries.intersection(US_COUNTRIES):
            row["_verifiedUsRemoteLocation"] = True
    elif label.casefold() in ("remote, global", "remote, amer") or label.endswith(", US"):
        # Broad regions establish U.S. coverage without a state-level claim.
        # Keep any employer-listed metro restriction visible on the job.
        row["_verifiedUsRemoteLocation"] = True
        row["_remoteLocationNote"] = "Employer location: " + label


def discover(client, client_factory):
    company = client.ats_company
    host, board, _, _ = BOARDS[company]
    if client.host != host:
        raise ValueError("Unexpected employer ATS host")
    found, dates = {}, {}
    if host in (GREENHOUSE, CRIBL):
        client.greenhouse_api = client_factory(GREENHOUSE_API)
        status, data = greenhouse_json(client.greenhouse_api, board)
        if company == "cribl" and status != 200:
            raise ValueError(f"Cribl public Greenhouse inventory unavailable (HTTP {status})")
        rows = data.get("jobs") if status == 200 else None
        if not isinstance(rows, list) or (data.get("meta") or {}).get("total") != len(rows):
            raise ValueError("Incomplete public Greenhouse job inventory")
        for row in rows:
            if company in ("grafana-labs", "tailscale", "huntress", "gitlab") and not greenhouse_us_location(company, row):
                continue
            if company == "gitlab" and re.search(
                    r"\b(?:expression of interest|talent (?:pool|community|network)|prospects)\b",
                    row.get("title", ""), re.I):
                continue
            req = str(row.get("id", ""))
            url = greenhouse_role_url(row.get("absolute_url", ""), company, req)
            posted = original_date(row.get("first_published"))
            if posted and row.get("internal_job_id") and role(url) == (company, req):
                found[req], dates[req] = url, posted
    elif company == "ramp":
        found, dates = ramp_discovery(client, client_factory("ramp.com"))
    elif company == "supabase":
        found, dates = supabase_discovery(client_factory("supabase.com"))
    else:
        status, body = client.get(f"https://{host}/{board}")
        if status != 200:
            raise ValueError("Ashby public board unavailable")
        rows = (ashby_data(body, company).get("jobBoard") or {}).get("jobPostings")
        if not isinstance(rows, list):
            raise ValueError("Missing public Ashby job inventory")
        hints = US_HINTS
        if company == "temporal":
            hints = US_HINTS | {"united states (remote)", "san francisco, california", "seattle, washington",
                                "atlanta, georgia", "chicago, illinois"}
        if company == "ashby":
            hints = {"remote - us"}
        if company == "clickhouse":
            hints = CLICKHOUSE_US_METROS | set(map(str.casefold, CLICKHOUSE_US_REGIONS))
        if company == "trm-labs":
            hints = US_HINTS | {"north america", "san francisco, california", "portland, or", "los angeles, california"}
        if company == "elevenlabs":
            hints = US_HINTS | {"washington, d.c.", "remote", "north america"}
        for row in rows:
            req = row.get("id", "")
            locations = [row, *(row.get("secondaryLocations") or [])]
            if re.fullmatch(UUID, req) and any(
                str(location.get("locationName", "")).casefold() in hints for location in locations
            ):
                found[req] = f"https://{host}/{board.lower() if company == 'elevenlabs' else board}/{req}"
    if not found:
        raise ValueError("No verified employer job links in ATS inventory")
    client.board_postings_observed = len(rows) if company in ROLE_TEXT_BOARDS | {"clickhouse", "grafana-labs", "tailscale", "ashby", "huntress"} else None
    client.discovery_dates = dates
    client.discovery_limited = True
    client.discovery_warnings = []
    return found


CHAINGUARD_REMOTE_STATES = {"California", "Georgia", "Illinois", "Massachusetts", "New York",
                            "Tennessee", "Texas", "Washington DC"}
CRIBL_REMOTE_METROS = {
    "Austin, Texas", "Chicago, Illinois", "New York City, New York", "San Francisco, California",
    "Boston, Massachusetts", "Atlanta, Georgia", "Miami, Florida", "Houston, Texas", "Cincinnati, Ohio",
    "St. Louis, Missouri", "Tallahassee, Florida", "Nashville, Tennessee", "Orlando, Florida", "Washington, D.C.",
}


def greenhouse_remote_location(source, company, labels):
    labels = [label.strip() for label in labels]
    if company == "chainguard":
        states = [label.removesuffix(" - Remote") for label in labels if label.endswith(" - Remote")]
        states = ["DC" if state == "Washington DC" else state for state in states if state in CHAINGUARD_REMOTE_STATES]
        us_remote = "United States - Remote" in labels
    else:
        states = []
        metros = [label.removeprefix("Remote - ") for label in labels if label.startswith("Remote - ")]
        us_remote = "Remote - United States" in labels or bool(set(metros) & CRIBL_REMOTE_METROS)
    if states or us_remote:
        # A U.S. label establishes country, while many roles require regional
        # residence. Leave state scope unknown unless the role specifies it.
        source.update(jobLocationType="TELECOMMUTE", _verifiedUsRemoteLocation=True,
                      _remoteLocationNote="Employer location: " + "; ".join(labels))
        if states:
            source["applicantLocationRequirements"] = [{"@type": "State", "name": state} for state in states]


def cribl_matches_role(body, row):
    doc = Document(body)
    canonical = doc.find("link", rel="canonical")
    title = doc.find("title")
    if (not canonical or canonical["attrs"].get("href") != f'https://{CRIBL}/job-detail/{row["id"]}/' or not title
            or " ".join(text(title).split()) != " ".join(row["title"].split())):
        return False
    for script in re.findall(r'<script>self\.__next_f\.push\((\[.*?\])\)</script>', body, re.S):
        payload = json.loads(script)[1]
        for match in re.finditer(r'"data":(?=\{)', payload):
            detail, _ = json.JSONDecoder().raw_decode(payload[match.end():])
            keys = ("id", "internal_job_id", "absolute_url", "company_name", "title", "first_published")
            if all(detail.get(key) == row.get(key) for key in keys):
                return True
    return False


def role_text_worksite(description):
    """Recognize an explicit requirement for this role over the ATS's label."""
    match = re.search(
        r"\b(?:this|the) (?:role|position|job) (?:is|will be) (?:a |an )?(?:fully |100% )?"
        r"(remote(?:-first)?|hybrid|on[- ]?site)\b"
        r"(?!\s+(?:or|and)\s+(?:remote|hybrid|on[- ]?site)\b)",
        description, re.I,
    )
    if not match:
        return None
    kind = re.sub(r"[- ]", "", match[1].lower())
    return {"remote": "remote", "remotefirst": "remote", "hybrid": "hybrid", "onsite": "on-site"}[kind], match[0]


def work_hours_without_residency(line):
    """Work-hour coverage does not narrow an explicit anywhere-in-U.S. location."""
    return bool(
        re.search(r"\b(?:based|executed|worked) (?:from )?anywhere in the United States\b", line, re.I)
        and re.search(r"\bability to operate (?:in|across)\b", line, re.I)
    )


def role_text_restriction(description):
    """Keep location and time-zone requirements that cannot be mapped to states."""
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if re.fullmatch(r"(?:required )?time[ -]?zones?\s*:", line, re.I):
            zones = []
            for following in lines[index + 1:index + 6]:
                if not re.match(r"(?:Eastern|Central|Pacific|Mountain|Atlantic|Alaska|Hawaii)\s+(?:Standard|Daylight|Time)\b", following, re.I):
                    break
                zones.append(following)
            if zones:
                return line + " " + "; ".join(zones)
        if len(line) <= 650 and re.search(
            r"\b(?:must|need to|required to)\s+(?:be\s+(?:located|based)|live|reside)\b"
            r"[^.\n]{0,220}\b(?:time[ -]?zones?|metro(?:politan)? area|territory|region|"
            r"east coast|west coast|EST|EDT|CST|CDT|MST|MDT|PST|PDT)\b", line, re.I
        ):
            return line
    return ""


def greenhouse_us_location(company, row):
    label = ((row.get("location") or {}).get("name") or "").strip()
    if company == "gitlab":
        return bool({"Remote, United States", "Remote, North America", "Remote"}
                    & set(re.split(r";\s*", label)))
    if company == "huntress":
        return label in ("United States of America", "Remote US")
    if company == "grafana-labs":
        return label == "United States (Remote)"
    return label == "Remote (United States)" or bool(re.fullmatch(r"(?:Remote|Hybrid) \(.+, .+, United States\)", label))


def greenhouse_board_worksite(source, company, row):
    if not greenhouse_us_location(company, row):
        return
    label = row["location"]["name"].strip()
    if company == "gitlab":
        source["jobLocationType"] = "TELECOMMUTE"
        if "Remote, United States" in re.split(r";\s*", label):
            source.update(_verifiedUsRemoteLocation=True,
                          applicantLocationRequirements=[{"@type": "Country", "name": "United States"}])
        else:
            source["_remoteLocationNote"] = "Employer location: " + label
            plain = text(Document(source["description"]).root)
            if re.search(r"\b(?:must be|be located|based|open to (?:candidates|applicants)) (?:in |within )(?:the )?(?:United States|U\.S\.)", plain, re.I):
                source["_verifiedUsRemoteLocation"] = True
    elif company == "huntress":
        # Some country labels omit work arrangement. Require the detailed role's
        # own location declaration, not the employer's remote-first boilerplate.
        lines = (line for node in Document(source["description"]).nodes if node["tag"] in ("p", "div", "li")
                 for line in text(node).splitlines())
        declared = any(re.fullmatch(r"Location:\s*Remote US", line.strip(), re.I) for line in lines)
        if label == "Remote US" or declared:
            source.update(jobLocationType="TELECOMMUTE", _verifiedUsRemoteLocation=True,
                          applicantLocationRequirements=[{"@type": "Country", "name": "United States"}])
    elif label.startswith("Hybrid"):
        city, region, _ = label.removeprefix("Hybrid (").removesuffix(")").rsplit(", ", 2)
        source.update(jobLocationType="HYBRID", jobLocation=[
            {"address": {"addressCountry": "US", "addressLocality": city, "addressRegion": region}},
        ])
    else:
        source.update(jobLocationType="TELECOMMUTE", _verifiedUsRemoteLocation=True)
        if label in ("United States (Remote)", "Remote (United States)"):
            source["applicantLocationRequirements"] = [{"@type": "Country", "name": "United States"}]
        else:
            source["_remoteLocationNote"] = "Employer location: " + label
        if company == "grafana-labs" and re.search(r"\|\s*CA\s*\|\s*Remote\s*$", source["title"]):
            source["_remoteLocationNote"] = "Employer title specifies CA for this U.S. remote role."
    employment_types = {item.get("value") for item in (row.get("metadata") or [])
                        if item.get("name") == "Employment Type"}
    if len(employment_types) == 1:
        source["employmentType"] = employment_types.pop()
    departments = row.get("departments") or []
    if len(departments) == 1 and departments[0].get("name"):
        source["occupationalCategory"] = departments[0]["name"]


def clickhouse_worksite(row, posting):
    label = str(posting.get("locationName") or "").strip()
    workplace = posting.get("workplaceType")
    kind = {"OnSite": "ON_SITE", "Hybrid": "HYBRID", "Remote": "TELECOMMUTE"}.get(workplace)
    if kind:
        row["jobLocationType"] = kind
    if label in CLICKHOUSE_US_REGIONS:
        if workplace == "Remote":
            row["_verifiedUsRemoteLocation"] = True
        row["_remoteLocationNote"] = "Employer location: " + label
    elif workplace == "Remote" and label == "United States":
        row["_verifiedUsRemoteLocation"] = True
    elif workplace == "Remote" and label.casefold() in CLICKHOUSE_US_METROS:
        row["_remoteLocationNote"] = "Employer location: " + label


def greenhouse_source(body, row, company, req, url):
    _, board, name, _ = BOARDS[company]
    doc = Document(body)
    title = doc.find("h1")
    form = doc.find("form", id="application-form")
    title_text = " ".join(text(title).split()) if title else ""
    form_action = f"/{board}/jobs/{req}"
    valid_actions = {form_action}
    if company == "chime":
        valid_actions.add(f"{form_action}?gh_jid={req}")
    if (row.get("id") != int(req) or row.get("company_name") != name
            or role(greenhouse_role_url(row.get("absolute_url", ""), company, req)) != (company, req)
            or (not cribl_matches_role(body, row) if company == "cribl" else
                not title_text or title_text != " ".join(str(row.get("title", "")).split())
                or not form or form["attrs"].get("action") not in valid_actions)):
        raise ValueError("Conflicting Greenhouse job identity or missing application")
    posted = original_date(row.get("first_published"))
    if not posted:
        raise ValueError("Missing first-published Greenhouse date")
    labels = re.split(r"[|;]", (row.get("location") or {}).get("name") or "")
    locations = []
    for label in labels:
        city, separator, state = label.strip().removesuffix(", USA").rpartition(",")
        if separator and US_OFFICES.get(city.strip()) == state.strip():
            locations.append({"address": {"addressCountry": "US", "addressRegion": state.strip(),
                                          "addressLocality": city.strip()}})
    source = {
        "@type": "JobPosting", "identifier": {"value": row.get("requisition_id") or req},
        "title": row["title"].strip() if company == "cribl" else title_text, "url": url, "jobLocation": locations, "datePosted": posted,
        "description": html.unescape(row.get("content") or ""),
        "_adapter": "greenhouse-public-first-published",
    }
    if company in ("grafana-labs", "tailscale", "huntress", "gitlab"):
        greenhouse_board_worksite(source, company, row)
    if company in ("chainguard", "cribl"):
        greenhouse_remote_location(source, company, labels)
        departments = row.get("departments") or []
        if len(departments) == 1 and departments[0].get("name"):
            source["occupationalCategory"] = departments[0]["name"]
    if company == "cresta":
        cresta_locations = {
            f"{city}, United, States (Hybrid)": (city, state)
            for city, state in (("New York", "NY"), ("San Francisco", "CA"), ("Sunnyvale", "CA"))
        }
        for label in map(str.strip, labels):
            if label in cresta_locations:
                city, state = cresta_locations[label]
                locations.append({"address": {"addressCountry": "US", "addressRegion": state,
                                               "addressLocality": city}})
        us_remote = "United States (Remote)" in map(str.strip, labels)
        if us_remote and not locations:
            source.update(jobLocationType="TELECOMMUTE", _verifiedUsRemoteLocation=True)
        elif us_remote:
            source["_ambiguousWorksite"] = "; ".join(label.strip() for label in labels)
        elif locations:
            source["jobLocationType"] = "HYBRID"
        employment_types = {item.get("value") for item in (row.get("metadata") or [])
                            if item.get("name") == "Employment Type"}
        if len(employment_types) == 1:
            source["employmentType"] = employment_types.pop()
    if company == "reddit" and [label.strip() for label in labels] == ["Remote - United States"]:
        source.update(jobLocationType="TELECOMMUTE", _verifiedUsRemoteLocation=True)
    if company in {"chime", "reddit"}:
        # Multiple location-specific postings can share the same requisition.
        source["identifier"] = {"value": req}
        if company == "chime":
            team = next((item.get("value") for item in (row.get("metadata") or [])
                         if item.get("name") == "Careers Page - Team"), None)
            if isinstance(team, str):
                source["occupationalCategory"] = team
    if company == "cribl" and row.get("requisition_id") == "PIPELINE":
        source["identifier"] = {"value": req}
        source["_identifierType"] = "posting-id"
    if company in {"chime", "reddit"} or not row.get("requisition_id"):
        source["_identifierType"] = "posting-id"
    deadline = original_date(row.get("application_deadline"))
    if deadline:
        source["validThrough"] = deadline
    types = {item.get("value") for item in (row.get("metadata") or []) if item.get("name") == "Location Type"}
    if len(types) == 1:
        kind = {"On-Site":"ON_SITE", "Hybrid":"HYBRID", "Hybrid (Travel-Required)":"HYBRID",
                "Remote":"TELECOMMUTE"}.get(types.pop())
        if kind:
            source["jobLocationType"] = kind
    return source


def ramp_locations(row, board_posting, url, req):
    title = " ".join(str(board_posting.get("title", "")).split())
    if (board_posting.get("id") != req or board_posting.get("jobUrl") != url
            or title != " ".join(row["title"].split())):
        raise ValueError("Conflicting Ramp careers and Ashby posting identity")
    locations = [board_posting, *(board_posting.get("secondaryLocations") or [])]
    if any(location.get("location") == "Remote (US)" for location in locations):
        row["_rampUsRemote"] = True
    offices = []
    for location in locations:
        address = ((location.get("address") or {}).get("postalAddress") or {})
        if str(address.get("addressCountry", "")).upper() not in US_COUNTRIES:
            continue
        label = location.get("location") or ""
        city = address.get("addressLocality")
        region = address.get("addressRegion")
        labeled_office = re.fullmatch(r"(.+), ([A-Z]{2})(?: \(HQ\))?", label)
        if labeled_office and city and region:
            city, region = labeled_office.groups()
        if city and region and not label.startswith("Remote"):
            offices.append({"address": {"addressCountry": "US", "addressRegion": region, "addressLocality": city}})
    if offices:
        row["jobLocation"] = offices
    if isinstance(board_posting.get("department"), str):
        row["occupationalCategory"] = board_posting["department"]


def ashby_source(body, company, req, url, ramp_posting=None):
    _, _, name, corporate = BOARDS[company]
    posting = (ashby_data(body, company).get("posting") or {})
    if (posting.get("id") == req and posting.get("isListed") is False
            and posting.get("isConfidential") is False):
        return None
    if (posting.get("id") != req or posting.get("isListed") is not True
            or posting.get("isConfidential") is not False):
        raise ValueError("Missing listed public Ashby posting")
    doc = Document(body)
    rows = []
    for node in doc.nodes:
        if node["tag"] == "script" and node["attrs"].get("type") == "application/ld+json":
            data = json.loads("".join(value for value in node["children"] if isinstance(value, str)))
            if isinstance(data, dict) and data.get("@type") == "JobPosting":
                rows.append(data)
    if len(rows) != 1:
        raise ValueError("Missing individual Ashby JobPosting")
    row = rows[0]
    org = row.get("hiringOrganization") or {}
    identifier = row.get("identifier") or {}
    if (identifier.get("value") != req or org.get("name") != name
            or urlsplit(org.get("sameAs", "")).netloc != corporate
            or " ".join(str(row.get("title", "")).split()) != " ".join(str(posting.get("title", "")).split())):
        raise ValueError("Conflicting Ashby posting identity")
    try:
        posted = date.fromisoformat(row.get("datePosted"))
    except (TypeError, ValueError) as error:
        raise ValueError("Missing employer JobPosting date") from error
    row.update(url=url, datePosted=posted.isoformat(), _identifierType="posting-id",
               _adapter="ashby-public-jobposting")
    if company == "ramp":
        # The corporate board lists every location, including secondary options
        # omitted from the single workplace setting on the individual ATS page.
        row.pop("jobLocationType", None)
        requirements = row.get("applicantLocationRequirements") or []
        if isinstance(requirements, dict):
            requirements = [requirements]
        row["applicantLocationRequirements"] = [
            loc for loc in requirements if loc.get("@type") in ("State", "AdministrativeArea")
        ]
        if posting.get("locationName") == "Remote (US)":
            row["_rampUsRemote"] = True
        elif posting.get("workplaceType") == "Remote" and any(
                loc.get("@type") == "Country" and str(loc.get("name", "")).upper() in US_COUNTRIES
                for loc in requirements):
            row["_verifiedUsRemoteLocation"] = True
        if ramp_posting:
            ramp_locations(row, ramp_posting, url, req)
    if company == "supabase":
        supabase_location(row, posting)
    if company == "ashby":
        location = posting.get("locationName")
        remote = posting.get("workplaceType") == "Remote"
        if remote and location == "Remote - US":
            row["_verifiedUsRemoteLocation"] = True
        elif remote and location:
            row["_remoteLocationNote"] = "Employer location: " + location
    if company == "clickhouse":
        clickhouse_worksite(row, posting)
    if company == "temporal":
        label = str(posting.get("locationName") or "").strip()
        if posting.get("workplaceType") == "Remote" and label and label != "United States (Remote)":
            row["_remoteLocationNote"] = "Employer location: " + label
    if company in ("temporal", "ashby", "trm-labs", "elevenlabs") or not row.get("jobLocationType"):
        # Temporal emits TELECOMMUTE on some office-based postings. The
        # exact posting's workplace field distinguishes remote from hybrid.
        kind = {"OnSite":"ON_SITE", "Hybrid":"HYBRID", "Remote":"TELECOMMUTE"}.get(posting.get("workplaceType"))
        if kind:
            row["jobLocationType"] = kind
    if company in ("trm-labs", "elevenlabs"):
        requirements = row.get("applicantLocationRequirements") or []
        if isinstance(requirements, dict):
            requirements = [requirements]
        if any(loc.get("@type") == "Country" and str(loc.get("name", "")).upper() in US_COUNTRIES
               for loc in requirements):
            row["_verifiedUsRemoteLocation"] = True
        label = posting.get("locationName") or ""
        teams = posting.get("teamNames") or []
        if teams and isinstance(teams[-1], str):
            row["occupationalCategory"] = teams[-1]
        role_text = text(Document(row.get("description") or "").root)
        us_role = bool(re.search(r"\b(?:based in|based anywhere in|reside in|located in) the United States\b",
                                 role_text, re.I))
        if label and label not in ("Remote", "United States") and not us_role:
            labels = [label, *(loc.get("locationName") for loc in posting.get("secondaryLocations") or [])]
            row["_remoteLocationNote"] = "Employer locations: " + "; ".join(dict.fromkeys(filter(None, labels)))
    return row


def fetch(client, url, body):
    company, req = role(url) or (None, None)
    if not company or company != client.ats_company:
        raise ValueError("Unexpected individual employer ATS route")
    _, board, _, _ = BOARDS[company]
    if client.host in (GREENHOUSE, CRIBL):
        status, row = greenhouse_json(client.greenhouse_api, board, f"/{req}")
        if status != 200:
            raise ValueError("Greenhouse role detail unavailable")
        source = greenhouse_source(body, row, company, req, url)
    else:
        ramp_postings = getattr(client, "ramp_postings", None) if company == "ramp" else None
        ramp_posting = ramp_postings.get(req) if isinstance(ramp_postings, dict) else None
        source = ashby_source(body, company, req, url, ramp_posting)
        if source is None:
            return 404, ""  # A matching posting explicitly marked unlisted.
        status, application = client.get(url.rstrip("/") + "/application")
        if company in ("supabase", "temporal", "clickhouse", "ashby", "trm-labs", "elevenlabs") and status in (404, 410):
            return status, ""
        if status != 200:
            raise ValueError("Public Ashby application unavailable")
        posting = (ashby_data(application, company).get("posting") or {})
        if (posting.get("id") != req or posting.get("isListed") is not True
                or posting.get("isConfidential") is not False
                or (company in ROLE_TEXT_BOARDS and
                    " ".join(str(posting.get("title", "")).split()) != " ".join(source["title"].split()))):
            raise ValueError("Conflicting Ashby application identity")
    return 200, '<script type="application/ld+json">' + json.dumps(source).replace("<", "\\u003c") + "</script>"
