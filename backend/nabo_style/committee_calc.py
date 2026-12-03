"""위원회·협의체 비용 계산: AI가 기구별 칸(인원·횟수·단가)을 근거와 함께 채우고, 코드가 검증·계산한다.

산식은 국회예산정책처 방법론 그대로다: Σ 기구(지급인원 × 연간 회의 횟수 × 1회 단가), 5년 고정.
칸은 근거 종류(kind)로 나눈다.
- 본문·지침: 의안 본문이나 예산 지침에 적힌 값 — 정답이 있는 칸, 본문은 인용을 원문과 대조한다.
- 실제자료: 비슷한 기존 위원회의 실제 구성·실적 — 이전 추계서의 가정값보다 우선한다.
- 선례·기본값: 근거가 약한 가정 — 값 하나와 범위(min~max)를 함께 내고, 추계 결과에도 하한·상한 시나리오로 남긴다.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from functools import lru_cache

from backend.nabo_style import analog_committees, guides

KINDS = ["본문", "지침", "실제자료", "선례", "기본값"]
WEAK = {"선례", "기본값"}


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


S, I, N = {"type": "string"}, {"type": "integer"}, {"type": "number"}
SLOT = _obj({"value": N, "min": N, "max": N, "kind": {"type": "string", "enum": KINDS}, "source": S, "quote": S, "why": S})
SCHEMA = _obj({"factors": {"type": "array", "items": _obj({
    "clause_id": S,
    "years": {"type": "array", "items": I}, "years_why": S,
    "bodies": {"type": "array", "items": _obj({"body_id": S, "name": S, "units": SLOT, "members": SLOT, "meetings": SLOT, "unit_won": SLOT,
                                               "unpaid": {"type": "array", "items": _obj({"who": S, "why": S})},
                                               "event_meetings": {"type": "array", "items": _obj({"year": I, "meetings": N})}})},
    "premises": {"type": "array", "items": S},
})}})

PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 아래 위원회·협의체 재정수반요인의 비용을 추계하기 위해
기구별(본위원회, 실무·분과·소위원회 등) 지급인원·연간 회의 횟수·1회 단가를 근거와 함께 채우세요. 계산은 코드가 합니다.

산식(국회예산정책처 방법론): 기구별 (설치 단위 수 × 지급인원 × 연간 회의 횟수 × 1회 단가)의 합, 추계기간 5년 동안 고정.
- units: 같은 기구를 몇 곳에 두는지(중앙 기구 하나면 1, 시·도마다 17, 시·군·구마다 226 등 — 기준연도 행정구역 수와 출처는 source).
  members·meetings·unit_won은 **한 곳** 기준입니다. 지역 수를 members에 곱해 넣지 않습니다(코드가 units를 곱함).
- 사건이 있을 때만 여는 기구(추천위원회 등)는 event_meetings에 사건 연도별 회의 수를 적습니다(예: [{{"year": 2027, "meetings": 1}},
  {{"year": 2028, "meetings": 1}}]). 그러면 코드가 그 연도에만 계상하고 meetings 칸은 사건 1건당 회의 수로 씁니다. 매년 여는 기구는 [].
- 수당만 계산합니다(운영경비·여비는 근거가 있을 때만 premises에 적고 계산에는 넣지 않음).
- 기존 위원회를 늘리는 경우 지급인원은 늘어나는 민간위원 수(새 인원 − 현행 수당 수령 인원)입니다.
- unpaid: 그 기구에서 수당을 받지 않는 위원(위원장·당연직 공무원·관계 장관 가정·단체장)을 한 명씩 적으세요. 없거나 세지 않으면 [].

칸을 채우는 우선순위(위가 이기면 아래는 범위에만 씁니다):
  ① 본문에 숫자 그대로 적힌 값(정원, 당연직, 민간위원 수) ② 같은 주제의 이전 국회예산정책처 추계서의 방법(아래 목록)
  ③ 비슷한 기존 위원회의 실제 구성 ④ 가이드 기본값.
- '민간위원이 과반/3분의2 이상' 같은 비율 규정은 값이 아니라 하한입니다. min에만 쓰고, value는 ②~④로 정합니다.
- '둘 수 있다'인 하위기구(전문·분과위원회)도 같은 주제의 이전 추계서가 추계했으면 같은 개수·인원으로 추계합니다.

칸마다 근거 종류(kind)를 고르고 value·min·max를 씁니다.
- 본문: 의안 본문에 적힌 값(정원, 당연직, 민간위원 수 등). quote에 본문 문장을 글자 그대로(띄어쓰기만 허용). 본문 값이 있으면 반드시 본문을 씁니다.
- 지침: 예산 편성·집행 지침 단가(아래 목록에서 발의일 시점에 공개된 판). source에 지침명·연도.
- 실제자료: 비슷한 기존 위원회의 실제 구성·회의 실적·지급액(아래 목록, 시행령, 운영 현황). source에 위원회명과 출처.
- 선례: 구조가 같은 이전 국회예산정책처 추계서가 쓴 값(실제 데이터가 아닌 가정). source에 의안번호.
- 기본값: 가이드 기본값(정원 50%, 연 4회 등).
- 본문·지침 칸은 min=value=max. 실제자료·선례·기본값 칸은 그럴듯한 범위를 min~max로(예: 민간위원 수의 하한은 비슷한 위원회의 실제 비율,
  상한은 '정원 − 위원장 − 본문 당연직'). 이전 추계서의 가정값보다 실제자료를 우선합니다.
- 지급인원: 민간·위촉·비상임 위원만. 직위로 지정된 공무원·단체장은 제외, 노조·단체·협의체가 추천한 사람은 포함.
- years: 실제 운영 가능한 첫 회계연도부터 연속 5개 연도. 한시 위원회(유효기간·존속기한·활동기간이 정해진 경우)면 그 기간의 연도만(5년보다 짧게).
  years_why에 부칙 시행일과 아래 연도 규칙을 적용한 이유, 5년보다 짧으면 그 기한을 정한 조문.
- premises: 추계서 '비용추계의 전제'에 실을 문장(국회예산정책처 문체, 범위 가정 포함, 의안번호·통계 메모 없이).

=== 위원회 가이드 (산식·칸 순서·지급 대상) ===
{guide}

=== 1회 단가 관행 (이 의안 소관 위원회) ===
{unit}

=== 추계기간 시작연도 규칙 ===
{years_rule}
회답일을 모르면 발의일 + 1개월({reply})로 가정합니다.

=== 공개된 단가·실적 (발의일 {cutoff} 이전 공개분만) ===
{values}

=== 같은 주제의 이전 국회예산정책처 추계서의 위원회 전제 (발의일 이전 회답) ===
{twins}
- 같은 주제의 이전 추계서가 있으면 그 전제(인원 산정 방법·횟수·단가)를 그대로 따릅니다(kind=선례 — 국회예산정책처는
  같은 주제의 법안을 같은 방법으로 추계하는 것이 관행).
  본문 정원이 이전 법안과 다르면 같은 방법을 이번 본문 정원에 적용합니다. 없을 때만 아래 실제 구성·기본값을 씁니다.
  단, 단가는 이전 추계서 뒤에 새 지침이 인용되기 시작했으면 위 '1회 단가 관행'의 이번 회답 시기 값으로 갱신합니다
  (같은 위원회를 옛 지침 25만원 → 새 집행지침 30만원으로 바꾼 짝 1건, 약한 근거 — 인원·횟수는 그대로 둠).

=== 비슷한 기존 위원회의 실제 구성 (발의일 시점 법령·국회예산정책처 인용) ===
{analogs}
- 본문에 민간 수가 없으면 이 실제 구성을 '실제자료'로 우선 씁니다(이전 추계서의 가정값보다 우선).

=== 당연직 수를 정할 지자체 현황 (기준단가표, 발의일 시점) ===
{local}

=== 추계할 위원회 요인 (1·2단계 결과) ===
{factors}

의안번호: {bill_no} / 발의일: {cutoff}
(첨부한 의안 PDF를 직접 읽으세요.)"""


