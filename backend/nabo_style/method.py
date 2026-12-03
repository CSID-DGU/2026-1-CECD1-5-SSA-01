"""방법 결정: 요인마다 최종 판정을, 기구·항목마다 추계 방법을 한 번에 정한다.

전에는 3호 여부(판정 단계)·수당(위원회 계산기)·인건비와 사무국(총액형)을 단계마다 따로 정해서, 한 기구를 총액으로
준용하면서 상임위원 인건비와 수당을 또 쌓거나(b41 시민참여기본법 23억 과대), 조직이 붙은 기구를 글자 패턴('사무처')으로
갈랐다. 여기서 AI가 사실 확인 표와 가이드북 절을 보고 기구마다 방법 하나를 고르면, 코드는 그 표대로 계산기에 나눠 보낸다.

- 판정: 추계 / 추계(부처 자료) / 1호 / 3호 / 재정영향없음.
  '추계(부처 자료)'는 추계 대상이 분명하지만 핵심 값이 부처만 아는 자료인 경우 — 3호가 아니라 자료 요청으로 남는다
  (b41: 원격영상회의 구축비·분쟁조정위원회 사무국 증원을 3호·제외로 버려 회답 유형까지 틀림).
- 자료 요청(ask): 부처가 가진 값을 받으면 계산되는 요인은 '추계(부처 자료)'(화면에는 추계 보류)로 두고 받을 자료와
  그 값이 오면 쓸 산식을 적는다(블라인드 20건: 정답이 부처 자료·결산·예산안으로 추계한 4건을 3호·재정영향없음으로 닫음,
  정답이 '부처도 해당자 수를 파악할 수 없어 3호'인 건은 그 값을 가정으로 채워 11.5조원을 냄).
  3호는 자료가 와도 계산할 수 없는 경우(앞으로 정할 재량·정책 결정, 선언적 등)라 요청을 붙이지 않는다 — '3호인데 받으면
  계산된다'는 서로 모순이다(2026-12-02, 그 전에는 3호에도 요청을 붙였다).
- 갈리는 사안: 3호·1호로 둔 요인도 '추계한다면'의 기구·방법을 alt=true로 적으면 따로 계산해 참고 금액으로 보여 준다
  (합계에는 넣지 않음). 실무자가 두 판단을 금액과 함께 보고 고른다.
"""
from __future__ import annotations

from backend.nabo_style.triage import FISCAL, REASONS, THREE

S, B = {"type": "string"}, {"type": "boolean"}
DECISIONS = ["추계", "추계(부처 자료)", "1호", "3호", "재정영향없음"]
METHODS = ["수당 산식", "같은·전신 기구 결산 준용", "유사 기구 예산·결산 준용", "인건비(정원×보수)", "용역 단가 준용",
           "시스템 단가 준용", "현행 사업 실적 기반", "부처 제출 자료", "현금지원 산식", "기타 총액", "세수 효과(감면·세율 변화)"]
ALLOWANCE = "수당 산식"
TAX = "세수 효과(감면·세율 변화)"
CASH = "현금지원 산식"
PAYERS = ["국가", "지방", "국가·지방 분담"]


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


SCHEMA = _obj({"factors": {"type": "array", "items": _obj({
    "clause_id": S, "decision": {"type": "string", "enum": DECISIONS},
    "reason_type": {"type": "string", "enum": REASONS}, "reason": S, "why": S, "gist": S,
    "ask": _obj({"ministry": S, "items": {"type": "array", "items": S}, "formula": S}),
    "bodies": {"type": "array", "items": _obj({
        "id": S, "name": S, "method": {"type": "string", "enum": METHODS},
        "payer": {"type": "string", "enum": PAYERS}, "includes": S, "alt": B, "why": S})},
})}})

PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 1차 판정, 사실 확인 표, 가이드북 절을 보고 요인마다 최종 판정을 내리고,
추계할 기구·항목마다 추계 방법을 하나씩 정합니다. 숫자는 다음 단계에서 채웁니다.

판정(decision)
- 추계: 대상·단가·기간을 공개 자료(본문, 공식 통계, 선례, 원장, 확인한 사실)로 정할 수 있음.
- 추계(부처 자료): 추계 대상이 분명하고(설치·구축·증원·의무 사업), 국회예산정책처라면 소관 부처의 운영계획·구축비·정원 자료를
  받아 추계했을 요인. 핵심 값이 부처 자료라는 이유로 3호로 버리지 않습니다 — 자료 요청으로 남깁니다.
- 3호: 부처도 규모를 정할 수 없는 경우(재량·수요 불확실, 핵심을 하위법령에 맡기고 준용할 사례도 없음, 선언적).
  reason_type은 재량규정·수요불확실 / 선언적·권고적 / 하위법령위임 / 유사사례·자료없음 중 하나.
