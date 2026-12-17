"""Normalize extracted geometry into candidates. No scope decision is made here.

Multi-page: every PDF page is normalized independently (coordinates and
connectivity never leak across pages) and every emitted item carries "page".
Dense schematic sheets (small text, e.g. A3 Altium/PDF exports) use the same
heuristics with thresholds scaled by the sheet's median text size, and footprint
tokens such as C0402 / R0603 are never mistaken for designators.
"""

from __future__ import annotations

import argparse
import math
import re
import sys

from _common import (
    DESIGNATOR_RE,
    GRID_UNITS,
    dump_json,
    emit,
    fail,
    load_json,
    norm_designator,
    resolve_input,
    resolve_output,
)

LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+.\-]*$")
NC_TEXTS = {"NC", "N/C", "X", "DNC"}
# Package / footprint codes that happen to match the designator regex
# (C0402, R0603, L0603, ...). They are component metadata, not references.
PACKAGE_RE = re.compile(
    r"^(?:[RCLDQUJYP]|LED|FB|RN|CN)?[-_]?(?:01005|0201|0402|0603|0805|1206|1210|1812|2010|2512|"
    r"1005|1608|2012|3216|3225|3528|4516|6032|7343)$",
    re.IGNORECASE,
)
PACKAGE_EXTRACT_RE = re.compile(
    r"(?:^|[_\-/ ])((?:01005|0201|0402|0603|0805|1206|1210|1812|2010|2512|1005|1608|2012|3216|3225|3528|4516|6032|7343))(?:$|[_\-/ ])",
    re.IGNORECASE,
)
VALUE_LIKE_WORDS = {"NC", "DNP", "DNI", "NP", "N/F", "TBD", "OPEN"}
BASE_FONT_SIZE = 12.0


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _center(points):
    return [sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)]


def _bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _span_center(span):
    x0, y0, x1, y1 = span["bbox"]
    return [(x0 + x1) / 2, (y0 + y1) / 2]


def _looks_like_package(text):
    value = (text or "").strip()
    return bool(PACKAGE_RE.match(value))


UNIT_VALUE_RE = re.compile(r"^\d+(?:\.\d+)?[pnuµmkKMRr]?[FHfhΩ]?$")
PART_VALUE_RE = re.compile(r"^[A-Za-z]{1,6}[0-9][A-Za-z0-9.\-]*$")
DIODE_PART_RE = re.compile(r"^\d+[A-Za-z]+\d+[A-Za-z0-9.\-]*$")


def _looks_like_value(text):
    value = (text or "").strip()
    if not value:
        return False
    if value.upper() in VALUE_LIKE_WORDS:
        return True
    if value.isdigit():
        return False
    if any(ch in value for ch in "_/\\()[]{}<>:=,+ "):
        return False
    if not any(ch.isdigit() for ch in value):
        return False
    if UNIT_VALUE_RE.match(value) and re.search(r"[A-Za-zΩµμ]|\.", value):
        return True
    if PART_VALUE_RE.match(value) or DIODE_PART_RE.match(value):
        # Short letter+single-digit tokens (G0, XCLK1, CC1, Y1, GND1) are net or
        # pin labels in dense exports, not component values.
        letters = sum(1 for ch in value if ch.isalpha())
        digits = sum(1 for ch in value if ch.isdigit())
        if digits == 1 and letters <= 5 and "-" not in value and "." not in value:
            return False
        return True
    return False


def _package_token(text):
    value = (text or "").strip()
    match = PACKAGE_RE.match(value)
    if match:
        digits = [ch for ch in value if ch.isdigit()]
        if digits:
            return "".join(digits)
    match = PACKAGE_EXTRACT_RE.search(value)
    if match:
        return match.group(1)
    return ""


def _segment_intersection(p1, p2, p3, p4):
    def cross(a, b):
        return a[0] * b[1] - a[1] * b[0]

    r = [p2[0] - p1[0], p2[1] - p1[1]]
    s = [p4[0] - p3[0], p4[1] - p3[1]]
    denom = cross(r, s)
    if abs(denom) < 1e-9:
        return None
    qp = [p3[0] - p1[0], p3[1] - p1[1]]
    t = cross(qp, s) / denom
    u = cross(qp, r) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return [p1[0] + t * r[0], p1[1] + t * r[1]]
    return None


