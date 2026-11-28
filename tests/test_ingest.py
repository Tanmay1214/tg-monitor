"""End-to-end M0 ingest tests on the synthetic fixture."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from tgmonitor.ingest import run

FIXTURES = Path(__file__).parent / "fixtures"


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class IngestTests(unittest.TestCase):
    def test_sample_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = run(
                FIXTURES / "sample_manifest.json",
                FIXTURES / "sample_risk_scores.csv",
                FIXTURES / "sample_seed.csv",
                directory,
                FIXTURES / "sample_join_report.csv",
            )
            self.assertEqual(report["seed"]["rows"], 5)
            self.assertEqual(report["seed"]["raw_unique_pairs"], 5)
            self.assertEqual(report["seed"]["unique_links"], 5)
            self.assertEqual(report["seed"]["duplicate_rows"], 0)
            self.assertEqual(report["seed"]["canonical_merges"], 0)
            self.assertEqual(report["risk"]["rows"], 5)
            self.assertEqual(report["risk"]["matched_candidates"], 5)
            self.assertEqual(report["gate"]["blocked_eligibility"], 2)
            self.assertEqual(report["gate"]["unsupported_platform"], 1)
            self.assertEqual(report["gate"]["blocked_role"], 1)
            self.assertEqual(report["gate"]["review"], 1)
            self.assertEqual(report["compare_join"]["rows"], 5)
            self.assertTrue((Path(directory) / "candidates.jsonl").exists())
            self.assertTrue((Path(directory) / "aggregate.json").exists())

    def test_duplicate_rows_are_collapsed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            seed = Path(directory) / "seed.csv"
            rows = read_rows(FIXTURES / "sample_seed.csv")
            rows.append(dict(rows[0]))
            with seed.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
            report = run(
                FIXTURES / "sample_manifest.json",
                FIXTURES / "sample_risk_scores.csv",
                seed,
                directory,
            )
            self.assertEqual(report["seed"]["rows"], 6)
            self.assertEqual(report["seed"]["raw_unique_pairs"], 5)
            self.assertEqual(report["seed"]["unique_links"], 5)
            self.assertEqual(report["seed"]["duplicate_rows"], 1)

    def test_manifest_eligibility_blocks_monitoring(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = run(
                FIXTURES / "sample_manifest.json",
                FIXTURES / "sample_risk_scores.csv",
                FIXTURES / "sample_seed.csv",
                directory,
            )
            self.assertEqual(report["gate"].get("monitor_candidate", 0), 0)
            self.assertEqual(report["gate"].get("priority_candidate", 0), 0)
            self.assertGreater(report["gate"].get("blocked_eligibility", 0), 0)

    def test_report_contains_no_raw_identifiers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = run(
                FIXTURES / "sample_manifest.json",
                FIXTURES / "sample_risk_scores.csv",
                FIXTURES / "sample_seed.csv",
                directory,
            )
            text = json.dumps(report)
            self.assertNotIn("alpha_demo", text)
            self.assertNotIn("SYN-001", text)


if __name__ == "__main__":
    unittest.main()
