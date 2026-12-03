"""국세청 국세통계(통계청 KOSIS 수록, orgId 133)를 받아 기준단가표에 채운다.

세법 추계서는 「국세통계연보」의 구간별 신고 현황(총급여·종합소득·과세표준·수입금액 규모별 인원·금액)과
세목별 세수를 기준 실적으로 쓴다. 앞선 추계서가 없는 세법 의안도 금액이 나오게 미리 받아 둔다.
추계 중에는 부르지 않는다. 같은 기간 값은 같은 id라 다시 돌려도 중복되지 않는다.

  KOSIS_API_KEY=... python3 -m backend.nabo_style.research.nts_sync

받는 표 (국세통계연보 표 번호):
- 4-2-4 근로소득 연말정산 신고 현황Ⅳ(과세대상근로소득) — 총급여 구간별(결정세액 있는 자) 항목별 인원·금액
- 4-2-6 근로소득 연말정산 신고 현황Ⅵ(과세표준) — 과세표준 구간별 총급여·과세표준·산출·결정세액
- 3-1-4 종합소득세 산출 현황Ⅱ — 종합소득금액·과세표준 구간별 항목별 인원·금액
- 8-2-14 법인세 규모별 신고 현황Ⅱ — 과세표준·수입금액·법인규모별 법인 수·금액
- 4-3-3 거주자의 연금소득 연말정산 신고 현황 — 총연금수령액 구간별
- 2-1-2 연도별·세목별 세수 현황 — 세목별 징수액 연도 계열
코드가 계산한 값(1인당 금액 = 금액÷인원, 실효세율 = 결정세액÷총급여 등)은 따로 행을 두고 note에 계산식을 적는다.
공개일은 KOSIS 최종 변경일(LST_CHN_DE). 다음다음 해를 넘기면 공표 관행(다음 해 12월 국세통계연보)으로 추정한다.
KOSIS에 빠진 해(4-2-4의 2022·2023년 귀속 등)는 행이 없다 — 추계는 그 전 해 행을 쓰고 기준연도를 밝힌다.
"""
from __future__ import annotations

import json
from datetime import date

from backend.nabo_style.ledger import LEDGER
from backend.nabo_style.research.kosis_sync import DATA_URL, META_URL, _get

ORG = "133"
TABLE_URL = "https://kosis.kr/statHtml/statHtml.do?orgId=133&tblId={}"
PUBLISHER = "국세청(통계청 KOSIS 수록)"
FIRST_YEAR = 2014
OWNED = ("nts_",)

# 표마다: tbl, 표 이름, 구간 차원(objL1)의 그룹 [(그룹 이름, 부모 코드, 합계 열 이름, 자식 포함)],
# 항목 차원(objL2) [(코드, 이름)], 측정값 [(ITM 코드, 측정 이름)], 기간 이름(귀속/신고), 비율 정의
WAGE_ITEMS = [
    ("D05", "과세대상근로소득(총급여)"), ("D02", "비과세소득 합계"), ("D0303", "비과세 식대"),
    ("D0302", "출산보육수당(비과세)"), ("D0305", "출산지원금(비과세)"), ("D0306", "자녀보육수당(비과세)"),
    ("D0301", "야간근로수당(비과세)"), ("D09", "인적공제"), ("D0902", "추가공제"),
    ("D1104", "주택임차차입금 원리금 소득공제"), ("D1105", "장기주택저당차입금 이자 소득공제"),
    ("D1306", "신용카드 등 소득공제"), ("D1303", "소기업·소상공인 공제부금 소득공제"), ("D14", "과세표준"),
    ("D15", "산출세액"), ("D1601", "근로소득 세액공제"), ("D1602", "자녀 세액공제"), ("D1622", "혼인 세액공제"),
    ("D1603A", "연금계좌 세액공제(공제세액)"), ("D1611A", "보험료 세액공제(공제세액)"),
    ("D1612A", "의료비 세액공제(공제대상 금액)"), ("D1613A", "의료비 세액공제(공제세액)"),
    ("D1614A", "교육비 세액공제(공제대상 금액)"), ("D1615A", "교육비 세액공제(공제세액)"),
    ("D1617A", "기부금 세액공제(공제세액)"), ("D1618A", "표준세액공제"),
    ("D1620A", "월세액 세액공제(공제대상 금액)"), ("D1621A", "월세액 세액공제(공제세액)"), ("D17", "세액감면 합계"),
    ("D14702A", "중소기업 취업자 소득세 감면"), ("D18", "결정세액")]
