"""Public Deel overviews from the employer's sitemap."""

from datetime import date
import json
import re
from urllib.parse import urlsplit

from requested_ats_feeds import UUID, US_COUNTRIES, original_date


HOST = "jobs.deel.com"
ORIGIN = "https://" + HOST
SITEMAP = ORIGIN + "/deel/sitemap.xml"
ROBOTS = ORIGIN + "/robots.txt"


def role_id(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != HOST or parsed.query or parsed.fragment:
        return None
    match = re.fullmatch(r"/deel/job-details/(" + UUID + r")/overview", parsed.path)
    return match[1] if match else None


def allowed_url(url):
    return url in (ROBOTS, SITEMAP) or role_id(url) is not None


def security_challenge(body):
    return bool(re.search(
        r'<title>\s*(?:just a moment|access denied|attention required|security verification)|'
        r'(?:id=["\x27]cf-challenge-running|/cdn-cgi/challenge-platform/)', body, re.I
    ))


def overview_job(body, req, title):
    for script in re.findall(r'<script[^>]*>self\.__next_f\.push\((\[.*?\])\)\s*;?</script>', body, re.S):
        data = json.loads(script)
        if len(data) < 2 or not isinstance(data[1], str):
            continue
        for match in re.finditer(r'"jobPosting":\s*(?=\{)', data[1]):
            posting, _ = json.JSONDecoder().raw_decode(data[1][match.end():])
            if posting.get("id") == req and " ".join(str(posting.get("title", "")).split()) == title:
                job = posting.get("job") or {}
                if job.get("id") and job["id"] == posting.get("jobId"):
                    return job
    raise ValueError("Missing matching Deel overview role details")


def enrich(source, body, url, canonical):
    req = role_id(url)
    title = " ".join(str(source.get("title") or "").split())
    identifier = source.get("identifier") or {}
    organization = source.get("hiringOrganization") or {}
    if (not req or canonical != url or source.get("url") != url or not title
            or not isinstance(identifier, dict) or identifier.get("value") != req
            or not isinstance(organization, dict) or organization.get("name") != "Deel"):
        raise ValueError("Conflicting Deel overview identity")

    posted = source.get("datePosted")
    try:
        posted = date.fromisoformat(posted).isoformat()
    except (TypeError, ValueError):
        posted = original_date(posted)
    if not posted:
        raise ValueError("Missing original employer JobPosting date")

    job = overview_job(body, req, title)
    row = {**source, "datePosted": posted, "_adapter": "deel-public-overview",
           "_identifierType": "posting-id"}
    description = row.get("description")
    if isinstance(description, str) and not re.search(r"<(?:p|div|li|h[1-6])(?:\s|>)", description, re.I):
        # Deel's JSON-LD description is often one plain-text line. Give the
        # shared role-specific restriction parser sentence boundaries.
        row["description"] = re.sub(r"(?<=[.!?])\s+(?=[A-Z])", "\n", description)

    kind = {"REMOTE": "TELECOMMUTE", "HYBRID": "HYBRID", "ON_SITE": "ON_SITE",
            "ONSITE": "ON_SITE"}.get(job.get("workArrangementEnum"))
    if kind:
        row["jobLocationType"] = kind

    addresses = [loc.get("address") for loc in (row["jobLocation"] if isinstance(row.get("jobLocation"), list)
                 else [row.get("jobLocation")]) if isinstance(loc, dict)]
    us_addresses = [a for a in addresses if isinstance(a, dict) and
                    (str(a.get("addressCountry") or "").strip().upper() in US_COUNTRIES
                     or str(a.get("addressLocality") or "").strip().upper() in US_COUNTRIES)]
    if not us_addresses:
        return None
    for address in us_addresses:
        address["addressCountry"] = "US"
    if kind == "TELECOMMUTE":
        row["_verifiedUsRemoteLocation"] = True
        whole_country = any(
            str(a.get("addressLocality") or "").strip().upper() in US_COUNTRIES
            or not (a.get("addressLocality") or a.get("addressRegion"))
            for a in us_addresses
        )
        if whole_country and not row.get("applicantLocationRequirements"):
            row["applicantLocationRequirements"] = [{"@type": "Country", "name": "United States"}]
        if not whole_country:
            labels = [a.get("addressLocality") or a.get("addressRegion") for a in us_addresses]
            labels = [label for label in labels if isinstance(label, str) and label.strip()]
            if labels:
                row["_remoteLocationNote"] = "Employer location: " + "; ".join(labels)
    return row
