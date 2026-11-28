"""Alert rule evaluation tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tgmonitor.alerts import DEFAULT_RULES, AlertRuleError, evaluate, load_rules


class AlertTests(unittest.TestCase):
    def test_account_rent_matches(self) -> None:
        matches = evaluate("Current account rent available, call 9876543210")
        ids = {match["rule_id"] for match in matches}
        self.assertIn("account-rent", ids)
        self.assertIn("identifier-phone", ids)

    def test_benign_text_matches_no_rule(self) -> None:
        self.assertEqual(evaluate("Rajasthan police recruitment notice"), [])

    def test_custom_rules(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps({"rules": [{"id": "custom", "severity": "high", "keywords": ["needle"]}]}), encoding="utf-8")
            rules = load_rules(path)
            matches = evaluate("a needle here", rules)
            self.assertEqual(matches[0]["rule_id"], "custom")
            self.assertEqual(matches[0]["severity"], "high")

    def test_invalid_rules_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rules.json"
            path.write_text(json.dumps({"rules": [{"severity": "high"}]}), encoding="utf-8")
            with self.assertRaises(AlertRuleError):
                load_rules(path)

    def test_default_rules_are_available(self) -> None:
        self.assertGreater(len(DEFAULT_RULES), 5)


if __name__ == "__main__":
    unittest.main()
