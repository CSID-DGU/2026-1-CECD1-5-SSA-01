"""비용추계 가이드북: 유형별 가이드(data/guides/*.json)를 장·절로 엮은 문서.

실무자가 목차를 보고 해당 장을 펴서 읽듯, AI가 의안 조문과 목차를 읽고 절을 고른다(guide_pick 단계).
어느 절을 실을지 글자 패턴(정규식·키워드)으로 정하지 않는다 — 코드는 고른 절을 그대로 렌더링만 한다.
위원회 장은 단계별(판정 → 인원 → 회의 → 단가 → 기간 → 총액·조직 → 증분·기준선 → 설치개수) 목차로 보여 주고, AI가 위원회마다
성격·조문 형태를 판단하면 그 성격의 '결정 순서' 절이 단계마다 붙는다. 고른 절은 단계 태그로 판정·계산 단계에 나눠 싣는다(라우팅).
켜기: NABO_GUIDEBOOK=1 (기본은 기존 guides.prompt_block 경로). 위원회 라우팅 끄기: NABO_GUIDE_ROUTE=0.
"""
from __future__ import annotations

import json
import re
import os

from backend.nabo_style import guides

ON = os.environ.get("NABO_GUIDEBOOK") == "1"
ROUTE = os.environ.get("NABO_GUIDE_ROUTE", "1") == "1"
# 판단 규칙은 시점과 무관하다: 22대 정답지에서 뽑은 규칙으로 21대 의안을 볼 때는 근거를 회답일로 자르지 않는다
# (이 의안 자신·같은 의안명 의안은 그래도 뺀다). 금액은 원장이 날짜로 따로 자른다.
TIMELESS = os.environ.get("NABO_GUIDE_TIMELESS") == "1"
OWN_MIN = 3  # 이 의안(또는 같은 의안명)의 정답지가 사례로 섞인 규칙은 다른 의안명 근거가 이만큼 남을 때만 싣는다

STAGES = ("판정", "인원", "회의", "단가", "기간", "총액·조직", "증분·기준선", "설치개수")
TYPES = {"정책심의·조정형": "중앙 정책·계획을 심의·조정·자문", "분쟁조정·심판·심사형": "신청·사건·건별 심사(분쟁조정·심판·인정·이의신청)",
         "후보추천·인사형": "임명 후보 추천, 인사·징계 심의", "조사·진상규명형": "사무처·조사관을 두는 한시 조사 기구",
         "상설 행정위원회형": "상임위원·사무처를 둔 독립 행정기관형", "기금·재정운용 심의형": "기금운용·재정 심의",
         "지방 위원회형": "시·도·시군구·교육청 단위 위원회(중앙 위원회의 지역판 포함)", "하위 기구형": "분과·소위·실무·전문위원회·조정부",
         "국회 위원회형": "국회 상임·특별위원회", "협의체·자문기구형": "위원회가 아닌 협의회·민관협의체·자문단·추진단", "기타": "위에 맞지 않음"}
FORMS = {"신설": "새로 둔다·둘 수 있다", "기존 확대·변경": "정수·구성·기능·심의대상·회의방식 변경, 격상·상임화·소속이관, 존속연장",
         "법률 이관·상향": "훈령·시행령·다른 법의 기구를 옮겨 오거나 법률로 올림", "하위 기구": "분과·소위·실무·전문위원회·조정부를 둠",
         "여러 곳 설치": "시·도·시군구·교육청·여러 기관마다 둠", "지원 조직": "사무국·사무처·지원단·추진단을 붙임",
         "한시·재설치": "한시 기구, 폐지·종료된 기구를 다시 둠"}
COMMITTEE_CHAPTERS = ("위원회", "위원회판정", "위원회수당", "위원회총액")
STEP_STAGES = {"판정": {"판정"}, "수당": {"인원", "회의", "단가", "기간", "증분·기준선", "설치개수"}, "총액": {"총액·조직"}}
ALWAYS_CALC = ("위원회.개요", "위원회.칸.", "위원회.단가")