- 1호: 소액이 명백하나 정밀 추계가 어려운 경우(드묾, reason_type=소액). 재정영향없음: 기존 인력·예산으로 수행, 이미 시행 중 등.
- 1차 판정을 바꾸면 why에 무엇 때문에 바꿨는지(사실 확인 표 번호 F1 등, 가이드북 절 이름) 적습니다. 그대로여도 why에 근거.
- gist: 화면에 보여 줄 판정 이유의 핵심 한 줄. 쉬운 말로 25자 안팎, 조문 번호·의안번호·가이드북 이름 없이
  (예: '지급 대상·금액이 법에 정해져 있음', '지자체마다 발행 방식이 달라 비용을 못 정함', '기존 인력으로 수행').
- 가이드북 절이 사례로 조건을 나눠 두었으면 그 조건으로 판정합니다(다수결 아님). 사실 확인 표에서 준용할 사례·전신 기구·
  조례가 확인되면 '준용할 사례가 없어 3호'라고 하지 않습니다.
- {agency_note}

자료 요청(ask) — 지금은 부처에 묻기 전입니다. 받으면 계산되는 요인과 받아도 계산할 수 없는 요인을 가릅니다.
- 부처가 지금 가진 값(현원·대상자 수·사업 실적·결산·예산·운영 개소 등 이미 있거나 행정자료로 만들 수 있는 값)만 받으면 산식이
  풀리는 요인은 3호가 아니라 '추계(부처 자료)'(화면에는 추계 보류)로 두고 ask를 채웁니다:
  ministry=소관 부처, items=받을 값(무엇의 몇 년 값인지 구체적으로), formula=그 값이 오면 쓸 산식 한 줄
  (예: '조사 대상 기관 수 × 유사 조사의 기관당 단가', '해당 아동 수 × 월 지급액 × 12'). 추계(부처 자료)는 ask가 반드시 있어야 합니다.
- 3호는 자료가 와도 계산할 수 없는 경우입니다 — 정부·지자체가 앞으로 정할 일이라 부처도 지금 값을 모름(재량 사업의 규모·지정 개수·
  지원액, 세율을 실제로 얼마나 조정할지, 하위법령으로 정할 대상·단가), 법이 무엇을 할지조차 정하지 않음(선언적), 발생이 우연에 달림
  (재난·사고). 3호에는 ask를 붙이지 않습니다('3호인데 자료를 받으면 계산된다'는 모순). '추계한다면 이런 산식'은 bodies의 alt로 적습니다.
- 모르는 값을 '전원 해당'·'최대치' 같은 가정으로 채워 추계하지 않습니다. 부처에 있는 값이면 추계(부처 자료)로 요청합니다.
- ask를 비우는 경우(ministry="", items=[], formula=""): 공개 자료로 값을 정할 수 있는 추계 요인, 3호, 재정영향없음, 1호.
- 지자체마다 집행 방식·계약·규모가 달라 전국 단위로 가정할 근거가 없는 부수 집행비용(상품권 발행·운영 수수료, 운영대행,
  지급 사무 보조인력, 지자체별 홍보·시스템 비용 등)도 3호로 둡니다. 국회예산정책처는 이런 비용을 부처에 묻지 않고
  '지자체별 규모를 예측하기 어려워 추계에서 제외'로 적고 본 사업(지원금 원금 등)만 추계합니다. 법안이 수수료율·단가·지원율을
  숫자로 정했거나 전국 공통 단가 근거가 있을 때만 예외입니다.

기구·항목(bodies) — 추계·추계(부처 자료) 요인은 1개 이상
- 한 기구(위원회, 그 실무·분과위원회, 사무국, 상임위원, 센터, 시스템, 계획·조사 용역 등)마다 한 줄, 방법은 하나:
  수당 산식(민간위원 수 × 회의 횟수 × 단가 — 회의만 하는 기구) / 같은·전신 기구 결산 준용 / 유사 기구 예산·결산 준용 /
  인건비(정원×보수) / 용역 단가 준용 / 시스템 단가 준용 / 현행 사업 실적 기반 / 부처 제출 자료 / 현금지원 산식 / 기타 총액 /
  세수 효과(감면·세율 변화).
- 재정수입 감소 요인(조세 감면·공제의 신설·기한 연장·공제율·한도·대상 확대, 세율 인하, 비과세 확대)은 방법을 '세수 효과(감면·세율 변화)'로
  둡니다. 감면 항목·세목(법인세·소득세·취득세 등)마다 한 줄. payer: 국세는 국가, 지방세는 지방. includes에 기준이 될 감면 실적
  (예: 조세지출예산서상 그 조문의 감면액)과 바뀌는 것(연장 기간·공제율 차이)을 적습니다. 지출 요인에는 이 방법을 쓰지 않습니다.
