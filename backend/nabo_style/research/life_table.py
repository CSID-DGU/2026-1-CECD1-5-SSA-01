"""통계청 완전생명표(1세별) 연령별 사망확률을 원장에 채운다.

승계·사망에 따른 수급 종료처럼 '기준 인원 × 연령별 사망률'로 인원을 내는 추계(2202835 등)에 쓴다.
한 해·한 성별이 한 행이고 값은 {연령: 사망확률}. KOSIS 최종 변경일(LST_CHN_DE)이 공표일보다 며칠
이른 해가 있어, 공개일은 이듬해 12월 10일과 그 날짜 중 늦은 날로 보수적으로 잡는다.
기존 행은 건드리지 않고 없는 (연도, 성별)만 더한다.

  KOSIS_API_KEY=… python3 -m backend.nabo_style.research.life_table
"""
from __future__ import annotations

import json
import re

from backend.nabo_style.ledger import LEDGER
from backend.nabo_style.research.kosis_sync import DATA_URL, TABLE_URL, _get

FIRST_YEAR = 2015
SEXES = {"T5": ("total", "전체"), "T15": ("male", "남자"), "T25": ("female", "여자")}


def _age(name: str) -> str:
    m = re.fullmatch(r"(\d+)세(이상)?", name.replace(" ", ""))
    return (m.group(1) + ("+" if m.group(2) else "")) if m else ""


def fetch(last_year: int) -> list[dict]:
    out = []
    for item, (key, label) in SEXES.items():
        cells = _get(DATA_URL, method="getList", orgId="101", tblId="DT_1B42", itmId=item, prdSe="Y",
                     startPrdDe=str(FIRST_YEAR), endPrdDe=str(last_year), objL1="ALL")
        for year in sorted({c["PRD_DE"] for c in cells}):
            year_cells = [c for c in cells if c["PRD_DE"] == year and _age(c["C1_NM"])]
            out.append(dict(
                id=f"life_table_qx:{key}:{year}", indicator=f"mortality_rate_{key}",
                name=f"생명표 연령별 사망확률({label}) {year}년",
                locator=f"완전생명표(1세별) · 사망확률({label}) · 0세~100세 이상",
                value={_age(c["C1_NM"]): float(c["DT"]) for c in year_cells},
                category="인구", unit="확률(연간)", reference_year=int(year), as_of=f"{year}년",
                publisher="통계청", document=f"{year}년 생명표",
                published_at=max([c["LST_CHN_DE"] for c in year_cells] + [f"{int(year) + 1}-12-10"]),
                published_at_confirmed=False,
                url=TABLE_URL.format("DT_1B42"), grade="공식 통계", update_cycle_years=1, supersedes=None,
                learned_from_answer=False,
                note=f"연령별 사망률·사망확률(qx), {label}. 수급자 사망·승계·생존 인원 추정에 쓴다"
                     " (예: 2202835 비용추계서가 '통계청 연령별 남자 사망률'을 수급자 연령별 현황에 적용)."
                     " 공개일은 실제 공표(이듬해 12월 초) 전에 쓰지 않도록 이듬해 12월 10일과 KOSIS 최종 변경일 중 늦은 날."))
    return out


def main() -> None:
    rows = json.loads(LEDGER.read_text(encoding="utf-8"))
    have = {r["id"] for r in rows}
    new = [r for r in fetch(2025) if r["id"] not in have and r["value"]]
    LEDGER.write_text(json.dumps(rows + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"생명표 사망확률 행 {len(new)}개 추가 → ledger {len(rows) + len(new)} rows")
    for r in new:
        print(" ", r["id"], r["published_at"], len(r["value"]), "개 연령")


if __name__ == "__main__":
    main()
