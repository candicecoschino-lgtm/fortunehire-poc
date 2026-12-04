"""Synthetic interruption and HTTP failures. No employer or publishing calls."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import test_collector
import collect_jobs as collector
from refresh_progress import SourceProgress


def events(output):
    prefix = "refresh_progress "
    return [json.loads(line.removeprefix(prefix)) for line in output.splitlines() if line.startswith(prefix)]


class RefreshProgressTests(unittest.TestCase):
    def test_progress_and_errors_are_flushed_before_abrupt_exit(self):
        fixture_dir = Path(test_collector.__file__).resolve().parent
        script = f"""
import os
import sys
import time
sys.path.insert(0, {str(fixture_dir)!r})
from test_collector import NOW, URL, body, c
from refresh_progress import SourceProgress

job = c.normalize_posting(body(), URL, 'boeing', NOW)
discovered = {{str(i): URL[:-5] + str(i) for i in range(50000, 50011)}}
checks = 0
def fetch(url):
    global checks
    if url == URL:
        raise ValueError('synthetic posting identity failure')
    checks += 1
    if checks == 11:
        os._exit(124)
    return 404, ''

with SourceProgress('boeing', time.monotonic()) as progress:
    c.reconcile('boeing', [job], {{}}, discovered, fetch, NOW, progress=progress)
    raise RuntimeError('Reconcile should not finish')
"""
        result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 124, result.stderr)
        stream = events(result.stdout)
        self.assertTrue(all(item["source"] == "boeing" for item in stream))
        failures = [event for event in stream if event["event"] == "source_error"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["phase"], "revalidate")
        self.assertEqual(failures[0]["url"], test_collector.URL)
        self.assertEqual(failures[0]["error"], "synthetic posting identity failure")
        self.assertTrue(any(item["event"] == "posting_progress" and item["phase"] == "new_candidates"
                            and item["postingsProcessed"] == 10 for item in stream))
        self.assertFalse(any(item["event"] == "phase_finished" and item["phase"] == "new_candidates"
                             for item in stream))

    def test_retry_and_terminal_access_error_report_the_exact_route(self):
        url = test_collector.URL
        client = collector.Client.__new__(collector.Client)
        client.host, client.delay, client.last = "jobs.boeing.com", 1, 0
        gateway_error = HTTPError(url, 503, "Temporary failure", {}, io.BytesIO())
        access_error = HTTPError(url, 403, "Denied", {}, io.BytesIO())
        self.addCleanup(gateway_error.close)
        self.addCleanup(access_error.close)
        open_request = Mock(side_effect=[gateway_error, access_error])
        client.opener = Mock(open=open_request)
        output = io.StringIO()
        with redirect_stdout(output), patch.object(collector.time, "sleep"):
            with SourceProgress("boeing", time.monotonic()) as progress:
                progress.begin("revalidate")
                with self.assertRaisesRegex(collector.SourceError, "HTTP 403"):
                    client.get(url, check=False)
        stream = events(output.getvalue())
        retries = [row for row in stream if row["event"] == "request_retry"]
        failures = [row for row in stream if row["event"] == "request_error"]
        self.assertEqual(open_request.call_count, 2)
        self.assertEqual([(row["url"], row["error"], row["delaySeconds"]) for row in retries],
                         [(url, "HTTP 503", 2)])
        self.assertEqual([(row["url"], row["error"]) for row in failures],
                         [(url, "Employer request failed: HTTP 403")])

    def test_sources_report_host_wait_and_denied_host_without_extra_requests(self):
        output = io.StringIO()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "public" / "data"
            data.mkdir(parents=True)
            (data / "jobs.json").write_text('{"jobs":[]}', encoding="utf-8")
            with redirect_stdout(output), patch.object(collector, "Client", return_value=Mock()),                     patch.object(collector, "discover", side_effect=collector.SourceError("HTTP 429")) as discover,                     patch.object(collector.subprocess, "run"):
                self.assertFalse(collector.run(root=root, companies=("ashby", "openai")))
            discover.assert_called_once()
            report = json.loads((data / "collection-status.json").read_text(encoding="utf-8"))
            self.assertEqual(set(report["sources"]), {"ashby", "openai"})
        stream = events(output.getvalue())
        waiting = [row for row in stream if row["event"] == "phase_started" and row["phase"] == "shared_host_wait"]
        self.assertEqual({row["source"] for row in waiting}, {"ashby", "openai"})
        self.assertTrue(any(row["event"] == "source_error" and row["error"].startswith("Shared ATS host blocked")
                            for row in stream))
        self.assertEqual(stream[-1], {"event":"report_written", "completedSources":2})
