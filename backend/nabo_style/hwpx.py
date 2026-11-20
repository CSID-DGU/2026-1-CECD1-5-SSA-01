"""비용추계서 초안 HTML → 한글 문서(.hwpx).

report.build / build_reply가 만든 HTML 초안을 그대로 옮긴다. 화면 초안과 hwpx의 숫자·문장이 늘 같다.
- 머리(header.xml)는 저장소의 비용추계서 서식 hwpx 것을 쓴다. 이 문서용 글자·문단·테두리 모양은 그 뒤에 덧붙인다.
- 본문(section0.xml)은 새로 쓴다. 쪽 설정(A4·여백)은 서식 첫 문단의 secPr을 그대로 쓴다.
- 줄 배치(linesegarray)는 넣지 않는다. 한글이 파일을 열 때 다시 계산한다.
"""
from __future__ import annotations

import io
import math
import re
import time
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.sax.saxutils import escape

TEMPLATE = (Path(__file__).resolve().parents[2] / "archive" / "forms" / "비용추계서"
            / "[별지 제1호서식] 비용추계서(경기도 의안의 비용 추계에 관한 조례).hwpx")
TEXT_W = 48190  # A4 폭 59528 − 좌우 여백 5669×2 (HWPUNIT)
FONT = {"명조": 5, "고딕": 9, "돋움": 4}  # 서식 header의 글꼴 번호(모든 언어 같은 목록)


# ── HTML → 블록 ─────────────────────────────────────────────────────────────
class _Parser(HTMLParser):
    BLOCK = {"h1", "h2", "h3", "p", "li"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple] = []
        self.skip = 0                       # <style>·<title>·<div class=bar> 안
        self.cur: dict | None = None        # 쓰는 중인 문단 {kind, text}
        self.table: dict | None = None      # {cls, rows: [[cell]]}
        self.cell: dict | None = None       # {th, cls, lines}
        self.list: list[str] = []           # ul/ol 겹
        self.foot_n = 0
        self.cap: list[str] | None = None   # div.cap 안 span 글

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if self.skip:
            self.skip += tag not in ("br", "meta", "img", "input")
            return
        if tag in ("style", "title", "script", "button") or (tag == "div" and "bar" in cls.split()):
            self.skip = 1
            return
        if tag == "div" and "cap" in cls.split():
            self.cap = []
        elif tag == "span" and self.cap is not None:
            self.cur = dict(kind="cap", text="")
        elif tag == "table":
            self._flush()
            self.table = dict(cls=cls, rows=[])
        elif tag == "tr" and self.table is not None:
            self.table["rows"].append(dict(cls=cls, cells=[]))
        elif tag in ("td", "th") and self.table is not None:
            self.cell = dict(th=tag == "th", cls=cls, lines=[""])
            self.table["rows"][-1]["cells"].append(self.cell)
        elif tag == "br":
            if self.cell is not None:
                self.cell["lines"].append("")
            elif self.cur is not None:
                self.cur["text"] += "\n"
        elif tag in ("ul", "ol"):
            self.list.append("foot" if "foot" in cls.split() else tag)
            if "foot" in cls.split():
                self.foot_n = 0
        elif tag in self.BLOCK and self.cell is None:
            self._flush()
            kind = tag
            if tag == "p":
                kind = next((k for k in ("q", "d", "note", "draft", "sub-t") if k in cls.split()), "p")
            elif tag == "li":
                kind = "foot" if self.list and self.list[-1] == "foot" else "li"
                if kind == "foot":
                    self.foot_n += 1
            self.cur = dict(kind=kind, text="")
        elif tag == "sup":
            self._text("")

    def handle_endtag(self, tag):
        if self.skip:
            self.skip -= 1
            return
        if tag == "span" and self.cap is not None and self.cur and self.cur["kind"] == "cap":
            self.cap.append(_squash(self.cur["text"]))
            self.cur = None
        elif tag == "div" and self.cap is not None:
            self.blocks.append(("cap", *(self.cap + ["", ""])[:2]))
            self.cap = None
        elif tag in ("td", "th"):
            self.cell = None
        elif tag == "table" and self.table is not None:
            self.blocks.append(("table", self.table))
            self.table = None
        elif tag in ("ul", "ol") and self.list:
            self.list.pop()
        elif tag in self.BLOCK and self.cell is None:
            self._flush()

    def handle_data(self, data):
        if not self.skip:
            self._text(data)

    def _text(self, data):
        if self.cell is not None:
            self.cell["lines"][-1] += data
        elif self.cur is not None:
            self.cur["text"] += data

    def _flush(self):
        if self.cur and self.cur["kind"] != "cap":
            text = "\n".join(_squash(x) for x in self.cur["text"].split("\n")).strip()
            if text:
                kind = self.cur["kind"]
                if kind == "foot":
                    text = f"{self.foot_n}) {text}"
                elif kind == "li":
                    text = f"◦ {text}"
                self.blocks.append((kind, text))
        self.cur = None