OMNIBUS = re.compile(r"(조세특례제한법|지방세특례제한법|소득세법|법인세법|부가가치세법|지방세법|관세법|상속세및증여세법|"
                     r"종합부동산세법|개별소비세법|교통ㆍ에너지ㆍ환경세법|농어촌특별세법|교육세법|주세법)일부개정법률안")


def norm_name(name: str) -> str:
    """같은 의안명 비교용: 괄호(발의자 등)와 공백을 뺀다."""
    return re.sub(r"\s+", "", re.sub(r"\([^)]*\)", "", name or ""))


def _j(j: dict) -> list[str]:
    return guides._judgment(j, pitfalls=99)


def _kv(obj, indent: str = "  ") -> list[str]:
    """중첩 dict/list를 '- 키: 값' 줄로(가이드 원문 그대로, 요약하지 않는다)."""
    if isinstance(obj, dict):
        out = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                out += [f"{indent}- {k}:"] + _kv(v, indent + "  ")
            else:
                out.append(f"{indent}- {k}: {v}")
        return out
    if isinstance(obj, list):
        out = []
        for v in obj:
            out += _kv(v, indent) if isinstance(v, (dict, list)) else [f"{indent}- {v}"]
        return out
    return [f"{indent}{obj}"]


CARDS = guides.DIR / "guidebook_cards.json"  # 정답지 해체 카드의 규칙을 상황별 절로 묶은 것(사례마다 회답일)


def _cards() -> dict:
    return json.loads(CARDS.read_text(encoding="utf-8")) if CARDS.exists() else {}


_SAME = re.compile(r"[\d\s·ㆍ.,()「」｢｣『』“”\-–―~%]")


def companions(bill_no: str) -> set[str]:
    """한 회답으로 함께 추계한 짝 의안(같은 날 회답, 본문이 거의 같은 추계서 — 예: '8개 보훈관계법 개정안'을 묶은 회답).
    짝 의안의 정답지는 이 의안의 정답지와 같으므로 자기 자신처럼 뺀다. 이 의안의 회답이 없으면(새 의안) 빈 집합."""
    if bill_no in _COMP:
        return _COMP[bill_no]
    from difflib import SequenceMatcher
    from backend.nabo_style.committee_calc import _estimate_texts
    texts, out = _estimate_texts(), set()
    dates = _reply_dates()
    mine, day = texts.get(bill_no), dates.get(bill_no)
    if mine and day:
        a = _SAME.sub("", mine)[:3000]
        for other, d in dates.items():
            if other != bill_no and d == day and texts.get(other):
                b = _SAME.sub("", texts[other])[:3000]
                if SequenceMatcher(None, a, b, autojunk=False).quick_ratio() > 0.9 and \
                        SequenceMatcher(None, a, b, autojunk=False).ratio() > 0.85:
                    out.add(other)
    _COMP[bill_no] = out
    return out


_COMP: dict[str, set[str]] = {}


def _reply_dates() -> dict[str, str]:
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "generated" / "nabo_style" / "reply_dates.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


class _Basis:
    """규칙 근거를 이 의안 기준으로 거른다: 이 의안 자신·같은 의안명 의안·한 회답으로 묶인 짝 의안은 빼고,
    시점 통제 중이면 발의일 전 회답만."""

    def __init__(self, cards: dict, cutoff: str, skip: str, skip_name: str):
        name = norm_name(skip_name)
        # 세법 개정안은 의안명이 거의 같다(조세특례제한법 일부개정법률안 수백 건) — 이름이 같아도 다른 조문이라 같은 계열이 아니다
        name = "" if OMNIBUS.fullmatch(name) else name
        self.names, self.cutoff, self.skip, self.skip_name = cards.get("case_names", {}), cutoff, skip, name
        self.mates = companions(skip) if skip else set()

    def name(self, c: dict) -> str:
        return self.names.get(c["bill_no"], c["bill_no"])

    def own(self, c: dict) -> bool:
        return (c["bill_no"] == self.skip or c["bill_no"] in self.mates
                or bool(self.skip_name and self.name(c) == self.skip_name))

    def usable(self, cases: list[dict]) -> list[dict]:
        return [c for c in cases if not self.own(c) and (TIMELESS or c["reply"] < self.cutoff)]

    def kinds(self, cases: list[dict]) -> int:
        return len({self.name(c) for c in cases})

    def tag(self, cs: list[dict], co: list[dict]) -> str:
        n, m = len({c["bill_no"] for c in cs}), self.kinds(cs)
        t = "약한 근거 1건" if n == 1 else f"근거 {n}건" + (f"(의안명 {m}종)" if m < n else "")
        return t + (f", 반대 {len(co)}건" if co else "")


