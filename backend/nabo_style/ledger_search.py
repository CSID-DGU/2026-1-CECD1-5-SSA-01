"""Everyday-language search over the 기준정보 원장 ("우리나라 인구" → 주민등록인구).

Two layers:
1. scored search (free, instant): stop-words dropped, synonyms expanded, every row scored by
   term hits (name weighs most) plus character-bigram overlap, so partial wording still ranks;
2. ask_ai(): only when the user asks — the model rewrites the question into ledger terms,
   then the same scored search runs. The model never returns a value itself.
"""
from __future__ import annotations

import json
import re
import time
from functools import lru_cache

from backend.nabo_style import ledger
from backend.nabo_style.display import clean_name

STOP = {"우리나라", "한국", "대한민국의", "몇", "몇명", "명", "얼마", "얼마나", "수", "의", "은", "는", "이", "가",
        "현재", "요즘", "최근", "알려줘", "찾아줘", "검색", "자료", "통계", "기준", "총"}
SYNONYMS = {
    "인구": ["주민등록인구", "인구"],
    "우리나라": ["주민등록인구", "전국"], "전국민": ["주민등록인구"], "국민": ["주민등록인구", "내국인"],
    "노인": ["65세", "노인"], "어르신": ["65세", "노인"], "고령자": ["65세"],
    "아이": ["아동", "0~"], "아동": ["아동"], "청년": ["청년", "19~34세", "39세"],
    "외국인": ["외국인", "체류"], "이민자": ["결혼이민", "외국인"], "영주권": ["영주"],
    "최저시급": ["최저임금"], "시급": ["최저임금", "시급"], "월급": ["봉급", "임금"], "공무원": ["공무원", "봉급"],
    "중위소득": ["기준 중위소득"], "기초연금": ["기초연금"], "물가": ["소비자물가"], "죄수": ["교정시설"],
    "수감자": ["교정시설"], "교도소": ["교정시설"], "농민": ["농가", "농업인"], "어민": ["어가", "어업인"],
    "장애인": ["장애인"], "분담": ["재원분담", "국고보조율", "분담"], "국비": ["국고보조율", "재원분담"],
}
OFFICIAL = ("공식", "법령", "통계")
PEOPLE_WORDS = {"인구", "인원", "수", "명", "몇명", "수급자", "대상자", "수감자", "죄수", "외국인", "노인", "어르신",
                "아동", "아이", "청년", "농민", "어민", "장애인", "이민자"}
PEOPLE_UNITS = ("명", "person", "인", "가구", "household")
MONEY_UNITS = ("원", "KRW", "%", "ratio")


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text)
    return {t[i:i + 2] for i in range(len(t) - 1)}


@lru_cache(maxsize=1)
def _index() -> tuple[tuple[dict, str, str, frozenset], ...]:
    out = []
    for r in ledger.all_rows():
        if r["id"].startswith("erce:salary:"):  # 수천 행의 봉급표는 '봉급' 검색에서만
            name = f"{r['name']} 봉급"
        else:
            name = r["name"]
        body = f"{r['id']} {r.get('category', '')} {r['document']} {r.get('note', '')} {r.get('publisher', '')}"
        out.append((r, name, body, frozenset(_bigrams(name))))
    return tuple(out)


def expand(query: str) -> tuple[list[str], list[str]]:
    words = [w for w in re.split(r"[\s,·/]+", query.strip()) if w]
    core = [w for w in words if w not in STOP]
    extra = [s for w in words for s in SYNONYMS.get(w, [])]
    return core, [e for e in dict.fromkeys(extra) if e not in core]


def _series(r: dict) -> str:
    """같은 공식 통계의 시점별 행(id가 '지표:시점')은 한 계열, 나머지 행은 저마다 따로."""
    ind = r.get("indicator") or ""
    return ind if ind and r["id"].startswith(ind + ":") and r["id"].count(":") == ind.count(":") + 1 else r["id"]