def _segments_from_vectors(vectors):
    segments = []
    for vec in vectors:
        if vec.get("kind") == "segment" and len(vec.get("points", [])) >= 2:
            segments.append({"points": [list(vec["points"][0]), list(vec["points"][-1])], "source": vec})
    return segments


def _body_for(center, vectors, k=1.0):
    rects = []
    for vec in vectors:
        if vec.get("kind") != "rect" or len(vec.get("points", [])) < 4:
            continue
        box = _bbox(vec["points"])
        if box[2] - box[0] < 25 * k or box[3] - box[1] < 12 * k:
            continue
        if _dist(center, _center(vec["points"])) <= 150 * k:
            rects.append(vec)
    candidates = []
    for rect in rects:
        box = _bbox(rect["points"])
        candidates.append((_dist(center, _center(box_points(box))), box, rect))
    strokes = []
    for v in vectors:
        if v.get("kind") != "segment" or len(v.get("points", [])) < 2:
            continue
        a, b = v["points"][0], v["points"][-1]
        length = _dist(a, b)
        horizontal = abs(a[1] - b[1]) <= max(3 * k, 0.6)
        vertical = abs(a[0] - b[0]) <= max(3 * k, 0.6)
        if not (horizontal or vertical):
            continue
        mid = _center([a, b])
        if _dist(center, mid) > 110 * k:
            continue
        strokes.append(
            {
                "seg": v,
                "points": v["points"],
                "length": length,
                "orientation": "h" if horizontal else "v",
                "dist": _dist(center, mid),
            }
        )
    # Plate pairs: two straight strokes of the same orientation, similar length
    # and symmetric around the label, form the capacitor/coil body. Wires that
    # happen to run at the same height never widen the body box.
    best_pair = None
    for orientation in ("v", "h"):
        group = sorted([row for row in strokes if row["orientation"] == orientation and 18 * k <= row["length"] <= 66 * k],
                       key=lambda row: row["dist"])[:4]
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                p, q = group[i], group[j]
                longest = max(p["length"], q["length"])
                if longest <= 0 or abs(p["length"] - q["length"]) > 0.3 * longest:
                    continue
                box = _bbox(p["points"] + q["points"])
                if box[2] - box[0] < 8 * k or box[3] - box[1] < 8 * k:
                    continue
                # A plate pair is centred on the designator axis (label sits
                # above the symbol, so only the perpendicular axis is compared).
                if orientation == "v" and abs((box[0] + box[2]) / 2.0 - center[0]) > 25 * k:
                    continue
                if orientation == "h" and abs((box[1] + box[3]) / 2.0 - center[1]) > 25 * k:
                    continue
                score = (p["dist"] + q["dist"]) / 2.0
                if best_pair is None or score < best_pair[0]:
                    best_pair = (score, box)
    if best_pair is not None:
        candidates.append((best_pair[0], best_pair[1], None))
    polygons = [
        v
        for v in vectors
        if v.get("kind") == "polygon" and _dist(center, _center(v["points"])) <= 110 * k
    ]
    if polygons:
        body_points = [p for v in polygons for p in v["points"]]
        poly_box = _bbox(body_points)
        for v in strokes:
            if v["length"] < 40 * k:
                continue
            mid = _center(v["points"])
            # Only a bar attached to the polygon (part of the symbol), never a
            # wire that merely runs along the same row.
            if (poly_box[0] - 25 * k <= mid[0] <= poly_box[2] + 25 * k
                    and poly_box[1] - 25 * k <= mid[1] <= poly_box[3] + 25 * k):
                body_points += v["points"]
        box = _bbox(body_points)
        candidates.append((_dist(center, _center(box_points(box))), box, None))
    if candidates:
        candidates.sort(key=lambda row: (row[0], row[1][0]))
        return candidates[0][1], candidates[0][2]
    nearby = [v for v in vectors if v.get("kind") != "dot" and _dist(center, _center(v["points"])) <= 110 * k]
    if not nearby:
        return [center[0] - 25 * k, center[1] - 15 * k, center[0] + 25 * k, center[1] + 15 * k], None
    all_points = [p for v in nearby for p in v["points"]]
    box = _bbox(all_points)
    if box[3] <= box[1] or box[2] <= box[0]:
        box = [center[0] - 25 * k, center[1] - 15 * k, center[0] + 25 * k, center[1] + 15 * k]
    return box, None