def kept_rules(rules: list[dict], basis: _Basis) -> list[tuple[dict, list[dict], list[dict]]]:
    """이 의안에 실을 규칙과 그 근거·반대 사례. 화면의 규칙 인용(web)도 같은 목록을 써서 번호가 AI가 읽은 것과 맞는다."""
    out = []
    for r in rules:
        if r.get("dropped"):
            continue  # 의미상 같은 상황에서 정답지 다수 판단과 갈려 뺀 규칙
        cs = basis.usable(r["cases"])
        if not cs:
            continue
        if any(basis.own(c) for c in r["cases"]) and basis.kinds(cs) < OWN_MIN:
            continue  # 이 의안 자신의 정답지가 섞여 쓰인 좁은 규칙은 통째로 뺀다(사례 수만 빼면 문장에 정답이 남는다)
        out.append((r, cs, basis.usable(r.get("counter", []))))
    return out


def _line(r: dict, cs: list[dict], co: list[dict], basis: _Basis, cond: str = "") -> list[str]:
    head = cond or f"{r['if']} → {r['then']}"
    notes = [r["note"]] if r.get("note") else []
    notes += r.get("add_notes", [])
    out = [f"  · {head} [{basis.tag(cs, co)}]" + (f" ({' / '.join(notes)})" if notes else "")]
    return out + ([f"    ↳ 고르는 법: {r['choose']}"] if r.get("choose") else [])


def _support(sup: dict | None, basis: _Basis, have: set[str]) -> str:
    """핵심 절(committee.json) 규칙 옆에 붙이는 전수 분석 근거(문서는 그대로 두고 근거만 덧붙인다)."""
    if not sup:
        return ""
    cs, co = basis.usable(sup.get("cases", [])), basis.usable(sup.get("counter", []))
    out = f" [22대 전수 대조 {basis.tag(cs, co)}]" if cs else ""
    if cs and not (any(basis.own(c) for c in sup.get("cases", [])) and basis.kinds(cs) < OWN_MIN):
        out += "".join(f" ({n})" for n in sup.get("add_notes", []))
    for n in sup.get("override_notes", []):  # 핵심 절 문장과 정답지 다수 판단이 갈린 곳: 이 안내가 우선
        out += f" ↳ 22대 전수 대조 다수 판단(이 안내가 위 문장보다 우선): {n}"
    for s in sup.get("narrow", []):
        if s["place"] in have:
            out += f" ↳ 22대 전수 대조로 조건을 좁힘: 「{s['cond']}」일 때의 규칙이고, 그 밖은 § {s['place']}"
    for s in sup.get("superseded", []):
        if s["place"] in have:
            out += f" ↳ 의미상 같은 상황에서 정답지 다수 판단이 다름: § {s['place']} 우선"
    return out


