"""회답 유형 판정(triage)을 22대 실제 회답과 대조한다.

정답: 의안정보시스템에 붙은 문서 — 비용추계서 / 미첨부사유서(근거 호 포함) / 첨부없음.
AI는 의안원문만 보고, 정답 문서는 채점에만 쓴다.

  python3 -m backend.nabo_style.research.triage_eval --per-class 20
  python3 -m backend.nabo_style.research.triage_eval --report      # 저장된 결과만 집계
"""
from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import fitz

from backend.erce_web.config import GENERATED_DIR
from backend.nabo_style.support_payment import _bill_text
from backend.nabo_style.triage import corpus_label, grounds_in
from backend.nabo_style.triage import run as triage

TRIAGE = GENERATED_DIR / "assembly_22_triage" / "by_bill"
COST = GENERATED_DIR / "assembly_22_pdfs" / "by_bill"
OUT = GENERATED_DIR / "nabo_style" / "triage_eval"
HOLDOUT = Path(__file__).resolve().parents[2] / "legacy/fixtures/general_cost_seven_type_holdout.json"


def _holdout() -> set[str]:
    if not HOLDOUT.exists():
        return set()
    data = json.loads(HOLDOUT.read_text(encoding="utf-8"))
    rows = data if isinstance(data, list) else data.get("bills") or data.get("cases") or []
    return {str(r.get("bill_no")) for r in rows if isinstance(r, dict)}


def pool() -> dict[str, list[dict]]:
    skip = _holdout()
    out: dict[str, list[dict]] = {"비용추계서": [], "미첨부사유서": [], "첨부없음": []}
    for meta in sorted(TRIAGE.glob("*/metadata.json")):
        m = json.loads(meta.read_text(encoding="utf-8"))
        if m.get("status") == "complete" and m["bill_no"] not in skip:
            out[m["label"]].append(dict(bill_no=m["bill_no"], name=m["bill_name"], date=m["propose_date"],
                                        label=m["label"], text=m["bill_text"], reply=m["reply_text"]))
    for meta in sorted(COST.glob("*/metadata.json")):
        m = json.loads(meta.read_text(encoding="utf-8"))
        if m.get("status") == "complete" and m["bill_no"] not in skip:
            out["비용추계서"].append(dict(bill_no=m["bill_no"], name=m["bill_name"], date=m["propose_date"],
                                     label="비용추계서", path=str(meta.parent)))
    return out


def _load_text(case: dict) -> dict:
    if "text" not in case:
        folder = Path(case["path"])
        with fitz.open(folder / "bill_text.pdf") as d:
            case["text"] = "\n".join(p.get_text() for p in d)
        with fitz.open(folder / "cost_estimate.pdf") as d:
            case["reply"] = "\n".join(p.get_text() for p in d)
    return case


def judge(case: dict) -> dict:
    case = _load_text(case)
    raw = re.sub(r"\n\s*-\s*\d{1,3}\s*-\s*\n", "\n", case["text"])
    operative = _bill_text(case["bill_no"], raw)
    t, d, problems, retried, info = triage(case["bill_no"], case["date"], raw, operative, case["name"])
    return dict(bill_no=case["bill_no"], name=case["name"], truth=case["label"],
                truth_grounds=grounds_in(case["reply"]) if case["label"] == "미첨부사유서" else [],
                kind=d["kind"], pred=corpus_label(d["kind"]), grounds=d["grounds"], decision=d,
                triage=t, problems=problems, retried=retried, usage=info.get("usage"))


def report() -> None:
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(OUT.glob("*.json"))]
    if not rows:
        print("결과 없음")
        return
    labels = ["비용추계서", "미첨부사유서", "첨부없음"]
    conf = Counter((r["truth"], r["pred"]) for r in rows)
    print(f"\n{len(rows)}건  정확도 {sum(r['truth'] == r['pred'] for r in rows) / len(rows):.1%}")
    print("정답＼판정".ljust(12) + "".join(l.ljust(10) for l in labels))
    for t in labels:
        print(t.ljust(12) + "".join(str(conf[(t, p)]).ljust(12) for p in labels))
    non = [r for r in rows if r["truth"] == "미첨부사유서" and r["pred"] == "미첨부사유서" and r["truth_grounds"]]
    if non:
        same = sum(set(r["grounds"]) == set(r["truth_grounds"]) for r in non)
        print(f"미첨부 근거 호 일치 {same}/{len(non)}")
    print("판정 세부:", dict(Counter(r["kind"] for r in rows)))
    tokens = sum((r.get("usage") or {}).get("total_tokens", 0) for r in rows)
    print(f"토큰 {tokens:,} (건당 {tokens // len(rows):,})  검증 재작성 {sum(r['retried'] for r in rows)}건  "
          f"검증 실패 남음 {sum(bool(r['problems']) for r in rows)}건")
    for r in rows:
        if r["truth"] != r["pred"]:
            print(f"  ✗ {r['bill_no']} {r['name'][:28]} 정답 {r['truth']}{r['truth_grounds'] or ''} → {r['kind']}{r['grounds'] or ''}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-class", type=int, default=20)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    if not args.report:
        OUT.mkdir(parents=True, exist_ok=True)
        rng = random.Random(args.seed)
        todo = []
        for label, cases in pool().items():
            rng.shuffle(cases)
            todo += [c for c in cases if not (OUT / f"{c['bill_no']}.json").exists()][:args.per_class]

        def one(case: dict) -> None:
            try:
                r = judge(case)
            except Exception as exc:  # noqa: BLE001 — report and keep going
                print(f"  ! {case['bill_no']} {type(exc).__name__}: {exc}", flush=True)
                return
            (OUT / f"{r['bill_no']}.json").write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
            mark = "✓" if r["truth"] == r["pred"] else "✗"
            print(f"{mark} {r['bill_no']} 정답 {r['truth']}{r['truth_grounds'] or ''} / 판정 {r['kind']}{r['grounds'] or ''}",
                  flush=True)

        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            list(ex.map(one, todo))
    report()


if __name__ == "__main__":
    main()
