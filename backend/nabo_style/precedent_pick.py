"""판단마다 가장 비슷한 22대 선례 1~2건을 골라 같은 점·다른 점·원문 인용과 함께 붙인다(분석관이 초안 근거를 빨리 확인하도록).

후보는 그 판단이 인용한 가이드북 절(§ 절 id)의 근거 사례다 — AI는 규칙만 읽고 의안번호는 못 봤으므로, 판단이 끝난 뒤
코드가 그 절의 사례를 꺼내 보여 주고 AI는 상황이 같은 것을 고르기만 한다. 고른 결과는 판단을 바꾸지 않는다(화면 표시용).
후보 글에는 의안번호를 싣지 않고 P1·P2 번호만 쓰며, 번호와 의안번호의 대응은 코드가 붙인다.
인용은 후보 글에 글자 그대로 있어야 하고, 없으면 그 고른 줄을 버린다.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

from backend.nabo_style import guidebook, guides

MAX_PER_FACTOR = 10
TEXT_CHARS = 900


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


S, B = {"type": "string"}, {"type": "boolean"}
SCHEMA = _obj({"factors": {"type": "array", "items": _obj({
    "clause_id": S,
    "picks": {"type": "array", "items": _obj({"pid": S, "row": S, "same": S, "diff": S, "quote": S, "agrees": B})},
    "closest": S,
    "why": S})}})

PROMPT = """당신은 국회예산정책처 비용추계 분석관을 돕습니다. 아래는 새 의안의 재정수반요인 판단과, 그 판단이 따른 가이드 규칙의
근거가 된 22대 국회예산정책처 회답 사례(후보)입니다. 분석관이 초안을 빨리 확인할 수 있게, 판단마다 **상황이 가장 비슷한 사례를
1~2건** 고르세요. 판단을 바꾸는 단계가 아니라 근거를 보여 주는 단계입니다.

- 비슷한 상황: 조문 형태(의무·재량, 하위법령 위임, 정원·금액이 법에 있는지), 설치 단위(중앙 한 곳·시·도·시·군·구마다),
  대상·성격(같은 기능의 위원회·같은 종류의 계획·조사·지원), 기존 사업·조직이 있는지가 같은가를 봅니다. 분야·부처가 같은 것보다
  이런 상황이 같은 것이 먼저입니다.
- 고른 사례마다: pid(P번호), row(그 사례의 조문 번호), same(이 의안과 같은 점), diff(다른 점, 없으면 빈 문자열),
  quote(그 사례의 처리·이유가 적힌 문장을 후보 글에서 글자 그대로 복사), agrees(그 사례의 처리가 이 의안 판단과 같으면 true).
- 같은 상황인데 처리가 이 의안 판단과 다르면(agrees=false) 그것도 골라 보여 주세요 — 분석관이 다시 봐야 할 곳입니다.
- closest: 고른 사례 가운데 위 '비슷한 상황'(조문 형태·설치 단위·기존 사업·조직 유무)이 이 의안과 가장 가까운 사례 하나의 pid.
  판단과 같은 쪽이라서 고르지 말고, 상황만 보고 고릅니다(분야·기능이 같다는 것만으로는 가깝다고 보지 않음). picks가 비면 빈 문자열.
- 비슷한 사례가 없으면 picks를 비우고 why에 이유를 적습니다. 억지로 고르지 않습니다. why에는 고른 이유도 짧게 적습니다.
- factors에는 아래 판단마다 한 줄씩, clause_id를 그대로 적습니다.

=== 이 의안의 판단 ===
{factors}

