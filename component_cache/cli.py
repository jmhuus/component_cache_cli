import argparse
import json
import csv
import sys
from pathlib import Path
from typing import Dict, List, Optional
import sqlite3

from component_cache import db, scanner, diff_engine, lookup

COMPACT_MAX_WIDTHS: Dict[str, int] = {
    "mpn": 20,
    "supplier_pn": 18,
    "manufacturer": 16,
    "description": 26,
    "location": 12,
}

def _truncate_cell(value: str, max_width: Optional[int]) -> str:
    """Truncates a table cell with '...' if it exceeds max_width."""
    if max_width is None or len(value) <= max_width:
        return value
    if max_width <= 3:
        return value[:max_width]
    return value[:max_width - 3] + "..."

def print_table(
    rows: List[sqlite3.Row],
    headers: List[str],
    keys: List[str],
    max_widths: Optional[Dict[str, int]] = None,
) -> None:
    """Helper to print a cleanly aligned text table to stdout."""
    if not rows:
        print("No components found.")
        return

    max_widths = max_widths or {}

    # Initialize column widths with header lengths
    widths = {key: len(header) for key, header in zip(keys, headers)}
    
    # Prepare cell values (applying optional truncation) and compute widths
    formatted_rows = []
    for row in rows:
        formatted_row = {}
        for key in keys:
            raw_val = str(row[key] if row[key] is not None else "")
            val = _truncate_cell(raw_val, max_widths.get(key))
            formatted_row[key] = val
            widths[key] = max(widths[key], len(val))
        formatted_rows.append(formatted_row)
            
    # Format and print header
    header_str = " | ".join(f"{headers[i]:<{widths[key]}}" for i, key in enumerate(keys))
    print(header_str)
    print("-+-".join("-" * widths[key] for key in keys))
    
    # Print rows
    for formatted_row in formatted_rows:
        row_str = " | ".join(f"{formatted_row[key]:<{widths[key]}}" for key in keys)
        print(row_str)

def get_db_path(args: argparse.Namespace) -> Path:
    """Determines DB path from CLI argument or falls back to default."""
    if args.db:
        return Path(args.db).resolve()
    return db.get_default_db_path()

def handle_status(args: argparse.Namespace) -> None:
    db_path = get_db_path(args)
    if db_path.exists():
        print(f"Database exists at: {db_path}")
        try:
            conn = db.get_connection(db_path)
            cursor = conn.execute("SELECT COUNT(*) FROM components;")
            count = cursor.fetchone()[0]
            print(f"Status: OK (Found {count} component(s) in the database)")
            conn.close()
        except Exception as e:
            print(f"Status: Database file exists but could not be read. ({e})")
    else:
        print(f"Database does NOT exist at: {db_path}")
        print("Run 'init' to create it.")
        sys.exit(1)

def handle_init(args: argparse.Namespace) -> None:
    db_path = get_db_path(args)
    db.init_db(db_path)
    print(f"Initialized SQLite database at: {db_path}")

