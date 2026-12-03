"""현금지원 조문마다 '같은 상황의 22대 선례'를 근거로 판정하고, 추계하면 그 선례의 산식·값 출처를 따른다.

분석관이 초안을 볼 때 판단마다 "이 조문은 22대 어느 의안과 같은 상황이었고 그때 이렇게 했다"를 바로 확인하게 하는 단계다.
재료는 22대 현금지원 회답 전수 분석(data/guides/cash_cases.json): 지원 항목마다 상황 칸·판정·이유 원문·산식·값 출처.

1) read  — AI가 의안을 읽고 현금지원 항목과 상황 칸(의무·재량, 대상·금액이 법에 있는지, 기존 사업, 지급 방식)을 적는다.
2) 코드가 상황 칸이 같은 22대 사례의 판정 분포를 세고, 가장 비슷한 후보를 고른다. 상황은 AI가 조문을 읽고 적은 값이고
   코드는 그 값이 같은 사례를 모을 뿐이다(글자 패턴으로 판정하지 않는다).
3) judge — AI가 후보에서 정말 같은 상황인 1~2건을 골라 그 처리를 따르고, 추계면 그 사례의 산식·값 출처를 따라 계획을 적는다.

후보 글에는 의안번호를 싣지 않고 C번호만 쓴다(번호와 의안의 대응은 코드가 붙인다). 인용은 후보 글에 글자 그대로 있어야 한다.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from functools import lru_cache

from backend.nabo_style import guidebook, guides

CASES = guides.DIR / "cash_cases.json"
# 같은 의안명(같은 법 개정안)의 22대 선례도 근거로 쓴다 — 실제 쓰임에서는 가장 강한 근거다. 블라인드 평가 때만 0으로 끈다.
SAME_LAW = os.environ.get("NABO_CASH_SAME_LAW", "1") == "1"
SAME_PROGRAM = 0.7  # 제도 이름이 이만큼 비슷하면 같은 제도로 보고 후보 앞자리에 둔다
PROGRAM_SLOTS = 8   # 같은 제도 선례에 먼저 주는 후보 자리(처리·산식이 다른 변형마다 한 건)
OTHER_SLOTS = 4     # 같은 제도 선례가 많아도 다른 제도 후보에 남겨 두는 자리
SAME_FORMULA = 0.5  # 같은 종류 안에서 산식 글이 이만큼 겹치면 같은 방식으로 보고 한 건만 보인다
TOP_K = 8          # 항목마다 AI에 보일 후보 수
MIN_KINDS = 5      # 같은 상황 묶음이 이보다 적으면 칸을 하나씩 풀어 넓힌다
# 같은 상황 묶음을 정하는 칸(뒤부터 하나씩 푼다): 대상·금액이 판정을 가장 크게 가르고, 지급 방식·기존 사업·의무 여부가 그다음
CHAIN = (("target", "amount", "trigger", "existing", "mandatory"), ("target", "amount", "trigger", "existing"),
         ("target", "amount", "trigger"), ("target", "amount"))
WEIGHT = dict(target=3, amount=3, trigger=2, existing=2, mandatory=1, payer=1)
LABEL = dict(mandatory="의무·재량", target="대상", amount="금액", existing="기존 사업", trigger="지급 방식", payer="재원")
DECISIONS = ["추계", "3호", "1호", "재정영향없음", "미대상"]
CLOSE = ["같은 제도·같은 변경", "같은 제도·다른 변경", "다른 제도·같은 상황"]  # 고른 선례가 이 조문과 얼마나 가까운지
ONE_SIDED = 0.75  # 같은 상황 묶음에서 한쪽 처리가 이만큼이면 '한쪽으로 처리됨'으로 본다


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


def _enum(values: list[str]) -> dict:
    return {"type": "string", "enum": list(values)}


S = {"type": "string"}


@lru_cache(maxsize=1)
def _book() -> dict:
    """사례 묶음과 보기. 같은 의안명 안에서 지원 이름이 비슷한 항목은 한 종류(kind)로 묶는다 — 같은 내용을 여러 번 낸 의안이
    한 종류로 세어져, 한 계열의 복사본이 '다수'를 만들지 못한다."""
    d = json.loads(CASES.read_text(encoding="utf-8")) if CASES.exists() else dict(cases=[], slots={}, change=[], form=[], var=[],
                                                                                 source_type=[])
    seen: dict[str, list[tuple[set, int]]] = {}
    for c in d["cases"]:
        c["_name"] = _grams(f"{c['name']} {c['situation'].get('existing_name', '')}")
        c["_bill"] = _grams(_law(c["bill_name"]))
        c["_law"], c["_arts"] = guidebook.norm_name(c["bill_name"]), _arts(c["clause"])
        c.setdefault("program", ""), c.setdefault("change_kind", ""), c.setdefault("family", ""), c.setdefault("payer_kind", "불명"), c.setdefault("data", "언급 없음")
        group = seen.setdefault(guidebook.norm_name(c["bill_name"]), [])
        kind = next((k for g, k in group if _dice(g, c["_name"]) >= 0.5), None)
        if kind is None:
            kind = sum(len(v) for v in seen.values())
            group.append((c["_name"], kind))
        c["kind"] = kind
    return d


def _law(name: str) -> str:
    return re.sub(r"(일부|전부)개정법률안|법률안|\([^)]*\)", "", name or "")


def _grams(s: str) -> set[str]:
    s = re.sub(r"[\s·ㆍ「」()\[\],.]", "", s or "")
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _dice(a: set, b: set) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


CHANGE_KIND = ["신설", "금액·단가 인상", "대상 확대(연령)", "대상 확대(소득·재산 기준)", "대상 확대(자격·범위)", "기간·횟수 연장",
               "감액·지급제한 폐지·완화", "국고부담·재원 변경", "기존 사업 법제화", "지급 방식·절차 변경", "축소·폐지", "기타"]
PAYER_KIND = ["국가·지자체 예산", "기금·사회보험", "공공기관·민간 부담", "불명"]
FAMILY = ["공적연금", "기초·장애 연금", "아동·가족 수당", "출산·육아 휴가·휴직 급여", "실업·고용 급여", "보훈 급여·수당", "기초생활·복지 급여",
          "장학·교육 지원금", "농어업 직불·지원금", "재난·사고 피해 보상·지원", "과거사·국가폭력 보상", "손실보상·영업 보상", "기본소득·보편 지원금",
          "장려금·포상금", "공무원·군인 수당·보수", "의료·간병 지원금", "주거·정착 지원금", "사업자·기업 지원금", "기타"]
FAMILY_SLOTS = 2  # 같은 제도 선례가 모자랄 때, 같은 계열에서 같은 것을 바꾼 가장 비슷한 제도에 주는 후보 자리


def program_sim(a: str, b: str) -> float:
    """제도 이름이 같은 제도를 가리키는 정도: 같으면 1, 한쪽이 다른 쪽을 품으면(세부 급여) 0.9, 아니면 글자쌍 겹침."""
    a, b = re.sub(r"\s", "", a or ""), re.sub(r"\s", "", b or "")
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    s, l = sorted((a, b), key=len)
    return 0.9 if len(s) >= 4 and s in l else _dice(_grams(a), _grams(b))


def _arts(clause: str) -> set[str]:
    return set(re.findall(r"제\d+조(?:의\d+)?", re.sub(r"\s", "", clause or "")))


def same_program(item: dict, c: dict) -> float:
    """같은 제도인 정도. 제도 이름이 비슷하거나, 이름은 다르게 적혔어도 같은 법의 같은 조를 고치는 선례면 같은 제도로 본다."""
    sim = program_sim(item.get("program", ""), c["program"])
    if sim < SAME_PROGRAM and item.get("_law") and item["_law"] == c.get("_law") and _arts(item.get("clause", "")) & c.get("_arts", set()):
        return SAME_PROGRAM
    return sim


def _variants(same: list[dict], item: dict) -> list[dict]:
    """같은 제도 선례를 변형마다 한 건으로: 같은 종류(같은 내용을 여러 번 낸 의안)라도 처리나 산식 방식이 다르면 따로 보인다.
    순서는 같은 변경 → 제도 이름이 가까운 순 → 최근 회답."""
    out: list[dict] = []
    for c in sorted(same, key=lambda c: (c["change_kind"] == item.get("change_kind"), round(same_program(item, c), 2), bool(c["formula"]),
                                         c["reply_date"]), reverse=True):
        f = _grams(c["formula"])
        if not any(o["kind"] == c["kind"] and o["decision"] == c["decision"] and (not f or _dice(f, _grams(o["formula"])) >= SAME_FORMULA)
                   for o in out):
            out.append(c)
    return out


def program_stat(item: dict, cases: list[dict]) -> dict:
    """같은 제도의 22대 처리(종류 단위): 전체와 같은 변경, 자료 사정, 돈 내는 주체."""
    same = [c for c in cases if same_program(item, c) >= SAME_PROGRAM]
    kinds = _by_kind(same)
    dist = Counter(_kind_decision(cs) for cs in kinds.values())
    ch = _by_kind([c for c in same if c["change_kind"] == item.get("change_kind")])
    return dict(n_kinds=len(kinds), dist=dict(dist.most_common()), same_change_n=len(ch),
                same_change=dict(Counter(_kind_decision(cs) for cs in ch.values()).most_common()),
                data=dict(Counter(c["data"] for c in same).most_common(4)), payer=dict(Counter(c["payer_kind"] for c in same).most_common(3)),
                names=[n for n, _ in Counter(c["program"] for c in same).most_common(4)])


def _stat_line(p: dict) -> str:
    if not p["n_kinds"]:
        return "같은 제도의 22대 선례 없음"
    d = lambda x: " · ".join(f"{k} {v}종" for k, v in x.items())
    return (f"같은 제도({'·'.join(p['names'])}) 22대 {p['n_kinds']}종: {d(p['dist'])}"
            + (f" / 그중 같은 변경 {p['same_change_n']}종: {d(p['same_change'])}" if p["same_change_n"] else " / 같은 변경 선례는 없음")
            + " / 자료 사정: " + ", ".join(f"{k} {v}건" for k, v in p["data"].items()))


def program_card(item: dict, cases: list[dict]) -> dict:
    """제도 카드: 같은 제도를 22대가 추계할 때 쓴 산식·값 출처(최근 것부터, 종류마다 한 건)와 추계하지 않은 이유."""
    est, non = [], []
    for c in _variants([c for c in cases if same_program(item, c) >= SAME_PROGRAM], item):
        if c["decision"] == "추계" and c["formula"] and len(est) < 3:
            est.append(dict(bill_no=c["bill_no"], bill_name=c["bill_name"], reply_date=c["reply_date"], name=c["name"], change_kind=c["change_kind"],
                            formula=c["formula"], period=c["period"], annual=c["annual"],
                            variables=[dict(var=v["var"], value=v["value"], how=v["how"], source_type=v["source_type"],
                                            source_name=v["source_name"], base_year=v["base_year"]) for v in c["variables"][:8]]))
        elif c["decision"] != "추계" and len(non) < 2:
            non.append(dict(bill_no=c["bill_no"], bill_name=c["bill_name"], reply_date=c["reply_date"], name=c["name"], change_kind=c["change_kind"],
                            decision=c["decision"], reason=c["reason"], data=c["data"]))
    return dict(estimated=est, not_estimated=non)


def program_values(item: dict, cases: list[dict], n: int = 10) -> list[dict]:
    """같은 제도에 22대가 실제로 쓴 값(원장의 '22대 추계 값'): 이름마다 가장 최근 것, 공개 자료 먼저. 근거로 쓸 수 있는 사례의 의안 것만."""
    from backend.nabo_style import ledger
    ok = {c["bill_no"] for c in cases if same_program(item, c) >= SAME_PROGRAM}
    out, seen = [], set()
    for r in sorted((r for r in ledger.value_rows() if r["area"] == "cash" and r["source_bill"] in ok and r["reuse"] != "이 의안 한정"
                     and program_sim(item.get("program", ""), r["program"]) >= SAME_PROGRAM),
                    key=lambda r: (r["public"], r["published_at"]), reverse=True):
        if r["name"] in seen:
            continue
        seen.add(r["name"])
        v = r["value"]
        v = ", ".join(f"{k}년 {x:,.10g}" for k, x in list(v.items())[:5]) if isinstance(v, dict) else f"{v:,.10g}"
        out.append(dict(name=r["name"], value=f"{v} {r['unit']}".strip(), year=r.get("reference_year"), kind=r["kind"], source=r["source_kind"],
                        publisher=r["publisher"], document=r["document"], public=r["public"], how=r.get("how", ""), quote=r["quote"],
                        bill_no=r["source_bill"], reply_date=r["published_at"]))
    return out[:n]


def _card_text(card: dict) -> str:
    out = []
    for e in card["estimated"]:
        out.append(f"    · [{e['change_kind']}] {e['name']} ({e['reply_date'][:4]}년 회답) 산식: {e['formula']}")
        out += [f"      값 [{v['var']}] {v['value']} — {v['how']} [{v['source_type']}: {v['source_name']} {v['base_year']}]" for v in e["variables"][:6]]
    out += [f"    · [{n['change_kind']}] {n['name']} ({n['reply_date'][:4]}년 회답) {n['decision']}: {n['reason']}" for n in card["not_estimated"]]
    return guides.strip_bills("\n".join(out))


CORPUS = guides.DIR.parents[2] / "generated" / "assembly_22_triage" / "corpus.jsonl"
EXCERPT_CHARS = 3500


@lru_cache(maxsize=64)
def _reply(bill_no: str) -> str:
    """22대 회답 원문(비용추계서·사유서) — 필요한 의안만 찾아 읽는다."""
    if not CORPUS.exists():
        return ""
    key = f'"bill_no": "{bill_no}"'
    with CORPUS.open(encoding="utf-8") as f:
        for line in f:
            if key in line[:200]:
                return json.loads(line).get("reply_text") or ""
    return ""


def excerpt(bill_no: str, name: str, n: int = EXCERPT_CHARS) -> str:
    """선례 회답 원문에서 그 지원을 추계한 대목. 지원 이름의 낱말이 가장 많이 모인 곳부터 n자."""
    text = _reply(bill_no)
    if not text:
        return ""
    words = [w for w in re.split(r"[\s·ㆍ()\[\],./]+", name or "") if len(w) >= 2]
    marks = sorted(m.start() for w in words for m in re.finditer(re.escape(w), text))
    if not marks:
        return text[:n]
    start = max(marks, key=lambda p: sum(p <= q < p + n for q in marks))  # 낱말이 가장 많이 든 창의 시작
    return text[max(0, start - 300):max(0, start - 300) + n]


def design_block(basis: dict | None) -> str:
    """금액 설계 프롬프트에 싣는 선례 근거: 항목마다 선례의 처리·산식·값 출처와, 추계 선례면 그 회답 원문의 추계 대목."""
    items = (basis or {}).get("items") or []
    if not items:
        return ""
    out = ["", "=== 현금지원 조문별 22대 국회예산정책처 선례(같은 제도·같은 상황) ===",
           "아래는 이 의안의 현금지원 조문마다 가장 가까운 22대 선례와 그 처리입니다. 설계할 때 이렇게 씁니다.",
           "- 선례가 추계한 항목: 선례의 산식 구조(대상자를 무엇으로 세는지, 단가, 지급 개월·횟수, 연도별 증가·누적 방식, 국비·지방비 분담)를 "
           "그대로 따르고, 값은 같은 종류의 최신 공개 자료(발의일 이전)로 바꿉니다. 선례가 부처 제출 자료를 쓴 값은 같은 통계의 공개 자료를 "
           "찾고, 없으면 지어내지 말고 근거 없는 값으로 남겨 확인을 요청합니다.",
           "- 선례가 3호·미대상·재정영향없음으로 처리한 항목: 같은 사정이면 금액을 만들지 않습니다(대상 통계가 없는데 임의 가정으로 추계하지 않음)."]
    for it in items:
        if not it.get("decision"):
            continue
        out.append(f"■ {it['clause']} {it['name']}" + (f" (제도: {it['program']})" if it.get("program") else "")
                   + f" → 선례에 따른 처리: {it['decision']} [근거 {it.get('strength', '')}] — {it['reason']}")
        for c in it.get("confirm") or []:
            out.append(f"  확인할 것: {c}")
        if it["decision"] != "추계":
            continue
        if it.get("formula"):
            out.append(f"  선례를 따른 산식: {it['formula']}")
        out += [f"  값 [{v['var']}] {v['how']} — {v['source_type']}: {v['source_name']}" for v in it.get("variables") or []]
        if it.get("values"):  # 22대가 이 제도에 실제로 쓴 값: 공개 자료면 같은 통계의 최신값을 찾고, 부처 자료면 확인 요청
            out.append("  22대가 이 제도에 쓴 값(원장 — 공개 자료는 같은 통계의 최신값으로 바꾸고, 부처 자료는 값을 지어내지 말고 '부처 확인 필요'로 남김):")
            out += [f"    · {v['name']}: {v['value']}" + (f" ({v['year']}년 기준)" if v.get("year") else "")
                    + f" — {'공개' if v['public'] else '부처·내부'} · {v['source']}" + (f" · {v['publisher']}" if v.get("publisher") else "")
                    for v in it["values"]]
        pick = next((p for p in it.get("picks") or [] if p["agrees"] and p["decision"] == "추계"), None)
        if pick:
            ex = excerpt(pick["bill_no"], pick["name"])
            if ex:
                out.append(f"  ── 선례 회답 원문의 추계 대목({pick['reply_date'][:4]}년 회답, {pick['closeness']}) ──\n{ex}\n  ── 끝 ──")
    return guides.strip_bills("\n".join(out)) if len(out) > 5 else ""


def schema_read() -> dict:
    b = _book()
    sit = {k: _enum(v) for k, v in b["slots"].items()}
    sit.update(existing_name=S, start=S)
    return _obj({"items": {"type": "array", "items": _obj({
        "item_id": S, "name": S, "program": S, "family": _enum(FAMILY), "change_kind": _enum(CHANGE_KIND), "payer_kind": _enum(PAYER_KIND),
        "clause": S, "quote": S, "summary": S, "change": _enum(b["change"]), "form": _enum(b["form"]),
        "situation": _obj(sit), "why": S})},
        "not_cash": {"type": "array", "items": _obj({"clause": S, "why": S})}})


READ = """당신은 국회예산정책처 비용추계 분석관을 돕습니다. 아래 의안에서 **현금지원 조문**(개인·가구·사업자에게 돈이나 돈과 같은 것을
주는 조문)을 모두 찾아, 항목마다 조문이 어떻게 생겼는지(상황)를 적으세요. 이 상황 칸으로 22대 국회예산정책처가 같은 상황을 어떻게
처리했는지 찾습니다. 그래서 **조문에 적힌 대로** 적는 것이 중요합니다. 추계할 수 있을지 같은 결론은 여기서 판단하지 않습니다.