def _squash(s: str) -> str:
    return re.sub(r"[ \t\r\n ]+", " ", s).strip()


def html_blocks(page: str) -> list[tuple]:
    p = _Parser()
    p.feed(page)
    p._flush()
    for b in p.blocks:  # 표 칸 글도 공백 정리
        if b[0] == "table":
            for row in b[1]["rows"]:
                for c in row["cells"]:
                    c["lines"] = [_squash(x) for x in c["lines"]] or [""]
    return p.blocks


# ── 머리(header.xml): 이 문서용 모양 덧붙이기 ─────────────────────────────────
CHAR = {  # 이름: (크기 pt×100, 굵게, 글꼴, 색)
    "title": (2000, True, "고딕", "#000000"), "sub": (1300, False, "명조", "#000000"),
    "h2": (1500, True, "고딕", "#000000"), "h3": (1300, True, "고딕", "#000000"),
    "body": (1250, False, "명조", "#000000"), "note": (1000, False, "돋움", "#333333"),
    "draft": (950, False, "돋움", "#B45309"), "cell": (1000, False, "돋움", "#000000"),
    "th": (1000, True, "돋움", "#000000"), "cap": (1050, True, "돋움", "#000000"),
}
PARA = {  # 이름: (정렬, 왼쪽 여백, 첫 줄(음수=내어쓰기), 위 간격, 아래 간격, 줄 간격%)
    "title": ("CENTER", 0, 0, 1200, 200, 140), "sub": ("CENTER", 0, 0, 0, 1200, 140),
    "h2": ("LEFT", 0, 0, 1800, 500, 150), "h3": ("LEFT", 0, 0, 1000, 300, 150),
    "q": ("JUSTIFY", 1400, -1400, 500, 100, 160), "d": ("JUSTIFY", 2800, -1400, 100, 100, 160),
    "p": ("JUSTIFY", 0, 0, 300, 100, 160), "note": ("LEFT", 0, 0, 200, 100, 140),
    "left": ("LEFT", 0, 0, 0, 0, 130), "right": ("RIGHT", 0, 0, 0, 0, 130),
    "center": ("CENTER", 0, 0, 0, 0, 130), "capl": ("LEFT", 0, 0, 600, 100, 130),
}


def _header(xml: str) -> tuple[str, dict, dict, dict]:
    ids_c, ids_p, ids_b = {}, {}, {}
    # 글자 모양: 서식의 charPr 7(휴먼명조 14pt 굵게)을 본떠 크기·굵기·글꼴·색만 바꾼다
    base_c = re.search(r'<hh:charPr id="7".*?</hh:charPr>', xml, re.S).group(0)
    n = int(re.search(r'<hh:charProperties itemCnt="(\d+)"', xml).group(1))
    add = []
    for i, (name, (size, bold, font, color)) in enumerate(CHAR.items()):
        cid = n + i
        x = re.sub(r'id="7"', f'id="{cid}"', base_c, count=1)
        x = re.sub(r'height="\d+"', f'height="{size}"', x, count=1)
        x = re.sub(r'textColor="[^"]+"', f'textColor="{color}"', x, count=1)
        f = FONT[font]
        x = re.sub(r"<hh:fontRef [^>]*/>", f'<hh:fontRef hangul="{f}" latin="{f}" hanja="{f}" japanese="{f}" '
                   f'other="{f}" symbol="{f}" user="{f}"/>', x, count=1)
        x = x if bold else x.replace("<hh:bold/>", "")
        add.append(x)
        ids_c[name] = cid
    xml = xml.replace("</hh:charProperties>", "".join(add) + "</hh:charProperties>", 1)
    xml = re.sub(r'<hh:charProperties itemCnt="\d+"', f'<hh:charProperties itemCnt="{n + len(CHAR)}"', xml, count=1)

    # 문단 모양: paraPr 12(가운데·130%)를 본떠 정렬·여백·간격만 바꾼다
    base_p = re.search(r'<hh:paraPr id="12".*?</hh:paraPr>', xml, re.S).group(0)
    n = int(re.search(r'<hh:paraProperties itemCnt="(\d+)"', xml).group(1))
    add = []
    for i, (name, (align, left, intent, prev, nxt, line)) in enumerate(PARA.items()):
        pid = n + i
        x = re.sub(r'id="12"', f'id="{pid}"', base_p, count=1)
        x = re.sub(r'<hh:align horizontal="\w+"', f'<hh:align horizontal="{align}"', x)
        for tag, v in (("intent", intent), ("left", left), ("prev", prev), ("next", nxt)):
            x = re.sub(rf'<hc:{tag} value="-?\d+"', f'<hc:{tag} value="{v}"', x)
        x = re.sub(r'<hh:lineSpacing type="PERCENT" value="\d+"', f'<hh:lineSpacing type="PERCENT" value="{line}"', x)
        add.append(x)
        ids_p[name] = pid
    xml = xml.replace("</hh:paraProperties>", "".join(add) + "</hh:paraProperties>", 1)
    xml = re.sub(r'<hh:paraProperties itemCnt="\d+"', f'<hh:paraProperties itemCnt="{n + len(PARA)}"', xml, count=1)

    # 테두리: 칸(실선 0.12mm)과 머리칸(실선 + 옅은 회색 바탕)
    base_b = re.search(r'<hh:borderFill id="5".*?</hh:borderFill>', xml, re.S).group(0)
    n = int(re.search(r'<hh:borderFills itemCnt="(\d+)"', xml).group(1))
    cell = re.sub(r'id="5"', f'id="{n + 1}"', base_b, count=1)
    head = re.sub(r'id="5"', f'id="{n + 2}"', base_b, count=1).replace(
        "</hh:borderFill>", '<hc:fillBrush><hc:winBrush faceColor="#EEF1F6" hatchColor="#999999" alpha="0"/>'
                            "</hc:fillBrush></hh:borderFill>")
    xml = xml.replace("</hh:borderFills>", cell + head + "</hh:borderFills>", 1)
    xml = re.sub(r'<hh:borderFills itemCnt="\d+"', f'<hh:borderFills itemCnt="{n + 2}"', xml, count=1)
    ids_b.update(cell=n + 1, head=n + 2)
    return xml, ids_c, ids_p, ids_b


