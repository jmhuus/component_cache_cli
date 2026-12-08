import getpass
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from component_cache import db, scanner

# ANSI terminal styling
COLOR_GREEN = "\033[92m"
COLOR_YELLOW = "\033[93m"
COLOR_RED = "\033[91m"
COLOR_CYAN = "\033[96m"
COLOR_DIM = "\033[2m"
COLOR_BOLD = "\033[1m"
COLOR_RESET = "\033[0m"

# 5-row monospaced block glyphs for high-visibility index display
_BIG_GLYPHS = {
    "0": [
        "█████",
        "█   █",
        "█   █",
        "█   █",
        "█████",
    ],
    "1": [
        "  ██ ",
        " █ █ ",
        "   █ ",
        "   █ ",
        "█████",
    ],
    "2": [
        "█████",
        "    █",
        "█████",
        "█    ",
        "█████",
    ],
    "3": [
        "█████",
        "    █",
        "█████",
        "    █",
        "█████",
    ],
    "4": [
        "█   █",
        "█   █",
        "█████",
        "    █",
        "    █",
    ],
    "5": [
        "█████",
        "█    ",
        "█████",
        "    █",
        "█████",
    ],
    "6": [
        "█████",
        "█    ",
        "█████",
        "█   █",
        "█████",
    ],
    "7": [
        "█████",
        "    █",
        "   █ ",
        "  █  ",
        "  █  ",
    ],
    "8": [
        "█████",
        "█   █",
        "█████",
        "█   █",
        "█████",
    ],
    "9": [
        "█████",
        "█   █",
        "█████",
        "    █",
        "█████",
    ],
    "#": [
        " █ █ ",
        "█████",
        " █ █ ",
        "█████",
        " █ █ ",
    ],
}


def _supports_unicode() -> bool:
    encoding = getattr(sys.stdout, "encoding", None) or ""
    return "utf" in encoding.lower()


def _style(text: str, code: str, use_color: bool = True) -> str:
    if use_color:
        return f"{code}{text}{COLOR_RESET}"
    return text


def render_big_index(index_num: int, use_unicode: Optional[bool] = None) -> str:
    """Renders a component index (e.g. '#42') as large 5-line block digits."""
    if use_unicode is None:
        use_unicode = _supports_unicode()

    label = f"#{index_num}"
    rows = [""] * 5
    for idx, ch in enumerate(label):
        glyph = _BIG_GLYPHS.get(ch)
        if not glyph:
            continue
        sep = "  " if idx > 0 else ""
        for r in range(5):
            rows[r] += sep + glyph[r]

    block = "\n".join(rows)
    if not use_unicode:
        block = block.replace("█", "#")
    return block


def _looks_like_structured_barcode(sanitized_text: str) -> bool:
    """Returns True if the sanitized text resembles an ANSI MH10.8.2 2D barcode."""
    upper = sanitized_text.upper()
    return (
        upper.startswith("[)>")
        or "\x1d" in sanitized_text
        or "\x1e" in sanitized_text
        or "1P" in upper
        or "30P" in upper
    )


_TRAILING_DIS = (
    "30P", "14P", "10D", "11D", "12D", "10K", "11K",
    "11Z", "12Z", "13Z", "20Z", "1P", "1T", "1K", "1V",
    "4L", "6D", "9D", "Q", "K", "P",
)


def _has_valid_di_boundary(text: str, end_pos: int) -> bool:
    """Checks that a matched value ends at EOS, a control separator, or a known DI."""
    if end_pos >= len(text):
        return True
    rest = text[end_pos:]
    if rest[0] in ("\x1d", "\x1e", "\x04"):
        return True
    return any(rest.startswith(di) for di in _TRAILING_DIS)


