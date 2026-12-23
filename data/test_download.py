import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import download


class DownloadTests(unittest.TestCase):
    def test_pinned_corpus(self):
        rows = download.load_filings()
        self.assertEqual(len(rows), 25)
        self.assertEqual(len({r["accession_number"] for r in rows}), 25)
        self.assertEqual(
            {(r["ticker"], r["report_date"][:4]) for r in rows},
            {
                (t, str(y))
                for t in ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL")
                for y in range(2021, 2026)
            },
        )
        for row in rows:
            self.assertEqual(row["local_path"].split("/")[0], row["report_date"][:4])
            self.assertIn(row["filing_date"], row["local_path"])
            self.assertIn(row["accession_number"].replace("-", ""), row["source_url"])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.root / "manifest.json"
        self.manifest.write_text("previous")
        self.rows = download.load_filings()[:2]
        for row in self.rows:
            row["html_sha256"] = hashlib.sha256(row["ticker"].encode()).hexdigest()
        self.first, self.second = [self.root / row["local_path"] for row in self.rows]

    def run_download(self):
        with patch.object(download, "load_filings", return_value=self.rows):
            download.download_filings(self.root, "Research contact@mycompany.org")

    @patch("download.time.sleep")
    @patch("download.get_bytes", side_effect=[b"AAPL", TimeoutError(), b"AAPL"])
    def test_resume_after_interruption(self, fetch, sleep):
        with self.assertRaises(TimeoutError):
            self.run_download()
        self.assertEqual(self.manifest.read_text(), "previous")
        self.assertEqual(self.first.read_bytes(), b"AAPL")
        self.assertFalse(self.second.exists())
        self.run_download()
        self.run_download()
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(json.loads(self.manifest.read_text())["filings"], self.rows)

    @patch("download.get_bytes", return_value=b"truncated")
    def test_bad_response_and_local_conflict(self, fetch):
        with self.assertRaises(ValueError):
            self.run_download()
        self.assertFalse(self.first.exists())
        self.first.parent.mkdir(parents=True, exist_ok=True)
        self.first.write_bytes(b"original")
        with self.assertRaises(ValueError):
            self.run_download()
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.first.read_bytes(), b"original")
        self.assertEqual(self.manifest.read_text(), "previous")

    @patch("download.request.urlopen")
    def test_agent_required_and_sent(self, urlopen):
        for agent in (
            "",
            "Research",
            "Document Assistant your.email@example.com",
            "X\nY a@b.org",
        ):
            with self.assertRaises(ValueError):
                download.download_filings(self.root, agent)
        urlopen.assert_not_called()
        agent = "Research contact@mycompany.org"
        download.get_bytes(self.rows[0]["source_url"], agent)
        self.assertEqual(urlopen.call_args.args[0].get_header("User-agent"), agent)
