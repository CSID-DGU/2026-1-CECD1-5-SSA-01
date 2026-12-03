"""비슷한 조문에 대한 국회예산정책처의 실제 판단 사례를 찾는다 (회답 유형 판정의 근거).

사례집(research/casebook.py)에서 대상 의안 조문과 글자 2-gram이 많이 겹치는 재정수반요인을 고른다.
원장과 같은 규칙: 발의일 이전에 회답된 사례만, 대상 의안 자신의 회답은 제외.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from backend.erce_web.config import GENERATED_DIR

CASEBOOK = GENERATED_DIR / "nabo_style" / "casebook.jsonl"
CORPUS = GENERATED_DIR / "assembly_22_triage" / "corpus.jsonl"
FAMILY_MIN = 0.17  # cosine of 제안이유 3-grams; same-series bills score 0.17~0.7, unrelated ones about 0.1
ARTICLE = re.compile(r"제\d+조(?:의\d+)?\(([^()]{1,40})\)")
STOP = {"국가", "지방", "방자", "자치", "치단", "단체", "체는", "장관", "관은", "있다", "한다", "하여", "여야", "야한",
        "에따", "따라", "라필", "필요", "요한", "대통", "통령", "령으", "으로", "로정", "정하", "하는", "는바", "바에", "이법"}


GENERIC = re.compile(r"^(목적|정의|기본이념|다른법률과의관계|벌칙|과태료|양벌규정|시행일|청문|비밀유지|비밀누설금지"
                     r"|권한의위임|권한의위임[ㆍ·및]?위탁|업무의위탁|벌칙적용에서공무원의제|적용범위|적용례|경과조치|"
                     r"국가와지방자치단체의책무|국가등의책무|국가및지방자치단체의책무|금지행위|준용|약칭)")


def _generic(title: str) -> bool:
    return bool(GENERIC.match(re.sub(r"[\s·ㆍ]", "", title)))


def _grams(text: str) -> frozenset[str]:
    flat = re.sub(r"[^가-힣A-Za-z0-9]", "", text)
    return frozenset(g for g in (flat[i:i + 2] for i in range(len(flat) - 1)) if g not in STOP)


STATEMENT_REASONS = Path(__file__).with_name("data") / "statement_reasons.json"


def _clause_reason(r: dict, picked: dict) -> str:
    """미첨부 행의 사유: 상세 사유 전체에서 이 조문의 근거로 골라 원문 대조한 문장이 있으면 그것(앞부분 의안 소개 대신)."""
    hit = picked.get(r["bill_no"], {}).get(r["clause"])
    return hit["quote"] if hit else r.get("reason") or ""


@lru_cache(maxsize=1)
def _book() -> tuple[tuple[dict, frozenset, frozenset], ...]:
    if not CASEBOOK.exists():
        return ()
    picked = json.loads(STATEMENT_REASONS.read_text(encoding="utf-8")) if STATEMENT_REASONS.exists() else {}
    rows = []
    for line in CASEBOOK.open(encoding="utf-8"):
        r = json.loads(line)
        if "statement" in r:
            r["reason"] = _clause_reason(r, picked)
            del r["statement"]
        rows.append(r)
    return tuple((r, _grams(r["title"]), _grams(r["title"] + r["content"][:120])) for r in rows)


def _chunks(operative: str) -> list[tuple[str, str]]:
    """(조제목, 본문) per article that the bill writes out; amendments without a title fall back to sentences."""
    marks = list(ARTICLE.finditer(operative))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(operative)
        out.append((m.group(1), operative[m.end():min(end, m.end() + 300)]))
    if not out:
        out = [("", s[:300]) for s in re.split(r"(?<=다)\.", operative) if len(s) > 20]
    return out


def law_name(bill_name: str) -> str:
    """'참전유공자 예우 및 단체설립에 관한 법률 일부개정법률안' → '참전유공자예우및단체설립에관한법률'."""
    flat = re.sub(r"\s+", "", bill_name or "")
    return re.sub(r"(일부개정|전부개정|폐지)?법률안$|안$", "", flat)


def _purpose(text: str) -> str:
    flat = re.sub(r"\s+", "", text or "")
    at = flat.find("제안이유")
    return (flat[at + 4:] if at >= 0 else flat).split("법률제", 1)[0][:1200]


def _tri(text: str) -> Counter:
    return Counter(text[i:i + 3] for i in range(len(text) - 2))


@lru_cache(maxsize=1)
def _purposes() -> tuple[dict[str, dict[str, float]], Counter, int]:
    """tf-idf vectors of each answered bill's 제안이유 (3-grams), for finding same-series bills by content."""
    raw = {}
    if CORPUS.exists():
        for line in CORPUS.open(encoding="utf-8"):
            d = json.loads(line)
            raw[d["bill_no"]] = _tri(_purpose(d.get("bill_text")))
    df = Counter(g for c in raw.values() for g in c)
    return {b: _unit(c, df, len(raw)) for b, c in raw.items()}, df, len(raw)


