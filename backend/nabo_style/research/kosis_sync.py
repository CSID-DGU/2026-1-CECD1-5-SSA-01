"""통계청 KOSIS 오픈API로 연령별 인구 통계를 받아 기준단가표에 채운다.

추계 중에는 부르지 않는다. 미리(정기적으로) 받아 두고, 추계는 원장만 본다.
같은 기간 값은 같은 id라 다시 돌려도 중복되지 않는다.

  KOSIS_API_KEY=... python3 -m backend.nabo_style.research.kosis_sync

받는 표 (orgId 101):
- DT_1B04006 행정구역(시군구)별/1세별 주민등록인구 — 전국·시도, 연말(2019~) + 최신 월
- DT_1BPA001 성 및 연령별 추계인구 / 전국 — 중위, 원장에 없던 연령대(노인·청년·성인)
- DT_1BPB001 성 및 연령별 추계인구 / 시도 — 중위, 시도별 주요 연령대
- DT_1B04006 시군구 — 인구감소지역 89곳 합산 연령대(연말 2021~)
- DT_1BPA004 구성요소별 추계인구 / 전국 — 중위 출생아수(휴가급여·아동 급여 신규 대상, 2022~2072)
공개일: 주민등록은 KOSIS 최종 변경일(LST_CHN_DE)이 기준월 익월 안이면 그 날짜, 아니면
행정안전부 공표 규정(익월 1일, 주말이면 다음 평일)으로 추정. 추계인구는 KOSIS 전송일(SEND_DE).
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta

import requests

from backend.nabo_style.ledger import LEDGER

DATA_URL = "https://kosis.kr/openapi/Param/statisticsParameterData.do"
META_URL = "https://kosis.kr/openapi/statisticsData.do"
TABLE_URL = "https://kosis.kr/statHtml/statHtml.do?orgId=101&tblId={}"
FIRST_YEAR_END = 2022  # 전국 연말값은 이때부터, 시도는 최신 연말·최신 월만

# 핵심 연령대만 (key, 이름, 포함 연령 판정)
NATIONAL_BANDS = [("under6", "6세 미만(0~5세)", lambda a: a < 6), ("under8", "8세 미만(0~7세)", lambda a: a < 8),
                  ("under18", "18세 미만(0~17세)", lambda a: a < 18), ("19to34", "19~34세", lambda a: 19 <= a <= 34),
                  ("19to39", "19~39세", lambda a: 19 <= a <= 39), ("65plus", "65세 이상", lambda a: a >= 65)]
REGION_BANDS = [("total", "전체", lambda a: True), ("under18", "18세 미만(0~17세)", lambda a: a < 18),
                ("19to39", "19~39세", lambda a: 19 <= a <= 39), ("65plus", "65세 이상", lambda a: a >= 65)]
# 원장에 이미 각세·미만 행(projection_age, projection_under_age 0~18세)이 있어 그 밖의 연령대만
PROJECTION_BANDS = [b for b in NATIONAL_BANDS if b[0] in ("19to34", "19to39", "65plus")]
PROJECTION_SIDO_BANDS = [b for b in REGION_BANDS if b[0] != "19to39"]
OWNED = ("resident_age_", "projection_band_", "projection_sido_", "declining_age_", "projection_births")
# 인구감소지역(행정안전부 고시 2021.10 지정 89곳; 군위군은 2023.7 경북→대구 편입) — 시도별 시군구 이름
DECLINING = {
    "부산": "동구 서구 영도구", "대구": "남구 서구 군위군", "인천": "강화군 옹진군", "경기": "가평군 연천군",
    "강원": "고성군 삼척시 양구군 양양군 영월군 정선군 철원군 태백시 평창군 홍천군 화천군 횡성군",
    "충북": "괴산군 단양군 보은군 영동군 옥천군 제천시",
    "충남": "공주시 금산군 논산시 보령시 부여군 서천군 예산군 청양군 태안군",
    "전북": "고창군 김제시 남원시 무주군 부안군 순창군 임실군 장수군 정읍시 진안군",
    "전남": "강진군 고흥군 곡성군 구례군 담양군 보성군 신안군 영광군 영암군 완도군 장성군 장흥군 진도군 함평군 해남군 화순군",
    "경북": "고령군 문경시 봉화군 상주시 성주군 안동시 영덕군 영양군 영주시 영천시 울릉군 울진군 의성군 청도군 청송군",
    "경남": "거창군 고성군 남해군 밀양시 산청군 의령군 창녕군 하동군 함안군 함양군 합천군"}
SIDO_CODES = {"부산": ["26"], "대구": ["27"], "인천": ["28"], "경기": ["41"], "강원": ["51"], "충북": ["43"],
              "충남": ["44"], "전북": ["52"], "전남": ["46"], "경북": ["47"], "경남": ["48"]}
DECLINING_BANDS = [("under8", "0~7세", lambda a: a < 8), ("8to17", "8~17세", lambda a: 8 <= a <= 17),
                   ("under18", "0~17세", lambda a: a < 18), ("total", "전체", lambda a: True)]
DECLINING_FIRST_YEAR = 2021
# 법안이 쓰는 말로도 찾히게 (키워드 검색은 이름·비고를 본다)
ALIASES = {"under6": "영유아", "under8": "아동수당 대상 연령", "under18": "아동·청소년", "under19": "아동·청소년",
           "60plus": "노인·고령자", "65plus": "노인·고령자·기초연금 연령", "70plus": "노인·고령자",
           "75plus": "노인·고령자", "80plus": "노인·고령자", "85plus": "노인·고령자", "18plus": "성인",
           "19plus": "성인", "19to34": "청년(청년기본법)", "19to39": "청년(지자체 조례)", "15to64": "생산연령인구"}


def _alias(key: str) -> str:
    return f" · 검색어: {ALIASES[key]}" if key in ALIASES else ""


def _key() -> str:
    key = os.environ.get("KOSIS_API_KEY")
    if not key:
        raise SystemExit("KOSIS_API_KEY 환경변수가 필요합니다")
    return key


def _get(url: str, **params) -> list[dict]:
    res = requests.get(url, params=dict(apiKey=_key(), format="json", jsonVD="Y", **params), timeout=120)
    data = res.json()
    if isinstance(data, dict):
        raise RuntimeError(f"KOSIS {params.get('tblId')}: {data.get('errMsg')}")
    return data


def _age(name: str) -> int | None:
    m = re.fullmatch(r"(\d+)세( 이상)?", name.strip())
    return int(m.group(1)) if m else None


def _sum(cells: list[dict], band) -> int:
    return sum(int(float(c["DT"])) for c in cells if (a := _age(c["_age"])) is not None and band(a))


def _next_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _month_end(y: int, m: int) -> date:
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def _resident_published(as_of: date, changed: str) -> tuple[str, bool]:
    rule = _next_weekday(as_of + timedelta(days=1))
    if changed and rule.isoformat() <= changed <= (rule + timedelta(days=31)).isoformat():
        return changed, True
    return rule.isoformat(), False


def _regions() -> list[tuple[str, str]]:
    items = _get(META_URL, method="getMeta", type="ITM", orgId="101", tblId="DT_1B04006")
    return [(x["ITM_ID"], x["ITM_NM"]) for x in items if x["OBJ_ID"] == "A" and len(x["ITM_ID"]) == 2]


def resident_rows(latest_month: str) -> list[dict]:
    cells = []
    for code, _name in _regions():
        for se, start in (("Y", str(FIRST_YEAR_END)), ("M", latest_month)):
            end = str(date.today().year) if se == "Y" else latest_month
            try:
                cells += _get(DATA_URL, method="getList", orgId="101", tblId="DT_1B04006", itmId="T2", objL1=code,
                              objL2="ALL", prdSe=se, startPrdDe=start, endPrdDe=end)
            except RuntimeError:  # 통합·폐지된 시도는 해당 기간 표가 없다
                continue
    by = {}
    for c in cells:
        by.setdefault((c["C1"], c["C1_NM"], c["PRD_DE"]), []).append(dict(c, _age=c["C2_NM"]))
    last_year = max(int(p) for (_c, _r, p) in by if len(p) == 4)
    out = []
    for (code, region, period), group in sorted(by.items()):
        monthly = len(period) == 6
        y, m = int(period[:4]), int(period[4:]) if monthly else 12
        if code != "00" and not monthly and y < last_year:
            continue
        as_of = _month_end(y, m)
        published, confirmed = _resident_published(as_of, max(c["LST_CHN_DE"] for c in group))
        stamp = f"{y}-{m:02d}" if monthly else str(y)
        bands = NATIONAL_BANDS if code == "00" else REGION_BANDS
        for key, label, band in bands:
            out.append(dict(
                id=f"resident_age:{code}:{key}:{stamp}", indicator=f"resident_age_{key}_{code}",
                name=f"주민등록인구 {label} — {region}", category="인구", value=_sum(group, band), unit="명",
                reference_year=y, as_of=as_of.isoformat(), publisher="행정안전부(통계청 KOSIS 수록)",
                document=f"행정구역(시군구)별/1세별 주민등록인구 {y}년 {m}월말",
                locator=f"{region} · 총인구수 · 1세별 합산({label})", published_at=published,
                published_at_confirmed=confirmed, url=TABLE_URL.format("DT_1B04006"), grade="공식 통계",
                update_cycle_years=0.0833 if monthly else 1, supersedes=None, learned_from_answer=False,
                region=code, note="KOSIS 오픈API 수집. 내국인(외국인 제외)" + _alias(key)
                     + ("" if confirmed else " · 공개일은 공표 규정(익월 1일, 주말이면 다음 평일) 추정")))
    chains = {}
    for r in sorted(out, key=lambda r: r["as_of"]):
        r["supersedes"] = chains.get(r["indicator"])
        chains[r["indicator"]] = r["id"]
    return out


def declining_rows() -> list[dict]:
    """인구감소지역 89곳의 연령대별 주민등록인구 합(연말). 같은 시군구가 시도를 옮기면(군위군) 연도별로 있는 쪽을 쓴다."""
    items = _get(META_URL, method="getMeta", type="ITM", orgId="101", tblId="DT_1B04006")
    codes = [(x["ITM_ID"], sido, x["ITM_NM"]) for sido, names in DECLINING.items() for x in items
             if x["OBJ_ID"] == "A" and len(x["ITM_ID"]) == 5 and x["ITM_NM"] in names.split()
             and (x.get("UP_ITM_ID") in SIDO_CODES[sido] or (sido == "대구" and x["ITM_ID"] == "47720"))]
    # 군위군은 2022년까지 경북(47720), 2023년부터 대구(27720) 코드에 값이 있다
    by = {}
    for code, sido, name in codes:
        try:
            cells = _get(DATA_URL, method="getList", orgId="101", tblId="DT_1B04006", itmId="T2", objL1=code,
                         objL2="ALL", prdSe="Y", startPrdDe=str(DECLINING_FIRST_YEAR), endPrdDe=str(date.today().year))
        except RuntimeError:
            continue
        for c in cells:
            by.setdefault(c["PRD_DE"], {}).setdefault((sido, name), []).append(dict(c, _age=c["C2_NM"]))
    expected = sum(len(v.split()) for v in DECLINING.values())
    years = sorted(y for y, regions in by.items() if len(regions) == expected)
    out, series, prev = [], {}, None
    for y in years:
        group = [c for cells in by[y].values() for c in cells]
        published, confirmed = _resident_published(date(int(y), 12, 31), max(c["LST_CHN_DE"] for c in group))
        for key, label, band in DECLINING_BANDS:
            series.setdefault(key, {})[y] = _sum(group, band)
        for key, label, band in DECLINING_BANDS:
            out.append(dict(
                id=f"declining_age:{key}:{y}", indicator=f"declining_age_{key}", name=f"인구감소지역(89개 시·군·구) 주민등록인구 {label}",
                category="인구", value=dict(series[key]), unit="명", reference_year=int(y), as_of=f"{y}-12-31",
                publisher="행정안전부(통계청 KOSIS 수록)", document=f"행정구역(시군구)별/1세별 주민등록인구 {DECLINING_FIRST_YEAR}~{y}년 12월말",
                locator=f"인구감소지역 89개 시·군·구 합산 · 1세별 합산({label}) · 연말", published_at=published,
                published_at_confirmed=confirmed, url=TABLE_URL.format("DT_1B04006"), grade="공식 통계",
                update_cycle_years=1, supersedes=prev and f"declining_age:{key}:{prev}", learned_from_answer=False,
                note="KOSIS 오픈API 수집 · 시군구별 값을 코드가 합산(행정안전부 고시 인구감소지역 89곳) · 내국인"
                     " · 검색어: 인구감소지역 아동·청소년·영유아" + ("" if confirmed else " · 공개일은 공표 규정 추정")))
        prev = y
    return out


def _projection(tbl: str, objs: dict, bands, region_of, start: str, end: str, scenario_row_id) -> list[dict]:
    cells = _get(DATA_URL, method="getList", orgId="101", tblId=tbl, itmId="T10", prdSe="Y",
                 startPrdDe=start, endPrdDe=end, **objs)
    sent = max(x["SEND_DE"] for x in _get(META_URL, method="getMeta", type="NCD", orgId="101", tblId=tbl))
    age_obj = "C3" if tbl == "DT_1BPA001" else "C4"
    by = {}
    for c in cells:
        by.setdefault(region_of(c), {}).setdefault(c["PRD_DE"], []).append(dict(c, _age=c[f"{age_obj}_NM"]))
    out = []
    for (code, region), years in sorted(by.items()):
        for key, label, band in bands:
            out.append(dict(
                id=scenario_row_id(code, key), indicator=f"projection_{'band' if code == '00' and tbl == 'DT_1BPA001' else 'sido'}_{key}_{code}",
                name=f"장래인구추계 {label} — {region}", category="인구",
                value={y: _sum(group, band) for y, group in sorted(years.items())}, unit="명",
                reference_year=2022, as_of=f"{start}~{end}년 전망", publisher="통계청(국가데이터처)",
                document="장래인구추계" + (": 2022~2072년" if tbl == "DT_1BPA001" else " 시도편: 2022~2052년"),
                locator=f"{region} · 중위 추계 · 1세별 합산({label})", published_at=sent,
                published_at_confirmed=True, url=TABLE_URL.format(tbl), grade="공식 통계", update_cycle_years=2,
                supersedes=None, learned_from_answer=False, region=code,
                note="KOSIS 오픈API 수집. 중위 추계 · 남+여 · 공개일은 KOSIS 전송일" + _alias(key)))
    return out


def projection_rows() -> list[dict]:
    national = _projection("DT_1BPA001", dict(objL1="1", objL2="0", objL3="ALL"), PROJECTION_BANDS,
                           lambda c: ("00", "전국"), "2022", "2072",
                           lambda code, key: f"projection_band:{key}:2022-2072")
    sido = []
    for code in ("11", "21", "22", "23", "24", "25", "26", "29", "31", "32", "33", "34", "35", "36", "37", "38", "39"):
        sido += _projection("DT_1BPB001", dict(objL1="1", objL2=code, objL3="0", objL4="ALL"), PROJECTION_SIDO_BANDS,
                            lambda c: (c["C2"], c["C2_NM"]), "2022", "2052",
                            lambda code, key: f"projection_sido:{code}:{key}:2022-2052")
    return national + sido


def births_projection_rows() -> list[dict]:
    items = _get(META_URL, method="getMeta", type="ITM", orgId="101", tblId="DT_1BPA004")
    code = next(i["ITM_ID"] for i in items if i["ITM_NM"].startswith("출생아수"))
    cells = _get(DATA_URL, method="getList", orgId="101", tblId="DT_1BPA004", itmId="T10", prdSe="Y",
                 startPrdDe="2022", endPrdDe="2072", objL1="1", objL2=code)
    sent = max(x["SEND_DE"] for x in _get(META_URL, method="getMeta", type="NCD", orgId="101", tblId="DT_1BPA004"))
    return [dict(id="projection_births:2022-2072", indicator="projection_births", name="장래인구추계 출생아 수 전망(중위) — 전국",
                 category="인구", value={c["PRD_DE"]: int(float(c["DT"]) * 1000) for c in cells}, unit="명",
                 reference_year=2022, as_of="2022~2072년 전망", publisher="통계청(국가데이터처)",
                 document="장래인구추계: 2022~2072년", locator="전국 · 중위 추계 · 구성요소별 추계인구(출생아수, 천명 단위)",
                 published_at=sent, published_at_confirmed=True, url=TABLE_URL.format("DT_1BPA004"), grade="공식 통계",
                 update_cycle_years=2, supersedes=None, learned_from_answer=False, region="00",
                 note="KOSIS 오픈API 수집. 원표가 천명 단위라 ×1000. 검색어: 출생아 수 전망·출생아 전망치·신생아")]


def _latest_month() -> str:
    prd = _get(META_URL, method="getMeta", type="PRD", orgId="101", tblId="DT_1B04006")
    return next(p["END_PRD_DE"] for p in prd if p["PRD_SE"] == "월").replace(".", "")


def main() -> None:
    new = resident_rows(_latest_month()) + projection_rows() + declining_rows() + births_projection_rows()
    rows = json.loads(LEDGER.read_text(encoding="utf-8"))
    kept = [r for r in rows if not r["indicator"].startswith(OWNED)]
    old = {r["id"]: r for r in rows if r["indicator"].startswith(OWNED)}
    changed = [r["id"] for r in new if r["id"] in old and old[r["id"]]["value"] != r["value"]]
    LEDGER.write_text(json.dumps(kept + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"KOSIS rows {len(new)} (기존 {len(old)}, 새 {len(set(r['id'] for r in new) - set(old))}, 값 변경 {len(changed)})"
          f" → ledger {len(kept) + len(new)} rows")
    if changed:
        print("값이 바뀐 행:", changed[:20])


if __name__ == "__main__":
    main()