def box_points(box):
    x0, y0, x1, y1 = box
    return [[x0, y0], [x1, y1]]


def _on_edge(point, box, tolerance=4.0):
    x0, y0, x1, y1 = box
    return (
        abs(point[0] - x0) <= tolerance
        or abs(point[0] - x1) <= tolerance
        or abs(point[1] - y0) <= tolerance
        or abs(point[1] - y1) <= tolerance
    )


def _classify_stub(seg, box, center, k=1.0):
    a, b = seg["points"]
    length = _dist(a, b)
    if length < 10 * k or length > 50 * k:
        return False
    horizontal = abs(a[1] - b[1]) <= max(3 * k, 0.6)
    vertical = abs(a[0] - b[0]) <= max(3 * k, 0.6)
    if not (horizontal or vertical):
        return False
    stub_center = _center([a, b])
    if vertical and length > 30 * k and (
        abs(stub_center[0] - box[0]) <= 4 * k or abs(stub_center[0] - box[2]) <= 4 * k
    ):
        return False
    if not (box[0] - 65 * k <= stub_center[0] <= box[2] + 65 * k):
        return False
    if not (box[1] - 30 * k <= stub_center[1] <= box[3] + 30 * k):
        return False
    return _on_edge(a, box, 4 * k) or _on_edge(b, box, 4 * k)


def _is_plate(seg, center, k=1.0):
    a, b = seg["points"]
    length = _dist(a, b)
    if length < 18 * k or length > 60 * k:
        return False
    # Plates are vertical bars in the supported symbol set. Horizontal strokes
    # at the same height are wires or pin stubs and must stay wires.
    if abs(a[0] - b[0]) > max(4 * k, 0.6):
        return False
    middle = _center([a, b])
    if _dist(middle, center) > 110 * k:
        return False
    off_axis = abs(middle[1] - center[1])
    return off_axis <= 45 * k


def _is_diagonal(seg, k=1.0):
    a, b = seg["points"]
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return 4 * k <= dx <= 25 * k and abs(dx - dy) <= 4 * k


def _nearest_wire_endpoint(label_center, wires, radius=30):
    best = None
    best_dist = radius
    for wire in wires:
        for point in wire["points"]:
            distance = _dist(label_center, point)
            if distance < best_dist:
                best_dist = distance
                best = wire["id"]
    return best


def _median(values):
    ordered = sorted(values)
    if not ordered:
        return BASE_FONT_SIZE
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


PREFIX_SIGNATURE_PINS = (
    ("LED", "triangle_bar_arrows_2pin", 2),
    ("R", "rect_2pin", 2),
    ("C", "parallel_2pin", 2),
    ("L", "coil_2pin", 2),
    ("D", "triangle_bar_2pin", 2),
    ("U", "rect_multipin", 0),
    ("Q", "three_terminal", 3),
    ("J", "socket_multipin", 0),
    ("P", "socket_multipin", 0),
)


def _dense_symbol_hint(designator):
    for prefix, signature, pin_count in PREFIX_SIGNATURE_PINS:
        if designator.startswith(prefix):
            return signature, pin_count
    return "unknown", 0


