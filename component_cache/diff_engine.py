import json
import sys
from pathlib import Path
from typing import Dict, List, Any, Tuple, Optional
import sqlite3
from component_cache import db

# ANSI color codes for terminal visual preview
COLOR_GREEN = "\033[92m"
COLOR_YELLOW = "\033[93m"
COLOR_RED = "\033[91m"
COLOR_BOLD = "\033[1m"
COLOR_RESET = "\033[0m"

def colorize(text: str, color_code: str, use_color: bool = True) -> str:
    if use_color:
        return f"{color_code}{text}{COLOR_RESET}"
    return text

def categorize_component(desc: str) -> str:
    desc = desc.lower() if desc else ""
    if 'capacitor' in desc: return 'Capacitor'
    if 'resistor' in desc or 'thermistor' in desc: return 'Resistor'
    if 'inductor' in desc or 'choke' in desc: return 'Inductor'
    if 'led' in desc or 'emitter' in desc: return 'LED'
    if 'diode' in desc or 'rectifier' in desc: return 'Diode'
    if 'transistor' in desc or 'n-channel' in desc or 'p-channel' in desc or 'mosfet' in desc: return 'Transistor'
    if 'connector' in desc or 'header' in desc or 'receptacle' in desc or 'housing' in desc or 'contact' in desc or 'plug' in desc: return 'Connector'
    if 'switch' in desc or 'pushbutton' in desc: return 'Switch'
    if 'display' in desc or 'lcd' in desc or 'oled' in desc: return 'Display'
    if 'crystal' in desc or 'oscillator' in desc: return 'Oscillator'
    if 'sensor' in desc: return 'Sensor'
    if 'jumper' in desc or 'awg' in desc or 'wire' in desc or 'cable' in desc: return 'Cable'
    if 'module' in desc or 'converter' in desc: return 'Module'
    if 'ic ' in desc or ' ic' in desc or 'microcontroller' in desc or 'regulator' in desc or 'buffer' in desc or 'translator' in desc or 'qfn' in desc or 'soic' in desc or 'tssop' in desc or 'lqfp' in desc: return 'IC'
    return 'Other'

