"""블라인드 실행 채점표: 매번 손으로 대조하던 것을 고정된 기준·분류로 남기고 기계적으로 모은다.

  python3 -m backend.nabo_style.research.grade_runs pack <실행 폴더> <채점 폴더>   # 채점 묶음(우리 결과 요약 + 정답지 원문)
  python3 -m backend.nabo_style.research.grade_runs sum <채점 폴더>               # grade.json들을 모아 표로

채점은 Claude가 RUBRIC대로 정답지를 읽고 grade.json을 쓴다(유료 API 없음). 원인 분류가 고정돼 있어야
'규칙이 없어서'와 '사실을 못 찾아서'와 '정답지가 근거 없이 가정해서'를 묶음마다 같은 잣대로 셀 수 있다.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

VERDICTS = ["일치", "근접", "불일치", "자료요청(정상)", "자료요청(누락)", "해당없음"]
CAUSES = ["규칙 없음", "규칙 있으나 미적용", "사실 확인 실패", "부처 자료(정답이 부처 제출값)", "정답의 근거 없는 가정",
          "최신 자료 차이", "계산·검증 오류", "판정 차이"]

RUBRIC = """채점 기준(고정 — 바꾸지 않음)
1 회답 유형: 우리(비용추계서/미첨부사유서/재정수반없음 등) vs 정답지.
2 요인 판정: 정답지 재정수반요인 표의 행마다 우리 판정과 대조 — 일치 / 불일치 / 우리 누락 / 우리 과다(정답지에 없는 요인을 추계).
   판정은 추계 · 3호 · 1호 · 미대상(재정영향없음)으로 맞춘다. 우리 '추계(부처 자료)'는 추계로 본다.
3 칸 대조(정답지가 추계한 항목마다): 방법, 인원(지급 대상), 회의 횟수·수량, 단가·기준 금액, 추계기간(시작연도·연수), 국비·지방비.
   verdict: 일치 / 근접(±10%) / 불일치 / 자료요청(정상: 정답지가 부처 제출값을 썼고 우리가 같은 값을 부처 자료로 요청) /
   자료요청(누락: 부처 자료가 필요한데 요청 없이 빠뜨림) / 해당없음.
   불일치·자료요청이면 cause 하나: 규칙 없음 / 규칙 있으나 미적용 / 사실 확인 실패(공개 자료로 찾을 수 있었는데 못 찾음) /
   부처 자료(정답이 부처 제출값) / 정답의 근거 없는 가정(정답지에 근거 서술이 없는 가정) / 최신 자료 차이 / 계산·검증 오류 / 판정 차이.
