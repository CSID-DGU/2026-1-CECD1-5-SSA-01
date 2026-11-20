"""위원회 값(회의 횟수·수당 받는 위원 수·단가)마다 '22대는 이런 류의 위원회에서 이럴 때 무엇을 썼는지'를 붙인다.

재료는 22대 위원회 조문 전수 분석을 묶은 관행 표(data/guides/committee_practice.json): 위원회 유형 → 값을 정한 방식 →
쓴 값의 건수 → 22대가 적은 이유와 원문 인용(대표 사례). 분석관이 "이럴 때 보통 4회를 쓰는구나"를 바로 확인하게 하려는 것이다.

1) block()  — 값을 정하는 단계의 프롬프트에 관행 요약을 싣는다(값을 정할 때 참고).
2) run()    — 값이 정해진 뒤 AI가 기구마다 유형과 '어떤 방식으로 정했는지'를 보기에서 고르고, 코드가 표에서 같은 경우의
              건수·사례·다르게 한 경우를 꺼내 붙인다. 값은 바꾸지 않는다. 사례의 의안명·인용은 표에 있는 것만 쓴다.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

from backend.nabo_style import ledger, guides

PRACTICE = guides.DIR / "committee_practice.json"
LOCAL = "지방(시·도·시군구·교육청)"  # 지방에 두는 위원회는 중앙 위원회와 회의 횟수·단가 관행이 달라 따로 본다
MIN_SCOPE = 20  # 같은 유형 사례가 이보다 적으면 전체 위원회 기준으로 본다
TYPES = ["정책 심의·조정", "자문", "보상·지원 심사", "분쟁조정·심판", "인증·지정·평가 심사", "조사·진상규명", "기금·재정 운용 심의",
         "인사·징계·추천", "준비·추진(한시)", "분과·실무·전문위원회", "기타"]
BASIS = dict(
    meetings=["조문에 횟수 규정", "분기 1회 가정", "반기·연 1회 가정", "월 1회 이상 가정", "유사 위원회 실적 준용", "같은 위원회 기존 실적",
              "부처 제출", "그 밖의 가정", "정하지 않음"],
    members=["조문 정수·상한 그대로", "상한에서 당연직·공무원을 뺌", "조문의 위촉·민간위원 규정으로", "비율 가정", "유사 위원회 구성 준용",
             "같은 위원회 현재 구성", "부처 제출", "근거 없는 가정", "정하지 않음"],
    price=["예산 집행지침 참석비", "유사 위원회 실제 지급액", "같은 위원회 실제 지급액", "부처 제출", "법령에 정한 금액", "근거 없는 가정", "없음"])
TABLE = dict(meetings="meetings", members="members_share", price="price")
SLOT = dict(meetings="meetings", members="members", price="unit_won")
LABEL = dict(meetings="연간 회의 횟수", members="수당 받는 위원 수", price="1인 1회 수당 단가")
SHOWN = ("정책 심의·조정", "분과·실무·전문위원회", "분쟁조정·심판", "조사·진상규명", "보상·지원 심사", "인증·지정·평가 심사", "자문")


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


def _enum(v: list[str]) -> dict:
    return {"type": "string", "enum": list(v)}


S = {"type": "string"}
SCHEMA = _obj({"bodies": {"type": "array", "items": _obj({
    "clause_id": S, "body_id": S, "type": _enum(TYPES), "local": {"type": "boolean"}, "cap": {"type": "number"}, "meetings_basis": _enum(BASIS["meetings"]),
    "members_basis": _enum(BASIS["members"]), "price_basis": _enum(BASIS["price"]), "why": S})}})


@lru_cache(maxsize=1)
def _book() -> dict:
    return json.loads(PRACTICE.read_text(encoding="utf-8")) if PRACTICE.exists() else {}


def _scope(table: str, typ: str, local: bool = False) -> tuple[str, dict | None]:
    """지방 위원회면 지방 표, 아니면 같은 유형의 표. 사례가 적으면 전체 위원회 표."""
    t = _book().get(table) or {}
    if local and LOCAL in t and t[LOCAL]["n"] >= MIN_SCOPE:
        return LOCAL, t[LOCAL]
    if typ in t and t[typ]["n"] >= MIN_SCOPE:
        return typ, t[typ]
    return "전체", t.get("전체")


def _fmt(slot: str, value) -> str:
    if value is None:
        return ""
    return f"{value:g}회" if slot == "meetings" else f"{value:,.0f}원" if slot == "price" else f"{value:g}명"


def block() -> str:
    """값을 정하는 프롬프트에 싣는 관행 요약: 유형마다 회의 횟수를 정한 방식과 쓴 값(건수)."""
    b = _book()
    if not b:
        return ""
    out = ["", "=== 22대 국회예산정책처의 위원회 관행(전수 집계) ===",
           f"22대 위원회 조문 {b['counts']['items']}개(추계 {b['counts']['estimated']}개)에서 값을 어떻게 정했는지 센 것입니다. 조문·실제 자료·가이드북 "
           "규칙이 먼저이고, 그것으로 정해지지 않을 때 같은 류의 위원회가 쓴 방식을 따릅니다. why에 어떤 방식을 따랐는지 적으세요.",
           "[회의 횟수 — 정한 방식: 쓴 값(건수)]"]
    for typ in ("전체",) + SHOWN:
        t = (b.get("meetings") or {}).get(typ)
        if not t or t["n"] < MIN_SCOPE:
            continue
        rows = "; ".join(f"{x['basis']} {x['n']}건({', '.join(str(v['value']) + ' ' + str(v['n']) for v in x['values'][:4])})"
                         for x in t["by_basis"][:5])
        out.append(f"- {typ}({t['n']}건): {rows}")
    out.append("[수당 받는 위원 수 — 정한 방식(건수)]")
    t = (b.get("members_share") or {}).get("전체")
    if t:
        out.append("- 전체: " + "; ".join(f"{x['basis']} {x['n']}건({', '.join(str(v['value']) + ' ' + str(v['n']) for v in x['values'][:3])})"
                                         for x in t["by_basis"][:7]))
    return guides.strip_bills("\n".join(out))


PROMPT = """당신은 국회예산정책처 비용추계 분석관을 돕습니다. 아래는 새 의안의 위원회 비용을 추계하면서 정한 값(수당 받는 위원 수·연간 회의
횟수·수당 단가)과 그 근거입니다. 기구마다 **어떤 류의 위원회인지**와 **각 값을 어떤 방식으로 정했는지**를 보기에서 고르세요. 이 답으로
22대 국회예산정책처가 같은 류의 위원회에서 같은 방식으로 무슨 값을 썼는지 찾아 분석관에게 근거로 보여 줍니다. 값을 바꾸는 단계가 아닙니다.