def consolidate_scanned_items(scanned_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Consolidates scanned items that have the same MPN or Supplier Part Number.
    Aggregates their quantities and keeps other non-empty fields.
    """
    consolidated: Dict[Tuple[Optional[str], Optional[str]], Dict[str, Any]] = {}
    
    for item in scanned_items:
        mpn = item.get("mpn")
        supplier_pn = item.get("supplier_pn")
        qty = item.get("quantity", 0)
        
        # Determine the matching key. We try to group by (mpn, supplier_pn)
        # If one of them is empty, we try to match against existing ones.
        match_key = None
        for key in consolidated.keys():
            k_mpn, k_spn = key
            # If MPN matches, or Supplier PN matches, we treat them as the same item
            if (mpn and k_mpn and mpn == k_mpn) or (supplier_pn and k_spn and supplier_pn == k_spn):
                match_key = key
                break
                
        if match_key is None:
            # Create a new entry
            key = (mpn, supplier_pn)
            
            mfr = item.get("manufacturer") or ""
            desc = item.get("description") or ""
            
            if not mfr or not desc:
                search_term = mpn or supplier_pn
                if search_term:
                    try:
                        from component_cache.digikey_api import get_product_details
                        print(f"Fetching details for {search_term} from DigiKey API...")
                        api_details = get_product_details(search_term)
                        if api_details:
                            mfr = mfr or api_details.get("manufacturer", "")
                            desc = desc or api_details.get("description", "")
                    except Exception as e:
                        import sys
                        print(f"DigiKey lookup failed for {search_term}: {e}", file=sys.stderr)

            comp_type = item.get("type") or ""
            if not comp_type and desc:
                comp_type = categorize_component(desc)

            consolidated[key] = {
                "action": "increment",
                "mpn": mpn or "",
                "supplier_pn": supplier_pn or "",
                "manufacturer": mfr,
                "description": desc,
                "type": comp_type,
                "quantity": qty,
                "location": item.get("location") or ""
            }
        else:
            # Update existing entry
            existing = consolidated[match_key]
            existing["quantity"] += qty
            # Update missing fields if available
            for field in ["manufacturer", "description", "location", "type"]:
                if not existing.get(field) and item.get(field):
                    existing[field] = item.get(field)
            # Fill in MPN or supplier PN if one was missing
            if not existing["mpn"] and mpn:
                existing["mpn"] = mpn
            if not existing["supplier_pn"] and supplier_pn:
                existing["supplier_pn"] = supplier_pn
                
    return list(consolidated.values())

def validate_diff_data(diff_data: Any) -> Tuple[bool, List[str]]:
    """
    Validates the structure of the diff file.
    Returns (is_valid, list_of_errors).
    """
    errors = []
    if not isinstance(diff_data, list):
        return False, ["Diff file must contain a JSON list of change items."]
        
    valid_actions = {"increment", "decrement", "set", "delete"}
    
    for idx, item in enumerate(diff_data):
        item_prefix = f"Item #{idx + 1}"
        if not isinstance(item, dict):
            errors.append(f"{item_prefix} is not a JSON object.")
            continue
            
        action = item.get("action")
        if not action or action not in valid_actions:
            errors.append(f"{item_prefix} has missing or invalid action. Must be one of: {', '.join(valid_actions)}")
            
        mpn = item.get("mpn")
        spn = item.get("supplier_pn")
        if not mpn and not spn:
            errors.append(f"{item_prefix} must specify at least 'mpn' or 'supplier_pn'.")
            
        qty = item.get("quantity")
        if action in ("increment", "decrement", "set"):
            if qty is None:
                errors.append(f"{item_prefix} requires 'quantity' for action '{action}'.")
            elif not isinstance(qty, int) or qty < 0:
                errors.append(f"{item_prefix} requires 'quantity' to be a non-negative integer.")
                
    return len(errors) == 0, errors

def load_diff_file(file_path: Path) -> List[Dict[str, Any]]:
    """Loads and validates a diff file."""
    if not file_path.exists():
        raise FileNotFoundError(f"Diff file not found: {file_path}")
        
    try:
        with open(file_path, "r") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in diff file: {e}")
        
    is_valid, errors = validate_diff_data(data)
    if not is_valid:
        raise ValueError(f"Diff validation failed:\n" + "\n".join(f" - {err}" for err in errors))
        
    return data

def preview_diff(conn: sqlite3.Connection, diff_data: List[Dict[str, Any]], use_color: bool = True) -> str:
    """
    Generates a beautiful terminal-friendly preview of changes to be applied.
    """
    lines = []
    
    has_changes = False
    
    for idx, item in enumerate(diff_data):
        action = item["action"]
        mpn = item.get("mpn", "")
        spn = item.get("supplier_pn", "")
        qty = item.get("quantity", 0)
        
        # 1. Try to find the matching component in the DB
        comp = None
        if mpn:
            comp = db.get_component_by_mpn(conn, mpn)
        if not comp and spn:
            comp = db.get_component_by_supplier_pn(conn, spn)
            
        has_changes = True
        
        # Format the identifiers
        desc = item.get("description", "")
        if not desc and comp:
            desc = comp["description"] if comp["description"] is not None else ""
            
        part_str = f"MPN: {mpn or '[None]'}"
        if spn:
            part_str += f" (Supplier PN: {spn})"
        if desc:
            part_str += f" - {desc}"
            
        if action == "delete":
            if comp:
                lines.append(colorize(f"- DELETE {part_str}", COLOR_RED, use_color))
                lines.append(f"  Existing Quantity: {comp['quantity']}")
                lines.append(f"  Location: {comp['location'] or '[None]'}")
            else:
                lines.append(colorize(f"? DELETE {part_str} [PART NOT FOUND IN DB - NO-OP]", COLOR_YELLOW, use_color))
        elif action == "decrement":
            if comp:
                prev_qty = comp["quantity"]
                new_qty = max(0, prev_qty - qty)
                lines.append(colorize(f"~ DECREMENT {part_str}", COLOR_YELLOW, use_color))
                lines.append(colorize(f"  Quantity: {prev_qty} -> {new_qty} (-{qty})", COLOR_YELLOW, use_color))
            else:
                lines.append(colorize(f"? DECREMENT {part_str} [PART NOT FOUND IN DB - NO-OP]", COLOR_YELLOW, use_color))
        elif action == "increment":
            if comp:
                prev_qty = comp["quantity"]
                new_qty = prev_qty + qty
                lines.append(colorize(f"~ INCREMENT {part_str}", COLOR_YELLOW, use_color))
                lines.append(colorize(f"  Quantity: {prev_qty} -> {new_qty} (+{qty})", COLOR_GREEN, use_color))
                
                # Check for field updates
                field_changes = []
                for field in ["manufacturer", "description", "location", "type"]:
                    val = item.get(field, "")
                    if val and comp.get(field) != val:
                        field_changes.append(f"  {field.capitalize()}: '{comp.get(field) or ''}' -> '{val}'")
                if field_changes:
                    lines.append(colorize("  Field updates:", COLOR_BOLD, use_color))
                    lines.extend(field_changes)
            else:
                lines.append(colorize(f"+ ADD NEW {part_str}", COLOR_GREEN, use_color))
                lines.append(colorize(f"  Quantity: 0 -> {qty}", COLOR_GREEN, use_color))
                for field in ["manufacturer", "description", "location", "type"]:
                    val = item.get(field)
                    if val:
                        lines.append(f"  {field.capitalize()}: '{val}'")
        elif action == "set":
            if comp:
                prev_qty = comp["quantity"]
                lines.append(colorize(f"~ SET {part_str}", COLOR_YELLOW, use_color))
                if prev_qty != qty:
                    lines.append(colorize(f"  Quantity: {prev_qty} -> {qty} (Override)", COLOR_YELLOW, use_color))
                
                field_changes = []
                for field in ["manufacturer", "description", "location", "type"]:
                    val = item.get(field, "")
                    if val and comp.get(field) != val:
                        field_changes.append(f"  {field.capitalize()}: '{comp.get(field) or ''}' -> '{val}'")
                if field_changes:
                    lines.append(colorize("  Field updates:", COLOR_BOLD, use_color))
                    lines.extend(field_changes)
            else:
                lines.append(colorize(f"+ ADD NEW {part_str} (via Set)", COLOR_GREEN, use_color))
                lines.append(colorize(f"  Quantity: 0 -> {qty}", COLOR_GREEN, use_color))
                for field in ["manufacturer", "description", "location", "type"]:
                    val = item.get(field)
                    if val:
                        lines.append(f"  {field.capitalize()}: '{val}'")
                        
        lines.append("") # Spacer
        
    if not has_changes:
        return "No changes in diff."
        
    return "\n".join(lines)

def apply_diff(conn: sqlite3.Connection, diff_data: List[Dict[str, Any]]) -> Tuple[int, int]:
    """
    Applies the diff data inside a database transaction.
    Returns a tuple of (items_updated, items_added).
    """
    items_updated = 0
    items_added = 0
    
    with conn: # Standard context manager starts a transaction. It commits on success, rolls back on error.
        for item in diff_data:
            action = item["action"]
            mpn = item.get("mpn", "").strip()
            spn = item.get("supplier_pn", "").strip()
            qty = item.get("quantity", 0)
            
            # Find existing component
            comp = None
            if mpn:
                comp = db.get_component_by_mpn(conn, mpn)
            if not comp and spn:
                comp = db.get_component_by_supplier_pn(conn, spn)
                
            if action == "delete":
                if comp:
                    conn.execute("DELETE FROM components WHERE id = ?;", (comp["id"],))
                    db.add_history_entry(
                        conn,
                        component_id=None, # Deleting components leaves history entry but without foreign key relation to deleted row
                        action="delete",
                        quantity_change=-comp["quantity"],
                        previous_quantity=comp["quantity"],
                        new_quantity=0,
                        notes=f"Deleted part. MPN: {comp['mpn']}, Supplier PN: {comp['supplier_pn']}"
                    )
                    items_updated += 1
                continue
                
            if action == "decrement":
                if comp:
                    prev_qty = comp["quantity"]
                    new_qty = max(0, prev_qty - qty)
                    change = new_qty - prev_qty
                    db.update_component(conn, comp["id"], {"quantity": new_qty})
                    db.add_history_entry(
                        conn,
                        component_id=comp["id"],
                        action="decrement",
                        quantity_change=change,
                        previous_quantity=prev_qty,
                        new_quantity=new_qty,
                        notes=f"Decremented by {qty}"
                    )
                    items_updated += 1
                continue
                
            # If increment/set
            if comp:
                # Part exists, update it
                prev_qty = comp["quantity"]
                if action == "increment":
                    new_qty = prev_qty + qty
                    change = qty
                else: # action == "set"
                    new_qty = qty
                    change = new_qty - prev_qty
                    
                update_fields = {"quantity": new_qty}
                
                # Check other fields; update if they are provided and non-empty in the diff
                for field in ["manufacturer", "description", "location", "type"]:
                    val = item.get(field)
                    if val and val.strip():
                        update_fields[field] = val.strip()
                # If mpn or supplier_pn are provided in the diff but were missing in the DB, fill them in
                if mpn and not comp["mpn"]:
                    update_fields["mpn"] = mpn
                if spn and not comp["supplier_pn"]:
                    update_fields["supplier_pn"] = spn
                    
                db.update_component(conn, comp["id"], update_fields)
                db.add_history_entry(
                    conn,
                    component_id=comp["id"],
                    action=action,
                    quantity_change=change,
                    previous_quantity=prev_qty,
                    new_quantity=new_qty,
                    notes=f"Updated via diff apply (action: {action})"
                )
                items_updated += 1
            else:
                # Part doesn't exist, insert new component
                # We can only insert if action is increment or set
                if action in ("increment", "set"):
                    # Insert component
                    comp_id = db.insert_component(
                        conn,
                        mpn=mpn if mpn else None,
                        supplier_pn=spn if spn else None,
                        manufacturer=item.get("manufacturer"),
                        description=item.get("description"),
                        type=item.get("type"),
                        quantity=qty,
                        location=item.get("location")
                    )
                    db.add_history_entry(
                        conn,
                        component_id=comp_id,
                        action="create",
                        quantity_change=qty,
                        previous_quantity=0,
                        new_quantity=qty,
                        notes=f"Created component via diff apply"
                    )
                    items_added += 1
                    
    return items_updated, items_added