4 합계: 우리 기본 시나리오 합계와 정답지 합계(백만원), 비율. 상쇄로 맞은 합계는 practitioner.offset=true.
5 실무자 기준: method_ok(정답지가 추계한 항목의 방법이 모두 맞음), usable(방법이 맞고, 값이 맞거나 근접하거나 정상 자료요청).
6 3호 참고 금액(alternatives)이 있으면 정답지가 그 요인을 추계했는지와 금액 비교를 note에.
문장은 짧게, 정답지 원문 근거로만. 의안 원문·정답지 밖 추측 금지."""

SCHEMA_TEXT = """grade.json 형식:
{"bill_no": "", "reply": {"ours": "", "answer": "", "match": true},
 "factors": [{"clause": "", "answer": "추계|3호|1호|미대상", "ours": "추계|3호|1호|미대상|없음", "match": "일치|불일치|우리 누락|우리 과다", "note": ""}],
 "cells": [{"item": "", "variable": "방법|인원|회의·수량|단가·기준금액|기간|국비·지방비", "ours": "", "answer": "",
            "verdict": "일치|근접|불일치|자료요청(정상)|자료요청(누락)|해당없음", "cause": "", "note": ""}],
 "total": {"ours_mil": 0, "answer_mil": 0, "ratio": 0},
 "practitioner": {"method_ok": true, "usable": true, "offset": false},
 "alternatives": [{"clause": "", "ours_mil": 0, "answer": "", "note": ""}],
 "summary": ""}"""


def _ours(out: dict) -> str:
    """우리 결과를 채점자가 읽을 요약으로(판정·방법표·칸·합계·참고 금액·자료 요청)."""
    st = out.get("state", {})
    dec = st.get("decision", {})
    lines = [f"status: {out.get('status')} · 회답 유형: {dec.get('label', '')}"]
    for f in dec.get("factors", []):
        lines.append(f"- 요인 {f['clause_id']} {f.get('title', '')}: {f['decision']}"
                     + (f"(1차 {f['first_decision']})" if f.get("first_decision") not in (None, f["decision"]) else "")
                     + (" · 부처 자료" if str(f.get("agency_data")) == "True" else "")
                     + (f" — {f.get('reason', '')[:120]}" if f["decision"] != "추계" else ""))
    for f in (st.get("method") or {}).get("factors", []):
        for b in f["bodies"]:
            lines.append(f"  · 방법 [{b['id']}] {f['clause_id']} {b['name']}: {b['method']} · {b['payer']}"
                         + (" · (3호 참고)" if b["alt"] else ""))
    for x in st.get("facts") or []:
        lines.append(f"  · 사실 {x['id']} {x['question']} → {x['answer'][:100] if x['found'] else '못 찾음'}")
    res = out.get("result") or {}
    for c in res.get("evidence", []):
        v = c["value"]
        v = sum(v.values()) if isinstance(v, dict) else v
        lines.append(f"  · 칸 {c['variable']}: {v:,.0f}{c.get('unit', '')} [{c.get('grade', '')}] {str(c.get('why') or '')[:100]}")
    for k, sc in (res.get("scenarios") or {}).items():
        lines.append(f"합계({k}): {sc['total_won'] / 1e6:,.1f}백만원 · 연도별 "
                     + ", ".join(f"{y}:{v / 1e6:,.1f}" for y, v in sorted(sc['per_year_won'].items())))
    for a in res.get("alternatives") or st.get("alternatives") or []:
        lines.append(f"3호 참고: {a['clause_id']} {a['title']} {a['total_won'] / 1e6:,.1f}백만원")
    for r in out.get("data_requests", []):
        lines.append(f"자료 요청: {r['item']} ({r['kind']}) — {str(r['why'])[:100]}")
    return "\n".join(lines)


def _answer(bill: str) -> str:
    from backend.erce_web.config import GENERATED_DIR
    from backend.nabo_style.committee_calc import _estimate_texts
    text = _estimate_texts().get(bill, "")
    if text:
        return text
    for line in (GENERATED_DIR / "assembly_22_triage" / "corpus.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        if r["bill_no"] == bill:
            return r.get("reply_text") or ""
    return ""


def pack(run_dir: Path, grade_dir: Path) -> Path:
    out = json.loads((run_dir / "out.json").read_text(encoding="utf-8"))
    bill = out["state"]["ident"]["bill_no"]
    d = grade_dir / bill
    d.mkdir(parents=True, exist_ok=True)
    (d / "packet.md").write_text(f"# {bill} 채점 묶음\n\n{RUBRIC}\n\n{SCHEMA_TEXT}\n\n## 우리 결과\n{_ours(out)}\n\n"
                                 f"## 정답지(국회예산정책처 회답 원문)\n{_answer(bill)}\n", encoding="utf-8")
    return d


def summarize(grade_dir: Path) -> str:
    gs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(grade_dir.glob("*/grade.json"))]
    if not gs:
        return "(채점 없음)"
    reply = sum(g["reply"]["match"] for g in gs)
    fac = Counter(f["match"] for g in gs for f in g["factors"])
    cells = Counter(c["verdict"] for g in gs for c in g["cells"])
    causes = Counter(c["cause"] for g in gs for c in g["cells"] if c["verdict"] not in ("일치", "근접", "해당없음") and c["cause"])
    by_var = {}
    for g in gs:
        for c in g["cells"]:
            if c["verdict"] != "해당없음":
                ok = c["verdict"] in ("일치", "근접", "자료요청(정상)")
                n, k = by_var.get(c["variable"], (0, 0))
                by_var[c["variable"]] = (n + 1, k + ok)
    near = sum(1 for g in gs if g["total"]["answer_mil"] and 0.9 <= g["total"]["ratio"] <= 1.1 and not g["practitioner"]["offset"])
    estimates = sum(1 for g in gs if g["total"]["answer_mil"])
    rows = ["| 의안 | 회답 유형 | 요인 일치 | 합계(우리/정답, 백만원) | 방법 | 실무 사용 |", "|---|---|---|---|---|---|"]
    for g in gs:
        fm = sum(f["match"] == "일치" for f in g["factors"])
        t = g["total"]
        rows.append(f"| {g['bill_no']} | {'✓' if g['reply']['match'] else '✗'} {g['reply']['ours']}/{g['reply']['answer']} | "
                    f"{fm}/{len(g['factors'])} | {t['ours_mil']:,.0f}/{t['answer_mil']:,.0f} | "
                    f"{'✓' if g['practitioner']['method_ok'] else '✗'} | {'✓' if g['practitioner']['usable'] else '✗'} |")
    lines = [f"- 회답 유형 {reply}/{len(gs)}", f"- 요인 판정 {dict(fac)}",
             f"- 칸 {dict(cells)}", "- 칸 종류별(맞음/전체): " + ", ".join(f"{k} {v[1]}/{v[0]}" for k, v in by_var.items()),
             f"- 틀린 칸 원인 {dict(causes)}", f"- 합계 ±10%(상쇄 제외) {near}/{estimates}",
             f"- 실무 사용 가능 {sum(g['practitioner']['usable'] for g in gs)}/{len(gs)}"]
    return "\n".join(rows + [""] + lines)


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "pack":
        print(pack(Path(sys.argv[2]), Path(sys.argv[3])))
    elif cmd == "sum":
        print(summarize(Path(sys.argv[2])))


if __name__ == "__main__":
    main()
