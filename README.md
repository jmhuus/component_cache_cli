# Component Cache

Component Cache is a lightweight, modular inventory tracking software tool designed to track electronic components (capacitors, resistors, ICs, etc.) from Digi-Key, Mouser, or other retailers. 

It manages the inventory locally using **SQLite** and operates through a **"diff file" workflow**, allowing users to scan barcode package labels to extract component details, review/edit the generated changes, and apply them cleanly to their database.

---

## Key Features

1. **SQLite Database**: A local, single-file inventory database (`inventory/inventory.db`) stored right in your project root, allowing for easy backup, inspection, and queries.
2. **Modular Barcode Scanner**: Parses 2D DataMatrix barcode inputs from USB hardware scanners or images, and automatically extracts ECIA/ANSI MH10.8.2 data identifiers (Part Number, Quantity, Lot Code, etc.).
3. **DigiKey API Integration & Auto-Categorization**: Missing product descriptions and manufacturer names are fetched automatically from the DigiKey API. Components are then smartly auto-categorized into `types` (e.g., Capacitor, Resistor, IC).
4. **Diff File Workflow**: Every inventory change (additions, updates, increments, decrements, deletions) generates a readable JSON "diff file". Users can validate, modify, or enrich details (like description or physical bin location) before applying changes to the database.
5. **Git-like Visual Preview**: Preview changes in the terminal with colored indicators (`+` for additions, `~` for changes, `-` for deletions) showing a clear before-and-after state of quantities and fields.
6. **Robust History Log**: Every applied change is logged inside a database transaction to an audit history table.

---

## Hardware Scanner Support

This tool was designed and tested using the **Eyoyo EYH2 2D Barcode Scanner**:

<img src="eyoyo_eyh2_2d_bar_code_scanner.jpg" alt="Eyoyo EYH2 Barcode Scanner" width="300"/>

However, there are many other options on the market. As long as a scanner explicitly provides **2D DataMatrix support** and acts as a standard USB keyboard emulator, it will work perfectly with Component Cache.

---

## Quick Start & Installation

### 1. Set Up Environment
This project requires Python 3.8+ and standard developer tools.

> [!IMPORTANT]
> **System Dependency Requirement**
>
> The 2D barcode image scanning functionality (`cc scan`) relies on the system-level shared library `libdmtx` (via the `pylibdmtx` Python package). You must install it on your system:
> - **Linux (Debian/Ubuntu)**: `sudo apt-get install libdmtx0`
> - **macOS**: `brew install libdmtx`
> - **Windows**: Download `libdmtx.dll` and place it in your `PATH`.
>
> *Note: If this library is missing, other CLI commands like `cc list`, `cc init`, `cc manual`, etc., will still function normally, but commands requiring image barcode decoding will fail.*

```bash
# Create a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install the package in editable mode
pip install -e .

# Configure API Credentials (Required for DigiKey product lookups)
# Place your DigiKey API Client ID and Secret in these hidden files:
echo "YOUR_CLIENT_ID" > .digikey_client_id
echo "YOUR_CLIENT_SECRET" > .digikey_client_secret

# Run the setup script to load credentials and aliases
source setup_env.sh
```

### 2. Initialize Database
Create your local database file (`inventory/inventory.db`) and structure:
```bash
cc init
```

### 3. Basic Workflow Example
Once initialized, you can easily scan barcodes to update your inventory in a quick 3-step process:

```bash
# 1. Scan parts with your USB scanner (press Enter to finish scanning)
cc usb-scan

# 2. Preview the changes that will be applied
cc diff diff.json

# 3. Apply the changes safely to the database
cc apply diff.json
```

---

## Command Line Interface (CLI)

Component Cache exposes a CLI with the following commands:

### `cc init`
Creates the SQLite `inventory/inventory.db` database and runs migrations to set up the `components` and `inventory_history` tables.

### `cc scan <image_paths>... [-o diff.json]`
Scans one or more image files containing 2D DataMatrix barcodes. Decodes them and outputs a consolidated diff file.
* **Example**:
  ```bash
  cc scan bag_label_1.png bag_label_2.jpg -o my_diff.json
  ```