def search(query: str, cutoff: str, *, limit: int = 20, exclude_bill: str | None = None,
           latest_only: bool = False, general_first: bool = False) -> tuple[list[dict], dict]:
    """latest_only면 계열마다 발의일(cutoff) 전에 공개된 가장 최신 행 하나만(지난 연도 행이 자리를 차지하지 않게).
    general_first면 점수가 같은 행끼리는 검색어가 이름을 더 많이 덮는 행(= 더 일반적인 행)을 앞에 둔다
    ('주민등록인구'에 지역·연령별 행 수백 개보다 전국 전체 행이 먼저 오게). 화면 검색 후보 모으기에만 쓴다."""
    core, extra = expand(query)
    if not core and not extra:
        return [], dict(core=[], extra=[])
    qgrams = _bigrams("".join(core))
    people = any(w in PEOPLE_WORDS for w in re.split(r"[\s,·/]+", query))
    scored = []
    for r, name, body, grams in _index():
        if r["published_at"] > cutoff or (exclude_bill and r.get("source_bill") == exclude_bill):
            continue
        score = 0.0
        for t in core:
            score += 5 if t in name else 2 if t in body else 0
        for t in extra:
            score += 3.5 if t in name else 1 if t in body else 0
        if qgrams:
            score += 4 * len(qgrams & grams) / len(qgrams)
        if score >= 3:
            official = any(w in (r.get("grade") or "") for w in OFFICIAL)
            curated = ":" not in r["id"].split(":", 1)[0] and not r["id"].startswith(("erce:", "nabo_support:"))
            unit = r.get("unit") or ""
            if people:
                score += 2 if any(u in unit for u in PEOPLE_UNITS) else -3 if any(u in unit for u in MONEY_UNITS) else 0
            cover = len(qgrams & grams) / max(1, len(grams)) if general_first else 0
            scored.append((score + (1.5 if official else 0) + (3 if curated else 0), cover, r["published_at"], r))
    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    newest = {}
    if latest_only:
        for _s, _c, _p, r in scored:
            k = _series(r)
            if k not in newest or (r["published_at"], r["id"]) > (newest[k]["published_at"], newest[k]["id"]):
                newest[k] = r
    seen, rows = set(), []
    for _s, _c, _p, r in scored:
        r = newest.get(_series(r), r)
        key = (clean_name(r["name"]), str(r["value"])[:60])
        if key in seen:
            continue
        seen.add(key)
        rows.append(r)
        if len(rows) >= limit:
            break
    return rows, dict(core=core, extra=extra)


def ask_ai(question: str, cutoff: str, *, limit: int = 20) -> tuple[list[dict], dict]:
    """검색은 늘 AI가 먼저 질문의 맥락을 읽고 원장 용어로 바꿔서 한다(글자 그대로 찾으면 '죄수'·'어르신'처럼 원장에 없는 말에서 막힌다).
    원장에 실제로 있는 비슷한 행 이름을 같이 보여 줘, 있으면 그 이름을 그대로 검색어로 고르게 한다."""
    from backend.nabo_style.ai_pipeline import gpt
    schema = {"type": "object", "additionalProperties": False, "required": ["keywords", "why"],
              "properties": {"keywords": {"type": "array", "items": {"type": "string"}}, "why": {"type": "string"}}}
    names = list(dict.fromkeys(clean_name(r["name"]) for r in search(question, cutoff, limit=40)[0]))[:40]
    prompt = ("아래 질문에 답할 통계를 비용추계용 기준정보 원장에서 찾으려 합니다. 원장 행 이름은 "
              "'주민등록인구(내국인)', '65세 이상 인구', '장기체류 외국인', '최저임금 시급', '기준 중위소득(월)', "
              "'교정시설 1일 평균 수용인원', '국고보조율'처럼 공식 통계 용어입니다.\n"
              "질문이 무엇을 세거나 재려는지(대상·단위·시점) 맥락을 먼저 읽고, 그 뜻에 가장 맞는 공식 용어 검색어 2~5개로 "
              "바꾸세요(각 2~10자, 가장 맞는 것부터). 평소 말·줄임말은 공식 용어로 바꾸고(예: 어르신 → 65세 이상 인구, "
              "죄수 → 수용인원), 뜻이 둘로 갈리면 둘 다 넣습니다. 숫자는 만들지 마세요. why에는 어떻게 해석했는지 한 문장.\n"
              + (f"원장에 실제로 있는 비슷한 행 이름(맞는 게 있으면 그 이름을 그대로 검색어로): {' / '.join(names)}\n" if names else "")
              + "질문: " + question)
    plan, _info = gpt("ledger_query", prompt, schema, effort="low")
    pool, seen = [], set()
    for k in plan["keywords"]:
        for r in search(k, cutoff, limit=12, latest_only=True, general_first=True)[0]:
            if r["id"] not in seen:
                seen.add(r["id"])
                pool.append(r)
    order, why = _rank(question, pool[:48]) if pool else ([], "")
    by_id = {r["id"]: r for r in pool}
    picked = [by_id[i] for i in dict.fromkeys(order) if i in by_id]
    return picked[:limit], dict(core=plan["keywords"], extra=[], why=why or plan["why"])


