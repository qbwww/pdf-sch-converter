"""Normalize extracted geometry into candidates. No scope decision is made here."""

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


def _body_for(center, vectors):
    rects = []
    for vec in vectors:
        if vec.get("kind") != "rect" or len(vec.get("points", [])) < 4:
            continue
        box = _bbox(vec["points"])
        if box[2] - box[0] < 25 or box[3] - box[1] < 12:
            continue
        if _dist(center, _center(vec["points"])) <= 150:
            rects.append(vec)
    candidates = []
    for rect in rects:
        box = _bbox(rect["points"])
        candidates.append((_dist(center, _center(box_points(box))), box, rect))
    verticals = [
        v
        for v in vectors
        if v.get("kind") == "segment"
        and len(v.get("points", [])) >= 2
        and abs(v["points"][0][0] - v["points"][-1][0]) <= 4
        and abs(v["points"][0][1] - v["points"][-1][1]) >= 18
        and _dist(center, _center(v["points"])) <= 110
        and abs(_center(v["points"])[1] - center[1]) <= 45
    ]
    if len(verticals) >= 2:
        plate_points = [p for v in verticals for p in v["points"]]
        box = _bbox(plate_points)
        candidates.append((_dist(center, _center(box_points(box))), box, None))
    polygons = [
        v
        for v in vectors
        if v.get("kind") == "polygon" and _dist(center, _center(v["points"])) <= 110
    ]
    if polygons:
        body_points = [p for v in polygons for p in v["points"]]
        for v in verticals:
            if abs(v["points"][0][1] - v["points"][-1][1]) >= 40:
                body_points += v["points"]
        box = _bbox(body_points)
        candidates.append((_dist(center, _center(box_points(box))), box, None))
    if candidates:
        candidates.sort(key=lambda row: (row[0], row[1][0]))
        return candidates[0][1], candidates[0][2]
    nearby = [v for v in vectors if v.get("kind") != "dot" and _dist(center, _center(v["points"])) <= 110]
    if not nearby:
        return [center[0] - 25, center[1] - 15, center[0] + 25, center[1] + 15], None
    all_points = [p for v in nearby for p in v["points"]]
    box = _bbox(all_points)
    if box[3] <= box[1] or box[2] <= box[0]:
        box = [center[0] - 25, center[1] - 15, center[0] + 25, center[1] + 15]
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


def _classify_stub(seg, box, center):
    a, b = seg["points"]
    length = _dist(a, b)
    if length < 10 or length > 50:
        return False
    horizontal = abs(a[1] - b[1]) <= 3
    vertical = abs(a[0] - b[0]) <= 3
    if not (horizontal or vertical):
        return False
    stub_center = _center([a, b])
    if vertical and length > 30 and (abs(stub_center[0] - box[0]) <= 4 or abs(stub_center[0] - box[2]) <= 4):
        return False
    if not (box[0] - 65 <= stub_center[0] <= box[2] + 65):
        return False
    if not (box[1] - 30 <= stub_center[1] <= box[3] + 30):
        return False
    return _on_edge(a, box) or _on_edge(b, box)


def _is_plate(seg, center):
    a, b = seg["points"]
    if abs(a[0] - b[0]) > 4 or abs(a[1] - b[1]) < 18:
        return False
    middle = _center([a, b])
    return _dist(middle, center) <= 110 and abs(middle[1] - center[1]) <= 45


def _is_diagonal(seg):
    a, b = seg["points"]
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return 4 <= dx <= 25 and abs(dx - dy) <= 4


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