# ── 본문(section0.xml) ───────────────────────────────────────────────────────
def _t(s: str) -> str:
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s))


def _para(text: str, p: int, c: int) -> str:
    """문단 하나(줄바꿈은 같은 모양의 문단으로 나눈다)."""
    return "".join(f'<hp:p id="0" paraPrIDRef="{p}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                   f'<hp:run charPrIDRef="{c}"><hp:t>{_t(x)}</hp:t></hp:run></hp:p>' for x in text.split("\n"))


def _width(s: str) -> float:
    """글자 폭(한글 1, 숫자·영문 0.55) — 칸 너비와 줄 수 어림."""
    return sum(1 if ord(ch) > 0x2E80 else 0.55 for ch in s)


NUMERIC = re.compile(r"^[−\-+＋－]?[\d,.]+%?$|^[○×\-–]$")


def _table(t: dict, ids, tid: int) -> str:
    C, P, B = ids
    rows = [r for r in t["rows"] if r["cells"]]
    cols = max(len(r["cells"]) for r in rows)
    meta = "meta" in t["cls"].split()
    num = "num" in t["cls"].split()
    total_w = 26000 if meta else TEXT_W
    # 칸 너비: 칸마다 가장 긴 줄(최대 36자)의 비율, 최소 3자
    need = [3.0] * cols
    for r in rows:
        for j, c in enumerate(r["cells"]):
            need[j] = max(need[j], min(36.0, max(_width(x) for x in c["lines"]) + 1))
    widths = [int(total_w * w / sum(need)) for w in need]
    widths[-1] += total_w - sum(widths)
    out, heights = [], []
    head_rows = 1 if all(c["th"] for c in rows[0]["cells"]) else 0
    for i, r in enumerate(rows):
        cells = r["cells"] + [dict(th=False, cls="", lines=[""])] * (cols - len(r["cells"]))
        tcs, lines_max = [], 1
        for j, c in enumerate(cells):
            th = c["th"] and not ("sub" in r["cls"].split())
            if th or "c" in c["cls"].split() or (c["lines"] and NUMERIC.match(c["lines"][0] or "-") and not num):
                align = "center"
            elif num and not c["th"] and NUMERIC.match((c["lines"][0] or "0").replace(" ", "")):
                align = "right"
            else:
                align = "left"
            per_line = max(1, (widths[j] - 1020) / 1000)
            n_lines = sum(max(1, math.ceil(_width(x) / per_line)) for x in c["lines"])
            lines_max = max(lines_max, n_lines)
            paras = "".join(_para(x, P[align], C["th" if th else "cell"]) for x in c["lines"])
            tcs.append((j, th, paras))
        h = 282 + int(lines_max * 1000 * 1.45)
        heights.append(h)
        cells_xml = "".join(
            f'<hp:tc name="" header="{1 if i < head_rows else 0}" hasMargin="0" protect="0" editable="0" dirty="0" '
            f'borderFillIDRef="{B["head"] if th else B["cell"]}"><hp:subList id="" textDirection="HORIZONTAL" '
            f'lineWrap="BREAK" vertAlign="CENTER" linkListIDRef="0" linkListNextIDRef="0" textWidth="0" textHeight="0" '
            f'hasTextRef="0" hasNumRef="0">{paras}</hp:subList><hp:cellAddr colAddr="{j}" rowAddr="{i}"/>'
            f'<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="{widths[j]}" height="{h}"/>'
            f'<hp:cellMargin left="510" right="510" top="141" bottom="141"/></hp:tc>'
            for j, th, paras in tcs)
        out.append(f"<hp:tr>{cells_xml}</hp:tr>")
    tbl = (f'<hp:tbl id="{tid}" zOrder="{tid % 1000}" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" '
           f'lock="0" dropcapstyle="None" pageBreak="CELL" repeatHeader="{head_rows}" rowCnt="{len(rows)}" colCnt="{cols}" '
           f'cellSpacing="0" borderFillIDRef="{B["cell"]}" noAdjust="0"><hp:sz width="{total_w}" widthRelTo="ABSOLUTE" '
           f'height="{sum(heights)}" heightRelTo="ABSOLUTE" protect="0"/><hp:pos treatAsChar="1" affectLSpacing="0" '
           f'flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" vertRelTo="PARA" horzRelTo="COLUMN" vertAlign="TOP" '
           f'horzAlign="LEFT" vertOffset="0" horzOffset="0"/><hp:outMargin left="0" right="0" top="0" bottom="0"/>'
           f'<hp:inMargin left="510" right="510" top="141" bottom="141"/>{"".join(out)}</hp:tbl>')
    return (f'<hp:p id="0" paraPrIDRef="{P["right" if meta else "left"]}" styleIDRef="0" pageBreak="0" columnBreak="0" '
            f'merged="0"><hp:run charPrIDRef="{C["cell"]}">{tbl}</hp:run><hp:run charPrIDRef="{C["cell"]}"><hp:t/></hp:run></hp:p>')


def _section(template_sec: str, blocks: list[tuple], ids) -> str:
    C, P, _ = ids
    # 첫 문단: 서식의 쪽 설정(secPr)·단 설정만 남기고 글은 비운다
    head_end = template_sec.find("<hp:p ")
    first_end = template_sec.find("</hp:p>", head_end) + len("</hp:p>")
    first = template_sec[head_end:first_end]
    first = re.sub(r"<hp:t>.*?</hp:t>", "", first, flags=re.S)
    first = re.sub(r"<hp:linesegarray>.*?</hp:linesegarray>", "", first, flags=re.S)
    body = [template_sec[:head_end], first]
    style = {"h1": ("title", "title"), "sub-t": ("sub", "sub"), "h2": ("h2", "h2"), "h3": ("h3", "h3"),
             "q": ("q", "body"), "d": ("d", "body"), "p": ("p", "body"), "li": ("d", "body"),
             "note": ("note", "note"), "draft": ("note", "draft"), "foot": ("note", "note")}
    tid = 1900000000
    for b in blocks:
        if b[0] == "table":
            tid += 1
            body.append(_table(b[1], ids, tid))
        elif b[0] == "cap":
            body.append(_para(b[1], P["capl"], C["cap"]))
            if b[2]:
                body.append(_para(b[2], P["right"], C["note"]))
        else:
            p, c = style.get(b[0], ("p", "body"))
            body.append(_para(b[1], P[p], C[c]))
    body.append("</hs:sec>")
    return "".join(body)


def from_html(page: str, title: str = "") -> bytes:
    """HTML 초안 한 벌 → .hwpx 바이트."""
    blocks = html_blocks(page)
    title = title or next((b[1] for b in blocks if b[0] == "h1"), "비용추계서 초안")
    with zipfile.ZipFile(TEMPLATE) as z:
        files = {n: z.read(n) for n in z.namelist()}
    header, c, p, b = _header(files["Contents/header.xml"].decode("utf-8"))
    sec = _section(files["Contents/section0.xml"].decode("utf-8"), blocks, (c, p, b))
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    hpf = files["Contents/content.hpf"].decode("utf-8")
    hpf = re.sub(r"<opf:title>.*?</opf:title>", f"<opf:title>{_t(title)}</opf:title>", hpf, flags=re.S)
    hpf = re.sub(r'(name="(?:CreatedDate|ModifiedDate)" content="text">)[^<]*', rf"\g<1>{now}", hpf)
    hpf = re.sub(r'(name="(?:creator|lastsaveby)" content="text">)[^<]*', r"\g<1>비용추계 자동화 시스템", hpf)
    hpf = re.sub(r'(name="date" content="text">)[^<]*', r"\g<1>", hpf)
    files.update({"Contents/header.xml": header.encode("utf-8"), "Contents/section0.xml": sec.encode("utf-8"),
                  "Contents/content.hpf": hpf.encode("utf-8")})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        out.writestr(zipfile.ZipInfo("mimetype"), files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            out.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()
