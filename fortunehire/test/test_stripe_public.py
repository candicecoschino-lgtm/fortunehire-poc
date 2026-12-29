"""Synthetic Stripe discovery, application identity and remote eligibility checks."""

import json
import sys
from datetime import datetime, timezone
from itertools import count
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import collect_jobs
from employer_sources import public_fetch
import stripe_public as stripe


NOW = datetime(2026, 12, 1, 16, tzinfo=timezone.utc)
JOB = {"greenhouseId": 12345, "slug": "sample-role", "title": "Sample Role", "locationIndices": [0]}
APPLY = stripe.application_url(JOB)
LISTING = APPLY.replace("/apply/", "/listing/")
BOARD_JOB = {
    "id": 12345, "internal_job_id": 7, "title": "Sample Role", "company_name": "Stripe",
    "absolute_url": "https://stripe.com/jobs/search?gh_jid=12345",
    "first_published": "2026-11-17T10:00:00Z",
}


def props(**data):
    value = {"props": {"pageProps": data}}
    return '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(value) + '</script>'


def role_page(*, location, description=""):
    listing = {**JOB, "postedAt": "2026-12-01T10:00:00Z", "locations": [location]}
    posting = {"@type": "JobPosting", "title": JOB["title"], "identifier": {"value": str(JOB["greenhouseId"])},
               "url": LISTING, "datePosted": listing["postedAt"], "employmentType": "FULL_TIME",
               "hiringOrganization": {"name": "Stripe", "sameAs": "https://stripe.com"}, "description": description}
    return (props(listing=listing) + '<script type="application/ld+json">' + json.dumps(posting) + '</script>'
            + f'<h1>Sample Role</h1><a href="{APPLY}">Apply now</a>' + description)


def current_page(url, listing=None):
    ids = count()

    def encode(value):
        if isinstance(value, dict):
            return {"t": 10, "i": next(ids), "p": {"k": list(value), "v": [encode(v) for v in value.values()]}}
        if isinstance(value, list):
            return {"t": 9, "i": next(ids), "a": [encode(v) for v in value]}
        if isinstance(value, bool):
            return {"t": 2, "s": 2 if value else 3}
        return {"t": 0 if isinstance(value, int) else 1, "s": value}

    data = encode({"ROUTER_DATA": {"matches": [{"s": "success", "l": {"listing": listing}}]}})
    if listing:
        fields = data["p"]["v"][0]["p"]["v"][0]["a"][0]["p"]["v"][1]["p"]["v"][0]["p"]
        reference = fields["v"][fields["k"].index("location")]["i"]
        fields["v"][fields["k"].index("locations")]["a"][0] = {"t": 4, "i": reference}
    return f'<link rel="canonical" href="{url}"><script id="{stripe.CURRENT_PAGE_DATA}">' + json.dumps(data) + "</script>"