def normalize(raw):
    spans = raw.get("text_spans", [])
    vectors = raw.get("vector_paths", [])
    segments = _segments_from_vectors(vectors)
    wires, nc_markers, junctions = [], [], []
    components = []

    designator_spans = []
    for span in spans:
        normalized = norm_designator(span.get("text", ""))
        if normalized:
            designator_spans.append((span, normalized))
    designator_spans.sort(key=lambda item: (_span_center(item[0])[1], _span_center(item[0])[0]))

    used_stub_ids = set()
    used_plate_ids = set()
    used_diagonal_ids = set()
    used_dot_ids = set()

    for index, (span, designator) in enumerate(designator_spans, 1):
        center = _span_center(span)
        box, body_rect = _body_for(center, vectors)
        stub_candidates = []
        plate_candidates = []
        diagonal_candidates = []
        for seg_index, seg in enumerate(segments):
            if _classify_stub(seg, box, center):
                stub_candidates.append((seg_index, seg))
            elif _is_plate(seg, center):
                plate_candidates.append((seg_index, seg))
            elif _is_diagonal(seg) and _dist(_center(seg["points"]), center) <= 110:
                diagonal_candidates.append((seg_index, seg))

        # Keep only the stubs closest to the body perimeter to avoid wires.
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
            if vec.get("kind") == "dot" and _dist(_center(vec["points"]), center) <= 140
        ]
        pin1_dot = False
        if dots and body_rect:
            corner = [box[0], box[1]]
            if min(_dist(_center(dot["points"]), corner) for dot in dots) <= 25:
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
            and _dist(_center(vec["points"]), center) <= 110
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
                edge_point = a if _on_edge(a, box) else b
                far_point = b if edge_point is a else a
                if abs(edge_point[0] - box[0]) <= 4:
                    left.append(far_point)
                elif abs(edge_point[0] - box[2]) <= 4:
                    right.append(far_point)
                elif abs(edge_point[1] - box[1]) <= 4:
                    top.append(far_point)
                else:
                    bottom.append(far_point)
            if signature == "rect_multipin" and left and right and not top and not bottom:
                left.sort(key=lambda p: -p[1])
                right.sort(key=lambda p: p[1])
                ordered = left + right
            else:
                ordered = sorted([p for _, seg in stub_candidates for p in seg["points"] if not _on_edge(p, box)], key=lambda p: (p[0], -p[1]))
                if len(ordered) != len(stub_candidates):
                    ordered = [_center(seg["points"]) for _, seg in stub_candidates]
                    ordered.sort(key=lambda p: (p[0], -p[1]))
            pins = [
                {"number": str(i), "position": [round(p[0], 3), round(p[1], 3)]}
                for i, p in enumerate(ordered[:max(pin_count, 1)], 1)
            ]
        elif pin_count == 2:
            pins = [
                {"number": "1", "position": [round(box[0] - 20, 3), round((box[1] + box[3]) / 2, 3)]},
                {"number": "2", "position": [round(box[2] + 20, 3), round((box[1] + box[3]) / 2, 3)]},
            ]

        # Value text: closest text below the designator, excluding labels and designators.
        value = ""
        best_value_dist = 110.0
        for other in spans:
            oc = _span_center(other)
            text = other.get("text", "").strip()
            if not text or norm_designator(text) or LABEL_RE.match(text):
                continue
            if 0 < oc[1] - center[1] <= 75 and abs(oc[0] - center[0]) <= 60:
                distance = _dist(center, oc)
                if distance < best_value_dist:
                    best_value_dist = distance
                    value = text

        components.append(
            {
                "id": "c" + str(index),
                "designator": designator,
                "text_bbox": span["bbox"],
                "value": value,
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
        if _dist(points[0], points[1]) < 20:
            continue
        wires.append({"id": "w" + str(len(wires) + 1), "points": points, "length": round(_dist(points[0], points[1]), 3)})

    for i, left in enumerate(segments):
        for right in segments[i + 1 :]:
            la, lb = left["points"][0], left["points"][-1]
            ra, rb = right["points"][0], right["points"][-1]
            if max(_dist(la, lb), _dist(ra, rb)) > 3.0:
                continue
            cross = _segment_intersection(la, lb, ra, rb)
            if cross is None:
                continue
            nc_markers.append({"text": "\u00d7", "position": [round(v, 3) for v in cross]})

    for span in spans:
        text = span.get("text", "").strip()
        if not text:
            continue
        if norm_designator(text):
            continue
        if text.upper() in NC_TEXTS or text == "\u00d7":
            nc_markers.append({"text": text, "position": [round(v, 3) for v in _span_center(span)]})
            continue
        if not LABEL_RE.match(text):
            continue
        if LABEL_RE.match(text):
            center = _span_center(span)
            wires_sorted = sorted(wires, key=lambda w: min(_dist(center, p) for p in w["points"]))
            wire_id = None
            if wires_sorted and min(_dist(center, p) for p in wires_sorted[0]["points"]) <= 30:
                wire_id = wires_sorted[0]["id"]
            junctions.append(
                {
                    "id": "n" + str(sum(1 for v in junctions if v.get("kind") == "netlabel") + 1),
                    "kind": "netlabel",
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
                    "position": [round(v, 3) for v in _center(vec["points"])],
                }
            )

    return {
        "schema_version": "1.0",
        "units": {"kind": "sch", "per_unit": "10mil", "grid": GRID_UNITS},
        "components": components,
        "wires": wires,
        "segments": wires,
        "netlabels": [v for v in junctions if v.get("kind") == "netlabel"],
        "junction_markers": [v for v in junctions if v.get("kind") == "junction"],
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
    emit({"ok": True, "out": str(target), "components": len(geometry["components"]), "wires": len(geometry["wires"])})
    return 0


if __name__ == "__main__":
    sys.exit(main())
