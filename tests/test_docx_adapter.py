"""Unit tests for Word (.docx) adapter including split runs, tables, and headers."""

import os
import tempfile
import unittest
from pathlib import Path

from docx import Document

from veil.adapters.docx_adapter import mask_docx_file, unmask_docx_file
from veil.config import add_entity
from veil.engine import MaskEngine
from veil.vault import Vault


class TestDocxAdapter(unittest.TestCase):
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

    def test_docx_split_runs_table_and_header_roundtrip(self) -> None:
        add_entity("SUPPLIER", "PT Mega Supplier")

        src = self.root / "quote.docx"
        masked_path = self.root / "quote_masked.docx"
        restored_path = self.root / "quote_restored.docx"

        doc = Document()
        doc.sections[0].header.paragraphs[0].text = "Confidential: PT Mega Supplier"
        # Intentionally split entity name across multiple XML runs
        p = doc.add_paragraph()
        p.add_run("Quotation from PT ")
        p.add_run("Mega Supplier ")
        p.add_run("at USD 50.00 per kg.")

        table = doc.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "PT Mega Supplier"
        table.cell(0, 1).text = "Batch FQ109988"
        doc.save(str(src))

        vault = Vault.load("docx_test")
        vault.scale_factor = 2.0
        engine = MaskEngine(vault)

        mask_docx_file(src, masked_path, engine)
        m_doc = Document(str(masked_path))
        self.assertIn("[SUPPLIER_01]", m_doc.sections[0].header.paragraphs[0].text)
        self.assertNotIn("Mega Supplier", m_doc.paragraphs[0].text)
        self.assertIn("[SUPPLIER_01]", m_doc.paragraphs[0].text)
        self.assertIn("USD 100.00", m_doc.paragraphs[0].text)
        self.assertEqual(m_doc.tables[0].cell(0, 0).text, "[SUPPLIER_01]")
        self.assertIn("[BATCH_01]", m_doc.tables[0].cell(0, 1).text)

        unmask_docx_file(masked_path, restored_path, engine)
        r_doc = Document(str(restored_path))
        self.assertIn("PT Mega Supplier", r_doc.paragraphs[0].text)
        self.assertIn("USD 50.00", r_doc.paragraphs[0].text)
        self.assertEqual(r_doc.tables[0].cell(0, 0).text, "PT Mega Supplier")
        self.assertIn("FQ109988", r_doc.tables[0].cell(0, 1).text)


if __name__ == "__main__":
    unittest.main()
