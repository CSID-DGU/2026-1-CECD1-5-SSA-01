"""판단 사례집: 국회예산정책처가 재정수반요인마다 실제로 어떻게 판단했는지 회답 문서에서 뽑는다.

- 비용추계서 Ⅲ-1 '재정수반요인별 추계 여부' 표: ○ / × / 미대상 / 미첨부N호 + 사유
- 비용추계서 Ⅱ·미첨부사유서 Ⅰ '재정수반요인' 표: 조·항(조제목), 주요내용, 의무·재량
- 미첨부사유서 Ⅱ '근거 규정': 1·2·3호

PDF 표는 텍스트 순서가 섞여 나오므로 공백을 지운 텍스트에서 행 패턴으로 찾는다.

  python3 -m backend.nabo_style.research.casebook      # → generated/nabo_style/casebook.jsonl
"""
from __future__ import annotations

import json
import re
from collections import Counter

from backend.erce_web.config import GENERATED_DIR
from backend.nabo_style import precedents

CORPUS = GENERATED_DIR / "assembly_22_triage" / "corpus.jsonl"
OUT = GENERATED_DIR / "nabo_style" / "casebook.jsonl"
REPLY_DATES = GENERATED_DIR / "nabo_style" / "reply_dates.json"

CLAUSE = r"(?:안|법률안|제정안)?제\d+조(?:의\d+)?"
TITLE = r"\(([^()]{1,40})\)"
FACTOR_ROW = re.compile(rf"(?<!\d)(\d{{1,2}})({CLAUSE}){TITLE}(?:제\d+항(?:[ㆍ·,]제?\d+항)*)?(.{{4,400}}?)(의무규정|재량규정)")
# marks as printed: ○/〇(U+3007)/◯(U+25EF)/O = 추계, ×/X = 미추계, -/―/–/—/─ = 미대상 (or '― 미첨부 제3호')
EST_ROW = re.compile(rf"(?<!\d)(\d{{1,2}})({CLAUSE}){TITLE}([^○〇◯×X\-―–—─]{{0,40}}?)(○|〇|◯|O|×|X|미대상|미첨부[123]호|추계곤란|-|―|–|—|─)")
# the Ⅲ-1 table itself; its heading is often followed at once by the next heading ('2.비용추계의총괄적전제') in the
# extracted text, with the table rows printed later, so the rows are read from the table header, not the heading
# some estimates print the row as '1 국가의책무(안제3조) ×' (title first)
_MARKS = r"(○|〇|◯|O|×|X|미대상|미첨부[123]호|추계곤란|-|―|–|—|─)"
EST_ROW_REV = re.compile(rf"(?<!\d)(\d{{1,2}})([^()\d]{{2,40}})\(({CLAUSE})\)([^○〇◯×X\-―–—─]{{0,40}}?){_MARKS}")
EST_TABLE = re.compile(r"연번조[·･ㆍ]항\(조제목\)추계여부")
GROUND_ROW = re.compile(rf"({CLAUSE}){TITLE}[^가-힣]{{0,20}}?.{{0,40}}?제([123])호[:：]")


def _flat(text: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"―\s*\d+\s*―", "", text or ""))


def _section(flat: str, start: str, ends: tuple[str, ...]) -> str:
    i = flat.find(start)
    if i < 0:
        return ""
    j = min([k for k in (flat.find(e, i + len(start)) for e in ends) if k > 0] or [len(flat)])
    return flat[i:j]