def _committee(cards: dict, basis: _Basis, have: set[str]) -> list[dict]:
    g = guides._load("committee")
    sup, routes = cards.get("core_support", {}), cards.get("routes", {})
    f, u = g["formula"], g["unit_cost_style"]
    out = [dict(id="위원회.개요", title="위원회·협의체 비용의 산식과 점검표", when=g["applies_when"],
                body=[f"■ 산식: {f['expression']}", f"■ 증원(기존 위원회 확대): {f['increment_rule']}",
                      f"■ 추계기간: {f['years']}", f"■ 물가: {f.get('indexing', '')}", "■ 기구별 구성요소:"]
                     + _kv(f["components"]) + ["■ 점검표:"] + [f"  - {c}" for c in g["checks"]])]
    for j in g["judgments"]:
        body = _j(j)
        for k in range(len(j["conditions"])):
            body[1 + k] += _support(sup.get(f"위원회.{j['id']}#{k}"), basis, have)
        out.append(dict(id=f"위원회.{j['id']}", title=j["question"], when=j["question"], body=body))
    for s in g["slots"]:
        body = [f"■ 칸 {s['slot']}({s.get('meaning', '')}) — 근거가 강한 순서"]
        body += [f"  {i + 1}) {o['source']}" + (f" — {o['how']}" if o.get("how") else "")
                 + _support(sup.get(f"위원회.칸.{s['slot']}#{i}"), basis, have) for i, o in enumerate(s.get("order", []))]
        if s.get("default"):
            body += ["  기본값:"] + _kv(s["default"], "    ")
        body += [f"  ! {p}" for p in s.get("pitfalls", [])]
        out.append(dict(id=f"위원회.칸.{s['slot']}", title=s.get("meaning", ""), when=f"위원회 {s.get('meaning', '')}을 정할 때", body=body))
    desk = u["by_desk"]
    body = [f"■ {u['rule']}" + _support(sup.get("위원회.단가#0"), basis, have),
            f"■ 소관 묶음별 지침 단가: {desk['rule']}" + _support(sup.get("위원회.단가#1"), basis, have)]
    body += [f"  - {'·'.join(d['committees'])}: {d['unit_won'] // 10000}만원({d['parts']}, 정답지 {d['support']})"
             + (f". {d['note']}" if d.get("note") else "") + _support(sup.get(f"위원회.단가#desk{k}"), basis, have)
             for k, d in enumerate(desk["desks"])]
    aff = u["by_affiliation"]
    body += [f"■ 소속별: {aff['rule']}"] + [f"  - {k} 소속 {v['n']}건 분포(만원: 건수) {v['dist']}" for k, v in aff.items() if isinstance(v, dict)]
    body += ["■ 소관 상임위원회별 실제 적용 단가 분포(만원: 건수):"]
    body += [f"  - {k}: {v['n']}건, 최빈 {v['mode']}만원({v['share']:.0%}), {v['dist']}" for k, v in u["by_committee"].items()]
    out.append(dict(id="위원회.단가", title="1회 단가를 고르는 순서와 소관·소속·회답 시기별 관행",
                    when="위원회 수당 1회 단가를 정할 때", body=body))
    for s in out:
        s["route"] = routes.get(s["id"])
    return out


def _orders(cards: dict) -> list[dict]:
    """단계별 결정 순서: 그 단계를 펴면 맨 앞에 읽고, 자세한 규칙은 순서가 가리키는 절에서 본다."""
    out = []
    for i, o in enumerate(cards.get("orders", [])):
        types = o.get("types") or ["전체"]
        title = f"결정 순서 — {o['stage']}" + ("" if types == ["전체"] else f"({'·'.join(types)})")
        body = ["■ 위에서부터 따라가고, 조건이 맞는 줄의 § 절에서 세부 규칙과 근거를 확인합니다."]
        body += [f"  {x.strip()}" for x in o["text"].splitlines() if x.strip()]
        out.append(dict(id=f"위원회.순서.{o['stage']}.{i + 1}", title=title, when=f"위원회 {o['stage']} 단계를 시작할 때", body=body,
                        route=dict(stages=[o["stage"]], types=types, forms=["전체"])))
    return out


def _judgment_guide(name: str, chapter: str) -> list[dict]:
    g = guides._load(name)
    return [dict(id=f"{chapter}.{j['id']}", title=j["question"], when=f"{g['applies_when']} — {j['question']}", body=_j(j))
            for j in g["judgments"]]


