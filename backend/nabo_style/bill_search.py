"""유사 선례 찾기(화면 부가기능): 평소 말로 물으면 비슷한 22대 국회예산정책처 회답 의안을 보여 준다.

1) AI가 요청의 맥락을 읽고 선례 검색어(법률 이름·제도 이름·조 제목에 나올 말)로 바꾼다.
2) 코드가 사례집(재정수반요인별 회답 판단)에서 글자 2-gram으로 후보 의안을 모은다(기준일 이전 회답만).
3) AI가 후보를 요청과 가까운 순서로 고르고, 왜 비슷한지 한 줄씩 단다.
"""
from __future__ import annotations

import re
from functools import lru_cache

from backend.nabo_style.precedents import _book, _generic, _grams

GROUND = {"3호": "미첨부(3호, 자료 부족)", "1호": "미첨부(1호, 연평균 10억 미만)", "2호": "미첨부(2호, 기밀)",
          "재정영향없음": "재정수반 없음", "추계": "추계"}


def _flat(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


@lru_cache(maxsize=1)
def _index() -> tuple[tuple[dict, frozenset, frozenset, frozenset, str], ...]:
    out = []
    for r, title_g, _ in _book():
        if _generic(r["title"]):  # 정의·책무·벌칙 같은 일반 조문은 선례로 보여 줄 뜻이 없다
            continue
        text = r["title"] + (r.get("content") or "") + (r.get("article") or "")[:400]
        out.append((r, _grams(r["bill_name"]), title_g, _grams(text), _flat(r["bill_name"] + r["title"] + text)))
    return tuple(out)


def _candidates(keywords: list[str], cutoff: str, k: int = 30) -> list[tuple[str, list[dict]]]:
    """의안별로: 검색어마다 가장 잘 맞는 요인 점수를 더한다. 맞은 요인은 점수 순으로 같이 돌려준다."""
    bills: dict[str, dict] = {}
    for kw in keywords:
        kg, flat = _grams(kw), _flat(kw)
        if not kg:
            continue
        best: dict[str, float] = {}
        for r, name_g, title_g, text_g, blob in _index():
            if not r.get("reply_date") or r["reply_date"] > cutoff:
                continue
            score = (2 * len(kg & name_g) + 3 * len(kg & title_g) + 2 * len(kg & text_g)) / len(kg)
            if flat and flat in _flat(r["title"]):  # 조 제목에 검색어가 그대로 있으면 가장 가깝다
                score += 5
            elif flat and flat in blob:
                score += 2
            if score < 3:
                continue
            b = bills.setdefault(r["bill_no"], dict(score=0.0, rows={}))
            key = r["clause"] + r["title"]
            b["rows"][key] = max(b["rows"].get(key, (0, r)), (score, r), key=lambda x: x[0])
            best[r["bill_no"]] = max(best.get(r["bill_no"], 0), score)
        for bill_no, s in best.items():
            bills[bill_no]["score"] += s
    ranked = sorted(bills.items(), key=lambda x: (x[1]["score"], next(iter(x[1]["rows"].values()))[1]["reply_date"]),
                    reverse=True)[:k]
    return [(b, [r for _, r in sorted(v["rows"].values(), key=lambda x: -x[0])]) for b, v in ranked]


def _clause(c: str) -> str:
    """'20조' → '제20조', '4조의2' → '제4조의2'."""
    return c if not c or c.startswith("제") else "제" + c


def _all_rows(bill_no: str) -> list[dict]:
    return [r for r, *_ in _index() if r["bill_no"] == bill_no]


def search_bills(question: str, cutoff: str, *, limit: int = 10) -> tuple[list[dict], dict]:
    from backend.nabo_style.ai_pipeline import gpt
    plan_schema = {"type": "object", "additionalProperties": False, "required": ["keywords", "why"],
                   "properties": {"keywords": {"type": "array", "items": {"type": "string"}}, "why": {"type": "string"}}}
    plan, _ = gpt("bill_query", (
        "아래 요청과 비슷한 국회예산정책처 비용추계 선례(22대 국회 회답)를 찾으려 합니다. 선례는 의안 이름"
        "(예: '모자보건법 일부개정법률안'), 조 제목(예: '임산부 교통비 지원', '위원회의 설치'), 조문 내용으로 찾습니다.\n"
        "요청이 어떤 제도·대상·지원을 말하는지 맥락을 먼저 읽고, 검색어 2~6개(각 2~15자, 가장 맞는 것부터)를 정하세요. "
        "관련 법률 이름, 제도·사업 이름, 조 제목에 나올 법령 용어를 섞습니다(평소 말은 법령 용어로). why에는 해석 한 문장.\n"
        "요청: " + question), plan_schema, effort="low")
    cands = _candidates(plan["keywords"], cutoff)
    if not cands:
        return [], dict(core=plan["keywords"], why=plan["why"])
    lines = []
    for b, rows in cands:
        r0 = rows[0]
        facs = "; ".join(f"{r['title']}({r['decision']})" for r in rows[:4])
        lines.append(f"- {b} | {r0['bill_name']} | 회답 {r0['reply']} {r0['reply_date']} | 맞은 조문: {facs}")
    rank_schema = {"type": "object", "additionalProperties": False, "required": ["picks", "why"], "properties": {
        "why": {"type": "string"},
        "picks": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["bill_no", "point"],
                                             "properties": {"bill_no": {"type": "string"}, "point": {"type": "string"}}}}}}
    ranked, _ = gpt("bill_rank", (
        "아래 요청과 비슷한 비용추계 선례 의안을 후보에서 고르세요. 요청과 가장 가까운 것부터 최대 "
        f"{limit}건, 관계없는 의안은 뺍니다. 같은 제도·같은 대상·같은 방식의 지원이나 설치를 다룬 의안이 먼저입니다.\n"
        "point에는 요청과 무엇이 비슷한지 한 문장(30자 안팎, 의안번호 없이). why에는 맨 앞 의안을 고른 이유 한 문장.\n"
        f"요청: {question}\n후보:\n" + "\n".join(lines)), rank_schema, effort="low")
    by_bill = dict(cands)
    out = []
    for p in ranked["picks"]:
        if p["bill_no"] not in by_bill or any(o["bill_no"] == p["bill_no"] for o in out):
            continue
        matched = by_bill[p["bill_no"]]
        keys = {(r["clause"], r["title"]) for r in matched}
        rest = [r for r in _all_rows(p["bill_no"]) if (r["clause"], r["title"]) not in keys]
        r0 = matched[0]
        out.append(dict(
            bill_no=p["bill_no"], bill_name=r0["bill_name"], propose_date=r0.get("propose_date"),
            reply_date=r0["reply_date"], reply=r0["reply"], point=p["point"],
            factors=[dict(clause=_clause(r["clause"]), title=r["title"], decision=GROUND.get(r["decision"], r["decision"]),
                          matched=i < min(3, len(matched)))
                     for i, r in enumerate(matched + rest)]))
        if len(out) >= limit:
            break
    return out, dict(core=plan["keywords"], why=ranked["why"] or plan["why"])