def _slot_guide() -> str:
    g = guides._load("committee")
    j = {x["id"]: x for x in g["judgments"]}
    lines = []
    # 사건형(추천위원회 등)은 사건 연도에만 계상하므로 회의 횟수·연도를 정하는 이 단계에도 싣는다
    for jid in ("existing_committee", "who_is_paid", "sub_bodies", "adhoc_event_committees"):
        if jid in j:
            lines += guides._judgment(j[jid])
    lines.append(f"■ 산식: {g['formula'].get('expression', '')}")
    for s in g["slots"]:
        lines.append(f"■ 칸 {s['slot']}({s.get('meaning', '')})")
        lines += [f"  {i + 1}) {o['source']}" for i, o in enumerate(s.get("order", []))]
        d = s.get("default")
        if d:
            lines.append(f"  기본: {json.dumps(d, ensure_ascii=False)[:500]}")
            if d.get("casewise_monthly"):  # 500자 자르기에 묻히지 않게 따로
                lines.append(f"  기본 예외: {d['casewise_monthly']}")
        lines += [f"  ! {p}" for p in s.get("pitfalls", [])]
    return guides.strip_bills("\n".join(lines))


def _won(v) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else json.dumps(v, ensure_ascii=False)[:80]


def _values(cutoff: str, bill_no: str = "", queries: list[str] | tuple = (), operative: str = "") -> str:
    """기준정보 원장에서 발의일 이전 공개분만: 지침 참석비·위원회 실적 행과, 위원회 요인으로 검색한 추계서 적용 단가."""
    from backend.nabo_style import ledger, ledger_search
    rows = [r for r in ledger.committee_rows() if r["published_at"] < cutoff and r.get("source_bill") != bill_no]
    guide = [r for r in rows if r["kind"] == "guideline"]
    out = [f"- [지침] {r['reference_year']}년도 {r['document']}: 기본 {r['value'].get('기본')}원, "
           f"2시간 이상 +{r['value'].get('2시간 이상 추가')}원, 안건검토비 {r.get('agenda_review', '')} (최초 인용 {r['published_at']})"
           for r in guide]
    top = max(guide, key=lambda r: (r["reference_year"], r["value"].get("기본") or 0), default=None)
    if top and (top["value"].get("기본") or 0) >= 200000:
        # only the 20+10 regime has one dominant value; under 15+5 the 20·25·30만원 split stays with unit_cost_style
        base, extra = top["value"].get("기본") or 0, top["value"].get("2시간 이상 추가") or 0
        out.append(f"- [기본 단가] 같은 위원회 실제 지급액이 없으면 {top['reference_year']}년도 지침 참석비 {base} + 2시간 이상 "
                   f"{extra} = {base + extra}원 (발의일 전 인용된 최신 지침)")
    out += [f"- [실적] {r['scope']}({r.get('institution', '')}) {r['kind']}={r['value']} {r['unit']}, {r.get('years_covered', '')} — "
            f"출처 {r['source_bill']}({r['published_at']}) “{r.get('quote', '')[:80]}”" for r in rows if r["kind"] != "guideline"]
    # 지난 추계서가 같은·비슷한 위원회에 실제 적용한 1회 단가(원장 '단가(추계서)' 행) — 후보만 보이고 고르는 건 AI
    seen, found = set(), []
    for q in [f"{t} 회의참석수당" for t in queries] + ["위원회 회의참석수당"]:
        for r in ledger_search.search(q, cutoff, limit=8, exclude_bill=bill_no or None)[0]:
            if r["category"] == "단가(추계서)" and "원" in (r.get("unit") or "") and r["id"] not in seen and len(found) < 12:
                seen.add(r["id"])
                found.append(r)
    if found:
        out.append("(원장 검색: 지난 추계서가 같은·비슷한 위원회에 적용한 단가 — 선례 근거, source에 의안번호)")
        out += [f"- [추계서 단가] {r['name']}: {_won(r['value'])}{r['unit']} — 적용 {r.get('scope') or '-'}, "
                f"{r.get('source_bill', '')}({r['published_at']}) “{(r.get('quote') or '')[:60]}”" for r in found]
    same = _ministry_actuals(cutoff, bill_no, operative)
    if same:
        out.append("(같은 소관 부처가 이미 운영하는 위원회의 실제 회의 횟수·구성·지급 단가 — 국회예산정책처가 새 위원회를 이 중 하나의 "
                   "운영 실적으로 통째로 준용하는 경우가 많음. 기능·소속이 비슷한 것이 있으면 기본값보다 우선 검토)")
        out += same
    return "\n".join(out) or "(없음)"