def _duty() -> list[dict]:
    g = guides._load("duty_clauses")
    body = [f"■ 원칙: {g.get('principle', '')}", "■ 판단 순서:"] + [f"  {q}" for q in g["decision_order"]]
    for b in g["branches"]:
        body += [f"■ 갈래 {b['id']}: {b['name']}"] + _kv({k: v for k, v in b.items() if k not in ("id", "name")})
    body += ["■ 소관 상임위원회별 표 기재 관행:"] + _kv(g["committee_style"])
    return [dict(id="책무.전체", title=g["title"], when=g["applies_when"], body=body)]


# 가이드북 규칙의 상당수는 국회예산정책처가 받은 부처 의견으로 갈린다(자체 수립 가능·기존 예산 충당 등). 이 시스템은 의견을 받기 전이다.
AGENCY_NOTE = ("가이드북 규칙 중 '부처가 …라는 의견을 냄'으로 갈리는 것은, 지금은 부처 의견을 받기 전입니다. "
               "의견이 없을 때의 규칙을 따르고, 부처 의견에 따라 판단이 바뀔 수 있으면 그 조건을 사유(why·reason)에 적습니다"
               "(예: 부처가 자체 수립 의견을 내면 미대상).")


def _card_sections(cutoff: str, skip: str, skip_name: str = "", cards: dict | None = None) -> list[dict]:
    """카드 절: 근거로 쓸 수 있는 사례만 남기고(이 의안 자신·같은 의안명 제외, 시점 통제 중이면 발의일 전 회답만),
    사례가 없어진 규칙·절은 뺀다."""
    cards = _cards() if cards is None else cards
    basis = _Basis(cards, cutoff, skip, skip_name)
    out = []
    for ch in cards.get("chapters", []):
        for s in ch["sections"]:
            body = [x for r, cs, co in kept_rules(s["rules"], basis) for x in _line(r, cs, co, basis)]
            if body:
                out.append(dict(id=s["id"], title=s["title"], when=s["when"], body=body, route=s.get("route")))
    return out


def _card_chapters() -> dict:
    return {ch["chapter"]: ch["chapter_title"] for ch in _cards().get("chapters", [])}


def sections(cutoff: str = "9999", skip: str = "", skip_name: str = "") -> list[dict]:
    cards = _cards()
    card = _card_sections(cutoff, skip, skip_name, cards)
    have = {s["id"] for s in card}
    return (_orders(cards) + _committee(cards, _Basis(cards, cutoff, skip, skip_name), have) + card + _duty()
            + _judgment_guide("benefit_procedures", "현금급여절차") + _judgment_guide("cash_frames", "현금지원계열"))


CHAPTERS = {"위원회": "위원회·협의체(설치·정수 확대·구성 변경·추천위원회·실무/분과위원회)",
            "책무": "제정안의 책무 조문", "현금급여절차": "현금급여 법안에 딸린 정형 절차 조문(현지조사·환수·지급수단·과태료·재원)",
            "현금지원계열": "현금지원 계열별 산식 틀(휴가급여·아동수당·보훈수당·기본소득·보상금 등)"}


def _chapters() -> dict:
    out = {"위원회": CHAPTERS["위원회"], **_card_chapters()}
    return out | {k: v for k, v in CHAPTERS.items() if k not in out}


STAGE_NOTE = {"판정": "추계할지·3호·재정영향없음·1호, 요인 표기, 수당 산식이냐 총액형이냐", "인원": "수당 받는 인원·민간 비율",
              "회의": "연 회의 수·서면/대면·건수 역산", "단가": "1회 지급액·안건검토비·여비", "기간": "추계기간·첫해·한시·존속",
              "총액·조직": "운영비 총액 준용, 사무국·상임위원·조사관 인건비, 기본경비·자산·공간",
              "증분·기준선": "기존 위원회 대비 늘어난 분만 세기", "설치개수": "지자체·기관 수를 곱하기, 설치 단위·시기"}