def _fallback_match_in_raw_barcode(
    conn: sqlite3.Connection, sanitized_text: str
) -> Optional[Tuple[sqlite3.Row, str]]:
    """
    Fallback matcher for unseparated 2D barcodes (e.g. when a USB scanner strips GS/RS
    control characters and an MPN contains a single-letter DI like 'K' or 'Q').

    Searches for DI-prefixed MPNs ('1P<mpn>') and Supplier PNs ('30P<spn>', '06P<spn>',
    '05P<spn>') against existing database records, requiring a valid DI boundary and
    preferring the longest match.
    """
    upper_text = sanitized_text.upper()
    compact_upper = (
        upper_text.replace("\x1d", "")
        .replace("\x1e", "")
        .replace("\x04", "")
    )

    cursor = conn.execute("SELECT * FROM components;")
    best_row: Optional[sqlite3.Row] = None
    best_len = 0
    best_method = ""

    def find_bounded(haystack: str, needle: str) -> bool:
        start = 0
        while True:
            pos = haystack.find(needle, start)
            if pos == -1:
                return False
            if _has_valid_di_boundary(haystack, pos + len(needle)):
                return True
            start = pos + 1

    for row in cursor.fetchall():
        mpn = (row["mpn"] or "").strip()
        spn = (row["supplier_pn"] or "").strip()

        if len(mpn) >= 3:
            needle = f"1P{mpn.upper()}"
            if (find_bounded(upper_text, needle) or find_bounded(compact_upper, needle)) and len(mpn) > best_len:
                best_row = row
                best_len = len(mpn)
                best_method = "barcode_raw_mpn"

        if len(spn) >= 3:
            spn_upper = spn.upper()
            matched_spn = any(
                find_bounded(upper_text, f"{prefix}{spn_upper}")
                or find_bounded(compact_upper, f"{prefix}{spn_upper}")
                for prefix in ("30P", "06P", "05P")
            )
            if matched_spn and len(spn) > best_len:
                best_row = row
                best_len = len(spn)
                best_method = "barcode_raw_supplier_pn"

    if best_row is not None:
        return best_row, best_method
    return None


def lookup_components(
    conn: sqlite3.Connection, raw_input: str
) -> Tuple[List[sqlite3.Row], Dict[str, Any], str]:
    """
    Looks up one or more components in the database from a scanned 2D/1D barcode,
    exact or partial MPN / Supplier PN / description, or numeric index ('42' or '#42').

    Returns:
        (matching_rows, parsed_barcode_dict, match_method)
    """
    sanitized = scanner.sanitize_barcode_text(raw_input)
    stripped = sanitized.strip()
    if not stripped:
        return [], {}, "empty"

    parsed: Dict[str, Any] = {}
    is_structured = _looks_like_structured_barcode(sanitized)

    # 1. If input looks like a structured 2D barcode, parse ANSI MH10.8.2 fields first
    if is_structured:
        parsed = scanner.parse_barcode_text(sanitized)
        mpn = (parsed.get("mpn") or "").strip()
        spn = (parsed.get("supplier_pn") or "").strip()
        cpn = (parsed.get("customer_pn") or "").strip()

        if mpn:
            comp = db.get_component_by_mpn(conn, mpn) or db.get_component_by_mpn(
                conn, mpn, case_insensitive=True
            )
            if comp:
                return [comp], parsed, "mpn"

        if spn:
            comp = db.get_component_by_supplier_pn(
                conn, spn
            ) or db.get_component_by_supplier_pn(conn, spn, case_insensitive=True)
            if comp:
                return [comp], parsed, "supplier_pn"

        if cpn:
            comp = (
                db.get_component_by_supplier_pn(conn, cpn, case_insensitive=True)
                or db.get_component_by_mpn(conn, cpn, case_insensitive=True)
            )
            if comp:
                return [comp], parsed, "customer_pn"

    # 2. Direct lookup by raw string as MPN or Supplier PN (handles 1D barcodes & manual queries)
    comp = db.get_component_by_mpn(conn, stripped) or db.get_component_by_mpn(
        conn, stripped, case_insensitive=True
    )
    if comp:
        return [comp], parsed, "direct_mpn"

    comp = db.get_component_by_supplier_pn(
        conn, stripped
    ) or db.get_component_by_supplier_pn(conn, stripped, case_insensitive=True)
    if comp:
        return [comp], parsed, "direct_supplier_pn"

    # 3. DI-prefixed raw barcode fallback for unseparated 2D barcodes with DI chars inside MPN
    if is_structured:
        fallback = _fallback_match_in_raw_barcode(conn, sanitized)
        if fallback:
            return [fallback[0]], parsed, fallback[1]

    # 4. Direct lookup by numeric ID (e.g. '42' or '#42') after MPN/SPN checks
    id_candidate = stripped[1:] if stripped.startswith("#") else stripped
    if id_candidate.isdigit():
        comp = db.get_component_by_id(conn, int(id_candidate))
        if comp:
            return [comp], parsed, "id"

    # 5. Partial match fallback for manual queries (never on full structured 2D barcodes)
    if not is_structured:
        partial_matches = db.search_components_partial(conn, stripped)
        if partial_matches:
            return partial_matches, parsed, "partial"

    return [], parsed, "not_found"


