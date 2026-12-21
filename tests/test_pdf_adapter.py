"""Unit tests for PDF -> masked Markdown adapter."""

import os
import tempfile
import unittest
from pathlib import Path

from reportlab.pdfgen import canvas

from veil.adapters.pdf_adapter import mask_pdf_to_markdown
from veil.config import add_entity
from veil.engine import MaskEngine
from veil.vault import Vault


class TestPdfAdapter(unittest.TestCase):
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

    def test_pdf_to_masked_markdown_and_unmask(self) -> None:
        add_entity("SUPPLIER", "PT Sumber Aroma")

        pdf_path = self.root / "coa.pdf"
        md_path = self.root / "coa_masked.md"

        c = canvas.Canvas(str(pdf_path))
        c.drawString(72, 750, "Certificate of Analysis - PT Sumber Aroma")
        c.drawString(72, 725, "Batch: FQ102201 | Price: Rp 80.000 | QA: qa@sumberaroma.id")
        c.save()

        vault = Vault.load("pdf_test")
        vault.scale_factor = 1.5
        engine = MaskEngine(vault)

        mask_pdf_to_markdown(pdf_path, md_path, engine)
        masked_md = md_path.read_text(encoding="utf-8")

        self.assertIn("## Page 1", masked_md)
        self.assertNotIn("Sumber Aroma", masked_md)
        self.assertNotIn("FQ102201", masked_md)
        self.assertNotIn("qa@sumberaroma.id", masked_md)
        self.assertIn("[SUPPLIER_01]", masked_md)
        self.assertIn("[BATCH_01]", masked_md)
        self.assertIn("[EMAIL_01]", masked_md)
        self.assertIn("Rp 120.000", masked_md)

        restored = engine.unmask_text(masked_md)
        self.assertIn("PT Sumber Aroma", restored.text)
        self.assertIn("FQ102201", restored.text)
        self.assertIn("Rp 80.000", restored.text)


if __name__ == "__main__":
    unittest.main()