def _extract_label_block(span, spans, k):
    """Return (value, package) from the label block around a designator span.

    Works for both stacked blocks (value below the designator) and horizontal
    rows (value left/right of it): candidates must share the designator row or
    column and lie within 12 text-heights. Package tokens are collected
    separately and never accepted as values.
    """
    center = _span_center(span)
    size = float(span.get("size", 0.0)) or BASE_FONT_SIZE * k
    radius = 12.0 * size
    value_candidates = []
    package_candidates = []
    for other in spans:
        if other is span:
            continue
        oc = _span_center(other)
        text = other.get("text", "").strip()
        if not text:
            continue
        dx = abs(oc[0] - center[0])
        dy = abs(oc[1] - center[1])
        if _dist(center, oc) > radius:
            continue
        same_row = dy <= 0.75 * size
        same_column = dx <= 1.25 * size
        if not (same_row or same_column):
            continue
        if _looks_like_package(text):
            package_candidates.append((0 if same_row or same_column else 1, _dist(center, oc), text))
            continue
        if norm_designator(text):
            continue
        if _looks_like_value(text):
            # Row neighbours (left/right on the same line) win over stacked
            # blocks; inside a column the value below the designator wins over
            # one from the block above (that one belongs to the part above).
            if same_row:
                rank = 0
            elif oc[1] > center[1]:
                rank = 1
            else:
                rank = 2
            value_candidates.append((rank, _dist(center, oc), text))
    value_candidates.sort()
    package_candidates.sort()
    value = value_candidates[0][2] if value_candidates else ""
    package = _package_token(package_candidates[0][2]) if package_candidates else ""
    return value, package


def _normalize_dense_page(spans, vectors, page, k):
    """Dense real-world sheet: text-block component inventory, no pin guessing.

    Designator + value + package come from the stacked label block of each
    component. Pin geometry and net connectivity are NOT guessed from noisy
    dense vector art: components are emitted with pins=[] and
    pin_geometry="unresolved_dense" so every downstream stage reports them for
    review instead of fabricating connections.
    """
    components = []
    designator_spans = []
    for span in spans:
        text = span.get("text", "")
        normalized = norm_designator(text)
        if normalized and not _looks_like_package(text):
            designator_spans.append((span, normalized))
    designator_spans.sort(key=lambda item: (_span_center(item[0])[1], _span_center(item[0])[0]))
    sizes = [float(span.get("size", 0.0)) for span, _ in designator_spans if float(span.get("size", 0.0)) > 0]
    ref_size = _median(sizes) if sizes else 0.0
    for index, (span, designator) in enumerate(designator_spans, 1):
        center = _span_center(span)
        value, package = _extract_label_block(span, spans, k)
        signature, pin_count = _dense_symbol_hint(designator)
        span_size = float(span.get("size", 0.0)) or ref_size
        components.append(
            {
                "id": "c" + str(index),
                "page": page,
                "designator": designator,
                "text_bbox": span["bbox"],
                "value": value,
                "package": package,
                "position": [round(center[0], 3), round(center[1], 3)],
                "pin_count": pin_count,
                "pins": [],
                "outline_signature": signature,
                "symbol_verified": False,
                "pin_geometry": "unresolved_dense",
                "pin1_dot": False,
                "body_box": [round(center[0] - span_size * 2, 3), round(center[1] - span_size * 2, 3),
                             round(center[0] + span_size * 2, 3), round(center[1] + span_size * 2, 3)],
            }
        )
    wires = []
    for vec in vectors:
        if vec.get("kind") != "segment" or len(vec.get("points", [])) < 2:
            continue
        a, b = vec["points"][0], vec["points"][-1]
        if _dist(a, b) < 12 * k:
            continue
        wires.append(
            {
                "id": "w" + str(len(wires) + 1),
                "page": page,
                "points": [[round(a[0], 3), round(a[1], 3)], [round(b[0], 3), round(b[1], 3)]],
                "length": round(_dist(a, b), 3),
            }
        )
    netlabels = []
    for span in spans:
        text = span.get("text", "").strip()
        if not text or norm_designator(text) or _looks_like_package(text):
            continue
        if text.upper() in NC_TEXTS or text == "×":
            continue
        if not LABEL_RE.match(text):
            continue
        center = _span_center(span)
        netlabels.append(
            {
                "id": "n" + str(len(netlabels) + 1),
                "kind": "netlabel",
                "page": page,
                "name": text,
                "position": [round(v, 3) for v in center],
                "wire": None,
            }
        )
    junction_markers = []
    for vec in vectors:
        if vec.get("kind") == "dot":
            junction_markers.append(
                {
                    "id": "j" + str(len(junction_markers) + 1),
                    "kind": "junction",
                    "page": page,
                    "position": [round(v, 3) for v in _center(vec["points"])],
                }
            )
    return {
        "components": components,
        "wires": wires,
        "netlabels": netlabels,
        "junction_markers": junction_markers,
        "nc_markers": [],
        "dense": True,
    }