def _rank(question: str, rows: list[dict]) -> tuple[list[str], str]:
    """후보 순서는 AI가 질문의 맥락으로 정한다(검색 점수 순서는 지역·연령별 행이 전국 행을 밀어낼 수 있어서)."""
    from backend.nabo_style.ai_pipeline import gpt
    schema = {"type": "object", "additionalProperties": False, "required": ["order", "why"],
              "properties": {"order": {"type": "array", "items": {"type": "string"}}, "why": {"type": "string"}}}
    lines = "\n".join(f"- {r['id']} | {clean_name(r['name'])} | {str(r['value'])[:40]} {r.get('unit') or ''} | "
                      f"기준 {r.get('as_of') or '-'}" for r in rows)
    prompt = ("비용추계용 기준정보 원장에서 아래 질문에 답할 행을 고릅니다. 후보 행 중 질문에 쓸 수 있는 행의 id를 "
              "질문에 가장 직접 답하는 것부터 순서대로 고르세요(최대 15개, 관계없는 행은 뺍니다).\n"
              "- 질문이 범위(지역·연령·대상)를 좁히지 않았으면 가장 넓은 범위(전국·전체)를 센 행이 먼저, "
              "일부만 센 행(시도별·연령대별 등)은 그 뒤입니다.\n"
              "- 질문이 범위를 정했으면 그 범위와 정확히 맞는 행이 먼저입니다.\n"
              "- id는 후보에 적힌 그대로 씁니다. why에는 맨 앞 행을 고른 이유 한 문장.\n"
              f"질문: {question}\n후보:\n{lines}")
    out, _info = gpt("ledger_rank", prompt, schema, effort="low")
    return out["order"], out["why"]


WEB_PROMPT = """비용추계 기준정보로 쓸 공식 통계를 웹에서 찾아 주세요.

규칙
- {cutoff} 이전에 공표된 자료만(published_at YYYY-MM-DD). 공표일을 모르면 제외.
- 통계청(KOSIS)·정부부처·공공기관 자료를 우선하고, 언론보도는 공식 자료가 없을 때만 씁니다.
- 질문의 대상과 가장 가까운 통계 1~3개. 서로 다른 해석(예: 농가 수 vs 농업인 수)이면 각각 하나씩.
- value는 원문에 적힌 숫자 그대로(단위 환산 금지), unit은 원문 단위.
- url은 숫자가 실제로 적힌 페이지/PDF, quote는 그 숫자를 포함한 원문 문장을 그대로 복사.
- name은 짧은 통계 이름(예: '40세 미만 농업경영체 등록 농업인 수').

질문: {q}"""

WEB_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["hits"], "properties": {"hits": {
    "type": "array", "items": {"type": "object", "additionalProperties": False,
                               "required": ["name", "value", "unit", "url", "quote", "publisher", "document",
                                            "as_of", "published_at", "why"],
                               "properties": {k: ({"type": "number"} if k == "value" else {"type": "string"}) for k in (
                                   "name", "value", "unit", "url", "quote", "publisher", "document", "as_of",
                                   "published_at", "why")}}}}}


def web_search(q: str, cutoff: str) -> tuple[list[dict], dict]:
    """AI searches the web; code opens every cited page and checks the number is printed there."""
    from backend.nabo_style.ai_pipeline import _official_url, gpt, verify_web
    found, info = gpt("ledger_web", WEB_PROMPT.format(q=q, cutoff=cutoff), WEB_SCHEMA, web=True, allow_web=True)
    hits = []
    for h in found["hits"]:
        if not h["url"].startswith("http") or h["value"] <= 0:
            continue
        ok, note = verify_web(h, cutoff)
        hits.append({**h, "verified": ok, "verify_note": note, "official": _official_url(h["url"])})
    return hits, dict(searches=[s for s in info.get("searches", []) if s])


def add_web_row(h: dict) -> dict:
    """Store a verified web hit as a new ledger row (never overwrites; a new value is a new row)."""
    from backend.nabo_style.ai_pipeline import _official_url, verify_web
    ok, note = verify_web(h, h["published_at"])  # re-check on the server, never trust the client copy
    if not ok:
        raise ValueError(f"원문 확인 실패: {note}")
    rows = ledger.web_rows()
    slug = re.sub(r"[^0-9A-Za-z가-힣]+", "_", h["name"])[:40]
    row = dict(id=f"web:{slug}:{h['as_of'] or h['published_at']}", indicator=f"web:{slug}", name=h["name"],
               category="웹 검색 추가", value=h["value"], unit=h["unit"], reference_year=None, as_of=h["as_of"],
               publisher=h["publisher"], document=h["document"], locator=f"인용: “{h['quote'][:80]}”",
               published_at=h["published_at"], published_at_confirmed=False, url=h["url"],
               grade="공식 통계" if _official_url(h["url"]) else "가정(언론보도)", update_cycle_years=None,
               supersedes=None, learned_from_answer=False, quote=h["quote"],
               note=f"웹 검색으로 추가({time.strftime('%Y-%m-%d')}) · {note} · 공개일은 AI 보고값")
    if any(r["id"] == row["id"] for r in rows):
        raise ValueError("이미 원장에 있는 자료예요.")
    ledger.WEB_LEDGER.write_text(json.dumps(rows + [row], ensure_ascii=False, indent=1), encoding="utf-8")
    _index.cache_clear()
    from backend.nabo_style import ai_pipeline
    ai_pipeline._rows.cache_clear()
    return row
