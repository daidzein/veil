"""Regression tests: CLIENT / PRODUCT dictionary names must never leak in masked output.

Covers the reported bug (batch numbers masked, client/product names left in plain text)
across config loading, the text engine, Excel/CSV, Word and PDF adapters.
"""

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import openpyxl

try:
    from docx import Document
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn

    from veil.adapters.docx_adapter import mask_docx_file, unmask_docx_file

    HAVE_DOCX = True
except ImportError:  # pragma: no cover
    HAVE_DOCX = False

try:
    import pdfplumber  # noqa: F401
    import reportlab  # noqa: F401

    HAVE_PDF = True
except ImportError:  # pragma: no cover
    HAVE_PDF = False

from veil import config
from veil.adapters.excel_adapter import mask_csv_file, mask_xlsx_file
from veil.adapters.text_adapter import mask_text_file
from veil.config import add_entity, load_entities
from veil.engine import MaskEngine
from veil.vault import Vault


class _IsolatedHome(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("VEIL_HOME")
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        os.environ["VEIL_HOME"] = str(self.home)
        # Point the "shipped" repo config dir at an isolated folder too
        self.repo_cfg = self.root / "repo_config"
        self.repo_cfg.mkdir()
        self._patch = mock.patch.object(config, "_repo_config_dir", lambda: self.repo_cfg)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        if self._old_home is None:
            os.environ.pop("VEIL_HOME", None)
        else:
            os.environ["VEIL_HOME"] = self._old_home
        self._tmp.cleanup()

    def _engine(self, sid: str = "t") -> MaskEngine:
        vault = Vault.load(sid)
        vault.scale_factor = 2.0
        return MaskEngine(vault)

    def _write_home_entities(self, text: str) -> None:
        config.ensure_veil_dirs()
        (self.home / "config" / "entities.yaml").write_text(text, encoding="utf-8")


class TestEntityConfigLoading(_IsolatedHome):
    def test_repo_config_edited_after_bootstrap_is_still_applied(self) -> None:
        # Bootstrap copies an EMPTY template into ~/.veil/config (install step 7) ...
        (self.repo_cfg / "entities.yaml").write_text("entities:\n  CLIENT: []\n  PRODUCT: []\n", encoding="utf-8")
        config.ensure_veil_dirs()
        # ... then the user fills in the repo's config/entities.yaml ("Add your real ... names here").
        (self.repo_cfg / "entities.yaml").write_text(
            "entities:\n  CLIENT:\n    - PT Prima Rasa\n  PRODUCT:\n    - Vanilla Seasoning X\n", encoding="utf-8"
        )
        masked = self._engine().mask_text("PT Prima Rasa ordered Vanilla Seasoning X, batch FQ102201").text
        self.assertNotIn("Prima Rasa", masked)
        self.assertNotIn("Vanilla Seasoning", masked)
        self.assertIn("[CLIENT_01]", masked)
        self.assertIn("[PRODUCT_01]", masked)
        self.assertIn("[BATCH_01]", masked)

    def test_common_yaml_shapes_are_understood(self) -> None:
        self._write_home_entities(
            "entities:\n"
            "  clients:\n"                      # lowercase plural category
            "    - name: PT Prima Rasa\n"       # 'name' instead of 'canonical'
            "      aliases: Prima Rasa\n"       # aliases given as a plain string
            "  CLIENT: PT Beta Nusantara\n"      # single string instead of a list
            "  PRODUCT:\n"
            "    Vanilla Seasoning X: [VSX]\n"   # mapping canonical -> aliases
            "    Paprika Oleoresin:\n"
            "SUPPLIER:\n"                        # category at the YAML root (no 'entities:' key)
            "  - CV Rempah Jaya\n"
        )
        ents = load_entities()
        self.assertEqual({e["canonical"] for e in ents["CLIENT"]}, {"PT Prima Rasa", "PT Beta Nusantara"})
        self.assertEqual({e["canonical"] for e in ents["PRODUCT"]}, {"Vanilla Seasoning X", "Paprika Oleoresin"})
        self.assertEqual([e["canonical"] for e in ents["SUPPLIER"]], ["CV Rempah Jaya"])
        # A bare string category must not be exploded into single characters
        self.assertFalse(any(len(e["canonical"]) == 1 for es in ents.values() for e in es))

        masked = self._engine().mask_text(
            "Prima Rasa and PT Beta Nusantara bought VSX and Paprika Oleoresin from CV Rempah Jaya."
        ).text
        for leaked in ("Prima Rasa", "Beta Nusantara", "VSX", "Paprika", "Rempah"):
            self.assertNotIn(leaked, masked)
        self.assertIn("[CLIENT_01]", masked)
        self.assertIn("[PRODUCT_01]", masked)


class TestEngineWhitespace(_IsolatedHome):
    def test_names_with_irregular_whitespace_are_masked(self) -> None:
        add_entity("CLIENT", "PT Prima Rasa")
        add_entity("PRODUCT", "Vanilla Seasoning X")
        engine = self._engine()
        raw = "To: PT  Prima\nRasa / PT\u00a0Prima Rasa — product Vanilla\tSeasoning   X (batch FQ102201)"
        masked = engine.mask_text(raw).text
        self.assertNotIn("Prima", masked)
        self.assertNotIn("Vanilla", masked)
        self.assertEqual(masked.count("[CLIENT_01]"), 2)
        self.assertIn("[PRODUCT_01]", masked)
        self.assertIn("[BATCH_01]", masked)

    def test_text_file(self) -> None:
        add_entity("CLIENT", "PT Prima Rasa", aliases=["Prima"])
        add_entity("PRODUCT", "Vanilla Seasoning X")
        src = self.root / "a.txt"
        out = self.root / "a_masked.txt"
        src.write_text("prima rasa? PT PRIMA RASA ordered vanilla seasoning x; Prima confirmed.", encoding="utf-8")
        mask_text_file(src, out, self._engine())
        masked = out.read_text(encoding="utf-8")
        self.assertNotIn("prima", masked.casefold())
        self.assertNotIn("vanilla", masked.casefold())


class TestExcelEntityMasking(_IsolatedHome):
    def test_names_in_free_text_cells_and_other_sheets_are_masked(self) -> None:
        src = self.root / "orders.xlsx"
        out = self.root / "orders_masked.xlsx"
        wb = openpyxl.Workbook()
        notes = wb.active
        notes.title = "Notes"
        notes.append(["Remarks"])
        notes.append(["Call PT Prima Rasa about Vanilla Seasoning X"])  # processed BEFORE the Orders sheet
        ws = wb.create_sheet("Orders")
        ws.append(["Remarks", "Customer", "Product", "Batch"])
        ws.append(["Urgent for PT Prima Rasa", "PT Prima Rasa", "Vanilla Seasoning X", "FQ102201"])
        wb.save(src)

        mask_xlsx_file(src, out, self._engine())
        wb_m = openpyxl.load_workbook(out)
        all_text = " ".join(
            str(c.value) for s in wb_m.worksheets for row in s.iter_rows() for c in row if c.value is not None
        )
        self.assertNotIn("Prima Rasa", all_text)
        self.assertNotIn("Vanilla Seasoning", all_text)
        self.assertEqual(wb_m["Notes"]["A2"].value, "Call [CLIENT_01] about [PRODUCT_01]")
        self.assertEqual(wb_m["Orders"]["D2"].value, "[BATCH_01]")

    def test_title_rows_above_header_are_detected(self) -> None:
        src = self.root / "report.xlsx"
        out = self.root / "report_masked.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Monthly Sales Report"])
        ws.append([])
        ws.append(["Customer", "Product", "Batch"])
        ws.append(["PT Prima Rasa", "Vanilla Seasoning X", "FQ102201"])
        wb.save(src)

        mask_xlsx_file(src, out, self._engine())
        ws_m = openpyxl.load_workbook(out).active
        self.assertEqual(ws_m["A3"].value, "Customer")
        self.assertEqual(ws_m["A4"].value, "[CLIENT_01]")
        self.assertEqual(ws_m["B4"].value, "[PRODUCT_01]")
        self.assertEqual(ws_m["C4"].value, "[BATCH_01]")

    def test_dictionary_alias_in_entity_column_uses_canonical_token(self) -> None:
        add_entity("CLIENT", "PT Prima Rasa", aliases=["Prima Rasa"])
        src = self.root / "o.xlsx"
        out = self.root / "o_masked.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["Buyer", "Remarks"])
        ws.append(["Prima Rasa", "PT Prima Rasa confirmed"])
        wb.save(src)
        mask_xlsx_file(src, out, self._engine())
        ws_m = openpyxl.load_workbook(out).active
        self.assertEqual(ws_m["A2"].value, "[CLIENT_01]")
        self.assertEqual(ws_m["B2"].value, "[CLIENT_01] confirmed")

    def test_csv_free_text_before_entity_column(self) -> None:
        src = self.root / "s.csv"
        out = self.root / "s_masked.csv"
        with src.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Note", "Client", "Product"])
            w.writerow(["re: Paprika Oleoresin for CV Rempah Jaya", "CV Rempah Jaya", "Paprika Oleoresin"])
        mask_csv_file(src, out, self._engine())
        text = out.read_text(encoding="utf-8")
        self.assertNotIn("Rempah", text)
        self.assertNotIn("Paprika", text)