무엇이 현금지원인가
- 넣는 것: 수당·지원금·보상금·위로금·장려금·격려금·포상금, 연금·급여(공적연금·사회보험 급여의 국고 부담 포함), 장학금·학비,
  보험료·이자 지원, 이용권·바우처·상품권·지역화폐, 생활안정자금, 현물이라도 개인에게 나눠 주는 것. 새로 주는 것뿐 아니라
  대상 확대·금액 인상·기간 연장·지급 요건 완화·지급 제한도 넣습니다.
- 빼는 것: 위원회 위원 참석수당, 공무원·직원 인건비·보수, 기관·단체 운영비 보조, 시설 지원, 조세·부담금 감면, 융자 원금.
  헷갈리게 생겼지만 뺀 조문은 not_cash에 이유와 함께 적습니다. 애매하면 넣고 why에 적습니다.

항목마다 적을 것
- item_id: "지원1", "지원2" … / name: 지원 이름(조문 표현 그대로) / clause: "안 제5조의2"처럼 조문 번호
- program: 제도의 공식 이름 하나(띄어쓰기 없이, 꾸밈말·법 이름 없이). 이미 있는 제도면 정부·법령이 쓰는 이름(기초연금, 아동수당,
  참전명예수당, 육아휴직급여, 구직급여, 국민연금출산크레딧처럼 세부 급여는 제도 이름 뒤에 붙임), 새 제도면 의안이 붙인 이름 그대로.
  22대 선례를 이 이름으로 먼저 찾습니다.