- 수당 산식은 여러 위원이 모여 회의하는 기구에만 씁니다. 조정인·중재인·심사인·국선대리인·전문위원처럼 한 사람이 사건을
  한 건씩 맡아 처리하고 건마다 수당·사례금을 받는 제도는 비용이 회의 수가 아니라 처리 건수에 비례하므로 '기타 총액'으로 잡고
  includes에 '연간 처리 건수 × 건당 수당(조정수당·회의참석수당·사례금 등 수당 종류마다 한 항목)'이라고 적습니다. 건수가 부처
  자료뿐이면 '추계(부처 자료)'로 두되 방법은 그대로 '기타 총액'입니다(1명 × 분기 1회 같은 회의 기본값으로 대신하지 않음).
- 한 기구를 총액(결산·예산 준용)으로 잡으면 그 기구의 수당·인건비·운영비는 그 총액에 들어 있으므로 따로 줄을 만들지 않습니다
  (includes에 무엇이 들어 있는지). 수당 산식으로 잡은 위원회에 사무국·상임위원이 따로 있으면 그것은 별도 줄입니다.
- 실무·분과위원회 등 하위기구도 추계하면 별도 줄. 가이드북 절이 빼라고 하면 넣지 않습니다.
- payer: 국가 / 지방(시·도지사·시장·군수 소속, 조례로 두는 기구) / 국가·지방 분담.
- id는 B1, B2 … 의안 전체에서 겹치지 않게.
- alt: 3호·1호로 둔 요인이라도 가이드북 절이나 사례가 반대쪽(추계)으로도 갈렸으면 '추계한다면'의 기구·방법을 alt=true로 적습니다
  (참고 금액으로만 계산, 합계에 넣지 않음). 추계 요인의 기구는 alt=false.

요인은 아래 1차 판정의 재정수반요인을 빠짐없이, clause_id 그대로 적습니다.

=== 재정수반요인(1차 판정) ===
{factors}

=== 사실 확인 표 ===
{facts}

=== 가이드북: 목차에서 고른 절 ===
{guide}

