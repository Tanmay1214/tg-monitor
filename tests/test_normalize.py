"""Conservative normalization tests."""

from __future__ import annotations

import unittest

from tgmonitor.normalize import normalize_id_number


class NormalizeTests(unittest.TestCase):
    def test_telegram_url(self) -> None:
        candidate = normalize_id_number("https://www.t.me/Alpha_Demo/")
        self.assertEqual(candidate.parse_status, "parsed")
        self.assertEqual(candidate.platform, "telegram")
        self.assertEqual(candidate.canonical, "t.me/alpha_demo")

    def test_instagram_url(self) -> None:
        candidate = normalize_id_number("https://www.instagram.com/bright.example/")
        self.assertEqual(candidate.parse_status, "parsed")
        self.assertEqual(candidate.platform, "instagram")
        self.assertEqual(candidate.canonical, "instagram.com/bright.example")

    def test_phone(self) -> None:
        candidate = normalize_id_number("+91 98765 43210")
        self.assertEqual(candidate.platform, "phone")
        self.assertEqual(candidate.canonical, "9876543210")
        self.assertEqual(candidate.entity_type, "identifier")

    def test_upi(self) -> None:
        candidate = normalize_id_number("simstore.rj@okhdfcbank")
        self.assertEqual(candidate.platform, "upi")
        self.assertEqual(candidate.canonical, "simstore.rj@okhdfcbank")

    def test_bare_handle_uses_narrative(self) -> None:
        candidate = normalize_id_number("@relay_demo", "", "Synthetic note says Telegram @relay_demo")
        self.assertEqual(candidate.platform, "telegram")
        self.assertEqual(candidate.canonical, "t.me/relay_demo")
        self.assertEqual(candidate.platform_source, "narrative")
        self.assertEqual(candidate.platform_confidence, "medium")

    def test_bare_handle_without_platform_is_ambiguous(self) -> None:
        candidate = normalize_id_number("@relay_demo", "", "No platform word here")
        self.assertEqual(candidate.parse_status, "ambiguous_platform")
        self.assertEqual(candidate.platform, "unknown")

    def test_id_name_inference(self) -> None:
        candidate = normalize_id_number("@relay_demo", "Telegram", "")
        self.assertEqual(candidate.platform, "telegram")
        self.assertEqual(candidate.platform_source, "inferred")
        self.assertEqual(candidate.platform_confidence, "low")

    def test_invite_and_multisegment_are_unsupported(self) -> None:
        self.assertEqual(normalize_id_number("https://t.me/+invite").parse_status, "unsupported_format")
        self.assertEqual(
            normalize_id_number("https://instagram.com/p/abc").parse_status, "unsupported_format"
        )

    def test_query_is_unsupported(self) -> None:
        candidate = normalize_id_number("https://facebook.com/profile.php?id=1")
        self.assertEqual(candidate.parse_status, "unsupported_format")

    def test_instagram_query_profile_is_relaxed(self) -> None:
        candidate = normalize_id_number("https://www.instagram.com/bright.example/?igsh=abc")
        self.assertEqual(candidate.parse_status, "parsed")
        self.assertEqual(candidate.canonical, "instagram.com/bright.example")

    def test_instagram_stories_path_stays_rejected(self) -> None:
        candidate = normalize_id_number("https://www.instagram.com/stories/bright.example/?igsh=abc")
        self.assertEqual(candidate.parse_status, "unsupported_format")

    def test_telegram_username_message_number(self) -> None:
        candidate = normalize_id_number("https://t.me/alpha_demo/12345")
        self.assertEqual(candidate.parse_status, "parsed")
        self.assertEqual(candidate.canonical, "t.me/alpha_demo")

    def test_telegram_query_stays_rejected(self) -> None:
        candidate = normalize_id_number("https://t.me/alpha_demo?x=1")
        self.assertEqual(candidate.parse_status, "unsupported_format")

    def test_facebook_share_route_stays_rejected(self) -> None:
        candidate = normalize_id_number("https://www.facebook.com/share/abc123/")
        self.assertEqual(candidate.parse_status, "unsupported_format")

    def test_unknown_value_is_unsupported(self) -> None:
        candidate = normalize_id_number("some random text")
        self.assertEqual(candidate.parse_status, "unsupported_format")

    def test_phone_is_not_telegram(self) -> None:
        candidate = normalize_id_number("9876543210")
        self.assertNotEqual(candidate.platform, "telegram")


if __name__ == "__main__":
    unittest.main()