ROUTE_HEAD = ["[위원회] 위원회·협의체 — 위원회판정·위원회수당·위원회총액 장을 포함한 단계별 목차",
              "  의안이 위원회·심의회·협의회·협의체·추천위원회·분과·실무위원회·사무국을 새로 두거나 바꾸면 (1) committees 칸에 위원회마다",
              "  성격과 조문 형태를 적고, (2) 아래 단계별 목차에서 조문 상황에 실제로 해당하는 절을 picks에 고릅니다.",
              "  단계마다 '결정 순서' 절은 committees의 성격에 맞춰 자동으로 붙고, 산식·칸·단가 절은 계산 단계에서 늘 읽으므로 고르지 않습니다.",
              "  절 끝 〔성격 / 형태〕는 그 절이 쓰이는 위원회입니다(전체는 가리지 않음).",
              "  성격: " + " / ".join(f"{k}({v})" for k, v in TYPES.items()),
              "  형태: " + " / ".join(f"{k}({v})" for k, v in FORMS.items())]


def _route_tag(rt: dict) -> str:
    types, forms = rt.get("types") or ["전체"], rt.get("forms") or ["전체"]
    return "〔전체〕" if types == ["전체"] and forms == ["전체"] else f"〔{'·'.join(types)} / {'·'.join(forms)}〕"


def _committee_toc(secs: list[dict]) -> list[str]:
    """위원회 절을 처음 쓰이는 단계 아래에 모은다(결정 순서·늘 읽는 산식·칸·단가 절은 자동이라 뺀다)."""
    listed = [s for s in secs if s["id"].split(".")[0] in COMMITTEE_CHAPTERS and not s["id"].startswith(("위원회.순서.",) + ALWAYS_CALC)]
    first = lambda s: min((STAGES.index(x) for x in s["route"]["stages"] if x in STAGES), default=len(STAGES))  # noqa: E731
    lines = list(ROUTE_HEAD)
    for i, st in enumerate(STAGES):
        here = [s for s in listed if s.get("route") and first(s) == i]
        if here:
            lines.append(f"  ■ {st} 단계 — {STAGE_NOTE[st]}")
            lines += [f"    - {s['id']}: {s['title']}" + (f" — {s['when']}" if s["when"] != s["title"] else "")
                      + f" {_route_tag(s['route'])}" for s in here]
    if rest := [s for s in listed if not s.get("route") or first(s) == len(STAGES)]:
        lines.append("  ■ 그 밖의 위원회 절")
        lines += [f"    - {s['id']}: {s['title']}" for s in rest]
    return lines


def toc(cutoff: str = "9999", skip: str = "", skip_name: str = "") -> str:
    secs = sections(cutoff, skip, skip_name)
    lines = ["=== 비용추계 가이드북 목차 ==="]
    if ROUTE:
        lines += _committee_toc(secs)
    for ch, name in _chapters().items():
        if ROUTE and ch in COMMITTEE_CHAPTERS:
            continue
        lines.append(f"[{ch}] {name}")
        lines += [f"  - {s['id']}: {s['title']} — {s['when']}" if s["when"] != s["title"] else f"  - {s['id']}: {s['title']}"
                  for s in secs if s["id"].split(".")[0] == ch]
    return guides.strip_bills("\n".join(lines))


def _overrides() -> dict[str, list[str]]:
    """일반 위원회 규칙 → 그 규칙과 정답지가 갈려 사례 대조로 조건을 나눈 카드 절(guidebook_build conflicts)."""
    out: dict[str, list[str]] = {}
    for ch in _cards().get("chapters", []):
        for c in ch.get("resolved_conflicts", []):
            if c.get("to"):
                key = "위원회." + re.split(r"[\s·:(]", c["existing"].strip().removeprefix("위원회."))[0]
                out.setdefault(key, [])
                if c["to"] not in out[key]:
                    out[key].append(c["to"])
    return out


TAG_NOTE = ("(규칙 끝 [근거 n건(의안명 m종), 반대 k건]: 그 판단을 따른 국회예산정책처 회답 수, 같은 틀을 복사한 계열 의안을 의안명으로 묶은 수, "
            "같은 상황에서 다르게 판단한 회답 수. 반대가 적지 않으면 note와 '고르는 법'의 가르는 단서를 먼저 확인합니다.)")


