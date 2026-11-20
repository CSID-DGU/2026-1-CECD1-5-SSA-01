"""장래인구추계(2022~2072, 중위) 1세별·N세 미만 행 중 원장에 없는 연령만 채운다.

원장에는 0~17세 각세(projection_age_N)와 1~18세 미만(projection_under_age_N)만 있어 '8세 이상 19세 미만'
같은 대상(2209738 아동 계좌)을 만들 수 없었다. 기존 행은 건드리지 않고 없는 연령만 같은 형식으로 더한다.
먼저 17세 값이 원장 행과 같은지 확인해 같은 표임을 보장한다.

  KOSIS_API_KEY=… python3 -m backend.nabo_style.research.projection_ages
"""
from __future__ import annotations

import json

from backend.nabo_style.ledger import LEDGER
from backend.nabo_style.research.kosis_sync import DATA_URL, _age, _get

SINGLE = range(18, 30)  # 18~29세 각세
UNDER = range(19, 31)  # 19~30세 미만


def _ages() -> dict[int, dict[str, int]]:
    cells = _get(DATA_URL, method="getList", orgId="101", tblId="DT_1BPA001", itmId="T10", prdSe="Y",
                 startPrdDe="2022", endPrdDe="2072", objL1="1", objL2="0", objL3="ALL")
    out: dict[int, dict[str, int]] = {}
    for c in cells:
        a = _age(c["C3_NM"])
        if a is not None and "이상" not in c["C3_NM"]:
            out.setdefault(a, {})[c["PRD_DE"]] = int(float(c["DT"]))
    return out


def main() -> None:
    rows = json.loads(LEDGER.read_text(encoding="utf-8"))
    have = {r["id"] for r in rows}
    tmpl = next(r for r in rows if r["id"] == "projection_age:17:2022-2072")
    under_tmpl = next(r for r in rows if r["id"] == "projection_under_age:18:2022-2072")
    ages = _ages()
    if ages[17] != {k: v for k, v in tmpl["value"].items() if k in ages[17]}:
        raise SystemExit("KOSIS 17세 값이 원장 행과 다름 — 다른 표/판일 수 있어 중단")
    new = []
    for a in SINGLE:
        rid = f"projection_age:{a}:2022-2072"
        if rid not in have and a in ages:
            new.append(dict(tmpl, id=rid, indicator=f"projection_age_{a}", name=f"장래인구추계 {a}세 인구",
                            locator=f"{a}세 · 연도별", value=ages[a]))
    for n in UNDER:
        rid = f"projection_under_age:{n}:2022-2072"
        if rid not in have and all(a in ages for a in range(n)):
            value = {y: sum(ages[a][y] for a in range(n)) for y in ages[0]}
            new.append(dict(under_tmpl, id=rid, indicator=f"projection_under_age_{n}",
                            name=f"장래인구추계 {n}세 미만 인구(0~{n - 1}세)", locator=f"0~{n - 1}세 합 · 연도별", value=value))
    LEDGER.write_text(json.dumps(rows + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"장래인구 각세·미만 행 {len(new)}개 추가 → ledger {len(rows) + len(new)} rows")


if __name__ == "__main__":
    main()
