import os
import json
from pathlib import Path
from typing import Dict, List, Any, Optional
from PIL import Image
from pylibdmtx.pylibdmtx import decode as dmtx_decode

def sanitize_barcode_text(raw_text: str) -> str:
    """
    Normalizes USB keyboard emulator escape sequences (e.g. F8/F9/F10/Up Arrow)
    back into standard ANSI MH10.8.2 control characters (RS, GS, EOT).
    """
    text = raw_text.strip()
    escape_mappings = {
        '\x1b[20~': '\x1e', # F9 -> RS
        '^[[20~': '\x1e',
        '\x1b[19~': '\x1d', # F8 -> GS
        '^[[19~': '\x1d',
        '\x1b[21~': '\x1e', # F10 -> RS
        '^[[21~': '\x1e',
        '\x1b[A': '\x04',   # Up Arrow -> EOT
        '^[[A': '\x04',
    }
    for esc, ctrl in escape_mappings.items():
        text = text.replace(esc, ctrl)
    return text

def parse_barcode_text(raw_text: str) -> Dict[str, Any]:
    """
    Parses a raw barcode string (typically ANSI MH10.8.2 format) into structured component data.
    
    Digi-Key & Mouser 2D barcodes format:
    Header: [)> + RS (0x1E) + "06" + GS (0x1D)
    Fields: GS + DI + value
    Trailer: RS + EOT (0x04)
    """
    text = sanitize_barcode_text(raw_text)
    
    # 1. Strip standard headers
    # RS = \x1e, GS = \x1d
    headers = [
        "[)>" + "\x1e" + "06" + "\x1d",
        "[)>" + "\x1e" + "05" + "\x1d",
        "[)>06" + "\x1d",
        "[)>05" + "\x1d",
        "[)>06",
        "[)>05",
        "[)>"
    ]
    for header in headers:
        if text.startswith(header):
            text = text[len(header):]
            break
            
    # 2. Strip trailers
    trailers = [
        "\x1e\x04",
        "\x1e",
        "\x04"
    ]
    for trailer in trailers:
        if text.endswith(trailer):
            text = text[:-len(trailer)]
            break

    # Known Data Identifiers (DIs) sorted by length (descending) to avoid partial prefix matches
    known_dis = [
        ("14P", "customer_pn"),  # Mouser customer PN
        ("30P", "supplier_pn"),  # DigiKey PN
        ("10D", "date_code"),
        ("11D", "date_code"),
        ("12D", "date_code"),
        ("10K", "invoice_number"),
        ("11K", "packing_list_number"),
        ("1T", "lot_code"),
        ("1K", "sales_order_number"),
        ("1V", "manufacturer"),
        ("11Z", "pick_number"),
        ("12Z", "tracking_id"),
        ("13Z", "tracking_id"),
        ("20Z", "tracking_id"),
        ("4L", "country_of_origin"),
        ("1P", "mpn"),                     # Manufacturer Part Number
        ("P", "customer_pn"),             # Generic customer PN
        ("Q", "quantity"),                 # Quantity
        ("K", "purchase_order_number"),
        ("6D", "ship_date"),
        ("9D", "date_code"),
    ]
    
    parsed_data = {}
    
    # Check if there is a Group Separator character
    if "\x1d" in text:
        # 3. Split fields by Group Separator (GS = \x1d)
        fields = text.split("\x1d")
        for field in fields:
            field = field.strip()
            if not field:
                continue
                
            matched = False
            for di, key in known_dis:
                if field.startswith(di):
                    val = field[len(di):].strip()
                    
                    # Special parsing for quantity
                    if key == "quantity":
                        digits = "".join(c for c in val if c.isdigit())
                        parsed_data[key] = int(digits) if digits else 0
                    else:
                        parsed_data[key] = val
                    
                    matched = True
                    break
                    
            if not matched:
                # Save unmatched/raw fields under their prefix (first 2 chars) for debugging or manual check
                prefix = field[:2]
                parsed_data[f"raw_{prefix}"] = field[2:]
    else:
        # Unseparated string: We parse using the robust seen-DIs algorithm
        curr_pos = 0
        n = len(text)
        seen_dis = set()
        
        while curr_pos < n:
            matched_di = None
            matched_key = None
            for di, key in known_dis:
                if di not in seen_dis and text[curr_pos:].startswith(di):
                    matched_di = di
                    matched_key = key
                    break
            
            if matched_di is None:
                # Find earliest position of any unseen DI
                earliest_di_pos = n
                for di, key in known_dis:
                    if di not in seen_dis:
                        pos = text.find(di, curr_pos + 1)
                        if pos != -1 and pos < earliest_di_pos:
                            earliest_di_pos = pos
                raw_val = text[curr_pos:earliest_di_pos]
                if raw_val:
                    parsed_data["unknown_data"] = parsed_data.get("unknown_data", "") + raw_val
                curr_pos = earliest_di_pos
                continue
                
            seen_dis.add(matched_di)
            val_start = curr_pos + len(matched_di)
            earliest_di_pos = n
            for di, key in known_dis:
                if di not in seen_dis:
                    pos = text.find(di, val_start)
                    if pos != -1 and pos < earliest_di_pos:
                        earliest_di_pos = pos
            
            val = text[val_start:earliest_di_pos].strip()
            
            if matched_key == "quantity":
                digits = "".join(c for c in val if c.isdigit())
                parsed_data[matched_key] = int(digits) if digits else 0
            else:
                parsed_data[matched_key] = val
                
            curr_pos = earliest_di_pos
            
    return parsed_data


