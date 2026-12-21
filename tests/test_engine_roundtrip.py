"""Unit tests for 4-pass MaskEngine and reversible unmasking."""

import os
import tempfile
import unittest
from pathlib import Path

from veil.config import add_entity
from veil.engine import MaskEngine
from veil.vault import Vault


class TestEngineRoundtrip(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("VEIL_HOME")
        os.environ["VEIL_HOME"] = self._tmp.name

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("VEIL_HOME", None)
        else:
            os.environ["VEIL_HOME"] = self._old_home
        self._tmp.cleanup()

    def test_longest_first_alias_and_regex_roundtrip(self) -> None:
        add_entity("COMPANY", "PT Alpha Ingredients", aliases=["Alpha Ingredients", "PAI"])
        add_entity("CLIENT", "PT Beta Nusantara", aliases=["Beta Nusantara"])

        vault = Vault.load("test_rt")
        vault.scale_factor = 1.5
        engine = MaskEngine(vault)

        raw = (
            "Order from PT Beta Nusantara (contact: qa@beta.co.id, +6281234567890) "
            "to PT Alpha Ingredients (PAI) for batch FQ102201, SKU-AB123 at Rp 20.000."
        )
        masked = engine.mask_text(raw)

        self.assertNotIn("Beta Nusantara", masked.text)
        self.assertNotIn("Alpha Ingredients", masked.text)
        self.assertNotIn("PAI", masked.text)
        self.assertNotIn("qa@beta.co.id", masked.text)
        self.assertNotIn("FQ102201", masked.text)
        self.assertNotIn("SKU-AB123", masked.text)
        self.assertIn("[CLIENT_01]", masked.text)
        self.assertIn("[COMPANY_01]", masked.text)
        self.assertIn("[BATCH_01]", masked.text)
        self.assertIn("[SKU_01]", masked.text)
        self.assertIn("Rp 30.000", masked.text)

        # Both "PT Alpha Ingredients" and "PAI" map to the exact same token
        self.assertEqual(masked.text.count("[COMPANY_01]"), 2)

        unmasked = engine.unmask_text(masked.text)
        self.assertIn("PT Beta Nusantara", unmasked.text)
        self.assertIn("PT Alpha Ingredients", unmasked.text)
        self.assertIn("qa@beta.co.id", unmasked.text)
        self.assertIn("FQ102201", unmasked.text)
        self.assertIn("Rp 20.000", unmasked.text)


if __name__ == "__main__":
    unittest.main()