# Why NABO decided as it did. Checked in order; boilerplate ('선언적·권고적인 형식으로 규정되는 등') is ignored.
BASIS = [
    ("유사사례 단가", r"유사사례|유사(한)?사업|유사기관|준용하여|참고하여추계|참조하여추계|사례를(참고|참조|적용)"),
    ("부처 제출자료", r"제출(한)?자료|자료를(바탕|토대)|제출의견"),
    ("과거 실적·추세", r"실적|추세|연평균증가|최근\d+년"),
    ("공식 통계", r"통계청|주민등록|인구추계|통계(를|에)"),
    ("이미 시행 중", r"이미|실시중|운영중|시행중|예산에반영|사업내용에반영|기사업명문화"),
    ("기존 인력·조직으로 수행", r"기존(인력|조직|직원|정원|위원회|시스템|기구)"),
    ("하위법령에 위임", r"(대통령령|시행령|부령|고시|조례)(으로|에)?[^。]{0,20}(정하|위임)|구체적[^。]{0,30}(정해지지|확정되지|규정되지)"),
    ("건수·수요 예측 불가", r"(신청|발생|청구|이용|참여|지정|선정)[^。]{0,30}(건수|인원|규모|수)?[^。]{0,30}(예측|추정|가정)[^。]{0,10}(어렵|곤란|한계|없|불가)"),
    ("지원 범위·방식 미정", r"지원(의|할)?(범위|규모|대상|내용|방식|수준|항목)[^。]{0,40}(알수없|예측|정해지지|확정|어렵)"),
    ("관련 자료 없음", r"(자료|통계|실적)[^。]{0,15}(부재|없어|없으|존재하지)"),
    ("계획·규모 미정", r"(계획|규모|입지|부지|설계|조직)[^。]{0,30}(수립되지|정해지지|확정되지|미정|알수없)"),
    ("재량 규정", r"재량|임의규정|할수있도록"),
]
BOILERPLATE = re.compile(r"(제3호:)?의안의내용이선언적[·ㆍ]권고적인형식으로규정되는등기술적으로추계가어려운경우")


def basis_of(reason: str) -> list[str]:
    text = BOILERPLATE.sub("", reason or "")
    return [name for name, pat in BASIS if re.search(pat, text)]


def _decision_from_reason(mark: str, reason: str) -> str:
    """Normalise one Ⅲ-1 row to our decision vocabulary."""
    if mark in ("○", "〇", "◯", "O"):
        return "추계"
    if mark.startswith("미첨부"):
        return mark[3:]
    if mark in ("-", "―", "–", "—", "─"):  # dash = 미대상, unless the remark names a 미첨부 ground ('― 미첨부 제3호')
        ground = re.search(r"미첨부(?:사유)?제?([123])호", reason)
        if ground:
            return f"{ground.group(1)}호"
        # a dash inside a 3호 remark when the real mark was lost in extraction ('…추계가어려움-…산출이불가함');
        # a remark that says 미대상 is 미대상 even when it calls the clause 선언적
        if "미대상" not in reason[:40] and re.search(r"선언적|추계가(어려|곤란)|산출(이)?불가|추정하기(가)?(어렵|곤란)|예측하기(가)?(어렵|곤란)", reason):
            return "3호"
        return "재정영향없음"
    if mark == "미대상" or re.search(r"기존인력|기존예산|추가재정소요(는|가)?발생하지|재정소요가없|기존사업|이미시행", reason):
        return "재정영향없음"
    if "10억" in reason:
        return "1호"
    return "3호"


# '안제16조의2신설(농산물가격안정제도)': 조문 번호와 제목 사이에 신설·개정이 끼는 표기도 있다(미첨부 사유서 459건)
CHANGE = r"(?:신설|개정|삭제)?"
ROW_START = re.compile(rf"(?<!\d)(\d{{1,2}})({CLAUSE})(?:제\d+항(?:(?:및|부터|ㆍ|·|,)제?\d+항)*(?:까지)?)?{CHANGE}{TITLE}(?:제\d+항(?:[ㆍ·,]제?\d+항)*)?")
LABEL = re.compile(r"의무규정|재량규정")
FACTOR_TABLE = re.compile(r"연번조[·･ㆍ]항\(조제목\)주요내용")
FACTOR_END = re.compile(r"Ⅱ\.|Ⅲ\.|2\.상세사유|연번조[·･ㆍ]항\(조제목\)(?!주요내용)")


def _factors(flat: str) -> dict[tuple[str, str], dict]:
    """Rows of the 재정수반요인 table. A row runs to the start of the next one; long rows (a clause quoted
    with its items, a footnote or a repeated header in between) put the 의무·재량 label far from the title."""
    out = {}
    starts = list(ROW_START.finditer(flat))
    for i, m in enumerate(starts):
        span = flat[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(flat)][:3000]
        label = LABEL.search(span)
        if not label or label.start() < 4:
            continue
        key = (m.group(2).lstrip("안법률제정"), m.group(3))
        out.setdefault(key, dict(content=span[:label.start()][:200], mandatory=label.group() == "의무규정"))
    return out or _unlabelled_factors(flat)