TABLES = [
    dict(key="wage", tbl="DT_13301N_A424", no="4-2-4", title="근로소득 연말정산 신고 현황Ⅳ(과세대상근로소득)",
         subject="근로소득 연말정산", axis="총급여 구간별",
         groups=[("", "A01", "합계", False), ("", "A02", "결정세액 있는 자", True), ("", "A03", "결정세액 없는 자", False)],
         items=WAGE_ITEMS, measures=[("C", "인원", "명"), ("E", "금액", "백만원")], period="귀속",
         rate=("effrate", "D18", "D05", "근로소득 실효세율(결정세액÷총급여)"),
         words="총급여 규모별 · 과세대상근로소득 규모별 · 결정세액 있는 자 · 근로소득자 · 직장인 · 연말정산"),
    dict(key="wagebase", tbl="DT_133N_4241", no="4-2-6", title="근로소득 연말정산 신고 현황Ⅵ(과세표준)",
         subject="근로소득 연말정산", axis="과세표준 구간별", groups=[("", "A00", "합계", False), ("", "A00", "", "flat")],
         items=[("B015", "과세대상근로소득(총급여)"), ("B047", "과세표준"), ("B048", "산출세액"), ("B058", "결정세액")],
         measures=[("D001", "인원", "명"), ("E001", "금액", "백만원")], period="귀속",
         rate=("effrate", "B058", "B047", "근로소득 과세표준 대비 결정세액 비율"),
         words="과세표준 규모별 · 소득세 세율 구간 · 기본세율 · 근로소득자"),
    dict(key="global", tbl="DT_133001N_314", no="3-1-4", title="종합소득세 총수입금액에서 납부세액까지 산출 현황Ⅱ(종합소득, 과세표준)",
         subject="종합소득세 신고", axis="", groups=[("종합소득금액 구간별", "A01", "합계", True),
                                                 ("과세표준 구간별", "A02", "합계", True)],
         items=[("B01", "총수입금액"), ("B02", "종합소득금액"), ("B16", "과세표준"), ("B17", "산출세액"),
                ("B1907", "자녀 세액공제"), ("B190902", "의료비 세액공제"), ("B190903", "교육비 세액공제"),
                ("B23", "세액감면"), ("B24", "결정세액"), ("B27", "총결정세액")],
         measures=[("T001", "인원", "명"), ("T003", "금액", "백만원")], period="귀속",
         rate=("effrate", "B24", "B02", "종합소득 실효세율(결정세액÷종합소득금액)"),
         words="종합소득금액 규모별 · 과세표준 규모별 · 종합소득세 확정신고 · 사업소득자 · 개인사업자"),
    dict(key="corp", tbl="DT_13301N_8210", no="8-2-14", title="법인세 규모별 신고 현황 및 점유비Ⅱ(수입금액, 과세표준, 법인규모, 총부담세액)",
         subject="법인세 신고", axis="", groups=[("과세표준 구간별", "T012A", "합계", True), ("수입금액 구간별", "T001A", "합계", True),
                                             ("법인규모별", "T019", "합계", "deep"), ("총부담세액 유무별", "T025", "합계", True)],
         items=[("H001", "전체"), ("H002", "수입금액"), ("H006", "소득금액"), ("H003", "과세표준"), ("H005", "총부담세액")],
         measures=[("T02", "신고법인 수", "개"), ("00", "금액", "백만원")], period="신고", count=("H001", "T02"),
         rate=("effrate", "H005", "H003", "법인세 실효세율(총부담세액÷과세표준)"),
         words="법인세 과세표준 구간별 · 과표구간 · 중소기업 · 중견기업 · 상호출자제한기업 · 법인 수"),
    dict(key="pension", tbl="DT_133N_A446", no="4-3-3", title="거주자의 연금소득 연말정산 신고 현황",
         subject="연금소득 연말정산", axis="", groups=[("총연금수령액 구간별", "15133GBB23", "", True)], items=[("", "")],
         measures=[("16133T2008_0135", "인원", "명"), ("16133T2008_0328", "총연금수령액", "백만원"),
                   ("16134", "총연금액(과세 연금액)", "백만원"), ("16133T2008_0329", "연금소득금액", "백만원"),
                   ("16133T2008_0330", "소득세 결정세액", "백만원")], period="귀속", rate=None,
         words="연금소득자 · 공적연금 · 사적연금 · 연금소득세 · 국민연금 수령자"),
]
SLUG = {"과세표준 구간별": "base", "수입금액 구간별": "sales", "법인규모별": "size", "총부담세액 유무별": "payer",
        "종합소득금액 구간별": "income"}