def lookup_component(
    conn: sqlite3.Connection, raw_input: str
) -> Tuple[Optional[sqlite3.Row], Dict[str, Any], str]:
    """
    Convenience wrapper returning a single matched component (or None if 0 or multiple).
    """
    matches, parsed, method = lookup_components(conn, raw_input)
    if len(matches) == 1:
        return matches[0], parsed, method
    return None, parsed, method


def format_component_result(
    comp: sqlite3.Row,
    use_color: bool = True,
    show_banner: bool = True,
    already_scanned: bool = False,
    session_seen: Optional[int] = None,
    total_count: Optional[int] = None,
    recent_scans: Optional[List[str]] = None,
) -> str:
    """Formats a matched component for prominent terminal display."""
    lines: List[str] = []
    divider = "=" * 64

    lines.append(_style(divider, COLOR_GREEN, use_color))
    if show_banner:
        big = render_big_index(comp["id"])
        lines.append("")
        for row_line in big.splitlines():
            lines.append("  " + _style(row_line, COLOR_BOLD + COLOR_GREEN, use_color))
        lines.append("")
    else:
        lines.append(
            _style(f"  COMPONENT INDEX: #{comp['id']}", COLOR_BOLD + COLOR_GREEN, use_color)
        )

    lines.append(_style(divider, COLOR_GREEN, use_color))

    if already_scanned:
        lines.append(
            _style(
                "  [!] Already scanned earlier in this session.",
                COLOR_BOLD + COLOR_YELLOW,
                use_color,
            )
        )

    details = [
        ("Index (ID)", f"#{comp['id']}"),
        ("MPN", comp["mpn"] or "-"),
        ("Supplier PN", comp["supplier_pn"] or "-"),
        ("Type", comp["type"] or "-"),
        ("Manufacturer", comp["manufacturer"] or "-"),
        ("Description", comp["description"] or "-"),
        ("Quantity", str(comp["quantity"])),
        ("Location", comp["location"] or "(not set)"),
    ]
    for label, val in details:
        label_fmt = _style(f"{label:>14}:", COLOR_BOLD, use_color)
        lines.append(f"  {label_fmt} {val}")

    if session_seen is not None and total_count is not None:
        lines.append("")
        progress = f"  Session progress: {session_seen} / {total_count} unique component(s) scanned"
        lines.append(_style(progress, COLOR_CYAN, use_color))

    if recent_scans:
        lines.append(_style("  Recent scans:", COLOR_DIM, use_color))
        for entry in recent_scans[-5:]:
            lines.append(_style(f"    {entry}", COLOR_DIM, use_color))

    return "\n".join(lines)