MINISTRY = re.compile(r"(?<![가-힣])([가-힣]{1,10}(?:부|처|청))(?:장관|장)")
ACTUAL = ("기존 사업 실적", "예산서·결산서", "부처 제출")


def _ministry_actuals(cutoff: str, bill_no: str, operative: str, k: int = 8) -> list[str]:
    """의안 본문에 가장 많이 나오는 부처(소관 부처 후보 2곳)가 이미 운영하는 중앙 위원회의 실제 값(발의일 전 공개분)."""
    from collections import Counter
    from backend.nabo_style import ledger
    top = [m for m, _ in Counter(MINISTRY.findall(operative or "")).most_common(2)]
    if not top:
        return []
    nm = lambda s: re.sub(r"\s|\([^)]*\)|「|」|\)", "", s or "")
    rows = [r for r in ledger.value_rows() if r.get("area") == "committee" and r.get("publisher") in top
            and r["published_at"] < cutoff and r.get("source_bill") != bill_no and r.get("source_kind") in ACTUAL
            and r.get("reuse") == "비슷한 기구·제도의 참고값" and not any(x in (r.get("level") or "") for x in ("시·도", "시·군·구"))]
    rows.sort(key=lambda r: r["published_at"], reverse=True)
    by, order = {}, []
    for r in rows:
        key = nm(r["committee"])
        if key not in by:
            if len(order) >= k:
                continue
            by[key] = {}
            order.append(key)
        by[key].setdefault(r["kind"], r)  # 위원회·값 종류마다 가장 최근 것 하나
    out = []
    for key in order:
        for r in by[key].values():
            out.append(f"- [같은 부처 위원회 실적] {r['committee']}({r.get('level', '')}, {r['publisher']}) {r['kind']}: {_won(r['value'])} {r['unit']} — "
                       f"{r['source_kind']}, 출처 {r['source_bill']}({r['published_at']}) “{(r.get('quote') or '')[:70]}”")
    return out


def _local(cutoff: str) -> str:
    from backend.nabo_style import ledger
    out = []
    for ind in sorted({r["indicator"] for r in ledger.all_rows() if r.get("category") == "지자체"}):
        try:
            r = ledger.lookup(ind, cutoff)
        except LookupError:
            continue
        out.append(f"- {r['name']}: {r['value']}{r['unit']} ({r.get('locator', '')}) — {r['publisher']}, {r['as_of']} 기준")
    return "\n".join(out) or "(없음)"


@lru_cache(maxsize=1)
def _estimate_texts() -> dict[str, str]:
    from backend.erce_web.config import GENERATED_DIR
    out = {}
    for name in ("estimate_texts.jsonl", "estimate_texts_extra.jsonl"):
        path = GENERATED_DIR / "nabo_style" / name
        if path.exists():
            for line in path.open(encoding="utf-8"):
                r = json.loads(line)
                out.setdefault(r["bill_no"], r.get("text") or "")
    return out


@lru_cache(maxsize=1)
def _casebook() -> tuple[dict, ...]:
    from backend.erce_web.config import GENERATED_DIR
    path = GENERATED_DIR / "nabo_style" / "casebook.jsonl"
    return tuple(json.loads(x) for x in path.open(encoding="utf-8")) if path.exists() else ()


PREMISE = re.compile(r"민간위원|위촉위원|회의참석|참석수당|안건검토|분기별|[연월]\s*\d+\s*회|위원\s*\d+\s*명|지급건수|사례를\s*참[고조]")
# 세법 추계서의 전제 문장: 기준 감면 실적·평균 기간·증가율·징수 시기
TAX_PREMISE = re.compile(r"감면\s?실적|감면액|조세지출|공제\s?실적|연평균\s?증[가감]률|평균\s?수준|유지(된|될|되는)|증가율을\s?적용|"
                         r"귀속|징수|중간예납|신고·?납부|부칙에 따라|환산|증가율에 따라|가정하여 추계")
