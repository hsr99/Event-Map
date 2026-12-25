import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock

import zxingcpp
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend import qr  # noqa: E402


def poster(*texts):
    """A white image carrying one QR code per text."""
    canvas = Image.new("RGB", (400 * max(1, len(texts)), 400), "white")
    for i, text in enumerate(texts):
        code = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
        img = Image.fromarray(code.to_image(scale=6)) if hasattr(code, "to_image") else None
        canvas.paste(img.convert("RGB"), (400 * i + 50, 50))
    out = BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


def loads(url):
    return True, url


class TestQr(unittest.TestCase):
    def test_web_link_becomes_booking_link(self):
        found = qr.read_poster_qr(poster("https://forms.gle/abc"), opener=loads)
        self.assertEqual(found["booking_link"], "https://forms.gle/abc")
        self.assertEqual(found["flags"], [])

    def test_payment_code_and_dead_link_are_flagged(self):
        found = qr.read_poster_qr(poster("upi://pay?pa=x@bank"), opener=loads)
        self.assertIsNone(found["booking_link"])
        self.assertIn("QR is a payment code", found["flags"])
        found = qr.read_poster_qr(poster("https://example.com/x"), opener=lambda u: (False, u))
        self.assertIsNone(found["booking_link"])
        self.assertIn("QR link didn't load", found["flags"])

    def test_two_different_links_are_not_guessed(self):
        found = qr.read_poster_qr(poster("https://a.example/1", "https://b.example/2"), opener=loads)
        self.assertIsNone(found["booking_link"])
        self.assertIn("QR codes point to different links", found["flags"])

    def test_maps_code_gives_the_pin(self):
        found = qr.read_poster_qr(poster("https://maps.google.com/?q=12.9166,80.2497"), opener=loads)
        self.assertEqual(found["pin"], (12.9166, 80.2497))
        self.assertIsNone(found["booking_link"])

    def test_no_code(self):
        self.assertEqual(qr.decode_qr(poster()), [])

    def test_private_addresses_are_never_opened(self):
        for url in ("http://127.0.0.1/", "http://192.168.1.1/", "http://169.254.169.254/", "file:///etc/passwd"):
            self.assertFalse(qr._is_public(url), url)
        with mock.patch.object(qr.httpx.Client, "stream") as stream:
            self.assertFalse(qr.open_link("http://127.0.0.1/")[0])
        stream.assert_not_called()


if __name__ == "__main__":
    unittest.main()