def _unit(c: Counter, df: Counter, n: int) -> dict[str, float]:
    v = {g: x * math.log(n / (1 + df[g])) for g, x in c.items()}
    norm = math.sqrt(sum(x * x for x in v.values())) or 1
    return {g: x / norm for g, x in v.items()}


def family_bills(raw: str, bill_no: str, cutoff: str, skip: set[str] = frozenset(), k: int = 2) -> list[str]:
    """Earlier bills whose 제안이유 reads like this one although the name differs (같은 계열: 종로구 소상공인
    피해지원법 → 광화문 피해주민 지원법). Name twins are found by twin_bills; these are weaker evidence."""
    vecs, df, n = _purposes()
    if not vecs:
        return []
    want = _unit(_tri(_purpose(raw)), df, n)
    replied = {r["bill_no"]: r["reply_date"] for r, _, _ in _book() if r.get("reply_date")}
    scored = []
    for b, v in vecs.items():
        if b == bill_no or b in skip or not replied.get(b) or replied[b] >= cutoff:
            continue
        small, big = (want, v) if len(want) < len(v) else (v, want)
        sim = sum(x * big.get(g, 0) for g, x in small.items())
        if sim >= FAMILY_MIN:
            scored.append((sim, b))
    return [b for _, b in sorted(scored, reverse=True)[:k]]


def find(operative: str, cutoff: str, bill_no: str, k: int = 16, per_article: int = 2,
         bill_name: str = "", raw: str = "") -> list[dict]:
    """For each article of the bill, the most similar past factor decisions (발의일 이전 회답, 자기 의안 제외).

    NABO judges amendments of the same law consistently, so precedents on the same law get a bonus."""
    same_law = law_name(bill_name)
    pool = [(r, tg, cg) for r, tg, cg in _book()
            if r["bill_no"] != bill_no and r.get("reply_date") and r["reply_date"] < cutoff and not _generic(r["title"])]
    picks: list[tuple[float, dict]] = []
    used: set[tuple[str, str]] = set()
    for title, body in _chunks(re.sub(r"\s+", "", operative)):
        if title and _generic(title):
            continue
        t_g, c_g = _grams(title), _grams(title + body)
        if len(c_g) < 3:
            continue
        best = []
        for r, tg, cg in pool:
            title_sim = len(t_g & tg) / len(t_g | tg) if t_g and tg else 0.0
            body_sim = len(c_g & cg) / (len(cg) or 1)
            score = 0.6 * title_sim + 0.4 * body_sim if t_g else body_sim
            if same_law and law_name(r["bill_name"]) == same_law:
                score += 0.2
            if score >= 0.3:
                best.append((score, r))
        best.sort(key=lambda x: (-x[0], x[1]["reply_date"]))
        n = 0
        for score, r in best:
            key = (r["bill_no"], r["clause"])
            if key in used:
                continue
            used.add(key)
            picks.append((score, dict(r, matched_title=title, score=round(score, 3))))
            n += 1
            if n == per_article:
                break
    picks.sort(key=lambda x: -x[0])
    out = [r for _, r in picks[:k]]
    # a same-topic earlier bill is the strongest precedent: NABO judges it the same way, so show all its rows
    twins = twin_bills(bill_name, bill_no, cutoff, operative)
    for fb in (family_bills(raw, bill_no, cutoff, set(twins)) if raw else []):
        out = [dict(r, family=True) for r, _, _ in _book() if r["bill_no"] == fb] + [r for r in out if r["bill_no"] != fb]
    for tb in twins:
        out = [dict(r, twin=True) for r, _, _ in _book() if r["bill_no"] == tb] + [r for r in out if r["bill_no"] != tb]
    if LAW_CHECK and same_law:  # a same-law precedent decided before its article was reworded is marked, not hidden
        out = [dict(r, law_changed=True) if law_name(r["bill_name"]) == same_law
               and _law_changed(bill_name, r["clause"], r.get("propose_date") or r["reply_date"], cutoff) else r
               for r in out]
    return out