def _normalize_page(spans, vectors, page=1):
    """Normalize one PDF page (spans / vectors already scoped to that page)."""
    segments = _segments_from_vectors(vectors)
    wires, nc_markers, junctions = [], [], []
    components = []
    sizes = [float(span.get("size", BASE_FONT_SIZE)) for span in spans if float(span.get("size", 0)) > 0]
    k = max(0.25, min(1.5, (_median(sizes) if sizes else BASE_FONT_SIZE) / BASE_FONT_SIZE))
    if k < 0.75:
        return _normalize_dense_page(spans, vectors, page, k)

    designator_spans = []
    for span in spans:
        text = span.get("text", "")
        normalized = norm_designator(text)
        if normalized and not _looks_like_package(text):
            designator_spans.append((span, normalized))
    designator_spans.sort(key=lambda item: (_span_center(item[0])[1], _span_center(item[0])[0]))

    used_stub_ids = set()
    used_plate_ids = set()
    used_diagonal_ids = set()
    used_dot_ids = set()

    for index, (span, designator) in enumerate(designator_spans, 1):
        center = _span_center(span)
        box, body_rect = _body_for(center, vectors, k)
        stub_candidates = []
        plate_candidates = []
        diagonal_candidates = []
        for seg_index, seg in enumerate(segments):
            if _classify_stub(seg, box, center, k):
                stub_candidates.append((seg_index, seg))
            elif _is_plate(seg, center, k):
                plate_candidates.append((seg_index, seg))
            elif _is_diagonal(seg, k) and _dist(_center(seg["points"]), center) <= 110 * k:
                diagonal_candidates.append((seg_index, seg))

        stub_candidates.sort(key=lambda item: _dist(_center(item[1]["points"]), center))
        stub_candidates = stub_candidates[:16]
        for seg_index, _ in stub_candidates:
            used_stub_ids.add(seg_index)
        for seg_index, _ in plate_candidates:
            used_plate_ids.add(seg_index)
        for seg_index, _ in diagonal_candidates:
            used_diagonal_ids.add(seg_index)

        dots = [
            vec
            for vec in vectors
            if vec.get("kind") == "dot" and _dist(_center(vec["points"]), center) <= 140 * k
        ]
        pin1_dot = False
        if dots and body_rect:
            corner = [box[0], box[1]]
            if min(_dist(_center(dot["points"]), corner) for dot in dots) <= 25 * k:
                pin1_dot = True
                used_dot_ids.add(id(dots[0]))
        elif dots and designator.upper().startswith("U"):
            pin1_dot = True
            used_dot_ids.add(id(dots[0]))

        polygon_count = sum(
            1
            for vec in vectors
            if vec.get("kind") in ("polygon", "rect")
            and len(vec.get("points", [])) >= 3
            and _dist(_center(vec["points"]), center) <= 110 * k
        )
        pin_count = len(stub_candidates)
        if pin_count == 0 and len(plate_candidates) >= 2:
            pin_count = 2
        if pin_count == 0 and polygon_count:
            pin_count = 2

        signature = "unknown"
        if body_rect and pin_count >= 6:
            signature = "rect_multipin"
        elif body_rect and pin_count == 2:
            signature = "rect_2pin"
        elif len(plate_candidates) >= 2:
            signature = "parallel_2pin"
        elif polygon_count and len(diagonal_candidates) >= 2:
            signature = "triangle_bar_arrows_2pin"
        elif polygon_count:
            signature = "triangle_bar_2pin"
        elif pin_count >= 3:
            signature = "three_terminal"

        pins = []
        if stub_candidates:
            left, right, top, bottom = [], [], [], []
            for _, seg in stub_candidates:
                a, b = seg["points"]
                edge_point = a if _on_edge(a, box, 4 * k) else b
                far_point = b if edge_point is a else a
                if abs(edge_point[0] - box[0]) <= 4 * k:
                    left.append(far_point)
                elif abs(edge_point[0] - box[2]) <= 4 * k:
                    right.append(far_point)
                elif abs(edge_point[1] - box[1]) <= 4 * k:
                    top.append(far_point)
                else:
                    bottom.append(far_point)
            if signature == "rect_multipin" and left and right and not top and not bottom:
                left.sort(key=lambda p: -p[1])
                right.sort(key=lambda p: p[1])
                ordered = left + right
            else:
                ordered = sorted(
                    [p for _, seg in stub_candidates for p in seg["points"] if not _on_edge(p, box, 4 * k)],
                    key=lambda p: (p[0], -p[1]),
                )
                if len(ordered) != len(stub_candidates):
                    ordered = [_center(seg["points"]) for _, seg in stub_candidates]
                    ordered.sort(key=lambda p: (p[0], -p[1]))
            pins = [
                {"number": str(i), "position": [round(p[0], 3), round(p[1], 3)]}
                for i, p in enumerate(ordered[: max(pin_count, 1)], 1)
            ]
        elif pin_count == 2:
            pins = [
                {"number": "1", "position": [round(box[0] - 20 * k, 3), round((box[1] + box[3]) / 2, 3)]},
                {"number": "2", "position": [round(box[2] + 20 * k, 3), round((box[1] + box[3]) / 2, 3)]},
            ]

        # Value + package text from the label block around the designator.
        value, package = _extract_label_block(span, spans, k)

        components.append(
            {
                "id": "c" + str(index),
                "page": page,
                "designator": designator,
                "text_bbox": span["bbox"],
                "value": value,
                "package": package,
                "position": [round(center[0], 3), round(center[1], 3)],
                "pin_count": pin_count,
                "pins": pins,
                "outline_signature": signature,
                "pin1_dot": pin1_dot,
                "body_box": [round(v, 3) for v in box],
            }
        )

    for seg_index, seg in enumerate(segments):
        if seg_index in used_stub_ids or seg_index in used_plate_ids or seg_index in used_diagonal_ids:
            continue
        points = [[round(p[0], 3), round(p[1], 3)] for p in seg["points"]]
        if _dist(points[0], points[1]) < 20 * k:
            continue
        wires.append({"id": "w" + str(len(wires) + 1), "page": page, "points": points,
                      "length": round(_dist(points[0], points[1]), 3)})

    for i, left in enumerate(segments):
        for right in segments[i + 1 :]:
            la, lb = left["points"][0], left["points"][-1]
            ra, rb = right["points"][0], right["points"][-1]
            if max(_dist(la, lb), _dist(ra, rb)) > 3.0 * max(1.0, k * 3.0):
                continue
            cross = _segment_intersection(la, lb, ra, rb)
            if cross is None:
                continue
            nc_markers.append({"text": "\u00d7", "position": [round(v, 3) for v in cross], "page": page})

    for span in spans:
        text = span.get("text", "").strip()
        if not text:
            continue
        if norm_designator(text) or _looks_like_package(text):
            continue
        if text.upper() in NC_TEXTS or text == "\u00d7":
            nc_markers.append({"text": text, "position": [round(v, 3) for v in _span_center(span)], "page": page})
            continue
        if not LABEL_RE.match(text):
            continue
        if LABEL_RE.match(text):
            center = _span_center(span)
            wires_sorted = sorted(wires, key=lambda w: min(_dist(center, p) for p in w["points"]))
            wire_id = None
            if wires_sorted and min(_dist(center, p) for p in wires_sorted[0]["points"]) <= 30 * max(1.0, k * 2.0):
                wire_id = wires_sorted[0]["id"]
            junctions.append(
                {
                    "id": "n" + str(sum(1 for v in junctions if v.get("kind") == "netlabel") + 1),
                    "kind": "netlabel",
                    "page": page,
                    "name": text,
                    "position": [round(v, 3) for v in center],
                    "wire": wire_id,
                }
            )

    for vec in vectors:
        if vec.get("kind") == "dot" and id(vec) not in used_dot_ids:
            junctions.append(
                {
                    "id": "j" + str(sum(1 for v in junctions if v.get("kind") == "junction") + 1),
                    "kind": "junction",
                    "page": page,
                    "position": [round(v, 3) for v in _center(vec["points"])],
                }
            )

    return {
        "components": components,
        "wires": wires,
        "netlabels": [v for v in junctions if v.get("kind") == "netlabel"],
        "junction_markers": [v for v in junctions if v.get("kind") == "junction"],
        "nc_markers": nc_markers,
    }