TAX_METHOD = re.compile(r"환산|가정|증가율에 따라|증감률에 따라|유지(된|될|되는)|징수|귀속")
# 총액형(현행 사업 확대·지원금·시설) 추계서의 전제 문장: 산식·기준 금액·대상 규모·가정(위원회 문장도 함께)
LUMP_PREMISE = re.compile(PREMISE.pattern + r"|곱하여|×|1인당|단가|가정하|가정함|기준으로|추정됨|추정함|증가함|확대됨|유지(된|될|되는)"
                          r"|^주\s?\d\.\s.*적용함"  # 결과표 각주(대상 인원 기준·증감률)
                          r"|^현행\s?개정안")  # 현행·개정안 비교표(앞선 의안과 이 의안이 어디서 갈리는지)
# '…법률 일부개정법률안'·'…법률안'(제정안)·'…법안' 모두 법률 이름으로 — 제정안에서 '법률'까지 떼면 같은 법률의 개정안과 짝이 안 된다
LAW_SUFFIX = re.compile(r"(일부|전부)?개정법률안$|안$")


def _law(name: str) -> str:
    return LAW_SUFFIX.sub("", re.sub(r"\s+", "", name or ""))


def _same_article(factors: list[dict], law: str) -> list[dict]:
    """같은 법률을 고친 추계서 가운데 본문에 이 의안과 같은 조('안 제70조…', '안 제25조의6…')가 나오는 것."""
    arts = {m.group(0) for f in factors for m in [re.search(r"제\d+조(의\d+)?", f.get("clause_id") or "")] if m}
    if not arts or not law:
        return []
    pats = [re.compile(rf"안{re.escape(a)}(?![의\d])") for a in arts]
    out = []
    for r in _estimate_rows():
        if _law(r.get("bill_name", "")) == _law(law) and any(p.search(re.sub(r"\s+", "", r.get("text") or "")) for p in pats):
            out.append(dict(bill_no=r["bill_no"], bill_name=r.get("bill_name", ""), reply_date=r.get("reply_date"),
                            title="", same_article=True))
    return out


@lru_cache(maxsize=8192)
def _lead(bill_no: str) -> str:
    """대표발의자 이름('신장식의원 등 10인' → '신장식'). 의안 폴더 metadata가 없으면 빈 문자열."""
    from backend.erce_web.config import GENERATED_DIR
    try:
        p = json.loads((GENERATED_DIR.parent / "generated/assembly_22_pdfs/by_bill" / bill_no / "metadata.json")
                       .read_text(encoding="utf-8")).get("proposer") or ""
    except (OSError, ValueError):
        p = ""
    m = re.match(r"\s*([가-힣]{2,5})\s?의원", p)
    return m.group(1) if m else ""


def _same_proposer(factors: list[dict], bill_no: str) -> list[dict]:
    """같은 대표발의자가 같은 내용을 여러 법률에 나눠 낸 묶음('5개 보훈관계법 개정안')의 앞선 추계서 — 본문에 이 의안
    요인과 제목이 같은 조('안 제66조(수송 시설의 이용지원)')가 나오는 것. 법률 이름이 달라 같은 법률 짝으로는 안 잡힌다."""
    me = _lead(bill_no)
    want = [w for f in factors if (w := _bigrams(f.get("title") or ""))]
    if not me or not want:
        return []
    out = []
    for r in _estimate_rows():
        b = r.get("bill_no")
        if not b or b == bill_no or _lead(b) != me:
            continue
        heads = {h for h in re.findall(r"안\s?제\s?\d+\s?조(?:의\s?\d+)?\s?\(([^)]{2,30})\)", r.get("text") or "")}
        if any(len(w & (g := _bigrams(h))) / len(w | g) >= 0.6 for h in heads for w in want):
            out.append(dict(bill_no=b, bill_name=r.get("bill_name", ""), reply_date=r.get("reply_date"),
                            title="", same_article=True, sibling=True))
    return out