- type: 위원회 유형. 다른 위원회 아래 둔 분과·실무·전문위원회는 `분과·실무·전문위원회`. 개인·단체의 신청을 심사해 보상·지원·인정을 정하면
  `보상·지원 심사`, 국가 정책·계획을 심의·조정하면 `정책 심의·조정`.
- local: 시·도, 시·군·구, 교육청·교육지원청처럼 지방에 두는 기구면 true, 중앙(대통령·국무총리·부처·공공기관 소속)이면 false.
- cap: 조문이 정한 위원 정수·상한(위원장 포함, "20명 이내"면 20). 조문에 수가 없거나 하위법령·조례에 맡겼으면 0.
- meetings_basis / members_basis / price_basis: 그 값의 근거(source·why)에 적힌 대로 고릅니다. 유사 위원회의 실적·구성을 빌렸으면 유사 위원회
  쪽, 이 위원회가 이미 운영 중이어서 그 실적을 썼으면 같은 위원회 쪽, 실적이 없어 연 4회를 가정했으면 `분기 1회 가정`, 예산 집행지침의
  참석비를 썼으면 `예산 집행지침 참석비`입니다. 값을 정하지 않았으면 `정하지 않음`(단가는 `없음`).
- why: 그렇게 고른 이유를 한 문장.
- bodies에는 아래 기구마다 한 줄씩, clause_id와 body_id를 그대로 적습니다.