=== 후보 사례(22대 국회예산정책처 회답) ===
{candidates}
"""


@lru_cache(maxsize=1)
def _casebook() -> dict[str, list[dict]]:
    from backend.nabo_style.research.casebook import OUT
    rows: dict[str, list[dict]] = {}
    if OUT.exists():
        for line in OUT.open(encoding="utf-8"):
            d = json.loads(line)
            rows.setdefault(d["bill_no"], []).append(d)
    return rows


@lru_cache(maxsize=1)
def _committee_cases() -> dict:
    p = guides.DIR / "committee_cases.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def cited_sections(text: str, known: set[str]) -> list[str]:
    """판단 글에 나온 가이드북 절 id(처음 나온 순서). 긴 id부터 찾고 겹치는 자리는 건너뛴다 — 뒤에 조사가 붙어도 찾는다."""
    hits: list[tuple[int, int, str]] = []
    for sid in sorted(known, key=len, reverse=True):
        for m in re.finditer(re.escape(sid) + r"(?![.#\w]*\.)", text or ""):
            if not any(a <= m.start() < b for a, b, _ in hits):
                hits.append((m.start(), m.end(), sid))
    return list(dict.fromkeys(sid for _, _, sid in sorted(hits)))


def _bigrams(s: str) -> set[str]:
    s = re.sub(r"\s+", "", s or "")
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _text(bill_no: str, factor: dict) -> str:
    """후보 글: 위원회면 위원회 전수 분석 요약, 아니면 사례집 조문 행(이 요인과 낱말이 많이 겹치는 행부터, 화면 순서용)."""
    cc = _committee_cases().get(bill_no)
    if cc and factor.get("cost_type") == "위원회·협의체" and cc["rows"]:
        return "\n".join(r["text"] for r in cc["rows"][:3])[:TEXT_CHARS]
    rows = _casebook().get(bill_no, [])
    if not rows:
        return _summary(bill_no)
    key = _bigrams(f"{factor.get('title', '')} {factor.get('content', '')}")
    rows = sorted(rows, key=lambda r: -len(key & _bigrams(f"{r.get('title', '')} {r.get('content', '')}")))[:2]
    return "\n".join(f"{r.get('clause', '')} {r.get('title', '')} | 판정 {r.get('decision', '')} | 내용: {(r.get('content') or '')[:200]}"
                     f"\n이유: {(r.get('reason') or '')[:400]}" for r in rows)[:TEXT_CHARS]


def _summary(bill_no: str) -> str:
    """사례집에 조문 행이 없는 회답(규칙 근거 2,790건 중 164건 — 조문별 추계 여부 표가 없는 옛 추계서 등)은 회답 본문의
    '비용추계 결과'와 '총괄적 전제' 첫머리로 대신한다. 비우면 AI가 고를 글이 없어 같은 종류 선례가 통째로 빠진다
    (법원 신설: 후보 8건이 모두 빈 글)."""
    from backend.nabo_style.committee_calc import _estimate_texts
    t = " ".join((_estimate_texts().get(bill_no) or "").split())
    parts = []
    for head, n in (("비용추계 결과", 300), ("총괄적 전제", TEXT_CHARS - 300)):
        i = t.find(head)
        if i >= 0:
            parts.append(t[i:i + n])
    return "\n".join(parts)[:TEXT_CHARS]


def candidates(sections: list[str], bill_no: str, cutoff: str, bill_name: str) -> list[dict]:
    """인용한 절들의 규칙 근거 사례(반대 사례 포함) — 이 의안·같은 의안명은 빼고, 같은 의안명 계열은 최근 한 건만."""
    cards = guidebook._cards()
    basis = guidebook._Basis(cards, cutoff, bill_no, bill_name)
    by_id = {s["id"]: s for ch in cards.get("chapters", []) for s in ch["sections"]}
    lists = []
    for sid in sections:
        if sid in by_id:
            for r, cs, co in guidebook.kept_rules(by_id[sid]["rules"], basis):
                lists.append([dict(c, rule=f"{sid}#{by_id[sid]['rules'].index(r)}", rule_text=f"{r['if']} → {r['then']}")
                              for c in sorted(cs + co, key=lambda c: c["reply"], reverse=True)])
        for key, sup in cards.get("core_support", {}).items():
            if key.startswith(sid + "#") or key.startswith(sid + "."):
                lists.append([dict(c, rule=key, rule_text="") for c in basis.usable(sup.get("cases", []))])
    out, names = [], set()
    while len(out) < MAX_PER_FACTOR and any(lists):  # 규칙마다 돌아가며 한 건씩 — 한 규칙의 사례가 자리를 다 차지하지 않게
        for lst in lists:
            while lst:
                c = lst.pop(0)
                nm = basis.name(c)
                if nm not in names:
                    names.add(nm)
                    out.append(c)
                    break
            if len(out) >= MAX_PER_FACTOR:
                break
    return out


def _flat(s: str) -> str:
    return re.sub(r"[\s“”\"'‘’…·ㆍ]", "", s or "")


def build(state: dict, skip: set[str] | None = None) -> tuple[str, dict[str, dict], list[str]]:
    """프롬프트, P번호 → 후보, 판단 요인 id 목록. skip: 다른 단계가 이미 선례를 붙인 요인(다시 찾지 않는다)."""
    ident, cutoff = state["ident"], state["cutoff"]
    known = {s["id"] for ch in guidebook._cards().get("chapters", []) for s in ch["sections"]}
    known |= {k.split("#")[0] for k in guidebook._cards().get("core_support", {})}
    why = {f["clause_id"]: f for f in (state.get("method") or {}).get("factors", [])}
    pool: dict[str, dict] = {}
    seen: dict[str, str] = {}
    flines, clines, ids = [], [], []
    for f in state["decision"]["factors"]:
        if f["clause_id"] in (skip or ()):
            continue
        m = why.get(f["clause_id"], {})
        text = " ".join([f.get("basis", ""), m.get("why", ""), m.get("reason", "")]
                        + [b.get("why", "") for b in m.get("bodies", [])])
        secs = cited_sections(text, known)
        cands = candidates(secs, ident.get("bill_no", ""), cutoff, ident.get("title", "")) if secs else []
        if not cands:
            continue
        ids.append(f["clause_id"])
        pids = []
        for c in cands:
            if c["bill_no"] not in seen:
                pid = f"P{len(seen) + 1}"
                seen[c["bill_no"]] = pid
                pool[pid] = dict(bill_no=c["bill_no"], reply_date=c["reply"], text=guides.strip_bills(_text(c["bill_no"], f)),
                                 rule=c["rule"])
                clines.append(f"[{pid}] {pool[pid]['text']}")
            pids.append(seen[c["bill_no"]])
        flines.append(f"- [{f['clause_id']}] {f.get('title', '')}: {f.get('content', '')}\n  판단: {m.get('decision') or f['decision']}"
                      f" — {(m.get('reason') or f.get('reason', ''))[:300]}\n  따른 가이드 절: {', '.join(secs)}"
                      f"\n  후보: {', '.join(pids)}")
    prompt = PROMPT.format(factors="\n".join(flines), candidates="\n\n".join(clines)) if ids else ""
    return prompt, pool, ids


def check(ans: dict, pool: dict[str, dict], ids: list[str]) -> list[str]:
    out = []
    got = [f["clause_id"] for f in ans["factors"]]
    out += [f"[{i}] 판단에 대한 줄이 없음(clause_id 그대로)" for i in ids if i not in got]
    for f in ans["factors"]:
        if f["clause_id"] not in ids:
            out.append(f"[{f['clause_id']}]는 위 판단 목록에 없음")
        if len(f["picks"]) > 2:
            out.append(f"[{f['clause_id']}] 사례는 1~2건만")
        if f.get("closest") and f["closest"] not in {p["pid"] for p in f["picks"]}:
            out.append(f"[{f['clause_id']}] closest {f['closest']}는 고른 사례(picks) 가운데 하나여야 함")
        if f["picks"] and not f.get("closest"):
            out.append(f"[{f['clause_id']}] 고른 사례가 있으면 closest에 가장 가까운 사례 하나의 pid")
        for p in f["picks"]:
            if p["pid"] not in pool:
                out.append(f"[{f['clause_id']}] {p['pid']}는 후보 번호가 아님")
            elif len(_flat(p["quote"])) < 8 or _flat(p["quote"]) not in _flat(pool[p["pid"]]["text"]):
                out.append(f"[{f['clause_id']}] {p['pid']} 인용이 후보 글에 글자 그대로 없음 “{p['quote'][:40]}”")
    return out


def attach(ans: dict, pool: dict[str, dict]) -> list[dict]:
    """검증을 통과한 고른 줄만 남겨 의안번호·의안명·회답일을 코드가 붙인다."""
    names = guidebook._cards().get("case_names", {})
    out = []
    for f in ans["factors"]:
        picks = []
        for p in f["picks"][:2]:
            c = pool.get(p["pid"])
            if c and len(_flat(p["quote"])) >= 8 and _flat(p["quote"]) in _flat(c["text"]):
                picks.append(dict(bill_no=c["bill_no"], bill_name=names.get(c["bill_no"], ""), reply_date=c["reply_date"],
                                  rule=c["rule"], row=p["row"], same=p["same"], diff=p["diff"], quote=p["quote"],
                                  agrees=p["agrees"], closest=p["pid"] == f.get("closest"), text=c["text"]))
        out.append(dict(clause_id=f["clause_id"], picks=picks, why=f["why"]))
    return out


def _side(decision: str) -> str:
    return (decision or "").split("(")[0].strip()  # '추계(부처 자료)' → '추계'


def conflicts(basis: list[dict] | None, first: list[dict], final: list[dict]) -> list[dict]:
    """상황이 가장 가까운 선례(closest)와 최종 판정이 다른 요인. 방법 결정이 1차 판정을 뒤집었는데 가장 가까운 선례가 뒤집은 쪽과
    다르면 flipped — 형태가 다른 선례 하나로 판정을 바꾼 경우다(2200990: 별도 위원회 신설 선례로 사무처 내부 기구를 추계)."""
    one = {f["clause_id"]: _side(f.get("decision", "")) for f in first}
    now = {f["clause_id"]: _side(f.get("decision", "")) for f in final}
    out = []
    for f in basis or []:
        c = next((p for p in f["picks"] if p.get("closest")), None)
        if c and not c["agrees"]:
            cid = f["clause_id"]
            out.append(dict(clause_id=cid, bill_no=c["bill_no"], reply_date=c["reply_date"], quote=c["quote"],
                            flipped=bool(one.get(cid) and now.get(cid) and one[cid] != now[cid])))
    return out


def conflict_warning(found: list[dict]) -> str:
    """분석관 화면 문구(없으면 빈 문자열)."""
    if not found:
        return ""
    parts = [f["clause_id"] + (" — 1차 판정을 뒤집었는데 가장 비슷한 선례는 뒤집기 전과 같은 쪽" if f["flipped"] else "") for f in found]
    return (f"상황이 가장 비슷한 선례와 판정이 다른 요인 {len(found)}개: {'; '.join(parts)}. "
            "이 요인의 판정과 금액은 근거가 약하니 선례와 대조해 확인해 주세요.")


def run(gpt, state: dict, log, skip: set[str] | None = None) -> list[dict]:
    """판단이 끝난 뒤 한 번. 후보가 없거나 검증을 끝내 못 넘은 줄은 비워 둔다(판단·금액에는 영향 없음)."""
    prompt, pool, ids = build(state, skip)
    if not ids:
        return []
    log("precedent", "running", f"AI가 판단 {len(ids)}개마다 가장 비슷한 22대 선례를 고르는 중", None)
    ans, info = gpt("precedent_pick", prompt, SCHEMA)
    problems = check(ans, pool, ids)
    if problems:
        ans, info = gpt("precedent_pick", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + "\n".join(problems),
                        SCHEMA)
    out = attach(ans, pool)
    state.setdefault("usage", []).append(info.get("usage"))
    log("precedent", "done", f"선례 {sum(len(f['picks']) for f in out)}건(판단과 다른 선례 "
        f"{sum(not p['agrees'] for f in out for p in f['picks'])}건)", dict(precedent_basis=out))
    return out