def _result_rows(text: str, factors: list[dict], unit: str | None = "억원") -> list[str]:
    """앞선 세법 추계서의 결과표에서 이 의안과 같은 조의 연도별 세수효과 줄: '결과표(억원) 2025 2026 … | 항목(안 제70조제1항) -111 -102 …'.

    unit=None(총액형)이면 표 뒤 '(단위: 백만원)'에서 단위를 읽는다."""
    t = re.sub(r"\s+", " ", text)
    arts = {m.group(0) for f in factors for m in [re.search(r"제\d+조(의\d+)?", f.get("clause_id") or "")] if m}
    out, seen_rows = [], set()
    for a in arts:
        for m in re.finditer(rf"([가-힣·ㆍ][가-힣·ㆍ\d ]{{1,60}}?) ?\(안 ?({re.escape(a)}(?![의\d])[^)]{{0,20}})\)\s?((?:[△\-]?[\d,]+(?:\.\d+)?\s){{2,12}})", t):
            head = None
            for head in re.finditer(r"((?:(?:20\d\d|['’]\d\d)년?\s){2,12})", t[max(0, m.start() - 500):m.start()]):
                pass
            years = head.group(1).strip() if head else ""
            label = m.group(1).strip()
            # 연도 머리가 항목 이름에 붙어 잡히면('…추계됨 구분 2027 2028 … 합계 연평균 항목') 머리와 이름을 나눈다
            if ym := list(re.finditer(r"((?:20\d\d\s){2,12})((?:합\s?계|누적|연평균|평균)\s)*", label + " ")):
                years, label = (label + " ")[ym[-1].start():ym[-1].end()].strip(), (label + " ")[ym[-1].end():].strip() or label
            u = unit
            if u is None:
                um = re.search(r"\(단위\s?:\s?([^)]{1,20})\)", t[m.end():m.end() + 400])
                u = um.group(1).strip() if um else ""
            row = f"결과표{f'({u})' if u else ''} {years} | {label}(안 {re.sub(r' ', '', m.group(2))}) {m.group(3).strip()}"
            key = (re.sub(r" ", "", m.group(2)), m.group(3).strip())  # 요약표·상세표에 같은 줄이 두 번 나온다
            if key not in seen_rows:
                seen_rows.add(key)
                out.append(row[:220])
            if len(out) >= 3:
                break
    # 상세 추계 끝의 '세수효과 2026 2027 … 누적 연평균 | 일몰 연장 … | 공제율 상향 …' 분해 표: 조문 표시 없이 항목별로 나뉜다
    if arts and any(re.search(rf"안 ?{re.escape(a)}(?![의\d])", t) for a in arts):
        for m in re.finditer(r"세수효과 ((?:20\d\d\s){2,12})누적\s?연평균 (.{0,600}?)(?=\[표|자료:|주:|―|$)", t):
            for r in re.finditer(r"([가-힣·ㆍ][가-힣·ㆍ ]{1,30}?)\s((?:[△\-]?[\d,]+(?:\.\d+)?\s?){2,14})", m.group(2)):
                label, nums = r.group(1).strip(), r.group(2).strip()
                if re.fullmatch(r"합\s?계|계", label) or ("분해", nums) in seen_rows:
                    continue
                seen_rows.add(("분해", nums))
                out.append(f"세수효과 분해(억원) {m.group(1).strip()} 누적 연평균 | {label} {nums}"[:220])
                if len(out) >= 6:
                    return out
    return out


@lru_cache(maxsize=1)
def _estimate_rows() -> tuple[dict, ...]:
    from backend.erce_web.config import GENERATED_DIR
    out = []
    for name in ("estimate_texts.jsonl", "estimate_texts_extra.jsonl"):
        path = GENERATED_DIR / "nabo_style" / name
        if path.exists():
            out += [json.loads(x) for x in path.open(encoding="utf-8")]
    return tuple(out)


def _bigrams(s: str) -> set[str]:
    s = re.sub(r"[^가-힣]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def twin_premises(precedents: list[dict], factors: list[dict], bill_no: str, cutoff: str, k: int = 3, law: str = "",
                  premise: re.Pattern = PREMISE) -> list[dict]:
    """Earlier NABO estimates (reply before cutoff) whose committee clause has the same title as ours: their premise sentences.

    선례를 끄면(NABO_PRECEDENTS=0, 기본) 같은 법률을 고치는 짝 의안만 — 같은 조문·같은 위원회를 먼저 추계한 공개 추계서는
    국회예산정책처가 인원·회의 횟수·단가를 그대로 다시 쓴다(경찰법 수사심의위원회 2건, 공익신고자·권익위 보호심의위원회 2건)."""
    from backend.nabo_style.triage import PRECEDENTS
    if not PRECEDENTS and not law:
        return []
    want = [_bigrams(f["title"]) for f in factors]
    seen, out, texts = set(), [], _estimate_texts()
    # the triage step keeps only a few cases per clause; also scan the whole casebook for committees with the same title
    pool = list(precedents or []) + [c for c in _casebook() if c.get("decision") == "추계"]
    if premise is not PREMISE:  # 세법·총액형: 같은 법률의 같은 조를 추계한 앞선 추계서(제목이 바뀌거나 사례집에 없어도)도 후보
        pool = _same_article(factors, law) + _same_proposer(factors, bill_no) + pool
    pool.sort(key=lambda c: c.get("reply_date") or "", reverse=True)  # most recent same-topic estimates first
    for c in pool:
        b = c.get("bill_no")
        if not b or b == bill_no or b in seen or (c.get("reply_date") or "9") >= cutoff:
            continue
        if not PRECEDENTS and not c.get("sibling") and _law(c.get("bill_name", "")) != _law(law):
            continue
        g = _bigrams(c.get("title") or "")
        if not c.get("same_article") and not any(w and len(w & g) / len(w | g) >= 0.6 for w in want):
            continue
        sents = [x.strip() for x in re.split(r"[❑◦]|(?<=함)\s|(?<=음)\s|(?<=정)\s|\s(?=주\s?\d\.\s)", texts.get(b, "")) if premise.search(x.strip())]
        if premise is TAX_PREMISE:  # 여러 감면을 한 번에 다룬 세법 추계서면 이 조문(제목·조 번호) 이야기인 문장만, 산식 문장 먼저
            many = len(set(re.findall(r"안\s?제\d+조(?:의\d+)?", texts.get(b, "")))) >= 3
            sents = _result_rows(texts.get(b, ""), factors) + _about(sents, factors, strict=many)
        elif premise is LUMP_PREMISE:  # 같은 조 결과표 줄(연도별 금액)을 맨 앞에, 그다음 산식(×·=)과 숫자가 든 문장 — 대상 규모·단가 문장이 잘리지 않게
            flat = re.sub(r"\s+", " ", texts.get(b, ""))
            cut = lambda x: (i := flat.find(re.sub(r"\s+", " ", x)[:30])) >= 0 and flat[i:i + 220] or x
            sents = [cut(x) if re.match(r"현행\s?개정안", x) else x for x in sents]  # 비교표는 '산정' 같은 낱말에서 잘리므로 원문에서 다시 뜬다
            sents = _result_rows(texts.get(b, ""), factors, unit=None)[:2] + sorted(
                sents, key=lambda x: (not re.search(r"×|=", x), not re.search(r"\d", x)))
        if sents and not any(o["sentences"][:2] == [re.sub(r"\s+", " ", x)[:220] for x in sents[:2]] for o in out):  # 묶음 회답은 본문이 같다 — 한 번만
            seen.add(b)
            out.append(dict(bill_no=b, bill_name=c.get("bill_name", ""), reply_date=c.get("reply_date"),
                            sentences=[re.sub(r"\s+", " ", x)[:220] for x in sents[:4 if premise is PREMISE else 6]]))
        if len(out) >= k:
            break
    return out