def format_multiple_matches(
    matches: List[sqlite3.Row],
    query: str,
    use_color: bool = True,
    session_seen: Optional[int] = None,
    total_count: Optional[int] = None,
    recent_scans: Optional[List[str]] = None,
) -> str:
    """Formats a table of multiple partial matches with their cache indices."""
    lines: List[str] = []
    divider = "=" * 64

    lines.append(_style(divider, COLOR_CYAN, use_color))
    lines.append(
        _style(
            f"  MULTIPLE MATCHES ({len(matches)}) for '{query.strip()}'",
            COLOR_BOLD + COLOR_CYAN,
            use_color,
        )
    )
    lines.append(_style(divider, COLOR_CYAN, use_color))

    # Build aligned rows with compact description preview
    rows_data = []
    for row in matches:
        desc = (row["description"] or "").strip()
        if len(desc) > 48:
            desc = desc[:45] + "..."
        rows_data.append((
            f"#{row['id']}",
            row["mpn"] or "-",
            row["supplier_pn"] or "-",
            row["type"] or "-",
            str(row["quantity"]),
            desc,
        ))

    headers = ("Index", "MPN", "Supplier PN", "Type", "Qty", "Description")
    widths = [len(h) for h in headers]
    for r in rows_data:
        for i, val in enumerate(r):
            widths[i] = max(widths[i], len(val))

    header_line = "  " + " | ".join(f"{h:<{widths[i]}}" for i, h in enumerate(headers))
    sep_line = "  " + "-+-".join("-" * w for w in widths)
    lines.append(_style(header_line, COLOR_BOLD, use_color))
    lines.append(sep_line)

    for r in rows_data:
        idx_col = _style(f"{r[0]:<{widths[0]}}", COLOR_BOLD + COLOR_GREEN, use_color)
        rest = " | ".join(f"{r[i]:<{widths[i]}}" for i in range(1, len(r)))
        lines.append(f"  {idx_col} | {rest}")

    lines.append("")
    lines.append(
        _style(
            "  Tip: Press '/' to refine your search or enter #<ID> to select a component.",
            COLOR_YELLOW,
            use_color,
        )
    )

    if session_seen is not None and total_count is not None:
        lines.append("")
        progress = f"  Session progress: {session_seen} / {total_count} unique component(s) scanned"
        lines.append(_style(progress, COLOR_CYAN, use_color))

    if recent_scans:
        lines.append(_style("  Recent scans:", COLOR_DIM, use_color))
        for entry in recent_scans[-5:]:
            lines.append(_style(f"    {entry}", COLOR_DIM, use_color))

    return "\n".join(lines)


def format_not_found_result(
    parsed: Dict[str, Any],
    raw_input: str,
    use_color: bool = True,
    session_seen: Optional[int] = None,
    total_count: Optional[int] = None,
    recent_scans: Optional[List[str]] = None,
) -> str:
    """Formats a clear error card when a scanned component is not in the database."""
    lines: List[str] = []
    divider = "=" * 64

    lines.append(_style(divider, COLOR_RED, use_color))
    lines.append(
        _style("  NOT FOUND IN COMPONENT CACHE", COLOR_BOLD + COLOR_RED, use_color)
    )
    lines.append(_style(divider, COLOR_RED, use_color))

    mpn = parsed.get("mpn")
    spn = parsed.get("supplier_pn")
    cpn = parsed.get("customer_pn")

    if mpn or spn or cpn:
        if mpn:
            lines.append(f"  Parsed MPN:         {mpn}")
        if spn:
            lines.append(f"  Parsed Supplier PN: {spn}")
        if cpn and cpn != spn:
            lines.append(f"  Parsed Customer PN: {cpn}")
    else:
        preview = raw_input.strip()
        if len(preview) > 80:
            preview = preview[:77] + "..."
        lines.append(f"  Input: {preview}")

    lines.append("")
    lines.append(
        _style(
            "  Tip: To add new components, run 'cc usb-scan' and 'cc apply diff.json'.",
            COLOR_YELLOW,
            use_color,
        )
    )

    if session_seen is not None and total_count is not None:
        lines.append("")
        progress = f"  Session progress: {session_seen} / {total_count} unique component(s) scanned"
        lines.append(_style(progress, COLOR_CYAN, use_color))

    if recent_scans:
        lines.append(_style("  Recent scans:", COLOR_DIM, use_color))
        for entry in recent_scans[-5:]:
            lines.append(_style(f"    {entry}", COLOR_DIM, use_color))

    return "\n".join(lines)


def read_scanner_line(prompt: str) -> Optional[str]:
    """
    Reads a single barcode line from a USB scanner (or stdin).

    Uses getpass.getpass() on interactive TTYs so raw scanner control characters
    (RS/GS/EOT mapped to F-keys or arrow keys) do not visually corrupt the terminal.
    Falls back to sys.stdin.readline() when stdin is piped/non-interactive.
    """
    try:
        if sys.stdin.isatty():
            return getpass.getpass(prompt)
        line = sys.stdin.readline()
        if line == "":
            return None
        return line.rstrip("\r\n")
    except (KeyboardInterrupt, EOFError):
        return None