- family: 그 제도의 계열(같은 제도 선례가 없을 때 비슷한 구조의 제도를 이 계열에서 찾습니다)
- change_kind: 이 조문이 그 제도의 무엇을 바꾸는지 / payer_kind: 돈을 실제로 내는 곳(국가·지자체 예산인지, 기금·사회보험인지,
  공사·공단·사업자 같은 공공기관·민간인지)
- quote: 그 지원을 정한 조문 문장을 의안에서 글자 그대로 복사(개정 후 조문, 30자 이상)
- summary: 무엇이 누구에게 어떻게 바뀌는지 한두 문장(현행과 개정안의 차이가 드러나게)
- change: 바뀌는 것 / form: 지원 형태
- situation: 아래 칸을 조문에서 읽어 고릅니다.
  · mandatory: "지급한다·하여야 한다"는 의무, "할 수 있다"는 재량
  · target: 누가 받는지가 법에 다 적혔는지, 일부(소득기준·세부 요건 등)나 전부를 대통령령·부령·조례에 맡겼는지
  · amount: 금액·산식(비율·배수·정액)이 법에 있는지, 하위법령에 맡겼는지, "예산의 범위에서"인지, 아무 규정이 없는지
  · existing: 같은 지원이 이미 시행 중인지(현행 조문을 고치는 개정이면 대개 이쪽), 비슷한 사업만 있는지, 없는지.
    의안의 제안이유·신구조문대비표에서 읽고, 거기 없으면 널리 알려진 현행 제도일 때만 고르고 why에 적습니다. 모르면 "불명"
  · existing_name: 그 기존 제도·사업 이름(없으면 빈 문자열)
  · payer: 돈을 누가 내는지 / trigger: 요건만 맞으면 주는지, 신청·심사를 거치는지, 사건·피해가 생겨야 주는지, 선정·지정된 곳에 주는지
  · start: 시행일·지급 시작에 관한 부칙 문구(짧게, 없으면 빈 문자열)