GENERIC = re.compile(r"에\s?대한|감면|특례|과세|세액공제|공제|등|및|의|에")


def _about(sents: list[str], factors: list[dict], strict: bool = True) -> list[str]:
    keys = [(_bigrams(GENERIC.sub(" ", f.get("title") or "")), re.search(r"제\d+조(의\d+)?", f.get("clause_id") or "")) for f in factors]
    flat = lambda x: re.sub(r"\s+", "", x)
    scored = []
    for i, x in enumerate(sents):
        sc = max((len(g & _bigrams(x)) + (4 if art and art.group(0) in flat(x) else 0) for g, art in keys), default=0)
        if sc >= 3 or not strict:  # 한 감면만 다룬 추계서는 모든 전제 문장이 이 조문 이야기
            scored.append((not TAX_METHOD.search(x), -min(sc, 6), i, x))  # 산식(환산·증가율·가정) 문장 먼저
    return [x for *_k, x in sorted(scored)]


def _twins_block(items: list[dict]) -> str:
    if not items:
        return "(같은 주제의 이전 추계서 없음)"
    lines = []
    for t in items:
        lines.append(f"- {t['bill_name']}({t['bill_no']}, 회답 {t['reply_date']}):")
        lines += [f"    · {x}" for x in t["sentences"]]
    return "\n".join(lines)


def _unit_style(committee: str, operative: str = "") -> str:
    st = guides._load("committee").get("unit_cost_style", {})
    head = re.sub(r"\s+", "", committee or "")[:4]
    row = next((v | {"name": k} for k, v in st.get("by_committee", {}).items() if head and head in re.sub(r"\s+", "", k)), None)
    lines = [st.get("rule", "")]
    aff = st.get("by_affiliation", {})
    org = next((o for o in ("대통령", "국무총리") if f"{o}소속" in re.sub(r"\s+", "", operative)), None)
    if org and org in aff:
        lines.append(f"- 이 위원회는 {org} 소속: {org} 소속 위원회 추계서 {aff[org]['n']}건의 적용 단가 분포 {aff[org]['dist']} (만원: 건수). "
                     + aff.get("rule", ""))
    desk_rule = st.get("by_desk", {})
    desk = next((d for d in desk_rule.get("desks", []) if head and any(head in re.sub(r"\s+", "", c) for c in d["committees"])), None)
    if desk:
        lines.append(f"- {desk_rule['rule']} 이 소관 묶음({'·'.join(desk['committees'])})은 지침 단가로 {desk['unit_won'] // 10000}만원"
                     f"({desk['parts']}, 정답지 {desk['support']})" + (f". {desk['note']}" if desk.get("note") else ""))
    if row:
        lines.append(f"- {row['name']} 소관 추계서 {row['n']}건이 실제 적용한 단가 분포 {row['dist']} (만원: 건수), "
                     f"가장 많은 값 {row['mode']}만원({row['share']:.0%})")
    else:
        lines.append("- 이 소관 분야의 적용 단가 자료가 적음: ①·② 근거가 없으면 참석비 20만원 + 안건검토비 5만원 = 25만원, 범위 15~30만원")
    return "\n".join(lines)


def prompt(bill_no: str, cutoff: str, factors: list[dict], operative: str = "", precedents: list[dict] | None = None,
           committee: str = "", law: str = "", guide_text: str | None = None, period: tuple[int, int, str] | None = None) -> str:
    reply = (date.fromisoformat(cutoff) + timedelta(days=30)).isoformat()
    fl = "\n".join(f"- {f['clause_id']} ({f['title']}): {f['content']} | 원문: {f['quote']}" for f in factors)
    book = guide_text is not None  # 가이드북: 위원회 장(산식·칸·단가 + AI가 고른 판단 절)을 그대로 읽힌다
    years_rule = "(위 가이드북 § 위원회.개요의 추계기간)" if book else guides.strip_bills(guides._load("committee")["formula"]["years"])
    if period:
        years_rule = (f"이 의안의 추계기간은 앞 단계(총액 설계)에서 {period[0]}~{period[1]}년으로 정했습니다({period[2]}). "
                      "years는 이 기간을 그대로 쓰고, 한시·사건형 기구만 그 안에서 줄입니다.")
    return PROMPT.format(guide=guide_text if book else _slot_guide(),
                         years_rule=years_rule, reply=reply,
                         values=_values(cutoff, bill_no, [f["title"] for f in factors], operative), local=_local(cutoff), factors=fl,
                         analogs=analog_committees.prompt_block(operative, cutoff),
                         unit="(위 가이드북 § 위원회.단가에서 이 위원회의 소관·소속·회답 시기에 맞는 줄을 찾아 쓴다)" if book else _unit_style(committee, operative),
                         twins=_twins_block(twin_premises(precedents or [], factors, bill_no, cutoff, law=law)), bill_no=bill_no, cutoff=cutoff)


