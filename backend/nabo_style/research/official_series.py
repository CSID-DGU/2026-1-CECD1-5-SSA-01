"""공식 통계 시계열을 기준단가표(reference_ledger.json)에 미리 채운다.

정답지에서 값을 배우는 대신, 원 출처에서 연도·월별 값과 '실제 공개일'을 함께 넣어 두면
조회 시 발의일 이전에 공개된 가장 최신 값이 자동으로 골라진다.

  python3 -m backend.nabo_style.research.official_series

수집일 2026-10-19. 공개일 근거:
- 주민등록인구: 행정안전부 통계설명자료 '작성기준월 익월 1일(주말·공휴일이면 다음 평일) 공표' (공휴일은 미반영)
- 교정 수용자: 교정본부 누리집 알림마당 '교정통계연보' 게시일
- 교정시설 1일 평균 수용인원, 국립법무병원 수용자: e-나라지표 첨부파일 등록일
- 체류외국인: 출입국·외국인정책본부 통계월보 게시판 게시일
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from backend.nabo_style.ledger import LEDGER

# 행정안전부 주민등록 인구통계 (jumin.mois.go.kr statMonth.do, 전국, 등록구분 전체 — 외국인 제외)
RESIDENT = [("2022-01", 51632473), ("2022-02", 51625561), ("2022-03", 51610695), ("2022-04", 51592660),
            ("2022-05", 51583722), ("2022-06", 51578178), ("2022-07", 51574446), ("2022-08", 51558441),
            ("2022-09", 51466658), ("2022-10", 51459626), ("2022-11", 51450829), ("2022-12", 51439038),
            ("2023-01", 51430018), ("2023-02", 51421479), ("2023-03", 51414281), ("2023-04", 51408155),
            ("2023-05", 51400521), ("2023-06", 51392745), ("2023-07", 51387133), ("2023-08", 51377213),
            ("2023-09", 51370001), ("2023-10", 51354226), ("2023-11", 51337076), ("2023-12", 51325329),
            ("2024-01", 51313912), ("2024-02", 51303688), ("2024-03", 51293934), ("2024-04", 51285153),
            ("2024-05", 51277347), ("2024-06", 51271480), ("2024-07", 51265238), ("2024-08", 51256511),
            ("2024-09", 51248233), ("2024-10", 51238450), ("2024-11", 51226757), ("2024-12", 51217221),
            ("2025-01", 51207874), ("2025-02", 51191817), ("2025-03", 51183336), ("2025-04", 51175725),
            ("2025-05", 51169148), ("2025-06", 51164582), ("2025-07", 51159889), ("2025-08", 51154981),
            ("2025-09", 51149546), ("2025-10", 51143421), ("2025-11", 51128530), ("2025-12", 51117378),
            ("2026-01", 51111158), ("2026-02", 51106229), ("2026-03", 51101371), ("2026-04", 51097986),
            ("2026-05", 51095330), ("2026-06", 51091769), ("2026-07", 51088284), ("2026-08", 51084159),
            ("2026-09", 51082431)]

# 교정통계연보 '연도별 미결수용자·수형자 현황'(피보호감호자 및 노역장 유치자 포함). 값은 2026판 표,
# 공개일은 그 연도 값이 처음 실린 판의 게시일 (2017·2018년 값은 2019.11.07에 함께 게시)
YEARBOOK_POSTED = {2017: "2019-11-07", 2018: "2019-11-07", 2019: "2020-06-22", 2020: "2021-07-28",
                   2021: "2022-08-12", 2022: "2023-07-25", 2023: "2024-05-31", 2024: "2025-06-10",
                   2025: "2026-07-21"}
# 그 연도 값이 처음 실린 판의 게시물 번호 (교정본부 알림마당)
YEARBOOK_POST = {2017: 515072, 2018: 515073, 2019: 526501, 2020: 550263, 2021: 562122, 2022: 573538,
                 2023: 583845, 2024: 595991, 2025: 608669}
INMATES = {2017: 55198, 2018: 54169, 2019: 54099, 2020: 53956, 2021: 52130, 2022: 52940, 2023: 59088,
           2024: 62981, 2025: 64626}

# e-나라지표 1739 교정시설 1일 평균 수용인원 (2024년 값은 지표에 없음)
DAILY_AVG = {2017: (57298, "2018-03-21"), 2018: (54744, "2019-08-01"), 2019: (54624, "2020-01-17"),
             2020: (53873, "2021-03-11"), 2021: (52368, "2022-03-18"), 2022: (51117, "2026-08-24"),
             2023: (56577, "2026-08-24"), 2025: (63680, "2026-08-24")}

# e-나라지표 2813 국립법무병원 수용자 현황 (12월 31일 기준 합계: 심신장애·약물·성적장애)
FORENSIC = {2017: (1120, "2018-02-26"), 2018: (1051, "2019-02-28"), 2019: (991, "2020-02-26"),
            2020: (1027, "2021-02-01"), 2021: (926, "2022-04-08"), 2022: (811, "2023-02-02"),
            2023: (792, "2024-02-23"), 2024: (797, "2025-04-07")}


# 법무부 출입국·외국인정책 통계월보 「국적(지역) 및 체류자격별 장단기체류외국인」 원본 xlsx 총합계 행.
# (기준월, 게시일, 게시물 번호, 총합계, 단기 자격 B1·B2·C1·C3·C4 합, F5 영주)
IMMIGRATION = [
    ("2022-03", "2022-04-27", 558570, 1966276, 302871, 170487), ("2022-04", "2022-05-25", 559613, 1987250, 320738, 171164), ("2022-05", "2022-06-22", 560452, 2012862, 336777, 171867),
    ("2022-06", "2022-07-20", 561361, 2056041, 373482, 172542), ("2022-07", "2022-08-22", 562298, 2081350, 385942, 173402), ("2022-08", "2022-09-23", 563200, 2123352, 384660, 173936),
    ("2022-09", "2022-10-25", 564126, 2172278, 412011, 174059), ("2022-10", "2022-11-22", 564998, 2199460, 434696, 174812), ("2022-11", "2022-12-23", 565985, 2194780, 416872, 175320),
    ("2022-12", "2023-01-19", 566871, 2245912, 465257, 176107), ("2023-01", "2023-02-24", 568051, 2146579, 369587, 177651), ("2023-02", "2023-03-20", 568801, 2162358, 364631, 178790),
    ("2023-03", "2023-04-19", 569791, 2335596, 499685, 179610), ("2023-04", "2023-05-17", 570996, 2354083, 510529, 180371), ("2023-05", "2023-06-19", 572189, 2364894, 499441, 181251),
    ("2023-06", "2023-07-27", 573603, 2411277, 531368, 181949), ("2023-07", "2023-08-22", 574464, 2453572, 558255, 181978), ("2023-08", "2023-09-21", 575396, 2433318, 497545, 182571),
    ("2023-09", "2023-10-20", 576318, 2514159, 557347, 183058), ("2023-10", "2023-11-23", 577439, 2496092, 540166, 183725), ("2023-11", "2023-12-22", 578342, 2320376, 371399, 184379),
    ("2023-12", "2024-01-11", 578968, 2507584, 539420, 185441), ("2024-01", "2024-02-22", 580161, 2448401, 470214, 186634), ("2024-02", "2024-03-19", 581153, 2359618, 368890, 188184),
    ("2024-03", "2024-04-19", 582369, 2594936, 569092, 188964), ("2024-04", "2024-05-20", 583469, 2602669, 563497, 189906), ("2024-05", "2024-06-20", 584476, 2432888, 386341, 191194),
    ("2024-06", "2024-07-19", 585504, 2612328, 552734, 192801), ("2024-07", "2024-08-20", 586477, 2616007, 545655, 195026), ("2024-08", "2024-09-20", 587771, 2639521, 523986, 196205),
    ("2024-09", "2024-10-21", 588712, 2689317, 550018, 197244), ("2024-10", "2024-11-20", 589585, 2692359, 562381, 198798), ("2024-11", "2024-12-20", 590483, 2641273, 513404, 200476),
    ("2024-12", "2025-01-20", 591331, 2650783, 525229, 202968), ("2025-01", "2025-02-19", 592109, 2620853, 494377, 204979), ("2025-02", "2025-03-20", 593166, 2595935, 447491, 207075),
    ("2025-03", "2025-04-18", 594384, 2722108, 539784, 208596), ("2025-04", "2025-05-20", 595426, 2713682, 520656, 210569), ("2025-05", "2025-06-20", 596293, 2692729, 491920, 212196),
    ("2025-06", "2025-07-18", 597210, 2732797, 529142, 214036), ("2025-07", "2025-08-21", 598147, 2730534, 526785, 215335), ("2025-08", "2025-09-19", 598954, 2729609, 486886, 216276),
    ("2025-09", "2025-10-31", 600056, 2737832, 470460, 217428), ("2025-10", "2025-11-20", 600754, 2837525, 575137, 218364), ("2025-11", "2025-12-22", 601757, 2725083, 475608, 219499),
    ("2025-12", "2026-01-21", 602699, 2783247, 542833, 221021), ("2026-01", "2026-02-20", 603637, 2700430, 458760, 221877), ("2026-02", "2026-03-20", 604572, 2709989, 454581, 223134),
    ("2026-03", "2026-04-17", 605615, 2833333, 543182, 224187), ("2026-04", "2026-05-21", 606790, 2869641, 557304, 225090), ("2026-05", "2026-06-22", 607714, 2870191, 542291, 226513),
    ("2026-06", "2026-07-22", 608714, 2874278, 539347, 228485), ("2026-07", "2026-08-24", 609617, 2903463, 569097, 230962), ("2026-08", "2026-09-22", 610577, 2874763, 497889, 232181),
]


def _next_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _chain(rows: list[dict]) -> list[dict]:
    """Each row supersedes the previous one of the same indicator (by reference time)."""
    for prev, row in zip(rows, rows[1:]):
        row["supersedes"] = prev["id"]
    return rows


def resident_rows() -> list[dict]:
    out = []
    for ym, v in RESIDENT:
        y, m = map(int, ym.split("-"))
        first = date(y + (m == 12), m % 12 + 1, 1)
        last = first - timedelta(days=1)
        out.append(dict(
            id=f"resident_population:{ym}", indicator="resident_population", name="주민등록인구(내국인)",
            category="인구", value=v, unit="명", reference_year=y, as_of=last.isoformat(),
            publisher="행정안전부", document=f"주민등록 인구통계({y}년 {m}월)", locator="전국 · 등록구분 전체 · 월말 총인구",
            published_at=_next_weekday(first).isoformat(), published_at_confirmed=True,
            url="https://jumin.mois.go.kr/statMonth.do", grade="공식 통계", update_cycle_years=0.0833,
            supersedes=None, learned_from_answer=False,
            note="외국인 제외(거주자·거주불명자·재외국민 포함). 공개일은 공표 규정(익월 1일, 주말이면 다음 평일) — 공휴일 미반영"))
    return _chain(out)


def inmate_rows() -> list[dict]:
    return _chain([dict(
        id=f"correctional_population:{y}", indicator="correctional_population",
        name="교정시설 수용자 수(피보호감호·노역장 유치자 포함)", category="인구", value=v, unit="명",
        reference_year=y, as_of=f"{y}-12-31", publisher="법무부 교정본부",
        document=f"「{y + 1} 교정통계연보」", locator="연도별 미결수용자·수형자 현황 표 '계'",
        published_at=YEARBOOK_POSTED[y], published_at_confirmed=True,
        url=f"https://www.corrections.go.kr/bbs/corrections/421/{YEARBOOK_POST[y]}/artclView.do", grade="공식 통계",
        update_cycle_years=1, supersedes=None, learned_from_answer=False,
        note="공개일은 교정본부 알림마당 교정통계연보 게시일") for y, v in sorted(INMATES.items())])


def daily_avg_rows() -> list[dict]:
    return _chain([dict(
        id=f"correctional_daily_average:{y}", indicator="correctional_daily_average",
        name="교정시설 1일 평균 수용인원", category="인구", value=v, unit="명", reference_year=y,
        as_of=f"{y}-12-31", publisher="법무부", document="e-나라지표 교정시설 1일 평균 수용인원",
        locator=f"통계표 {y}년 '계'", published_at=pub, published_at_confirmed=True,
        url="https://www.index.go.kr/unify/idx-info.do?idxCd=1739", grade="공식 통계", update_cycle_years=1,
        supersedes=None, learned_from_answer=False, note="공개일은 e-나라지표 해당 연도 첨부파일 등록일")
        for y, (v, pub) in sorted(DAILY_AVG.items())])


def forensic_rows() -> list[dict]:
    return _chain([dict(
        id=f"forensic_hospital_population:{y}", indicator="forensic_hospital_population",
        name="치료감호시설(국립법무병원) 수용인원", category="인구", value=v, unit="명", reference_year=y,
        as_of=f"{y}-12-31", publisher="법무부 범죄예방정책국 국립법무병원",
        document="e-나라지표 국립법무병원 수용자 현황", locator=f"통계표 {y}년 합계(심신장애·약물·성적장애)",
        published_at=pub, published_at_confirmed=True, url="https://www.index.go.kr/unify/idx-info.do?idxCd=2813",
        grade="공식 통계", update_cycle_years=1, supersedes=None, learned_from_answer=False,
        note="공개일은 e-나라지표 해당 연도 첨부파일 등록일") for y, (v, pub) in sorted(FORENSIC.items())])


# 농림축산식품부 농업경영체 등록정보 현황 서비스(uni.agrix.go.kr) report21 '연령별 성별 농업인 현황'.
# 개인 경영체, 연말 기준 만 나이. (40세 미만 경영주, 40세 미만 경영주 외 농업인, 전체 농업인).
# 2021~2024 합계는 NABO 25B3320 표 3과 일치. 메뉴는 2024.8 신설(fixType.js 주석), 2025년 값은 2026.3.17 갱신.
FARMERS = {2018: (39334, 28987, 2442966), 2019: (40192, 25702, 2446568), 2020: (42706, 24244, 2478680),
           2021: (44521, 23965, 2507670), 2022: (44957, 21861, 2554638), 2023: (44212, 20492, 2554935),
           2024: (43994, 19300, 2539258), 2025: (43656, 20061, 2530505)}


def _farmer_published(y: int) -> str:
    return "2024-08-31" if y <= 2023 else ("2026-03-17" if y == 2025 else f"{y + 1}-03-31")


def farmer_rows() -> list[dict]:
    def row(y, indicator, name, value, locator, note):
        return dict(id=f"{indicator}:{y}", indicator=indicator, name=name, category="인구", value=value, unit="명",
                    reference_year=y, as_of=f"{y}-12-31", publisher="농림축산식품부(국립농산물품질관리원)",
                    document="농업경영체 등록정보 현황 서비스 「연령별 성별 농업인 현황」", locator=locator,
                    published_at=_farmer_published(y), published_at_confirmed=y == 2025,
                    url="https://uni.agrix.go.kr/docs7/biOlap/fixType.do?reportId=report21", grade="공식 통계",
                    update_cycle_years=1, supersedes=None, learned_from_answer=False,
                    note=note + " 공개일: 2023년 이전 값은 메뉴 신설(2024.8), 이후는 다음 해 3월 갱신 가정(2025년 값만 화면 표기일)")
    young, operators, everyone = [], [], []
    for y, (op, other, total) in sorted(FARMERS.items()):
        young.append(row(y, "farmers_under40", "농업경영체 등록 40세 미만 농업인(경영주+경영주 외)", op + other,
                         f"{y}년 · 개인 · 25세 미만~35~39세 합계: 경영주 {op:,} + 경영주 외 {other:,}",
                         "사람 단위(가구 아님). 임업인(산림청)·어업인(해수부 어업경영체)·농업법인 종사자 제외."))
        operators.append(row(y, "farm_operators_under40", "농업경영체 등록 40세 미만 경영주", op,
                             f"{y}년 · 개인 · 40세 미만 경영주",
                             "40세 미만 농업인에 이미 포함된 내역 — 더하면 중복."))
        everyone.append(row(y, "farmers_registered", "농업경영체 등록 농업인 전체(경영주+경영주 외)", total,
                            f"{y}년 · 개인 · 전 연령 합계", "사람 단위. 임업인·어업인 제외."))
    return _chain(young) + _chain(operators) + _chain(everyone)


# 특례시(인구 100만 이상 대도시, 「지방자치법」 제198조제2항제1호). 위원회 당연직 '관계 특례시장·관계 도지사' 수를 정할 때 쓴다.
# (적용 시작일, 특례시 목록, 관할 도 목록, 공개일 근거)
SPECIAL_CITIES = [("2022-01-13", ["수원", "고양", "용인", "창원"], ["경기", "경남"],
                   "「지방자치법」 전부개정(2022.1.13 시행)으로 특례시 출범"),
                  ("2025-01-01", ["수원", "고양", "용인", "창원", "화성"], ["경기", "경남"],
                   "화성시 인구 100만 도달로 2025.1.1 특례시 출범(행정안전부 발표)")]


def special_city_rows() -> list[dict]:
    rows = []
    for start, cities, provinces, why in SPECIAL_CITIES:
        y = int(start[:4])
        common = dict(category="지자체", reference_year=y, as_of=start, publisher="행정안전부",
                      document="특례시 현황", published_at=start, published_at_confirmed=False,
                      url="https://www.law.go.kr/법령/지방자치법", grade="법령·고시", update_cycle_years=1,
                      supersedes=None, learned_from_answer=False)
        rows.append(dict(id=f"special_cities:{start}", indicator="special_cities", name="특례시 수", value=len(cities),
                         unit="곳", locator="·".join(cities), note=why + " — 공개일은 적용 시작일로 보수적으로 잡음", **common))
        rows.append(dict(id=f"special_city_provinces:{start}", indicator="special_city_provinces",
                         name="특례시 관할 도 수", value=len(provinces), unit="곳", locator="·".join(provinces),
                         note="위원회 당연직 '관계 도지사' 수", **common))
    return _chain([r for r in rows if r["indicator"] == "special_cities"]) + \
        _chain([r for r in rows if r["indicator"] == "special_city_provinces"])


def _imm_row(ym: str, posted: str, post: int, **kw) -> dict:
    y, m = map(int, ym.split("-"))
    as_of = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).isoformat()
    return dict(category="인구", unit="명", reference_year=y, as_of=as_of, publisher="법무부 출입국·외국인정책본부",
                document=f"출입국·외국인정책 통계월보 {y}년 {m}월호 「국적(지역) 및 체류자격별 장단기체류외국인」 원본 xlsx",
                published_at=posted, published_at_confirmed=True,
                url=f"https://www.immigration.go.kr/bbs/immigration/227/{post}/artclView.do", grade="공식 통계",
                update_cycle_years=0.0833, supersedes=None, learned_from_answer=False, **kw)


def immigration_rows() -> list[dict]:
    long_stay, permanent = [], []
    for ym, posted, post, total, short, f5 in IMMIGRATION:
        long_stay.append(_imm_row(
            ym, posted, post, id=f"long_stay_foreigners:{ym}", indicator="long_stay_foreigners",
            name="장기체류·영주 자격 외국인(총합계−단기 B1·B2·C1·C3·C4)", value=total - short,
            locator=f"총합계 행: 총합계 {total:,} − 단기 자격 {short:,}",
            note="체류자격 기준(외국인등록 전 장기 자격자 포함, 영주 F5 포함). 공개일은 통계월보 게시일"))
        permanent.append(_imm_row(
            ym, posted, post, id=f"permanent_residents:{ym}", indicator="permanent_residents",
            name="영주(F-5) 체류외국인", value=f5, locator="총합계 행 F5(영주) 열",
            note="장기체류·영주 자격 외국인에 이미 포함된 내역 — 더하면 중복"))
    return _chain(long_stay) + _chain(permanent)


def main() -> None:
    new = resident_rows() + inmate_rows() + daily_avg_rows() + forensic_rows() + immigration_rows() + farmer_rows() + special_city_rows()
    replaced = {"resident_population", "correctional_population", "forensic_hospital_population",
                "correctional_daily_average", "long_stay_foreigners", "permanent_residents",
                "farmers_under40", "farm_operators_under40", "farmers_registered",
                "special_cities", "special_city_provinces"}
    rows = json.loads(LEDGER.read_text(encoding="utf-8"))
    kept = [r for r in rows if r["indicator"] not in replaced]
    dropped = [r["id"] for r in rows if r["indicator"] in replaced]
    LEDGER.write_text(json.dumps(kept + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"replaced {len(dropped)} rows: {dropped}")
    print(f"added {len(new)} rows → ledger {len(kept) + len(new)} rows")


if __name__ == "__main__":
    main()