- why: 칸을 그렇게 고른 근거가 되는 조문 표현을 짧게

같은 조문 안에 지원이 둘 이상이고 대상·금액이 따로 정해지면 항목을 나눕니다. 현금지원 조문이 없으면 items를 비웁니다.

=== 의안 ({title}) ===
{text}
"""


def _quoted(x: dict, flat: str) -> bool:
    return len(_flat(x["quote"])) >= 15 and _flat(x["quote"]) in flat


def check_read(ans: dict, operative: str) -> list[str]:
    flat, ids = _flat(operative), [x["item_id"] for x in ans["items"]]
    out = ["item_id가 겹침"] if len(set(ids)) != len(ids) else []
    return out + [f"[{x['item_id']}] quote가 의안에 글자 그대로 없음 “{x['quote'][:40]}”" for x in ans["items"]
                  if not _quoted(x, flat)]


def _flat(s: str) -> str:
    return re.sub(r"[\s“”\"'‘’…·ㆍ∙]", "", s or "")


def _same_answer(c: dict, mine: str) -> bool:
    """사례의 이유 원문이 이 의안 회답에 글자 그대로 있으면 같은 회답이다 — 같은 내용을 따로(나중에) 낸 의안의 회답은
    짝 의안(같은 날 회답)으로 잡히지 않아도 정답 문장과 같다(2207030 돌봄크레딧: 2025-06 회답 2209727의 이유가 정답 원문)."""
    q = _flat(re.sub(r"[\s.,()「」｢｣\-]", "", c.get("quote") or ""))
    return bool(mine and len(q) >= 40 and q in mine)


def pool(bill_no: str, cutoff: str, bill_name: str) -> list[dict]:
    """이 의안이 근거로 쓸 수 있는 사례: 이 의안 자신과 한 회답으로 묶인 짝 의안, 발의일 뒤 회답 중 이 의안 회답과 이유 원문이 같은 사례는 빼고
    (SAME_LAW가 꺼져 있으면 같은 의안명 의안도), 시점 통제 중이면 발의일 전 회답만. 이 의안의 회답이 없으면(새 의안) 앞의 둘은 거를 것이 없다."""
    own = "" if SAME_LAW else guidebook.norm_name(bill_name)
    mates = guidebook.companions(bill_no)
    mine = _flat(re.sub(r"[\s.,()「」｢｣\-]", "", _reply(bill_no)))
    # 발의일 전 회답은 같은 문장이어도 분석관이 볼 수 있던 선례다(같은 방법 문장을 되풀이해 씀) — 발의일 뒤 회답만 거른다
    return [c for c in _book()["cases"] if c["bill_no"] != bill_no and c["bill_no"] not in mates
            and not ((c["reply_date"] or "9999") >= cutoff and _same_answer(c, mine))
            and not (own and guidebook.norm_name(c["bill_name"]) == own)
            and (guidebook.TIMELESS or (c["reply_date"] and c["reply_date"] < cutoff))]


def _by_kind(cases: list[dict]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    for c in cases:
        out.setdefault(c["kind"], []).append(c)
    return out


def _kind_decision(cs: list[dict]) -> str:
    """한 종류 안에서 판정이 갈리면 많은 쪽, 같으면 가장 최근 회답."""
    n = Counter(c["decision"] for c in cs)
    best = max(n.values())
    return max((c for c in cs if n[c["decision"]] == best), key=lambda c: c["reply_date"])["decision"]


def group(item: dict, cases: list[dict]) -> dict:
    """상황 칸이 같은 사례 묶음과 판정 분포(종류 단위). 묶음이 작으면 칸을 뒤부터 풀어 넓히고, 어느 칸까지 맞췄는지 함께 돌려준다."""
    sit = item["situation"]
    keys, got = (), cases
    for chain in CHAIN:
        keys = tuple(k for k in chain if sit.get(k) not in (None, "불명"))
        got = [c for c in cases if all(c["situation"][k] == sit[k] for k in keys)]
        if len(_by_kind(got)) >= MIN_KINDS:
            break
    kinds = _by_kind(got)
    dist = Counter(_kind_decision(cs) for cs in kinds.values())
    return dict(slots=list(keys), n_cases=len(got), n_kinds=len(kinds), dist=dict(dist.most_common()),
                ids=[c["id"] for c in got])


def score(item: dict, c: dict) -> float:
    sit, cs = item["situation"], c["situation"]
    s = sum(w for k, w in WEIGHT.items() if sit.get(k) not in (None, "불명") and sit[k] == cs[k])
    s += 2 * (item["form"] == c["form"]) + (item["change"] == c["change"])
    name = _grams(f"{item['name']} {sit.get('existing_name', '')}")
    return s + 10 * _dice(name, c["_name"]) + 3 * _dice(item.get("_bill", set()), c["_bill"])


def candidates(item: dict, cases: list[dict], k: int = TOP_K) -> list[dict]:
    """가장 비슷한 사례 k건(종류마다 한 건). 판정이 한쪽뿐이면 반대쪽에서 가장 비슷한 사례를 섞어, 갈림 조건이 보이게 한다."""
    best: dict[int, tuple[float, dict]] = {}
    for c in cases:
        s = (score(item, c), c["reply_date"])
        if c["kind"] not in best or s > best[c["kind"]][0]:
            best[c["kind"]] = (s, c)
    ranked = [c for _, c in sorted(best.values(), key=lambda x: x[0], reverse=True)]
    # 같은 제도 선례를 먼저(같은 변경 → 이름이 가까운 순 → 최근 회답). 처리·산식이 다른 변형마다 한 건
    first = _variants([c for c in cases if same_program(item, c) >= SAME_PROGRAM], item)[:PROGRAM_SLOTS]
    held = {c["kind"] for c in first}
    k = max(k, len(first) + OTHER_SLOTS)
    if len(first) < 5 and item.get("family") and item["family"] != "기타":  # 비슷한 구조의 다른 제도
        fam: dict[int, tuple[tuple, dict]] = {}
        for c in cases:
            if c["kind"] not in held and c.get("family") == item["family"]:
                key = (c["change_kind"] == item.get("change_kind"), round(score(item, c) + 10 * program_sim(item.get("program", ""), c["program"]), 3),
                       c["reply_date"])
                if c["kind"] not in fam or key > fam[c["kind"]][0]:
                    fam[c["kind"]] = (key, c)
        first += [c for _, c in sorted(fam.values(), key=lambda x: x[0], reverse=True)][:FAMILY_SLOTS]
        held = {c["kind"] for c in first}
    ranked = [c for c in ranked if c["kind"] not in held]
    top, rest = first + ranked[:k - len(first)], ranked[k - len(first):k - len(first) + 40]
    for want in (True, False):  # 추계 쪽, 추계가 아닌 쪽
        need = 2 - sum((c["decision"] == "추계") == want for c in top)
        for c in [c for c in rest if (c["decision"] == "추계") == want][:max(0, need)]:
            others = [x for x in top if (x["decision"] == "추계") != want and x["kind"] not in held]
            if len(others) > 2 or (others and len([x for x in top if (x["decision"] == "추계") != want]) > 2):  # 많은 쪽의 맨 뒤 사례와 바꾼다
                top.remove(others[-1])
                top.append(c)
    return top


BROWSE_ON = os.environ.get("NABO_CASH_BROWSE", "1") == "1"
BROWSE_ADD = 3  # 항목마다 목록에서 더 골라 올 수 있는 선례 수
BROWSE = """당신은 국회예산정책처 비용추계 분석관을 돕습니다. 아래는 새 의안의 현금지원 항목과, 22대 국회예산정책처가 다룬 현금지원
선례의 한 줄 목록입니다. 항목마다 이미 가까운 후보는 따로 골라 두었습니다(목록에서 '후보'로 표시). 여기서는 **제도는 달라도 구조나
사정이 이 조문과 닮은 선례**를 목록에서 더 찾습니다. 찾을 것:
- 같은 종류의 돈을 같은 방식으로 주는 다른 제도(예: 휴업수당을 준 사용자에게 국가가 보전, 요금 감면분을 사업자와 분담)
- 추계할 수 있는지 가르는 사정이 같은 선례(예: 인원은 알지만 사람마다 다른 기간·등급 자료가 없음, 분담 비율을 대통령령에 맡김,
  기관이 대상자 자료를 가지고 있어 추계함)