### `cc usb-scan [-o diff.json]`
Waits for input from a handheld USB 2D barcode scanner acting as a keyboard emulator.
* Simply run the command, point your scanner at the 2D DataMatrix barcode, and pull the trigger.
* The script loops infinitely, allowing you to scan multiple components sequentially. Press `Enter` on an empty prompt to finish.
* It automatically captures the text securely, fetches missing details from DigiKey, and continuously saves the consolidated list to `diff.json`.
* **Example**:
  ```bash
  cc usb-scan -o scan_diff.json
  ```

### `cc lookup [query] [--no-clear] [--no-banner] [--no-bell]`
Read-only component lookup against the local inventory database — ideal for scanning component bags/containers to find their cache index (`ID`) and details without modifying inventory.
* **Interactive USB Scanner Mode** (default when `query` is omitted): Continuously waits for scans from a USB 2D DataMatrix (or 1D) barcode scanner, displays the component's index in large block digits along with MPN, Supplier PN, Type, Manufacturer, Description, Quantity, and Location, tracks session progress, and flags duplicate scans. If a label is damaged and won't scan, press `/` + `Enter` to switch to a visible manual search prompt for a single query (supports partial MPN, Supplier PN, description, or `#ID`) and then automatically resumes scanner mode. Press `Enter` on an empty line or `Ctrl+C` to exit and view a session summary.
* **One-Shot Lookup**: Pass a raw barcode string, full or partial MPN / Supplier PN / description, or numeric index (e.g. `#42` or `42`) directly on the command line. Multiple partial matches are displayed in a compact table with their indices.
* **Examples**:
  ```bash
  # Continuous USB scanner lookup mode (for labeling containers)
  cc lookup

  # Look up a specific part by full or partial MPN, Supplier PN, or cache index
  cc lookup GRM2165C2A182JA01D
  cc lookup TPS542
  cc lookup "#4"
  ```

### `cc diff <diff_file>`
Displays a terminal preview showing exactly what changes the diff file will apply to your inventory database. 
* Green lines represent new components to add or positive quantity additions.
* Yellow lines show updates to existing components (e.g. quantity changes, location changes, description updates).
* Red lines represent deletions.

### `cc apply <diff_file>`
Applies the diff file to the SQLite database inside a safe transaction (if one operation fails, all changes are rolled back). Adds a history entry for each changed item.

### `cc list [--search <term>] [--format table|json|csv] [--compact]`
Lists all components in the inventory database. The default table view groups components cleanly by `Type`, and sorts them by `Location` and `Quantity`.
* **Filter by search term**: searches across MPN, supplier part number, manufacturer, description, and location.
* **Compact table (`-c` / `--compact`)**: drastically truncates long descriptions and caps wide text columns so the table fits comfortably in standard terminal widths without horizontal wrapping.
* **Output formats**: table (default), JSON, or CSV.
* **Examples**:
  ```bash
  cc list --search "10uF"
  cc list -c
  ```

### `cc manual <action> -m <mpn> [options] [-o diff.json]`
Allows you to manually prepare inventory operations without a barcode image. Writes a diff file containing the request.
* **Actions**: `increment`, `decrement`, `set`, `delete`
* **Options**:
  * `-m`, `--mpn`: Manufacturer Part Number
  * `-s`, `--spn`: Supplier Part Number (e.g., Digi-Key Part Number)
  * `-q`, `--qty`: Quantity (default: 1)
  * `-f`, `--mfr`: Manufacturer
  * `-d`, `--desc`: Description
  * `-l`, `--loc`: Bin or Drawer storage location
* **Example**:
  ```bash
  cc manual increment --mpn "NE555DR" --qty 25 --loc "Bin B2" -o manual.json
  ```

---

## Diff File JSON Format

Below is an example of the diff file generated by `scan` or `manual`:

```json
[
  {
    "action": "increment",
    "mpn": "GRM188R61A106KE15D",
    "supplier_pn": "490-6407-1-ND",
    "manufacturer": "Murata Electronics",
    "description": "CAP CER 10UF 10V X5R 0603",
    "quantity": 100,
    "location": "Bin A-1"
  }
]
```

### Action Types
* `increment`: Add quantity to the existing matched component, or create a new component with this quantity if it does not exist.
* `decrement`: Subtract quantity from the existing component.
* `set`: Set quantity (and/or fields) of the matched component to exactly this value.
* `delete`: Deletes the component from the database.

---

## Development & Testing

Run unit tests (tests barcode parsing, consolidation, database transactions, and diff application):
```bash
python3 -m unittest tests/test_scanner.py
```