@unittest.skipUnless(HAVE_DOCX, "python-docx not installed")
class TestDocxEntityMasking(_IsolatedHome):
    def _add_hyperlink(self, doc, paragraph, url: str, text: str) -> None:
        r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
        paragraph._p.append(
            parse_xml(f'<w:hyperlink {nsdecls("w", "r")} r:id="{r_id}"><w:r><w:t>{text}</w:t></w:r></w:hyperlink>')
        )

    def test_hyperlinks_content_controls_first_page_header_and_textboxes(self) -> None:
        add_entity("CLIENT", "PT Prima Rasa")
        add_entity("PRODUCT", "Vanilla Seasoning X")
        src = self.root / "q.docx"
        out = self.root / "q_masked.docx"
        back = self.root / "q_restored.docx"

        doc = Document()
        sec = doc.sections[0]
        sec.different_first_page_header_footer = True
        sec.first_page_header.paragraphs[0].text = "Prepared for PT Prima Rasa"
        sec.header.paragraphs[0].text = "PT Prima Rasa - confidential"

        p = doc.add_paragraph("Customer: ")
        self._add_hyperlink(doc, p, "https://example.com", "PT Prima Rasa")
        p.add_run(" batch FQ102201")

        # Block-level content control (w:sdt) - invisible to doc.paragraphs
        doc.element.body.insert(
            len(doc.element.body) - 1,
            parse_xml(
                f'<w:sdt {nsdecls("w")}><w:sdtPr/><w:sdtContent>'
                "<w:p><w:r><w:t>Product: Vanilla Seasoning X</w:t></w:r></w:p>"
                "</w:sdtContent></w:sdt>"
            ),
        )
        # Inline content control inside a paragraph
        p2 = doc.add_paragraph("Ship to ")
        p2._p.append(
            parse_xml(
                f'<w:sdt {nsdecls("w")}><w:sdtPr/><w:sdtContent>'
                "<w:r><w:t>PT Prima Rasa</w:t></w:r></w:sdtContent></w:sdt>"
            )
        )
        # Text box (VML) anchored in a run of a paragraph that also contains text
        p3 = doc.add_paragraph("Label: ")
        p3._p.append(
            parse_xml(
                f'<w:r {nsdecls("w")} xmlns:v="urn:schemas-microsoft-com:vml"><w:pict><v:shape><v:textbox><w:txbxContent>'
                "<w:p><w:r><w:t>Vanilla Seasoning X by PT Prima Rasa</w:t></w:r></w:p>"
                "</w:txbxContent></v:textbox></v:shape></w:pict></w:r>"
            )
        )
        p3.add_run(" end")
        doc.save(str(src))

        engine = self._engine()
        mask_docx_file(src, out, engine)

        import zipfile

        with zipfile.ZipFile(out) as z:
            xml = " ".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml"))
        self.assertNotIn("Prima Rasa", xml)
        self.assertNotIn("Vanilla Seasoning", xml)
        self.assertIn("[CLIENT_01]", xml)
        self.assertIn("[PRODUCT_01]", xml)
        self.assertIn("[BATCH_01]", xml)

        m = Document(str(out))
        # Hyperlink element must survive with the token inside it (not duplicated outside)
        p_m = m.paragraphs[0]
        self.assertEqual(len(p_m._p.findall(qn("w:hyperlink"))), 1)
        self.assertEqual(p_m._p.xpath("string(.//w:hyperlink)"), "[CLIENT_01]")
        self.assertEqual(p_m._p.xpath("string(.)").count("[CLIENT_01]"), 1)
        # Text box drawing must be preserved
        self.assertEqual(len(m.element.body.findall(".//" + qn("w:txbxContent"))), 1)

        unmask_docx_file(out, back, engine)
        with zipfile.ZipFile(back) as z:
            xml_b = " ".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith(".xml"))
        self.assertIn("PT Prima Rasa", xml_b)
        self.assertIn("Vanilla Seasoning X", xml_b)
        self.assertNotIn("[CLIENT_01]", xml_b)

    def test_inline_image_in_masked_paragraph_is_preserved(self) -> None:
        add_entity("CLIENT", "PT Prima Rasa")
        src = self.root / "img.docx"
        out = self.root / "img_masked.docx"
        doc = Document()
        p = doc.add_paragraph()
        p.add_run("Logo of ")
        p.add_run("PT Prima Rasa")
        r = p.add_run()
        r._r.append(parse_xml(f'<w:drawing {nsdecls("w")}/>'))
        p.add_run(" here")
        doc.save(str(src))

        mask_docx_file(src, out, self._engine())
        m = Document(str(out))
        self.assertEqual(len(m.paragraphs[0]._p.findall(".//" + qn("w:drawing"))), 1)
        self.assertNotIn("Prima", m.paragraphs[0].text)
        self.assertIn("[CLIENT_01]", m.paragraphs[0].text)


@unittest.skipUnless(HAVE_PDF, "pdfplumber/reportlab not installed")
class TestPdfEntityMasking(_IsolatedHome):
    def test_name_wrapped_across_lines(self) -> None:
        from reportlab.pdfgen import canvas

        from veil.adapters.pdf_adapter import mask_pdf_to_markdown

        add_entity("CLIENT", "PT Prima Rasa Nusantara")
        pdf = self.root / "c.pdf"
        md = self.root / "c.md"
        c = canvas.Canvas(str(pdf))
        c.drawString(72, 750, "Certificate issued to PT Prima")
        c.drawString(72, 735, "Rasa Nusantara, batch FQ102201")
        c.save()
        mask_pdf_to_markdown(pdf, md, self._engine())
        text = md.read_text(encoding="utf-8")
        self.assertNotIn("Rasa Nusantara", text)
        self.assertIn("[CLIENT_01]", text)
        self.assertIn("[BATCH_01]", text)


if __name__ == "__main__":
    unittest.main()