- 이 조문과 처리가 반대일 수 있는 닮은 선례(추계한 것과 못 한 것 양쪽)
항목마다 0~{n}건만 고르고, 닮은 점이 분명하지 않으면 고르지 않습니다. 이미 후보인 것은 고르지 않습니다.
한국어로만 씁니다. items: item_id(그대로), adds[{{rid(목록의 R번호), why(무엇이 닮았는지 한 줄)}}].

=== 이 의안의 현금지원 항목 ===
{items}

=== 22대 선례 목록(R번호 · 제도 · 변경 · 처리 · 자료 사정 · 이유) ===
{rows}
"""


def schema_browse() -> dict:
    return _obj({"items": {"type": "array", "items": _obj({"item_id": S, "adds": {"type": "array", "items": _obj({"rid": S, "why": S})}})}})


def browse(gpt, read: dict, cases: list[dict], held: dict[str, set]) -> dict[str, list[dict]]:
    """제도 이름·상황 칸으로는 못 찾는 선례(닮은 점이 이유·구조에 있는 것)를 AI가 한 줄 목록을 훑어 골라 온다. 항목 id → 사례."""
    rows: dict[str, dict] = {}
    seen = set()
    for c in sorted(cases, key=lambda c: c["reply_date"], reverse=True):
        key = (c["program"] or c["kind"], c["decision"], c["change_kind"], c["data"])
        if key in seen or not (c["reason"] or c["formula"]):
            continue
        seen.add(key)
        rows[f"R{len(rows) + 1}"] = c
    cand = {i for ids in held.values() for i in ids}
    line = lambda r, c: guides.strip_bills(f"[{r}]{' 후보' if c['id'] in cand else ''} {c['program'] or c['name']} · {c['change_kind']} · {c['decision']} · {c['data']} · "
                                           f"{(c['reason'] or c['formula'])[:60]}")
    items = "\n".join(f"- [{it['item_id']}] {it['clause']} {it['name']}: {it['summary']} (제도: {it.get('program', '')} · 변경: {it.get('change_kind', '')} · "
                      f"돈 내는 곳: {it.get('payer_kind', '')})" for it in read["items"])
    ans, _ = gpt("cash_browse", BROWSE.format(n=BROWSE_ADD, items=items, rows="\n".join(line(r, c) for r, c in rows.items())), schema_browse())
    out: dict[str, list[dict]] = {}
    for x in ans.get("items") or []:
        got = [rows[a["rid"]] for a in x.get("adds") or [] if a.get("rid") in rows]
        out[x["item_id"]] = [c for c in got if c["id"] not in held.get(x["item_id"], set())][:BROWSE_ADD]
    return out


def _case_text(c: dict, n_kind: int) -> str:
    s = c["situation"]
    ex = s["existing"] + (f"({s['existing_name']})" if s.get("existing_name") else "")
    lines = [f"{c['bill_name']} · {c['clause']} · {c['name']} ({c['reply_date'][:4]}년 회답"
             + (f", 같은 내용 의안 {n_kind}건" if n_kind > 1 else "") + ")",
             f"  바뀌는 것: {c['change']} · 형태: {c['form']}"
             + (f" · 제도: {c['program']} · 변경: {c['change_kind']} · 돈 내는 곳: {c['payer_kind']} · 자료: {c['data']}" if c.get("program") else ""),
             f"  상황: {s['mandatory']} / {s['target']} / {s['amount']} / {ex} / {s['trigger']} / 재원 {s['payer']}",
             f"  판정: {c['decision']} — {c['reason']}"]
    if c["quote"]:
        lines.append(f"  이유 원문: “{c['quote']}”")
    if c["formula"]:
        lines.append(f"  산식: {c['formula']}")
    for v in c["variables"][:8]:
        src = ", ".join(x for x in (v["source_name"], v["base_year"]) if x)
        lines.append(f"  값 [{v['var']}] {v['value']} — {v['how']} [{v['source_type']}{': ' + src if src else ''}]"
                     + (f" “{v['quote'][:160]}”" if v["quote"] else ""))
    if c["decision"] == "추계" and (c["annual"] or c["total"]):
        lines.append(f"  기간·금액: {c['period']} · 연 {c['annual']} · 합계 {c['total']}")
    return guides.strip_bills("\n".join(lines))


def schema_judge() -> dict:
    b = _book()
    return _obj({"items": {"type": "array", "items": _obj({
        "item_id": S, "decision": _enum(DECISIONS), "reason": S,
        "picks": {"type": "array", "items": _obj({"cid": S, "closeness": _enum(CLOSE), "same": S, "diff": S, "quote": S})},
        "split": S, "confirm": {"type": "array", "items": S}, "formula": S,
        "variables": {"type": "array", "items": _obj({"var": _enum(b["var"]), "how": S, "source_type": _enum(b["source_type"]),
                                                      "source_name": S, "from_cid": S})},
        "why": S})}})


JUDGE = """당신은 국회예산정책처 비용추계 분석관을 돕습니다. 아래는 새 의안의 현금지원 항목과, 22대 국회예산정책처가 **같은 상황**의
조문을 어떻게 처리했는지(후보 사례)입니다. 항목마다 가장 비슷한 사례를 골라 그 처리를 따라 판정하고, 추계라면 그 사례의 산식과
값 출처를 따라 추계 계획을 적으세요. 분석관은 이 근거를 보고 초안을 믿을지 정합니다. 근거 없는 판단은 쓸모가 없습니다.