def scan_image(image_path: Path) -> List[Dict[str, Any]]:
    """
    Scans a single image file for DataMatrix or other 2D barcodes and returns parsed results.
    """
    if not image_path.exists():
        raise FileNotFoundError(f"Image file not found: {image_path}")
        
    try:
        image = Image.open(image_path)
    except Exception as e:
        raise ValueError(f"Could not open image file {image_path}: {e}")
        
    # Try robust decoding approach based on datamatrix_scanner
    barcodes = []
    
    def try_decode(img, shrink=1, timeout=3000):
        try:
            res = dmtx_decode(img, shrink=shrink, timeout=timeout)
            if res:
                return res
        except Exception:
            pass
        return None

    # Step 1: Direct decode
    barcodes = try_decode(image)
    
    # Step 2: Grayscale
    if not barcodes:
        gray_image = image.convert('L')
        barcodes = try_decode(gray_image)
        
        # Step 3: Binary Thresholds
        if not barcodes:
            thresholds = [100, 128, 80, 150]
            for thresh in thresholds:
                bin_image = gray_image.point(lambda p: 0 if p < thresh else 255)
                barcodes = try_decode(bin_image)
                if barcodes:
                    break
    
    if not barcodes:
        barcodes = []
    
    results = []
    for barcode in barcodes:
        # Decode the byte string to text
        raw_text = barcode.data.decode('utf-8', errors='ignore')
        
        parsed = parse_barcode_text(raw_text)
        parsed["_format"] = "DataMatrix"
        parsed["_raw_text"] = raw_text
        results.append(parsed)
            
    return results

def scan_images(image_paths: List[Path]) -> List[Dict[str, Any]]:
    """
    Scans multiple image files and aggregates the parsed component data.
    """
    all_results = []
    for path in image_paths:
        results = scan_image(path)
        all_results.extend(results)
    return all_results

def scan_from_usb(output_path: Path) -> Optional[List[Dict[str, Any]]]:
    """
    Waits for input from a USB barcode scanner (acting as a keyboard emulator),
    automatically detects the 2D DataMatrix barcode text, and writes a consolidated diff file.
    Supports continuous scanning until the user presses Enter on an empty line.
    """
    print("USB Scanner Mode")
    print("Position the 2D DataMatrix barcode and click the scanner trigger.")
    print("Scan multiple items continuously. Press Enter on an empty line when finished.")
    print("Waiting for input... (Press Ctrl+C to cancel)\n")
    
    all_scanned_items = []
    
    import getpass
    while True:
        try:
            # We use getpass to hide the raw barcode string. This prevents the scanner's 
            # control characters (like Home/Up Arrow) from visually glitching the terminal!
            raw_text = getpass.getpass("Scanner input (or press Enter to finish): ")
        except KeyboardInterrupt:
            print("\nUSB scan cancelled by user.")
            return None
        except EOFError:
            print("\nEOF received.")
            break

        if not raw_text.strip():
            print("\nFinished scanning session.")
            break

        parsed = parse_barcode_text(raw_text)
        if parsed.get("mpn") or parsed.get("supplier_pn"):
            detected_data = parsed
            
            # Make sure quantity defaults to 1 if not parsed
            if "quantity" not in detected_data or not detected_data["quantity"]:
                detected_data["quantity"] = 1
                
            all_scanned_items.append(detected_data)
            
            # Fetch from DigiKey immediately to show the user what they just scanned
            mfr = detected_data.get("manufacturer") or ""
            desc = detected_data.get("description") or ""
            mpn = detected_data.get("mpn")
            spn = detected_data.get("supplier_pn")
            
            if not mfr or not desc:
                search_term = mpn or spn
                if search_term:
                    try:
                        from component_cache.digikey_api import get_product_details
                        api_details = get_product_details(search_term)
                        if api_details:
                            if not mfr:
                                detected_data["manufacturer"] = api_details.get("manufacturer", "")
                            if not desc:
                                detected_data["description"] = api_details.get("description", "")
                    except Exception:
                        pass # Silently fail on preview; diff_engine will catch it if needed
                        
            # Show summary of this scan
            display_mpn = detected_data.get("mpn") or detected_data.get("supplier_pn")
            display_desc = detected_data.get("description", "No description")
            display_mfr = detected_data.get("manufacturer", "No manufacturer")
            print(f" -> \033[92mScanned:\033[0m {display_mpn} | {display_mfr} - {display_desc}")
            print(f" -> Current session total scans: {len(all_scanned_items)}\n")
        else:
            print(f"Barcode decoded, but no MPN or Supplier PN found! Raw data: {raw_text}\n")
            
    if not all_scanned_items:
        print("No items scanned.")
        return None
        
    print(f"\nConsolidating {len(all_scanned_items)} scanned item(s)...")
    from component_cache import diff_engine
    consolidated = diff_engine.consolidate_scanned_items(all_scanned_items)
    
    # Save output to diff file
    with open(output_path, "w") as f:
        json.dump(consolidated, f, indent=2)
        
    return consolidated
