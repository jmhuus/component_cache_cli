import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any

DEFAULT_DB_NAME = "inventory/inventory.db"

def get_default_db_path() -> Path:
    """Returns the default SQLite database path located in the project root."""
    return Path(__file__).resolve().parent.parent / DEFAULT_DB_NAME

def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Establishes a connection to the SQLite database and enables foreign keys."""
    if db_path is None:
        db_path = get_default_db_path()
    
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

def init_db(db_path: Optional[Path] = None) -> Path:
    """Initializes the SQLite database with tables and indices."""
    if db_path is None:
        db_path = get_default_db_path()
        
    conn = get_connection(db_path)
    try:
        with conn:
            # Create components table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS components (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mpn TEXT UNIQUE,
                    supplier_pn TEXT,
                    manufacturer TEXT,
                    description TEXT,
                    type TEXT,
                    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
                    location TEXT,
                    date_added TEXT NOT NULL,
                    date_updated TEXT NOT NULL
                );
            """)
            
            # Create index for fast supplier part number search
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_components_supplier_pn 
                ON components(supplier_pn);
            """)
            
            # Create inventory history/audit log table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS inventory_history (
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
            
            # Create index on component_id for fast history searches
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_history_component_id 
                ON inventory_history(component_id);
            """)
    finally:
        conn.close()
        
    return db_path

def get_component_by_id(conn: sqlite3.Connection, component_id: int) -> Optional[sqlite3.Row]:
    """Retrieves a component from the database by its numeric ID (index)."""
    cursor = conn.execute(
        "SELECT * FROM components WHERE id = ?;", (component_id,)
    )
    return cursor.fetchone()

def get_component_by_mpn(conn: sqlite3.Connection, mpn: str, case_insensitive: bool = False) -> Optional[sqlite3.Row]:
    """Retrieves a component from the database by its Manufacturer Part Number (MPN)."""
    if not mpn:
        return None
    if case_insensitive:
        cursor = conn.execute(
            "SELECT * FROM components WHERE LOWER(mpn) = LOWER(?);", (mpn.strip(),)
        )
    else:
        cursor = conn.execute(
            "SELECT * FROM components WHERE mpn = ?;", (mpn.strip(),)
        )
    return cursor.fetchone()

def get_component_by_supplier_pn(conn: sqlite3.Connection, supplier_pn: str, case_insensitive: bool = False) -> Optional[sqlite3.Row]:
    """Retrieves a component from the database by its Supplier Part Number."""
    if not supplier_pn:
        return None
    if case_insensitive:
        cursor = conn.execute(
            "SELECT * FROM components WHERE LOWER(supplier_pn) = LOWER(?);", (supplier_pn.strip(),)
        )
    else:
        cursor = conn.execute(
            "SELECT * FROM components WHERE supplier_pn = ?;", (supplier_pn.strip(),)
        )
    return cursor.fetchone()

def count_components(conn: sqlite3.Connection) -> int:
    """Returns the total number of components in the database."""
    cursor = conn.execute("SELECT COUNT(*) FROM components;")
    return int(cursor.fetchone()[0])

def search_components_partial(conn: sqlite3.Connection, term: str) -> List[sqlite3.Row]:
    """
    Searches components by partial (case-insensitive) match.
    Prioritizes MPN and Supplier PN matches; falls back to Description and Manufacturer.
    """
    cleaned = term.strip()
    if not cleaned:
        return []
    like_term = f"%{cleaned}%"

    cursor = conn.execute(
        """
        SELECT * FROM components
        WHERE mpn LIKE ? OR supplier_pn LIKE ?
        ORDER BY id ASC;
        """,
        (like_term, like_term),
    )
    rows = cursor.fetchall()
    if rows:
        return rows

    cursor = conn.execute(
        """
        SELECT * FROM components
        WHERE description LIKE ? OR manufacturer LIKE ?
        ORDER BY id ASC;
        """,
        (like_term, like_term),
    )
    return cursor.fetchall()

def insert_component(
    conn: sqlite3.Connection,
    mpn: Optional[str],
    supplier_pn: Optional[str],
    manufacturer: Optional[str],
    description: Optional[str],
    type: Optional[str],
    quantity: int,
    location: Optional[str]
) -> int:
    """Inserts a new component into the database and returns its row ID."""
    now = datetime.now().isoformat()
    cursor = conn.execute(
        """
        INSERT INTO components (
            mpn, supplier_pn, manufacturer, description, type, quantity, location, date_added, date_updated
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            mpn.strip() if mpn else None,
            supplier_pn.strip() if supplier_pn else None,
            manufacturer.strip() if manufacturer else None,
            description.strip() if description else None,
            type.strip() if type else None,
            quantity,
            location.strip() if location else None,
            now,
            now
        )
    )
    return cursor.lastrowid

def update_component(
    conn: sqlite3.Connection,
    component_id: int,
    fields: Dict[str, Any]
) -> None:
    """Updates specific fields of an existing component."""
    if not fields:
        return
        
    fields = fields.copy()
    fields["date_updated"] = datetime.now().isoformat()
    
    # Strip string fields
    for k, v in list(fields.items()):
        if isinstance(v, str):
            fields[k] = v.strip()
            
    set_clause = ", ".join([f"{k} = ?" for k in fields.keys()])
    params = list(fields.values()) + [component_id]
    
    conn.execute(
        f"UPDATE components SET {set_clause} WHERE id = ?;",
        params
    )

def add_history_entry(
    conn: sqlite3.Connection,
    component_id: Optional[int],
    action: str,
    quantity_change: int,
    previous_quantity: int,
    new_quantity: int,
    notes: Optional[str] = None
) -> int:
    """Adds an entry to the inventory history table."""
    now = datetime.now().isoformat()
    cursor = conn.execute(
        """
        INSERT INTO inventory_history (
            component_id, action, quantity_change, previous_quantity, new_quantity, timestamp, notes
        ) VALUES (?, ?, ?, ?, ?, ?, ?);
        """,
        (component_id, action, quantity_change, previous_quantity, new_quantity, now, notes)
    )
    return cursor.lastrowid

def get_history_by_component(conn: sqlite3.Connection, component_id: int) -> List[sqlite3.Row]:
    """Retrieves all history entries for a specific component."""
    cursor = conn.execute(
        "SELECT * FROM inventory_history WHERE component_id = ? ORDER BY timestamp DESC;",
        (component_id,)
    )
    return cursor.fetchall()

def list_components(
    conn: sqlite3.Connection,
    search_term: Optional[str] = None
) -> List[sqlite3.Row]:
    """Lists components, optionally filtering by a search term in MPN, Supplier PN, Manufacturer, or Description."""
    if search_term:
        term = f"%{search_term.strip()}%"
        cursor = conn.execute(
            """
            SELECT * FROM components 
            WHERE mpn LIKE ? 
               OR supplier_pn LIKE ? 
               OR manufacturer LIKE ? 
               OR description LIKE ? 
               OR location LIKE ?
            ORDER BY type ASC, location ASC, quantity ASC;
            """,
            (term, term, term, term, term)
        )
    else:
        cursor = conn.execute("SELECT * FROM components ORDER BY type ASC, location ASC, quantity ASC;")
    
    return cursor.fetchall()