def _unlabelled_factors(flat: str) -> dict[tuple[str, str], dict]:
    """비고 칸에 의무·재량 표시가 없는 요인표('…면제-' 처럼 비고가 '-'): 표 머리('조·항(조제목)주요내용') 아래의
    행만 읽는다 — 근거규정 표의 행('1안제121조의36(…)제3호:')을 요인으로 잘못 읽지 않게."""
    out = {}
    for head in FACTOR_TABLE.finditer(flat):
        rest = flat[head.end():]
        stop = FACTOR_END.search(rest)
        seg = rest[:stop.start() if stop else len(rest)]
        starts = list(ROW_START.finditer(seg))
        for i, m in enumerate(starts):
            span = seg[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(seg)]
            key = (m.group(2).lstrip("안법률제정"), m.group(3))
            label = LABEL.search(span)
            out.setdefault(key, dict(content=re.sub(r"^(신설|개정|삭제)", "", span[:label.start() if label else 200])[:200],
                                     mandatory=label.group() == "의무규정" if label else None))
    return out


def from_estimate(r: dict) -> list[dict]:
    flat = _flat(r["reply_text"])
    factors = _factors(flat)
    head = EST_TABLE.search(flat)
    sec = _section(flat[head.start():], "연번", ("3.재정수반요인별", "Ⅳ.")) if head else ""
    rows, seen = [], set()
    # (start, end, clause, title, filler, mark) from either row layout
    marks = sorted([(m.start(), m.end(), m.group(2), m.group(3), m.group(4), m.group(5)) for m in EST_ROW.finditer(sec)]
                   + [(m.start(), m.end(), m.group(3), m.group(2), m.group(4), m.group(5)) for m in EST_ROW_REV.finditer(sec)])
    for i, (start, stop, clause, title, filler, mark) in enumerate(marks):
        key = (clause.lstrip("안법률제정"), title)
        if key in seen or re.search(r"\d안?제\d+조(의\d+)?\(", filler):  # mark lost: the next row's mark is not ours
            continue
        seen.add(key)
        end = marks[i + 1][0] if i + 1 < len(marks) else len(sec)
        reason = re.split(r"연번조[·･ㆍ]항|❑", sec[stop:end])[0][:300]
        f = factors.get(key, {})
        rows.append(dict(clause=key[0], title=key[1], content=f.get("content", ""), mandatory=f.get("mandatory"),
                         decision=_decision_from_reason(mark, filler + reason), reason=reason.strip("-–― ")))
    if not rows and len(factors) > 1:  # table not readable: the per-factor decisions are unknown, so leave them out
        return []
    if not rows:  # single-factor estimates often omit the Ⅲ-1 table: that one factor was estimated
        rows = [dict(clause=k[0], title=k[1], content=v["content"], mandatory=v["mandatory"], decision="추계", reason="")
                for k, v in factors.items()]
    # the Ⅲ-1 remark for an estimated factor is usually '-'; its basis is in the premises and detail sections
    premises = _section(flat, "비용추계의총괄적전제", ("Ⅳ.부대의견", "Ⅳ.작성자"))[:4000]
    for x in rows:
        if x["decision"] == "추계" and len(x["reason"]) < 15:
            x["detail"] = premises
    return rows


# Ⅱ '근거 규정' table of a 미첨부사유서; it may break across pages and resume after '2.상세사유'
GROUND_TABLE = re.compile(r"연번조[·･ㆍ]항\(조제목\)(?:추계여부)?(?:미첨부(?:등)?근거규정|비고\((?:추계미실시사유|미실시및미첨부근거규정)\))")
GROUND_END = re.compile(r"❑|2\.상세사유|Ⅲ\.|연번조[·･ㆍ]항\(조제목\)주요내용")
# a title may lose its closing parenthesis in extraction ('(…지원제3호:', '(…결성_3안제24조')
# rows may qualify the clause ('안제18조제1항및제3항(…)') and merged rows list further clauses without a number
QUALIFIER = r"(?:제\d+항(?:(?:및|부터|ㆍ|·|,)제?\d+항)*(?:까지)?)?"
TABLE_ROW = re.compile(rf"(?<!\d)(\d{{1,2}})?({CLAUSE}){QUALIFIER}{CHANGE}\(([^()]{{1,40}}?)(?:\)|(?=[◦∙·•\-]?제[123]호[:：])|_?(?=\d{{1,2}}안?제\d+조))(?:신설)?")
GROUND_CELL = re.compile(r"[◦∙·•\-]?제[123]호[:：]")

