import unittest
import sqlite3
from pathlib import Path
from component_cache import db, scanner, diff_engine

class TestScannerAndParser(unittest.TestCase):
    def test_digikey_barcode_parsing(self):
        # Construct standard DigiKey barcode message
        # Header: [)>\x1e06\x1d
        # Fields: 1P (MPN), Q (Quantity), 30P (DigiKey PN), 1V (Mfg)
        # Trailer: \x1e\x04
        raw_barcode = (
            "[)>" + "\x1e" + "06" + "\x1d" +
            "1PGRM188R61A106KE15D" + "\x1d" +
            "Q100" + "\x1d" +
            "30P490-6407-1-ND" + "\x1d" +
            "1VMurata Electronics" + "\x1e" + "\x04"
        )
        
        parsed = scanner.parse_barcode_text(raw_barcode)
        
        self.assertEqual(parsed.get("mpn"), "GRM188R61A106KE15D")
        self.assertEqual(parsed.get("quantity"), 100)
        self.assertEqual(parsed.get("supplier_pn"), "490-6407-1-ND")
        self.assertEqual(parsed.get("manufacturer"), "Murata Electronics")

    def test_mouser_barcode_parsing(self):
        # Construct standard Mouser barcode message
        # Header: [)>\x1e06\x1d
        # Fields: 1P (MPN), Q (Qty), 14P (Mouser customer PN), 1V (Mfg)
        raw_barcode = (
            "[)>" + "\x1e" + "06" + "\x1d" +
            "1PNE555DR" + "\x1d" +
            "Q50" + "\x1d" +
            "14P123-456" + "\x1d" +
            "1VTexas Instruments" + "\x1e" + "\x04"
        )
        
        parsed = scanner.parse_barcode_text(raw_barcode)
        
        self.assertEqual(parsed.get("mpn"), "NE555DR")
        self.assertEqual(parsed.get("quantity"), 50)
        self.assertEqual(parsed.get("customer_pn"), "123-456")
        self.assertEqual(parsed.get("manufacturer"), "Texas Instruments")

    def test_unseparated_barcode_parsing(self):
        # Construct unseparated DigiKey barcode message from the user
        raw_barcode = (
            "[)>06P490-13368-1-ND1PGRM2165C2A182JA01D30P490-13368-1-NDK1K9803481910K1224724679D23091TIA3304EL711K14LJPQ10011ZPICK12Z597342013Z99999920Z0000000000000000000000000000000000000000000000000000000000000000000000000000000"
        )
        
        parsed = scanner.parse_barcode_text(raw_barcode)
        
        self.assertEqual(parsed.get("customer_pn"), "490-13368-1-ND")
        self.assertEqual(parsed.get("mpn"), "GRM2165C2A182JA01D")
        self.assertEqual(parsed.get("supplier_pn"), "490-13368-1-ND")
        self.assertEqual(parsed.get("sales_order_number"), "98034819")
        self.assertEqual(parsed.get("invoice_number"), "122472467")
        self.assertEqual(parsed.get("date_code"), "2309")
        self.assertEqual(parsed.get("lot_code"), "IA3304EL7")
        self.assertEqual(parsed.get("packing_list_number"), "1")
        self.assertEqual(parsed.get("country_of_origin"), "JP")
        self.assertEqual(parsed.get("quantity"), 100)
        self.assertEqual(parsed.get("pick_number"), "PICK")

    def test_consolidation(self):
        scanned_items = [
            {"mpn": "PART-A", "quantity": 10, "manufacturer": "MFR-A"},
            {"mpn": "PART-A", "quantity": 15, "description": "DESC-A"},
            {"supplier_pn": "SPN-B", "quantity": 5},
            {"mpn": "PART-C", "supplier_pn": "SPN-C", "quantity": 100}
        ]
        
        consolidated = diff_engine.consolidate_scanned_items(scanned_items)
        
        self.assertEqual(len(consolidated), 3)
        
        # Test PART-A consolidation
        part_a = next(item for item in consolidated if item["mpn"] == "PART-A")
        self.assertEqual(part_a["quantity"], 25)
        self.assertEqual(part_a["manufacturer"], "MFR-A")
        self.assertEqual(part_a["description"], "DESC-A")

