"""시군구별 주민등록인구(총인구, 월말)를 KOSIS에서 받아 data/sigungu_population.json에 둔다.

법안이 대상을 지역 목록으로 정하면(접경지역 15개 시·군, 특정 도서 지역 등) 국회예산정책처는 행정안전부 주민등록
인구통계의 시군구 값을 더해 대상자 수로 쓴다. 원장에 시군구 행을 수천 개 넣는 대신 표 하나로 두고, 추계 때
코드가 발의일 전에 공표된 최신 월 값을 합산한다(regions.py). 추계 중에는 부르지 않는다.

  KOSIS_API_KEY=… python3 -m backend.nabo_style.research.sigungu_population
"""
from __future__ import annotations

import json
from datetime import date

from backend.nabo_style.research import kosis_sync as k
from backend.nabo_style.regions import DATA

FIRST = 2019


def main() -> None:
    items = k._get(k.META_URL, method="getMeta", type="ITM", orgId="101", tblId="DT_1B04006")
    names = {x["ITM_ID"]: x["ITM_NM"] for x in items if x["OBJ_ID"] == "A"}
    regions = {x["ITM_ID"]: dict(name=x["ITM_NM"], sido=names.get(x.get("UP_ITM_ID") or "", "")) for x in items
               if x["OBJ_ID"] == "A" and len(x["ITM_ID"]) == 5}
    values: dict[str, dict[str, int]] = {}
    changed: dict[str, str] = {}
    for y in range(FIRST, date.today().year + 1):
        try:
            cells = k._get(k.DATA_URL, method="getList", orgId="101", tblId="DT_1B04006", itmId="T2", objL1="ALL",
                           objL2="000", prdSe="M", startPrdDe=f"{y}01", endPrdDe=f"{y}12")
        except RuntimeError:
            continue
        for c in cells:
            if c["C1"] in regions:
                values.setdefault(c["C1"], {})[c["PRD_DE"]] = int(float(c["DT"]))
                changed[c["PRD_DE"]] = max(changed.get(c["PRD_DE"], ""), c["LST_CHN_DE"])
    DATA.write_text(json.dumps(dict(
        source="행정안전부 주민등록인구통계(통계청 KOSIS DT_1B04006 수록) · 총인구수 · 월말 · 내국인",
        url=k.TABLE_URL.format("DT_1B04006"), regions=regions, values=values), ensure_ascii=False) + "\n", encoding="utf-8")
    months = sorted({m for v in values.values() for m in v})
    print(f"시군구 {len(values)}곳 · {months[0]}~{months[-1]} · {sum(len(v) for v in values.values()):,}개 값")


if __name__ == "__main__":
    main()
