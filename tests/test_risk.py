"""Manifest and score-export validation tests."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from tgmonitor.risk import RiskContractError, load_manifest, load_scores

FIXTURES = Path(__file__).parent / "fixtures"


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


class RiskTests(unittest.TestCase):
    def test_sample_manifest(self) -> None:
        manifest = load_manifest(FIXTURES / "sample_manifest.json")
        self.assertEqual(manifest["level"], "entity")
        self.assertEqual(manifest["scale"], "0-100")
        self.assertFalse(manifest["monitoring_eligibility"])

    def test_sample_scores(self) -> None:
        book = load_scores(FIXTURES / "sample_risk_scores.csv")
        self.assertEqual(len(book.rows), 5)
        self.assertIsNotNone(book.get("telegram", "t.me/alpha_demo"))
        self.assertIsNotNone(book.get("instagram", "instagram.com/bright.example"))

    def test_entity_id_must_match(self) -> None:
        rows = read_rows(FIXTURES / "sample_risk_scores.csv")
        rows[0]["entity_id"] = "0" * 16
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scores.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaises(RiskContractError):
                load_scores(path)

    def test_duplicate_version_is_rejected(self) -> None:
        rows = read_rows(FIXTURES / "sample_risk_scores.csv")
        rows.append(dict(rows[0]))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scores.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaises(RiskContractError):
                load_scores(path)

    def test_header_only_is_valid(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scores.csv"
            header = (FIXTURES / "sample_risk_scores.csv").read_text(encoding="utf-8").splitlines()[0]
            path.write_text(header + "\n", encoding="utf-8")
            book = load_scores(path)
            self.assertEqual(book.rows, [])

    def test_wrong_manifest_scale_is_rejected(self) -> None:
        data = json.loads((FIXTURES / "sample_manifest.json").read_text(encoding="utf-8"))
        data["scale"] = "0-1"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(RiskContractError):
                load_manifest(path)


if __name__ == "__main__":
    unittest.main()