def handle_scan(args: argparse.Namespace) -> None:
    if not args.raw and not args.images:
        print("Error: Must specify either raw barcode text (--raw) or one or more image files.", file=sys.stderr)
        sys.exit(1)
        
    scanned_items = []
    
    if args.raw:
        print("Parsing raw barcode text...")
        try:
            parsed = scanner.parse_barcode_text(args.raw)
            if parsed.get("mpn") or parsed.get("supplier_pn"):
                scanned_items.append(parsed)
            else:
                print("Error: Raw barcode text could not be parsed to extract component identifier (MPN or Supplier PN).", file=sys.stderr)
                print(f"Parsed data context: {parsed}", file=sys.stderr)
                sys.exit(1)
        except Exception as e:
            print(f"Error parsing raw barcode: {e}", file=sys.stderr)
            sys.exit(1)
            
    if args.images:
        image_paths = [Path(p) for p in args.images]
        print(f"Scanning {len(image_paths)} image(s)...")
        try:
            items = scanner.scan_images(image_paths)
            scanned_items.extend(items)
        except Exception as e:
            print(f"Error scanning images: {e}", file=sys.stderr)
            sys.exit(1)
        
    if not scanned_items:
        print("No 2D DataMatrix barcodes detected or parsed.", file=sys.stderr)
        sys.exit(0)
        
    # Consolidate duplicate parts from scans
    consolidated = diff_engine.consolidate_scanned_items(scanned_items)
    
    # Write to diff file
    output_path = Path(args.output)
    try:
        with open(output_path, "w") as f:
            json.dump(consolidated, f, indent=2)
        print(f"Successfully processed {len(scanned_items)} barcode(s) and wrote diff to {output_path}")
        print("Use the 'diff' command to preview, edit the file to validate/refine, and run 'apply' to update inventory.")
    except Exception as e:
        print(f"Error writing diff file: {e}", file=sys.stderr)
        sys.exit(1)


def handle_diff(args: argparse.Namespace) -> None:
    diff_file = Path(args.diff_file)
    db_path = get_db_path(args)
    
    if not db_path.exists():
        print(f"Database file {db_path} does not exist. Run 'init' first.", file=sys.stderr)
        sys.exit(1)
        
    try:
        diff_data = diff_engine.load_diff_file(diff_file)
    except Exception as e:
        print(f"Error loading diff file: {e}", file=sys.stderr)
        sys.exit(1)
        
    conn = db.get_connection(db_path)
    try:
        # Determine if terminal supports colors (standard output is a TTY)
        use_color = sys.stdout.isatty()
        preview = diff_engine.preview_diff(conn, diff_data, use_color=use_color)
        print("=== Diff Preview ===")
        print(preview)
    finally:
        conn.close()