SUB_BODY = re.compile(r"실무|분과|소위|전문위|정원")
OPEN_SEATS = re.compile(r"대통령령으로정하는(관계)?중앙행정기관의장")
QUOTA = re.compile(r"(과반수?|3분의2|2분의1|3분의1)이상")


def clause_text(operative: str, clause_id: str) -> str:
    """The flattened text of one article ('안 제7조' → '제7조(…)' up to the next article)."""
    flat = re.sub(r"\s+", "", operative)
    m = re.search(r"제(\d+)조(의\d+)?", clause_id or "")
    if not m:
        return ""
    start = flat.find(m.group(0) + "(")
    if start < 0:
        return ""
    nxt = re.search(r"제\d+조(의\d+)?\(", flat[start + len(m.group(0)) + 1:])
    return flat[start:start + len(m.group(0)) + 1 + nxt.start()] if nxt else flat[start:]


def open_seat_cap(text: str) -> int | None:
    """Seat cap of a body whose members are '대통령령으로 정하는 관계 중앙행정기관의 장' + appointees with no counts.

    국회예산정책처 then assumes how many ministers sit and pays everyone else (정원 − 위원장 − 관계 장관);
    a 민간위원 quota in the bill ('과반수 이상') takes precedence and is handled by the guide instead.
    """
    if not (OPEN_SEATS.search(text) and "위촉" in text) or QUOTA.search(text):
        return None
    m = re.search(r"(\d+)명이내의위원", text)
    return int(m.group(1)) if m else None


def check(ans: dict, factors: list[dict], operative: str, bodies: list[dict] | None = None,
          period: tuple[int, int] | None = None) -> list[str]:
    """`bodies`: 방법 결정표에서 '수당 산식'으로 정한 기구(가이드북 경로) — 그 기구가 빠짐없이 한 번씩 있어야 하고,
    하위기구를 넣을지는 그 표(AI 판단)가 정하므로 '둘 수 있다' 글자 검사는 하지 않는다."""
    flat = re.sub(r"\s+", "", operative)
    ids = {f["clause_id"] for f in factors}
    problems = []
    if bodies is not None:
        got = [b.get("body_id", "") for f in ans["factors"] for b in f["bodies"]]
        want = {b["id"] for b in bodies}
        problems += [f"방법 결정표의 기구 {i}가 bodies에 없음(body_id로 표시)" for i in sorted(want - set(got))]
        problems += [f"body_id '{i}'는 이 단계의 방법 결정표에 없음 — 표의 기구만, 번호 그대로" for i in sorted(set(got) - want)]
        problems += [f"기구 {i}가 두 번" for i in sorted({i for i in got if got.count(i) > 1 and i in want})]
    optional = bodies is None and re.search(r"(분과위원회|전문위원회|소위원회|실무위원회)(등)?[을를]?둘수있", flat)
    if optional and not any(optional.group(1)[:2] in b["name"] for f in ans["factors"] for b in f["bodies"]):
        problems.append(f"본문에 '{optional.group(1)}를 둘 수 있다'가 있음 — 기본에서 빼더라도 상한 시나리오용으로 bodies에 넣으세요"
                            "(members value 0·min 0·max 가정 인원, 개수·인원 근거는 source). 지급 대상이 없으면 max 0과 그 이유.")
    for f in ans["factors"]:
        fid = f["clause_id"]
        if fid not in ids:
            problems.append(f"{fid}: 1·2단계 위원회 요인 목록에 없는 조문")
        ys = sorted(f["years"])
        # 한시 여부는 AI가 조문을 읽고 판단한다(글자 패턴으로 정하지 않음) — 코드는 연속·길이와 이유만 본다
        if not ys or len(ys) > 5 or ys != list(range(ys[0], ys[0] + len(ys))):
            problems.append(f"{fid}: years는 연속된 연도, 최대 5개여야 함 {ys}")
        elif period and (off := [y for y in ys if not period[0] <= y <= period[1]]):
            problems.append(f"{fid}: years {off}가 앞 단계에서 정한 추계기간 {period[0]}~{period[1]} 밖 — 같은 기간을 쓰세요"
                            "(한시·사건형이면 그 안에서 줄임)")
        elif len(ys) < 5 and len((f.get("years_why") or "").strip()) < 10:
            problems.append(f"{fid}: years가 5년보다 짧으면 years_why에 존속기한·활동기간을 정한 조문을 적어야 함 {ys}")
        for b in f["bodies"]:
            off = [e["year"] for e in b.get("event_meetings") or [] if e["year"] not in ys]
            if off:
                problems.append(f"{fid}/{b['name']}: event_meetings 연도 {off}가 추계기간 {ys} 밖")
        if not f["bodies"]:
            problems.append(f"{fid}: 기구가 없음")
        cap = open_seat_cap(clause_text(operative, fid))
        for b in f["bodies"]:
            if cap and not SUB_BODY.search(b["name"]):
                unpaid = [u for u in b.get("unpaid", []) if u["who"].strip()]
                if not 2 <= len(unpaid) < cap or b["members"]["value"] != cap - len(unpaid):
                    problems.append(
                        f"{fid}/{b['name']}: 본문이 '대통령령으로 정하는 관계 중앙행정기관의 장 + 위촉 위원'이고 수가 없음 — "
                        f"국회예산정책처처럼 정원 {cap}명에서 위원장과 당연직으로 가정한 관계 장관(간사위원 부처 + 본문 업무와 직접 "
                        f"관련된 부처, 사례 3~6명)·본문에 직위로 적힌 공무원·단체장을 unpaid에 한 명씩 적고, "
                        f"members value = {cap} − unpaid 수로 하세요(지금 value {b['members']['value']:g}, unpaid {len(unpaid)}명). "
                        f"위촉 인원이 정해지지 않았다는 이유로 3호로 보내지 않습니다.")
            for name, lo, hi in (("units", 1, 300), ("members", 0, 500), ("meetings", 0, 60), ("unit_won", 50_000, 1_000_000)):
                s = b.get(name)
                if s is None:  # 설치 단위 칸이 없던 옛 답은 1곳으로 본다
                    continue
                tag = f"{fid}/{b['name']}/{name}"
                if not s["min"] <= s["value"] <= s["max"]:
                    problems.append(f"{tag}: min ≤ value ≤ max가 아님 ({s['min']}, {s['value']}, {s['max']})")
                if not lo <= s["value"] <= hi:
                    problems.append(f"{tag}: 값 {s['value']}이 허용 범위({lo}~{hi}) 밖")
                if s["kind"] == "본문":
                    if re.sub(r"\s+", "", s["quote"]) not in flat or len(s["quote"]) < 8:
                        problems.append(f"{tag}: 본문 인용이 원문에 없음 “{s['quote'][:50]}”")
                    if s["min"] != s["value"] or s["max"] != s["value"]:
                        problems.append(f"{tag}: 본문 값은 min=value=max")
                if s["kind"] in ("지침", "실제자료", "선례") and not s["source"].strip():
                    problems.append(f"{tag}: 출처가 비어 있음")
    return problems


