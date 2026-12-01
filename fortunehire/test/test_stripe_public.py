"""Synthetic Stripe discovery, application identity and remote eligibility checks."""

import json
import sys
from datetime import datetime, timezone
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

    def test_url_requires_an_exact_first_party_application(self):
        self.assertEqual(collect_jobs.job_url(APPLY, stripe.HOST), APPLY)
        for invalid in (LISTING, APPLY + "?job=12345", "https://other.example/careers/apply/sample-role/12345"):
            with self.assertRaises(ValueError):
                collect_jobs.job_url(invalid, stripe.HOST)
