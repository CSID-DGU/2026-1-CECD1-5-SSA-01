"""단가 추출 결과(Claude가 읽은 묶음)를 검증해 원장 행으로 만든다.

각 행은 인용문이 원문 문장에 그대로 있고 숫자가 인용문에 찍혀 있어야 통과한다.
통과한 행은 그 추계서 회답일부터 공개(발의일 필터)이며 원출처를 함께 남긴다.

  python3 -m backend.nabo_style.research.price_rows CAND_DIR
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "data" / "price_rows.json"
SCALE = {"": 1, "천": 1e3, "만": 1e4, "백만": 1e6, "억": 1e8}
KINDS = {"법령·고시", "예산·결산", "부처 자료", "유사사례", "NABO 추정"}


def _flat(s: str) -> str:
    return re.sub(r"\s+", "", s)


def numbers(quote: str) -> set[float]:
    """Every number printed in the quote, also read with the 만·천·억 written after it."""
    out = set()
    for n, u in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*(백만|천|만|억)?", quote):
        v = float(n.replace(",", ""))
        out |= {v, v * SCALE[u or ""]}
    return out


def check(row: dict, cand: dict | None) -> str:
    """'' when the row is backed by its sentence, else the reason it is dropped."""
    if not cand:
        return "후보 id 없음"
    if row.get("kind") not in KINDS:
        return f"kind '{row.get('kind')}'"
    if not row.get("item") or not isinstance(row.get("value"), (int, float)) or row["value"] <= 0:
        return "이름·값 없음"
    if _flat(row.get("quote") or "") not in _flat(cand["sentence"]) or len(_flat(row.get("quote") or "")) < 5:
        return "인용문이 원문 문장에 없음"
    if not any(abs(row["value"] - v) < 1e-6 * max(1, v) for v in numbers(row["quote"])):
        return "값이 인용문에 없음"
    return ""


def build(cand_dir: Path) -> tuple[list[dict], dict]:
    cands = {c["cid"]: c for f in sorted(cand_dir.glob("batch_*.json")) for c in json.loads(f.read_text())}
    rows, dropped = [], {}
    for f in sorted(cand_dir.glob("out_*.json")):
        for r in json.loads(f.read_text()):
            c = cands.get(r.get("cid"))
            bad = check(r, c)
            if bad:
                dropped[bad] = dropped.get(bad, 0) + 1
                continue
            n = sum(x["id"].startswith(f"price:{r['cid']}:") for x in rows)
            rows.append(dict(
                id=f"price:{r['cid']}:{n}", indicator=f"price:{r['item']}", name=r["item"],
                category="단가(추계서)", value=r["value"], unit=r["unit"] + (f"/{r['per']}" if r.get("per") else "")
                + (f"·{r['period']}" if r.get("period") else ""),
                reference_year=r.get("year") or None, as_of=f"{r['year']}년" if r.get("year") else "",
                publisher=r.get("origin") or "국회예산정책처", scope=r.get("scope", ""),
                document=f"{c['bill_no']} {c['bill_name']} 비용추계서 {c['estimate_no']}".strip(),
                locator=f"인용: “{r['quote']}”", published_at=c["reply_date"], published_at_confirmed=True,
                url="", grade=f"NABO 인용·{r['kind']}", update_cycle_years=None, supersedes=None,
                learned_from_answer=True, quote=r["quote"], source_bill=c["bill_no"],
                note=f"원 출처: {r.get('origin') or '미기재'}" + (f" / 적용: {r['scope']}" if r.get("scope") else "")))
    return rows, dropped


if __name__ == "__main__":
    rows, dropped = build(Path(sys.argv[1]))
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    print(len(rows), "행 통과 · 탈락", dropped)
