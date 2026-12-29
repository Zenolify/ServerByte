import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import remote_access


HOST = "monitor.example.net"
TUNNEL = "11111111-1111-1111-1111-111111111111"
AUDIENCE = "a" * 64
PUBLISHED = {
    "action": "plan", "mode": "cloudflare-published", "hostname": HOST,
    "team": "example-team", "audience": AUDIENCE, "tunnel": TUNNEL,
}


class RemoteAccessTests(unittest.TestCase):
    def setUp(self):
        self.station = SimpleNamespace(cfg={})

    def request(self, body):
        return remote_access.handle(self.station, 8000, body)

    @patch("remote_access.cloud_plan.inspect", return_value={})
    def test_published_requires_access_enforcement_at_origin(self, inspect):
        result = self.request(PUBLISHED)
        inspect.assert_called_once_with(HOST)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["set"], {
            "privateAccess": True, "browserLogin": True, "privateHost": HOST,
            "cloudflareAccess": {"team": "example-team", "audience": AUDIENCE},
        })
        self.assertIn("service: http://127.0.0.1:8000", result["configuration"])
        self.assertIn(f"httpHostHeader: {HOST}", result["configuration"])
        self.assertIn("required: true", result["configuration"])

    @patch("remote_access.cloud_plan.inspect")
    def test_conflicts_block_cloudflare_plan(self, inspect):
        inspect.return_value = {"records": [{"type": "A", "name": HOST, "content": "192.0.2.1"}]}
        result = self.request(PUBLISHED)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["set"], {})
        self.assertFalse(result["configuration"])

    @patch("remote_access.cloud_plan.inspect", return_value={})
    def test_untrusted_fields_are_rejected_before_inventory(self, inspect):
        for key, value in (("hostname", "foo.example\nhttp"), ("hostname", "127.0.0.1"),
                           ("tunnel", "unsafe"), ("audience", "A" * 64), ("team", "a # b")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.request({**PUBLISHED, key: value})
        inspect.assert_not_called()

    def test_private_modes_pin_host_and_remove_cloudflare_settings(self):
        for mode, host in (("cloudflare-private", HOST), ("caddy", HOST), ("tailscale", "a.b.ts.net")):
            with self.subTest(mode=mode):
                result = self.request({"action": "plan", "mode": mode, "hostname": host})
                self.assertEqual(result["set"]["privateHost"], host)
                self.assertIn("cloudflareAccess", result["remove"])
                for header in ("Forwarded*", "X-Forwarded-*", "X-Real-IP*", "CF-*"):
                    self.assertIn(f"header_up -{header}", result["configuration"])

    def test_local_plan_and_rollback_preserve_authentication(self):
        self.station.cfg = {"privateAccess": True, "privateHost": HOST}
        result = self.request({"action": "plan", "mode": "local"})
        self.assertEqual(result["set"], {})
        self.assertEqual(result["rollback"]["set"], self.station.cfg)
        self.assertEqual(result["remove"], ["privateHost", "cloudflareAccess"])

    @patch("remote_access.http.client.HTTPSConnection")
    def test_verification_uses_configured_host_and_does_not_follow_redirects(self, connect):
        self.station.cfg = {"privateHost": HOST}
        with self.assertRaises(ValueError):
            self.request({"action": "verify", "hostname": "unexpected.example.net"})
        connect.assert_not_called()
        conn = connect.return_value
        conn.getresponse.return_value = Mock(
            status=302,
            **{"getheader.return_value": "https://example.cloudflareaccess.com/cdn-cgi/access/login"},
        )
        result = self.request({"action": "verify"})
        self.assertTrue(result["tls"])
        self.assertTrue(result["denied"])
        self.assertEqual(connect.call_args.args, (HOST, 443))
        conn.request.assert_called_once_with("GET", "/api/state", headers={"Accept": "application/json"})
        conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
