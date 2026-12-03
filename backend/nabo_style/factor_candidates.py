"""재정수반요인 후보 조문을 코드가 빠짐없이 뽑는다.

국회예산정책처 서식은 "재정수반요인이 있으면 추계 여부와 무관하게 모두 열거"한다. 선언적·노력 규정,
재량 지원, 특례까지 표에 적고 대부분은 3호(미추계)로 표시한다. AI가 굵직한 조문만 고르면 요인을 절반쯤
놓치므로(블라인드 30건: 74개 중 36개), 후보는 코드가 뽑고 AI는 후보마다 판단만 한다.

후보 종류(kind)와 실무 기본값
- 선언·노력: 책무·노력·시책 마련 → 기본 3호(선언적·권고적)
- 재량 지원: '지원/보조/출연할 수 있다', '둘 수 있다' → 대부분 3호, 유사사례가 있으면 추계
- 의무 사업: '하여야 한다', '둔다', '설립한다', '지급한다' → 추계 검토
- 조세·부담: 감면·공제·비과세·환급·면제·부담금
- 특례: 예비타당성조사 면제, 재산 평가·양여 특례 등
- 적용 범위: 적용예외에서 국가·공공기관을 빼는 등 공공부문 의무가 생기는 문구 수정
"""
from __future__ import annotations

import re

CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
ARTICLE = re.compile(r"제(\d+)조(?:의(\d+))?(?:\(([^()]{1,40})\))?")
TITLE_SKIP = re.compile(r"^(목적|정의|약칭|벌칙|과태료|양벌규정|벌칙적용에서공무원의제|비밀유지|비밀누설금지|청문"
                        r"|다른법률과의관계|적용례|시행일|경과조치|금지행위|명칭사용금지|유사명칭의사용금지)")
KINDS = [
    ("선언·노력", r"노력하여야|노력한다|시책을(마련|강구|수립)|강구하여야|책무|기여하여야|협력하여야"),
    ("조세·부담", r"감면|세액공제|소득공제|공제한다|비과세|과세특례|환급|면제한다|면제할수있|부담금|사용료|수수료|이행강제금"),
    ("특례", r"예비타당성조사|투자심사|지방채|양여|기부대양여|평가(방식|할때)|특례"),
    ("재량 지원", r"(지원|보조|출연|출자|융자|대부|보상|지급)(할|을할|하게할)수있|둘수있|설치(ㆍ|·|및)?운영할수있|구축(ㆍ|·)?운영할수있|실시할수있|지정할수있"),
    ("의무 사업", r"(지원|보조|출연|지급|보상|설치|운영|수립|시행|실시|조사|구축|양성|교육|점검|평가|통지|통보|공표|배치|진단)"
                 r"(ㆍ|·)?(하여야|한다\.|하여야한다)|둔다|두어야|설립한다|설치한다|부담한다|지급한다|"
                 r"(보상금|포상금|수당|급여|지원금|보조금)은[^.]{0,120}한다|지원한다|지원하고|지원하며|준용하여지원"),
]
PUBLIC_ACTOR = re.compile(r"국가|지방자치단체|정부|장관|청장|처장|시ㆍ도지사|시장ㆍ군수ㆍ구청장|시ㆍ도|위원회|위원장|공단|공사|"
                          r"진흥원|센터|국회의장|특별검사|법원|검사|사법경찰|국가보훈부|관리주체|공공기관|감독기관|교육시설의장|학교의장|"
                          r"교육감|기관의장|소방|경찰|교정|보건소|시설의장|관서의장|원장|소장|치료감호|교도소|구치소")
GENERIC_DUTY = re.compile(r"하여야한다|하여야하며|하여야하고|하도록하여야|임명한다|위촉한다|건설한다|추진한다|"
                          r"실시하며|실시한다|마다실시|지급하며|부담하며")
GENERIC_MAY = re.compile(r"할수있다|할수있으며|할수있고|하게할수있")
FISCAL_HINT = re.compile(r"예산|비용|경비|재정|국가|지방자치단체|정부|장관|청장|시ㆍ도지사|시장ㆍ군수ㆍ구청장|위원회|공단|진흥원|센터")
PUBLIC_SCOPE = re.compile(r"“[^”]*(공공기관|국가기관|지방자치단체)[^”]*”을“(?:(?!공공기관|국가기관|지방자치단체)[^”])*”")
PENALTY = re.compile(r"징역|벌금|과태료에처|과태료를부과")
NOT_OWN_DUTY = re.compile(r"[^.]{0,80}(령|규칙|조례|고시)으로정한다|[^.]{0,60}(따라야|응하여야|협조하여야)한다")
# a benefit article ('소득활동에따른노령연금액'): changing its wording changes what a public payer pays, even when the
# sentence names no public body (연금·급여 조문은 '…을 지급한다'만 있고 주체는 공단·기금)
BENEFIT_TITLE = re.compile(r"연금|급여|수당|보상금|지원금|장려금|보험료|급부|위로금|생계비")