def _name_grams(bill_name: str) -> frozenset[str]:
    core = re.sub(r"에관한|법률|특별법|기본법|및|등|의", "", law_name(bill_name))
    return frozenset(core[i:i + 2] for i in range(len(core) - 1))


def twin_bills(bill_name: str, bill_no: str, cutoff: str, operative: str = "", k: int = 2, min_sim: float = 0.45,
               min_shared: int = 3) -> list[str]:
    """Most recent earlier bills on the same topic answered before the cutoff: nearly the same name AND
    at least `min_shared` article titles in common (name alone pairs 노인복지법 with 장애인복지법)."""
    want = _name_grams(bill_name)
    if len(want) < 3:
        return []
    titles = [_grams(t) for t, _ in _chunks(re.sub(r"\s+", "", operative)) if t and not _generic(t)]
    by_bill: dict[str, list] = {}
    for r, tg, _ in _book():
        b = r["bill_no"]
        if b != bill_no and r.get("reply_date") and r["reply_date"] < cutoff:
            by_bill.setdefault(b, []).append((r, tg))
    seen: dict[str, str] = {}
    for b, rows in by_bill.items():
        g = _name_grams(rows[0][0]["bill_name"])
        if not g or len(want & g) / len(want | g) < min_sim:
            continue
        shared = sum(1 for t in titles if any(tg and len(t & tg) / len(t | tg) >= 0.5 for _, tg in rows))
        if shared >= min(min_shared, len(rows)):
            seen[b] = rows[0][0]["reply_date"]
    return sorted(seen, key=lambda b: seen[b], reverse=True)[:k]