판정하는 순서
1. **가장 비슷한 사례 1~2건을 고릅니다.** 같은 제도·같은 바뀌는 것(예: 같은 수당의 배우자 승계, 같은 급여의 기간 연장)이 가장
   비슷하고, 그다음이 상황 칸(대상·금액이 법에 있는지, 기존 사업, 지급 방식)이 같은 다른 제도입니다. 분야만 같고 조문 형태가 다른
   사례는 비슷한 사례가 아닙니다. 억지로 고르지 않습니다 — 없으면 picks를 비우고 why에 적습니다.
2. **그 사례의 처리를 따릅니다.** 정말 같은 상황의 사례가 한쪽으로 처리됐으면 그대로 따릅니다.
3. **같은 상황인데 처리가 갈리면** 사례의 이유에서 갈림 조건을 찾습니다(예: 부처가 대상자 실적 자료를 냈는지, 대상 기준을 하위법령에
   맡겼는지, 사용 행태 변화를 예측할 수 있는지). 그 조건이 조문만으로 정해지면 그쪽을 따릅니다. 조문만으로 알 수 없으면(부처 자료 유무처럼)
   묶음 통계에서 우세한 쪽을 판정으로 하고, split에 갈림 조건을, confirm에 분석관이 부처에 확인할 사실을 적습니다.
4. 비슷한 사례가 없으면 묶음 통계에서 우세한 쪽을 따릅니다.
- 판정 보기: 추계 / 3호(기술적으로 추계 곤란) / 1호(연 10억원 미만) / 재정영향없음(기존 사업·예산으로 충당 등) /
  미대상(지출 감소·수입 증가만 있거나, 다른 의안에서 다루는 경우 등 비용추계 대상이 아님)

항목마다 적을 것
- decision, reason: 판정과 그 이유(1~2문장, 어느 사례의 어떤 처리를 따랐는지 드러나게)
- picks: 고른 사례마다 cid(C번호), closeness(같은 제도에서 같은 것을 바꾸는지 / 같은 제도지만 바꾸는 것이 다른지 / 다른 제도인데
  상황이 같은지 — 제도 이름이 비슷해 보여도 지급 근거·대상이 다르면 다른 제도입니다), same(이 조문과 같은 점), diff(다른 점, 없으면
  빈 문자열), quote(그 사례의 처리·이유가 적힌 문장을 후보 글에서 글자 그대로 복사, 8글자 이상). 처리가 이 판정과 다른 사례도 같은 상황이면
  골라 보여 줍니다(분석관이 다시 볼 곳). 최대 2건.
- split: 같은 상황에서 처리가 갈리는 조건과 이 조문이 어느 쪽인지(갈리지 않으면 빈 문자열)
- confirm: 판정이나 값을 확정하려면 확인해야 할 사실(없으면 빈 배열)
- formula: 추계일 때 산식(고른 사례의 산식 틀을 이 조문에 맞게). 추계가 아니면 빈 문자열
- variables: 추계일 때 값마다 한 줄 — var(값 종류), how(어떻게 정하는지), source_type·source_name(그 사례가 쓴 것과 같은 종류의
  자료: 통계·자료 이름까지), from_cid(그 방식을 따온 사례의 C번호, 없으면 빈 문자열). **값 자체는 적지 않습니다** — 다음 단계에서
  최신 자료로 채웁니다. 추계가 아니면 빈 배열
- why: 고른 이유·못 고른 이유를 짧게
- items에는 아래 항목마다 한 줄씩, item_id를 그대로 적습니다.

=== 이 의안의 현금지원 항목 ===
{items}

=== 후보 사례(22대 국회예산정책처 회답) ===
{cases}
"""


PROGRAM_RULES = """

=== 제도 우선 원칙(위 지침에 더해 지킵니다) ===
- 항목의 '후보'는 그 항목에 가장 가까운 사례이고, 다른 항목의 후보로 실린 사례도 이 항목과 같은 상황이면 고를 수 있습니다.
- 같은 제도 선례가 여러 건이면 처리나 산식 방식이 서로 다른 것입니다(예: 지급 시점에 주는 방식과 수급 시점에 연금액으로 반영하는 방식).
  이 조문이 어느 방식인지 조문에서 확인해 그 방식의 선례를 고릅니다.
- 후보 가운데 '제도'가 이 항목과 같은 것이 가장 강한 근거입니다. 같은 제도·같은 변경 선례가 있으면 그것을 먼저 고르고 그 처리와
  산식을 따릅니다. 같은 제도 선례가 없을 때만 다른 제도의 같은 상황 선례를 씁니다('제도 통계'가 같은 제도의 22대 처리 분포입니다).
- 돈 내는 곳이 '공공기관·민간 부담'이면 국가·지방자치단체의 재정이 아닐 수 있습니다. 같은 식으로 미대상·재정영향없음 처리한 선례가
  후보에 있는지 먼저 보고, 국가·지자체가 그 비용을 보전한다는 조문이 없으면 추계로 두지 않습니다.
- 대상자 수를 셀 공식 통계나 기존 지급 실적이 떠오르지 않는 새 지원은, 같은 상황 묶음에서 추계가 조금 우세하다는 이유만으로
  추계로 두지 않습니다. 후보의 '자료'가 '대상 통계 없음'인 선례와 사정이 같으면 3호로 두고 confirm에 어떤 통계가 있으면 추계할 수
  있는지 적습니다.
