"""Per-type judgment guides (data/guides/*.json) → only the parts a bill needs, for the triage prompt.

A guide holds NABO's majority practice per situation, with support counts and cited cases. Dumping whole
guides into every prompt drowns the rules that matter, so each judgment has a trigger on the bill text and
only triggered judgments are rendered, one line per condition with one short case.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).resolve().parent / "data" / "guides"

COMMITTEE = re.compile(r"(위원회|협의회|심의회|협의체)(를|을)?(둔다|두어야|둘수있|설치|구성)")
# committee judgment id → trigger on the flattened operative text (None = always when a committee is present)
COMMITTEE_TRIGGERS = {
    "factor_grouping": None,
    "existing_committee": None,
    "who_is_paid": None,
    "sub_bodies": re.compile(r"실무위원회|전문위원회|분과위원회|소위원회|운영위원회|실무협의회"),
    "local_committees": re.compile(r"(시ㆍ도|시·도|시ㆍ군ㆍ구|시·군·구|교육청|학교|지방자치단체)[^.]{0,40}(위원회|협의회)"),
    "secretariat_support_units": re.compile(r"사무국|사무처|사무기구|지원단|추진단"),
    "adhoc_event_committees": re.compile(r"추천위원회"),
    "committees_in_large_cash_benefit_bills": re.compile(r"기본소득"),
    "standing_members_and_boards": re.compile(r"상임위원(?!회)|이사회"),  # not '국회 소관 상임위원회'
    "meeting_transparency": re.compile(r"회의록|속기록|생중계|회의영상|영상으로공개"),
}
DUTY = re.compile(r"책무")


@lru_cache(maxsize=None)
def _load(name: str) -> dict:
    return json.loads((DIR / f"{name}.json").read_text(encoding="utf-8"))


BILL_NO = re.compile(r"(?<![\d,.])2[12]\d{5}(?!\d)")


def strip_bills(text: str) -> str:
    """Rules go to the AI without the bill numbers they were learned from: numbers are evidence for us, not for it."""
    text = BILL_NO.sub("", text)
    text = re.sub(r"\([ \t]*[·,:/ \t]*", "(", text)  # '(: 분쟁형…' / '(·, 2207460' leftovers
    text = re.sub(r"\s*[·,]\s*(?=[·,)])", "", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"[ \t]+([,·)])", r"\1", text)
    text = re.sub(r"(예|사례|선례)\s*:\s*(?=[\s,·)]|$)", "", text)
    return re.sub(r"[ \t]{2,}", " ", text)


def _case(cases: list[dict], skip: str = "") -> str:
    cases = [c for c in cases if c.get("bill_no") != skip]  # the bill under estimate never cites itself
    if not cases:
        return ""
    c = cases[0]
    quote = re.sub(r"\s+", " ", c.get("quote", "")).strip()
    return f" 예: “{quote[:90]}{'…' if len(quote) > 90 else ''}”"


def _hide(text: str, bill_no: str) -> str:
    """Drop the bill under estimate from a support list ('2200800·2213915·2214474') — its own answer is not evidence."""
    if not bill_no:
        return text
    return re.sub(rf"\s*·?\s*{bill_no}(?=\D|$)", "", text).replace("(·", "(")


def support(c: dict, skip: str = "") -> str:
    """A condition's support count with the bill under estimate taken out of both the count and the list."""
    sup = c.get("support", "")
    if skip and skip in sup and (m := re.match(r"(\d+)/(\d+)", sup)) and m.group(1) == m.group(2):
        sup = f"{int(m.group(1)) - 1}/{int(m.group(2)) - 1}" + sup[m.end():]  # a unanimous count minus this bill
    elif skip and skip in sup and (m := re.search(r"(\d+)건", sup)):
        sup = sup[:m.start()] + f"{int(m.group(1)) - 1}건" + sup[m.end():]
    return _hide(sup, skip)


def _judgment(j: dict, skip: str = "", pitfalls: int = 2) -> list[str]:
    out = [f"■ {j['question']}"]
    for c in j["conditions"]:
        then = c["then"]
        label = then.get("nabo_label") or then.get("decision", "")
        sup = support(c, skip)
        support_txt = f" [{sup}]" if sup else ""
        out.append(f"  · {c['if']} → {label}: {then.get('how', '')}{support_txt}{_case(c.get('cases', []), skip)}")
    for p in j.get("pitfalls", [])[:pitfalls]:
        out.append(f"  ! {p}")
    return out


