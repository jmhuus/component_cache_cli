import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from component_cache import cli, db


class TestListCompact(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_inventory.db"
        db.init_db(self.db_path)
        conn = db.get_connection(self.db_path)
        with conn:
            db.insert_component(
                conn,
                mpn="STM32F446RET6",
                supplier_pn="497-15376-ND",
                manufacturer="FTDI, Future Technology Devices International Ltd",
                description="ARM Cortex-M4 STM32F4 Microcontroller IC 32-Bit 180MHz 512KB (512K x 8) FLASH 64-LQFP (10x10)",
                type="IC",
                quantity=15,
                location="Drawer A-1",
            )
            db.insert_component(
                conn,
                mpn="AO3400A",
                supplier_pn="785-1000-1-ND",
                manufacturer="Alpha & Omega",
                description="Short desc",
                type="Transistor",
                quantity=100,
                location=None,
            )
        conn.close()

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_truncate_cell(self):
        self.assertEqual(cli._truncate_cell("hello", 10), "hello")
        self.assertEqual(cli._truncate_cell("hello world", 8), "hello...")
        self.assertEqual(cli._truncate_cell("hello", 3), "hel")
        self.assertEqual(cli._truncate_cell("hello", None), "hello")

    def test_cli_list_default_vs_compact(self):
        full_res = subprocess.run(
            [sys.executable, "-m", "component_cache.cli", "--db", str(self.db_path), "list"],
            capture_output=True,
            text=True,
            check=True,
        )
        compact_res = subprocess.run(
            [sys.executable, "-m", "component_cache.cli", "--db", str(self.db_path), "list", "--compact"],
            capture_output=True,
            text=True,
            check=True,
        )
        short_flag_res = subprocess.run(
            [sys.executable, "-m", "component_cache.cli", "--db", str(self.db_path), "list", "-c"],
            capture_output=True,
            text=True,
            check=True,
        )

        self.assertEqual(compact_res.stdout, short_flag_res.stdout)

        # Full output keeps entire description
        self.assertIn("64-LQFP (10x10)", full_res.stdout)

        # Compact output truncates long description and shrinks total line width dramatically
        self.assertNotIn("64-LQFP (10x10)", compact_res.stdout)
        self.assertIn("ARM Cortex-M4 STM32F4 M...", compact_res.stdout)
        self.assertIn("Short desc", compact_res.stdout)
        self.assertIn("Qty", compact_res.stdout)

        full_max_width = max(len(line) for line in full_res.stdout.splitlines())
        compact_max_width = max(len(line) for line in compact_res.stdout.splitlines())
        self.assertLess(compact_max_width, 120)
        self.assertLess(compact_max_width, full_max_width - 50)


if __name__ == "__main__":
    unittest.main()
