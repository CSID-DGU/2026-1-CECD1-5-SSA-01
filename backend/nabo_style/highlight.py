"""원문 하이라이트: 근거로 쓴 문장·숫자가 PDF 어느 쪽에 있는지 그 쪽을 그림으로 그려 노란색으로 칠한다.

실무자가 숫자를 검산할 때 "이 값이 원문 어디에 있나"를 바로 보게 하려는 것. 의안 원문(조문 인용)과
선례 비용추계서(원장 행의 인용)를 같은 방식으로 처리한다. 쪽을 모르면 인용이 가장 많이 맞는 쪽을 찾는다.
"""
from __future__ import annotations

import re

import fitz  # PyMuPDF

LONG = 40  # a quote longer than this is searched piece by piece (PDF text breaks lines and spaces)


def _terms(quote: str) -> list[str]:
    """Search terms for a quote: the whole of a short one, else its numbers and its longer phrases."""
    quote = re.sub(r"\s+", " ", quote or "").strip(" “”\"'")
    if not quote:
        return []
    if len(quote) <= LONG or not re.search(r"\d", quote):
        return [quote]
    numbers = re.findall(r"\d[\d,.]*\d|\d", quote)
    numbers = [n for n in numbers if len(n.replace(",", "")) >= 3]
    words = [w for w in re.split(r"[\s,·()「」『』]+", quote) if len(w) >= 4 and not re.fullmatch(r"[\d,.]+", w)]
    return list(dict.fromkeys(numbers + words))


def _chars(page: fitz.Page) -> tuple[str, list[fitz.Rect]]:
    """The page's text without whitespace, one rect per character (bill PDFs break a clause over many lines)."""
    text, boxes = [], []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for ch in span["chars"]:
                    if not ch["c"].isspace():
                        text.append(ch["c"])
                        boxes.append(fitz.Rect(ch["bbox"]))
    return "".join(text), boxes


def _across_lines(page: fitz.Page, term: str) -> list[fitz.Rect]:
    flat, boxes = _chars(page)
    needle = re.sub(r"\s+", "", term)
    out, start = [], flat.find(needle) if needle else -1
    while start >= 0:
        run = boxes[start:start + len(needle)]
        line: fitz.Rect | None = None  # merge the characters of each printed line into one mark
        for r in run:
            if line is not None and abs(r.y0 - line.y0) < 2 and r.x0 >= line.x0:
                line |= r
            else:
                if line is not None:
                    out.append(line)
                line = fitz.Rect(r)
        if line is not None:
            out.append(line)
        start = flat.find(needle, start + len(needle))
    return out


def _hits(page: fitz.Page, terms: list[str]) -> list[fitz.Rect]:
    rects: list[fitz.Rect] = []
    for t in terms:
        found = page.search_for(t) or _across_lines(page, t)  # Korean PDFs drop spaces and wrap clauses
        rects += found
    return rects


def find_page(doc: fitz.Document, quote: str, hint: int | None = None) -> int | None:
    """1-based page where the quote matches best; the hinted page wins a tie."""
    terms = _terms(quote)
    if not terms:
        return hint if hint and 1 <= hint <= doc.page_count else None
    scores = [(len(_hits(doc[i], terms)), (i + 1) == hint, -i) for i in range(doc.page_count)]
    best = max(range(doc.page_count), key=lambda i: scores[i])
    return best + 1 if scores[best][0] else (hint if hint and 1 <= hint <= doc.page_count else None)


def render(pdf: bytes, quote: str, page: int | None = None, zoom: float = 1.6) -> tuple[bytes, int, int]:
    """PNG of the page holding the quote with every match painted yellow → (png, page, number of marks)."""
    doc = fitz.open(stream=pdf, filetype="pdf")
    try:
        no = find_page(doc, quote, page) or 1
        p = doc[no - 1]
        rects = _hits(p, _terms(quote))
        for r in rects:
            a = p.add_highlight_annot(r)
            a.set_colors(stroke=(1, 0.85, 0.1))
            a.update()
        png = p.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png")
        return png, no, len(rects)
    finally:
        doc.close()


def locate(source: str) -> dict | None:
    """'… 2201908 국민연금법 … 비용추계서 24C1996 · p.3 [표 2] …' → {bill, kind, page} of the cited NABO document."""
    m = re.search(r"(?<!\d)(22\d{5})(?!\d)[^·]*?(비용추계서|미첨부 사유서)", source or "")
    if not m:
        return None
    page = re.search(r"\bp\.\s*(\d+)", source)
    return dict(bill=m.group(1), kind="cost_estimate" if m.group(2) == "비용추계서" else "non_attachment",
                page=int(page.group(1)) if page else None)