def committee_block(flat: str, cand_titles: list[str], skip: str = "") -> list[str]:
    # a new committee ('…위원회를 둔다') or an amended one (일부개정 of '제46조(장기요양위원회의 구성)')
    if not COMMITTEE.search(flat) and not any(re.search(r"위원회|협의회|심의회", t or "") for t in cand_titles):
        return []
    guide = {j["id"]: j for j in _load("committee")["judgments"]}
    lines = ["[위원회·협의체 가이드 — 국회예산정책처 다수 관행]"]
    for jid, trigger in COMMITTEE_TRIGGERS.items():
        if jid in guide and (trigger is None or trigger.search(flat)):
            lines += _judgment(guide[jid], skip)
    return lines


def _committee_style(committee: str) -> dict | None:
    rules = _load("duty_clauses")["committee_style"]["rules"]
    head = re.sub(r"\s+", "", committee or "")[:4]
    return next(((k, v) for k, v in rules.items() if head and head in re.sub(r"\s+", "", k)), None)


def duty_block(cand_titles: list[str], committee: str) -> list[str]:
    if not any(DUTY.search(t or "") for t in cand_titles):
        return []
    g = _load("duty_clauses")
    lines = ["[책무 조항 가이드 — 국회예산정책처 다수 관행, 금액은 기본소득형(A)만]", f"  {g.get('principle', '')}"]
    lines += [f"  {q}" for q in g["decision_order"]]
    style = _committee_style(committee)
    if style:
        name, rule = style
        how = rule.get("list", "")
        lines.append(f"  · 이 의안 소관 {name}: 표 기재={how} / {rule.get('decision', '')}"
                     + (f" (신뢰도 {rule['confidence']})" if rule.get("confidence") else ""))
    else:
        lines.append("  · 소관위원회 관행 자료 없음: 일반 선언(C)은 표에 올리지 않음")
    return lines


BENEFIT = re.compile(r"수급권|지급대상")


def benefit_block(flat: str, skip: str = "") -> list[str]:
    """Routine procedure clauses of a cash-benefit bill, counted by clause structure rather than by title."""
    benefit = bool(BENEFIT.search(flat))  # 'any_bill' rules (재원 변경) hold outside cash benefits too
    hits = [j for j in _load("benefit_procedures")["judgments"]
            if (benefit or j.get("any_bill")) and re.search(j["trigger"], flat)]
    if not hits:
        return []
    lines = ["[현금급여 법안 정형 절차 조문 가이드 — 같은 구조 조문의 국회예산정책처 관행]"]
    for j in hits:
        lines += _judgment(j, skip)
    return lines


def rule_applies(rule_id: str, operative: str) -> dict | None:
    """The guide judgment whose trigger matches this bill's operative text, for code that acts on it."""
    j = next((j for j in _load("benefit_procedures")["judgments"] if j["id"] == rule_id), None)
    return j if j and re.search(j["trigger"], re.sub(r"\s+", "", operative)) else None


def _frames(flat: str) -> list[dict]:
    return [j for j in _load("cash_frames")["judgments"] if re.search(j["trigger"], flat)]


def frames_block(operative: str, bill_no: str = "") -> str:
    """Formula frames of the cash series this bill belongs to — how NABO built the same series, not its answer."""
    hits = _frames(re.sub(r"\s+", "", operative))
    if not hits:
        return ""
    lines = ["", "=== 같은 계열 현금지원의 산식 틀(국회예산정책처 반복 관행 — 틀과 원장 검색어로만 쓰고, 이 의안 조문에 맞는지 확인) ==="]
    for j in hits:
        lines += _judgment(j, bill_no, pitfalls=5)
    return strip_bills("\n".join(lines))


def frames_triage(flat: str) -> list[str]:
    hits = _frames(flat)
    if not hits:
        return []
    return ["[현금지원 계열 — 정답지가 같은 계열을 어떻게 판정했나]"] + [
        f"  · {j['question'].split('은 어떻게')[0].split('는 어떻게')[0]} → 정답지 관행: {j['decision']}"
        f" [{', '.join(c['support'] for c in j['conditions'])}]" for j in hits]


def prompt_block(operative: str, cands: list[dict], committee: str = "", bill_no: str = "") -> str:
    flat = re.sub(r"\s+", "", operative)
    titles = [c.get("title", "") for c in cands]
    lines = (committee_block(flat, titles, bill_no) + duty_block(titles, committee) + benefit_block(flat, bill_no)
             + frames_triage(flat))
    text = "\n".join(lines) if lines else "(해당 유형 가이드 없음)"
    return strip_bills(_hide(text, bill_no) if bill_no else text)