class StripePublicTests(TestCase):
    def test_discovery_requires_a_recent_matching_employer_application(self):
        client = Mock(host=stripe.HOST)
        client.get.return_value = (200, props(jobIndexData={
            "filters": {"locations": [{"countryCode": "US"}]}, "listings": [JOB],
        }))
        api = Mock()
        older = {**BOARD_JOB, "id": 88888, "absolute_url": "https://stripe.com/jobs/search?gh_jid=88888",
                 "first_published": "2026-11-16T12:00:00Z"}
        api.get.return_value = (200, json.dumps({"jobs": [BOARD_JOB, older], "meta": {"total": 2}}))
        self.assertEqual(stripe.discover(client, Mock(return_value=api), NOW, 14), {"12345": APPLY})
        self.assertEqual(client.stripe_discovery["outsideWindow"], 1)
        self.assertEqual(client.discovery_dates, {"12345": "2026-11-17"})

    def test_exact_application_and_role_date_and_remote_radius(self):
        application = (props(listing=JOB)
                       + '<iframe src="https://job-boards.greenhouse.io/embed/job_app?for=stripe&amp;token=12345"></iframe>')
        remote = {"name": "Remote in United States", "countryCode": "US", "remote": True}
        restriction = "<p>A remote location is defined as being 35 miles or more from one of our offices.</p>"
        detail = role_page(location=remote, description=restriction)
        client = Mock(host=stripe.HOST, stripe_rows={"12345": BOARD_JOB})
        client.get.side_effect = [(200, application), (200, detail)]
        status, body = public_fetch(client, APPLY, Mock())
        self.assertEqual(status, 200)
        job = collect_jobs.normalize_posting(body, APPLY, "stripe", NOW)
        self.assertEqual(job["url"], APPLY)
        self.assertEqual((job["postedAt"], job["arrangement"], job["employmentType"]),
                         ("2026-11-17", "remote", "Full-time"))
        self.assertEqual((job["remoteScope"], job["eligibleStates"]), ("unknown", []))
        self.assertIn("35 miles", job["locationNote"])
        client.get.side_effect = [(200, application), (404, "")]
        self.assertEqual(public_fetch(client, APPLY, Mock()), (404, ""))
        client.get.side_effect = [(200, application.replace("token=12345", "token=99999"))]
        with self.assertRaisesRegex(ValueError, "exact employer-linked"):
            public_fetch(client, APPLY, Mock())

    def test_new_search_joins_public_sitemap_and_complete_greenhouse_inventory(self):
        client = Mock(host=stripe.HOST)
        foreign = "https://example.com/careers/listing/foreign/67890"
        sitemap = f'<urlset xmlns="{stripe.SITEMAP_NS[1:-1]}"><url><loc>{LISTING}</loc></url>'
        sitemap += f'<url><loc>{foreign}</loc></url></urlset>'
        client.get.side_effect = [(200, current_page(stripe.SEARCH)), (200, sitemap)]
        api = Mock()
        api.get.return_value = (200, json.dumps({"jobs": [BOARD_JOB], "meta": {"total": 1}}))
        self.assertEqual(stripe.discover(client, Mock(return_value=api), NOW, 14), {"12345": APPLY})
        self.assertEqual([call.args[0] for call in client.get.call_args_list], [stripe.SEARCH, stripe.CAREERS_SITEMAP])
        client.get.side_effect = [(200, current_page(stripe.SEARCH)), (200, sitemap)]
        api.get.return_value = (200, json.dumps({"jobs": [BOARD_JOB], "meta": {"total": 2}}))
        with self.assertRaisesRegex(ValueError, "Incomplete Stripe Greenhouse inventory"):
            stripe.discover(client, Mock(return_value=api), NOW, 14)

    def test_new_stripe_application_uses_matching_job_graph_and_location_reference(self):
        us = {"name": "New York", "countryCode": "US", "remote": False}
        listing = {**JOB, "postedAt": "2026-12-01T10:00:00Z", "location": us, "locations": [us]}
        application = (current_page(APPLY, listing)
                       + '<iframe src="https://job-boards.greenhouse.io/embed/job_app?for=stripe&amp;token=12345"></iframe>')
        structured = {"@type":"JobPosting","url":LISTING,"title":JOB["title"],
                      "identifier":{"value":"12345"},"datePosted":listing["postedAt"],"description":"Role duties.",
                      "hiringOrganization":{"name":"Stripe","sameAs":stripe.ORIGIN}}
        detail = (current_page(LISTING, listing) + f'<h1>Sample Role</h1><a href="{APPLY}">Apply</a>'
                  + '<script type="application/ld+json">' + json.dumps({"@graph":[structured]}) + '</script>')
        client = Mock(host=stripe.HOST, stripe_rows={"12345": BOARD_JOB})
        client.get.return_value = (200, detail)
        _, body = stripe.fetch(client, APPLY, application)
        job = collect_jobs.normalize_posting(body, APPLY, "stripe", NOW)
        self.assertEqual(job["locations"], [{"city": "New York", "state": "New York"}])
        self.assertEqual(job["postedAt"], "2026-11-17")
        with self.assertRaisesRegex(ValueError, "exact employer-linked"):
            stripe.fetch(client, APPLY, application.replace("token=12345", "token=54321"))
        client.stripe_rows = {}
        with self.assertRaisesRegex(ValueError, "Greenhouse evidence"):
            stripe.fetch(client, APPLY, application)

    def test_url_requires_an_exact_first_party_application(self):
        self.assertEqual(collect_jobs.job_url(APPLY, stripe.HOST), APPLY)
        for invalid in (LISTING, APPLY + "?job=12345", "https://other.example/careers/apply/sample-role/12345"):
            with self.assertRaises(ValueError):
                collect_jobs.job_url(invalid, stripe.HOST)
