"""미첨부 사유서의 조문별 근거 문장: 사례집의 미첨부 행은 사유서 '상세 사유' 앞부분(대개 의안 소개)만 reason에 담겨,
판정 단계 AI가 선례를 봐도 왜 3호·재정영향없음이었는지 알 수 없었다.

Claude가 상세 사유 전체를 읽고 조문마다 근거 문장을 골라 둔 행(data/sources/statement_reasons_extracted.jsonl)을
회답 원문 전체와 대조해(공백·쪽 번호 무시, 글자 그대로) data/statement_reasons.json에 넣는다.
precedents._book()이 이 문장을 그 행의 reason으로 쓴다.

  python3 -m backend.nabo_style.research.statement_reasons
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "backend/nabo_style/data/sources/statement_reasons_extracted.jsonl"
OUT = ROOT / "backend/nabo_style/data/statement_reasons.json"


def build() -> tuple[dict, Counter]:
    from backend.nabo_style.research.casebook import CORPUS, OUT as CASEBOOK, _flat
    clauses = set()
    for line in CASEBOOK.open(encoding="utf-8"):
        r = json.loads(line)
        if "statement" in r:
            clauses.add((r["bill_no"], r["clause"]))
    # 사례집 statement는 '2.상세사유' 절만 6천자까지라 근거 규정 표의 비고·긴 사유서 뒷부분이 빠짐: 회답 원문 전체와 대조
    bills, full = {k[0] for k in clauses}, {}
    for line in CORPUS.open(encoding="utf-8"):
        r = json.loads(line)
        if r["bill_no"] in bills:
            full[r["bill_no"]] = _flat(r["reply_text"])
    out: dict[str, dict] = {}
    tally = Counter()
    for line in SRC.open(encoding="utf-8"):
        if not line.strip():
            continue
        c = json.loads(line)
        key = (c["bill_no"], c["clause"])
        q = _flat(c.get("reason_quote"))
        if key not in clauses:
            tally["사례집에 없는 조문"] += 1
        elif len(q) < 10 or q not in full.get(c["bill_no"], ""):
            tally["원문 대조 실패·근거 없음"] += 1
        else:
            out.setdefault(c["bill_no"], {})[c["clause"]] = dict(quote=re.sub(r"\s+", " ", c["reason_quote"]).strip(),
                                                                 reason_type=c["reason_type"])
            tally["넣음"] += 1
    return out, tally


def main() -> None:
    out, tally = build()
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"의안 {len(out)}건 · {dict(tally)}")


if __name__ == "__main__":
    main()
