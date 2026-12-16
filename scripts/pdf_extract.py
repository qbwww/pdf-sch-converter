"""Extract text spans and vector primitives from a controlled vector PDF.

Exit 2 on file-level hard failure and write no intermediate artifact.
"""

from __future__ import annotations

import argparse
import sys

from _common import MAX_PAGES, dump_json, emit, extract_pdf, fail, inspect_pdf, resolve_input, resolve_output


def main():
    parser = argparse.ArgumentParser(description="Extract PDF text layer and vector paths")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="run001")
    args = parser.parse_args()

    pdf = resolve_input(args.pdf)
    if not pdf.is_file():
        fail("PDF file not found: " + str(pdf), 2)
    info = inspect_pdf(pdf)
    if info["corrupt"]:
        fail("hard failure A3: PDF header or EOF is damaged", 2, {"failed_ids": ["A3"]})
    if info["encrypted"]:
        fail("hard failure A3: PDF is encrypted", 2, {"failed_ids": ["A3"]})
    if info["pages"] < 1 or info["pages"] > MAX_PAGES:
        fail("hard failure A1: PDF must have 1.." + str(MAX_PAGES) + " pages", 2, {"failed_ids": ["A1"]})
    facts = info.get("page_facts") or []
    if facts:
        no_text = [row["page"] for row in facts if row["text_chars"] == 0]
        no_vector = [row["page"] for row in facts if row["vector_items"] == 0]
        if no_text:
            fail("hard failure A1: page(s) without embedded text layer: " + str(no_text), 2, {"failed_ids": ["A1"]})
        if no_vector:
            fail("hard failure A1: page(s) without vector primitives: " + str(no_vector), 2, {"failed_ids": ["A1"]})
    else:
        if info["text_operators"] == 0 or info["image_only"]:
            fail("hard failure A1: no embedded text layer or image-only input", 2, {"failed_ids": ["A1"]})
        if info["vector_operators"] == 0:
            fail("hard failure A1: no vector primitives", 2, {"failed_ids": ["A1"]})

    raw = extract_pdf(pdf)
    if raw.get("extractor", "").startswith("stdlib") and raw.get("pages", 1) > 1:
        fail("multi-page PDF requires the PyMuPDF extractor (pip install pymupdf>=1.23)", 2, {"failed_ids": ["A1"]})
    raw["run_id"] = args.run_id
    if not raw["text_spans"] or not raw["vector_paths"]:
        fail("hard failure A1: extraction produced no text or vectors", 2, {"failed_ids": ["A1"]})
    target = dump_json(resolve_output(args.out), raw)
    emit({"ok": True, "out": str(target), "extractor": raw["extractor"], "spans": len(raw["text_spans"]), "vectors": len(raw["vector_paths"])})
    return 0


if __name__ == "__main__":
    sys.exit(main())
