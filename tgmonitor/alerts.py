"""Deterministic alert rules for monitored posts."""

from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_RULES = [
    {"id": "account-rent", "severity": "high", "keywords": ["account rent", "account on rent", "current account", "account do", "किराये"]},
    {"id": "sim-sale", "severity": "high", "keywords": ["pre-activated sim", "sim card", "सिम"]},
    {"id": "atm-card", "severity": "high", "keywords": ["atm card", "debit card", "एटीएम"]},
    {"id": "fake-documents", "severity": "high", "keywords": ["fake aadhaar", "fake pan", "forged document", "फर्जी"]},
    {"id": "drugs", "severity": "high", "keywords": ["ganja", "charas", "smack", "mdma", "गांजा", "चरस"]},
    {"id": "arms", "severity": "high", "keywords": ["pistol", "katta", "rifle", "हथियार"]},
    {"id": "financial-recruitment", "severity": "medium", "keywords": ["commission", "payout", "settlement", "कमीशन"]},
    {"id": "identifier-phone", "severity": "medium", "regex": r"(?<![\w])(?:\+91[\s-]?)?[6-9](?:[\s\-]?\d){9}(?![\w])"},
    {"id": "identifier-upi", "severity": "medium", "regex": r"[A-Za-z0-9._-]{2,}@[A-Za-z][A-Za-z0-9.-]{1,}"},
    {"id": "identifier-telegram", "severity": "medium", "regex": r"t\.me/[A-Za-z0-9_]+"},
]


class AlertRuleError(ValueError):
    pass


def load_rules(path: str | Path | None = None) -> list[dict]:
    if path is None:
        return list(DEFAULT_RULES)
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rules = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(rules, list):
        raise AlertRuleError("alert rules must be a list")
    normalized = []
    for rule in rules:
        if not isinstance(rule, dict) or not rule.get("id"):
            raise AlertRuleError("each rule needs an id")
        if not rule.get("keywords") and not rule.get("regex"):
            raise AlertRuleError(f"rule {rule['id']} has no keywords or regex")
        normalized.append(rule)
    return normalized


def evaluate(text: str, rules: list[dict] | None = None) -> list[dict]:
    """Return one match per rule; first matching term/regex is recorded."""
    if not text:
        return []
    matches = []
    for rule in rules or DEFAULT_RULES:
        keywords = rule.get("keywords") or []
        lowered = text.casefold()
        hit = next((word for word in keywords if word.casefold() in lowered), None)
        if hit is not None:
            matches.append({
                "rule_id": rule["id"],
                "severity": rule.get("severity", "medium"),
                "match": hit,
            })
            continue
        regex = rule.get("regex")
        if regex:
            found = re.search(regex, text, re.IGNORECASE)
            if found:
                matches.append({
                    "rule_id": rule["id"],
                    "severity": rule.get("severity", "medium"),
                    "match": found.group(0),
                })
    return matches
