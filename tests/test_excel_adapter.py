"""Unit tests for Excel (.xlsx) and CSV adapters with formula preservation."""

import csv
import os
import tempfile
import unittest
from pathlib import Path

import openpyxl

from veil.adapters.excel_adapter import mask_csv_file, mask_xlsx_file, unmask_csv_file, unmask_xlsx_file
from veil.engine import MaskEngine
from veil.vault import Vault


class TestExcelAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("VEIL_HOME")
        os.environ["VEIL_HOME"] = self._tmp.name
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("VEIL_HOME", None)
        else:
            os.environ["VEIL_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_xlsx_masks_entities_scales_prices_and_preserves_formulas(self) -> None:
        src = self.root / "orders.xlsx"
        masked_path = self.root / "orders_masked.xlsx"
        restored_path = self.root / "orders_restored.xlsx"

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Customer", "Product", "Batch", "Qty", "Unit Price", "Total"])
        ws.append(["PT Prima Rasa", "Vanilla Seasoning X", "FQ102201", 10, 50000, "=D2*E2"])
        wb.save(src)

        vault = Vault.load("xlsx_test")
        vault.scale_factor = 2.0
        engine = MaskEngine(vault)

        mask_xlsx_file(src, masked_path, engine)
        wb_m = openpyxl.load_workbook(masked_path, data_only=False)
        ws_m = wb_m.active

        self.assertEqual(ws_m["A2"].value, "[CLIENT_01]")
        self.assertEqual(ws_m["B2"].value, "[PRODUCT_01]")
        self.assertEqual(ws_m["C2"].value, "[BATCH_01]")
        self.assertEqual(ws_m["D2"].value, 10)  # Qty untouched
        self.assertEqual(ws_m["E2"].value, 100000)  # Price scaled by 2.0
        self.assertEqual(ws_m["F2"].value, "=D2*E2")  # Formula preserved verbatim!

        # Verify cross-file entity propagation into vault
        note_masked = engine.mask_text("Shipped to PT Prima Rasa today.")
        self.assertIn("[CLIENT_01]", note_masked.text)

        unmask_xlsx_file(masked_path, restored_path, engine)
        wb_r = openpyxl.load_workbook(restored_path, data_only=False)
        ws_r = wb_r.active
        self.assertEqual(ws_r["A2"].value, "PT Prima Rasa")
        self.assertEqual(ws_r["B2"].value, "Vanilla Seasoning X")
        self.assertEqual(ws_r["E2"].value, 50000)
        self.assertEqual(ws_r["F2"].value, "=D2*E2")

    def test_csv_roundtrip(self) -> None:
        src = self.root / "stock.csv"
        masked_path = self.root / "stock_masked.csv"
        restored_path = self.root / "stock_restored.csv"

        with src.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["Supplier", "Nama Barang", "Qty", "Harga Satuan"])
            writer.writerow(["CV Rempah Jaya", "Paprika Oleoresin", "25", "120000"])

        vault = Vault.load("csv_test")
        vault.scale_factor = 1.5
        engine = MaskEngine(vault)

        mask_csv_file(src, masked_path, engine)
        with masked_path.open("r", encoding="utf-8", newline="") as f:
            rows_m = list(csv.reader(f))
        self.assertEqual(rows_m[1], ["[SUPPLIER_01]", "[PRODUCT_01]", "25", "180000"])

        unmask_csv_file(masked_path, restored_path, engine)
        with restored_path.open("r", encoding="utf-8", newline="") as f:
            rows_r = list(csv.reader(f))
        self.assertEqual(rows_r[1], ["CV Rempah Jaya", "Paprika Oleoresin", "25", "120000"])


if __name__ == "__main__":
    unittest.main()