- 같은 내용이 다른 의안(짝 의안)에서 이미 추계되어 이 의안에서는 따로 셈하지 않는다고 처리한 선례가 있으면, 이 조문도 그런 관계인지
  (제안이유에 "○○법 개정안의 의결을 전제로" 같은 문구가 있는지) 보고 그렇다면 미대상으로 둡니다.
- 지금 하고 있는 사업을 법에 옮겨 적기만 하거나 현행 예산으로 충당된다고 처리한 선례가 있으면, 이 조문이 지급 대상·금액을 실제로
  늘리는지 봅니다. 늘리지 않으면 재정영향없음입니다.
- 표기: 기존 사업·예산으로 충당되어 추가 재정이 없으면 '재정영향없음', 국가·지방자치단체의 재정이 아니거나(다른 주체 부담) 다른 의안에서
  다루거나 지출이 줄기만 하면 '미대상'으로 통일합니다.
- 3호로 두는 항목도 formula에 "자료가 있으면 이렇게 추계한다"는 산식 틀을, variables에 그때 필요한 자료(값은 적지 않음)를 적습니다.
  국회예산정책처도 3호 항목에 현행 사업 현황과 추계가 어려운 이유를 함께 적습니다. 1호·재정영향없음·미대상은 비웁니다.
- 근거가 갈린다고 볼 일이 아니면 split은 비웁니다. 같은 제도 선례가 한쪽으로 처리됐으면 다른 제도의 반대 사례 때문에 갈림으로 적지 않습니다.
"""


def _group_line(g: dict) -> str:
    used = "·".join(LABEL[k] for k in g["slots"]) or "제한 없음"
    dist = " · ".join(f"{k} {v}종" for k, v in g["dist"].items())
    return f"22대에서 {used}이(가) 같은 지원 {g['n_kinds']}종(의안 항목 {g['n_cases']}건): {dist}"


def build(read: dict, bill_no: str, cutoff: str, bill_name: str, gpt=None) -> tuple[str, dict[str, dict], dict[str, dict]]:
    """판정 프롬프트, C번호 → 사례, 항목 id → 묶음 통계·후보 번호. gpt를 주면 이유·구조가 닮은 다른 제도 선례를 목록에서 더 골라 온다."""
    cases = pool(bill_no, cutoff, bill_name)
    law = guidebook.norm_name(bill_name)
    picked = {it["item_id"]: candidates(dict(it, _bill=_grams(_law(bill_name)), _law=law), cases) for it in read["items"]}
    more: dict[str, list[dict]] = {}
    if gpt and BROWSE_ON and read["items"]:
        try:
            more = browse(gpt, read, cases, {i: {c["id"] for c in cs} for i, cs in picked.items()})
        except Exception:  # 훑어보기가 실패해도 판정은 기존 후보로 진행한다
            more = {}
    kinds = Counter(c["kind"] for c in cases)
    bill = _grams(_law(bill_name))
    seen: dict[str, str] = {}
    by_cid: dict[str, dict] = {}
    info: dict[str, dict] = {}
    ilines, clines = [], []
    for it in read["items"]:
        it = dict(it, _bill=bill, _law=law)
        g = group(it, cases)
        cids = []
        for c in picked[it["item_id"]] + more.get(it["item_id"], []):
            if c["id"] not in seen:
                cid = f"C{len(seen) + 1}"
                seen[c["id"]] = cid
                by_cid[cid] = dict(case=c, text=_case_text(c, kinds[c["kind"]]))
                clines.append(f"[{cid}] {by_cid[cid]['text']}")
            cids.append(seen[c["id"]])
        ps, card = program_stat(it, cases), program_card(it, cases)
        info[it["item_id"]] = dict(group=g, cids=cids, program=ps, card=card, values=program_values(it, cases))
        s = it["situation"]
        ex = s["existing"] + (f"({s['existing_name']})" if s.get("existing_name") else "")
        ilines.append(f"- [{it['item_id']}] {it['clause']} {it['name']}: {it['summary']}\n  조문: “{it['quote'][:300]}”\n"
                      f"  바뀌는 것: {it['change']} · 형태: {it['form']}"
                      + (f" · 제도: {it['program']} · 변경: {it.get('change_kind', '')} · 돈 내는 곳: {it.get('payer_kind', '')}" if it.get("program") else "")
                      + f"\n  제도 통계: {_stat_line(ps)}\n"
                      + (f"  제도 카드(같은 제도를 22대가 다룬 방식):\n{_card_text(card)}\n" if card["estimated"] or card["not_estimated"] else "")
                      + f"  상황: {s['mandatory']} / {s['target']} / {s['amount']} / {ex} / {s['trigger']} / 재원 {s['payer']}\n"
                      f"  묶음 통계: {_group_line(g)}\n  후보: {', '.join(cids) or '(없음)'}")
    prompt = (JUDGE.format(items="\n".join(ilines), cases="\n\n".join(clines)) + PROGRAM_RULES) if read["items"] else ""
    return prompt, by_cid, info


def check_judge(ans: dict, by_cid: dict[str, dict], info: dict[str, dict]) -> list[str]:
    out = []
    got = [x["item_id"] for x in ans["items"]]
    out += [f"[{i}] 항목에 대한 줄이 없음(item_id 그대로)" for i in info if i not in got]
    for x in ans["items"]:
        if x["item_id"] not in info:
            out.append(f"[{x['item_id']}]는 위 항목 목록에 없음")
            continue
        tag, mine = f"[{x['item_id']}]", set(by_cid)  # 같은 의안의 다른 항목 후보도 고를 수 있다
        if len(x["picks"]) > 2:
            out.append(f"{tag} 사례는 1~2건만")
        for p in x["picks"]:
            if p["cid"] not in mine:
                out.append(f"{tag} {p['cid']}는 후보 사례에 없는 번호")
            elif len(_flat(p["quote"])) < 8 or _flat(p["quote"]) not in _flat(by_cid[p["cid"]]["text"]):
                out.append(f"{tag} {p['cid']} 인용이 후보 글에 글자 그대로 없음 “{p['quote'][:40]}”")
        if not x["reason"].strip():
            out.append(f"{tag} reason이 비어 있음")
        if x["decision"] == "추계":
            if not x["formula"].strip() or not x["variables"]:
                out.append(f"{tag} 추계인데 formula·variables가 비어 있음")
            out += [f"{tag} from_cid {v['from_cid']}는 후보 사례에 없는 번호" for v in x["variables"]
                    if v["from_cid"] and v["from_cid"] not in mine]
        elif x["decision"] != "3호" and (x["formula"].strip() or x["variables"]):
            out.append(f"{tag} 3호·추계가 아니면 formula·variables는 비움")
        else:  # 3호는 '자료가 생기면 이렇게 추계한다'는 틀을 적을 수 있다
            out += [f"{tag} from_cid {v['from_cid']}는 후보 사례에 없는 번호" for v in x["variables"]
                    if v["from_cid"] and v["from_cid"] not in mine]
    return out


def strength(decision: str, picks: list[dict], g: dict, prog: dict | None = None) -> tuple[str, str]:
    """근거가 얼마나 단단한지(분석관이 어디를 다시 볼지 정하도록): 같은 제도의 같은 변경 선례가 같은 처리면 '강함',
    다른 제도지만 같은 상황 묶음이 한쪽으로 처리됐으면 '보통', 선례끼리 갈리거나 선례가 없으면 '갈림'."""
    same = [p for p in picks if p["closeness"] == CLOSE[0]]
    if same and all(p["agrees"] for p in same):
        return "강함", "같은 제도에서 같은 것을 바꾼 22대 선례가 같은 처리"
    if same:
        return "갈림", "같은 제도에서 같은 것을 바꾼 22대 선례의 처리가 이 판정과 다름"
    # 같은 제도(바꾸는 것은 달라도)의 22대 처리가 한쪽이고 고른 선례도 같은 처리면 '보통' — 다른 제도의 반대 사례로 갈림이 되지 않게
    if prog and prog.get("n_kinds", 0) >= 2 and picks and all(p["agrees"] for p in picks):
        pshare = prog["dist"].get(decision, 0) / prog["n_kinds"]
        if pshare >= ONE_SIDED:
            return "보통", f"같은 제도의 22대 지원 {prog['n_kinds']}종 중 {pshare:.0%}가 같은 처리"
    share = g["dist"].get(decision, 0) / max(1, g["n_kinds"])
    if any(p["agrees"] for p in picks) and all(p["agrees"] for p in picks) and share >= ONE_SIDED:
        return "보통", f"같은 상황의 22대 지원 {g['n_kinds']}종 중 {share:.0%}가 같은 처리"
    if not picks:
        return "갈림", f"비슷한 22대 선례가 없음(같은 상황 묶음 {g['n_kinds']}종 중 {share:.0%}가 같은 처리)"
    if share >= ONE_SIDED:
        return "갈림", f"같은 상황의 22대 지원 {g['n_kinds']}종 중 {share:.0%}가 같은 처리지만, 더 가까운 선례가 다르게 처리함"
    return "갈림", f"같은 상황의 22대 선례가 갈림({g['n_kinds']}종 중 {share:.0%}가 같은 처리)"


def attach(read: dict, ans: dict, by_cid: dict[str, dict], info: dict[str, dict]) -> list[dict]:
    """화면·다음 단계용: 항목마다 상황·묶음 통계·판정·고른 선례(의안번호·의안명은 코드가 붙임)·산식·값 출처 계획."""
    judged = {x["item_id"]: x for x in ans["items"]}
    out = []
    for it in read["items"]:
        x, g = judged.get(it["item_id"]), info[it["item_id"]]["group"]
        row = dict(item_id=it["item_id"], name=it["name"], clause=it["clause"], quote=it["quote"], summary=it["summary"],
                   change=it["change"], form=it["form"], situation=it["situation"],
                   group={k: v for k, v in g.items() if k != "ids"} | {"text": _group_line(g)},
                   program=it.get("program", ""), change_kind=it.get("change_kind", ""), payer_kind=it.get("payer_kind", ""),
                   program_stat=dict(info[it["item_id"]].get("program") or {}, text=_stat_line(info[it["item_id"]]["program"]))
                   if info[it["item_id"]].get("program") else None, card=info[it["item_id"]].get("card"),
                   values=info[it["item_id"]].get("values") or [])
        if x:
            def ref(cid: str) -> dict | None:
                c = by_cid.get(cid, {}).get("case")
                return c and dict(bill_no=c["bill_no"], bill_name=c["bill_name"], reply_date=c["reply_date"], clause=c["clause"],
                                  name=c["name"], decision=c["decision"])
            picks = [dict(ref(p["cid"]), agrees=by_cid[p["cid"]]["case"]["decision"] == x["decision"],
                          closeness=p["closeness"], same=p["same"], diff=p["diff"], quote=p["quote"])
                     for p in x["picks"][:2] if p["cid"] in by_cid
                     and len(_flat(p["quote"])) >= 8 and _flat(p["quote"]) in _flat(by_cid[p["cid"]]["text"])]
            row["strength"], row["strength_why"] = strength(x["decision"], picks, g, info[it["item_id"]].get("program"))
            row.update(decision=x["decision"], reason=x["reason"], picks=picks, split=x["split"], confirm=x["confirm"],
                       formula=x["formula"], why=x["why"],
                       variables=[dict(var=v["var"], how=v["how"], source_type=v["source_type"], source_name=v["source_name"],
                                       source_case=ref(v["from_cid"])) for v in x["variables"]])
        out.append(row)
    return out


def run(gpt, text: str, operative: str, bill_no: str, cutoff: str, bill_name: str, log) -> dict:
    """현금지원 항목 읽기 → 같은 상황 선례 찾기 → 선례를 따라 판정. 검증을 끝내 못 넘은 인용은 그 줄만 버린다."""
    log("cash_basis", "running", "AI가 현금지원 조문의 상황(대상·금액·기존 사업·지급 방식)을 읽는 중", None)
    prompt = READ.format(title=bill_name, text=text)
    read, _ = gpt("cash_read", prompt, schema_read())
    if bad := check_read(read, operative):
        read, _ = gpt("cash_read", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + "\n".join(bad), schema_read())
        read["items"] = [x for x in read["items"] if _quoted(x, _flat(operative))]  # 조문을 못 댄 항목은 근거를 붙이지 않는다
    if not read["items"]:
        log("cash_basis", "done", "현금지원 조문 없음", dict(cash_basis=[], not_cash=read["not_cash"]))
        return dict(items=[], not_cash=read["not_cash"])
    log("cash_basis", "running", "제도는 달라도 구조·사정이 닮은 22대 선례를 목록에서 찾는 중", None)
    prompt, by_cid, info = build(read, bill_no, cutoff, bill_name, gpt)
    log("cash_basis", "running", f"현금지원 {len(read['items'])}개 항목마다 같은 상황의 22대 선례를 찾아 판정하는 중", None)
    ans, _ = gpt("cash_judge", prompt, schema_judge())
    if bad := check_judge(ans, by_cid, info):
        ans, _ = gpt("cash_judge", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + "\n".join(bad), schema_judge())
    out = attach(read, ans, by_cid, info)
    log("cash_basis", "done", f"현금지원 {len(out)}개 항목 · 추계 {sum(r.get('decision') == '추계' for r in out)}개 · 선례 "
        f"{sum(len(r.get('picks', [])) for r in out)}건(판정과 다른 선례 {sum(not p['agrees'] for r in out for p in r.get('picks', []))}건)",
        dict(cash_basis=out))
    return dict(items=out, not_cash=read["not_cash"])
