"""Synthetic verification fixtures for the public ATS sources."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import collect_jobs as collector
import requested_ats_feeds as ats
from employer_sources import public_fetch, public_search


NOW = datetime(2026, 11, 22, 20, tzinfo=timezone.utc)
ASHBY_ID = "916fa6f6-f441-43c6-9769-27e4bf0b2cc9"
GREENHOUSE_ROLE = "https://job-boards.greenhouse.io/anthropic/jobs/12345"
ASHBY_ROLE = f"https://jobs.ashbyhq.com/openai/{ASHBY_ID}"


def ashby_page(company, *, include_posting=True, schema_fields=None, **fields):
    _, board, name, corporate = ats.BOARDS[company]
    posting = {
        "id": ASHBY_ID, "title": "Synthetic role", "isListed": True,
        "isConfidential": False, "workplaceType": "Hybrid",
    }
    posting.update(fields)
    data = {
        "organization": {
            "name": name, "hostedJobsPageSlug": board, "publicWebsite": f"https://{corporate}/",
        },
        "jobBoard": {"jobPostings": [{"id": ASHBY_ID, "locationName": "San Francisco"}]},
        "posting": posting if include_posting else None,
    }
    schema = {
        "@type": "JobPosting", "title": " Synthetic role", "identifier": {"value": ASHBY_ID},
        "hiringOrganization": {"name": name, "sameAs": f"https://{corporate}/"},
        "datePosted": "2026-11-16", "employmentType": "FULL_TIME",
        "jobLocation": {"address": {
            "addressCountry": "US", "addressLocality": "San Francisco", "addressRegion": "CA",
        }},
    }
    schema.update(schema_fields or {})
    return ('<script>window.__appData = ' + json.dumps(data) + ';</script>'
            '<script type="application/ld+json">' + json.dumps(schema) + '</script>')


def greenhouse_detail(**fields):
    detail = {
        "id": 12345, "company_name": "Anthropic", "absolute_url": GREENHOUSE_ROLE,
        "title": "Synthetic role", "first_published": "2026-11-17T03:15:00Z",
        "updated_at": "2026-11-22T09:15:00Z", "location": {"name": "San Francisco, CA | London, UK"},
        "internal_job_id": 7654, "requisition_id": "REQ-007", "metadata": [], "content": "",
    }
    detail.update(fields)
    return detail


class RequestedAtsFeedTests(TestCase):
    def test_gitlab_tenant_and_role_specific_timezones(self):
        base = "https://job-boards.greenhouse.io"
        self.assertEqual(ats.role(base + "/gitlab/jobs/12345"), ("gitlab", "12345"))
        self.assertIsNone(ats.role(base + "/gitlabcrm/jobs/12345"))
        condition = "Must be located in East or Central timezones in the US."
        self.assertEqual(ats.role_text_restriction(condition), condition)
        self.assertFalse(ats.role_text_restriction("Preference for Eastern time zones."))
        self.assertTrue(ats.work_hours_without_residency(
            "This role can be based anywhere in the United States, with the ability to operate across CST or PST timezones."
        ))
        self.assertEqual(ats.role_text_worksite("This is an overview. This role is hybrid.")[0], "hybrid")
        self.assertIsNone(ats.role_text_worksite("This role is remote or hybrid."))

    def test_huntress_uses_the_role_location_inside_a_multiline_header(self):
        url = "https://job-boards.greenhouse.io/huntress/jobs/12345"
        role = '<h1>Synthetic role</h1><form id="application-form" action="/huntress/jobs/12345"></form>'
        for content, is_remote in (
            ("<p>Reports to: Engineering<br>Location: Remote US<br>Compensation: unknown</p>", True),
            ("<p>Huntress is a remote-first company.</p>", False),
        ):
            with self.subTest(is_remote=is_remote):
                detail = greenhouse_detail(company_name="Huntress Labs", absolute_url=url,
                                            location={"name": "United States of America"}, content=content)
                row = ats.greenhouse_source(role, detail, "huntress", "12345", url)
                self.assertEqual(row.get("jobLocationType") == "TELECOMMUTE", is_remote)

    def test_ashby_us_route_requires_exact_employer_and_application_identity(self):
        url = f"https://jobs.ashbyhq.com/Ashby/{ASHBY_ID}"
        detail = ashby_page("ashby", locationName="Remote - US", workplaceType="Remote",
                            schema_fields={"jobLocation": [],
                                           "applicantLocationRequirements":{"@type":"Country","name":"United States"}})
        client = Mock(host=ats.ASHBY, ats_company="ashby")
        client.get.return_value = (200, detail)
        _, body = public_fetch(client, url, Mock())
        job = collector.normalize_posting(body, url, "ashby", NOW)
        self.assertEqual((job["arrangement"], job["remoteScope"]), ("remote", "nationwide"))
        self.assertEqual([call.args[0] for call in client.get.call_args_list], [url, url + "/application"])
        client.get.side_effect = [(200, detail), (200, ashby_page("ashby", id="another"))]
        with self.assertRaisesRegex(ValueError, "Conflicting Ashby application"):
            public_fetch(client, url, Mock())

    def test_grafana_preserves_est_only_without_claiming_nationwide_eligibility(self):
        url = "https://job-boards.greenhouse.io/grafanalabs/jobs/12345"
        detail = greenhouse_detail(company_name="Grafana Labs", absolute_url=url,
                                   location={"name": "United States (Remote)"},
                                   content="<p>We are considering applicants from USA in EST time zones only.</p>")
        page = '<h1>Synthetic role</h1><form id="application-form" action="/grafanalabs/jobs/12345"></form>'
        row = ats.greenhouse_source(page, detail, "grafana-labs", "12345", url)
        body = '<script type="application/ld+json">' + json.dumps(row) + '</script>'
        job = collector.normalize_posting(body, url, "grafana-labs", NOW)
        self.assertEqual((job["arrangement"], job["remoteScope"], job["eligibleStates"]),
                         ("remote", "unknown", []))
        self.assertIn("EST time zones only", job["locationNote"])

    def test_tailscale_hybrid_uses_the_exact_us_city_and_state(self):
        url = "https://job-boards.greenhouse.io/tailscale/jobs/12345"
        detail = greenhouse_detail(company_name="Tailscale", absolute_url=url,
                                   location={"name": "Hybrid (Denver, Colorado, United States)"})
        page = '<h1>Synthetic role</h1><form id="application-form" action="/tailscale/jobs/12345"></form>'
        row = ats.greenhouse_source(page, detail, "tailscale", "12345", url)
        body = '<script type="application/ld+json">' + json.dumps(row) + '</script>'
        job = collector.normalize_posting(body, url, "tailscale", NOW)
        self.assertEqual(job["arrangement"], "hybrid")
        self.assertEqual(job["locations"], [{"city":"Denver","state":"Colorado"}])

    def test_clickhouse_role_workplace_overrides_the_ashby_generic_remote_field(self):
        url = f"https://jobs.ashbyhq.com/clickhouse/{ASHBY_ID}"
        page = ashby_page("clickhouse", locationName="San Francisco",
                          schema_fields={"jobLocationType":"TELECOMMUTE"})
        source = ats.ashby_source(page, "clickhouse", ASHBY_ID, url)
        self.assertEqual(source["jobLocationType"], "HYBRID")

    def test_cribl_verifies_own_exact_posting_with_matching_greenhouse_identity(self):
        url = "https://cribl.io/job-detail/?gh_jid=12345"
        row = greenhouse_detail(company_name="Cribl", absolute_url=url,
                                location={"name": "Remote - Chicago, Illinois"})
        flight = '<script>self.__next_f.push(' + json.dumps([1, json.dumps({"data": row}, separators=(",", ":"))]) + ')</script>'
        meta = '<link rel="canonical" href="https://cribl.io/job-detail/12345/"><title>Synthetic role</title>'
        source = ats.greenhouse_source(meta + flight, row, "cribl", "12345", url)
        self.assertEqual((source["jobLocationType"], source["_verifiedUsRemoteLocation"]), ("TELECOMMUTE", True))
        self.assertNotIn("applicantLocationRequirements", source)
        with self.assertRaisesRegex(ValueError, "Conflicting Greenhouse"):
            ats.greenhouse_source(meta + flight.replace("7654", "7655"), row, "cribl", "12345", url)
        self.assertEqual(ats.role(url), ("cribl", "12345"))
        self.assertIsNone(ats.role(url + "&other=1"))

    def test_chainguard_only_uses_explicit_us_remote_locations(self):
        for label, expected in (("California - Remote", ["California"]), ("United States - Remote", [])):
            with self.subTest(label=label):
                source = {}
                ats.greenhouse_remote_location(source, "chainguard", ["Canada - Remote", label])
                self.assertTrue(source["_verifiedUsRemoteLocation"])
                self.assertEqual([x["name"] for x in source.get("applicantLocationRequirements", [])], expected)
        outside = {}
        ats.greenhouse_remote_location(outside, "chainguard", ["United Kingdom - Remote"])
        self.assertFalse(outside)

    def test_temporal_exact_role_workplace_supersedes_generic_schema(self):
        url = f"https://jobs.ashbyhq.com/temporal/{ASHBY_ID}"
        for workplace, arrangement, remote_scope in (("Hybrid", "hybrid", "unknown"), ("Remote", "remote", "unknown")):
            with self.subTest(workplace=workplace):
                detail = ashby_page("temporal", locationName="San Francisco, California",
                                    workplaceType=workplace,
                                    schema_fields={"jobLocationType": "TELECOMMUTE",
                                                   "applicantLocationRequirements": {"@type": "Country", "name": "United States"}})
                client = Mock(host=ats.ASHBY, ats_company="temporal")
                client.get.return_value = (200, detail)
                _, body = public_fetch(client, url, Mock())
                job = collector.normalize_posting(body, url, "temporal", NOW)
                self.assertEqual((job["arrangement"], job["remoteScope"]), (arrangement, remote_scope))

    def test_chime_posting_keeps_exact_location_id_when_requisition_is_shared(self):
        url = f"https://{ats.GREENHOUSE}/chime/jobs/12345"
        alias = "https://boards.greenhouse.io/chime/jobs/12345?gh_jid=12345"
        row = greenhouse_detail(company_name="Chime Financial, Inc", absolute_url=alias,
                                location={"name": "Chicago, IL, USA"})
        page = '<h1>Synthetic role</h1><form id="application-form" action="/chime/jobs/12345?gh_jid=12345"></form>'
        client = Mock(host=ats.GREENHOUSE, ats_company="chime")
        api = Mock()
        api.get.return_value = (200, json.dumps({"jobs": [row], "meta": {"total": 1}}))
        self.assertEqual(public_search(client, Mock(return_value=api)), {"12345": url})
        data = ats.greenhouse_source(page, row, "chime", "12345", url)
        self.assertEqual(data["identifier"], {"value": "12345"})
        self.assertEqual(data["_identifierType"], "posting-id")
        self.assertEqual(data["jobLocation"][0]["address"]["addressRegion"], "IL")
        with self.assertRaises(ValueError):
            ats.greenhouse_source(page, dict(row, absolute_url=alias.replace("gh_jid=12345", "gh_jid=54321")),
                                  "chime", "12345", url)

    def test_reddit_uses_explicit_us_remote_label_and_posting_id(self):
        url = f"https://{ats.GREENHOUSE}/reddit/jobs/12345"
        row = greenhouse_detail(company_name="Reddit", absolute_url=url,
                                location={"name": "Remote - United States"})
        page = '<h1>Synthetic role</h1><form id="application-form" action="/reddit/jobs/12345"></form>'
        data = ats.greenhouse_source(page, row, "reddit", "12345", url)
        self.assertEqual(data["jobLocationType"], "TELECOMMUTE")
        self.assertTrue(data["_verifiedUsRemoteLocation"])
        self.assertEqual(data["identifier"], {"value": "12345"})
        canada = ats.greenhouse_source(page, dict(row, location={"name": "Remote - Canada"}),
                                      "reddit", "12345", url)
        self.assertNotIn("_verifiedUsRemoteLocation", canada)

    def test_supabase_uses_careers_inventory_and_only_exact_listed_role_ids(self):
        url = f"https://jobs.ashbyhq.com/supabase/{ASHBY_ID}"
        job = {"id": ASHBY_ID, "jobUrl": url, "applyUrl": url + "/application",
               "isListed": True, "publishedAt": "2026-11-20T01:00:00Z"}
        invalid = dict(job, id="916fa6f6-f441-43c6-9769-27e4bf0b2cca",
                       jobUrl=url[:-1] + "a", applyUrl=url + "/application")
        data = {"props": {"pageProps": {"jobs": {"Engineering": [job, invalid]}}}}
        website = Mock()
        website.get.return_value = (200, '<script id="__NEXT_DATA__" type="application/json">'
                                    + json.dumps(data) + '</script>')
        client = Mock(host=ats.ASHBY, ats_company="supabase")
        self.assertEqual(public_search(client, Mock(return_value=website)), {ASHBY_ID: url})
        website.get.assert_called_once_with("https://supabase.com/careers")
        self.assertEqual(client.discovery_dates, {ASHBY_ID: "2026-11-19"})

    def test_supabase_exact_application_missing_uses_normal_closure_signals(self):
        url = f"https://jobs.ashbyhq.com/supabase/{ASHBY_ID}"
        client = Mock(host=ats.ASHBY, ats_company="supabase")
        detail = ashby_page("supabase")
        for status in (404, 410):
            client.get.side_effect = [(200, detail), (status, "")]
            self.assertEqual(public_fetch(client, url, Mock()), (status, ""))
        client.get.side_effect = [(200, detail), collector.SourceError("Employer request failed: HTTP 403")]
        with self.assertRaises(collector.SourceError):
            public_fetch(client, url, Mock())

    def test_supabase_remote_scope_depends_on_role_location_and_state_restrictions(self):
        url = f"https://jobs.ashbyhq.com/supabase/{ASHBY_ID}"
        for label, description, scope, states in (
            ("Remote, USA", "", "nationwide", []),
            ("Remote, Global", "", "unknown", []),
            ("Remote, AMER", "", "unknown", []),
            ("Remote, USA", "This role is open to candidates in Michigan and Ohio only.", "states", ["Michigan", "Ohio"]),
            ("Remote, USA", "Candidates must be based in the San Francisco Bay Area, California.", "unknown", []),
            ("Remote", "", None, []),
            ("Remote, EMEA", "", None, []),
        ):
            with self.subTest(label=label, description=description):
                detail = ashby_page("supabase", workplaceType="Remote", locationName=label,
                                    schema_fields={"jobLocation": [], "description": description})
                client = Mock(host=ats.ASHBY, ats_company="supabase")
                client.get.return_value = (200, detail)
                _, body = public_fetch(client, url, Mock())
                job = collector.normalize_posting(body, url, "supabase", NOW)
                if scope is None:
                    self.assertIsNone(job)
                else:
                    self.assertEqual((job["arrangement"], job["remoteScope"], job["eligibleStates"]),
                                     ("remote", scope, states))
                self.assertEqual([call.args[0] for call in client.get.call_args_list],
                                 [url, url + "/application"])

    def test_matching_unlisted_ashby_posting_skips_application(self):
        client = Mock(host=ats.ASHBY, ats_company="openai")
        client.get.return_value = (200, ashby_page("openai", isListed=False))
        self.assertEqual(public_fetch(client, ASHBY_ROLE, Mock()), (404, ""))
        client.get.assert_called_once_with(ASHBY_ROLE)
        for fields in ({"id": "another"}, {"isConfidential": True}):
            client.get.return_value = (200, ashby_page("openai", isListed=False, **fields))
            with self.assertRaisesRegex(ValueError, "listed public"):
                public_fetch(client, ASHBY_ROLE, Mock())

    def test_ashby_checks_listed_identity_and_application_for_both_tenants(self):
        for company in ("openai", "perplexity"):
            with self.subTest(company=company):
                host, board, _, _ = ats.BOARDS[company]
                url = f"https://{host}/{board}/{ASHBY_ID}"
                client = Mock(host=host, ats_company=company)
                client.get.return_value = (200, ashby_page(company))
                self.assertEqual(public_search(client, Mock()), {ASHBY_ID: url})
                _, body = public_fetch(client, url, Mock())
                job = collector.normalize_posting(body, url, company, NOW)
                self.assertEqual((job["postedAt"], job["employmentType"], job["arrangement"]),
                                 ("2026-11-16", "Full-time", "hybrid"))
                self.assertEqual(job["requisitionId"], ASHBY_ID)
                client.get.side_effect = [
                    (200, ashby_page(company)),
                    (200, ashby_page(company, id="different")),
                ]
                with self.assertRaisesRegex(ValueError, "application identity"):
                    public_fetch(client, url, Mock())
                with self.assertRaisesRegex(ValueError, "listed public"):
                    ats.ashby_source(ashby_page(company, isConfidential=True), company, ASHBY_ID, url)

    def test_greenhouse_matches_verified_first_publication_and_role_form(self):
        row = greenhouse_detail()
        api = Mock()
        api.get.side_effect = [
            (200, json.dumps({"jobs": [row], "meta": {"total": 1}})),
            (200, json.dumps(row)),
        ]
        body = '<h1>Synthetic role</h1><form id="application-form" action="/anthropic/jobs/12345"></form>'
        client = Mock(host=ats.GREENHOUSE, ats_company="anthropic")
        client.get.return_value = (200, body)
        factory = Mock(return_value=api)
        self.assertEqual(public_search(client, factory), {"12345": GREENHOUSE_ROLE})
        factory.assert_called_once_with(ats.GREENHOUSE_API)
        status, normalized = public_fetch(client, GREENHOUSE_ROLE, factory)
        self.assertEqual(status, 200)
        jobs, _, report = collector.reconcile(
            "anthropic", [], {}, {"12345": GREENHOUSE_ROLE}, Mock(return_value=(200, normalized)), NOW)
        self.assertEqual(report["added"], 1)
        self.assertEqual(jobs[0]["postedAt"], "2026-11-16")
        self.assertEqual(jobs[0]["employmentType"], "Not specified")
        self.assertEqual(jobs[0]["arrangement"], "unknown")
        self.assertEqual(jobs[0]["locations"], [{"city": "San Francisco", "state": "California"}])
        with self.assertRaisesRegex(ValueError, "first-published"):
            ats.greenhouse_source(body, greenhouse_detail(first_published=None), "anthropic", "12345", GREENHOUSE_ROLE)
        with self.assertRaisesRegex(ValueError, "application"):
            ats.greenhouse_source(body.replace("/12345", "/54321"), row, "anthropic", "12345", GREENHOUSE_ROLE)

    def test_route_and_retention_guards(self):
        self.assertIsNone(ats.role(ASHBY_ROLE + "/application"))
        self.assertIsNone(ats.role(GREENHOUSE_ROLE.replace("anthropic", "other")))
        self.assertIsNone(ats.role(ASHBY_ROLE + "?session=1"))
        client = Mock(host=ats.ASHBY, ats_company="openai")
        client.get.return_value = (200, ashby_page("openai"))
        _, body = public_fetch(client, ASHBY_ROLE, Mock())
        old = collector.normalize_posting(body, ASHBY_ROLE, "openai", NOW)
        foreign = ASHBY_ROLE.replace("/openai/", "/Perplexity/")
        with self.assertRaisesRegex(ValueError, "tenant"):
            collector.normalize_posting(body, foreign, "openai", NOW)
        denied = Mock(side_effect=collector.SourceError("Employer request failed: HTTP 429"))
        jobs, _, report = collector.reconcile("openai", [old], {}, {}, denied, NOW)
        self.assertEqual(jobs, [old])
        self.assertEqual(len(report["errors"]), 1)


    def test_cresta_us_remote_only_uses_explicit_state_evidence(self):
        url = GREENHOUSE_ROLE.replace("anthropic", "cresta")
        row = greenhouse_detail(company_name="Cresta", absolute_url=url,
                                location={"name": "United States (Remote)"})
        body = '<h1>Synthetic role</h1><form id="application-form" action="/cresta/jobs/12345"></form>'
        client = Mock(host=ats.GREENHOUSE, ats_company="cresta")
        client.get.return_value = (200, body)
        for description, expected in (("", []), ("Candidates must reside in Ohio or Illinois.", ["Illinois", "Ohio"])):
            client.greenhouse_api.get.return_value = (200, json.dumps({**row, "content": description}))
            _, normalized = public_fetch(client, url, Mock())
            job = collector.normalize_posting(normalized, url, "cresta", NOW)
            self.assertEqual(job["arrangement"], "remote")
            self.assertEqual(job["remoteScope"], "states" if expected else "unknown")
            self.assertEqual(job["eligibleStates"], expected)

    def test_ramp_uses_role_workplace_over_generic_remote_schema(self):
        url = ASHBY_ROLE.replace("openai", "ramp")
        body = ashby_page("ramp", workplaceType="Hybrid")
        body = body.replace('"employmentType": "FULL_TIME"', '"jobLocationType": "TELECOMMUTE", '
                            '"applicantLocationRequirements": {"@type": "Country", "name": "United States"}, '
                            '"employmentType": "FULL_TIME"')
        client = Mock(host=ats.ASHBY, ats_company="ramp")
        client.get.return_value = (200, body)
        _, normalized = public_fetch(client, url, Mock())
        job = collector.normalize_posting(normalized, url, "ramp", NOW)
        self.assertEqual((job["arrangement"], job["remoteScope"]), ("hybrid", "unknown"))


    def test_ramp_verifies_each_office_and_remote_option_from_the_matching_board_row(self):
        url = ASHBY_ROLE.replace("openai", "ramp")
        board = {"id": ASHBY_ID, "title": "Synthetic role", "jobUrl": url,
                 "location": "New York, NY (HQ)",
                 "address": {"postalAddress": {"addressCountry": "US", "addressRegion": "NY",
                                                "addressLocality": "New York City"}},
                 "secondaryLocations": [
                     {"location": "San Francisco, CA", "address": {"postalAddress": {
                         "addressCountry": "US", "addressRegion": "CA", "addressLocality": "San Francisco"}}},
                     {"location": "Remote (US)"},
                 ]}
        client = Mock(host=ats.ASHBY, ats_company="ramp", ramp_postings={ASHBY_ID: board})
        body = ashby_page("ramp", workplaceType="Hybrid")
        client.get.return_value = (200, body)
        _, normalized = public_fetch(client, url, Mock())
        job = collector.normalize_posting(normalized, url, "ramp", NOW)
        self.assertEqual(job["arrangements"], ["on-site", "hybrid", "remote"])
        self.assertEqual({location["state"] for location in job["locations"]}, {"New York", "California"})
        self.assertEqual((job["remoteScope"], job["eligibleStates"]), ("nationwide", []))
        restricted = normalized.replace('"datePosted":', '"description":"Candidates must reside in Ohio.", "datePosted":')
        job = collector.normalize_posting(restricted, url, "ramp", NOW)
        self.assertEqual((job["remoteScope"], job["eligibleStates"]), ("states", ["Ohio"]))
        office_only = normalized.replace('"datePosted":', '"description":"This role is hybrid only.", "datePosted":')
        job = collector.normalize_posting(office_only, url, "ramp", NOW)
        self.assertEqual((job["arrangement"], job["remoteScope"]), ("hybrid", "unknown"))
        self.assertNotIn("arrangements", job)
