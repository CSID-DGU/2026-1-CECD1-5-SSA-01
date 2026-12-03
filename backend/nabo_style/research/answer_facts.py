"""정답지(NABO 추계서)에서 Claude가 골라 적은 값(data/answer_facts_src.json)을 검증해 원장 행으로 만든다.

각 값은 인용문이 그 추계서 원문에 그대로 있고 값의 숫자가 모두 인용문에 찍혀 있어야 통과한다.
통과한 행은 그 추계서가 공개된 날(회답일·발의일 중 늦은 날)부터 쓰이고, 원출처(부처·통계)와
인용 문서(의안번호·추계번호·표 위치)를 함께 남긴다. 원래는 부처 자료라 몰랐던 값도 공개 뒤에는 쓸 수 있다.

  python3 -m backend.nabo_style.research.answer_facts
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend.nabo_style.research.price_rows import _flat, numbers

DATA = Path(__file__).resolve().parents[1] / "data"
SRC, OUT = DATA / "answer_facts_src.json", DATA / "answer_rows.json"
KINDS = {"법령·고시", "예산·결산", "부처 자료", "공식 통계", "NABO 추정"}


def _amounts(quote: str) -> set[float]:
    """numbers() plus Korean compound amounts such as '70억 2,900만원'."""
    out = numbers(quote)
    for eok, man in re.findall(r"(\d[\d,]*)\s*억\s*(?:(\d[\d,]*)\s*만)?", quote):
        out.add(float(eok.replace(",", "")) * 1e8 + float((man or "0").replace(",", "")) * 1e4)
    # 감소는 '△23.6%'로 찍는다(NABO 법인세 증감률 전망 등): 부호 붙은 값도 인용문에 있는 값
    out |= {-float(x.replace(",", "")) for x in re.findall(r"[△▽−-]\s*(\d[\d,]*(?:\.\d+)?)", quote)}
    return out


def check(fact: dict, text: str) -> str:
    """'' when the fact is backed by its estimate's text, else the reason it is dropped."""
    if fact.get("kind") not in KINDS:
        return f"kind '{fact.get('kind')}'"
    if not fact.get("origin"):
        return "원출처 없음"
    quote = fact.get("quote") or ""
    if len(_flat(quote)) < 5 or _flat(quote) not in _flat(text):
        return "인용문이 원문에 없음"
    values = fact["value"].values() if isinstance(fact["value"], dict) else [fact["value"]]
    printed = _amounts(quote)
    if not values or any(not any(abs(v - p) < 1e-6 * max(1, abs(p)) for p in printed) for v in values):
        return "값이 인용문에 없음"
    return ""


def _statements() -> dict[str, dict]:
    """미첨부 사유서도 참고 통계(공익신고 보상금, 재생에너지 신규 설비용량 등)를 인용한다 — 22대 회답 모음에서 읽는다."""
    from backend.nabo_style.research.casebook import CORPUS, _flat as flat, reply_date_of
    out = {}
    for line in CORPUS.open(encoding="utf-8"):
        r = json.loads(line)
        if r["label"] != "미첨부사유서" or not (when := reply_date_of(flat(r["reply_text"]), r.get("propose_date") or "")):
            continue
        no = re.search(r"추계번호(\d\d[A-Z]\d+)", flat(r["reply_text"]))
        out[r["bill_no"]] = dict(bill_name=r["bill_name"], estimate_no=no.group(1) if no else "", text=r["reply_text"],
                                 reply_date=max(when, r.get("propose_date") or ""), kind="미첨부 사유서")
    return out


def build() -> tuple[list[dict], list[tuple]]:
    from backend.nabo_style.reference import _texts
    docs = {d["bill_no"]: d for d in _texts()}
    if any(f["bill"] not in docs for f in json.loads(SRC.read_text(encoding="utf-8"))):
        docs = {**_statements(), **docs}
    rows, dropped = [], []
    for f in json.loads(SRC.read_text(encoding="utf-8")):
        d = docs.get(f["bill"])
        bad = check(f, d["text"]) if d else "추계서 원문 없음"
        if bad:
            dropped.append((f["bill"], f["item"], bad))
            continue
        n = sum(r["source_bill"] == f["bill"] for r in rows)
        rows.append(dict(
            id=f"answer:{f['bill']}:{n}", indicator=f"answer:{f['item']}", name=f["item"],
            category="정답지 인용값", value=f["value"], unit=f["unit"], reference_year=None, as_of=f.get("as_of", ""),
            publisher=f["origin"], scope=f.get("scope", ""),
            document=f"{f['bill']} {d['bill_name']} {d.get('kind', '비용추계서')} {d.get('estimate_no') or ''}".strip(),
            locator=f"{f['locator']} · 인용: “{f['quote']}”", published_at=d["reply_date"],
            published_at_confirmed=True, url="", grade=f"NABO 인용·{f['kind']}", update_cycle_years=None,
            supersedes=None, learned_from_answer=True, quote=f["quote"], source_bill=f["bill"],
            note=f"원 출처: {f['origin']} / 인용: {f['bill']} {d.get('kind', '비용추계서')} {d.get('estimate_no') or ''} {f['locator']}"
                 + (f" / 적용: {f['scope']}" if f.get("scope") else "")))
    return rows, dropped


if __name__ == "__main__":
    rows, dropped = build()
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    print(len(rows), "행 통과")
    for d in dropped:
        print("  탈락", *d)