REVENUE = dict(tbl="TX_13301_A075", no="2-1-2", title="연도별·세목별 세수 현황", first=2005, items=[
    ("15133SMB00", "국세청 세수 합계"), ("15133SMB00010101", "소득세"), ("15133SMB000101010101", "종합소득세"),
    ("15133SMB000101010102", "근로소득세(신고분)"), ("15133SMB000101010103", "양도소득세"),
    ("15133SMB000101010201", "이자소득세"), ("15133SMB000101010202", "배당소득세"),
    ("15133SMB000101010203", "사업소득세(원천분)"), ("15133SMB000101010204", "근로소득세(원천분)"),
    ("15133SMB000101010205", "기타소득세"), ("15133SMB000101010206", "연금소득세"), ("15133SMB000101010207", "퇴직소득세"),
    ("15133SMB00010102", "법인세"), ("15133SMB00010105", "상속세"), ("15133SMB00010106", "증여세"),
    ("15133SMB00010201", "부가가치세"), ("15133SMB00010202", "개별소비세"), ("15133SMB00010203", "주세"),
    ("15133SMB00010205", "증권거래세"), ("15133SMB000104A", "인지세"), ("15133SMB0003", "교통·에너지·환경세"),
    ("15133SMB0005", "교육세"), ("15133SMB0006", "농어촌특별세"), ("15133SMB0007", "종합부동산세")])


