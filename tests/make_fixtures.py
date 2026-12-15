"""Deterministic generator for the controlled vector PDF fixtures.

Run: python tests/make_fixtures.py
The generator uses only the standard library. It writes real vector text PDFs
with a Type1 text layer; no simulated extraction data is involved.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
W, H = 600, 400


class Canvas:
    def __init__(self):
        self.parts = []

    def text(self, x, y, value, size=12):
        self.parts.append("BT /F1 {0} Tf {1} {2} Td ({3}) Tj ET".format(size, x, H - y, value))

    def line(self, x1, y1, x2, y2):
        self.parts.append("{0} {1} m {2} {3} l S".format(x1, H - y1, x2, H - y2))

    def rect(self, x, y, w, h, filled=False):
        self.parts.append("{0} {1} {2} {3} re {4}".format(x, H - y - h, w, h, "f" if filled else "S"))

    def dot(self, x, y):
        self.rect(x - 2, y - 2, 4, 4, filled=True)

    def two_pin_body(self, x, y, kind):
        if kind == "resistor":
            self.rect(x, y - 20, 60, 40)
        elif kind == "capacitor":
            self.line(x, y - 25, x, y + 25)
            self.line(x + 60, y - 25, x + 60, y + 25)
        elif kind == "diode":
            self.parts.append(
                "{0} {1} m {2} {3} l {2} {4} l {0} {1} l f".format(x, H - (y - 20), x + 45, H - y, x, H - (y + 20))
            )
            self.line(x + 60, y - 25, x + 60, y + 25)

    def led_arrows(self, x, y):
        self.line(x + 15, y + 30, x + 25, y + 40)
        self.line(x + 25, y + 30, x + 35, y + 40)
        self.line(x + 30, y + 30, x + 40, y + 40)
        self.line(x + 40, y + 30, x + 50, y + 40)

    def stream(self):
        return "\n".join(self.parts) + "\n"


def write_pdf(path, canvas):
    content = canvas.stream().encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {0} {1}] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>".format(W, H)).encode("ascii"),
        b"<< /Length " + str(len(content)).encode("ascii") + b" >>\nstream\n" + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += str(index).encode("ascii") + b" 0 obj\n" + body + b"\nendobj\n"
    xref_start = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode("ascii") + b"\n"
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += ("{0:010d} 00000 n \n".format(offset)).encode("ascii")
    out += b"trailer\n<< /Size " + str(len(objects) + 1).encode("ascii") + b" /Root 1 0 R >>\nstartxref\n"
    out += str(xref_start).encode("ascii") + b"\n%%EOF\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))


def _two_pin(c, center_x, center_y, designator, value, kind, left_wire_x, right_wire_x, label_left, label_right):
    c.two_pin_body(center_x - 30, center_y, kind)
    c.line(center_x - 50, center_y, center_x - 30, center_y)
    c.line(center_x + 30, center_y, center_x + 50, center_y)
    c.text(center_x - 16, center_y - 32, designator)
    if value:
        c.text(center_x - 16, center_y + 38, value)
    c.line(left_wire_x, center_y, center_x - 50, center_y)
    c.line(center_x + 50, center_y, right_wire_x, center_y)
    c.text(left_wire_x - 4, center_y - 18, label_left)
    c.text(right_wire_x + 4, center_y - 18, label_right)


def case01():
    c = Canvas()
    _two_pin(c, 310, 200, "R1", "10k", "resistor", 150, 460, "VCC", "GND")
    _two_pin(c, 310, 300, "C1", "100n", "capacitor", 150, 460, "VCC", "GND")
    c.line(150, 200, 150, 300)
    c.line(460, 200, 460, 300)
    return c


def case02():
    c = Canvas()
    _two_pin(c, 280, 200, "R1", "330R", "resistor", 150, 330, "VCC", "")
    _two_pin(c, 420, 200, "LED1", "", "diode", 330, 520, "", "GND")
    c.led_arrows(400, 200)
    _two_pin(c, 280, 320, "C1", "100n", "capacitor", 150, 460, "VCC", "GND")
    return c


def case03():
    c = Canvas()
    c.rect(280, 120, 100, 160)
    c.dot(280, 120)
    c.text(310, 100, "U1")
    for y in (150, 190, 230, 270):
        c.line(260, y, 280, y)
        c.line(380, y, 400, y)
    c.line(180, 150, 260, 150)
    c.line(180, 190, 260, 190)
    c.line(180, 150, 180, 190)
    c.line(180, 230, 260, 230)
    c.line(180, 270, 260, 270)
    c.line(180, 230, 180, 270)
    c.text(170, 135, "VCC")
    c.text(170, 285, "GND")
    for index, y in enumerate((150, 190, 230, 270), 1):
        c.line(400, y, 500, y)
        c.text(505, y - 4, "OUT" + str(index))
    _two_pin(c, 480, 330, "C1", "100n", "capacitor", 400, 560, "VCC", "GND")
    _two_pin(c, 250, 350, "C2", "10u", "capacitor", 160, 340, "VCC", "GND")
    return c


def case02b():
    c = Canvas()
    _two_pin(c, 320, 200, "R1", "10k", "diode", 150, 500, "VCC", "GND")
    return c


def bad_pdf():
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog\ntruncated on purpose\n"


def main():
    write_pdf(FIXTURES / "case01_simple_rc" / "schematic.pdf", case01())
    write_pdf(FIXTURES / "case02_led_series" / "schematic.pdf", case02())
    write_pdf(FIXTURES / "case03_ic_decouple" / "schematic.pdf", case03())
    write_pdf(FIXTURES / "case02b_prefix_conflict" / "schematic.pdf", case02b())
    (FIXTURES / "bad_malformed.pdf").write_bytes(bad_pdf())
    print("fixtures written to " + str(FIXTURES))


if __name__ == "__main__":
    main()