def handle_apply(args: argparse.Namespace) -> None:
    diff_file = Path(args.diff_file)
    db_path = get_db_path(args)
    
    if not db_path.exists():
        print(f"Database file {db_path} does not exist. Run 'init' first.", file=sys.stderr)
        sys.exit(1)
        
    try:
        diff_data = diff_engine.load_diff_file(diff_file)
    except Exception as e:
        print(f"Error loading/validating diff file: {e}", file=sys.stderr)
        sys.exit(1)
        
    conn = db.get_connection(db_path)
    try:
        updated, added = diff_engine.apply_diff(conn, diff_data)
        print(f"Successfully applied diff file: {diff_file}")
        print(f" - Components updated/modified: {updated}")
        print(f" - New components added: {added}")
    except Exception as e:
        print(f"Transaction failed, database changes rolled back. Error: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        conn.close()

def handle_list(args: argparse.Namespace) -> None:
    db_path = get_db_path(args)
    
    if not db_path.exists():
        print(f"Database file {db_path} does not exist. Run 'init' first.", file=sys.stderr)
        sys.exit(1)
        
    conn = db.get_connection(db_path)
    try:
        components = db.list_components(conn, args.search)
        
        if args.format == "json":
            # Convert list of rows to dictionary list
            dict_list = [dict(row) for row in components]
            print(json.dumps(dict_list, indent=2))
        elif args.format == "csv":
            writer = csv.writer(sys.stdout)
            if components:
                writer.writerow(components[0].keys())
                for row in components:
                    writer.writerow(row)
        else: # table
            keys = ["id", "mpn", "supplier_pn", "manufacturer", "description", "type", "quantity", "location"]
            if args.compact:
                headers = ["ID", "MPN", "Supplier PN", "Manufacturer", "Description", "Type", "Qty", "Loc"]
                print_table(components, headers, keys, max_widths=COMPACT_MAX_WIDTHS)
            else:
                headers = ["ID", "MPN", "Supplier PN", "Manufacturer", "Description", "Type", "Quantity", "Location"]
                print_table(components, headers, keys)
    finally:
        conn.close()

def handle_manual(args: argparse.Namespace) -> None:
    if not args.mpn and not args.spn:
        print("Error: Must specify at least Manufacturer Part Number (--mpn) or Supplier Part Number (--spn).", file=sys.stderr)
        sys.exit(1)
        
    diff_item = {
        "action": args.action,
        "mpn": args.mpn or "",
        "supplier_pn": args.spn or "",
    }
    
    if args.action in ("increment", "decrement", "set"):
        diff_item["quantity"] = args.qty
        
    # Only add other metadata fields if provided or if they are relevant
    if args.action in ("increment", "set"):
        diff_item["manufacturer"] = args.mfr or ""
        diff_item["description"] = args.desc or ""
        diff_item["type"] = args.type or ""
        diff_item["location"] = args.loc or ""
        
    diff_data = [diff_item]
    output_path = Path(args.output)
    
    try:
        # Check if the output file already exists. If it does, we can offer to append or overwrite.
        # For simplicity, we write a single-item array, but if we can append, it's cool.
        # Let's just overwrite for now as specified in the command.
        with open(output_path, "w") as f:
            json.dump(diff_data, f, indent=2)
        print(f"Wrote manual change to diff file: {output_path}")
        print("Use 'diff' to preview and 'apply' to commit this change.")
    except Exception as e:
        print(f"Error writing diff file: {e}", file=sys.stderr)
        sys.exit(1)

def handle_usb_scan(args: argparse.Namespace) -> None:
    output_path = Path(args.output)
    try:
        diff_data = scanner.scan_from_usb(output_path)
        if diff_data:
            print(f"Successfully scanned 2D barcode and saved diff to: {output_path}")
            print("Use the 'diff' command to preview, edit/validate, and run 'apply' to update inventory.")
        else:
            print("USB scan did not yield a valid barcode.")
    except Exception as e:
        print(f"Error executing USB scan: {e}", file=sys.stderr)
        sys.exit(1)

def handle_lookup(args: argparse.Namespace) -> None:
    db_path = get_db_path(args)

    if not db_path.exists():
        print(f"Database file {db_path} does not exist. Run 'init' first.", file=sys.stderr)
        sys.exit(1)

    conn = db.get_connection(db_path)
    try:
        if args.query:
            matches, parsed, _ = lookup.lookup_components(conn, args.query)
            use_color = sys.stdout.isatty()
            if len(matches) == 1:
                print(
                    lookup.format_component_result(
                        matches[0],
                        use_color=use_color,
                        show_banner=not args.no_banner,
                    )
                )
            elif len(matches) > 1:
                print(
                    lookup.format_multiple_matches(
                        matches,
                        args.query,
                        use_color=use_color,
                    )
                )
            else:
                print(
                    lookup.format_not_found_result(
                        parsed,
                        args.query,
                        use_color=use_color,
                    )
                )
                sys.exit(1)
        else:
            lookup.run_interactive_lookup(
                conn,
                db_path,
                clear_screen=not args.no_clear,
                show_banner=not args.no_banner,
                bell=not args.no_bell,
            )
    finally:
        conn.close()

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Component Cache - Lightweight electronics inventory manager using 2D barcode scans and diffs."
    )
    parser.add_argument(
        "--db",
        help="Path to SQLite database file. Defaults to 'inventory/inventory.db' in the project root."
    )
    
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    # init
    subparsers.add_parser("init", help="Initialize the SQLite database file and tables.")
    
    # status
    subparsers.add_parser("status", help="Check if the database exists and view its status.")
    
    # scan
    scan_parser = subparsers.add_parser("scan", help="Scan DataMatrix codes from images or raw barcode text and generate a diff file.")
    scan_parser.add_argument("images", nargs="*", default=[], help="Paths to one or more image files containing 2D barcodes.")
    scan_parser.add_argument("-r", "--raw", help="Raw barcode text to parse directly instead of scanning an image.")
    scan_parser.add_argument("-o", "--output", default="diff.json", help="Output path for the generated diff file (default: diff.json).")

    
    # diff
    diff_parser = subparsers.add_parser("diff", help="Preview the changes represented in a diff file against the database.")
    diff_parser.add_argument("diff_file", help="Path to the diff JSON file.")
    
    # apply
    apply_parser = subparsers.add_parser("apply", help="Apply a validated diff file to the database inside a transaction.")
    apply_parser.add_argument("diff_file", help="Path to the diff JSON file.")
    
    # list
    list_parser = subparsers.add_parser("list", help="List all components in the inventory database.")
    list_parser.add_argument("-s", "--search", help="Search term to filter components (searches MPN, Supplier PN, Manufacturer, Description, Location).")
    list_parser.add_argument("-f", "--format", choices=["table", "json", "csv"], default="table", help="Output format (default: table).")
    list_parser.add_argument("-c", "--compact", action="store_true", help="Compact table output that truncates long fields (especially description) to fit narrower terminals.")
    
    # manual
    manual_parser = subparsers.add_parser("manual", help="Create a diff file manually for a component operation.")
    manual_parser.add_argument("action", choices=["increment", "decrement", "set", "delete"], help="Operation to perform.")
    manual_parser.add_argument("-m", "--mpn", help="Manufacturer Part Number (MPN).")
    manual_parser.add_argument("-s", "--spn", help="Supplier/Distributor Part Number (e.g. Digi-Key Part Number).")
    manual_parser.add_argument("-q", "--qty", type=int, default=1, help="Quantity for increment, decrement, or set actions (default: 1).")
    manual_parser.add_argument("-f", "--mfr", help="Manufacturer name.")
    manual_parser.add_argument("-d", "--desc", help="Description of the component.")
    manual_parser.add_argument("-t", "--type", help="Component type (e.g. Capacitor, Resistor).")
    manual_parser.add_argument("-l", "--loc", help="Storage location (e.g., bin or drawer).")
    manual_parser.add_argument("-o", "--output", default="diff.json", help="Output path for the generated diff file (default: diff.json).")
    
    # usb-scan
    usb_parser = subparsers.add_parser("usb-scan", help="Wait for input from a USB handheld 2D DataMatrix barcode scanner.")
    usb_parser.add_argument("-o", "--output", default="diff.json", help="Output path for the generated diff file (default: diff.json).")

    # lookup
    lookup_parser = subparsers.add_parser(
        "lookup",
        help="Look up a component's cache index and details by scanning a barcode or entering an MPN/Supplier PN/#ID."
    )
    lookup_parser.add_argument(
        "query",
        nargs="?",
        default=None,
        help="Optional raw barcode string, MPN, Supplier PN, or #ID for a single lookup. Omit to start continuous USB scanner mode."
    )
    lookup_parser.add_argument(
        "--no-clear",
        action="store_true",
        help="Do not clear the terminal between scans in interactive USB scanner mode."
    )
    lookup_parser.add_argument(
        "--no-banner",
        action="store_true",
        help="Display a compact header instead of large block digits for the component index."
    )
    lookup_parser.add_argument(
        "--no-bell",
        action="store_true",
        help="Disable the terminal bell alert when a scanned component is not found."
    )
    
    args = parser.parse_args()
    
    # Dispatch
    if args.command == "init":
        handle_init(args)
    elif args.command == "status":
        handle_status(args)
    elif args.command == "scan":
        handle_scan(args)
    elif args.command == "diff":
        handle_diff(args)
    elif args.command == "apply":
        handle_apply(args)
    elif args.command == "list":
        handle_list(args)
    elif args.command == "manual":
        handle_manual(args)
    elif args.command == "usb-scan":
        handle_usb_scan(args)
    elif args.command == "lookup":
        handle_lookup(args)

if __name__ == "__main__":
    main()