HEADER = re.compile(r"제(\d+)조(?:의(\d+))?\(([^()]{1,40})\)")
TARGET = re.compile(r"제(\d+)조(?:의(\d+))?")
TITLE_HINT = re.compile(r"특례|지원|보상|보조|위원회|협의회|기금|출연|설치|설립|조사|계획|교육|평가|면제|감면|공제|비과세|"
                        r"수당|급여|지원금|센터|진흥원|공단|양성|시스템|정보체계|점검|진단|대부|융자|배치|운영")
# where a written-out article ends and the next amendment instruction starts
INSTR_START = re.compile(r"(?<=다\.)(?=제\d+조(?:의\d+)?(?:제\d+항|제\d+호)*(?:중|에제|에다음|를|을|의제목|각호외|전단|후단|단서|제목)|부칙|법률제\d+호)")
# '부칙 제2항(유효기간) 중 “2026년”을 “2035년”으로': a special law's sunset moved → its organisation keeps running
SUNSET = re.compile(r"부칙(제\d+조)?(제\d+항)?(\(유효기간\))?중“\d{4}년[^”]*”을“\d{4}년[^”]*”|유효기간[^.]{0,30}“\d{4}년")
# a quoted number/period/year in the law is replaced by another: “1년”→“2년”, “2025년”→“2030년”, “30일”→“60일”
NUMBER_CHANGE = re.compile(r"“[^”]{0,30}\d[\d,.]*(년|개월|월|일|세|명|회|배|퍼센트|%|분의\d+|만원|원|시간)[^”]{0,20}”을(각각)?“[^”]{0,30}\d")
YEAR_CHANGE = re.compile(r"“\d{4}년[^”]{0,12}”을(각각)?“\d{4}년")
SCHEDULE = re.compile(r"별표\d*(의\d+)?[^.]{0,40}(신설|다음과같이)")
TAX_LAW = re.compile(r"^(호)?[^.]{0,30}(세법|조세특례제한법|관세법|지방세특례제한법|지방세법|국세기본법|교육세법|농어촌특별세법)일부를")
DEADLINE = re.compile(r"“\d{4}년\d{1,2}월\d{1,2}일”을(각각)?“\d{4}년\d{1,2}월\d{1,2}일”")


def _art(m: re.Match) -> str:
    return f"제{m.group(1)}조" + (f"의{m.group(2)}" if m.group(2) else "")


def _units(operative: str) -> list[tuple[str, str, str]]:
    """(조, 조제목, 문장) units.

    Articles written out in full ('제N조(제목) ① …') are split at their paragraph numbers. Amendment
    instructions ('제N조제M항중 “…”을 “…”로 한다.') belong to the article they amend — the first article
    named in the instruction — not to articles merely cited inside the new wording."""
    flat = re.sub(r"-\d+-", "", re.sub(r"\s+", "", operative))
    # a written-out article follows a sentence end or a list item; a citation follows a law name or a particle
    # ('「형법」 … 죄 중 제338조(강도살인ㆍ치사)와 제339조(강도강간)')
    def cited(h: re.Match) -> bool:
        before = flat[max(0, h.start() - 2):h.start()]
        return bool(before) and (before[-1] in "」와과및중는에의을를로서" or before in ("또는", "부터", "까지"))
    heads = [h for h in HEADER.finditer(flat) if not cited(h)]
    spans, cursor = [], 0
    for i, h in enumerate(heads):
        if h.start() < cursor:
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(flat)
        cut = INSTR_START.search(flat, h.end(), end)
        art_end = cut.start() if cut else end
        spans.append(("instr", flat[cursor:h.start()]))
        spans.append(("article", flat[h.start():art_end]))
        if cut:  # the rest up to the next written-out article is amendment instructions
            spans.append(("instr", flat[art_end:end]))
        cursor = end
    spans.append(("instr", flat[cursor:]))
    out = []
    for kind, text in spans:
        if not text:
            continue
        if kind == "article":
            h = HEADER.match(text)
            body = text[h.end():]
            for p in re.split(f"(?=[{CIRCLED}])", body) or [body]:
                if len(p) >= 8:
                    out.append((_art(h), h.group(3), p[:400]))
            if len(body) < 8:
                out.append((_art(h), h.group(3), body))
            continue
        last = None
        for sent in re.split(r"(?<=한다)\.|(?<=로한다)\.|(?<=하고),(?=제\d+조)|(?<=하며),(?=제\d+조)", text):
            if SCHEDULE.search(sent) and not TARGET.search(sent[:20]):
                out.append(("별표", "별표", sent[:400]))
                continue
            if SUNSET.search(sent):  # sunset extension of the law itself, wherever the instruction sits
                out.append(("부칙(유효기간)", "유효기간", sent[:400]))
                continue
            # an instruction names its article at the start ('제14조제8항중 …', '법률 제7271호 … 제14조의5를 …');
            # anything else ('⑦ … 둔다.', '다만, 「형법」 제338조 …') continues the previous article
            m = TARGET.match(sent) or (re.match(r"법률제\d+호", sent) and TARGET.search(sent, 8))
            target = _art(m) if m else last
            if target and len(sent) >= 8:
                out.append((target, "", sent[:400]))
            last = target or last
    return out


