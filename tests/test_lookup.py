import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from component_cache import db, lookup


class TestLookup(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_inventory.db"
        db.init_db(self.db_path)
        self.conn = db.get_connection(self.db_path)

        with self.conn:
            self.id_cap = db.insert_component(
                self.conn,
                mpn="CC0805KRX7R9BB153",
                supplier_pn="311-1143-1-ND",
                manufacturer="YAGEO",
                description="0.015 uF 50V Ceramic Capacitor 0805",
                type="Capacitor",
                quantity=100,
                location=None,
            )
            self.id_res = db.insert_component(
                self.conn,
                mpn="RC0402FR-0710KL",
                supplier_pn="311-10.0KLRCT-ND",
                manufacturer="YAGEO",
                description="10 kOhms 1% 0402 Resistor",
                type="Resistor",
                quantity=250,
                location="Bin A2",
            )
            self.id_numeric_mpn = db.insert_component(
                self.conn,
                mpn="5684",
                supplier_pn=None,
                manufacturer="Adafruit",
                description="Numeric MPN component",
                type="Module",
                quantity=5,
                location=None,
            )
            self.id_q_mpn = db.insert_component(
                self.conn,
                mpn="CRGCQ0402F470K",
                supplier_pn="A129659CT-ND",
                manufacturer="TE Connectivity",
                description="470 kOhms 1% 0402 Resistor",
                type="Resistor",
                quantity=50,
                location=None,
            )

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_lookup_separated_digikey_barcode(self):
        raw = (
            "[)>\x1e06\x1d"
            "P311-1143-1-ND\x1d"
            "1PCC0805KRX7R9BB153\x1d"
            "30P311-1143-1-ND\x1d"
            "Q100\x1e\x04"
        )
        comp, parsed, method = lookup.lookup_component(self.conn, raw)
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_cap)
        self.assertEqual(method, "mpn")
        self.assertEqual(parsed.get("mpn"), "CC0805KRX7R9BB153")

    def test_lookup_usb_escape_sequence_barcode(self):
        raw = (
            "[)>\x1b[20~06\x1b[19~"
            "P311-10.0KLRCT-ND\x1b[19~"
            "1PRC0402FR-0710KL\x1b[19~"
            "30P311-10.0KLRCT-ND\x1b[19~"
            "Q250\x1b[20~\x1b[A"
        )
        comp, _, method = lookup.lookup_component(self.conn, raw)
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_res)
        self.assertEqual(method, "mpn")

    def test_lookup_unseparated_barcode_with_k_and_q_in_mpn(self):
        # MPN containing 'K' (CC0805KRX7R9BB153)
        raw_cap = (
            "[)>06P311-1143-1-ND1PCC0805KRX7R9BB153"
            "30P311-1143-1-NDK1K9803481910K1224724679D23091TLOT123Q10011ZPICK"
        )
        comp, _, _ = lookup.lookup_component(self.conn, raw_cap)
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_cap)

        # MPN containing both 'Q' and 'K' (CRGCQ0402F470K)
        raw_q = (
            "[)>06PA129659CT-ND1PCRGCQ0402F470K"
            "30PA129659CT-NDK1K98034819Q5011ZPICK"
        )
        comp_q, _, _ = lookup.lookup_component(self.conn, raw_q)
        self.assertIsNotNone(comp_q)
        self.assertEqual(comp_q["id"], self.id_q_mpn)

    def test_lookup_no_false_positive_prefix_in_unseparated_barcode(self):
        # Unknown part '5684XYZ' must not match DB part '5684'
        raw_unknown = "[)>06P999-UNKNOWN-ND1P5684XYZ30P999-UNKNOWN-NDQ10"
        comp, _, method = lookup.lookup_component(self.conn, raw_unknown)
        self.assertIsNone(comp)
        self.assertEqual(method, "not_found")

    def test_lookup_direct_mpn_supplier_pn_and_id(self):
        # Case-insensitive direct MPN
        comp, _, method = lookup.lookup_component(self.conn, "cc0805krx7r9bb153")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_cap)
        self.assertEqual(method, "direct_mpn")

        # Direct Supplier PN (1D barcode)
        comp, _, method = lookup.lookup_component(self.conn, "311-10.0KLRCT-ND")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_res)
        self.assertEqual(method, "direct_supplier_pn")

        # Numeric MPN takes precedence over numeric ID
        comp, _, method = lookup.lookup_component(self.conn, "5684")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_numeric_mpn)
        self.assertEqual(method, "direct_mpn")

        # Numeric ID lookup with and without '#'
        comp, _, method = lookup.lookup_component(self.conn, f"#{self.id_res}")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_res)
        self.assertEqual(method, "id")

        comp, _, method = lookup.lookup_component(self.conn, str(self.id_cap))
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], self.id_cap)
        self.assertEqual(method, "id")

    def test_lookup_partial_mpn_supplier_pn_and_description(self):
        # Partial MPN matching a single component
        matches, _, method = lookup.lookup_components(self.conn, "KRX7R9BB153")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["id"], self.id_cap)
        self.assertEqual(method, "partial")

        # Partial Supplier PN matching a single component
        matches, _, method = lookup.lookup_components(self.conn, "10.0KLRCT")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["id"], self.id_res)
        self.assertEqual(method, "partial")

        # Partial PN matching multiple components ('0402' is in both RC0402... and CRGCQ0402...)
        matches, _, method = lookup.lookup_components(self.conn, "0402")
        self.assertEqual(len(matches), 2)
        self.assertEqual({m["id"] for m in matches}, {self.id_res, self.id_q_mpn})
        self.assertEqual(method, "partial")

        # Fallback to description/manufacturer when PN doesn't match
        matches, _, method = lookup.lookup_components(self.conn, "Adafruit")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["id"], self.id_numeric_mpn)
        self.assertEqual(method, "partial")

    def test_interactive_manual_search_slash_prompt(self):
        # Press '/' then enter partial query matching multiple, then '/' + single match
        scans = "/\n0402\n/\n10.0KLRCT\n\n"
        out = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(scans)), redirect_stdout(out):
            lookup.run_interactive_lookup(
                self.conn,
                self.db_path,
                clear_screen=False,
                show_banner=False,
                bell=False,
            )
        output = out.getvalue()
        self.assertIn("MULTIPLE MATCHES (2) for '0402'", output)
        self.assertIn(f"COMPONENT INDEX: #{self.id_res}", output)
        self.assertIn("Unique found:      1 / 4", output)

    def test_render_big_index(self):
        rendered_unicode = lookup.render_big_index(42, use_unicode=True)
        self.assertEqual(len(rendered_unicode.splitlines()), 5)
        self.assertIn("█", rendered_unicode)

        rendered_ascii = lookup.render_big_index(42, use_unicode=False)
        self.assertEqual(len(rendered_ascii.splitlines()), 5)
        self.assertNotIn("█", rendered_ascii)
        self.assertIn("#", rendered_ascii)

    def test_interactive_lookup_session(self):
        scans = (
            "[)>06P311-1143-1-ND1PCC0805KRX7R9BB15330P311-1143-1-NDQ100\n"
            "[)>06P311-1143-1-ND1PCC0805KRX7R9BB15330P311-1143-1-NDQ100\n"
            "[)>\x1e06\x1dP000-NOPE-ND\x1d1PUNKNOWN-PART\x1d30P000-NOPE-ND\x1dQ5\x1e\x04\n"
            "\n"
        )
        out = io.StringIO()
        with patch.object(sys, "stdin", io.StringIO(scans)), redirect_stdout(out):
            lookup.run_interactive_lookup(
                self.conn,
                self.db_path,
                clear_screen=False,
                show_banner=False,
                bell=False,
            )

        output = out.getvalue()
        self.assertIn(f"COMPONENT INDEX: #{self.id_cap}", output)
        self.assertIn("Already scanned earlier in this session.", output)
        self.assertIn("NOT FOUND IN COMPONENT CACHE", output)
        self.assertIn("Total scans:       3", output)
        self.assertIn("Unique found:      1 / 4", output)
        self.assertIn("Not found:         1", output)
        self.assertIn("UNKNOWN-PART", output)

    def test_cli_lookup_one_shot(self):
        res = subprocess.run(
            [
                sys.executable,
                "-m",
                "component_cache.cli",
                "--db",
                str(self.db_path),
                "lookup",
                "RC0402FR-0710KL",
                "--no-banner",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertIn(f"COMPONENT INDEX: #{self.id_res}", res.stdout)
        self.assertIn("Bin A2", res.stdout)

        res_missing = subprocess.run(
            [
                sys.executable,
                "-m",
                "component_cache.cli",
                "--db",
                str(self.db_path),
                "lookup",
                "DOES-NOT-EXIST-999",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res_missing.returncode, 1)
        self.assertIn("NOT FOUND IN COMPONENT CACHE", res_missing.stdout)


if __name__ == "__main__":
    unittest.main()
