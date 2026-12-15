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

RULE_VERSION = "scope-rules-v2"
SCOPE_VERSION = "v0.2-13"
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
# CLI discovery (shared by probe_env / symbol_resolve)
# ---------------------------------------------------------------------------


def discover_cli():
    """Return the JLCEDA/EasyEDA Pro CLI executable path without requiring PATH.

    Order: explicit override -> PATH -> platform install locations. Returns ""
    when nothing is installed. Callers then fall back to eprj3-direct/ir-only.
    """
    override = os.environ.get("LCEDA_PRO_CLI") or os.environ.get("EASYEDA_PRO_CLI") or ""
    if override and Path(override).is_file():
        return str(Path(override).resolve())

    for name in ("lceda-pro", "easyeda-pro"):
        found = shutil.which(name)
        if found:
            return found

    candidates = []
    if os.name == "nt":
        roots = [
            os.environ.get("ProgramFiles", ""),
            os.environ.get("ProgramFiles(x86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for root in roots:
            for name in ("lceda-pro", "easyeda-pro"):
                candidates.append(Path(root) / name / (name + ".exe"))
    else:
        candidates += [
            Path("/Applications/lceda-pro.app/Contents/MacOS/lceda-pro"),
            Path("/Applications/easyeda-pro.app/Contents/MacOS/easyeda-pro"),
            Path.home() / ".local" / "bin" / "lceda-pro",
            Path.home() / ".local" / "bin" / "easyeda-pro",
        ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate.resolve())
    return ""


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
                chunk = zlib.decompress(chunk)
            except zlib.error:
                continue
        streams.append(chunk)
    return streams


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
    for chunk in _content_streams(data):
        result["text_operators"] += len(re.findall(rb"\bBT\b", chunk))
        result["text_operators"] += len(re.findall(rb"\bTj\b|\bTJ\b", chunk))
        result["vector_operators"] += len(re.findall(rb"\b(re|m|l|c|S|s|f|F|f\*)\b", chunk))
        result["image_operators"] += len(re.findall(rb"\bDo\b", chunk))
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
    import fitz  # type: ignore

    doc = fitz.open(str(resolve_input(path)))
    spans, vectors = [], []
    for page_index, page in enumerate(doc, 1):
        page_h = page.rect.height
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    if span["text"].strip():
                        spans.append(
                            {
                                "text": span["text"],
                                "bbox": [round(v, 3) for v in span["bbox"]],
                                "size": round(span["size"], 3),
                                "font": span.get("font", ""),
                                "page": page_index,
                            }
                        )
        for drawing in page.get_drawings():
            items = drawing.get("items", [])
            points = []
            for item in items:
                if item[0] == "l":
                    points.append([round(item[1].x, 3), round(item[1].y, 3)])
                    points.append([round(item[2].x, 3), round(item[2].y, 3)])
            if points:
                vectors.append(
                    {
                        "kind": "segment",
                        "points": points,
                        "page": page_index,
                        "closed": bool(drawing.get("closePath")),
                        "filled": bool(drawing.get("fill")),
                    }
                )
    version = getattr(fitz, "VersionBind", "unknown")
    doc.close()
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