NO_COST = re.compile(r"현행사업(이)?존재|비용추계대상에서제외|현행법(조문)?과유사|현행(법상)?정책을유지|기본경비|기존(인력|예산|사업|조직|시스템)|이미|구축되어있|운영중|시행중|추가(적인)?재정소요(는|가)?(없|발생하지)|재정소요가없")


def _ground_of(text: str) -> str | None:
    """One row's cell in the 근거 table; None for an empty cell (merged with the row above)."""
    m = re.match(r"[◦∙·•\-]?제([123])호[:：]", text) or re.search(r"제([123])호[:：]", text)
    if m:
        return f"{m.group(1)}호"
    if len(re.sub(r"[^가-힣]", "", text)) < 4:
        return None
    if "미대상" in text[:30] or NO_COST.search(text):
        return "재정영향없음"
    if "10억" in text:
        return "1호"
    return "3호" if re.search(r"한계|어렵|곤란|불가|예측", text) else None


def _ground_rows(flat: str) -> dict[tuple[str, str], str]:
    """Ground per factor, read row by row: NABO merges the ground cell over consecutive rows, so a row with
    an empty cell takes the ground above it; a row with its own note (미대상, 기본경비 내 집행) has its own.
    The table may resume on the next page without its header: a numbered row whose cell opens with a ground
    ('3안제8조(…)제3호:') starts that continuation, which runs while the row numbers keep counting up."""
    segs = []
    for head in GROUND_TABLE.finditer(flat):
        rest = flat[head.end():]
        stop = [m.start() for m in (GROUND_END.search(rest), GROUND_TABLE.search(rest)) if m]
        segs.append((head.end(), head.end() + (min(stop) if stop else len(rest))))
    if not segs:
        return {}
    for m in TABLE_ROW.finditer(flat):
        if m.group(1) and int(m.group(1)) > 1 and GROUND_CELL.match(flat, m.end()) and not any(a <= m.start() < b for a, b in segs):
            rest = flat[m.start():]
            stop = GROUND_END.search(rest)
            segs.append((m.start(), m.start() + (stop.start() if stop else len(rest))))
    out: dict[tuple[str, str], str] = {}
    last, number, waiting = None, 0, []
    for a, b in sorted(segs):
        seg = flat[a:b]
        rows = list(TABLE_ROW.finditer(seg))
        for i, m in enumerate(rows):
            if m.group(1):
                if int(m.group(1)) <= number and i:  # a stray clause mention, not the next row
                    continue
                number = int(m.group(1))
            key = (m.group(2).lstrip("안법률제정"), m.group(3))
            cell = seg[m.end():rows[i + 1].start() if i + 1 < len(rows) else len(seg)]
            ground = _ground_of(cell)
            if not ground and i + 1 < len(rows) and not rows[i + 1].group(1):
                waiting.append(key)  # one merged row naming two clauses: the cell follows the last of them
                continue
            last = ground or last
            for k in [*waiting, key] if last else ():
                out.setdefault(k, last)
            waiting = []
    return out


