import unittest
import sys
from unittest.mock import patch

from agent_console.mobile import (
    MobileSettings,
    _is_lan_address,
    _prioritize_lan_addresses,
    build_pairing_payload,
    extract_bearer_token,
    generate_mobile_token,
    is_loopback_host,
    load_mobile_settings,
    qr_svg_data_uri,
    redact_token,
    validate_mobile_token,
)


class MobileCoreTests(unittest.TestCase):
    def test_load_mobile_settings_reads_environment(self):
        settings = load_mobile_settings(
            {
                "CLIDECK_MOBILE_TOKEN": "secret-token",
                "CLIDECK_SERVER_HOST": "0.0.0.0",
                "CLIDECK_SERVER_PORT": "7879",
                "CLIDECK_UNSAFE_NO_MOBILE_TOKEN": "true",
                "CLIDECK_SERVER_NAME": "Desk",
                "CLIDECK_MOBILE_CORS_ORIGINS": "capacitor://localhost,http://localhost:5173",
            }
        )

        self.assertEqual(settings.token, "secret-token")
        self.assertEqual(settings.host, "0.0.0.0")
        self.assertEqual(settings.port, 7879)
        self.assertTrue(settings.unsafe_no_token)
        self.assertEqual(settings.server_name, "Desk")
        self.assertEqual(settings.capacitor_origins, ("capacitor://localhost", "http://localhost:5173"))

    def test_load_mobile_settings_uses_safe_defaults(self):
        settings = load_mobile_settings({})

        self.assertIsNone(settings.token)
        self.assertEqual(settings.host, "127.0.0.1")
        self.assertEqual(settings.port, 7878)
        self.assertFalse(settings.unsafe_no_token)
        self.assertIn("capacitor://localhost", settings.capacitor_origins)

    def test_generate_mobile_token_has_high_entropy_urlsafe_shape(self):
        first = generate_mobile_token()
        second = generate_mobile_token()

        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(first), 32)
        self.assertRegex(first, r"^[A-Za-z0-9_-]+$")

    def test_loopback_detection_uses_peer_host_values(self):
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("::1"))
        self.assertTrue(is_loopback_host("localhost"))
        self.assertFalse(is_loopback_host("192.168.1.24"))
        self.assertFalse(is_loopback_host("10.0.0.12"))
        self.assertFalse(is_loopback_host("example.com"))
        self.assertFalse(is_loopback_host(None))

    def test_extract_bearer_token_accepts_only_bearer_headers(self):
        self.assertEqual(extract_bearer_token("Bearer abc123"), "abc123")
        self.assertEqual(extract_bearer_token("bearer abc123"), "abc123")
        self.assertIsNone(extract_bearer_token("Basic abc123"))
        self.assertIsNone(extract_bearer_token("Bearer"))
        self.assertIsNone(extract_bearer_token(None))

    def test_validate_mobile_token_uses_configured_secret(self):
        settings = MobileSettings(token="secret-token", host="0.0.0.0", port=7878, unsafe_no_token=False, server_name="Desk")

        self.assertTrue(validate_mobile_token(settings, "Bearer secret-token"))
        self.assertFalse(validate_mobile_token(settings, "Bearer wrong"))
        self.assertFalse(validate_mobile_token(settings, None))

    def test_validate_mobile_token_allows_explicit_unsafe_mode_only(self):
        safe = MobileSettings(token=None, host="0.0.0.0", port=7878, unsafe_no_token=False, server_name="Desk")
        unsafe = MobileSettings(token=None, host="0.0.0.0", port=7878, unsafe_no_token=True, server_name="Desk")

        self.assertFalse(validate_mobile_token(safe, None))
        self.assertTrue(validate_mobile_token(unsafe, None))

    def test_build_pairing_payload_uses_host_port_token_and_redacted_preview(self):
        settings = MobileSettings(token="secret-token", host="0.0.0.0", port=7878, unsafe_no_token=False, server_name="Desk PC")
        payload = build_pairing_payload(settings, host="192.168.1.20")

        self.assertEqual(payload["host"], "192.168.1.20")
        self.assertEqual(payload["port"], 7878)
        self.assertEqual(payload["token"], "secret-token")
        self.assertEqual(payload["token_preview"], "secr...oken")
        self.assertEqual(payload["name"], "Desk PC")
        self.assertEqual(payload["uri"], "clideck://pair?host=192.168.1.20&port=7878&token=secret-token&name=Desk+PC")

    def test_build_pairing_payload_selects_lan_candidate_for_wildcard_host(self):
        settings = MobileSettings(token="secret-token", host="0.0.0.0", port=7878, unsafe_no_token=False, server_name="Desk")
        with patch("agent_console.mobile.lan_ip_candidates", return_value=["192.168.1.20"]):
            payload = build_pairing_payload(settings)

        self.assertEqual(payload["host"], "192.168.1.20")

    def test_lan_candidates_prefer_routable_wifi_over_virtual_adapters(self):
        addresses = [
            "172.27.224.1",
            "192.168.1.15",
            "192.168.131.1",
            "192.168.179.1",
            "192.168.56.1",
            "198.18.0.1",
        ]

        ordered = _prioritize_lan_addresses(addresses, default_route_address="192.168.1.15")

        self.assertEqual(ordered[0], "192.168.1.15")
        self.assertLess(ordered.index("192.168.1.15"), ordered.index("172.27.224.1"))
        self.assertNotIn("198.18.0.1", ordered)

    def test_build_pairing_payload_rejects_wildcard_without_lan_candidate(self):
        settings = MobileSettings(token="secret-token", host="0.0.0.0", port=7878, unsafe_no_token=False, server_name="Desk")
        with patch("agent_console.mobile.lan_ip_candidates", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "no LAN IP address was found"):
                build_pairing_payload(settings)

    def test_tailscale_cgnat_addresses_are_pairing_candidates(self):
        self.assertTrue(_is_lan_address("100.64.0.1"))
        self.assertTrue(_is_lan_address("100.127.255.254"))
        self.assertFalse(_is_lan_address("100.128.0.1"))

    def test_benchmark_and_tunnel_addresses_are_not_pairing_candidates(self):
        self.assertFalse(_is_lan_address("198.18.0.1"))
        self.assertFalse(_is_lan_address("198.19.255.254"))

    def test_redact_token_handles_short_and_long_values(self):
        self.assertEqual(redact_token("abcdef123456"), "abcd...3456")
        self.assertEqual(redact_token("short"), "*****")
        self.assertEqual(redact_token(""), "")

    def test_qr_svg_data_uri_returns_svg_data_url(self):
        try:
            import qrcode  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("qrcode is not installed in this environment")

        data_uri = qr_svg_data_uri("clideck://pair?host=192.168.1.20&port=7878&token=secret")

        self.assertTrue(data_uri.startswith("data:image/svg+xml;base64,"))
        self.assertGreater(len(data_uri), 200)

    def test_qr_svg_data_uri_requires_qrcode_dependency(self):
        with patch.dict(sys.modules, {"qrcode": None}, clear=False):
            with self.assertRaises(ModuleNotFoundError):
                qr_svg_data_uri("clideck://pair?host=192.168.1.20&port=7878&token=secret")


if __name__ == "__main__":
    unittest.main()
