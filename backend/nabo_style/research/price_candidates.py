"""단가 후보 문장: NABO 추계서에서 금액이 적힌 단가 문장을 뽑아 Claude가 읽을 묶음으로 만든다.

각 후보는 의안번호·회답일·추계서 번호와 원문 문장을 가진다. 문장은 원문 그대로라 나중에
코드가 숫자·인용을 그 추계서 본문에서 다시 확인할 수 있다.

  python3 -m backend.nabo_style.research.price_candidates OUT_DIR [BATCH]
"""
from __future__ import annotations

import json
import random
import re
import sys
from pathlib import Path

from backend.nabo_style.reference import _texts

PRICE = re.compile(r"(단가|1인당|1건당|1개소당|1회당|1식당|㎡당|기준\s*임대료|수당|보수|사례금|임차료|노임)")
WON = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:천|만|백만|억)?\s*원")
SPLIT = re.compile(r"\s*(?:◦|❑|－|ㅇ\s|•|(?<=[다함됨음임])\.?\s+(?=[가-힣\d「(]))")


def sentences(text: str) -> list[str]:
    flat = re.sub(r"\s*\n\s*", " ", text)
    flat = re.sub(r"― \d+ ―", " ", flat)
    return [s.strip() for s in SPLIT.split(flat) if s and 20 <= len(s.strip()) <= 400]


def build() -> list[dict]:
    out = []
    for d in _texts():
        seen = set()
        for s in sentences(d.get("text") or ""):
            if PRICE.search(s) and WON.search(s) and s not in seen:
                seen.add(s)
                out.append(dict(cid=f"{d['bill_no']}:{len(seen)}", bill_no=d["bill_no"], reply_date=d["reply_date"],
                                estimate_no=d.get("estimate_no") or "", bill_name=d["bill_name"], sentence=s))
    return out


if __name__ == "__main__":
    out_dir = Path(sys.argv[1])
    size = int(sys.argv[2]) if len(sys.argv) > 2 else 200
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = build()
    random.Random(7).shuffle(rows)
    for i in range(0, len(rows), size):
        (out_dir / f"batch_{i // size:03d}.json").write_text(
            json.dumps(rows[i:i + size], ensure_ascii=False, indent=0), encoding="utf-8")
    print(len(rows), "후보 문장,", (len(rows) + size - 1) // size, "묶음")