def from_statement(r: dict) -> list[dict]:
    flat = _flat(r["reply_text"])
    factors = _factors(flat)
    doc_grounds = sorted(set(re.findall(r"제([123])호[:：]", flat)) | set(re.findall(r"제3조제1항제([123])호", flat)))
    table = _ground_rows(flat)
    per = {(m.group(1).lstrip("안법률제정"), m.group(2)): m.group(3) for m in GROUND_ROW.finditer(flat)}
    full = _section(flat, "2.상세사유", ("Ⅲ.부대의견", "Ⅳ.작성자"))[5:6000]
    detail = full[:395]
    rows = []
    by_clause = {}
    for (clause, _), g in table.items():
        by_clause.setdefault(clause, set()).add(g)
    for key, f in factors.items():
        if table:  # by clause and title; a title garbled in one of the two tables still matches by clause alone
            one = by_clause.get(key[0], set())
            decision = table.get(key) or (next(iter(one)) if len(one) == 1 else None)
            if not decision and len(set(table.values())) == 1:  # '안제4조(책임)안제6조(…)등 제3호': one ground for all
                decision = next(iter(table.values()))
        else:  # no readable 근거 table: fall back to a ground printed next to the clause, or the document's only
            # one — unless some row is 미대상, which that shortcut would turn into the ground
            only = doc_grounds[0] if len(doc_grounds) == 1 and "미대상" not in flat else None
            ground = per.get(key) or only
            decision = ground and f"{ground}호"
        if not decision:
            continue
        # reason은 사유서 앞부분(대개 의안 소개)이라, 조문별 근거를 찾을 수 있게 상세 사유 전체를 statement로 남긴다
        rows.append(dict(clause=key[0], title=key[1], content=f["content"], mandatory=f["mandatory"],
                         decision=decision, reason=detail, statement=full))
    return rows


def reply_date_of(flat: str, propose: str) -> str:
    """회답일 printed on the reply, with the year typo fixed.

    A reply printed before the bill (a pre-request) is real only when the estimate number agrees: numbers run
    through the year (~600 a month), so 24D5613 is a late-2024 request and its "회답일 2024.1.6." is 2025.1.6
    (26 replies, e.g. 2206065, 2205297; 2208255 24E1719 2024.8.5. is a real pre-request).
    """
    when = re.search(r"회답일(\d{4})\.(\d{1,2})\.(\d{1,2})", flat)
    if not when:
        return ""
    y, m, d = (int(x) for x in when.groups())
    no = re.search(r"추계번호(\d\d)[A-Z](\d+)", flat)
    if no and f"{y}-{m:02d}-{d:02d}" < propose:
        year, seq = 2000 + int(no.group(1)), int(no.group(2))
        if year > y or (year == y and seq / 600 > m + 3):
            y += 1
    return f"{y}-{m:02d}-{d:02d}"


def build() -> list[dict]:
    out, dates = [], {}
    for line in CORPUS.open(encoding="utf-8"):
        r = json.loads(line)
        if when := reply_date_of(_flat(r["reply_text"]), r.get("propose_date") or ""):
            dates[r["bill_no"]] = when
        if r["label"] == "비용추계서":
            rows = from_estimate(r)
        elif r["label"] == "미첨부사유서":
            rows = from_statement(r)
        else:
            continue
        reply_date = dates.get(r["bill_no"])
        for x in rows:
            # the bill's own article, so a later bill's clause can be compared with it (NABO's summary paraphrases)
            article = precedents._article(r.get("bill_text") or "", x["title"])[:400]
            out.append(dict(bill_no=r["bill_no"], bill_name=r["bill_name"], propose_date=r["propose_date"],
                            reply_date=reply_date, reply=r["label"], article=article,
                            basis=basis_of(x["reason"]) or basis_of(x.pop("detail", "")),
                            **{k: v for k, v in x.items() if k != "detail"}))
    REPLY_DATES.parent.mkdir(parents=True, exist_ok=True)
    REPLY_DATES.write_text(json.dumps(dates), encoding="utf-8")
    return out


def main() -> None:
    rows = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as fh:
        for x in rows:
            fh.write(json.dumps(x, ensure_ascii=False) + "\n")
    bills = Counter(x["reply"] for x in {(x["bill_no"], x["reply"]): x for x in rows}.values())
    print(f"요인 {len(rows):,}개 · 의안 {sum(bills.values()):,}건 {dict(bills)}")
    print("판단 분포:", dict(Counter(x["decision"] for x in rows).most_common()))
    print("의무/재량:", dict(Counter(x["mandatory"] for x in rows)))
    for d in ("추계", "3호", "재정영향없음"):
        sub = [x for x in rows if x["decision"] == d]
        c = Counter(b for x in sub for b in x["basis"])
        tagged = sum(bool(x["basis"]) for x in sub)
        print(f"근거[{d}] 분류됨 {tagged / max(1, len(sub)):.0%}:", ", ".join(f"{k} {v}" for k, v in c.most_common(6)))


if __name__ == "__main__":
    main()
