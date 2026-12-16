"""Shared helpers for pdf-sch-converter scripts.

All paths are resolved from this file so scripts work from any cwd.
Only the Python standard library is used. PyMuPDF is an optional enhancer.
Terminology: scope / out-of-scope (no other wording is used in outputs).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import zlib
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
REFERENCES_DIR = SKILL_DIR / "references"
FIXTURES_DIR = SKILL_DIR / "fixtures"
TESTS_DIR = SKILL_DIR / "tests"

RULE_VERSION = "scope-rules-v3"
SCOPE_VERSION = "v0.3-13"
# Multi-page PDFs: every page is an independent schematic sheet of one project.
# The cap keeps a hostile/gigantic PDF from exhausting the pipeline.
MAX_PAGES = 16
DESIGNATOR_PATTERN = r"^(LED|J|P|[RCUDLQ])\d+$"
VALUE_PATTERNS = {
    "resistor": r"^\d+(\.\d+)?[kKmMrR]?$",
    "capacitor": r"^\d+(\.\d+)?[pnuμµ]?[Ff]?$",
    "inductor": r"^\d+(\.\d+)?[pnuμµm]?[Hh]$",
}
DESIGNATOR_RE = re.compile(DESIGNATOR_PATTERN, re.IGNORECASE)
VALUE_RES = {k: re.compile(v) for k, v in VALUE_PATTERNS.items()}
NC_TOLERANCE_UNITS = 1.0
GRID_UNITS = 10

PREFIX_CLASS = {
    "R": "resistor",
    "C": "capacitor",
    "L": "inductor",
    "D": "diode",
    "LED": "led",
    "U": "ic",
    "Q": "transistor",
    "J": "connector",
    "P": "connector",
}


def dump_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def fail(message, code=2, extra=None):
    payload = {"ok": False, "error": str(message)}
    if extra:
        payload.update(extra)
    emit(payload)
    sys.exit(code)


def resolve_input(path):
    path = Path(path)
    if path.is_absolute():
        return path.resolve()
    return (Path.cwd() / path).resolve()


def resolve_output(path):
    path = Path(path)
    if path.is_absolute():
        return path.resolve()
    return (SKILL_DIR / path).resolve()


def rel_path(path):
    """Return a skill-relative POSIX path so emitted evidence has no drive letter."""
    if not path:
        return ""
    candidate = Path(path)
    try:
        return candidate.resolve().relative_to(SKILL_DIR).as_posix()
    except ValueError:
        return str(path)


def norm_designator(text):
    value = (text or "").strip().upper()
    return value if DESIGNATOR_RE.match(value) else None


def prefix_class(designator):
    value = (designator or "").upper()
    for key in ("LED", "R", "C", "L", "D", "U", "Q", "J", "P"):
        if value.startswith(key):
            return PREFIX_CLASS[key]
    return None


def class_from_outline(signature):
    try:
        data = load_json(REFERENCES_DIR / "symbol-table.json")
    except (OSError, ValueError):
        return None
    return data.get("outline_class_map", {}).get(signature)


def symbol_table_lookup(symbol_class, pin_count):
    data = load_json(REFERENCES_DIR / "symbol-table.json")
    for row in data["symbols"]:
        if row["symbol_class"] == symbol_class and row["pin_count"] == pin_count:
            return row
    return None


def symbol_table_coverage():
    data = load_json(REFERENCES_DIR / "symbol-table.json")
    return [
        {"symbol_class": row["symbol_class"], "pin_count": row["pin_count"]}
        for row in data["symbols"]
    ]


# ---------------------------------------------------------------------------
# CLI discovery (shared by probe_env / symbol_resolve / cli_bridge)
# ---------------------------------------------------------------------------

# Single source of truth for the minimum desktop client version that exposes the
# Source API write path used by the cli-source backend. Never duplicate this
# number in other modules.
MIN_CLIENT_VERSION = (4, 1, 118)


def discover_cli_info():
    """Locate the JLCEDA/EasyEDA Pro CLI executable and say how it was found.

    Returns {"executable": abs path or "", "command": basename without .exe,
    "source": one of env_override|PATH|ProgramFiles|ProgramFiles(x86)|
    LOCALAPPDATA|macos_app|home_bin|not_found}. When LCEDA_PRO_CLI /
    EASYEDA_PRO_CLI is set the override is authoritative: a bad override yields
    not_found instead of silently falling through to another installation.
    """
    override = os.environ.get("LCEDA_PRO_CLI") or os.environ.get("EASYEDA_PRO_CLI") or ""
    if override:
        candidate = Path(override)
        if candidate.is_file():
            resolved = candidate.resolve()
            return {"executable": str(resolved), "command": resolved.stem, "source": "env_override"}
        return {"executable": "", "command": "", "source": "not_found"}

    for name in ("lceda-pro", "easyeda-pro"):
        found = shutil.which(name)
        if found:
            resolved = Path(found).resolve()
            return {"executable": str(resolved), "command": resolved.stem, "source": "PATH"}

    candidates = []
    if os.name == "nt":
        for env_name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            root = os.environ.get(env_name, "")
            if not root:
                continue
            for name in ("lceda-pro", "easyeda-pro"):
                candidates.append((env_name, Path(root) / name / (name + ".exe")))
    else:
        for path in (
            Path("/Applications/lceda-pro.app/Contents/MacOS/lceda-pro"),
            Path("/Applications/easyeda-pro.app/Contents/MacOS/easyeda-pro"),
        ):
            candidates.append(("macos_app", path))
        for name in ("lceda-pro", "easyeda-pro"):
            candidates.append(("home_bin", Path.home() / ".local" / "bin" / name))
    for source, candidate in candidates:
        if candidate.is_file():
            resolved = candidate.resolve()
            return {"executable": str(resolved), "command": resolved.stem, "source": source}
    return {"executable": "", "command": "", "source": "not_found"}


def discover_cli():
    """Return the CLI executable path ("" when absent). Compatibility wrapper."""
    return discover_cli_info()["executable"]


# ---------------------------------------------------------------------------
# Path scrubbing: no drive-letter or install path may reach any evidence file
# ---------------------------------------------------------------------------

_URL_RE = re.compile(r"https?://[^\s\"'`<>|]+")
_DRIVE_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/][^\s\"'`<>|]*")


def scrub_paths(text):
    """Strip URLs and absolute paths from any text written to evidence.

    Order matters: literal replacements (skill dir, scripts dir, python) run
    BEFORE the drive-letter regex, because the regex stops at the first space
    and would otherwise truncate an install path that contains a space, leaving
    its tail behind in the output.
    """
    if text is None:
        return ""
    out = str(text)
    out = _URL_RE.sub("<url>", out)
    needles = [
        (str(SKILL_DIR), "<skill_dir>"),
        (str(SKILL_DIR).replace("\\", "\\\\"), "<skill_dir>"),
        (str(SKILL_DIR).replace("\\", "/"), "<skill_dir>"),
        (str(SCRIPTS_DIR), "<scripts_dir>"),
        (str(SCRIPTS_DIR).replace("\\", "\\\\"), "<scripts_dir>"),
        (str(SCRIPTS_DIR).replace("\\", "/"), "<scripts_dir>"),
        (sys.executable, "<python>"),
        (sys.executable.replace("\\", "\\\\"), "<python>"),
        (sys.executable.replace("\\", "/"), "<python>"),
    ]
    for needle, replacement in needles:
        if needle:
            out = out.replace(needle, replacement)
    out = _DRIVE_RE.sub("<path>", out)
    return out


# ---------------------------------------------------------------------------
# design_ir contract (single coordinate shape: {"x": n, "y": n})
# ---------------------------------------------------------------------------

IR_SCHEMA_VERSION = "1.1"
SYMBOL_CLASSES = (
    "resistor", "capacitor", "inductor", "diode", "led",
    "ic", "transistor", "connector", "unknown",
)


class IRContractError(ValueError):
    """Raised when design_ir.json violates the documented contract.

    Callers must treat this as a fatal program error (exit code 5): never
    degrade, never retry, never fall back to another backend.
    """


def position_xy(value, where):
    """Return (x, y) from an IR single-point coordinate. Dict shape only."""
    if not isinstance(value, dict):
        raise IRContractError(
            where + ": position must be an object with numeric x and y, got " + type(value).__name__
        )
    x = value.get("x")
    y = value.get("y")
    for key, item in (("x", x), ("y", y)):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise IRContractError(where + ": position." + key + " must be a number")
    return x, y


def _validate_point_list(points, where):
    if not isinstance(points, list) or len(points) < 2:
        raise IRContractError(where + ": points must be a list of at least 2 [x, y] pairs")
    for index, point in enumerate(points):
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise IRContractError(where + "[" + str(index) + "]: point must be [x, y]")
        for item in point:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise IRContractError(where + "[" + str(index) + "]: coordinates must be numbers")


def validate_ir(ir):
    """Assert the design_ir contract; raise IRContractError on any violation."""
    if not isinstance(ir, dict):
        raise IRContractError("design_ir must be a JSON object")
    components = ir.get("components")
    if not isinstance(components, list):
        raise IRContractError("components must be a list")
    seen_ids = {}
    for index, comp in enumerate(components):
        where = "components[" + str(index) + "]"
        if not isinstance(comp, dict):
            raise IRContractError(where + " must be an object")
        comp_id = comp.get("id")
        if not isinstance(comp_id, str) or not comp_id:
            raise IRContractError(where + ".id must be a non-empty string")
        if comp_id in seen_ids:
            raise IRContractError(where + ".id duplicates " + comp_id)
        if comp.get("symbol_class") not in SYMBOL_CLASSES:
            raise IRContractError(where + ".symbol_class invalid: " + repr(comp.get("symbol_class")))
        position_xy(comp.get("position"), where + ".position")
        pins = comp.get("pins")
        if not isinstance(pins, list):
            raise IRContractError(where + ".pins must be a list")
        pin_numbers = set()
        for pin_index, pin in enumerate(pins):
            pin_where = where + ".pins[" + str(pin_index) + "]"
            if not isinstance(pin, dict):
                raise IRContractError(pin_where + " must be an object")
            number = pin.get("number")
            if not isinstance(number, str) or not number:
                raise IRContractError(pin_where + ".number must be a non-empty string")
            position_xy(pin.get("position"), pin_where + ".position")
            pin_numbers.add(number)
        seen_ids[comp_id] = pin_numbers

    wires = ir.get("wires", [])
    if not isinstance(wires, list):
        raise IRContractError("wires must be a list")
    for index, wire in enumerate(wires):
        if not isinstance(wire, dict):
            raise IRContractError("wires[" + str(index) + "] must be an object")
        _validate_point_list(wire.get("points"), "wires[" + str(index) + "].points")

    netlabels = ir.get("netlabels", [])
    if not isinstance(netlabels, list):
        raise IRContractError("netlabels must be a list")
    for index, label in enumerate(netlabels):
        where = "netlabels[" + str(index) + "]"
        if not isinstance(label, dict):
            raise IRContractError(where + " must be an object")
        name = label.get("name")
        if not isinstance(name, str) or not name.strip():
            raise IRContractError(where + ".name must be a non-empty string")
        position_xy(label.get("position"), where + ".position")

    nets = ir.get("nets", [])
    if not isinstance(nets, list):
        raise IRContractError("nets must be a list")
    for index, net in enumerate(nets):
        where = "nets[" + str(index) + "]"
        if not isinstance(net, dict):
            raise IRContractError(where + " must be an object")
        members = net.get("members", [])
        if not isinstance(members, list):
            raise IRContractError(where + ".members must be a list")
        for member_index, member in enumerate(members):
            member_where = where + ".members[" + str(member_index) + "]"
            if not isinstance(member, dict):
                raise IRContractError(member_where + " must be an object")
            component_id = member.get("component_id")
            if component_id not in seen_ids:
                raise IRContractError(member_where + ".component_id unknown: " + repr(component_id))
            pin = member.get("pin")
            if pin not in seen_ids[component_id]:
                raise IRContractError(
                    member_where + ".pin " + repr(pin) + " not in component " + str(component_id)
                )
    return None


# ---------------------------------------------------------------------------
# Minimal PDF inspection and extraction (stdlib fallback)
# ---------------------------------------------------------------------------


_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.DOTALL)
_PAGE_RE = re.compile(rb"/Type\s*/Page\b")
_MEDIABOX_RE = re.compile(rb"/MediaBox\s*\[([^\]]+)\]")
_NUMBER_RE = re.compile(rb"[-+]?\d+(?:\.\d+)?")
_TOKEN_RE = re.compile(
    rb"\((?:\\.|[^\\)])*\)|<[0-9A-Fa-f\s]+>|/[A-Za-z0-9*+.\-]+|"
    rb"[-+]?\d+(?:\.\d+)?|[A-Za-z*+.\-]+|\[|\]"
)


def _decode_pdf_string(raw):
    out = bytearray()
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == 0x5C and i + 1 < len(raw):
            nxt = raw[i + 1]
            mapping = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
            if 0x30 <= nxt <= 0x37:
                octal = raw[i + 1 : i + 4]
                match = re.match(rb"[0-7]{1,3}", octal)
                out.append(int(match.group(0), 8) & 0xFF)
                i += 1 + len(match.group(0))
                continue
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return out.decode("latin-1")


def _content_streams(data):
    streams = []
    for match in _STREAM_RE.finditer(data):
        chunk = match.group(1)
        before = data[max(0, match.start() - 300) : match.start()]
        if b"FlateDecode" in before:
            try:
                chunk = zlib.decompressobj().decompress(chunk)
            except zlib.error:
                continue
        # Skip font programs / CMaps, which are not page content streams.
        if chunk[:4] == b"\x00\x01\x00\x00" or b"begincmap" in chunk[:200]:
            continue
        streams.append(chunk)
    return streams


def _pymupdf_page_facts(path):
    """Per-page facts through PyMuPDF when the optional dependency is present."""
    import pymupdf  # type: ignore

    doc = pymupdf.open(str(path))
    facts = []
    try:
        for index, page in enumerate(doc, 1):
            text = page.get_text().strip()
            facts.append(
                {
                    "page": index,
                    "text_chars": len(text),
                    "vector_items": len(page.get_drawings()),
                    "image_items": len(page.get_images()),
                    "rotated": bool(page.rotation % 360) if page.rotation else False,
                    "width": round(float(page.rect.width), 3),
                    "height": round(float(page.rect.height), 3),
                }
            )
    finally:
        doc.close()
    return facts


def inspect_pdf(path):
    """File-level facts, independent of any optional PDF library."""
    path = resolve_input(path)
    result = {
        "file": path.name,
        "exists": path.exists(),
        "header_ok": False,
        "eof_ok": False,
        "encrypted": False,
        "pages": 0,
        "text_operators": 0,
        "vector_operators": 0,
        "image_operators": 0,
        "media_box": [0.0, 0.0, 595.0, 842.0],
        "page_facts": [],
    }
    if not path.exists():
        return result
    data = path.read_bytes()
    result["header_ok"] = data.startswith(b"%PDF-")
    result["eof_ok"] = b"%%EOF" in data[-4096:]
    result["encrypted"] = b"/Encrypt" in data
    result["pages"] = len(_PAGE_RE.findall(data))
    box = _MEDIABOX_RE.search(data)
    if box:
        numbers = [float(n) for n in _NUMBER_RE.findall(box.group(1))]
        if len(numbers) == 4:
            result["media_box"] = numbers
    facts = []
    if result["header_ok"] and result["eof_ok"]:
        try:
            facts = _pymupdf_page_facts(path)
        except Exception:
            facts = []
    if facts:
        result["page_facts"] = facts
        result["pages"] = len(facts)
        result["text_operators"] = sum(row["text_chars"] for row in facts)
        result["vector_operators"] = sum(row["vector_items"] for row in facts)
        result["image_operators"] = sum(row["image_items"] for row in facts)
        if facts and facts[0].get("width") and facts[0].get("height"):
            result["media_box"] = [0.0, 0.0, facts[0]["width"], facts[0]["height"]]
    else:
        for chunk in _content_streams(data):
            result["text_operators"] += len(re.findall(rb"\bBT\b", chunk))
            result["text_operators"] += len(re.findall(rb"\bTj\b|\bTJ\b", chunk))
            result["vector_operators"] += len(re.findall(rb"\b(re|m|l|c|S|s|f|F|f\*)\b", chunk))
            result["image_operators"] += len(re.findall(rb"\bDo\b", chunk))
        # Stream counting cannot attribute operators to pages; report the totals
        # only and leave per-page facts empty (never invent them).
    result["corrupt"] = (not result["header_ok"]) or (not result["eof_ok"])
    result["image_only"] = result["image_operators"] > 0 and result["text_operators"] == 0
    return result


def _simple_extract(path):
    """Extract text spans and vector primitives from simple vector PDFs."""
    info = inspect_pdf(path)
    data = resolve_input(path).read_bytes()
    page_h = info["media_box"][3]
    spans, vectors = [], []
    for chunk in _content_streams(data):
        tokens = _TOKEN_RE.findall(chunk)
        in_text = False
        x = y = size = 0.0
        font = "Helvetica"
        pending_numbers = []
        current_path = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok == b"BT":
                in_text = True
                x = y = 0.0
                pending_numbers = []
                i += 1
                continue
            if tok == b"ET":
                in_text = False
                i += 1
                continue
            if in_text:
                if tok == b"Tf":
                    if len(pending_numbers) >= 1:
                        size = float(pending_numbers[-1])
                    if i >= 1 and tokens[i - 1].startswith(b"/"):
                        font = tokens[i - 1][1:].decode("latin-1")
                    pending_numbers = []
                elif tok == b"Td" or tok == b"TD":
                    if len(pending_numbers) >= 2:
                        x += float(pending_numbers[-2])
                        y += float(pending_numbers[-1])
                    pending_numbers = []
                elif tok == b"Tm":
                    if len(pending_numbers) >= 6:
                        x = float(pending_numbers[-2])
                        y = float(pending_numbers[-1])
                    pending_numbers = []
                elif tok == b"Tj":
                    if i >= 1 and tokens[i - 1].startswith(b"("):
                        text = _decode_pdf_string(tokens[i - 1][1:-1])
                        if text.strip():
                            width = len(text) * size * 0.52
                            spans.append(
                                {
                                    "text": text,
                                    "bbox": [round(x, 3), round(page_h - y - size, 3), round(x + width, 3), round(page_h - y, 3)],
                                    "size": round(size, 3),
                                    "font": font,
                                    "page": 1,
                                }
                            )
                    pending_numbers = []
                elif tok == b"TJ":
                    parts = []
                    j = i - 1
                    while j >= 0 and tokens[j] != b"BT":
                        if isinstance(tokens[j], bytes) and tokens[j].startswith(b"("):
                            parts.append(_decode_pdf_string(tokens[j][1:-1]))
                        if tokens[j] == b"Td" or tokens[j] == b"Tm":
                            break
                        j -= 1
                    text = "".join(reversed(parts)).strip()
                    if text:
                        width = len(text) * size * 0.52
                        spans.append(
                            {
                                "text": text,
                                "bbox": [round(x, 3), round(page_h - y - size, 3), round(x + width, 3), round(page_h - y, 3)],
                                "size": round(size, 3),
                                "font": font,
                                "page": 1,
                            }
                        )
                    pending_numbers = []
                elif re.match(rb"^[-+]?\d", tok):
                    pending_numbers.append(float(tok))
                else:
                    if tok not in (b"Tf", b"Td", b"TD", b"Tm", b"Tj", b"TJ"):
                        pending_numbers = []
                i += 1
                continue
            if re.match(rb"^[-+]?\d", tok):
                pending_numbers.append(float(tok))
                i += 1
                continue
            if tok == b"re" and len(pending_numbers) >= 4:
                x0, y0, w, h = pending_numbers[-4:]
                pts = [[x0, page_h - y0], [x0 + w, page_h - y0], [x0 + w, page_h - (y0 + h)], [x0, page_h - (y0 + h)]]
                kind = "dot" if w <= 6 and h <= 6 else "rect"
                vectors.append({"kind": kind, "points": pts, "page": 1, "closed": True, "filled": False})
                pending_numbers = []
            elif tok == b"m" and len(pending_numbers) >= 2:
                current_path = [[pending_numbers[-2], page_h - pending_numbers[-1]]]
                pending_numbers = []
            elif tok == b"l" and len(pending_numbers) >= 2:
                if current_path:
                    current_path.append([pending_numbers[-2], page_h - pending_numbers[-1]])
                pending_numbers = []
            elif tok == b"c" and len(pending_numbers) >= 6:
                if current_path:
                    current_path.append([pending_numbers[-2], page_h - pending_numbers[-1]])
                vectors.append({"kind": "curve", "points": list(current_path), "page": 1, "closed": False, "filled": False})
                pending_numbers = []
            elif tok in (b"S", b"s"):
                for a, b in zip(current_path, current_path[1:]):
                    vectors.append({"kind": "segment", "points": [list(a), list(b)], "page": 1, "closed": False, "filled": False})
                current_path = []
                pending_numbers = []
            elif tok in (b"f", b"F", b"f*"):
                if len(current_path) >= 3:
                    vectors.append({"kind": "polygon", "points": list(current_path), "page": 1, "closed": True, "filled": True})
                current_path = []
                pending_numbers = []
            else:
                pending_numbers = []
            i += 1
    return spans, vectors, "stdlib-simple-pdf-v1"


def _pymupdf_extract(path):
    import pymupdf  # type: ignore

    doc = pymupdf.open(str(resolve_input(path)))
    spans, vectors = [], []

    def sch_point(x, y, matrix):
        if matrix is not None:
            pt = pymupdf.Point(x, y) * matrix
            return [round(pt.x, 3), round(pt.y, 3)]
        return [round(float(x), 3), round(float(y), 3)]

    def path_points(items, matrix):
        points = []
        for item in items:
            op = item[0]
            if op == "l":
                a = sch_point(item[1].x, item[1].y, matrix)
                b = sch_point(item[2].x, item[2].y, matrix)
                if not points or points[-1] != a:
                    points.append(list(a))
                points.append(list(b))
            elif op == "re":
                r = item[1]
                corners = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)]
                pts = [sch_point(x, y, matrix) for x, y in corners]
                if not points:
                    points.extend(pts)
                else:
                    points.extend(pts)
            elif op == "c":
                for q in (item[1], item[2], item[3], item[4]):
                    pt = sch_point(q.x, q.y, matrix)
                    if not points or points[-1] != pt:
                        points.append(pt)
            elif op == "qu":
                quad = item[1]
                for q in (quad.ul, quad.ur, quad.lr, quad.ll):
                    pt = sch_point(q.x, q.y, matrix)
                    if not points or points[-1] != pt:
                        points.append(pt)
        return points

    try:
        for page_index, page in enumerate(doc, 1):
            matrix = page.rotation_matrix if (page.rotation or 0) % 360 else None
            for block in page.get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = span.get("text", "")
                        if not text.strip():
                            continue
                        x0, y0, x1, y1 = span["bbox"]
                        if matrix is not None:
                            rect = pymupdf.Rect(x0, y0, x1, y1) * matrix
                            x0, y0, x1, y1 = rect.x0, rect.y0, rect.x1, rect.y1
                        spans.append(
                            {
                                "text": text,
                                "bbox": [
                                    round(float(x0), 3), round(float(y0), 3),
                                    round(float(x1), 3), round(float(y1), 3),
                                ],
                                "size": round(float(span.get("size", 0.0)), 3),
                                "font": span.get("font", ""),
                                "page": page_index,
                            }
                        )
            for drawing in page.get_drawings():
                items = drawing.get("items") or []
                if not items:
                    continue
                kind_type = drawing.get("type", "s")
                fill = drawing.get("fill")
                filled = kind_type in ("f", "f*") or (fill is not None and kind_type not in ("s", "fs"))
                if filled:
                    if len(items) == 1 and items[0][0] == "re":
                        r = items[0][1]
                        pts = path_points(items, matrix)[:4]
                        kind = "dot" if (abs(r.width) <= 6 and abs(r.height) <= 6) else "rect"
                        vectors.append({"kind": kind, "points": pts, "page": page_index,
                                        "closed": True, "filled": True})
                        continue
                    pts = path_points(items, matrix)
                    if len(pts) > 1 and pts[0] == pts[-1]:
                        pts = pts[:-1]
                    if len(pts) >= 3:
                        vectors.append({"kind": "polygon", "points": pts, "page": page_index,
                                        "closed": True, "filled": True})
                    elif len(pts) == 2:
                        vectors.append({"kind": "segment", "points": pts, "page": page_index,
                                        "closed": False, "filled": True})
                    continue
                if len(items) == 1 and items[0][0] == "re":
                    r = items[0][1]
                    pts = path_points(items, matrix)[:4]
                    kind = "dot" if (abs(r.width) <= 6 and abs(r.height) <= 6) else "rect"
                    vectors.append({"kind": kind, "points": pts, "page": page_index,
                                    "closed": True, "filled": False})
                    continue
                if any(item[0] == "c" for item in items):
                    pts = path_points(items, matrix)
                    vectors.append({"kind": "curve", "points": pts, "page": page_index,
                                    "closed": bool(drawing.get("closePath")), "filled": False})
                    continue
                chain = []
                for item in items:
                    if item[0] != "l":
                        continue
                    a = sch_point(item[1].x, item[1].y, matrix)
                    b = sch_point(item[2].x, item[2].y, matrix)
                    if chain and chain[-1] == a:
                        chain.append(b)
                    else:
                        if len(chain) >= 2:
                            for point_a, point_b in zip(chain, chain[1:]):
                                vectors.append({"kind": "segment", "points": [point_a, point_b],
                                                "page": page_index, "closed": False, "filled": False})
                        chain = [a, b]
                if len(chain) >= 2:
                    for point_a, point_b in zip(chain, chain[1:]):
                        vectors.append({"kind": "segment", "points": [point_a, point_b],
                                        "page": page_index, "closed": False, "filled": False})
    finally:
        doc.close()
    version = getattr(pymupdf, "__version__", "unknown")
    return spans, vectors, "pymupdf-" + str(version)


def extract_pdf(path):
    info = inspect_pdf(path)
    try:
        spans, vectors, extractor = _pymupdf_extract(path)
    except ImportError:
        spans, vectors, extractor = _simple_extract(path)
    except Exception:
        spans, vectors, extractor = _simple_extract(path)
    return {
        "schema_version": "1.0",
        "source": {"file": resolve_input(path).name, "pages": info["pages"]},
        "extractor": extractor,
        "pages": info["pages"],
        "encrypted": info["encrypted"],
        "image_only": info["image_only"],
        "file_checks": info,
        "text_spans": spans,
        "vector_paths": vectors,
    }