def render(ids: list[str], bill_no: str = "", cutoff: str = "9999", bill_name: str = "") -> str:
    """고른 절을 원문 그대로. 이 의안 자신의 번호는 근거에서 빼고, 다른 의안 번호도 AI에게는 보내지 않는다.
    일반 규칙과 정답지가 갈려 조건을 나눈 절이 있으면 그 절을 일반 규칙 바로 뒤에 붙이고 우선한다고 적는다."""
    by = {s["id"]: s for s in sections(cutoff, bill_no, bill_name)}
    over = _overrides()
    want: list[str] = []
    for i in ids:
        want += [i] + [o for o in over.get(i, []) if o in by]
    want = list(dict.fromkeys(want))
    lines = []
    for i in want:
        if i in by:
            s = by[i]
            note = [o for o in over.get(i, []) if o in by]
            lines += [f"§ {s['id']} — {s['title']}"] + s["body"]
            lines += [f"  ↳ 이 일반 규칙과 정답지가 갈린 사례를 조건으로 나눈 절: {', '.join('§ ' + o for o in note)} — 조건이 맞으면 그 절이 우선"] if note else []
            lines += [""]
    text = "\n".join(lines) or "(고른 절 없음)"
    if "근거 " in text and ", 반대 " in text:
        text = TAG_NOTE + "\n" + text
    return guides.strip_bills(guides._hide(text, bill_no) if bill_no else text)


def chapter_ids(picks: list[str], chapters: tuple[str, ...], always: tuple[str, ...] = ()) -> list[str]:
    """여러 장에서 AI가 고른 절 + 그 장을 펴면 늘 읽는 절(예: 위원회 장의 산식·칸·단가)."""
    ids = [s["id"] for s in sections() if s["id"].split(".")[0] in chapters]
    base = [i for i in ids if any(i.startswith(a) for a in always)]
    return base + [p for p in picks if p in ids and p not in base]


def _fits(route: dict, profile: dict) -> bool:
    types, forms = set(route.get("types") or ["전체"]), set(route.get("forms") or ["전체"])
    return (("전체" in types or bool(types & set(profile.get("types") or []))) and
            ("전체" in forms or bool(forms & set(profile.get("forms") or []))))


def route(profiles: list[dict], secs: list[dict]) -> list[dict]:
    """위원회 성격·형태 → 그 태그가 붙은 절(단계 순서, 단계 안에서는 결정 순서 → 핵심 절 → 카드 절)."""
    order = {s: i for i, s in enumerate(STAGES)}
    hits = []
    for n, s in enumerate(secs):
        rt = s.get("route")
        if not rt or s["id"].split(".")[0] not in COMMITTEE_CHAPTERS:
            continue
        who = [p for p in profiles if _fits(rt, p)]
        if who:
            first = min(order.get(x, 99) for x in rt["stages"])
            kind = 0 if s["id"].startswith("위원회.순서.") else 1 if s["id"].startswith("위원회.") else 2
            hits.append(((first, kind, n), dict(section=s["id"], stages=list(rt["stages"]),
                                                clause=", ".join(dict.fromkeys(p.get("clause", "") for p in who)),
                                                why="라우팅: " + ", ".join(dict.fromkeys(p.get("name", "") for p in who)))))
    return [h for _, h in sorted(hits, key=lambda x: x[0])]


def for_step(picks: list[dict], step: str) -> list[str]:
    """단계별로 읽을 절. 라우팅된 위원회 절은 단계 태그로, AI가 목차에서 고른 절은 장으로 나눈다.
    step: 판정(1차 판정·사실 확인·방법 결정) / 수당(위원회 수당 산식 설계) / 총액(산식 틀·총액형 관행)."""
    stages, ids = STEP_STAGES[step], []
    for p in picks:
        sid = p["section"]
        ch = sid.split(".")[0]
        if "stages" in p:
            ok = bool(set(p["stages"]) & stages) and not (step == "판정" and sid.startswith(ALWAYS_CALC))
        elif step == "판정":
            ok = not sid.startswith(("위원회.칸.", "위원회.단가"))
        elif step == "수당":
            ok = ch in ("위원회", "위원회수당")
        else:
            ok = ch not in ("위원회", "위원회수당", "위원회판정", "책무")
        if ok:
            ids.append(sid)
    if step == "수당":
        base = [s["id"] for s in sections() if s["id"].startswith(ALWAYS_CALC)]
        ids = base + [i for i in ids if i not in base]
    return list(dict.fromkeys(ids))