PRIORITY = {"의무 사업": 5, "조세·부담": 4, "재량 지원": 3, "적용 범위": 3, "특례": 2, "선언·노력": 1}


def candidates(operative: str) -> list[dict]:
    """One candidate per article; its kind is the most consequential kind found in any of its paragraphs."""
    by_art: dict[str, dict] = {}
    tax = bool(TAX_LAW.search(re.sub(r"\s+", "", operative)[:200]))
    units = _units(operative)
    # an amendment instruction ('제63조의2각호외의부분전단중 “…”을 “…”으로') carries no title; the 신·구조문대비표
    # prints it ('제63조의2(소득활동에따른노령연금액)') — the same article's title is used for both
    titles = {}
    for art, title, _ in units:
        titles.setdefault(art, title) if title else None
    for art, title, text in units:
        title = title or titles.get(art, "")
        flat_title = re.sub(r"[\sㆍ·]", "", title or "")
        if flat_title and (TITLE_SKIP.match(flat_title) or re.search(r"경과조치|적용례|시행일$", flat_title)):
            continue
        if PENALTY.search(text) and not re.search(r"지원|보조|지급", text):
            continue
        kinds = [k for k, pat in KINDS if re.search(pat, text)]
        if PUBLIC_SCOPE.search(text):
            kinds.append("적용 범위")
        if YEAR_CHANGE.search(text) or NUMBER_CHANGE.search(text):
            kinds.append("조세·부담" if tax else "의무 사업")  # 기한·기간·금액·인원 등 수치 변경
        if tax and art.startswith("제"):
            kinds.append("조세·부담")  # 세법은 대상·요건만 바꿔도 세수가 변함
        if SCHEDULE.search(text):
            kinds.append("의무 사업")  # 별표로 기관·구역·정원 등을 신설
        if SUNSET.search(text):
            kinds.append("의무 사업")  # 한시법 유효기간 연장: 사업단·조직 운영 연장 비용
        if DEADLINE.search(text):
            kinds.append("조세·부담")  # 적용기한 연장 (조세특례·감면 일몰 연장)
        if re.search(r"특례", title):
            kinds.append("특례")
        if not kinds and title and TITLE_HINT.search(title):
            # '…은 보건복지부령으로 정한다'(위임)·'요청받은 자는 이에 따라야 한다'(상대방 의무)는 공공 주체의 사업 의무가 아님
            own = NOT_OWN_DUTY.sub("", text)
            kinds.append("의무 사업" if re.search(r"하여야|한다", own) else "재량 지원")
        if not kinds and PUBLIC_ACTOR.search(text):  # a public body must / may do something new
            if GENERIC_DUTY.search(text):
                kinds.append("의무 사업")
            elif GENERIC_MAY.search(text):
                kinds.append("재량 지원")
        public = FISCAL_HINT.search(text + title) or PUBLIC_ACTOR.search(text) or BENEFIT_TITLE.search(title)
        if not kinds or not public and "조세·부담" not in kinds and not SUNSET.search(text) \
                and not SCHEDULE.search(text) and not NUMBER_CHANGE.search(text):
            continue
        kind = max(kinds, key=PRIORITY.get)
        if re.search(r"특례", title) and not re.search(r"감면|공제|과세|세액|환급|조세", title + text):
            kind = "특례"  # 예비타당성조사·투자심사 면제, 재산 평가·양여 특례: not a tax item
        c = by_art.setdefault(art, dict(article=art, title=title, kind=kind, kinds=set(), text=text[:200]))
        c["kinds"].update(kinds)
        if PRIORITY[kind] > PRIORITY[c["kind"]] and c["kind"] != "특례":
            c["kind"], c["text"] = kind, text[:200]
        if title and not c["title"]:
            c["title"] = title
    return [dict(c, kinds=sorted(c["kinds"])) for c in by_art.values()]


def amended_articles(operative: str) -> list[str]:
    """개정 지시문·조문이 손대는 본칙 조 번호(나온 순서). 후보 판별과 달리 재정 낱말을 따지지 않는다 —
    현행 전문을 붙일 조를 고르는 데만 쓴다(부칙의 시행일·적용례·경과조치는 뺀다)."""
    out = []
    for art, title, _ in _units(operative):
        flat = re.sub(r"[\sㆍ·]", "", title or "")
        if not art.startswith("제") or re.search(r"시행일|적용례|경과조치|유효기간|다른법률의개정", flat):
            continue
        out.append(art)
    return list(dict.fromkeys(out))


def prompt_block(cands: list[dict]) -> str:
    if not cands:
        return "(코드가 찾은 후보 조문 없음)"
    # numbers and titles only: the text snippet could come from the 현행 column of the 대비표 and mislead
    return "\n".join(f"- {c['article']}({c['title'] or '조제목 없음'}) [{c['kind']}]" for c in cands)
