"""전국 시설 수 공식 통계(통계청 KOSIS 수록)를 받아 기준단가표에 채운다.

시설·장비 설치, 기관 배치, 기관 지원 의안은 '전국 ○○ 수 × 단가'로 잡는다. 앞선 추계서가 없어도 시설 수가 나오게
학교(유치원~대학)·어린이집·요양기관(병원·의원·보건소·약국)·노인복지시설(경로당·노인복지관·요양시설)을 미리 받아 둔다.
추계 중에는 부르지 않는다. 같은 기간 값은 같은 id라 다시 돌려도 중복되지 않는다.

  KOSIS_API_KEY=... python3 -m backend.nabo_style.research.facility_sync

행은 (시설 종류, 측정값, 기준 시점)마다 하나이고 값은 {구분: 수}(설립별·유형별·종별)다.
공개일은 KOSIS 최종 변경일(LST_CHN_DE)이 공표 관행 기간 안이면 그 날짜, 아니면 공표 관행으로 추정한다:
교육기본통계 매년 4.1. 기준 → 그해 8월 말, 보육통계 연말 기준 → 다음 해 6월 말, 노인복지시설 현황 연말 기준 → 다음 해 9월 말,
요양기관 현황 분기 말 기준 → 분기 말 3개월 뒤.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from backend.nabo_style.ledger import LEDGER
from backend.nabo_style.research.kosis_sync import DATA_URL, META_URL, _get

FIRST_YEAR = 2014
OWNED = ("fac_",)
URL = "https://kosis.kr/statHtml/statHtml.do?orgId={}&tblId={}"
SCHOOLS = [("001", "유치원"), ("002", "초등학교"), ("003", "중학교"), ("004", "고등학교"), ("005", "특수학교")]
MEASURES = {"학교수": ("학교 수", "개교"), "유치원수": ("유치원 수", "개원"), "학생수": ("학생 수", "명"), "원아수": ("원아 수", "명"),
            "교원수": ("교원 수", "명")}


def _num(dt):
    try:
        v = float(str(dt).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return int(v) if v.is_integer() else v


def _pub(cells: list[dict], lo: date, hi: date, guess: date) -> tuple[str, bool]:
    chg = max((c.get("LST_CHN_DE") or "") for c in cells) if cells else ""
    if chg and lo.isoformat() <= chg <= hi.isoformat():
        return chg, True
    return guess.isoformat(), False


def _row(*, rid, indicator, name, value, unit, y, as_of, pub, org, tbl, publisher, document, locator, note, words):
    return dict(id=rid, indicator=indicator, name=name, category="시설", value=value, unit=unit, reference_year=y,
                as_of=as_of, publisher=publisher, document=document, locator=locator, published_at=pub[0],
                published_at_confirmed=pub[1], url=URL.format(org, tbl), grade="공식 통계", update_cycle_years=1,
                supersedes=None, learned_from_answer=False, region="00",
                note=" · ".join(x for x in ("KOSIS 오픈API 수집", note, f"검색어: {words}",
                                            "" if pub[1] else "공개일은 공표 관행 추정") if x))


def _meta(org: str, tbl: str) -> list[dict]:
    return _get(META_URL, method="getMeta", type="ITM", orgId=org, tblId=tbl)


def school_rows() -> list[dict]:
    """유치원·초·중·고·특수학교: 전국(시도 총계) 설립별(계·국립·공립·사립) 학교 수·학생 수·교원 수."""
    out = []
    for code, kind in SCHOOLS:
        tbl = f"DT_1963003_{code}"
        meta = _meta("334", tbl)
        dims = list(dict.fromkeys(x["OBJ_ID"] for x in meta if x["OBJ_ID"] != "ITEM"))
        region, found, status = dims[0], dims[1], dims[2]  # 시도별 · 설립주체별 · 학교현황별
        founders = [(x["ITM_ID"], x["ITM_NM"].strip()) for x in meta if x["OBJ_ID"] == found and not x.get("UP_ITM_ID")]
        measures = [(x["ITM_ID"], *MEASURES[x["ITM_NM"].strip()]) for x in meta
                    if x["OBJ_ID"] == status and x["ITM_NM"].strip() in MEASURES]
        total = next(x["ITM_ID"] for x in meta if x["OBJ_ID"] == region and x["ITM_NM"].strip() == "총계")
        cells = _get(DATA_URL, method="getList", orgId="334", tblId=tbl, itmId="00+", objL1=total + "+",
                     objL2="+".join(c for c, _ in founders) + "+", objL3="+".join(c for c, *_ in measures) + "+",
                     prdSe="Y", startPrdDe=str(FIRST_YEAR), endPrdDe=str(date.today().year))
        by, when = {}, {}
        for c in cells:
            if (v := _num(c["DT"])) is not None:
                by.setdefault((int(c["PRD_DE"]), c["C3"]), {})[c["C2_NM"].strip()] = v
                when.setdefault(int(c["PRD_DE"]), []).append(c)
        for (y, m), val in sorted(by.items()):
            mname, unit = next((n, u) for c, n, u in measures if c == m)
            pub = _pub(when[y], date(y, 8, 1), date(y, 12, 31), date(y, 8, 31))
            ind = f"fac_school_{code}_{m}"
            out.append(_row(rid=f"{ind}:{y}", indicator=ind, name=f"{kind} {mname} — 전국, 설립별, {y}년 4월 1일 기준",
                            value=val, unit=unit, y=y, as_of=f"{y}-04-01", pub=pub, org="334", tbl=tbl,
                            publisher="교육부·한국교육개발원(통계청 KOSIS 수록)", document=f"{y} 교육기본통계 {kind} 개황",
                            locator=f"시도별 총계 · 설립주체별 · {mname}", note="교육기본통계 공표 관행: 매년 8월 말",
                            words=f"{kind} 수 · 전국 {kind} · 국공립 {kind} · 사립 {kind} · 학교 현황"))
    return out


def higher_ed_rows() -> list[dict]:
    """고등교육기관: 기관 종류별(대학교·전문대학·교육대학·대학원 등, 국·공·사립) 학교 수·재적학생 수·교원 수."""
    tbl = "DT_1963003_010"
    meta = _meta("334", tbl)
    # 기관 종류(최상위)는 전부, 설립별(국·공·사립)은 총계·대학교·전문대학만 — 한 행이 30칸을 넘지 않게
    kinds = [x for x in meta if x["OBJ_ID"] == "IHE" and (not x.get("UP_ITM_ID") or x["UP_ITM_ID"] in ("A", "B", "D"))]
    name_of = {x["ITM_ID"]: x["ITM_NM"].strip() for x in kinds}
    label = {x["ITM_ID"]: (f"{name_of[x['UP_ITM_ID']]} {x['ITM_NM'].strip()}" if x.get("UP_ITM_ID") else x["ITM_NM"].strip())
             for x in kinds}
    measures = [("A_1", "학교 수", "개교"), ("E_0", "재적학생 수", "명"), ("C_1", "교원 수", "명")]
    cells = _get(DATA_URL, method="getList", orgId="334", tblId=tbl, itmId="00+", objL1="+".join(label) + "+",
                 objL2="+".join(m for m, _, _ in measures) + "+", prdSe="Y", startPrdDe=str(FIRST_YEAR),
                 endPrdDe=str(date.today().year))
    by, when = {}, {}
    for c in cells:
        if (v := _num(c["DT"])) is not None:
            by.setdefault((int(c["PRD_DE"]), c["C2"]), {})[label[c["C1"]]] = v
            when.setdefault(int(c["PRD_DE"]), []).append(c)
    out = []
    for (y, m), val in sorted(by.items()):
        mname, unit = next((n, u) for c, n, u in measures if c == m)
        pub = _pub(when[y], date(y, 8, 1), date(y, 12, 31), date(y, 8, 31))
        ind = f"fac_univ_{m}"
        out.append(_row(rid=f"{ind}:{y}", indicator=ind, name=f"고등교육기관(대학) {mname} — 기관 종류·설립별, {y}년 4월 1일 기준",
                        value=val, unit=unit, y=y, as_of=f"{y}-04-01", pub=pub, org="334", tbl=tbl,
                        publisher="교육부·한국교육개발원(통계청 KOSIS 수록)", document=f"{y} 교육기본통계 고등교육기관 개황",
                        locator=f"고등교육기관별 · {mname}", note="교육기본통계 공표 관행: 매년 8월 말",
                        words="대학 수 · 대학교 · 전문대학 · 교육대학 · 대학원 · 국립대학 · 사립대학 · 고등교육기관"))
    return out


def childcare_rows() -> list[dict]:
    tbl = "DT_15407_NN001"
    meta = _meta("112", tbl)
    kinds = [(x["ITM_ID"], x["ITM_NM"].strip()) for x in meta if x["OBJ_ID"] == "A"]
    cells = _get(DATA_URL, method="getList", orgId="112", tblId=tbl, itmId="A+", objL1="+".join(c for c, _ in kinds) + "+",
                 prdSe="Y", startPrdDe=str(FIRST_YEAR), endPrdDe=str(date.today().year))
    by, when = {}, {}
    for c in cells:
        if (v := _num(c["DT"])) is not None:
            by.setdefault(int(c["PRD_DE"]), {})[c["C1_NM"].strip()] = v
            when.setdefault(int(c["PRD_DE"]), []).append(c)
    out = []
    for y, val in sorted(by.items()):
        pub = _pub(when[y], date(y + 1, 1, 1), date(y + 1, 12, 31), date(y + 1, 6, 30))
        out.append(_row(rid=f"fac_childcare:{y}", indicator="fac_childcare", name=f"어린이집 수 — 유형별, {y}년 12월 말 기준",
                        value=val, unit="개소", y=y, as_of=f"{y}-12-31", pub=pub, org="112", tbl=tbl,
                        publisher="교육부(구 보건복지부, 보육통계 · 통계청 KOSIS 수록)", document=f"{y}년 보육통계 어린이집 설치·운영 현황",
                        locator="어린이집 유형별 · 설치 현황", note="보육통계 공표 관행: 다음 해 상반기",
                        words="어린이집 수 · 국공립 어린이집 · 민간 어린이집 · 가정 어린이집 · 직장 어린이집 · 보육시설"))
    return out


def clinic_rows() -> list[dict]:
    """요양기관 종별(상급종합·종합병원·병원·요양병원·의원·치과·한방·보건소·보건지소·보건진료소·약국) 수 — 설립 계·국립·공립.
    해마다 4분기 말 값, 그리고 가장 최근 분기 값."""
    tbl = "DT_HIRA43"
    meta = _meta("354", tbl)
    kinds = [(x["ITM_ID"], x["ITM_NM"].strip()) for x in meta if x["OBJ_ID"] == "1535413101140056HB1"]
    founders = [("1635413103140056S00", "전체", "all"), ("1635413103140056S01", "국립", "national"),
                ("1635413103140056S02", "공립", "public")]
    cells = _get(DATA_URL, method="getList", orgId="354", tblId=tbl, itmId="00+", objL1="+".join(c for c, _ in kinds) + "+",
                 objL2="+".join(c for c, _, _ in founders) + "+", prdSe="Q", startPrdDe=f"{FIRST_YEAR}04",
                 endPrdDe=f"{date.today().year}04")
    by, when = {}, {}
    for c in cells:
        if (v := _num(c["DT"])) is not None:
            by.setdefault((c["PRD_DE"], c["C2"]), {})[c["C1_NM"].strip()] = v
            when.setdefault(c["PRD_DE"], []).append(c)
    latest = max(when)
    out = []
    for (prd, f), val in sorted(by.items()):
        y, q = int(prd[:4]), int(prd[4:])
        if q != 4 and prd != latest:
            continue
        end = date(y + (q == 4), (q * 3) % 12 + 1, 1) - timedelta(days=1)
        guess = date(end.year + (end.month > 9), (end.month + 3 - 1) % 12 + 1, 28)
        pub = _pub(when[prd], end + timedelta(days=1), end + timedelta(days=400), guess)
        fname, slug = next((n, s) for c, n, s in founders if c == f)
        ind = f"fac_clinic_{slug}"
        out.append(_row(rid=f"{ind}:{prd}", indicator=ind,
                        name=f"요양기관(병원·의원·보건소·약국) 수 — 종별, 설립 {fname}, {y}년 {q}분기 말 기준",
                        value=val, unit="개소", y=y, as_of=end.isoformat(), pub=pub, org="354", tbl=tbl,
                        publisher="국민건강보험공단·건강보험심사평가원(통계청 KOSIS 수록)", document=f"설립구분별 종별 요양기관 현황 {y}년 {q}/4분기",
                        locator=f"요양기관 종별 · 설립구분 {fname}", note="요양기관 현황 분기 공표",
                        words="의료기관 수 · 병원 수 · 종합병원 · 상급종합병원 · 요양병원 · 의원 · 보건소 · 보건지소 · 약국 · 공공의료기관"))
    return out


def elderly_rows() -> list[dict]:
    tbl = "DT_117N_B00003"
    meta = _meta("117", tbl)
    kinds = [(x["ITM_ID"], x["ITM_NM"].strip(), x.get("UP_ITM_ID")) for x in meta if x["OBJ_ID"] == "B"]
    cells = _get(DATA_URL, method="getList", orgId="117", tblId=tbl, itmId="217001+217002+",
                 objL1="+".join(c for c, _, _ in kinds) + "+", prdSe="Y", startPrdDe=str(FIRST_YEAR),
                 endPrdDe=str(date.today().year))
    by, when = {}, {}
    for c in cells:
        if (v := _num(c["DT"])) is not None:
            by.setdefault((int(c["PRD_DE"]), c["ITM_ID"]), {})[c["C1_NM"].strip()] = v
            when.setdefault(int(c["PRD_DE"]), []).append(c)
    out = []
    for (y, itm), val in sorted(by.items()):
        what, unit, slug = ("시설 수", "개소", "count") if itm == "217001" else ("입소 정원", "명", "capacity")
        pub = _pub(when[y], date(y + 1, 1, 1), date(y + 1, 12, 31), date(y + 1, 9, 30))
        ind = f"fac_elderly_{slug}"
        out.append(_row(rid=f"{ind}:{y}", indicator=ind, name=f"노인복지시설 {what} — 시설별(경로당·노인복지관·노인요양시설 등), {y}년 12월 말 기준",
                        value=val, unit=unit, y=y, as_of=f"{y}-12-31", pub=pub, org="117", tbl=tbl,
                        publisher="보건복지부(통계청 KOSIS 수록)", document=f"{y + 1} 노인복지시설 현황({y}.12.31. 기준)",
                        locator=f"시설별 · {what}", note="노인복지시설 현황 공표 관행: 다음 해 하반기",
                        words="경로당 수 · 노인복지관 수 · 노인요양시설 · 노인여가복지시설 · 재가노인복지시설 · 양로시설"))
    return out


def _chain(rows: list[dict]) -> list[dict]:
    prev = {}
    for r in sorted(rows, key=lambda r: r["as_of"]):
        r["supersedes"] = prev.get(r["indicator"])
        prev[r["indicator"]] = r["id"]
    return rows


def main() -> None:
    new = []
    for f in (school_rows, higher_ed_rows, childcare_rows, clinic_rows, elderly_rows):
        rows = f()
        print(f"{f.__name__}: {len(rows)}행")
        new += rows
    new = _chain(new)
    ids = [r["id"] for r in new]
    assert len(ids) == len(set(ids)), "id 중복"
    rows = json.loads(LEDGER.read_text(encoding="utf-8"))
    kept = [r for r in rows if not (r.get("indicator") or "").startswith(OWNED)]
    old = {r["id"]: r for r in rows if (r.get("indicator") or "").startswith(OWNED)}
    LEDGER.write_text(json.dumps(kept + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"시설 rows {len(new)} (기존 {len(old)}, 새 {len(set(ids) - set(old))}) → ledger {len(kept) + len(new)} rows")


if __name__ == "__main__":
    main()
