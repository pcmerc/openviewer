"""A small PDF writer for text documents: no dependencies, standard fonts only.

Enough for a clinical report: headings, wrapped paragraphs, label/value grids,
tables with wrapped cells, rules, and a header and footer on every page. Text is
encoded as WinAnsi (Windows-1252), the encoding of the built-in Helvetica fonts;
characters outside it are replaced. Nothing here parses input PDFs.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field

PAGE_W, PAGE_H = 612.0, 792.0  # US Letter, points
MARGIN = 54.0

# Advance widths (1/1000 em) for characters 32..126.
_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
         556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667,
         556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556,
         556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722,
         500, 500, 500, 334, 260, 334, 584]
_HELV_B = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
           556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722,
           611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556,
           611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778,
           556, 556, 500, 389, 280, 389, 584]
FONTS = {"F1": ("Helvetica", _HELV), "F2": ("Helvetica-Bold", _HELV_B), "F3": ("Courier", None)}

_REPLACE = {"≥": ">=", "≤": "<=", "→": "->", "←": "<-", "−": "-", "\u00a0": " ", "\t": "    "}


def winansi(text: str) -> bytes:
    for k, v in _REPLACE.items():
        text = text.replace(k, v)
    return text.encode("cp1252", errors="replace")


def width(text: str, font: str, size: float) -> float:
    if font == "F3":
        return 600 * len(winansi(text)) * size / 1000
    table = FONTS[font][1]
    return sum(table[b - 32] if 32 <= b <= 126 else 556 for b in winansi(text)) * size / 1000


def wrap(text: str, font: str, size: float, max_w: float) -> list[str]:
    """Greedy word wrap; keeps blank lines; breaks words longer than a line."""
    out: list[str] = []
    for para in text.split("\n"):
        body = para.lstrip(" ")
        line, para = para[: len(para) - len(body)], body  # keep leading indentation
        for word in para.split(" "):
            cand = f"{line} {word}" if line.strip() else line + word
            if width(cand, font, size) <= max_w:
                line = cand
                continue
            if line.strip():
                out.append(line)
                line = ""
            while width(word, font, size) > max_w:  # a very long word: cut it
                n, used = 0, 0.0
                while n < len(word) and (used := used + width(word[n], font, size)) <= max_w:
                    n += 1
                n = max(1, n)
                out.append(word[:n])
                word = word[n:]
            line = word
        out.append(line)
    return out


def _esc(b: bytes) -> bytes:
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").replace(b"\r", b"").replace(b"\n", b"")


@dataclass
class Page:
    ops: list[bytes] = field(default_factory=list)


class Document:
    """Flowing layout from the top of the page down; new pages as needed."""

    def __init__(self, title: str = "", header: str = "", footer: str = ""):
        self.title, self.header, self.footer = title, header, footer
        self.pages: list[Page] = []
        self.top = PAGE_H - MARGIN - 18  # leave room for the running header
        self.bottom = MARGIN + 18
        self.y = 0.0
        self.new_page()

    # -- primitives
    def new_page(self) -> None:
        self.pages.append(Page())
        self.y = self.top

    def ensure(self, h: float) -> None:
        if self.y - h < self.bottom:
            self.new_page()

    def text(self, x: float, y: float, s: str, font: str = "F1", size: float = 10, color: tuple = (0, 0, 0)) -> None:
        r, g, b = color
        self.pages[-1].ops.append(
            b"%.3f %.3f %.3f rg BT /%s %.1f Tf %.2f %.2f Td (%s) Tj ET" % (r, g, b, font.encode(), size, x, y, _esc(winansi(s)))
        )

    def rule(self, x1: float, y: float, x2: float, gray: float = 0.75, w: float = 0.6) -> None:
        self.pages[-1].ops.append(b"%.3f G %.2f w %.2f %.2f m %.2f %.2f l S" % (gray, w, x1, y, x2, y))

    def rect(self, x: float, y: float, w: float, h: float, gray: float) -> None:
        self.pages[-1].ops.append(b"%.3f g %.2f %.2f %.2f %.2f re f" % (gray, x, y, w, h))

    # -- blocks
    def space(self, h: float) -> None:
        self.y -= h

    def heading(self, s: str, size: float = 13) -> None:
        self.ensure(size + 36)  # keep a heading with what follows
        self.y -= size + 12
        self.text(MARGIN, self.y, s, "F2", size)
        self.y -= 4
        self.rule(MARGIN, self.y, PAGE_W - MARGIN)
        self.y -= 8

    def subheading(self, s: str) -> None:
        self.ensure(36)
        self.y -= 12
        self.text(MARGIN, self.y, s, "F2", 10.5)
        self.y -= 5

    def paragraph(self, s: str, font: str = "F1", size: float = 10, indent: float = 0, color: tuple = (0, 0, 0)) -> None:
        lead = size * 1.35
        for line in wrap(s, font, size, PAGE_W - 2 * MARGIN - indent):
            self.ensure(lead)
            self.y -= lead
            self.text(MARGIN + indent, self.y, line, font, size, color)

    def grid(self, pairs: list[tuple[str, str]], cols: int = 2, size: float = 9.5) -> None:
        """Label/value pairs in columns."""
        col_w = (PAGE_W - 2 * MARGIN) / cols
        lead = size * 1.35
        for i in range(0, len(pairs), cols):
            row = pairs[i:i + cols]
            cells = [wrap(v or "-", "F1", size, col_w - 12) for _, v in row]
            h = lead * (1 + max(len(c) for c in cells)) + 4
            self.ensure(h)
            for j, ((k, _), lines) in enumerate(zip(row, cells)):
                x = MARGIN + j * col_w
                self.text(x, self.y - size, k, "F2", size - 1.5, (0.35, 0.35, 0.35))
                for n, line in enumerate(lines):
                    self.text(x, self.y - size - lead * (n + 1), line, "F1", size)
            self.y -= h

    def table(self, headers: list[str], rows: list[list[str]], widths: list[float], size: float = 9) -> None:
        """Columns sized by relative weights; cells wrap; the header repeats on new pages."""
        total = PAGE_W - 2 * MARGIN
        ws = [total * w / sum(widths) for w in widths]
        lead = size * 1.3

        def draw_header() -> None:
            self.ensure(lead + 6)
            self.rect(MARGIN, self.y - lead - 3, total, lead + 3, 0.92)
            x = MARGIN
            for h, w in zip(headers, ws):
                self.text(x + 3, self.y - lead + 1, h, "F2", size)
                x += w
            self.y -= lead + 3

        draw_header()
        for row in rows:
            cells = [wrap(c or "", "F1", size, w - 6) for c, w in zip(row, ws)]
            h = lead * max(1, max(len(c) for c in cells)) + 4
            if self.y - h < self.bottom:
                self.new_page()
                draw_header()
            x = MARGIN
            for lines, w in zip(cells, ws):
                for n, line in enumerate(lines):
                    self.text(x + 3, self.y - lead * (n + 1) + 1, line, "F1", size)
                x += w
            self.y -= h
            self.rule(MARGIN, self.y, MARGIN + total, 0.85, 0.4)

    # -- output
    def render(self) -> bytes:
        n = len(self.pages)
        objs: list[bytes] = []

        def add(b: bytes) -> int:
            objs.append(b)
            return len(objs)

        catalog = add(b"")  # filled in below
        pages_id = add(b"")
        font_ids = {k: add(b"<< /Type /Font /Subtype /Type1 /BaseFont /%s%s >>" % (
            v[0].encode(), b"" if k == "F3" else b" /Encoding /WinAnsiEncoding")) for k, v in FONTS.items()}
        fonts = b" ".join(b"/%s %d 0 R" % (k.encode(), i) for k, i in font_ids.items())
        kids = []
        for i, page in enumerate(self.pages, 1):
            ops = list(page.ops)
            if self.header:
                ops.append(b"0.400 0.400 0.400 rg BT /F1 8.0 Tf %.2f %.2f Td (%s) Tj ET" % (
                    MARGIN, PAGE_H - MARGIN + 4, _esc(winansi(self.header))))
            foot = f"{self.footer}    Page {i} of {n}".strip()
            ops.append(b"0.400 0.400 0.400 rg BT /F1 8.0 Tf %.2f %.2f Td (%s) Tj ET" % (
                MARGIN, MARGIN - 14, _esc(winansi(foot))))
            data = zlib.compress(b"\n".join(ops))
            content = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream" % (len(data), data))
            kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Resources << /Font << %s >> >> /Contents %d 0 R >>" % (
                pages_id, PAGE_W, PAGE_H, fonts, content)))
        objs[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), n)
        objs[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
        info = add(b"<< /Title (%s) /Producer (OpenViewer) >>" % _esc(winansi(self.title)))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, b in enumerate(objs, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n%s\nendobj\n" % (i, b)
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
        out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, info, xref)
        return bytes(out)