의안번호: {bill_no} / 발의일: {cutoff}
=== 의안 원문 ===
{text}
"""


def check(ans: dict, factors: list[dict]) -> list[str]:
    want = {f["clause_id"] for f in factors if f["effect"] in FISCAL}
    got = [f["clause_id"] for f in ans["factors"]]
    out = [f"{c}: 1차 판정의 재정수반요인인데 빠짐" for c in sorted(want - set(got))]
    out += [f"{c}: 1차 판정에 없는 요인" for c in sorted(set(got) - want)]
    out += [f"{c}: 같은 요인이 두 번" for c in sorted({c for c in got if got.count(c) > 1})]
    ids: list[str] = []
    for f in ans["factors"]:
        c, d = f["clause_id"], f["decision"]
        ids += [b["id"] for b in f["bodies"]]
        main = [b for b in f["bodies"] if not b["alt"]]
        if d.startswith("추계"):
            if not main:
                out.append(f"{c}: {d}인데 기구·항목이 없음")
            if any(b["alt"] for b in f["bodies"]):
                out.append(f"{c}: 추계 요인의 기구는 alt=false — 참고 대안은 3호·1호 요인에만")
        else:
            if main:
                out.append(f"{c}: {d} 요인의 기구는 모두 alt=true(추계한다면의 참고)여야 함")
            if d == "3호" and f["reason_type"] not in THREE:
                out.append(f"{c}: 3호인데 사유 유형이 '{f['reason_type']}'")
            if d == "1호" and f["reason_type"] != "소액":
                out.append(f"{c}: 1호는 사유 유형이 소액")
            if d in ("1호", "3호") and len(f["reason"].strip()) < 10:
                out.append(f"{c}: {d} 사유가 구체적이지 않음")
        if len(f["why"].strip()) < 6:
            out.append(f"{c}: why(판정 근거)가 비어 있음")
        ask = f.get("ask") or {}
        items = [x for x in ask.get("items") or [] if x.strip()]
        if d == "추계(부처 자료)" and not items:
            out.append(f"{c}: 추계(부처 자료)인데 ask.items(받을 자료)가 비어 있음")
        if items and d == "3호":
            out.append(f"{c}: 3호에는 ask를 붙이지 않음 — 부처 자료를 받으면 계산되는 요인이면 '추계(부처 자료)'(추계 보류)로, "
                       "자료가 와도 계산할 수 없으면(앞으로 정할 재량·정책 결정 등) 3호로 두고 ask를 비우세요")
        elif items and d != "추계(부처 자료)":
            out.append(f"{c}: ask는 추계(부처 자료) 요인에만 — {d}이면 비우세요")
        if items and not (ask.get("ministry") or "").strip():
            out.append(f"{c}: ask.ministry(소관 부처)가 비어 있음")
        if items and len((ask.get("formula") or "").strip()) < 4:
            out.append(f"{c}: ask.formula(자료가 오면 쓸 산식)가 비어 있음")
        effect = next((x["effect"] for x in factors if x["clause_id"] == c), "")
        for b in f["bodies"]:
            if b["method"] == TAX and effect != "수입감소":
                out.append(f"{c}: 세수 효과 방법은 재정수입 감소 요인에만(이 요인은 {effect or '효과 미상'})")
            elif effect == "수입감소" and d.startswith("추계") and not b["alt"] and b["method"] != TAX:
                out.append(f"{c}: 재정수입 감소 요인의 기구 {b['id']}는 방법을 '{TAX}'로")
        names = [b["name"] for b in f["bodies"]]
        out += [f"{c}: 기구 '{n}'가 두 줄 — 한 기구에 방법 하나" for n in sorted({n for n in names if names.count(n) > 1})]
    out += [f"기구 id {i}가 겹침" for i in sorted({i for i in ids if ids.count(i) > 1})]
    return out


def apply(t: dict, ans: dict) -> None:
    """최종 판정을 1차 판정 위에 덮는다(회답 유형은 이것으로 다시 정한다). 1차 판정은 first_decision에 남긴다."""
    by = {f["clause_id"]: f for f in ans["factors"]}
    for f in t["factors"]:
        m = by.get(f["clause_id"])
        if not m or f["effect"] not in FISCAL:
            continue
        f["first_decision"] = f["decision"]
        d = m["decision"]
        f["decision"] = "추계" if d.startswith("추계") else d
        # 부처 자료 여부는 최종 판정이 정한다(1차 판정의 표시는 3호 요인에도 붙어 있어 물려받지 않음)
        f["agency_data"] = d == "추계(부처 자료)" or any(b["method"] == "부처 제출 자료" and not b["alt"] for b in m["bodies"])
        f["reason_type"] = "해당없음" if d.startswith("추계") else m["reason_type"]
        if not d.startswith("추계"):
            f["reason"] = m["reason"]
        f["method_why"] = m["why"]
        f["bodies"] = m["bodies"]
        ask = m.get("ask") or {}
        items = [x for x in ask.get("items") or [] if x.strip()]
        # 받으면 계산되는 요인은 추계 보류(추계(부처 자료))이고 핵심 값이 끝내 안 오면 3호가 된다.
        # 3호는 자료가 와도 계산할 수 없다는 판정이라 요청을 붙이지 않는다(2026-12-02)
        f["ask"] = dict(ministry=ask.get("ministry", "").strip(), items=items, formula=ask.get("formula", "").strip(),
                        if_none="3호") if items and d != "3호" else None
        if d == "재정영향없음":
            f["effect"] = "재정영향없음"


def bodies(ans: dict, *, alt: bool) -> list[dict]:
    out = []
    for f in ans["factors"]:
        if alt == (not f["decision"].startswith("추계")):
            out += [dict(b, clause_id=f["clause_id"]) for b in f["bodies"] if b["alt"] == alt]
    return out


def table_block(rows: list[dict]) -> str:
    return "\n".join(f"- [{b['id']}] {b['clause_id']} {b['name']}: {b['method']} · {b['payer']}"
                     + (f" · 포함: {b['includes']}" if b.get("includes") else "")
                     + (" · (3호·1호 요인의 '추계한다면' 참고 — 합계 제외)" if b["alt"] else "")
                     + f" — {b['why'][:140]}" for b in rows)


def run(gpt, t: dict, facts_text: str, guide: str, bill_no: str, cutoff: str, text: str,
        pdf: bytes | None = None) -> tuple[dict | None, list[str], list]:
    from backend.nabo_style.inquiry import factors_block
    fiscal = [f for f in t["factors"] if f["effect"] in FISCAL]
    if not fiscal:
        return None, [], []
    from backend.nabo_style.guidebook import AGENCY_NOTE
    prompt = PROMPT.format(factors=factors_block(fiscal), facts=facts_text, guide=guide or "(없음)",
                           bill_no=bill_no, cutoff=cutoff, text=text, agency_note=AGENCY_NOTE)
    from backend.nabo_style.current_law import amended_block
    prompt += amended_block(t.get("current_law"))  # 대비표에 줄표로 줄어든 현행 정수·상한·기간을 방법 결정에서도 보게
    ans, info = gpt("method_design", prompt, SCHEMA, pdf=pdf)
    usage = [info.get("usage")]
    problems = check(ans, t["factors"])
    if problems:
        ans, info = gpt("method_design", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + "\n".join(problems),
                        SCHEMA, pdf=pdf)
        usage.append(info.get("usage"))
        problems = check(ans, t["factors"])
    return (None if problems else ans), problems, usage
