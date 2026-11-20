"""공무원 신규임용 인원(국가: 인사혁신처, 지방: 행정안전부)을 KOSIS에서 받아 기준단가표에 채운다.

NABO는 면접수당 등 신규 채용 관련 추계에서 「인사혁신통계연보」·「지방자치단체 공무원 인사통계」의
최근 5년 평균 신규임용 인원을 쓴다(2212646·2212647). 해마다 한 판씩 공표되므로 판마다 그때까지의
연도별 값을 한 행(dict)으로 두고 그 판의 KOSIS 갱신일을 공개일로 둔다 — 발의일 이전 판만 보인다.
추계 중에는 부르지 않는다. 미리 받아 두고, 추계는 원장만 본다.

  KOSIS_API_KEY=… python3 -m backend.nabo_style.research.civil_servant_hires
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from backend.nabo_style.ledger import LEDGER

API = "https://kosis.kr/openapi/Param/statisticsParameterData.do"
OWNED = "civil_servant_hires_"
# (orgId, tblId, objL 단계 수, 행 고르기, 지표 키, 이름, 문서, 발행처)
SERIES = [
    ("174", "DT_163002_A027", 3, lambda x: x["C1_NM"] == "합계" and x["C3_NM"] == "전체" and x["C2_NM"] == "합계",
     "national_total", "국가공무원 신규임용 인원(합계: 공채+경채)", "인사혁신통계연보 — 신규임용", "인사혁신처"),
    ("174", "DT_163002_A027", 3, lambda x: x["C1_NM"] == "합계" and x["C3_NM"] == "전체" and x["C2_NM"] == "공채",
     "national_open", "국가공무원 신규임용 인원(공개경쟁채용)", "인사혁신통계연보 — 신규임용", "인사혁신처"),
    ("174", "DT_163002_A027", 3, lambda x: x["C1_NM"] == "합계" and x["C3_NM"] == "전체" and x["C2_NM"] == "경채",
     "national_career", "국가공무원 신규임용 인원(경력경쟁채용)", "인사혁신통계연보 — 신규임용", "인사혁신처"),
    ("110", "TX_110_2009_H1051", 2, lambda x: x["C1_NM"] == "계" and x["C2_NM"] == "신규임용",
     "local_total", "지방공무원 신규임용 인원(일반직·기능직, 전국 계)", "지방자치단체 공무원 인사통계 — 시도별 일반 공무원 임용", "행정안전부"),
    ("110", "TX_110_2009_H1051", 2, lambda x: x["C1_NM"] == "계" and x["C2_NM"] == "공개경쟁임용",
     "local_open", "지방공무원 공개경쟁임용 인원(전국 계)", "지방자치단체 공무원 인사통계 — 시도별 일반 공무원 임용", "행정안전부"),
    ("110", "TX_110_2009_H1051", 2, lambda x: x["C1_NM"] == "계" and x["C2_NM"] == "경력경쟁임용",
     "local_career", "지방공무원 경력경쟁임용 인원(전국 계)", "지방자치단체 공무원 인사통계 — 시도별 일반 공무원 임용", "행정안전부"),
]


def _fetch(org: str, tbl: str, levels: int) -> list[dict]:
    p = dict(method="getList", apiKey=os.environ["KOSIS_API_KEY"], orgId=org, tblId=tbl, itmId="ALL", format="json",
             jsonVD="Y", prdSe="Y", newEstPrdCnt="10", **{f"objL{i}": "ALL" for i in range(1, levels + 1)})
    data = json.loads(urllib.request.urlopen(f"{API}?{urllib.parse.urlencode(p)}", timeout=60).read())
    if not isinstance(data, list):
        raise RuntimeError(f"KOSIS {tbl}: {data}")
    return data


def rows() -> list[dict]:
    out, cache = [], {}
    for org, tbl, levels, pick, key, name, document, publisher in SERIES:
        data = cache.setdefault(tbl, _fetch(org, tbl, levels))
        by_year = {int(x["PRD_DE"]): (int(float(x["DT"])), x["LST_CHN_DE"]) for x in data if pick(x)}
        for year in sorted(by_year):
            published = by_year[year][1]
            value = {str(y): v for y, (v, _) in sorted(by_year.items()) if y <= year}
            out.append(dict(
                id=f"{OWNED}{key}:{year}", indicator=f"{OWNED}{key}", name=name, category="공무원 인사",
                value=value, unit="명", reference_year=year, as_of=f"{min(by_year)}~{year}년 연도별",
                publisher=publisher, document=document, locator=f"KOSIS {tbl} · {name}", published_at=published,
                published_at_confirmed=True, url=f"https://kosis.kr/statHtml/statHtml.do?orgId={org}&tblId={tbl}",
                grade="공식 통계", update_cycle_years=1, supersedes=f"{OWNED}{key}:{year - 1}" if year - 1 in by_year else None,
                learned_from_answer=False,
                note="공개일은 그 연도 값의 KOSIS 갱신일 · 검색어: 신규채용·면접 응시 인원 · NABO는 최근 5년 평균 사용"))
    return out


def main() -> None:
    new = rows()
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    kept = [r for r in ledger if not (r.get("indicator") or "").startswith(OWNED)]
    LEDGER.write_text(json.dumps(kept + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"공무원 신규임용 행 {len(new)} → ledger {len(kept) + len(new)} rows")


if __name__ == "__main__":
    main()