class TestDatabaseAndDiffEngine(unittest.TestCase):
    def setUp(self):
        # Create an in-memory SQLite database for testing
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")
        
        # Initialize tables manually in the in-memory db
        with self.conn:
            self.conn.execute("""
                CREATE TABLE components (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mpn TEXT UNIQUE,
                    supplier_pn TEXT,
                    manufacturer TEXT,
                    description TEXT,
                    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
                    location TEXT,
                    date_added TEXT NOT NULL,
                    date_updated TEXT NOT NULL
                );
            """)
            self.conn.execute("""
                CREATE INDEX idx_components_supplier_pn ON components(supplier_pn);
            """)
            self.conn.execute("""
                CREATE TABLE inventory_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    component_id INTEGER,
                    action TEXT NOT NULL,
                    quantity_change INTEGER NOT NULL,
                    previous_quantity INTEGER NOT NULL,
                    new_quantity INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    notes TEXT,
                    FOREIGN KEY (component_id) REFERENCES components(id) ON DELETE CASCADE
                );
            """)

    def tearDown(self):
        self.conn.close()

    def test_database_insert_and_retrieve(self):
        comp_id = db.insert_component(
            self.conn,
            mpn="MPN123",
            supplier_pn="SPN123",
            manufacturer="Test Mfr",
            description="Test Desc",
            quantity=10,
            location="Bin 1"
        )
        
        comp = db.get_component_by_mpn(self.conn, "MPN123")
        self.assertIsNotNone(comp)
        self.assertEqual(comp["id"], comp_id)
        self.assertEqual(comp["quantity"], 10)
        self.assertEqual(comp["location"], "Bin 1")
        
        comp_by_spn = db.get_component_by_supplier_pn(self.conn, "SPN123")
        self.assertEqual(comp_by_spn["mpn"], "MPN123")

    def test_apply_diff_increment(self):
        # 1. Add new via increment diff
        diff_data = [
            {
                "action": "increment",
                "mpn": "PART-A",
                "supplier_pn": "SPN-A",
                "manufacturer": "Mfr A",
                "description": "Desc A",
                "quantity": 10,
                "location": "Drawer 1"
            }
        ]
        
        updated, added = diff_engine.apply_diff(self.conn, diff_data)
        self.assertEqual(added, 1)
        self.assertEqual(updated, 0)
        
        comp = db.get_component_by_mpn(self.conn, "PART-A")
        self.assertEqual(comp["quantity"], 10)
        
        # 2. Increment existing
        diff_data_inc = [
            {
                "action": "increment",
                "mpn": "PART-A",
                "quantity": 5,
                "location": "Drawer 2" # updates location
            }
        ]
        updated, added = diff_engine.apply_diff(self.conn, diff_data_inc)
        self.assertEqual(added, 0)
        self.assertEqual(updated, 1)
        
        comp = db.get_component_by_mpn(self.conn, "PART-A")
        self.assertEqual(comp["quantity"], 15)
        self.assertEqual(comp["location"], "Drawer 2")

    def test_apply_diff_decrement_and_delete(self):
        # Setup initial item
        db.insert_component(
            self.conn, "PART-B", "SPN-B", "Mfr B", "Desc B", 20, "Drawer B"
        )
        comp = db.get_component_by_mpn(self.conn, "PART-B")
        comp_id = comp["id"]
        
        # Decrement
        diff_dec = [{"action": "decrement", "mpn": "PART-B", "quantity": 8}]
        updated, added = diff_engine.apply_diff(self.conn, diff_dec)
        self.assertEqual(updated, 1)
        
        comp = db.get_component_by_mpn(self.conn, "PART-B")
        self.assertEqual(comp["quantity"], 12)
        
        # Delete
        diff_del = [{"action": "delete", "mpn": "PART-B"}]
        updated, added = diff_engine.apply_diff(self.conn, diff_del)
        self.assertEqual(updated, 1)
        
        comp = db.get_component_by_mpn(self.conn, "PART-B")
        self.assertIsNone(comp)

if __name__ == "__main__":
    unittest.main()