def prompt_block(cases: list[dict]) -> str:
    if not cases:
        return "(발의일 이전 회답 중 비슷한 조문 사례 없음)"
    lines = []
    for c in cases:
        reason = re.sub(r"^[◦❑·\-–―\s]*", "", re.sub(r"(제3호:)?의안의내용이선언적[·ㆍ]권고적인형식으로규정되는등기술적으로추계가어려운경우", "", c["reason"]))[:150]
        basis = f" ⇒ 근거: {', '.join(c['basis'])}" if c.get("basis") else ""
        tag = ("[같은 주제 이전 의안] " if c.get("twin") else "[같은 계열 이전 의안] " if c.get("family") else "") \
            + ("[현행 조문 변경 전 — 따르지 말 것] " if c.get("law_changed") else "")
        lines.append(f"- {tag}[{c['decision']}] 제{c['clause'].lstrip('제')}({c['title']}) · "
                     f"{'의무' if c['mandatory'] else '재량' if c['mandatory'] is False else '?'} · "
                     f"{c['bill_name']}({c['bill_no']}, 회답 {c['reply_date']}) — {c['content'][:80]}{basis}"
                     + (f" · 사유: {reason}" if reason else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------- 틀렸던 판단의 교훈

LESSONS = Path(__file__).with_name("data") / "lessons.json"


@lru_cache(maxsize=1)
def _lessons() -> tuple[dict, ...]:
    if not LESSONS.exists():
        return ()
    path = CASEBOOK.with_name("reply_dates.json")
    replied = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return tuple(dict(x, reply_date=replied.get(x["bill_no"]), _g=_grams(x["title"] + x["condition"]))
                 for x in json.loads(LESSONS.read_text(encoding="utf-8")))


def lessons_for(operative: str, cutoff: str, bill_no: str, k: int = 6) -> list[dict]:
    """Lessons from bills we judged wrong whose clause type or wording matches this bill (발의일 이전 회답만)."""
    chunks = [(t, _grams(t + b)) for t, b in _chunks(re.sub(r"\s+", "", operative)) if not (t and _generic(t))]
    types = {factor_type(t) for t, _ in chunks if t} - {"기타"}
    scored = []
    for x in _lessons():
        if x["bill_no"] == bill_no or not x["reply_date"] or x["reply_date"] >= cutoff:
            continue
        sim = max((len(x["_g"] & g) / (len(x["_g"]) or 1) for _, g in chunks), default=0.0)
        if x["type"] in types or sim >= 0.45:
            scored.append((sim + (0.3 if x["type"] in types else 0), x))
    scored.sort(key=lambda z: -z[0])
    return [{k2: v for k2, v in x.items() if k2 != "_g"} for _, x in scored[:k]]


def lessons_block(items: list[dict]) -> str:
    if not items:
        return "(해당 없음)"
    return "\n".join(f"- [{x['title']}] 실제 {x['nabo']} (우리는 {x['ours']}) · 조건: {x['condition']} → {x['lesson']}"
                     for x in items)


METHOD_LESSONS = Path(__file__).with_name("data") / "method_lessons.json"


@lru_cache(maxsize=1)
def _method_lessons() -> tuple[dict, ...]:
    if not METHOD_LESSONS.exists():
        return ()
    path = CASEBOOK.with_name("reply_dates.json")
    replied = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return tuple(dict(x, reply_date=replied.get(x["bill_no"]), _g=_grams(x["title"] + x["condition"]))
                 for x in json.loads(METHOD_LESSONS.read_text(encoding="utf-8")))


def method_lessons(text: str, cutoff: str, bill_no: str, k: int = 3) -> list[dict]:
    """Lessons shown to this bill: all key words in the bill text, answer replied before the cutoff."""
    flat = re.sub(r"\s+", "", text)
    return [x for x in _method_lessons() if x["bill_no"] != bill_no and x["reply_date"] and x["reply_date"] < cutoff
            and all(w in flat for w in x.get("keys") or [])][:k]


def lesson_queries(text: str, cutoff: str, bill_no: str) -> list[str]:
    """원장 검색어: 교훈이 쓰라는 지표·단가 이름(교훈에 적어 둔 queries) — 재검색 AI가 빠뜨려도 후보에 오르게 한다."""
    return list(dict.fromkeys(q for x in method_lessons(text, cutoff, bill_no) for q in x.get("queries") or []))


def method_lessons_block(text: str, cutoff: str, bill_no: str, k: int = 3) -> str:
    """How NABO built the formula or picked a number on a similar bill where we went wrong (산식·숫자 단계,
    발의일 이전 회답만) — the answer key is usually right, so the method is shown to the next similar bill.
    A lesson applies only when all its key words are in the bill (글자 유사도는 무관한 의안도 0.45까지 나옴)."""
    hits = method_lessons(text, cutoff, bill_no, k)
    lines = [f"- [{x['title']}] ({x['bill_no']}, 회답 {x['reply_date']}) 조건: {x['condition']} → {x['lesson']}"
             for x in hits]
    return ("\n\n=== 비슷한 의안에서 국회예산정책처가 쓴 방법(정답지에서 배운 것 — 조건이 맞으면 따르세요) ===\n" + "\n".join(lines)) if lines else ""


# ---------------------------------------------------------------- 유형별 실무 추계율

FACTOR_TYPES = [
    ("기본계획·시행계획", r"기본계획|종합계획|시행계획"),
    ("실태조사·통계", r"실태조사|조사|통계"),
    ("위원회·협의체", r"위원회|협의회|협의체|심의회"),
    ("센터·전담기관", r"센터|전담기관|진흥원|지원기관"),
    ("기관·법인 설립", r"공단|공사의설립|설립|법인"),
    ("정보시스템", r"정보시스템|정보체계|시스템|플랫폼|데이터베이스"),
    ("교육·홍보", r"교육|홍보|인식개선|캠페인"),
    ("전문인력 양성", r"인력|양성"),
    ("시설·설치", r"시설|설치|건립|조성"),
    ("기금·출연", r"기금|출연"),
    ("수당·급여·지원금", r"수당|급여|지원금|장려금|보상금|생활"),
    ("보험료·사회보험", r"보험료|보험급여|연금|크레딧|가입기간|산입"),
    ("조세감면", r"감면|공제|과세특례|비과세|세액"),
    ("부담금·수수료", r"부담금|수수료|사용료|과태료"),
    ("재정·경비 지원", r"경비|비용|재정|보조|지원"),
    ("국가 책무", r"책무"),
]


def factor_type(title: str) -> str:
    flat = re.sub(r"\s+", "", title or "")
    return next((name for name, pat in FACTOR_TYPES if re.search(pat, flat)), "기타")


@lru_cache(maxsize=64)
def type_rates(cutoff: str) -> dict[tuple[str, bool | None], dict]:
    """(유형, 의무여부) → 발의일 이전 회답에서 추계·3호·재정영향없음 건수와 추계율."""
    out: dict[tuple[str, bool | None], Counter] = {}
    for r, _, _ in _book():
        if not r.get("reply_date") or r["reply_date"] >= cutoff or r["decision"] not in ("추계", "3호", "재정영향없음"):
            continue
        key = (factor_type(r["title"]), r["mandatory"])
        out.setdefault(key, Counter())[r["decision"]] += 1
    return {k: dict(n=sum(c.values()), est=c["추계"], three=c["3호"], none=c["재정영향없음"],
                    rate=c["추계"] / sum(c.values())) for k, c in out.items()}


def rate_for(title: str, mandatory: bool | None, cutoff: str) -> dict | None:
    rates = type_rates(cutoff)
    hit = rates.get((factor_type(title), mandatory))
    return dict(type=factor_type(title), **hit) if hit and hit["n"] >= 10 else None


def rates_block(cutoff: str) -> str:
    rates = type_rates(cutoff)
    lines = []
    for name, _ in FACTOR_TYPES + [("기타", "")]:
        cells = []
        for mand, label in ((True, "의무"), (False, "재량"), (None, "구분없음")):
            r = rates.get((name, mand))
            if r and r["n"] >= 10:
                cells.append(f"{label} {r['rate']:.0%}({r['n']})")
        if cells:
            lines.append(f"- {name}: " + " · ".join(cells))
    return "\n".join(lines) or "(자료 없음)"


# ---------------------------------------------------------------- 같은 조문 선례

def _article(operative: str, title: str) -> str:
    """Body of the article whose 조제목 matches, else empty."""
    want = re.sub(r"\W", "", title)
    for t, body in _chunks(re.sub(r"\s+", "", operative)):
        if want and re.sub(r"\W", "", t) == want:
            return t + body
    return ""


def _verdict(level: str, rows: list[dict]) -> dict:
    """The latest decision among matching precedents, and whether the others agree with it.

    Replay over 22대 replies (발의일 이전 회답만, 16,239 factors): where the precedents agree NABO repeats them
    about 89% of the time; where they split, the latest is right only about 70% — so a split goes to the
    model and the reviewer instead of being followed."""
    rows = sorted(rows, key=lambda r: r["reply_date"], reverse=True)
    top = rows[0]
    split = [dict(bill_no=r["bill_no"], bill_name=r["bill_name"], reply_date=r["reply_date"], decision=r["decision"])
             for r in rows[1:] if r["decision"] != top["decision"]]
    return {**{k: top[k] for k in ("bill_no", "bill_name", "reply_date", "clause", "title", "decision", "content", "reason")},
            "level": level, "n": len(rows), "agree": not split, "split": split}


NEAREST = True  # replay toggle: False = 다수 일치 규칙(2026-11-01 이전) — 선례가 모두 같을 때만 따름
LAW_CHECK = True  # 선례 이후 현행 조문이 바뀌었으면 그 선례는 건너뜀


def _law_changed(bill_name: str, clause: str, then: str, now: str) -> bool | None:
    """Was this article of the amended law reworded between a precedent's 발의일 and ours? None = not checked.

    2210240 배우자 출산휴가: 2025.2.23 전 선례 16건은 고용보험이 '최초 5일'만 줄 때(재정영향없음), 이후는 휴가 기간
    전체를 줄 때(추계) — 조문이 바뀐 뒤의 의안에 바뀌기 전 선례를 대면 판단이 거꾸로 된다."""
    from backend.nabo_style import current_law
    law = current_law.target_law(bill_name)
    if not law or not clause or not then:
        return None
    try:
        a, b = current_law.version_at(law, then), current_law.version_at(law, now)
        if not a or not b:
            return None
        if (a["mst"], a["effective"]) == (b["mst"], b["effective"]):
            return False
        want = "제" + re.sub(r"\s+", "", clause).lstrip("제")
        body = lambda v: next((re.sub(r"<[^>]*>|\s+", "", x["text"]) for x in current_law.articles(v["mst"], v["effective"])
                               if x["article"] == want), None)
        x, y = body(a), body(b)
        if x is None or y is None:
            return None
        # 문구 정비(용어·조번호 변경)는 재정효과를 바꾸지 않는다 — 일수·금액·비율 같은 숫자가 바뀐 때만 '변경'
        # (재생: 글자만 비교하면 걸러낸 13개 중 8개가 원래 맞던 선례)
        nums = lambda t: sorted(re.findall(r"\d+(?:\.\d+)?(?:일|원|만원|개월|년|퍼센트|%|분의\d+|배|세|시간|명|회)", re.sub(r"제\d+조(의\d+)?|제\d+항|제\d+호", "", t)))
        return nums(x) != nums(y)
    except Exception:  # noqa: BLE001 — 법령 API를 못 쓰면 확인 못 함으로 두고 선례는 그대로 본다
        return None


def other_group(content: str, operative: str) -> str:
    """The group a precedent added to a program ('무공포장수상자,보국포장수상자및그자녀를교육지원대상에포함') when
    none of its names appear in this bill — '' when the precedent is not an inclusion clause or names our group."""
    flat_c = re.sub(r"\s+", "", content)
    m = (re.match(r"(.{2,80}?)(?:및그\S{0,10})?[을를](?:[^.]{0,30})(?:대상|적용대상)(?:에|으로)(?:포함|추가)", flat_c)
         or re.search(r"대상(?:에|으로)(.{3,60}?)(?:을|를)?(?:포함|추가)", flat_c))  # '보철구지급대상에소년소녀병추가'
    if not m:
        return ""
    names = [n for n in re.split(r"[,ㆍ·및]", re.sub(r"[-\u2010-\u2015]", "", m.group(1))) if len(n) >= 3]
    flat = re.sub(r"\s+", "", operative)
    return "" if not names or any(n in flat for n in names) else "·".join(names)


def _nearest(level: str, scored: list[tuple[dict, float]], changed=None) -> dict:
    """The single most similar precedent (ties → the latest reply), skipping ones whose current law has since changed.

    An analyst reads the closest earlier bill and asks what differs, rather than counting votes: the others
    are shown for review (split), and precedents decided under a different current law are listed apart."""
    scored = sorted(scored, key=lambda x: (round(x[1], 2), x[0]["reply_date"]), reverse=True)
    skipped, pick = [], None
    for r, s in scored:
        if changed and changed(r):
            skipped.append(r)
            continue
        pick = (r, s)
        break
    brief = lambda r: dict(bill_no=r["bill_no"], bill_name=r["bill_name"], reply_date=r["reply_date"], decision=r["decision"])
    if not pick:  # every precedent predates a change of the article: shown, never followed
        r, s = scored[0]
        return {**{k: r[k] for k in ("bill_no", "bill_name", "reply_date", "clause", "title", "decision", "content", "reason")},
                "level": level, "n": len(scored), "agree": False, "split": [], "similarity": round(s, 2),
                "law_changed": [brief(x) for x in skipped]}
    top, s = pick
    rest = [r for r, _ in scored if r is not top and r not in skipped]
    return {**{k: top[k] for k in ("bill_no", "bill_name", "reply_date", "clause", "title", "decision", "content", "reason")},
            "level": level, "n": len(scored), "agree": True, "similarity": round(s, 2), "nearest": True,
            "split": [brief(r) for r in rest if r["decision"] != top["decision"]],
            "law_changed": [brief(x) for x in skipped]}


ITEM_CHECK = True


def _items(text: str) -> set[str]:
    """호 numbers a clause is about: '제76조제1항제3호 본문 중 …' → {3}; NABO's summary lists them as
    '…각호의휴가기간에대하여 1.「근로기준법」…' → {1}."""
    flat = re.sub(r"\s+", "", text)
    return set(re.findall(r"제\d+조(?:의\d+)?(?:제\d+항)?제(\d+)호", flat)) | set(re.findall(r"(?<![\d.제])(\d{1,2})\.(?=[「가-힣])", flat))


def exact(operative: str, title: str, quote: str, cutoff: str, bill_no: str, bill_name: str,
          min_cover: float = 0.75) -> dict | None:
    """Earlier decisions on (almost) the same clause of the same law (tier A).

    Same law and 조제목, and the clause reads alike: NABO's summary of the precedent covers this clause, or
    the precedent bill's own article text is similar (summaries paraphrase: '현행19세에서18세로하향조정함')."""
    law, want = law_name(bill_name), re.sub(r"\W", "", title)
    if not law or not want or _generic(title):
        return None
    mine = (_article(operative, title) or "") + quote
    target, mine_art = _grams(mine), _grams(mine[:400])
    if len(target) < 10:
        return None
    hits, near, score = [], [], {}
    mine_items = _items(quote)
    for r, _, _ in _book():
        got = re.sub(r"\W", "", r["title"])
        if (r["bill_no"] == bill_no or not r.get("reply_date") or r["reply_date"] >= cutoff
                or r["decision"] not in ("추계", "3호", "1호", "2호", "재정영향없음")
                or law_name(r["bill_name"]) != law or (got != want and _title_sim(got, want) < NEAR_TITLE)):
            continue
        p, a = _grams(r["content"]), _grams(r.get("article", ""))
        cover = len(p & target) / len(p) if len(p) >= 10 else 0.0
        # without NABO's summary a precedent can't tell which paragraph it judged: a similar article alone
        # (2205227 대기기간 vs 2213554 기여요건, both 제77조의3) is not the same clause
        alike = (len(a & mine_art) / len(a | mine_art) if len(a) >= 10 and mine_art and (len(p) >= 10 or not REQUIRE_SUMMARY)
                 else 0.0)
        # same article, another 호: 2207363 난임치료휴가(제3호) vs 2201073 출산전후휴가(제1호) share the 본문 only
        if ITEM_CHECK and mine_items and (theirs := _items(r["content"])) and not theirs & mine_items:
            continue
        if cover >= min_cover or alike >= 0.5:
            (hits if got == want else near).append(r)
            score[id(r)] = max(cover, alike)
    if not hits:
        return None
    if NEAREST:
        changed = (lambda r: _law_changed(bill_name, r["clause"], r.get("propose_date") or r["reply_date"], cutoff)) \
            if LAW_CHECK else None
        v = _nearest("A", [(r, score[id(r)]) for r in hits], changed)
        if not v["agree"]:
            return v
    else:
        v = _verdict("A", hits)
    # a later reply on the same clause under a reworded title ('출산전후급여등' → '출산전후휴직급여등') that
    # decided otherwise means practice moved: it never decides alone, but it stops the older one from deciding
    newer = [r for r in near if r["reply_date"] > v["reply_date"] and r["decision"] != v["decision"]]
    if v["agree"] and newer:
        v = dict(v, agree=False, split=[dict(bill_no=r["bill_no"], bill_name=r["bill_name"], reply_date=r["reply_date"],
                                             decision=r["decision"]) for r in newer])
    return v


NEAR_TITLE = 0.7  # 조제목 글자쌍 유사도: '자영업자의출산전후급여등' ~ '자영업자의출산전후휴직급여등' = 0.71


def _title_sim(a: str, b: str) -> float:
    x, y = {a[i:i + 2] for i in range(len(a) - 1)}, {b[i:i + 2] for i in range(len(b) - 1)}
    return len(x & y) / len(x | y) if x and y else 0.0


def series_bills(bill_name: str, bill_no: str, cutoff: str, operative: str, raw: str) -> list[str]:
    """Earlier bills of the same series: same topic (twin) or a 제안이유 that reads alike (family)."""
    twins = twin_bills(bill_name, bill_no, cutoff, operative, k=3)
    return twins + [b for b in (family_bills(raw, bill_no, cutoff, set(twins), k=3) if raw else []) if b not in twins]


CLAUSE_FLOOR = 0.45  # 제목·조문 유사도 하한: 22대 표본 600조문에서 0.3~0.45는 판정 일치 64%(우연 44%)로 약해 뺌, 0.45~0.6 72%, 0.6 이상 84%
CLAUSE_SAME = 0.6


@lru_cache(maxsize=1)
def _bodies() -> tuple[frozenset, ...]:
    return tuple(_grams((r.get("article") or r["content"])[:300]) for r, _, _ in _book())


def similar_clauses(cands: list[dict], cutoff: str, bill_no: str, k: int = 3, bill_name: str = "") -> dict[str, list[dict]]:
    """Earlier replies on clauses like each of this bill's articles — title and text compared together
    (0.4·제목 + 0.6·조문), replied by the cutoff, the bill itself left out. Shown to the analyst and the model
    as evidence (기존 사업명·빌린 사례·주기는 사유에 있음), never applied as a verdict.
    같은 법률을 고치는 짝 의안의 같은 제목 조문은 조문 번호·문장이 달라도 하한 없이 보인다
    (경찰법 수사심의위원회: 제목 0.75·조문 0.2 → 0.42로 빠졌으나 국회예산정책처는 같은 산식을 다시 씀)."""
    out = {}
    law = law_name(bill_name) if bill_name else ""
    for c in cands:
        tg, xg = _grams(c.get("title") or ""), _grams((c.get("text") or "")[:300])
        if not xg or _generic(c.get("title") or ""):
            continue
        scored = []
        for (r, rt, _), body in zip(_book(), _bodies()):
            if r["bill_no"] == bill_no or (r.get("reply_date") or "9999") > cutoff:
                continue
            ts = len(tg & rt) / len(tg | rt) if tg and rt else 0.0
            xs = len(xg & body) / len(xg | body) if body else 0.0
            if xs >= 0.15 and (score := 0.4 * ts + 0.6 * xs) >= CLAUSE_FLOOR:  # 제목만 같은 다른 법 조문은 뺌
                scored.append((score, r))
            elif law and ts >= CLAUSE_SAME and law_name(r.get("bill_name") or "") == law:
                scored.append((max(0.4 * ts + 0.6 * xs, CLAUSE_FLOOR), r))
        scored.sort(key=lambda x: (-x[0], x[1]["reply_date"]))
        if scored:
            out[c["article"]] = [dict(score=round(sc, 2), same=sc >= CLAUSE_SAME,
                                      **{f: r.get(f) for f in ("bill_no", "bill_name", "reply_date", "clause", "title",
                                                               "decision", "reason", "content")})
                                 for sc, r in scored[:k]]
    return out


def similar_block(found: dict[str, list[dict]]) -> str:
    if not found:
        return ""
    lines = ["=== 비슷한 조문의 이전 회답(제목·조문 유사도, 발의일 이전 회답만) ===",
             "판단 근거를 찾는 자료입니다. 결론을 그대로 옮기지 말고, 사유에 적힌 기존 사업·법 조항(이미 하고 있는 일),",
             "빌린 사례·단가·주기를 이 조문의 근거로 쓰세요. 이 조문과 대상·범위가 다르면 그 차이를 reason에 적으세요."]
    for art, rows in found.items():
        lines.append(f"[{art}]")
        lines += [f"  - {r['score']:.2f}{' 같은 조문' if r['same'] else ''} · {r['bill_name']}({r['bill_no']}, 회답 {r['reply_date']}) "
                  f"{r['clause']} {r['title']} → {r['decision']} · 사유: {(r['reason'] or r.get('content') or '')[:160]}" for r in rows]
    return "\n".join(lines) + "\n"


REQUIRE_SUMMARY = True  # replay toggle: False = the rule before 2026-11-01
SERIES_COVER = 0.3  # 같은 계열 선례 요약이 이 조문을 덮는 비율 하한: 2213554 기여요건 vs 2210303 적용제외 0.18, 같은 조문 0.87


def series(bills: list[str], title: str, topic: str = "", text: str = "") -> dict | None:
    """Decisions on a similarly titled clause in the same series (tier B). In replay this tier alone was
    right 86% of the time where no same-clause precedent existed (2,361 factors).

    Titles in a series all carry the program's name ('농어촌기본소득 지급' / '농어촌기본소득의 특례'), so the
    name is taken out before comparing — otherwise the shared name alone makes unrelated clauses look alike."""
    name = _grams(topic) if topic else frozenset()
    want = _grams(title) - name
    if not bills or len(want) < 2 or _generic(title):
        return None
    mine = _grams(text) if text else frozenset()
    hits = [r for r, tg, _ in _book() if r["bill_no"] in bills
            and r["decision"] in ("추계", "3호", "1호", "2호", "재정영향없음")
            and (got := tg - name) and len(want & got) / len(want | got) >= 0.5
            # a summary about another paragraph of a similarly titled article is not this clause
            and not (mine and len(p := _grams(r["content"])) >= 10 and len(p & mine) / len(p) < SERIES_COVER)]
    if not hits:
        return None
    if NEAREST:
        def cover(r: dict) -> float:
            p = _grams(r["content"])
            return len(p & mine) / len(p) if mine and len(p) >= 10 else 0.0
        return _nearest("B", [(r, cover(r)) for r in hits])
    return _verdict("B", hits)
