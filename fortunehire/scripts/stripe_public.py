"""Stripe's public careers index, exact applications, and Greenhouse dates."""

import json
import re
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo
from xml.etree import ElementTree

from employer_adapters import Document, text
from requested_ats_feeds import GREENHOUSE_API, greenhouse_json, original_date


HOST = "stripe.com"
ORIGIN = "https://" + HOST
SEARCH = ORIGIN + "/careers/search"
CAREERS_SITEMAP = ORIGIN + "/sitemap/partition-0.xml"
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
CURRENT_PAGE_DATA = "__NAUTILUS_HYDRATION_DATA__"
US_REMOTE = "Remote in United States"
US_OFFICES = {
    "Atlanta": ("Atlanta", "GA"),
    "Chicago": ("Chicago", "IL"),
    "New York": ("New York", "NY"),
    "New York Privy HQ": ("New York", "NY"),
    "San Francisco Bridge HQ": ("San Francisco", "CA"),
    "Seattle": ("Seattle", "WA"),
    "South San Francisco HQ": ("South San Francisco", "CA"),
    "Washington DC": ("Washington", "DC"),
}
REMOTE_RULE = re.compile(r"A remote location is defined as being [^.\n]+\.", re.I)


def role_id(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != HOST or parsed.query or parsed.fragment:
        return None
    match = re.fullmatch(r"/careers/apply/[a-z0-9-]+/([0-9]+)", parsed.path)
    return match[1] if match else None


def script_data(doc, **attributes):
    node = doc.find("script", **attributes)
    if not node:
        raise ValueError("Missing Stripe careers page data")
    data = json.loads("".join(value for value in node["children"] if isinstance(value, str)))
    if not isinstance(data, dict):
        raise ValueError("Invalid Stripe careers page data")
    return data


def page_props(doc):
    props = script_data(doc, id="__NEXT_DATA__").get("props")
    page = props.get("pageProps") if isinstance(props, dict) else None
    if not isinstance(page, dict):
        raise ValueError("Missing Stripe careers page properties")
    return page



def current_fields(node):
    fields = node.get("p") if isinstance(node, dict) and node.get("t") == 10 else None
    if not isinstance(fields, dict):
        raise ValueError("Invalid Stripe careers hydration data")
    keys, values = fields.get("k"), fields.get("v")
    if (not isinstance(keys, list) or not isinstance(values, list) or len(keys) != len(values)
            or any(not isinstance(key, str) for key in keys) or len(set(keys)) != len(keys)):
        raise ValueError("Invalid Stripe careers hydration fields")
    return dict(zip(keys, values))


def current_value(node, objects, depth=0):
    """Read the primitive values and references used by the public role data."""
    if not isinstance(node, dict) or depth > 8:
        raise ValueError("Invalid Stripe careers hydration value")
    kind = node.get("t")
    if kind == 4:
        return objects.get(node.get("i"))
    if kind in (0, 1):
        return node.get("s")
    if kind == 2:
        return {1: None, 2: True, 3: False}.get(node.get("s"))
    if kind == 10:
        value = {key: current_value(field, objects, depth + 1) for key, field in current_fields(node).items()}
    elif kind == 9 and isinstance(node.get("a"), list):
        value = [current_value(field, objects, depth + 1) for field in node["a"]]
    else:
        return None
    identity = node.get("i")
    if type(identity) is not int or identity in objects:
        raise ValueError("Invalid Stripe careers hydration reference")
    objects[identity] = value
    return value


def current_listing(doc, url):
    canonical = doc.find("link", rel="canonical")
    if not canonical or canonical["attrs"].get("href") != url:
        raise ValueError("Missing exact Stripe careers canonical URL")
    root = current_fields(script_data(doc, id=CURRENT_PAGE_DATA))
    matches = current_fields(root.get("ROUTER_DATA")).get("matches") or {}
    if matches.get("t") != 9 or not isinstance(matches.get("a"), list):
        raise ValueError("Missing Stripe careers route data")
    listings = []
    for match in matches["a"]:
        fields = current_fields(match)
        if current_value(fields.get("s"), {}) == "success" and "l" in fields:
            node = current_fields(fields["l"]).get("listing")
            if node is not None:
                listings.append(current_value(node, {}))
    if len(listings) != 1 or not isinstance(listings[0], dict):
        raise ValueError("Missing unique Stripe careers role data")
    return listings[0]


def sitemap_applications(client, search_doc):
    canonical = search_doc.find("link", rel="canonical")
    if not canonical or canonical["attrs"].get("href") != SEARCH:
        raise ValueError("Missing Stripe careers search identity")
    status, body = client.get(CAREERS_SITEMAP)
    if status != 200:
        raise ValueError(f"Stripe careers sitemap unavailable (HTTP {status})")
    try:
        sitemap = ElementTree.fromstring(body)
    except ElementTree.ParseError as error:
        raise ValueError("Invalid Stripe careers sitemap") from error
    if sitemap.tag != SITEMAP_NS + "urlset":
        raise ValueError("Unexpected Stripe careers sitemap format")
    applications = {}
    for entry in sitemap.findall(SITEMAP_NS + "url"):
        link = entry.findtext(SITEMAP_NS + "loc") or ""
        parsed = urlsplit(link)
        if parsed.scheme != "https" or parsed.netloc != HOST or parsed.query or parsed.fragment:
            continue
        if not re.fullmatch(r"/careers/listing/[a-z0-9-]+/[0-9]+", parsed.path):
            continue
        url = link.replace("/careers/listing/", "/careers/apply/", 1)
        req = role_id(url)
        if req in applications and applications[req][0] != url:
            raise ValueError("Conflicting Stripe careers sitemap role")
        applications[req] = (url, None)
    if not applications:
        raise ValueError("No individual Stripe roles in careers sitemap")
    return applications

def normalized_title(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def application_url(listing):
    return f"{ORIGIN}/careers/apply/{listing.get('slug')}/{listing.get('greenhouseId')}"


def matches_board_job(row, req):
    return (row.get("id") == int(req) and row.get("company_name") == "Stripe"
            and row.get("internal_job_id")
            and row.get("absolute_url") in {
                f"{ORIGIN}/jobs/search?gh_jid={req}", f"{SEARCH}?gh_jid={req}",
            })


def discover(client, client_factory, now, window_days):
    status, body = client.get(SEARCH)
    if status != 200:
        raise ValueError("Stripe careers search unavailable")
    search_doc = Document(body)
    locations = None
    if search_doc.find("script", id=CURRENT_PAGE_DATA):
        # The current search page embeds only a page of results. Use the
        # employer-published role URLs, joined with the complete dated board.
        application_urls = sitemap_applications(client, search_doc)
    else:
        index = page_props(search_doc).get("jobIndexData") or {}
        listings, locations = index.get("listings"), (index.get("filters") or {}).get("locations")
        if not isinstance(listings, list) or not listings or not isinstance(locations, list) or not locations:
            raise ValueError("Missing Stripe careers inventory")
        application_urls = {}
        for listing in listings:
            url = application_url(listing)
            req = role_id(url)
            if not req or req in application_urls:
                raise ValueError("Invalid or duplicate Stripe careers posting ID")
            application_urls[req] = (url, listing)
    try:
        api = client_factory(GREENHOUSE_API)
        status, inventory = greenhouse_json(api, "stripe")
    except RuntimeError as error:
        raise type(error)(f"{GREENHOUSE_API}: {error}") from error
    rows = inventory.get("jobs") if status == 200 else None
    if not isinstance(rows, list) or (inventory.get("meta") or {}).get("total") != len(rows):
        raise ValueError("Incomplete Stripe Greenhouse inventory")
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    cutoff = (today - timedelta(days=window_days)).isoformat()
    candidates = []
    counts = Counter()
    client.stripe_rows = {}
    for row in rows:
        req = str(row.get("id", ""))
        if not req.isascii() or not req.isdigit() or not matches_board_job(row, req):
            counts["unverifiedIdentity"] += 1
            continue
        if req in client.stripe_rows:
            raise ValueError("Duplicate ID in Stripe Greenhouse inventory")
        client.stripe_rows[req] = row
        first = original_date(row.get("first_published"))
        if not first:
            counts["unknownDate"] += 1
            continue
        if not cutoff <= first <= today.isoformat():
            counts["outsideWindow"] += 1
            continue
        if req not in application_urls:
            counts["unlisted"] += 1
            continue
        url, listing = application_urls[req]
        if listing is not None:
            indexes = listing.get("locationIndices")
            if not isinstance(indexes, list) or any(type(i) is not int or not 0 <= i < len(locations) for i in indexes):
                counts["unverifiedLocation"] += 1
                continue
            if not any(locations[i].get("countryCode") == "US" for i in indexes):
                counts["nonUS"] += 1
                continue
        candidates.append((row["internal_job_id"], req, url, first))
    if not client.stripe_rows:
        raise ValueError("No matched Stripe Greenhouse employer records")
    found, dates, internal_ids = {}, {}, set()
    for internal, req, url, first in sorted(candidates, key=lambda item: int(item[1])):
        if internal in internal_ids:
            counts["duplicateJob"] += 1
            continue
        internal_ids.add(internal)
        found[req], dates[req] = url, first
    client.discovery_dates = dates
    client.discovery_limited = True
    client.discovery_warnings = []
    client.stripe_discovery = {"careersListings": len(application_urls), "greenhouseListings": len(rows), **counts}
    return found


def fetch(client, url, body):
    req = role_id(url)
    if not req:
        raise ValueError("Unexpected Stripe application route")
    application = Document(body)
    current = application.find("script", id=CURRENT_PAGE_DATA) is not None
    application_listing = (current_listing(application, url) if current else
                           page_props(application).get("listing") or {})
    iframe = f"https://job-boards.greenhouse.io/embed/job_app?for=stripe&token={req}"
    if application_url(application_listing) != url or not any(
            node["tag"] == "iframe" and node["attrs"].get("src") == iframe for node in application.nodes):
        raise ValueError("Missing exact employer-linked Stripe application")
    listing_url = url.replace("/careers/apply/", "/careers/listing/", 1)
    status, details = client.get(listing_url)
    if status in (404, 410):
        return status, ""
    if status != 200:
        raise ValueError("Stripe role details unavailable")
    doc = Document(details)
    listing = current_listing(doc, listing_url) if current else page_props(doc).get("listing") or {}
    source = script_data(doc, type="application/ld+json")
    row = client.stripe_rows.get(req, {})
    if current:
        graph = source.get("@graph")
        published = [item for item in graph if isinstance(item, dict) and item.get("@type") == "JobPosting"] if isinstance(graph, list) else []
        if len(published) != 1 or not matches_board_job(row, req) or not original_date(row.get("first_published")):
            raise ValueError("Missing matching Stripe structured role or Greenhouse evidence")
        source = published[0]
    heading = doc.find("h1")
    titles = {normalized_title(value) for value in (
        text(heading) if heading else "", application_listing.get("title"), listing.get("title"), source.get("title")
    )}
    organization = source.get("hiringOrganization") or {}
    if organization.get("name") != "Stripe" or organization.get("sameAs") != ORIGIN:
        raise ValueError("Individual posting does not verify Stripe as the hiring organization")
    if (len(titles) != 1 or not source.get("title") or application_url(listing) != url
            or source.get("@type") != "JobPosting" or source.get("url") != listing_url
            or str((source.get("identifier") or {}).get("value")) != req
            or not any(node["tag"] == "a" and urljoin(listing_url, node["attrs"].get("href", "")) == url
                       for node in doc.nodes)):
        raise ValueError("Conflicting Stripe posting or application identity")
    if row and normalized_title(row.get("title")) != normalized_title(source["title"]):
        raise ValueError("Conflicting Stripe and Greenhouse titles")
    posted = original_date(source.get("datePosted"))
    if (not posted or posted != original_date(listing.get("postedAt"))
            or current and posted != original_date(application_listing.get("postedAt"))):
        raise ValueError("Missing or conflicting Stripe employer publication date")
    first = original_date(row.get("first_published"))
    if first:
        posted = min(posted, first)
    locations = listing.get("locations")
    if not isinstance(locations, list) or any(not isinstance(loc, dict) for loc in locations):
        raise ValueError("Missing Stripe posting locations")
    us = [loc for loc in locations if loc.get("countryCode") == "US"]
    offices = [US_OFFICES[loc["name"]] for loc in us if loc.get("name") in US_OFFICES and not loc.get("remote")]
    source["jobLocation"] = [{"address": {"addressCountry": "US", "addressRegion": state,
                                          "addressLocality": city}} for city, state in offices]
    if any(loc.get("name") == US_REMOTE and loc.get("remote") is True for loc in us):
        source.update(jobLocationType="TELECOMMUTE", _verifiedUsRemoteLocation=True,
                      _verifiedWorksiteLabel=US_REMOTE)
        visible = "\n".join(text(node) for node in doc.nodes if node["tag"] == "p")
        radius = REMOTE_RULE.search(visible)
        if radius:
            source["_remoteLocationNote"] = radius[0]
        else:
            source["applicantLocationRequirements"] = [{"@type": "Country", "name": "United States"}]
    source.update(url=url, datePosted=posted, identifier={"value": req},
                  _identifierType="posting-id", _adapter="verified-employer-portal")
    return 200, '<script type="application/ld+json">' + json.dumps(source).replace("<", "\\u003c") + "</script>"