def compute(ans: dict, factors: list[dict], bill_no: str, cutoff: str, title: str,
            payers: dict[str, str] | None = None) -> dict:
    """`payers`: 기구 번호 → 국가/지방(방법 결정표). 시·도지사 소속·조례 기구의 수당은 지방비로 나눈다."""
    by_id = {f["clause_id"]: f for f in factors}
    years = sorted({y for f in ans["factors"] for y in f["years"]})
    scen = {k: {str(y): 0.0 for y in years} for k in ("기본", "하한", "상한")}
    local = {k: 0.0 for k in scen}
    cards, rows = [], []
    for f in ans["factors"]:
        for b in f["bodies"]:
            m, n, u = b["members"], b["meetings"], b["unit_won"]
            k_ = b.get("units") or dict(value=1, min=1, max=1, kind="본문", source="", quote="", why="")
            per = {"기본": k_["value"] * m["value"] * n["value"] * u["value"], "하한": k_["min"] * m["min"] * n["min"] * u["min"],
                   "상한": k_["max"] * m["max"] * n["max"] * u["max"]}
            events = b.get("event_meetings") or []
            is_local = (payers or {}).get(b.get("body_id", "")) == "지방"
            for y in f["years"]:
                times = sum(e["meetings"] for e in events if e["year"] == y) if events else None
                for k, f_ in (("기본", "value"), ("하한", "min"), ("상한", "max")):
                    # 사건형은 사건 연도의 회의 수만큼만(인원·단가 범위는 그대로)
                    v = per[k] if times is None else k_[f_] * m[f_] * times * u[f_]
                    scen[k][str(y)] += v
                    local[k] += v if is_local else 0.0
            rows.append(dict(clause_id=f["clause_id"], body=b["name"], units=k_["value"], members=m["value"], meetings=n["value"],
                             unit_won=u["value"], annual_won=per["기본"], years=f["years"]))
            slots = [("지급인원", m, "명"), ("연간 회의 횟수", n, "회"), ("1회 단가", u, "원")]
            if k_["max"] > 1:
                slots.insert(0, ("설치 단위 수", k_, "곳"))
            for label, s, unit in slots:
                cards.append(dict(variable=f"{b['name']} {label}", value=s["value"], unit=unit,
                                  grade=s["kind"] + (" · 가정(범위)" if s["kind"] in WEAK else ""),
                                  range=[s["min"], s["max"]], source=s["source"], quote=s["quote"], why=s["why"],
                                  alternatives=[] if s["min"] == s["max"] else [f"범위 {s['min']:g}~{s['max']:g}{unit}"],
                                  learned_from_answer=s["kind"] == "선례", factor=f["clause_id"]))
    scenarios = {k: dict(per_year_won=v, total_won=sum(v.values()), national_won=sum(v.values()) - local[k],
                         local_won=local[k]) for k, v in scen.items()}
    return dict(bill_no=bill_no, cutoff=cutoff, title=title, scenarios=scenarios, evidence=cards, rows=rows,
                premises=[p for f in ans["factors"] for p in f["premises"]],
                clauses=[dict(id=f["clause_id"], quote=by_id[f["clause_id"]]["quote"]) for f in ans["factors"]
                         if f["clause_id"] in by_id], excluded=[])