=== 이 의안의 위원회와 정한 값 ===
{bodies}
"""


def _body_lines(design: dict, factors: list[dict]) -> str:
    by = {f["clause_id"]: f for f in factors}
    out = []
    for f in design["factors"]:
        src = by.get(f["clause_id"], {})
        out.append(f"■ {f['clause_id']} {src.get('title', '')}: {src.get('content', '')}")
        for b in f["bodies"]:
            out.append(f"  - body_id {b['body_id']} · {b['name']}")
            for key in ("members", "meetings", "price"):
                s = b[SLOT[key]]
                out.append(f"    {LABEL[key]}: {_fmt(key, s['value'])} [{s['kind']}] 근거: {s['source']} — {s['why']}")
    return "\n".join(out)


def check(ans: dict, design: dict) -> list[str]:
    want = {(f["clause_id"], b["body_id"]) for f in design["factors"] for b in f["bodies"]}
    got = [(x["clause_id"], x["body_id"]) for x in ans["bodies"]]
    return ([f"{c} {b} 기구에 대한 줄이 없음" for c, b in sorted(want - set(got))]
            + [f"{c} {b}는 위 목록에 없는 기구" for c, b in sorted(set(got) - want)])


def _share(paid, cap) -> str:
    """수당 받는 위원이 조문 상한의 얼마쯤인지 — 관행 표가 위원 수를 이 구간으로 센다."""
    if not cap:
        return "전체 수 없음"
    x = paid / cap
    return "전원" if x >= 0.999 else "2/3 이상" if x >= 0.66 else "절반~2/3" if x >= 0.5 else "절반 미만"


def evidence(slot: str, typ: str, basis: str, value, local: bool = False, cap: float = 0) -> dict | None:
    """한 값의 근거: 같은 유형에서 그 방식이 몇 건인지, 그 방식에서 이 값이 몇 건인지, 실제 사례, 다르게 한 경우."""
    scope, t = _scope(TABLE[slot], typ, local)
    if not t:
        return None
    mine = next((x for x in t["by_basis"] if x["basis"] == basis), None)
    shown = _fmt(slot, value)
    key = _share(value, cap) if slot == "members" else shown  # 위원 수는 '상한의 얼마쯤'으로 비교한다
    same_value = next((v["n"] for v in (mine or {}).get("values", []) if str(v["value"]) == key), 0)
    ex = list((mine or {}).get("examples", []))
    hit = next((v.get("example") for v in (mine or {}).get("values", []) if str(v["value"]) == key), None)
    if hit:  # 같은 값을 쓴 사례를 맨 앞에
        ex = [hit] + [e for e in ex if (e["bill_no"], e["committee"]) != (hit["bill_no"], hit["committee"])]
    others = [dict(basis=x["basis"], n=x["n"], share=x["share"], values=x["values"][:4], example=(x["examples"] or [None])[0])
              for x in t["by_basis"] if x["basis"] != basis and x["basis"] not in ("정하지 않음", "없음")][:3]
    if not mine:
        text = f"22대 {scope} 위원회 {t['n']}건 가운데 '{basis}' 방식으로 정한 사례는 없습니다."
    else:
        text = f"22대 {scope} 위원회 {t['n']}건 중 {mine['n']}건({mine['share']:.0%})이 '{basis}' 방식으로 정했습니다."
        what = shown if slot != "members" else (f"상한 {cap:g}명 중 {shown}({key})" if cap else f"조문에 정수 없이 {shown}")
        if True:
            text += (f" 그중 {what}은 {same_value}건입니다." if same_value
                     else f" 그중 {what}은 없습니다(쓴 값: " + ", ".join(f"{v['value']} {v['n']}건" for v in mine["values"][:4]) + ").")
    return dict(slot=slot, label=LABEL[slot], value=shown, basis=basis, scope=scope, scope_n=t["n"], scope_bills=t["bills"],
                basis_n=(mine or {}).get("n", 0), basis_share=(mine or {}).get("share", 0.0), same_value_n=same_value,
                values=(mine or {}).get("values", [])[:6], examples=ex[:3], others=others, text=text,
                rare=not mine or mine["share"] < 0.1 or (same_value == 0))


KIND = dict(meetings="회의 횟수", members="위원 수", price="회의 단가")
_nm = lambda s: re.sub(r"\s|\([^)]*\)|「|」", "", s or "")


def _val(r: dict) -> str:
    v = r["value"]
    if isinstance(v, dict):
        v = ", ".join(f"{k}년 {x:,.10g}" for k, x in list(v.items())[:4])
    else:
        v = f"{v:,.10g}"
    return f"{v} {r['unit']}".strip()


def _row(r: dict) -> dict:
    return dict(committee=r["committee"], name=r["name"], value=_val(r), year=r.get("reference_year"), source=r["source_kind"],
                public=r["public"], how=r.get("how", ""), quote=r.get("quote", ""), bill_no=r["source_bill"], reply_date=r["published_at"])


def actuals(name: str, typ: str, local: bool, slot: str, cutoff: str, bill_no: str) -> tuple[list[dict], list[dict]]:
    """찾는 순서의 앞 두 단계: ① 같은 위원회의 실제 실적·구성(이름이 같은 22대 값) ② 같은 유형·같은 층(중앙/지방)의 다른 위원회가
    실제로 쓴 실적값. 둘 다 원장의 '22대 추계 값'에서 가져온다. 유형별 관행(몇 건 중 몇 건)은 evidence()가 맡는다."""
    rows = [r for r in ledger.value_rows() if r["area"] == "committee" and r["kind"] == KIND[slot] and r["reuse"] != "이 의안 한정"
            and r["source_bill"] != bill_no and r["published_at"] <= cutoff]
    rows.sort(key=lambda r: r["published_at"], reverse=True)
    me = _nm(name)
    same = [r for r in rows if me and len(me) >= 4 and (_nm(r["committee"]) == me or me in _nm(r["name"]))]
    is_local = lambda r: any(k in r["level"] for k in ("시·도", "시·군·구"))
    sim, seen = [], set()
    for r in rows:
        if r in same or r["committee_type"] != typ or is_local(r) != local or r["source_kind"] in ("선례·가정", "법령·고시"):
            continue
        if _nm(r["committee"]) not in seen:
            seen.add(_nm(r["committee"]))
            sim.append(r)
    return [_row(r) for r in same[:3]], [_row(r) for r in sim[:4]]


def attach(design: dict, ans: dict, cutoff: str = "9999", bill_no: str = "") -> list[dict]:
    lab = {(x["clause_id"], x["body_id"]): x for x in ans["bodies"]}
    out = []
    for f in design["factors"]:
        for b in f["bodies"]:
            x = lab.get((f["clause_id"], b["body_id"]))
            if not x:
                continue
            ev = []
            for k in ("meetings", "members", "price"):
                s = b[SLOT[k]]
                e = evidence(k, x["type"], x[f"{k}_basis"], s["value"], x.get("local", False), x.get("cap") or 0)
                if e:  # 조문·지침·실제 자료가 아닌 가정값은 분석관이 확인할 곳으로 표시한다
                    same, sim = actuals(b["name"], x["type"], x.get("local", False), k, cutoff, bill_no)
                    ev.append(dict(e, kind=s["kind"], source=s["source"], assumed=s["kind"] in ("선례", "기본값"), actual=same, similar=sim))
            out.append(dict(clause_id=f["clause_id"], body_id=b["body_id"], name=b["name"], type=x["type"], local=x.get("local", False), why=x["why"],
                            evidence=ev))
    return out


def run(gpt, design: dict, factors: list[dict], log, cutoff: str = "9999", bill_no: str = "") -> list[dict]:
    """정해진 값마다 22대 관행 근거를 붙인다. 표가 없으면 빈 목록."""
    if not _book() or not design.get("factors"):
        return []
    log("practice", "running", "위원회 값마다 22대가 같은 류의 위원회에서 쓴 방식과 사례를 찾는 중", None)
    prompt = PROMPT.format(bodies=_body_lines(design, factors))
    ans, _ = gpt("committee_practice", prompt, SCHEMA)
    if bad := check(ans, design):
        ans, _ = gpt("committee_practice", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + "\n".join(bad), SCHEMA)
    out = attach(design, ans, cutoff, bill_no)
    rare = sum(e["rare"] for r in out for e in r["evidence"])
    assumed = sum(e["assumed"] for r in out for e in r["evidence"])
    log("practice", "done", f"기구 {len(out)}개 · 값 {sum(len(r['evidence']) for r in out)}개에 22대 사례 근거를 붙임"
        + (f" · 가정값 {assumed}개(확인 필요)" if assumed else "") + (f" · 22대에서 드문 값 {rare}개(다시 볼 곳)" if rare else ""),
        dict(committee_practice=out))
    return out