PICK_PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 아래 의안을 추계하기 전에, 비용추계 가이드북 목차에서 이 의안에 읽어야 할 절을 고릅니다.

- 의안의 각 조문을 읽고, 조문이 실제로 그 절이 다루는 상황에 해당할 때만 고릅니다(단어가 겹친다는 이유만으로 고르지 않습니다).
- 고른 절마다 근거 조문(안 제○조)과 왜 해당하는지 한 문장을 적습니다.
- 해당하는 절이 없으면 빈 목록입니다.
- 위원회·협의체 조문이 있으면 committees 칸에도 적습니다: 의안이 두거나 바꾸는 위원회·협의체·하위 기구·지원 조직마다 한 줄(이름, 근거 조문,
  무엇을 하는 기구인지로 본 성격, 조문 형태, 그렇게 본 이유). 이름의 글자가 아니라 조문 내용(무엇을 심의·처리하는지, 어디에 두는지,
  새로 두는지·바꾸는지)으로 판단합니다. 본위원회에 분과·소위·실무·전문위원회가 딸리면 그 하위 기구도 따로 한 줄(성격에 하위 기구형,
  형태에 하위 기구), 사무국·사무처·지원단·추진단이 붙으면 본위원회 줄의 형태에 지원 조직을 넣습니다. 위원회 조문이 없으면 빈 목록입니다.

{toc}

=== 의안 원문 ===
{text}
"""

PICK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["picks", "committees"],
               "properties": {"picks": {"type": "array", "items": {
                   "type": "object", "additionalProperties": False, "required": ["section", "clause", "why"],
                   "properties": {"section": {"type": "string"}, "clause": {"type": "string"}, "why": {"type": "string"}}}},
                   "committees": {"type": "array", "items": {
                       "type": "object", "additionalProperties": False, "required": ["name", "clause", "types", "forms", "why"],
                       "properties": {"name": {"type": "string"}, "clause": {"type": "string"},
                                      "types": {"type": "array", "items": {"type": "string", "enum": list(TYPES)}},
                                      "forms": {"type": "array", "items": {"type": "string", "enum": list(FORMS)}},
                                      "why": {"type": "string"}}}}}}


def pick(text: str, gpt, cutoff: str = "9999", bill_no: str = "",
         bill_name: str = "") -> tuple[list[str], list[dict], list[dict]]:
    """AI가 목차에서 고른 절 + (라우팅 중이면) 위원회마다 판단한 성격·형태로 펼친 위원회 절, 그리고 그 위원회 판단."""
    ans, _ = gpt("guide_pick", PICK_PROMPT.format(toc=toc(cutoff, bill_no, bill_name), text=text[:60000]), PICK_SCHEMA)
    secs = sections(cutoff, bill_no, bill_name)
    valid = {s["id"] for s in secs}
    picks = [p for p in ans.get("picks", []) if p.get("section") in valid]
    profiles = [c for c in ans.get("committees", []) if c.get("types") and c.get("forms")] if ROUTE else []
    if ROUTE:  # 고른 위원회 절에는 단계 태그를 붙이고, 위원회 성격에 맞는 결정 순서 절을 단계마다 더한다
        tags = {x["id"]: x["route"] for x in secs if x.get("route") and x["id"].split(".")[0] in COMMITTEE_CHAPTERS}
        picks = [dict(p, stages=list(tags[p["section"]]["stages"])) if p["section"] in tags else p for p in picks]
        have = {p["section"] for p in picks}
        picks += [r for r in route(profiles, [x for x in secs if x["id"].startswith("위원회.순서.")]) if r["section"] not in have]
    return [p["section"] for p in picks], picks, profiles
