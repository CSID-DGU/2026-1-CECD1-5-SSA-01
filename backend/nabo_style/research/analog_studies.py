"""연구용역 단가 원장: 국회예산정책처 추계서가 준용 근거로 인용한 계획 수립·실태조사·연구 용역 금액.

Claude가 추계서의 용역 구절을 읽고 뽑은 행(data/sources/analog_studies_extracted.jsonl)을 원문과 대조해 넣는다.
- cue(인용 문구)가 그 추계서 원문에 글자 그대로 있어야 한다(공백 무시).
- 공개일은 인용한 추계서의 회답일 — 그 추계서가 나온 뒤에 발의된 의안만 이 행을 본다.
- 같은 부처의 같은 종류 용역을 모아 두면 '소관 부처 최근 n건 평균' 방법을 원장만으로 재현할 수 있다.

  python3 -m backend.nabo_style.research.analog_studies   → backend/nabo_style/data/analog_studies.json
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "backend/nabo_style/data/sources/analog_studies_extracted.jsonl"
OUT = ROOT / "backend/nabo_style/data/analog_studies.json"
LABEL = {"plan_study": "기본계획 수립 연구용역", "plan_study_local": "지방계획 수립 연구용역",
         "survey": "실태조사·통계 연구용역", "research": "정책연구·평가 용역"}


def build() -> tuple[list[dict], list[tuple]]:
    from backend.nabo_style.committee_calc import _estimate_texts
    from backend.nabo_style.reference import _texts
    texts = {b: re.sub(r"\s+", "", t) for b, t in _estimate_texts().items()}
    public = {d["bill_no"]: (d["reply_date"], d.get("bill_name") or "") for d in _texts()}
    out, miss, seen = [], [], {}
    for line in SRC.open(encoding="utf-8"):
        r = json.loads(line)
        b, cue = r["bill_no"], re.sub(r"\s+", "", r.get("cue") or "")
        if r.get("kind") not in LABEL or not isinstance(r.get("value_won"), (int, float)) or r["value_won"] <= 0:
            miss.append((b, r.get("name"), "형식"))
            continue
        if len(cue) < 3 or cue not in texts.get(b, "") or b not in public:
            miss.append((b, r.get("name"), cue))
            continue
        key = (re.sub(r"[\s「」『』]", "", r["name"]), round(r["value_won"]))
        row = dict(kind=r["kind"], kind_label=LABEL[r["kind"]], name=r["name"], value=round(r["value_won"]), unit="원",
                   price_year=r.get("price_year"), publisher=r.get("publisher") or "미기재", source_bill=b,
                   source_bill_name=public[b][1], published_at=public[b][0], cue=r["cue"], cited_by=1)
        if key in seen:  # 같은 용역을 여러 추계서가 인용: 가장 먼저 공개된 인용 하나만(평균에 두 번 들어가지 않게)
            first = seen[key]
            first["cited_by"] += 1
            if row["published_at"] < first["published_at"]:
                first.update({k: v for k, v in row.items() if k != "cited_by"})
            continue
        seen[key] = row
        out.append(row)
    for b in {r["source_bill"] for r in out}:
        for i, r in enumerate(x for x in out if x["source_bill"] == b):
            r["id"] = f"study:{b}:{i}"
    return out, miss


def main() -> None:
    out, miss = build()
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(out), "rows; 원문 대조 실패", len(miss), dict(Counter(r["kind"] for r in out)))


if __name__ == "__main__":
    main()
