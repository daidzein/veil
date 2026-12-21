"""Unit tests for proportional currency and number scaling."""

import unittest

from veil.scaler import scale_numeric_cell, scale_text_currencies


class TestScaler(unittest.TestCase):
    def test_idr_roundtrip_and_format(self) -> None:
        text = "Harga satuan Rp 15.000 dan total IDR 1.250.000,50 untuk 200 kg pada 2026-12-21."
        factor = 1.6
        masked, count = scale_text_currencies(text, factor, inverse=False)
        self.assertEqual(count, 2)
        self.assertIn("Rp 24.000", masked)
        self.assertIn("IDR 2.000.000,80", masked)
        # Non-currency numbers stay untouched
        self.assertIn("200 kg", masked)
        self.assertIn("2026-12-21", masked)

        restored, rev_count = scale_text_currencies(masked, factor, inverse=True)
        self.assertEqual(rev_count, 2)
        self.assertEqual(restored, text)

    def test_usd_roundtrip_and_format(self) -> None:
        text = "Unit price is $12.50 and freight is USD 1,200.00 (5% tolerance)."
        factor = 2.0
        masked, count = scale_text_currencies(text, factor, inverse=False)
        self.assertEqual(count, 2)
        self.assertIn("$25.00", masked)
        self.assertIn("USD 2,400.00", masked)
        self.assertIn("5% tolerance", masked)

        restored, _ = scale_text_currencies(masked, factor, inverse=True)
        self.assertEqual(restored, text)

    def test_numeric_cell_scaling(self) -> None:
        factor = 1.5
        scaled_int = scale_numeric_cell(10000, factor, inverse=False)
        self.assertEqual(scaled_int, 15000)
        self.assertIsInstance(scaled_int, int)
        self.assertEqual(scale_numeric_cell(scaled_int, factor, inverse=True), 10000)

        scaled_float = scale_numeric_cell(12.5, factor, inverse=False)
        self.assertEqual(scaled_float, 18.75)
        self.assertEqual(scale_numeric_cell(scaled_float, factor, inverse=True), 12.5)


if __name__ == "__main__":
    unittest.main()
