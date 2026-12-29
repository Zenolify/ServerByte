from importlib.util import find_spec
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import remote_access


HOST = "monitor.example.net"
VERIFIED = {"tls": True, "reachable": True, "denied": True, "status": 401}


class RemoteMobileQrTests(unittest.TestCase):
    def setUp(self):
        self.station = SimpleNamespace(cfg={
            "privateHost": HOST, "privateAccess": True, "browserLogin": True,
        })

    def request(self, **fields):
        return remote_access.handle(self.station, 8000, {"action": "verify", **fields})

    @unittest.skipUnless(find_spec("qrcode"), "Optional QR encoder unavailable")
    def test_installer_encoder_produces_scannable_shape_with_quiet_zone(self):
        matrix = remote_access.mobile_qr(HOST)
        self.assertGreaterEqual(len(matrix), 29)
        self.assertTrue(all(len(row) == len(matrix) for row in matrix))
        self.assertTrue(any(any(row) for row in matrix))
        self.assertFalse(any(any(row) for row in matrix[:4] + matrix[-4:]))
        self.assertFalse(any(any(row[:4] + row[-4:]) for row in matrix))

    @patch("remote_access.verify", return_value=VERIFIED.copy())
    def test_encodes_only_the_configured_https_address(self, verify):
        qr_code = Mock()
        matrix = [[False, True], [True, False]]
        qr_code.return_value.get_matrix.return_value = matrix
        with patch.dict("sys.modules", {"qrcode": SimpleNamespace(QRCode=qr_code)}):
            result = self.request(url="https://other.example.net/?token=secret", token="secret")
        verify.assert_called_once_with(HOST)
        qr_code.assert_called_once_with(border=4)
        qr_code.return_value.add_data.assert_called_once_with(f"https://{HOST}")
        self.assertEqual(result["mobileQr"], matrix)
        self.assertNotIn("secret", str(result))

    @patch("remote_access.mobile_qr")
    @patch("remote_access.verify")
    def test_failed_checks_or_disabled_browser_login_do_not_generate_code(self, verify, qr):
        for key in ("tls", "reachable", "denied"):
            with self.subTest(key=key):
                verify.return_value = {**VERIFIED, key: False}
                self.assertNotIn("mobileQr", self.request())
        verify.return_value = VERIFIED.copy()
        self.station.cfg["browserLogin"] = False
        self.assertNotIn("mobileQr", self.request())
        qr.assert_not_called()

    @patch("remote_access.verify", return_value=VERIFIED.copy())
    def test_missing_optional_encoder_preserves_verification(self, verify):
        with patch.dict("sys.modules", {"qrcode": None}):
            result = self.request()
        self.assertEqual(result, {**VERIFIED, "mobileQrUnavailable": True})
        verify.assert_called_once_with(HOST)

    @patch("remote_access.mobile_qr")
    @patch("remote_access.verify")
    def test_unconfigured_host_is_rejected_before_verification(self, verify, qr):
        with self.assertRaises(ValueError):
            self.request(hostname="other.example.net")
        verify.assert_not_called()
        qr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