def normalize(raw):
    spans = raw.get("text_spans", [])
    vectors = raw.get("vector_paths", [])
    pages = sorted(
        {int(item.get("page", 1)) for item in spans} | {int(item.get("page", 1)) for item in vectors}
    ) or [1]
    multi = len(pages) > 1

    components, wires, netlabels, junction_markers, nc_markers = [], [], [], [], []
    dense_pages = []
    for page in pages:
        page_spans = [item for item in spans if int(item.get("page", 1)) == page]
        page_vectors = [item for item in vectors if int(item.get("page", 1)) == page]
        result = _normalize_page(page_spans, page_vectors, page)
        if result.get("dense"):
            dense_pages.append(page)
        prefix = "p" + str(page) + "_" if multi else ""
        for comp in result["components"]:
            comp["id"] = prefix + comp["id"]
            components.append(comp)
        for wire in result["wires"]:
            wire["id"] = prefix + wire["id"]
            wires.append(wire)
        for marker in result["junction_markers"]:
            marker["id"] = prefix + marker["id"]
            junction_markers.append(marker)
        for label in result["netlabels"]:
            label["id"] = prefix + label["id"]
            if label.get("wire"):
                label["wire"] = prefix + label["wire"]
            netlabels.append(label)
        for marker in result["nc_markers"]:
            nc_markers.append(marker)

    page_sizes = []
    for row in (raw.get("file_checks") or {}).get("page_facts") or []:
        if not isinstance(row, dict):
            continue
        width, height = row.get("width"), row.get("height")
        if isinstance(width, (int, float)) and isinstance(height, (int, float)) and width > 0 and height > 0:
            page_sizes.append({
                "page": int(row.get("page", len(page_sizes) + 1) or (len(page_sizes) + 1)),
                "width": round(float(width), 3),
                "height": round(float(height), 3),
            })
    page_sizes.sort(key=lambda row: row["page"])

    return {
        "schema_version": "1.0",
        "units": {"kind": "sch", "per_unit": "10mil", "grid": GRID_UNITS},
        "pages": pages,
        "page_sizes": page_sizes,
        "dense_pages": dense_pages,
        "components": components,
        "wires": wires,
        "segments": wires,
        "netlabels": netlabels,
        "junction_markers": junction_markers,
        "nc_markers": nc_markers,
        "text_spans": spans,
    }


def main():
    parser = argparse.ArgumentParser(description="Normalize extraction into geometry candidates")
    parser.add_argument("--raw", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()
    raw = load_json(resolve_input(args.raw))
    if not raw.get("text_spans") and not raw.get("vector_paths"):
        fail("empty geometry input", 2)
    geometry = normalize(raw)
    geometry["run_id"] = args.run_id
    target = dump_json(resolve_output(args.out), geometry)
    emit(
        {
            "ok": True,
            "out": str(target),
            "components": len(geometry["components"]),
            "wires": len(geometry["wires"]),
            "pages": len(geometry.get("pages", [])),
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