def read_manual_search_line(prompt: str) -> Optional[str]:
    """Reads a visible search query line (with normal echo and editing)."""
    try:
        if sys.stdin.isatty():
            return input(prompt)
        line = sys.stdin.readline()
        if line == "":
            return None
        return line.rstrip("\r\n")
    except (KeyboardInterrupt, EOFError):
        return None


def _clear_terminal() -> None:
    """Clears the terminal screen and moves the cursor to the top-left."""
    sys.stdout.write("\033[2J\033[H")
    sys.stdout.flush()


def run_interactive_lookup(
    conn: sqlite3.Connection,
    db_path: Path,
    clear_screen: bool = True,
    show_banner: bool = True,
    bell: bool = True,
) -> None:
    """
    Runs a continuous USB scanner lookup loop. Scans each DigiKey 2D DataMatrix
    (or 1D barcode / MPN) and immediately displays the component's database index
    and metadata without modifying the database.
    """
    is_tty = sys.stdout.isatty()
    use_color = is_tty
    should_clear = clear_screen and is_tty
    total_count = db.count_components(conn)

    if should_clear:
        _clear_terminal()

    print("=" * 64)
    print("  COMPONENT CACHE - INDEX LOOKUP (USB SCANNER MODE)")
    print("=" * 64)
    print(f"  Database: {db_path} ({total_count} component(s))")
    print("  Scan a 2D DataMatrix barcode, or press '/' + Enter to search manually")
    print("  by partial MPN, Supplier PN, description, or #ID.")
    print("  Press Enter on an empty line or Ctrl+C to quit.")
    print("=" * 64)
    print()

    seen_ids = set()
    recent_scans: List[str] = []
    not_found_items: List[str] = []
    total_scans = 0

    while True:
        raw_text = read_scanner_line(
            "Scan barcode (or '/' to search manually, Enter to quit): "
        )
        if raw_text is None or not raw_text.strip():
            break

        if raw_text.strip() in ("/", "?"):
            raw_text = read_manual_search_line(
                "Manual search (partial MPN, Supplier PN, description, or #ID): "
            )
            if raw_text is None or not raw_text.strip():
                continue

        total_scans += 1
        matches, parsed, _ = lookup_components(conn, raw_text)

        if should_clear:
            _clear_terminal()

        if len(matches) == 1:
            comp = matches[0]
            comp_id = comp["id"]
            already_scanned = comp_id in seen_ids
            seen_ids.add(comp_id)

            summary_label = f"#{comp_id:<4} {comp['mpn'] or comp['supplier_pn'] or ''} ({comp['type'] or 'Unknown'})"
            recent_scans.append(summary_label)

            print(
                format_component_result(
                    comp,
                    use_color=use_color,
                    show_banner=show_banner,
                    already_scanned=already_scanned,
                    session_seen=len(seen_ids),
                    total_count=total_count,
                    recent_scans=recent_scans,
                )
            )
        elif len(matches) > 1:
            print(
                format_multiple_matches(
                    matches,
                    raw_text,
                    use_color=use_color,
                    session_seen=len(seen_ids),
                    total_count=total_count,
                    recent_scans=recent_scans,
                )
            )
        else:
            if bell and is_tty:
                sys.stdout.write("\a")
                sys.stdout.flush()

            mpn = parsed.get("mpn")
            spn = parsed.get("supplier_pn")
            if mpn and spn:
                ident = f"{mpn} ({spn})"
            else:
                ident = mpn or spn or raw_text.strip()[:40]
            not_found_items.append(ident)
            recent_scans.append(f"[NOT FOUND] {ident}")

            print(
                format_not_found_result(
                    parsed,
                    raw_text,
                    use_color=use_color,
                    session_seen=len(seen_ids),
                    total_count=total_count,
                    recent_scans=recent_scans,
                )
            )

        print()

    # Session summary on exit
    print("\n" + "=" * 64)
    print("  Lookup Session Summary")
    print("=" * 64)
    print(f"  Total scans:       {total_scans}")
    print(f"  Unique found:      {len(seen_ids)} / {total_count}")
    print(f"  Not found:         {len(not_found_items)}")
    if not_found_items:
        print("  Unmatched scans:")
        for item in not_found_items:
            print(f"    - {item}")
    print("=" * 64)
