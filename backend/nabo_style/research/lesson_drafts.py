"""틀린 판정마다 교훈 초안을 만든다: 우리 판단 vs 국회예산정책처 판단 + 분류된 근거 + 실제 사유.

평가(triage_eval) 결과에서 회답 유형이 틀린 의안을 골라, 사례집의 요인별 실제 판단과 우리 요인 판단을 맞대
초안을 쓴다. 사람이 '갈린 조건(condition)'과 '교훈(lesson)'만 채워 backend/nabo_style/data/lessons.json에 옮긴다.

  python3 -m backend.nabo_style.research.lesson_drafts      # → generated/nabo_style/lesson_drafts.json
"""
from __future__ import annotations

import json
import re

from backend.erce_web.config import GENERATED_DIR
from backend.nabo_style.precedents import factor_type

EVAL = GENERATED_DIR / "nabo_style" / "triage_eval"
CASEBOOK = GENERATED_DIR / "nabo_style" / "casebook.jsonl"
OUT = GENERATED_DIR / "nabo_style" / "lesson_drafts.json"


def _norm(title: str) -> str:
    return re.sub(r"\W", "", title or "")


def main() -> None:
    book: dict[str, list[dict]] = {}
    for line in CASEBOOK.open(encoding="utf-8"):
        r = json.loads(line)
        book.setdefault(r["bill_no"], []).append(r)
    drafts = []
    for path in sorted(EVAL.glob("*.json")):
        run = json.loads(path.read_text(encoding="utf-8"))
        if run["truth"] == run["pred"]:
            continue
        ours = {_norm(f["title"]): f for f in run["decision"]["factors"]}
        for n in book.get(run["bill_no"], []):
            mine = ours.get(_norm(n["title"]))
            our_decision = mine["decision"] if mine else "재정수반요인으로 안 봄"
            if our_decision == n["decision"] or (not mine and n["decision"] == "재정영향없음"):
                continue  # agreeing, or both saying there is no cost
            drafts.append(dict(bill_no=run["bill_no"], bill_name=run["name"], title=n["title"], type=factor_type(n["title"]),
                               ours=our_decision, nabo=n["decision"], basis=n.get("basis", []),
                               nabo_reason=n["reason"][:300], our_reason=(mine or {}).get("reason", "")[:300],
                               condition="", lesson=""))
    OUT.write_text(json.dumps(drafts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"틀린 의안의 요인별 초안 {len(drafts)}개 → {OUT}")


if __name__ == "__main__":
    main()
