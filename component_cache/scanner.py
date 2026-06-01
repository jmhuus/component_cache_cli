import os
import json
from pathlib import Path
from typing import Dict, List, Any, Optional
from PIL import Image
from pylibdmtx.pylibdmtx import decode as dmtx_decode

def parse_barcode_text(raw_text: str) -> Dict[str, Any]:
    """
    Parses a raw barcode string (typically ANSI MH10.8.2 format) into structured component data.
    
    Digi-Key & Mouser 2D barcodes format:
    Header: [)> + RS (0x1E) + "06" + GS (0x1D)
    Fields: GS + DI + value
    Trailer: RS + EOT (0x04)
    """
    text = raw_text.strip()
    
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

def scan_from_webcam(output_path: Path) -> Optional[List[Dict[str, Any]]]:
    """
    Opens the default webcam (/dev/video0), displays the video feed in a window,
    automatically detects the 2D DataMatrix barcode, and writes a consolidated diff file.
    """
    import cv2
    import numpy as np
    
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        raise RuntimeError("Could not open camera on /dev/video0")
        
    # Request higher resolution (1920x1080 or 1280x720) to capture fine details
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    
    # Read back actual configured resolution
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print(f"Webcam resolution configured to: {w}x{h}")
    
    print("Webcam opened. Position the 2D DataMatrix barcode in front of the camera.")
    print("Press 'q' or 'ESC' in the window to quit.")
    
    detected_data = None
    
    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("Failed to read frame from webcam.")
                break
                
            h, w_img = frame.shape[:2]
            box_size = 500
            x1 = max(0, (w_img - box_size) // 2)
            y1 = max(0, (h - box_size) // 2)
            x2 = min(w_img, x1 + box_size)
            y2 = min(h, y1 + box_size)
            
            # Crop the frame for much faster processing
            crop = frame[y1:y2, x1:x2]
            gray_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            
            # Evaluate Focus (Crispness) via Laplacian variance
            focus_measure = cv2.Laplacian(gray_crop, cv2.CV_64F).var()
            is_crisp = focus_measure > 100  # Threshold for "crisp" image
            
            # Draw target box and focus metric
            box_color = (0, 255, 0) if is_crisp else (0, 0, 255)
            cv2.rectangle(frame, (x1, y1), (x2, y2), box_color, 2)
            cv2.putText(frame, f"Focus: {focus_measure:.0f}", (x1, y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, box_color, 2)
            
            # Overlay instructions
            cv2.putText(frame, "Position DataMatrix inside box & hold still", (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
            cv2.putText(frame, "Press 'SPACE' to force capture", (10, 55), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
            cv2.putText(frame, "Press 'q' or 'ESC' to cancel", (10, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)

            cv2.imshow("Component Cache - Webcam Scanner", frame)
            
            # Check for user cancellation or manual capture
            key = cv2.waitKey(1) & 0xFF
            if key == ord('q') or key == 27:
                print("Webcam scan cancelled by user.")
                break
            manual_capture = (key == ord(' '))
                
            # If the image is crisp, we do a very fast (50ms) check for an ECC 200 DataMatrix
            fast_barcodes = []
            if is_crisp and not manual_capture:
                fast_barcodes = dmtx_decode(gray_crop, timeout=100, max_count=1)
                
            if fast_barcodes or manual_capture:
                # We found something or the user manually forced a capture!
                if manual_capture:
                    print("Manual capture triggered! Processing high-res capture...")
                else:
                    print("Barcode detected! Processing high-res capture...")
                    cv2.putText(frame, "CAPTURED! Processing...", (x1, y1 + box_size // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 3)
                    cv2.imshow("Component Cache - Webcam Scanner", frame)
                    cv2.waitKey(10)  # flush the display
                    
                    # Robust decode (no tight timeout constraints)
                    barcodes = dmtx_decode(crop)
                    if not barcodes:
                        barcodes = dmtx_decode(gray_crop)
                    if not barcodes:
                        _, thresh = cv2.threshold(gray_crop, 128, 255, cv2.THRESH_BINARY)
                        barcodes = dmtx_decode(thresh)
                        
                    if barcodes:
                        barcode = barcodes[0]
                        raw_text = barcode.data.decode('utf-8', errors='ignore')
                        parsed = parse_barcode_text(raw_text)
                        if parsed.get("mpn") or parsed.get("supplier_pn"):
                            detected_data = parsed
                            print(f"Success: Found {detected_data.get('mpn')}")
                            # Hold on the success frame briefly
                            cv2.putText(frame, f"FOUND: {detected_data.get('mpn') or detected_data.get('supplier_pn')}", (x1, y1 - 35), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
                            cv2.imshow("Component Cache - Webcam Scanner", frame)
                            cv2.waitKey(1500)
                            break

    finally:
        cap.release()
        cv2.destroyAllWindows()
        # Yield time to let window close completely
        for _ in range(5):
            cv2.waitKey(1)
            
    if detected_data:
        # Consolidate and format as a list of changes (diff file format)
        consolidated = [{
            "action": "increment",
            "mpn": detected_data.get("mpn") or "",
            "supplier_pn": detected_data.get("supplier_pn") or "",
            "manufacturer": detected_data.get("manufacturer") or "",
            "description": detected_data.get("description") or "",
            "quantity": detected_data.get("quantity", 1),
            "location": ""
        }]
        
        # Save output to diff file
        with open(output_path, "w") as f:
            json.dump(consolidated, f, indent=2)
        return consolidated
        
    return None