def _num(dt) -> float | None:
    try:
        v = float(str(dt).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return int(v) if v.is_integer() else v


def _published(cells: list[dict], y: int) -> tuple[str, bool]:
    chg = max((c.get("LST_CHN_DE") or "") for c in cells) if cells else ""
    if chg and f"{y + 1}-01-01" <= chg <= f"{y + 2}-12-31":
        return chg, True
    return f"{y + 1}-12-31", False


def _meta(tbl: str) -> list[dict]:
    return _get(META_URL, method="getMeta", type="ITM", orgId=ORG, tblId=tbl)


def _columns(spec: dict, meta: list[dict]) -> list[list[tuple[str, str]]]:
    """구간 그룹마다 [(코드, 열 이름)]. 첫 차원(objL1)의 OBJ_ID는 항목(ITEM)이 아닌 첫 번째."""
    obj = next(x["OBJ_ID"] for x in meta if x["OBJ_ID"] != "ITEM")
    dim = [x for x in meta if x["OBJ_ID"] == obj]
    kids = lambda p: [x for x in dim if x.get("UP_ITM_ID") == p]
    out = []
    for gname, parent, total, mode in spec["groups"]:
        if mode == "flat":  # 부모 없이 나열된 구간(4-2-6): 합계 열을 뺀 전부
            out[-1] += [(x["ITM_ID"], x["ITM_NM"].strip()) for x in dim if x["ITM_ID"] != parent]
            continue
        cols = [(parent, total)] if total else []
        if mode == "deep":  # 법인규모별: 일반법인 아래 중견·상호출자·그외, 그다음 중소기업
            for k in kids(parent):
                cols.append((k["ITM_ID"], k["ITM_NM"].strip()))
                cols += [(g["ITM_ID"], f"{k['ITM_NM'].strip()} 중 {g['ITM_NM'].strip()}") for g in kids(k["ITM_ID"])]
        elif mode:
            cols += [(k["ITM_ID"], k["ITM_NM"].strip()) for k in kids(parent)]
        if spec["key"] == "wage" and out:  # 근로소득: 결정세액 있는 자/없는 자 열을 한 표로
            out[-1] += cols
        else:
            out.append(cols)
    return [[(c, n) for c, n in g] for g in out]


def _row(spec: dict, *, rid: str, indicator: str, name: str, value: dict, unit: str, y: int, pub: tuple[str, bool],
         locator: str, grade: str = "공식 통계", note: str = "") -> dict:
    when = f"{y}년 {spec['period']}" if spec.get("period") else f"{y}년"
    return dict(id=rid, indicator=indicator, name=name, category="국세", value=value, unit=unit, reference_year=y,
                as_of=when, publisher=PUBLISHER, document=f"{y + 1} 국세통계연보 {spec['no']} {spec['title']}",
                locator=locator, published_at=pub[0], published_at_confirmed=pub[1], url=TABLE_URL.format(spec["tbl"]),
                grade=grade, update_cycle_years=1, supersedes=None, learned_from_answer=False, region="00",
                note=" · ".join(x for x in ("KOSIS 오픈API 수집", note, f"검색어: 국세통계연보 {spec['no']} · {spec['words']}",
                                            "" if pub[1] else "공개일은 공표 관행(다음 해 12월 국세통계연보) 추정") if x))


def bracket_rows(spec: dict) -> list[dict]:
    meta = _meta(spec["tbl"])
    groups = _columns(spec, meta)
    codes = list(dict.fromkeys(c for g in groups for c, _ in g))
    items = [c for c, _ in spec["items"] if c]
    params = dict(method="getList", orgId=ORG, tblId=spec["tbl"], itmId="+".join(m for m, _, _ in spec["measures"]) + "+",
                  objL1="+".join(codes) + "+", prdSe="Y", startPrdDe=str(FIRST_YEAR), endPrdDe=str(date.today().year))
    if items:
        params["objL2"] = "+".join(items) + "+"
    cells = _get(DATA_URL, **params)
    by: dict[tuple, float] = {}
    per_year: dict[int, list] = {}
    for c in cells:
        v = _num(c["DT"])
        if v is None:
            continue
        y = int(c["PRD_DE"])
        by[(y, c.get("C2", ""), c["ITM_ID"], c["C1"])] = v
        per_year.setdefault(y, []).append(c)
    out = []
    for y in sorted(per_year):
        pub = _published(per_year[y], y)
        for icode, iname in spec["items"]:
            for gi, cols in enumerate(groups):
                gname = spec["groups"][gi][0] if spec["key"] != "wage" else ""
                axis = gname or spec["axis"]
                gkey = f"_{SLUG[gname]}" if len(groups) > 1 else ""
                vals = {}
                for mcode, mname, unit in spec["measures"]:
                    val = {n: by[(y, icode, mcode, c)] for c, n in cols if (y, icode, mcode, c) in by}
                    vals[mcode] = val
                    if not val:
                        continue
                    ind = f"nts_{spec['key']}{gkey}_{icode or 'all'}_{mcode}"
                    what = " ".join(x for x in (spec["subject"], iname, mname) if x)
                    out.append(_row(spec, rid=f"{ind}:{y}", indicator=ind, name=f"{what} — {axis}, {y}년 {spec['period']}",
                                    value=val, unit=unit, y=y, pub=pub,
                                    locator=f"{axis} · {iname or '전체'} · {mname}({unit})",
                                    note="근로소득은 결정세액 있는 자만 구간별, 없는 자는 합계만" if spec["key"] == "wage" else ""))
                people = next((vals[m] for m, n, u in spec["measures"] if u in ("명", "개")), None)
                if spec.get("count"):  # 법인 수는 '계' 항목에만 있다 — 금액 항목의 1법인당 값은 그 구간 신고법인 수로 나눈다
                    ci, cm = spec["count"]
                    people = {n: by[(y, ci, cm, c)] for c, n in cols if (y, ci, cm, c) in by}
                money = next((vals[m] for m, n, u in spec["measures"] if u == "백만원"), None)
                if people and money and spec["key"] != "pension":
                    per = {n: round(money[n] * 1e6 / people[n]) for n in money if people.get(n)}
                    if per:
                        ind = f"nts_{spec['key']}{gkey}_{icode}_per"
                        unit_per = "원/법인" if spec["key"] == "corp" else "원/명"
                        out.append(_row(spec, rid=f"{ind}:{y}", indicator=ind,
                                        name=f"{spec['subject']} {iname} {'1법인당' if spec['key'] == 'corp' else '1인당'} 평균 금액 — {axis}, {y}년 {spec['period']}",
                                        value=per, unit=unit_per, y=y, pub=pub, grade="공식 통계(코드 계산)",
                                        locator=f"{axis} · {iname} · 금액÷인원",
                                        note="코드 계산: 금액(백만원)×1,000,000 ÷ 인원(같은 구간)"))
            if spec.get("rate") and icode == spec["items"][-1][0]:
                key, num, den, label = spec["rate"]
                money_m = next(m for m, _, u in spec["measures"] if u == "백만원")
                for gi, cols in enumerate(groups):
                    gname = spec["groups"][gi][0] if spec["key"] != "wage" else ""
                    axis = gname or spec["axis"]
                    gkey = f"_{SLUG[gname]}" if len(groups) > 1 else ""
                    rate = {n: round(by[(y, num, money_m, c)] / by[(y, den, money_m, c)] * 100, 4) for c, n in cols
                            if (y, num, money_m, c) in by and by.get((y, den, money_m, c))}
                    if rate:
                        ind = f"nts_{spec['key']}{gkey}_{key}"
                        out.append(_row(spec, rid=f"{ind}:{y}", indicator=ind, name=f"{label} — {axis}, {y}년 {spec['period']}",
                                        value=rate, unit="%", y=y, pub=pub, grade="공식 통계(코드 계산)",
                                        locator=f"{axis} · {label}",
                                        note=f"코드 계산: 같은 구간의 금액 비율 × 100 ({label})"))
    if spec["key"] == "pension":  # 구간 합계(코드 합산) — 원표에 전국 합계 열이 없다
        for r in [r for r in out if r["indicator"].startswith("nts_pension")]:
            r["value"] = dict(r["value"], **{"합계(구간 합산)": sum(r["value"].values())})
            r["note"] += " · '합계(구간 합산)'은 코드가 구간 값을 더한 값"
        for y in sorted(per_year):
            tax = next((r for r in out if r["reference_year"] == y and r["indicator"].endswith("_16133T2008_0330")), None)
            base = next((r for r in out if r["reference_year"] == y and r["indicator"].endswith("_16134")), None)
            if tax and base:
                rate = {n: round(tax["value"][n] / base["value"][n] * 100, 4) for n in tax["value"] if base["value"].get(n)}
                ind = "nts_pension_effrate"
                out.append(_row(spec, rid=f"{ind}:{y}", indicator=ind,
                                name=f"연금소득 실효세율(소득세 결정세액÷총연금액) — 총연금수령액 구간별, {y}년 귀속",
                                value=rate, unit="%", y=y, pub=(tax["published_at"], tax["published_at_confirmed"]),
                                grade="공식 통계(코드 계산)", locator="총연금수령액 구간별 · 결정세액÷총연금액(과세)",
                                note="코드 계산: 같은 구간의 소득세 결정세액 ÷ 총연금액(과세 연금액) × 100"))
    out += _trend_rows(spec, out)
    chain = {}
    for r in sorted(out, key=lambda r: r["reference_year"]):
        r["supersedes"] = chain.get(r["indicator"])
        chain[r["indicator"]] = r["id"]
    return out


def _trend_rows(spec: dict, rows: list[dict]) -> list[dict]:
    """구간표 각 항목의 '합계' 연도 계열: y년 행은 y년까지의 합계를 담는다. 세법 추계서는 최근 몇 년 실적의 연평균 증가율로
    기준연도 값을 늘리는데(공제 인원·공제액 2017~2022년 연평균), 후보에는 최신 해 구간표만 나오므로 추세는 이 행으로 본다.
    근로소득은 '결정세액 있는 자' 합계 계열도 따로(세법 추계서가 대개 이 기준)."""
    keys = [("합계", "", "")] + ([("결정세액 있는 자", "_paid", "(결정세액 있는 자)")] if spec["key"] == "wage" else []) \
        + ([("합계(구간 합산)", "", "")] if spec["key"] == "pension" else [])
    base = [r for r in rows if not r["indicator"].endswith(("_per", "_effrate")) and r["unit"] in ("명", "개", "백만원")]
    by: dict[str, list[dict]] = {}
    for r in base:
        by.setdefault(r["indicator"], []).append(r)
    out = []
    for ind, series in by.items():
        series.sort(key=lambda r: r["reference_year"])
        for key, slug, label in keys:
            pts = [(r["reference_year"], r["value"][key], r) for r in series if key in r["value"]]
            for i, (y, _v, r) in enumerate(pts):
                if i == 0:
                    continue  # 한 해뿐이면 추이가 아님
                hist = {str(yy): vv for yy, vv, _ in pts[:i + 1]}
                stem = r["name"].split(" — ")[0]
                out.append(dict(r, id=f"{ind}_trend{slug}:{y}", indicator=f"{ind}_trend{slug}",
                                name=f"{stem} 합계 추이{label} — {pts[0][0]}~{y}년 {spec['period']}",
                                value=hist, locator=f"{r['locator']} · {key} · 연도별",
                                note=r["note"] + " · 연도별 합계 계열(KOSIS에 없는 해는 빠짐)"))
    return out


def revenue_rows() -> list[dict]:
    """세목별 징수액 연도 계열: 연도 y의 행은 y년까지의 값을 담고 y년 실적 공개일에 공개."""
    spec = dict(REVENUE, key="revenue", period="", words="국세 세수 실적 · 세목별 징수액 · 세수 증가율")
    cells = _get(DATA_URL, method="getList", orgId=ORG, tblId=spec["tbl"], itmId="16133AAB1+",
                 objL1="+".join(c for c, _ in spec["items"]) + "+", prdSe="Y", startPrdDe=str(spec["first"]),
                 endPrdDe=str(date.today().year))
    series: dict[str, dict[str, float]] = {}
    when: dict[int, list] = {}
    for c in cells:
        v = _num(c["DT"])
        if v is not None:
            series.setdefault(c["C1"], {})[c["PRD_DE"]] = v
            when.setdefault(int(c["PRD_DE"]), []).append(c)
    out = []
    for code, name in spec["items"]:
        s = series.get(code) or {}
        prev = None
        for y in sorted(int(k) for k in s):
            if y < FIRST_YEAR:
                continue
            pub = _published([c for c in when[y] if c["C1"] == code], y)
            ind = f"nts_revenue_{code}"
            out.append(dict(_row(spec, rid=f"{ind}:{y}", indicator=ind, name=f"국세 세수 실적 {name} 징수액 — {spec['first']}~{y}년",
                                 value={k: x for k, x in sorted(s.items()) if int(k) <= y}, unit="백만원", y=y, pub=pub,
                                 locator=f"세목별 · {name} · 징수액(백만원)",
                                 note="연도별 징수액 계열(그 해까지)"),
                            as_of=f"{spec['first']}~{y}년", document=f"{y + 1} 국세통계연보 {spec['no']} {spec['title']}",
                            supersedes=prev))
            prev = f"{ind}:{y}"
    return out


def main() -> None:
    new = []
    for spec in TABLES:
        rows = bracket_rows(spec)
        print(f"{spec['no']} {spec['title'][:30]}: {len(rows)}행, 연도 {sorted({r['reference_year'] for r in rows})}")
        new += rows
    rev = revenue_rows()
    print(f"{REVENUE['no']} {REVENUE['title']}: {len(rev)}행")
    new += rev
    ids = [r["id"] for r in new]
    assert len(ids) == len(set(ids)), "id 중복"
    rows = json.loads(LEDGER.read_text(encoding="utf-8"))
    kept = [r for r in rows if not (r.get("indicator") or "").startswith(OWNED)]
    old = {r["id"]: r for r in rows if (r.get("indicator") or "").startswith(OWNED)}
    changed = [r["id"] for r in new if r["id"] in old and old[r["id"]]["value"] != r["value"]]
    LEDGER.write_text(json.dumps(kept + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"국세통계 rows {len(new)} (기존 {len(old)}, 새 {len(set(ids) - set(old))}, 값 변경 {len(changed)})"
          f" → ledger {len(kept) + len(new)} rows")


if __name__ == "__main__":
    main()
