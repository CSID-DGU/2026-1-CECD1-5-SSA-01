"""추계 설계도 + 자료 요청서: 파이프라인 결과(out)를 바꾸지 않고 읽어서, 총액과 따로 볼 구조와 빈칸을 정리한다.

정답지 166건 중 공개자료만으로 총액을 낼 수 있는 의안은 25%뿐이라(나머지는 부처 제출자료),
결과를 '구조가 맞는가'와 '비어 있는 칸을 누구에게 무엇을 요청하는가'로 나눠 보여 준다.
"""
from __future__ import annotations

import re

AGENCY = re.compile(r"[가-힣]+(?:공단|공사|부|처|청|위원회|원|회)(?=[·\s,]|\s*자료)")
NOT_AGENCY = {"국회예산정책처", "부처", "인원", "정원", "지원", "위원", "회원", "직원", "금원", "횟수회", "매회", "연회", "청", "처", "부"}
EMPTY_GRADES = {"근거 없음", "missing"}


def _agencies(text: str) -> list[str]:
    seen = []
    for m in AGENCY.finditer(text or ""):
        a = m.group(0)
        if a not in seen and a not in NOT_AGENCY and not a.endswith(("만원", "억원", "천원")):
            seen.append(a)
    return seen


def _need(why: str) -> str:
    # '… 부처 자료 필요: <무엇> — <기관> 자료 필요.' 에서 <무엇>만
    m = re.search(r"자료 필요:\s*(.+?)(?:\s+—\s+[^—]*자료 필요\.?)?$", why or "")
    return (m.group(1) if m else why or "").strip()


def _cell(card: dict | None, value) -> dict:
    card = card or {}
    grade = card.get("grade", "")
    empty = grade in EMPTY_GRADES or value in (0, None, {}) and grade != "법령"
    return dict(value=value, grade=grade, source=card.get("source", ""), empty=empty)


def build(out: dict) -> dict:
    state = out.get("state") or {}
    design = state.get("design") or {}
    decision = state.get("decision") or {}
    spec = out.get("spec") or {}

    judged = [dict(clause=f.get("clause_id", ""), title=f.get("title", ""), decision=f.get("decision", ""),
                   nature=f.get("nature", ""), reason=f.get("reason", ""))
              for f in decision.get("factors") or []]
    judged += [dict(clause=o.get("clause_id", ""), title=o.get("title", ""), decision=o.get("decision", "재정영향없음"),
                    nature="", reason=o.get("reason", ""))
               for o in decision.get("others") or []]

    groups = []
    spec_groups = {g.get("name"): g for g in spec.get("groups") or []}
    for g in design.get("groups") or []:
        s = spec_groups.get(g.get("name"), {})
        rec, amt = s.get("recipients") or {}, s.get("amount") or {}
        people = _cell(rec if "grade" in rec else {"grade": "원장", "source": rec.get("ledger_id", "")},
                       rec.get("value", rec.get("ledger_id")))
        price = _cell(amt.get("card"), amt.get("min"))
        times = g.get("times_per_year") or amt.get("times") or 1
        formula = "인원 × 1인당 단가" + (f" × 연 {times}회" if times not in (1, None) else "")
        if g.get("needs_rate"):
            formula += " × 비율"
        groups.append(dict(name=g.get("name", ""), sign=g.get("sign", 1), who=g.get("who", ""),
                           formula=formula, people=people, price=price,
                           price_kind=g.get("amount_kind", ""), indexed=g.get("amount_indexed"),
                           why=g.get("why", "")))

    requests, by_item = [], {}
    asks = out.get("data_requests") or [dict(item=n.get("name", ""), who=n.get("who", ""), why=n.get("reason", ""))
                                        for n in out.get("needs_input") or []]  # 이전 실행은 needs_input에만 있음
    for r in asks:
        why = r.get("why", "")
        agencies = _agencies(why) or by_item.get(r.get("item"), [])  # 같은 그룹의 앞 요청과 같은 기관
        by_item.setdefault(r.get("item"), agencies)
        requests.append(dict(item=r.get("item", ""), who=r.get("who", ""), need=_need(why),
                             agencies=agencies, kind=r.get("kind", "")))

    return dict(bill_no=spec.get("bill_no") or out.get("result", {}).get("bill_no", ""),
                title=spec.get("bill_title", ""), status=out.get("status", ""),
                judged=judged, net="개정안 − 현행: " + " / ".join(
                    f"{'+' if g['sign'] >= 0 else '−'} {g['name']}" for g in groups),
                groups=groups, years=spec.get("payment_years") or design.get("payment_years") or [],
                years_why=design.get("payment_years_why", ""), split=design.get("split") or {},
                excluded=spec.get("excluded") or [], requests=requests,
                filled=sum(not c["empty"] for g in groups for c in (g["people"], g["price"])),
                cells=2 * len(groups))


def markdown(bp: dict) -> str:
    L = [f"# 추계 설계도 — {bp['title']}", "", f"상태: {bp['status']} · 채운 칸 {bp['filled']}/{bp['cells']}", "",
         "## 1. 조문 판단"]
    L += [f"- {j['clause']} {j['title']}: **{j['decision']}**" + (f" ({j['nature']})" if j['nature'] else "")
          + f" — {j['reason']}" for j in bp["judged"]]
    L += ["", "## 2. 순증 정의", bp["net"], "", "## 3. 그룹과 산식"]
    for g in bp["groups"]:
        L.append(f"- **{g['name']}** ({'+' if g['sign'] >= 0 else '−'}) 대상: {g['who']}")
        L.append(f"  - 산식: {g['formula']}")
        for k, c in (("인원", g["people"]), ("단가", g["price"])):
            L.append(f"  - {k}: " + ("**빈칸 → 자료 요청**" if c["empty"] else f"{c['value']} [{c['grade']}] {c['source'][:120]}"))
    years = bp["years"]
    L += ["", "## 4. 추계기간", f"{years[0]}~{years[-1]} ({len(years)}년) — {bp['years_why']}" if years else "미정",
          "", "## 5. 분담", (bp["split"] or {}).get("why") or "미정", "", "## 6. 추계하지 않은 항목"]
    L += [f"- {e.get('item')}: {e.get('reason')}" for e in bp["excluded"]] or ["- 없음"]
    L += ["", "# 자료 요청서"]
    L += [f"{i}. [{', '.join(r['agencies']) or '소관 부처'}] {r['item']} — {r['need']}"
          for i, r in enumerate(bp["requests"], 1)] or ["- 요청할 자료 없음"]
    return "\n".join(L)
