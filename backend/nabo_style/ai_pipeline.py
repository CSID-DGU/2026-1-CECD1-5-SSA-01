"""Upload a bill PDF → GPT reads it → code verifies → ledger fills numbers → support_payment computes.

Division of labour (the point of the design):
- GPT decides what the law says: which clauses create cost, who is paid, how much,
  for which years, and which ledger row best fits each variable.
- Code never trusts those answers blindly: every quote must be found in the operative
  bill text, every amount must literally appear in its quoted clause (or, for formula,
  decree and ledger amounts, be checked against the ledger or law.go.kr — support_amounts),
  every ledger row must be public on/before the proposal date and must not come from this
  bill's own estimate. GPT never writes a number that is not in the bill, a law or the ledger.
- The arithmetic is done by support_payment.estimate, not by the model.

  python3 -m backend.nabo_style.ai_pipeline 2211090      # run on a local bill
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
import unicodedata
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Callable
from urllib import error, request

import fitz

from backend.nabo_style import regions
from backend.nabo_style import companion, current_law, guides, ledger, lump, precedents, support_amounts, triage
from backend.nabo_style.support_payment import BILLS, UNIT_SCALE, _bill_text, estimate

ENV = Path(__file__).resolve().parents[1] / ".env"


def _env(name: str) -> str:
    """Environment first, then backend/.env (API keys and the provider switch live there)."""
    value = os.getenv(name, "").strip()
    if not value and ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{name}="):
                value = line.split("=", 1)[1].strip().strip('"').strip("'")
    return value


PROVIDER = _env("NABO_AI_PROVIDER") or "openai"  # openai | claude
MODEL = os.getenv("NABO_AI_MODEL") or ("claude-opus-5-5" if PROVIDER == "claude" else "gpt-6.1-sol")
EFFORT = os.getenv("NABO_AI_EFFORT", "high")
EXTRACTED = Path(__file__).resolve().parents[1] / "generated/nabo_style/support/extracted"
ANSWERS = Path(__file__).resolve().parents[2] / "docs/nabo_style/ai_answers.json"
TRIAGE_BILLS = Path(__file__).resolve().parents[1] / "generated/assembly_22_triage/by_bill"
PEOPLE_UNITS = ("명", "인", "person", "가구", "세대", "호", "개소", "건", "두", "마리")  # 건: 처분·인정 건수(한 건 = 한 사람)
# 두·마리: 가축 두당 장려금의 지급 단위(도축장려금 지급대상 물량 43,000두)

Log = Callable[[str, str, str, dict | None], None]


# ---------------------------------------------------------------- GPT

def _api_key(name: str = "OPENAI_API_KEY") -> str:
    key = _env(name)
    if not key:
        raise RuntimeError(f"{name}가 없습니다 (backend/.env).")
    return key


# 웹 검색은 기본으로 끔(2026-11-20): 원장·선례·의안에 있는 값만 쓰고, 없으면 '자료 없음'으로 남긴다. 켜려면 NABO_NO_WEB=0
NO_WEB = os.environ.get("NABO_NO_WEB", "1") == "1"
NO_WEB_NOTE = ("\n\n=== 이 실행은 웹 검색을 쓰지 않습니다 ===\n위에서 웹 검색·열람을 하라고 한 부분은 건너뜁니다. 이 프롬프트에 주어진 자료(의안, 현행법, "
               "기준정보 원장의 값, 22대 선례)만으로 답합니다. 거기 없는 값이나 사실은 기억으로 채우지 말고, 형식이 허용하는 방식으로 "
               "'찾지 못함·확인 필요'(빈 값, 미확인, 근거 없음)로 답합니다. 지어낸 출처·주소·수치를 적지 않습니다.")


def no_web(instruction: str, web: bool) -> tuple[str, bool]:
    """웹 검색을 끈 실행이면 웹을 쓰는 호출의 지시 끝에 '주어진 자료만'을 붙이고 검색을 끈다."""
    return (instruction + NO_WEB_NOTE, False) if NO_WEB and web else (instruction, web)


def gpt(name: str, instruction: str, schema: dict, *, web: bool = False, pdf: bytes | None = None,
        allow_web: bool = False, effort: str | None = None) -> tuple[dict, dict]:
    """With `pdf`, the bill PDF is attached as a file so the model reads its layout (e.g. the 신·구조문대비표 columns).
    allow_web: 사용자가 화면에서 직접 누른 웹 검색(통계 찾기)은 추계 실행의 웹 끄기(NABO_NO_WEB)와 무관하게 쓴다.
    effort: 화면 검색처럼 빨리 답해야 하는 짧은 호출은 'low'."""
    if not allow_web:
        instruction, web = no_web(instruction, web)
    if PROVIDER == "claude":
        t0 = time.time()
        out = _claude(instruction, schema, web=web, pdf=pdf, effort=effort or EFFORT)
        _time_log(name, time.time() - t0, effort or EFFORT, web, pdf is not None, len(instruction), out[1])
        return out
    message = instruction if pdf is None else [{"role": "user", "content": [
        {"type": "input_file", "filename": "bill.pdf",
         "file_data": "data:application/pdf;base64," + base64.b64encode(pdf).decode("ascii")},
        {"type": "input_text", "text": instruction}]}]
    body = {"model": MODEL, "reasoning": {"effort": effort or EFFORT}, "input": message,
            "text": {"format": {"type": "json_schema", "name": name, "strict": True, "schema": schema}}}
    if web:
        body["tools"] = [{"type": "web_search"}]
    req = request.Request("https://api.openai.com/v1/responses",
                          data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                          headers={"Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json"})
    for attempt in range(2):  # long reasoning calls occasionally time out; one retry
        try:
            with request.urlopen(req, timeout=600) as res:
                data = json.load(res)
            break
        except error.HTTPError as exc:
            raise RuntimeError(f"GPT API 오류 {exc.code}: {exc.read()[:300].decode('utf-8', 'replace')}") from exc
        except (TimeoutError, error.URLError) as exc:
            if attempt:
                raise RuntimeError(f"GPT 응답 지연으로 실패했어요({type(exc).__name__}). 다시 실행해 주세요.") from exc
    text = "".join(p.get("text", "") for o in data.get("output", []) if o.get("type") == "message"
                   for p in o.get("content", []) if p.get("type") == "output_text")
    searches = [o.get("action", {}).get("query") for o in data.get("output", []) if o.get("type") == "web_search_call"]
    return json.loads(text), dict(model=data.get("model"), usage=data.get("usage", {}), searches=searches)


CALL_LOG = Path(__file__).resolve().parents[1] / "generated/nabo_style/ai_calls.jsonl"


def _time_log(name: str, secs: float, effort: str, web: bool, pdf: bool, chars: int, info: dict) -> None:
    """AI 호출마다 걸린 시간·토큰을 한 줄씩 남긴다(느린 단계 찾기용)."""
    u = info.get("usage") or {}
    try:
        with CALL_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(dict(at=time.strftime("%Y-%m-%d %H:%M:%S"), name=name, secs=round(secs, 1), effort=effort,
                                    web=web, pdf=pdf, prompt_chars=chars, searches=len(info.get("searches") or []),
                                    **{k: u.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens")}),
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


def _json_text(text: str) -> str:
    """형식 강제 없이 받은 답에서 JSON 본문만 꺼낸다(코드블록·앞뒤 설명 제거)."""
    a, b = text.find("{"), text.rfind("}")
    return text[a:b + 1] if a >= 0 and b > a else text


def _claude(instruction: str, schema: dict, *, web: bool, pdf: bytes | None, effort: str = EFFORT) -> tuple[dict, dict]:
    """gpt() on the Claude API: JSON outputs for the schema, the PDF as a document block, server-side web search."""
    import anthropic

    client = anthropic.Anthropic(api_key=_api_key("ANTHROPIC_API_KEY"), timeout=900)
    # the same PDF goes to every stage of a run, so it is the cached prefix
    doc = [] if pdf is None else [{"type": "document", "cache_control": {"type": "ephemeral"}, "source": {
        "type": "base64", "media_type": "application/pdf", "data": base64.b64encode(pdf).decode("ascii")}}]
    fmt = {"type": "json_schema", "schema": schema}
    tools = [{"type": "web_search_20260209", "name": "web_search"}] if web else []
    usage, searches, served = {}, [], [MODEL]

    def ask(text: str, tools: list, fmt: dict | None) -> str:
        messages = [{"role": "user", "content": doc + [{"type": "text", "text": text}]}]
        while True:
            kw = dict(model=MODEL, max_tokens=64000, messages=messages, betas=["server-side-fallback-2026-07-01"],
                      fallbacks="default", output_config=dict(effort=effort, **({"format": fmt} if fmt else {})))
            with client.beta.messages.stream(**kw, **({"tools": tools} if tools else {})) as stream:
                msg = stream.get_final_message()
            served[0] = msg.model
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
                usage[k] = usage.get(k, 0) + (getattr(msg.usage, k, 0) or 0)
            searches.extend(b.input.get("query") for b in msg.content
                            if b.type == "server_tool_use" and b.name == "web_search" and isinstance(b.input, dict))
            if msg.stop_reason != "pause_turn":  # a long search turn pauses; send it back unchanged to resume
                break
            messages = messages + [{"role": "assistant", "content": msg.content}]
        if msg.stop_reason == "refusal":
            raise RuntimeError("Claude가 이 요청을 거절했어요. 다시 실행해 주세요.")
        if msg.stop_reason == "max_tokens":
            raise RuntimeError("Claude 답이 길이 한도에서 잘렸어요. 다시 실행해 주세요.")
        tail = []  # the answer is the last run of text blocks (earlier text sits between searches)
        for b in msg.content:
            if b.type == "text":
                tail.append(b.text)
            elif b.type not in ("thinking", "redacted_thinking"):
                tail = []
        return "".join(tail)

    try:
        try:
            text = ask(instruction, tools, fmt)
        except anthropic.BadRequestError as exc:
            if "grammar" in str(exc).lower():
                # 스키마가 너무 커서 형식 강제를 못 거는 경우: 스키마를 지시문에 붙여 JSON만 쓰게 하고 받은 뒤 파싱한다
                text = _json_text(ask(instruction + "\n\n=== 출력 형식 ===\n아래 JSON 스키마에 맞는 JSON 객체 하나만 출력하라"
                                      "(설명·코드블록 없이, 필수 항목 빠짐없이).\n" + json.dumps(schema, ensure_ascii=False),
                                      tools, None))
                return json.loads(text), dict(model=served[0], usage=usage, searches=searches)
            if not tools or "citation" not in str(exc).lower():
                raise
            # web search always cites its sources, which JSON outputs refuse: search first, then write the JSON from the notes
            notes = ask(instruction + "\n\n=== 이번 단계 ===\n위 작업에 필요한 사실을 웹 검색으로 찾아, 값마다 출처 URL·게시일·원문 문장을 "
                        "메모로 정리하라. JSON은 다음 단계에서 쓴다.", tools, None)
            text = ask(instruction + "\n\n=== 앞 단계 웹 검색 메모(여기 적힌 출처만 근거로 답하라) ===\n" + notes, [], fmt)
    except anthropic.APIStatusError as exc:
        raise RuntimeError(f"Claude API 오류 {exc.status_code}: {str(exc.message)[:300]}") from exc
    except anthropic.APIConnectionError as exc:  # includes timeouts
        raise RuntimeError(f"Claude 응답 지연·연결 실패로 실패했어요({type(exc).__name__}). 다시 실행해 주세요.") from exc
    usage["total_tokens"] = sum(usage[k] for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                   "cache_creation_input_tokens"))
    return json.loads(text), dict(model=served[0], usage=usage, searches=searches)


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


S, I, N, B = {"type": "string"}, {"type": "integer"}, {"type": "number"}, {"type": "boolean"}
ARR = lambda item: {"type": "array", "items": item}  # noqa: E731

READ_SCHEMA = _obj({
    "bill_title": S,
    "is_cash_support": B,
    "not_supported_reason": S,
    "summary": S,
    "clauses": ARR(_obj({"id": S, "quote": S, "role": {"type": "string", "enum": [
        "지급대상", "지급액", "제외대상", "추가대상", "재원분담", "지급기간", "시행일", "기타"]}})),
    "groups": ARR(_obj({
        "name": S, "sign": {"type": "integer", "enum": [1, -1]}, "who": S,
        "amount_min_won": I, "amount_max_won": I, "amount_clause_id": S,
        "amount_kind": {"type": "string", "enum": ["조문 금액", "조문 산식", "법령 금액", "원장 금액", "웹 단가", "연동 상승분"]},
        "amount_base": S, "amount_ratio": N, "amount_phase": ARR(_obj({"year": I, "ratio": N})),
        "amount_law": S, "amount_article": S, "amount_queries": ARR(S), "amount_indexed": B, "amount_cpi_linked": B,
        "amount_analog": S, "amount_scenarios": ARR(N), "amount_why": S,
        "times_per_year": I, "pay_months": N, "first_year_months": I, "only_years": ARR(I),
        "search_queries": ARR(S), "needs_rate": B, "rate_queries": ARR(S), "succession": B,
        "bill_share_parts": ARR(_obj({"clause_id": S, "ratio": N, "sign": {"type": "integer", "enum": [1, -1]}})),
        "coverage_scale_parts": ARR(_obj({"clause_id": S, "ratio": N, "role": {"type": "string", "enum": ["new", "old"]}})),
        "people_multiplier": _obj({"value": N, "law": S, "article": S, "why": S}),
        "why": S})),
    "payment_years": ARR(I),
    "payment_years_why": S,
    "split": _obj({"in_bill": B, "national_ratio": N, "clause_id": S, "national_program_article": S,
                   "own_payer": {"type": "string", "enum": ["", "국가", "지방"]}, "own_payer_clause_id": S,
                   "new_without_rule": B, "search_queries": ARR(S), "why": S}),
    "not_estimated": ARR(_obj({"item": S, "reason": S})),
})

def _named(schema: dict, names: list[str]) -> dict:
    """Pin the 'name' field of each group to the exact group names so answers map back 1:1."""
    out = json.loads(json.dumps(schema))
    out["properties"]["groups"]["items"]["properties"]["name"] = {"type": "string", "enum": names}
    return out


WEB_PART = _obj({"label": S, "value": N, "unit": S, "url": S, "quote": S, "publisher": S, "document": S,
                 "as_of": S, "published_at": S, "year": I, "share": N, "share_url": S, "share_quote": S})
WEB_SCHEMA = _obj({"groups": ARR(_obj({
    "name": S, "kind": {"type": "string", "enum": ["인원", "단가"]}, "found": B, "parts": ARR(WEB_PART),
    "why": S, "caveat": S, "missing": S}))})

PICK_SCHEMA = _obj({
    "groups": ARR(_obj({"name": S, "ledger_id": S, "extra_ledger_ids": ARR(S), "overlap_why": S,
                        "why": S, "caveat": S, "rate_ledger_id": S, "extra_rate_ledger_ids": ARR(S), "rate_why": S, "rate_in_people": B,
                        "rate_trend_years": I, "people_trend": B, "people_trend_why": S, "people_average_years": I,
                        "amount_ledger_id": S, "amount_key": S, "amount_pick_why": S, "months_ledger_id": S, "total_ledger_id": S,
                        "alt_ledger_id": S, "alt_why": S, "people_latest_id": S, "people_lag_years": I, "people_first_id": S,
                        "people_regions": ARR(S), "people_keys": ARR(S), "people_trend_from_id": S})),
    "split": _obj({"ledger_id": S, "national_ratio": N, "why": S,
                   "by_group": ARR(_obj({"group": S, "ledger_id": S, "national_ratio": N, "why": S}))}),
})


# ---------------------------------------------------------------- bill text

# 의안 PDF에 호환용 한자(路 U+F937 등)가 섞이면 AI가 쓴 표준 한자 인용이 원문 대조에서 떨어진다 — 그 범위만 표준 글자로 바꾼다
# (NFKC 전체를 쓰면 'ㆍ' 같은 한글 가운뎃점도 바뀐다)
CJK_COMPAT = re.compile("[豈-﫿\U0002f800-\U0002fa1f]")


def std_hanja(s: str) -> str:
    return CJK_COMPAT.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), s)


def bill_pages(pdf: bytes) -> list[str]:
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        return [std_hanja(p.get_text()) for p in doc]


def bill_identity(pages: list[str]) -> dict:
    flat = re.sub(r"\s+", "", "".join(pages))
    no = re.search(r"의안번호(\d{1,7})", flat)
    no = no.group(1) if no else ""
    when = re.search(r"발의연월일:?(\d{4})\.(\d{1,2})\.(\d{1,2})", flat)
    proposed = date(*map(int, when.groups())).isoformat() if when else ""
    if no and len(no) <= 5:  # 의안번호는 대수 앞자리('21'·'22')와 0이 생략되어 인쇄됨 — 발의일로 대수를 정한다
        no = ("21" if proposed and proposed < "2024-05-30" else "22") + no.zfill(5)
    meta = {}
    for folder in (BILLS, TRIAGE_BILLS):  # bills we hold locally carry official names and committees
        path = folder / no / "metadata.json"
        if no and path.exists():
            meta = json.loads(path.read_text(encoding="utf-8"))
            break
    # otherwise read the cover page: "<title lines>(○○○의원대표발의)"
    head = re.sub(r"-\s*\d+\s*-", "", pages[0] if pages else "")
    cover = re.search(r"^(.*?)\(\s*([^()]*?의원)\s*(?:대표)?\s*발의\s*\)", head, re.S)
    title = re.sub(r"\s+", " ", cover.group(1)).strip() if cover else ""
    # 의안정보(metadata)의 발의일을 먼저 쓴다 — 의안 PDF에 발의연월일이 잘못 인쇄된 경우가 있다(2025년 의안에 '2024. 10. 24.')
    return dict(bill_no=no, propose_date=meta.get("propose_date") or proposed,
                proposer=meta.get("proposer") or (cover.group(2).replace(" ", "") if cover else ""),
                committee=meta.get("committee") or "", title=meta.get("bill_name") or title[:120])


def _won_values(quote: str) -> set[int]:
    """Every money amount literally written in a clause: 25만원, 1인당 300,000원, 연 360만원 …"""
    from backend.nabo_style.support_amounts import won_list
    return set(won_list(quote))


# the state must bear the whole cost: "국가는 … 비용을 … 지원하여야 한다" (no partial or discretionary wording)
STATE_PAYS = re.compile(r"국가[는가].{0,60}비용[을를]?.{0,40}(부담하여야|부담한다|지원하여야|보전하여야|지급하여야)")
PARTIAL = re.compile(r"일부|범위에서|할수있다|100분의(?!100)")


def _ratio_in(text: str, ratio: float, context: str = "") -> bool:
    flat = re.sub(r"\s+", "", text)
    # 개정문 '제3조제2항 중 “70”을 “75”로 한다': the new number is a ratio when the replaced one is written as
    # one in the current text ('100분의 70') — `context` is the bill's operative text with the 대비표
    whole = flat + re.sub(r"\s+", "", context)
    for old, new in re.findall(r"[“\"](\d+(?:\.\d+)?)[”\"][을를][“\"](\d+(?:\.\d+)?)[”\"]로", flat):
        if abs(float(new) - ratio * 100) < 0.01 and re.search(rf"(100분의{re.escape(old)}|(?<![\d.]){re.escape(old)}%)(?![\d])", whole):
            return True
    if ratio == 1 and ("전액" in flat or "100분의100" in flat
                       or (STATE_PAYS.search(flat) and not PARTIAL.search(flat))):
        return True
    pct = round(ratio * 100, 2)
    hits = [float(x) for x in re.findall(r"100분의(\d+(?:\.\d+)?)", flat)]
    hits += [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)%", flat)]
    hits += [float(x) * 100 for x in re.findall(r"(?<![\d.])(0\.\d+)(?![\d])", flat)]
    return any(abs(h - pct) < 0.01 for h in hits)


# ---------------------------------------------------------------- ledger

@lru_cache(maxsize=1)
def _rows() -> tuple[dict, ...]:
    return tuple(ledger.all_rows())


def _row(rid: str) -> dict | None:
    return next((r for r in _rows() if r["id"] == rid), None)


@lru_cache(maxsize=4096)
def _estimate_topic(bill_no: str) -> str:
    """What a precedent estimate was about (its summary and formula): NABO labels rows by its own terms
    ('15~34세 인정인원'), so a search for '구직촉진수당' finds the row only through the estimate's subject (2210844)."""
    path = ledger.SUPPORT_EXTRACTED / f"{bill_no}.json"
    if not bill_no or not path.exists():
        return ""
    k = json.loads(path.read_text(encoding="utf-8"))
    return f"{k.get('summary') or ''} {k.get('formula') or ''}"


PARTIAL_PER_QUERY = 6  # rows matching only the query's key word (5자 이상), after the full matches
YEARLY_TABLES = ("nts_", "fac_")  # 해마다 같은 표가 한 행씩인 공식 통계(국세통계연보 구간표·전국 시설 수): 후보에는 발의일 직전 최신 해만


@lru_cache(maxsize=64)
def _stale_yearly(cutoff: str) -> frozenset[str]:
    """발의일 전에 공개된 같은 표의 지난 해 행 id — 최신 해 하나만 후보로 남겨 한 표가 후보 칸을 채우지 않게."""
    newest: dict[str, dict] = {}
    for r in _rows():
        if (r.get("indicator") or "").startswith(YEARLY_TABLES) and r["published_at"] <= cutoff:
            k = r["indicator"]
            if k not in newest or (r["published_at"], r.get("reference_year") or 0) > (newest[k]["published_at"], newest[k].get("reference_year") or 0):
                newest[k] = r
    return frozenset(r["id"] for r in _rows() if (r.get("indicator") or "").startswith(YEARLY_TABLES)
                     and r["published_at"] <= cutoff and newest[r["indicator"]]["id"] != r["id"])



def _split_row(r: dict) -> bool:
    """분담비율 후보는 비율 행만: '분담'이 추계서 주제에만 걸린 인원·단가 행이 최신순으로 10칸을 채워
    보조율 행을 밀어냄(2206845: 아동수당 인원 행 10개 → 영농정착 국고보조율 70% 행 탈락)."""
    unit, name = r.get("unit") or "", r.get("name") or ""
    return bool(re.search(r"%|ratio|비율", unit) or re.search(r"보조율|분담|부담\s*비율|국비|지방비", name)) \
        and not re.search(r"원|KRW|명|가구|건", unit)

def candidates(queries: list[str], cutoff: str, bill_no: str, limit: int = 14, keep=None) -> list[dict]:
    """`keep` filters before the cut (amount search: money units only) and ranks rows whose own name holds the
    query words above rows matched only through their estimate's topic (2207363: 난임 추계서의 인원·비율 행 40개가
    '1일 지원단가 80,382원' 행을 밀어냄)."""
    seen, out, partial = set(), [], []
    stale = _stale_yearly(cutoff)
    for q in queries:
        terms = q.split()
        key = [t for t in terms if len(t) >= 5]
        n_partial, cap = 0, PARTIAL_PER_QUERY if limit < 100 else 40  # the people catalogue keeps one row per series
        for r in _rows():
            if r["id"] in seen or r["published_at"] > cutoff or r.get("source_bill") == bill_no or r["id"] in stale:
                continue
            if r["id"].startswith("erce:salary:") or (keep and not keep(r)):
                continue
            hay = f"{r['id']} {r['name']} {r['document']} {r.get('note', '')} {_estimate_topic(r.get('source_bill') or '')}"
            if all(t in hay for t in terms):
                seen.add(r["id"])
                out.append(r)
            elif len(terms) > 1 and key and n_partial < cap and all(t in hay for t in key):
                seen.add(r["id"])
                partial.append(r)
                n_partial += 1
        if len(terms) > 1 and not any(all(t in f"{r['id']} {r['name']}" for t in terms) for r in out):
            # 낱말이 조금 다른 이름(검색 '1인당 사무실 면적' ↔ 행 '직원 1인당 사무면적'): 행 이름에 검색어 두 글자 조각이
            # 3/4 이상 있으면 붙인다 — 이름만 본다(추계서 본문까지 보면 아무 행이나 걸림)
            grams = {w[i:i + 2] for w in terms for i in range(len(w) - 1)}
            for r in _rows():
                if n_partial >= cap or r["id"] in seen or r["published_at"] > cutoff or r.get("source_bill") == bill_no \
                        or r["id"] in stale or r["id"].startswith("erce:salary:") or (keep and not keep(r)):
                    continue
                if grams and sum(g in r["name"] for g in grams) >= 0.75 * len(grams):
                    seen.add(r["id"])
                    partial.append(r)
                    n_partial += 1
    official = ("공식", "법령", "통계")
    # official sources first, newest first inside each bucket
    for rows in (out, partial):
        rows.sort(key=lambda r: r["published_at"], reverse=True)
        rows.sort(key=lambda r: not any(w in (r.get("grade") or "") for w in official))
    if keep:  # more query words in the row (name counts double) first; ties keep the official/newest order
        words = {t for q in queries for t in q.split() if len(t) >= 2}

        def hits(r: dict) -> int:
            hay = f"{r['name']} {r['document']} {_estimate_topic(r.get('source_bill') or '')}"
            return (sum(t in hay for t in words) + sum(t in r["name"] for t in words)
                    + 2 * any(w in (r.get("grade") or "") for w in official))  # 공식 행 우선(같은 값의 추계서 인용보다)
        ranked, same = [], set()
        for r in sorted(out + partial, key=lambda r: -hits(r)):  # one row per (value, unit): 401,910원 ×9 → 1
            k = json.dumps([r["value"], r.get("unit")], sort_keys=True, ensure_ascii=False)
            if k not in same:
                same.add(k)
                ranked.append(r)
        return ranked[:limit]
    return (out + partial)[:limit]


def _indicator(r: dict) -> str:
    ind = r.get("indicator") or r["id"].rsplit(":", 1)[0]
    if ind.startswith("support:"):  # precedent rows share a few generic indicators ('support:대상자수'); the series is the name
        return f"{ind}:{re.sub(r'[(（][^()（）]*[)）]', '', r['name']).strip()}"
    return ind


def people_candidates(queries: list[str], cutoff: str, bill_no: str, years: list[int] = ()) -> list[dict]:
    """Keyword hits plus every other people series in the ledger, one row per indicator.

    Keyword search misses synonyms ("수용인원" vs "수용자 수"), so the model also sees the
    whole people catalogue and picks by meaning. Only the newest row usable on the cutoff
    is kept per indicator, so older years of one series cannot crowd out other series.
    Among rows of the same release (e.g. one projection cut into several year windows or
    by sex), the one covering most of the payment years wins, then the both-sexes total.
    """
    pool = [r for r in candidates(queries, cutoff, bill_no, limit=10_000) if not _usable_people(r)]
    # the catalogue holds official series; precedent rows (hundreds of names) come in through keyword hits only
    pool += [r for r in _rows() if r["published_at"] <= cutoff and r.get("source_bill") != bill_no
             and not r["id"].startswith("erce:salary:") and not _usable_people(r)
             and not (r.get("indicator") or "").startswith(("support:",) + YEARLY_TABLES)  # 세법 구간표는 키워드로만
             and r.get("region", "00") == "00"]  # 시도별 행(수백 개)은 키워드로만

    def rank(r):
        v = r["value"]
        covered = sum(str(y) in v for y in years) if isinstance(v, dict) else 0
        # same release date: the latest reference year wins (one series published as several yearly rows)
        return (r["published_at"], int(r.get("reference_year") or 0), covered,
                ":male:" not in r["id"] and ":female:" not in r["id"])
    latest: dict[str, dict] = {}
    for r in pool:
        k = _indicator(r)
        if k not in latest or rank(r) > rank(latest[k]):
            latest[k] = r
    hit = {_indicator(r) for r in candidates(queries, cutoff, bill_no, limit=10_000)}
    return sorted(latest.values(), key=lambda r: _indicator(r) not in hit)


# one program's take-up ratio goes by several names across estimates (2024 '지급률' → 2025 '집행계수')
RATE_SYNONYMS = (("집행계수", "집행률", "지급률"), ("출생순위", "출산순위"), ("구성비", "비중", "비율"))


def _is_ratio(row: dict) -> bool:
    """A share between 0 and 1 (or 0~100 %), as one number or one per year."""
    v = row["value"]
    if isinstance(v, dict) and any(k.isdigit() and int(k) < 1900 for k in v):
        return False  # 나이별 표(생명표 사망확률)는 연도별 비율이 아님 — 통째로 곱하면 한 나이 값이 전체에 곱해짐
    nums = [x for k, x in v.items() if k.isdigit()] if isinstance(v, dict) else [v]
    k = 100 if row.get("unit") == "%" else 1
    return bool(nums) and all(isinstance(x, (int, float)) and 0 < x / k <= 1 for x in nums)


MULTIPLIER_UNIT = re.compile(r"^(명|인|건|자녀|가구|세대)\s*/\s*(가구|명|인|건|세대|자녀)$")


def _is_multiplier(row: dict) -> bool:
    """비율이 아니라 그대로 곱하는 배수(가구당 평균 자녀 수 1.4명/가구) — 100으로 나누지 않는다."""
    v = row["value"]
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 1 < v <= 20 and bool(MULTIPLIER_UNIT.match(row.get("unit") or ""))


def _rate_candidates(queries: list[str], cutoff: str, bill_no: str) -> list[dict]:
    """Ratio rows for the queries and their synonyms, newest first so the latest record leads."""
    words = list(queries)
    for same in RATE_SYNONYMS:
        words += [q.replace(a, b) for q in words for a in same if a in q for b in same if b != a]
    # one query must not fill every slot with past years of one series ('총인구 대비' → 읍·면부 비율 2018~2024):
    # keep each series' newest row, then take the queries' hits in turn
    per_query = []
    for q in dict.fromkeys(words):
        latest: dict[str, dict] = {}
        for r in candidates([q], cutoff, bill_no, limit=10_000):
            if not _is_ratio(r):  # 인원·금액 행이 14칸을 채워 지급률이 밀려나지 않게(2206822: 아동수당 97.2% 누락)
                continue
            k = _indicator(r)
            if k not in latest or r["published_at"] > latest[k]["published_at"]:
                latest[k] = r
        per_query.append(list(latest.values()))
    rows: dict[str, dict] = {}
    for i in range(max(map(len, per_query), default=0)):
        for hits in per_query:
            if i < len(hits) and len(rows) < 14:
                rows.setdefault(hits[i]["id"], hits[i])
    return sorted(rows.values(), key=lambda r: r["published_at"], reverse=True)


def _brief(r: dict) -> dict:
    from backend.nabo_style.display import as_of_ko, by_year, clean_name, unit_ko
    v = by_year(r)
    if isinstance(v, dict):  # 연도 계열은 12개까지, 구간표·시설 구분표(총급여 17칸, 노인복지시설 26칸 등)는 잘리지 않게 30개까지
        v = dict(list(v.items())[:12 if all(str(k).isdigit() for k in v) else 30])
    as_of = r.get("as_of") or r.get("reference_year")
    return dict(id=r["id"], name=r["name"][:80], label=clean_name(r["name"]), value=v, unit=r.get("unit"),
                unit_ko=unit_ko(r.get("unit")), as_of=as_of, as_of_ko=as_of_ko(as_of),
                publisher=r.get("publisher") or "", source=f"{r.get('publisher', '')} {r['document']}"[:90],
                published_at=r["published_at"], grade=r.get("grade"), note=(r.get("note") or "")[:90])


def _hit_ids(queries: list[str], cutoff: str, bill_no: str) -> set[str]:
    return {r["id"] for r in candidates(queries, cutoff, bill_no, limit=10_000)}


def _people_txt(rows: list[dict], hit: set[str]) -> str:
    """인원 후보를 요청문에 싣는 글: 검색어에 걸린 행은 값까지 전부, 나머지 공식 통계 목록은 이름·단위·연도 범위 한 줄씩.
    목록 전체를 값까지 실으면 요청문이 수십만 자가 되어 AI가 다 읽지 못한다 — 뜻으로 고를 수 있게 이름은 다 남긴다."""
    full = [json.dumps(_brief(r), ensure_ascii=False) for r in rows if r["id"] in hit]
    rest = []
    for r in rows:
        if r["id"] in hit:
            continue
        v = r["value"]
        ys = sorted(k for k in v if str(k).isdigit()) if isinstance(v, dict) else []
        span = f"{ys[0]}~{ys[-1]}" if len(ys) > 1 else str(r.get("as_of") or r.get("reference_year") or "")
        rest.append(f"{r['id']} | {r['name'][:60]} | {r.get('unit') or ''} | {span}")
    return "\n".join(full + (["(아래는 검색어에 걸리지 않은 공식 통계 목록 — 'id | 이름 | 단위 | 연도 범위'만. 뜻이 맞으면 id를 그대로 고르면 코드가 값을 읽습니다)"] + rest
                             if rest else []))


def _usable_people(r: dict) -> str:
    v = r["value"]
    nums = list(v.values()) if isinstance(v, dict) else [v]
    if not nums or not all(isinstance(x, (int, float)) for x in nums):
        return "값이 숫자가 아님"
    unit = r.get("unit") or ""
    if "원" in unit or "%" in unit or "KRW" in unit:  # KRW/person/day is a daily amount, not people (2207363)
        return f"인원 단위가 아님({unit})"
    if unit and not any(u in unit for u in PEOPLE_UNITS) and not re.match(r"개(?!월)", unit):
        return f"인원 단위가 아님({unit})"  # '개': 단체·조직 수(어촌계 등 받는 단위), '개월'은 제외
    return ""


# ---------------------------------------------------------------- pipeline

READ_PROMPT = """당신은 국회예산정책처(NABO) 비용추계 담당자입니다. 아래 의안 원문을 읽고 현금 지원금(수당·지원금·기본소득 등 사람에게 정액 지급) 비용추계 설계를 JSON으로 작성하세요.
[담당자 작업 순서 — 모든 의안에 같은 순서로]
1 읽기: 개정 조문·제안이유·현행법. 무엇이 생기고, 무엇이 바뀌고, 무엇이 없어지는지(제안이유가 밝힌 폐지·통합 포함). 지급연도에 시행되는 법이 발의일 법과 다르면 그 법을 현행으로 봄.
2 요인·판단: 조문마다 추계 / 1·2·3호 / 재정영향없음. 금액·기준을 위임했거나 재량이어도 빌릴 근거(유사 법률 산식·유사 사례 금액·공개 계획액·과거 같은 기능 결산)가 있으면 추계(국회예산정책처 지급 조문 79/101).
3 선례: 가장 비슷한 선례 1건과 그 뒤 현행법 변경을 대조(다수결 아님).
4 전제: 추계기간, 물가·임금 전망, 빌린 금액의 비율·횟수 가정(근거 문장과 함께).
5 변수: 대상 × 단가 × 기간. 금액마다 자기 근거대로 연장(법률 고정액 동결 · 시행령으로 올려 온 금액은 과거 인상률 · 개정안이 물가 연동을 정하면 물가 전망 · 개정 금액이 고정이면 빼는 현행 금액도 동결). 감액 규정이 있으면 법정액 대신 실지급 평균.
6 자료 요청: 공개 자료(법령·공식 통계·예산서·선례)로 채울 수 있는 값은 직접 채움. 부처만 아는 값만 비워 두어 요청 — 공개 통계를 요청으로 넘기지 않음.
7 계산·결과: 코드가 계산하고 합계·전제를 점검.

규칙
- 제안이유가 아니라 '법률 제 호' 이후의 개정 조문(본문·부칙)을 근거로 합니다.
- clauses.quote는 원문에서 글자 그대로 복사하되, 읽기 좋게 띄어쓰기만 넣으세요(검증은 공백을 무시합니다). 요약·의역 금지. 20~120자.
- clauses.id는 '제5조①', '제3조②2호', '부칙 제1조'처럼 씁니다.
- groups는 '대상자 수 × 1인당 지급액'으로 계산되는 대상 그룹입니다. 제외 대상은 sign=-1, 추가 대상은 sign=1.
  · 그룹끼리 겹치면 안 됩니다. 하위 자격(예: 결혼이민자, 난민)이 더 큰 통계 집단(예: 장기체류 외국인)에 이미 포함되면 별도 그룹을 만들지 말고 큰 그룹의 why에 포함 사실을 적으세요.
  · 공식 통계로 셀 수 없을 만큼 작거나 측정 불가능한 그룹은 groups가 아니라 not_estimated에 넣으세요.
  · amount_kind는 1인당 지급액의 근거입니다. 쓰지 않는 칸은 "", 0, [], false.
    - "조문 금액": 개정 조문에 원 단위 금액이 있음. amount_min_won/max_won은 그 금액(범위면 하한·상한, 정액이면 같은 값), amount_clause_id는 그 조문.
    - "조문 산식": 금액이 기준값×비율로 정해짐(예: "1인 가구 기준중위소득의 100분의 40"; 감액률·가산률을 바꾸는 개정이면 그 차이만큼의 비율). amount_base는 {bases} 중 하나, amount_ratio는 조문의 비율(0~1), amount_clause_id는 그 조문, amount_min/max_won=0.
      조문이 법령상 정의 없는 기준(예: '최저생계비', '최저임금 수준')만 쓰고 비율을 적지 않았으면, 그 기준을 대신하는 공식 기준값과 비율 시나리오를 amount_scenarios에 쓰세요(예: 최저생계비 → 기준중위소득 1인가구 × [0.32, 0.60] — 생계급여 선정기준·채무자회생 생계비 수준). amount_ratio는 그중 낮은 값, amount_why에 각 비율의 근거를 적으세요. 비율은 '가정'으로 표시되고 시나리오별로 따로 계산됩니다. 이전 추계서의 연도별 전망 행보다 이 산식을 먼저 씁니다(공표값에서 직접 연장).
      부칙이 상향 일정을 대통령령에 맡기면(예: "3년을 넘지 아니하는 범위에서 단계적으로 상향"): 시행일이 날짜로 정해져 있으면 amount_phase에 연도별 비율 가정(최종 비율 이하, 적힌 연도만)을 쓰고 amount_why에 근거를 적으세요(가정으로 표시).
      단계 방식은 가장 비슷한 선례를 따릅니다(국회예산정책처 같은 제도 2건이 갈림): ① 목표 차액(목표 − 현행)을 해마다 1/3씩 늘림 — 비율을 목표의 1/3·2/3·3/3로 적으면(예 40% → 0.133333·0.266667·0.4) 코드가 차액 단계로 바꿉니다,
      ② 그 해 기준금액에 곱할 비율을 직접 올림(예 목표 40%를 30%·35%·40%) — 이 비율은 현행 지급액 비율(현행 월액 ÷ 기준금액)보다 높아야 합니다(인상 개정이 첫해에 깎이면 안 됨).
      시행일이 '공포 후 n개월'이면 첫 추계연도부터 목표 비율 전액으로 두세요(amount_phase=[]) — 국회예산정책처 참전명예수당 2건 중 이 경우 1건 전액(약한 근거).
      현행 지급액을 빼는 그룹(sign -1)은 현행 단가가 해마다 올라 왔으면 amount_indexed=true(최근 인상률로 연장, 동결 금지).
    - "법령 금액": 금액이 현행 법령(시행령 등) 조문에 있음. 현행 제도 확대에서 현행 지급액을 빼는 그룹, 또는 금액을 대통령령에 맡긴 신설 급여가 같은 성격의 기존 제도 금액을 빌릴 때. amount_law(법령 정식 명칭, 예 "○○법 시행령"), amount_article(예 "제7조"), amount_min/max_won(그 조문의 금액). 코드가 발의일 당시 시행 중인 조문에서 금액을 확인합니다. 제안이유에 적힌 금액만으로는 쓰지 마세요.
    - "원장 금액": 금액이 법령이 아니라 고시·지침·예산 자료에 있음. amount_queries에 기준정보 원장 검색어(예 "정주생활지원금 월 지급액"), amount_min/max_won=0. 원장에 없으면 웹에서 찾습니다.
    - "웹 단가": 금액을 대통령령에 맡긴 신설 급여가 비슷한 제도의 단가를 빌리는데, 그 단가가 법령 조문이 아니라 고시·공고·보도자료에 있음(예: 긴급복지 생계지원 금액, 사업안내의 1인당 지원 단가). amount_analog에 그 제도, amount_queries에 웹에서 찾을 단가 설명(예 "긴급복지 생계지원 금액 가구원수별"), amount_scenarios(같은 수준이면 [1]), amount_min/max_won=0. 웹 단가·연동 상승분도 코드가 원장(단가표)을 먼저 보여 주고, 없을 때만 웹에서 찾습니다.
    - "연동 상승분": 조문이 지급액을 '전년도 금액에 ○○(다른 제도 단가)의 상승분을 반영'하도록 정함(예: "전년도 수당액에 통·이장 기본수당 인상분을 반영하여 정함").
      늘어나는 돈은 그 단가가 해마다 오른 금액(원)입니다 — 현행 지급액에 인상률을 곱하지 않고, 이전 해 인상분을 누적하지도 않습니다(그해 단가 − 전년 단가).
      amount_queries에 그 단가 검색어(연령·구분별), amount_indexed=true(코드가 공표 연도 이후를 최근 평균 증가율로 연장), amount_analog="", amount_scenarios=[], amount_min/max_won=0.
      현행 지급액을 빼는 그룹은 만들지 않습니다(이미 증가분만 셈).
  · 조문 금액에 물가 연동 의무가 붙으면(예: "매년 물가상승률을 고려하여/반영하여 지급액을 조정") amount_indexed=true —
    "물가상승률 등을 고려하여 지급액 변경 여부를 검토"처럼 검토 의무만 있어도 같습니다. 코드가 국회예산정책처 소비자물가 전망으로 첫 지급연도부터 매년 올립니다(NABO 8/9건). 조정 폭을 대통령령에 범위로 맡기거나
    "추가로 지급할 수 있다"처럼 재량이면 false로 두고 not_estimated에 적으세요(NABO 3/3건 추계 곤란).
  · amount_indexed: 기준값이나 현행 금액이 매년 새로 정해지거나 인상되어 온 것이면 true — 코드가 발의일 이전 공표된 최근 5개년 연평균 증가율로 이후 연도를 연장합니다(NABO 관행). 정액으로 고정된 금액이면 false.
  · amount_cpi_linked: 그 금액을 현행 법령이 매년 물가(소비자물가변동률)에 맞춰 조정하도록 정해 둔 것이면 true(예: 기초연금 기준연금액 — 「기초연금법」 제5조). 이때 amount_indexed도 true.
    코드가 최근 증가율 대신 마지막 공표값을 국회예산정책처 소비자물가 전망으로 매년 올립니다(NABO 기초연금 추계서 7/8건). 아니면 false.
  · amount_analog: 다른 제도의 금액을 빌렸으면 그 제도 이름, 아니면 "".
    빌리는 금액은 성격이 비슷한 정부·지자체 제도의 지급액(법령·고시·훈령·지침에 정한 금액, 사업 단가)입니다.
    평균 월세·평균 임금 같은 시장 통계는 빌리지 않습니다(NABO 준용 사례 24건 모두 제도 금액, 시장 통계 0건; 예: 통·이장 기본수당, 참전명예수당).
    조문이 금액을 실제 비용(실제 임차료·실비·실제 진료비 등)의 범위로 정하면, 그 비용을 정부 제도가 정한 기준 금액으로 근사합니다
    (예: 실제 진료비 → 건강보험 수가). 이때도 amount_analog에 그 제도, amount_queries에 그 제도 금액 검색어를 씁니다.
    금액은 발의일 당시 시행 중인 최신 기준을 씁니다. 이전 추계서의 금액(그 당시 값)은 최신 금액을 찾지 못할 때만 쓰고 amount_why에 그 기준 시점을 적으세요. 빌렸으면 amount_scenarios에 적용 비율 시나리오(예 [0.5, 0.75], 같은 수준이면 [1])를 쓰고 amount_why에 왜 그 제도·비율인지 적으세요. 시나리오 최소·최대가 하한·상한이 되고 '가정'으로 표시됩니다.
  · 비율 시나리오는 다른 제도의 금액을 빌려 '얼마를 줄지 합리적으로 예측하기 어려울 때' 씁니다(국회예산정책처 비율 시나리오 17건의 근거가
    거의 모두 이 문구). 대상 규모와 상관없이 씁니다 — 같은 제도 금액을 빌린 정답지들은 대상이 원래 제도보다 적어도 많아도 같은 비율 시나리오를 썼습니다.
    같은 제도의 금액을 그대로 잇는 경우(승계, 현행 수당 준용)는 [1].
    대상이 빌려 온 제도보다 수백 배 크면 지급 횟수도 줄일 수 있습니다(매월 대신 1년에 1회 — 약한 근거, 수 배 규모면 매월 그대로).
    이때 times_per_year=1, amount=빌린 월액, why에 두 제도의 대상 규모 비교를 적으세요.
  · 시행령 기준액과 실제 지급액이 다른 급여(사격일수·전입시기·거주일수 감액, 조기 취업으로 지급 중단 등 감액 규정이 있는 급여)는
    국회예산정책처가 1인당 실지급 평균을 씁니다(실적 평균 57건 vs 법정 기준액 116건 — 감액 규정이 있을 때만 실적). 실지급 평균이 원장·공개 자료에
    없으면 법정 기준액을 쓰지 말고 amount_kind="원장 금액"으로 그 실지급 평균 검색어를 써서 값 입력을 받으세요(부처 자료).
  · 금액이 '○○원 이상'처럼 하한만 있고 실제 금액을 위원회·지자체가 정하면 하한액을 쓰고 동결합니다(물가 조정 문구가 있어도 조정 폭이 재량이면 동결).
  · 월 지급이면 amount는 월액, times_per_year=12. 1회성이면 1. 연액이면 1. pay_months는 평소 0.
  · 조문이 "N개월분"을 한 번에 지급하면(예: "6개월분의 생계비를 지원") amount는 월액, pay_months=N, times_per_year=1 — 그해 새로 해당한 사람이 1인당 월액×N을 한 번 받습니다.
  · 최대 N개월 지급하는 수당은 실제 평균 지급 개월(실적, 예: 최대 6개월 중 평균 5.2개월)이 원장 후보·선례에 있으면 pay_months=그 평균,
    times_per_year=1 — 최대치 N개월을 그대로 쓰면 과대입니다. 코드가 원장에서 그 숫자를 확인합니다(없으면 최대 개월).
  · 고용보험 휴가 급여처럼 하루 단위로 주는 급여는 amount=1일 지급단가(현행 상한액 ÷ 지급일수),
    times_per_year=이번 개정으로 늘어나는 지급일수(a일→b일이면 b−a, 신설 n일이면 n) — 사람마다
    1년에 한 번 휴가를 쓰는 것으로 봅니다(국회예산정책처 관행: 출생아 × 수급 비중 × 1일 단가 × 늘어난 일수).
    재원이 고용보험기금·산재보험기금 등 사회보험 기금이면(지급 주체가 '공단'이어도) split.own_payer="국가", why에 그 기금 이름.
  · 보험료 지원은 amount=1인당 월 지원액(기준소득월액 × 보험료율 × 지원 비율), times_per_year=12(또는 지원 개월 수).
  · first_year_months: 월 지급인데 부칙이 정한 시행 날짜가 첫 지급연도 중간이면 그해 지급 개월 수(예: '2027년 3월 1일' 시행 → 10), 아니면 0(공포 후 n개월은 0 — 아래 payment_years).
  · 기존 사업(현행 급여)의 금액이나 대상을 늘리면 그 사업의 모든 그룹(추가 지급 그룹 포함)에 needs_rate=true, rate_queries에 그 사업의 집행계수·집행률(예 "기초연금 집행률") — 기존 실적이 있는 비율이라 곱합니다.
  · only_years: 특정 연도에만 지급되는 그룹이면 그 연도들, 아니면 빈 배열.
  · bill_share_parts: 대상이 법률이 정한 인구 비율로 정해지면(예: 수급자를 65세 이상의 100분의 70 → 100분의 75로 확대) 그 비율을 조문별로 적으세요 —
    늘어난 구간만 세는 그룹이면 [개정 비율(sign 1), 현행 비율(sign -1)], 비율 전체면 [그 비율]. clause_id는 그 비율이 글자로 적힌 clauses의 id(현행 비율은 신·구조문대비표 현행 칸 인용도 됨).
    코드가 비율을 인용에서 확인하고 합(Σ sign×ratio)을 인원에 곱합니다. 이때 search_queries는 그 비율의 모집단(예 "65세 이상 인구", "장래인구추계 65세 이상"). 해당 없으면 [].
  · coverage_scale_parts: 같은 법안이 대상 비율을 넓히는데(70%→75%) 이 그룹의 인원 비율이 현행 범위 실적(예: 65세 이상 대비 부부 2인 수급자 비율)이면
    [{{개정 비율, role "new"}}, {{현행 비율, role "old"}}] — 코드가 인원에 개정÷현행(75/70)을 곱합니다(NABO: 대상이 넓어져도 유형별 수급자 비중 유지 가정).
    늘어난 구간만 세는 그룹(bill_share_parts를 쓴 그룹)과 비율 변경이 없는 법안은 []. clause_id 규칙은 bill_share_parts와 같습니다.
  · amount_queries는 짧은 단어 1~2개짜리 검색어 여러 개로 쓰세요(예: "임차료", "진료비 단가", 빌리는 제도 이름). 원장에는 이전 추계서에서 뽑은 단가도 있습니다.
  · search_queries: 기준정보 원장에서 이 그룹의 인원을 찾을 짧은 검색어 3~6개(공백으로 구분된 단어는 모두 포함되어야 검색됨). 예: "주민등록인구", "65세 이상 인구", "농가인구", "장기체류 외국인", "독립유공자".
  · needs_rate: 신청률·수령률·지급률 같은 비율은 같은 급여를 이미 지급해 온 기존 사업의 실적이 있을 때만 true, 그리고 rate_queries에 그 실적 검색어.
    신설 급여나 새 대상은 요건 해당자 전원이 받는다고 보고 false입니다(NABO는 임의 가정을 피함).
    세입자 비율·해지 비율처럼 실적이 없는 비율은 곱하지 말고 why에 한계로 적으세요.
  · 인원은 '기준 모집단 × 비율'로 설계합니다(국회예산정책처 현금지원 추계 중 인원 산식이 있는 160건 중 약 124건).
    대상자 수를 통째로 찾거나 요청하지 말고, 전체(예: 출생아 전체)에서 다른 제도 수급자를 여러 그룹으로 빼는 방식도 피합니다.
    - 기준 모집단: 공식 전망(장래인구추계, 국회예산정책처 중기재정전망의 가입자 수) 또는 현행 수급자·등록자 실적.
    - 비율: 공개 통계나 실적 비율(연령별 사망률, 가입자 대비 급여 수급 비중, 인구 구성비, 과거 발생률).
      예: 승계가 생기는 급여는 아래 succession 방식, 출산·사고처럼 사건마다 주는 급여는
      그 가입 유형(지역가입자·피보험자·종사자) 수 × 과거 발생률. 이 비율은 지급률이 아니므로 아래 needs_rate의 '신설 급여는 false' 예외입니다.
    - 부처 자료가 필요하면 기준 실적(예: 현 수급자 연령별 현황)만 요청 대상으로 남기고, 비율은 공개 통계로 채웁니다.
    - 단가가 등급별로 다르면(훈격·장애등급 등) 상·하한 범위로 두지 말고 등급별 인원 비중으로 가중한 평균을 쓰며, 비중이 부처 자료면 그것을 요청합니다.
  · 대상자는 사람 단위 행정등록 자료(농어업경영체 등록, 보훈 수급자 명부, 주민등록, 장래인구추계 연령별 인구)로 셉니다.
    가구·농가·경영주 수는 급여가 가구 단위일 때만 씁니다. 등록 자료로 특정할 수 없는 하위 범주(법인 종사자 등)는 빼고 why에 적으세요.
  · succession: 수급자가 사망하면 배우자(유족)에게 수급권이 넘어가는 그룹이면 true, 아니면 false.
    국회예산정책처 방식: 현 수급자 실적(연도별)을 연평균 증감률로 연장하고, 해마다 줄어든 인원을 그해 사망자로 봅니다.
    신규 승계 배우자 = 사망자 × 유배우자율, 누계 = 전년 누계 × (1 − 배우자 사망률) + 신규(시행 후 사망자부터 누적).
    search_queries는 원래 수당의 수급자 실적, needs_rate=true, rate_queries에 "유배우자율"과 "배우자 사망률"을 넣으세요.
    생명표 연령별 사망확률(나이별 표)을 비율로 곱하지 마세요.
  · 진료비 지원(보훈병원·위탁병원 진료비 감면을 새 대상에게 넓힘)은 의료기관마다 그룹을 따로 둡니다(국회예산정책처 1건 — 약한 근거).
    인원 = 이번에 새로 지원받는 급여 종류의 인원 합(현행법이 이미 지원하는 종류는 뺌) × 유배우자율(배우자가 대상일 때) × 연령 비율(예 75세 이상, 조문에 있을 때).
    지급액 = 1인당 1회 진료 지원단가(amount_kind "원장 금액", amount_indexed=true), times_per_year=1, amount_queries에 "진료단가"와 "수진횟수".
    코드가 1인당 연 수진횟수 실적과 진료단가를 각각 최근 5년 연평균 증감률로 연장해 곱합니다.
    search_queries는 대상 종류별 인원과 그 수급자 실적, needs_rate=true, rate_queries에 "유배우자율"·연령 비율.
  · people_multiplier: 인원이 '뽑는 인원'인데 지급 대상은 그보다 많은 '시험 응시자'(예: 면접시험 응시자에게 면접수당)이면,
    법령이 정한 합격 배수(예: 「공무원임용시험령」 제25조 "선발예정인원의 1.5배수", 「지방공무원 임용령」 제50조 "150퍼센트")를
    value=1.5, law=그 법령 정식 명칭, article=조문(예 "제25조")으로 쓰세요. 코드가 발의일 당시 시행 조문에서 그 배수를 확인하고 인원에 곱합니다
    (국회예산정책처 면접수당 추계 2/2건: 신규임용 인원 × 면접대상 배수 1.5 — 약한 근거). 해당 없으면 value=0, law="", article="", why="".
  · 개정이 괄호·단서·'제외한다' 문구의 위치만 옮기면(신·구조문대비표의 현행과 개정을 나란히 비교) 옮긴 문구가 이제 누구에게 걸리는지로
    대상을 정하세요. 예: '(부양가족연금액은 제외한다)'가 감액 계산 문구에서 지급액 문구 뒤로 옮겨지면 감액 구간 전체에 부양가족연금이
    지급됩니다 — 같은 개정의 다른 변경(특정 구간 감액 삭제)의 대상으로 좁히지 마세요(국회예산정책처 1건 — 약한 근거).
  · 대상에 연령 조건(예 "65세 이상의 특수임무공로자")이 있으면 who에 그 조건을 그대로 적고, 인원은 그 연령의 인원이어야 합니다.
    전 연령 인원만 있으면 needs_rate=true로 두고 rate_queries에 연령 비율(예 "65세 이상 비율")을 넣으세요. 코드는 연령 구분이 없는 행을 연령 비율 없이 쓰지 않습니다.
  · 대상이 전체 인구(또는 특정 연령 인구) 중 일정 비율인 집단이면(예: 등록 농어업인 전체, 농어촌(읍·면) 거주 주민 전체, 0~17세 중 둘째 자녀) 그룹 하나로 만들고
    인원 = 장래인구추계의 그 인구(총인구 또는 해당 연령) × 그 집단의 비율로 셉니다. 과거 한 해 인원을 추계기간 내내 고정하지 않습니다.
    노인 급여(기초연금 수급자, 부부 2인 수급자 등)도 같습니다: 65세 이상 장래인구 × '65세 이상 인구 대비 수급자 비율'(공식 연보)이며,
    수급자 실적을 자체 추세로 늘리지 않습니다(노인 인구 증가가 이미 장래인구에 들어 있음).
    비율이 연도별 통계(예: 출생순위별 구성비)면 코드가 연도별로 적용하고 추세로 연장합니다.
    search_queries에 "장래 총인구", "총인구 전망", needs_rate=true, rate_queries에 "총인구 대비"와 집단 이름(예 "읍·면부 인구 비율", "지급대상자 비율").
    이 비율은 지급률이 아니라 인구 구성비라서 아래 needs_rate 원칙의 예외입니다. 농업인·어업인처럼 등록부가 여러 개여도 이 경우는 나누지 않습니다.
    농어민·농어업인 기본소득처럼 대상이 '농어업경영체에 등록한 농업인·어업인 전체'이면 위 경우입니다: 등록부별 인원을 더하지 말고
    장래 총인구 × '총인구 대비 (농어민) 지급대상자 비율'(국회예산정책처 선례 4건 — 약한 근거)로 셉니다.
  · 그 밖에 정의 조문이 여러 등록부의 사람을 함께 가리키면(예: 특정 직군 종사자 + 특정 수급자) 등록부마다 그룹을 따로 만드세요.
    같은 사람이 여러 등록부에 있을 수 있으면 why에 중복 가능성을 적으세요(실측 중복 인원이 있으면 sign=-1 그룹).
  · 지급정지·수급권 상실·환수·부정수급 사유에 해당하는 사람은 신설 급여에서는 자료가 없어 빼지 않습니다
    (NABO 10/10건 '해당자 자료 부재로 고려하지 않음'). sign=-1 그룹으로 만들지 말고 not_estimated에 적으세요.
  · 거주기간 요건(1~2년 거주 등)·대통령령 위임 기준은 비율 근거가 없으면 반영하지 않고 not_estimated에 적으세요.
  · 국가 현행 제도를 확대하면 현행 대상(또는 현행 지급액)을 sign=-1로 빼서 순증분만 셉니다. 지자체 자체 지급액은 빼지 않습니다.
  · 새로 받는 급여 때문에 국가가 주던 다른 급여가 끊기면(예: 보상금을 받게 된 사람의 생활지원금 지급 중단) 그 급여를 받던
    사람 × 그 급여 단가를 sign=-1 그룹으로 뺍니다(국회예산정책처 4건: 지급 중단·중복 금지·대체). 끊기는 근거가 조문에 없고 제안이유에만 있어도
    (예: "기존 ○○수당을 폐지하고 장려금으로 통합") 국회예산정책처는 그 폐지를 전제로 기존 급여를 뺍니다 — 제안이유 문장을 why에 인용하세요.
    끊기는 사람 수가 부처 자료면 근거 없음으로 두어 값 입력을 받습니다.
- payment_years: 1회성이면 그 해. 매년 지급이면 시행일(부칙)이 속한 해부터 5년(NABO 관행). 시행일이 공포 후 n개월이면 국회 심사기간을 고려해
  국회예산정책처 다수 관행대로 정하세요: 공포 후 6개월 — 1~6월 발의면 다음 해부터(319/425건), 7~12월 발의면 다다음 해부터(529/677건);
  다만 경계는 6월 20일 무렵입니다 — 6월 21일 이후 발의는 다다음 해부터(현금지원 정답지 6월 하순 12/18건,
  6월 상순 4/4건·중순 12/18건은 다음 해);
  공포 후 3개월 — 1~6월 발의면 다음 해부터(61/64건), 7~8월 발의도 다음 해부터(34/45건), 9월 발의는 반반(다음 해 11·다다음 해 13건,
  이유를 적으세요), 10~12월 발의는 다다음 해부터(30/36건; 회답이 11~12월이면 24/32건이 다다음 해);
  '공포한 날부터 시행'(유예 없음)이면 국회예산정책처 관행: 1월 발의는 발의한 해부터(13/21건 — 연초라 그해 안에 시행·집행될 수 있음),
  2~6월 발의는 다음 해부터(58/73건), 7~12월 발의는 다음 해부터(87/144건, 다다음 해 55건). 1회성 지급도 같은 해를 씁니다.
  기존 사업이 이미 진행 중(신청 접수·심의 중)이라 같은 절차로 바로 지급되면 그 점을 근거로 적으세요.
  지원 기한·신청기간·존속기간을 늘리는 개정이면 5년 관행 대신 늘어난 기간 전체를 셉니다: 현행 기한 다음 해부터 새 기한까지
  (현금지원 정답지 4/4건 — 5년 연장 5년, 7년 연장 7년, 10년 존속 10년). 늘어난 기간이 5년보다 길어도 자르지 마세요.
  이렇게 정한 첫해는 1월부터 1년치를 다 셉니다(현금지원 추계 47/48건). '공포 직후 시행해 첫해 중간부터'로 가정하지 말고 first_year_months=0.
  first_year_months는 부칙이 특정 날짜(예 '2027년 3월 1일')를 시행일로 정해 그해 중간에 시작할 때만 씁니다.
- split: 법안 조문이 선례보다 우선입니다. 국가·지자체 분담이 조문에 비율로 있으면 in_bill=true와 national_ratio(0~1), clause_id.
  비율 숫자가 없어도 국가가 그 비용을 부담·지원·보전하여야 한다고 의무로 정하면(예: "국가는 … 요청받은 비용을 … 지원하여야 한다", "국가가 부담한다") 국가 전액이므로 in_bill=true, national_ratio=1, 그 조문 id.
  분담 규정이 아예 없거나 "예산의 범위에서 일부를 지원할 수 있다"처럼 일부·재량이면 in_bill=false, national_ratio=0, 선례 검색어(search_queries: 예 "국고보조율", "분담")를 쓰세요.
  개정안이 고치는 급여를 현행 법률상 국가(중앙행정기관의 장)가 직접 지급하고 지자체가 분담하지 않으면(예: 보훈급여) in_bill=false로 두고 national_program_article에 그 현행 법률 조문(예 "제6조")을 쓰세요. 코드가 발의일 당시 현행 조문을 열어 국가 직접 지급을 확인하면 국가 100%로 계산합니다. 아니면 "".
  국고보조가 아니라 지급하는 기관이 자기 예산으로 주는 돈이면 own_payer를 쓰세요: 국가기관(중앙행정기관·국가 시험실시기관 등)이 주면 "국가",
  지방자치단체(장)·교육감이 자기 직원·주민에게 조례 등으로 주면 "지방". own_payer_clause_id는 지급 주체가 적힌 clauses의 id(예: "시험실시기관의 장은 … 면접수당을 지급하여야 한다").
  코드가 그 조문 인용에서 지급 주체를 확인하면 국가 100% 또는 지방 100%로 계산합니다. 해당 없으면 own_payer="", own_payer_clause_id="".
  "국가 100분의 X 이상"처럼 하한만 있고 X ≥ 50이면 in_bill=true, national_ratio=X/100. (NABO는 기존 국고보조사업이면 현행 평균 보조율, 규정이 없는 신설 급여는 보통 50:50으로 가정)
  new_without_rule: 기존 국고보조사업이 아닌 신설 급여(제정안의 기본소득·수당 등)이고 조문에 분담 비율이 없으면 true — 다른 사업의 보조율 행을 고르지 않았을 때 코드가 국비·지방비 50:50으로 가정합니다(NABO 기본소득 추계 5/5건 "명시적인 분담률을 정하고 있지 않으므로 50:50으로 가정"). 기존 사업 확대면 false.
- not_estimated: 비용이 생기지만 이번 추계에서 다루지 않는 항목(위원회 운영, 실태조사, 행정비용, 하위법령 위임으로 규모를 알 수 없는 것 등)과 이유.
- 사람마다 금액이 다른 급여(퇴직수당·연금 지급률 변경 등)도 '대상 인원 × 1인당 평균 차액(개정안 − 현행)'으로 같은 구조입니다 —
  is_cash_support=true, 그룹은 직종·성별 등 자료가 나뉘는 단위로, 1인당 평균 차액은 원장·부처 자료(없으면 값 입력 요청).
- 현금 지원금 법안이 아니면 is_cash_support=false와 이유를 쓰고 groups는 빈 배열.
- 숫자를 만들어내지 마세요. 인원 수는 쓰지 않습니다(원장에서 찾음). 지급액 숫자는 조문 금액·법령 금액일 때만 씁니다.
- summary는 이 법안이 무엇을 하는지 2문장.

의안번호: {bill_no} / 발의일: {cutoff}
=== 의안 원문 ===
{text}"""

MORE_PROMPT = """당신은 NABO 비용추계 담당자입니다. 코드가 기준정보 원장(발의일 {cutoff} 이전 공개 자료만)에서 그룹별 후보를 꺼냈습니다.
웹으로 가기 전에, 원장에 맞는 행이 정말 없는지 확인하는 단계입니다.
그룹·종류(인원/지급률/단가)마다:
- 후보 중에 범위·기준시점이 맞는 행이 있으면 ok=true, more_queries=[].
- 없으면 ok=false, more_queries에 다른 검색어 2~6개 — 같은 뜻의 다른 말(지급률·수급률·집행률, 수급자·지급인원·대상자),
  상위·하위 집단(65세 이상 인구 → 장래인구추계 65세), 같은 제도를 다룬 이전 추계서의 표현, 통계 이름(예 "장래인구추계", "보훈통계")을 씁니다.
  짧은 단어 1~3개짜리로(공백으로 구분된 단어는 모두 포함되어야 검색됨). why에 지금 후보가 왜 안 맞는지.
- 공개 통계로는 원래 없는 부처 자료(예: 미신청자 수, 부처 명부의 연령별 현황)라고 판단되면 ok=false, more_queries=[], why에 그 이유.

{groups}
"""
MORE_SCHEMA = _obj({"groups": ARR(_obj({"name": S, "kind": {"type": "string", "enum": ["인원", "지급률", "단가"]},
                                         "ok": B, "more_queries": ARR(S), "why": S}))})

PICK_PROMPT = """당신은 NABO 비용추계 담당자입니다. 각 대상 그룹의 인원(또는 지급률)으로 쓸 기준정보 원장 행을 후보 중에서 하나 고르세요.
최대 N개월 지급하는 급여인데 후보에 실제 평균 지급 개월·평균 지급횟수(실적) 행이 있으면 months_ledger_id에 그 행 id를 넣으세요
(최대 개월 대신 평균을 곱합니다 — NABO 관행). 연 지급 횟수 행(단위 '회/년', 예: 설·추석 명절 2회)이 있으면 그 행도 months_ledger_id에 넣으세요 — 코드가 연 횟수로 곱합니다. 없으면 "".

규칙
- 공식 통계 행을 먼저 고르세요. 이전 추계서에서 뽑은 행(nabo_support 등)은 같은 값의 공식 통계 행이 없을 때만 쓰고 caveat에 그 의안번호를 적으세요.
- 검색어에 걸린 행이 먼저 오고, 그 뒤에 원장의 다른 인원 통계가 지표별 최신 행 하나씩 붙어 있습니다. 이름의 글자가 검색어와 달라도(예: "수용인원"과 "수용자 수") 뜻이 조문 집단과 같으면 고르세요.
- 반드시 아래 후보 id 중에서만 고릅니다. 맞는 행이 없으면 ledger_id=""로 두고 why에 무엇이 부족한지 쓰세요. 숫자를 만들지 마세요.
- 대상 범위가 조문과 같은지(연령·자격·지역), 기준시점이 발의일에 가장 가까운지, 단위가 인원인지 확인하세요.
- NABO도 완벽히 일치하는 통계가 없으면 가장 가까운 공식 자료를 근사치로 쓰고 한계를 밝힙니다. 범위·시점이 다소 어긋나도 같은 집단을 가리키는 가장 가까운 행을 고르고 caveat에 한계를 적으세요. 전혀 다른 집단만 있을 때만 비워 두세요.
- 조문 집단이 서로 다른 통계의 합이면(예: "교정시설 또는 치료감호시설에 수용되어 있는 사람") 첫 행을 ledger_id에, 나머지 행을 extra_ledger_ids에 넣으세요. 값은 더해집니다. 이때 overlap_why에 두 집단이 겹치지 않는 이유(예: 한 사람이 두 시설에 동시에 수용될 수 없음)를 쓰세요. 겹칠 수 있으면 더하지 말고 가장 큰 행 하나만 고르고 caveat에 적으세요. 합할 행이 없으면 extra_ledger_ids=[], overlap_why="".
- 같은 집단을 서로 다른 가정으로 낸 인원 행이 둘 있으면(예: 선례의 시나리오1·시나리오2, 저위·고위 전망) 더 근거가 분명한 행을 ledger_id에, 다른 하나를 alt_ledger_id에 넣고 alt_why에 두 가정의 차이를 적으세요. 코드가 두 번째 시나리오로 따로 계산합니다(NABO도 두 시나리오를 함께 제시). 같은 가정의 다른 시점이거나 집단이 다르면 넣지 말고 alt_ledger_id="", alt_why="".
- 후보가 조문 집단의 일부(예: 특정 사업의 연차별 지급인원, 한 지역, 한 연령대)만 가리키고 나머지를 채울 다른 후보도 없으면 고르지 말고 비워 두세요. 비운 그룹은 다음 단계에서 웹 검색으로 공식 통계를 찾습니다.
- 단위가 '건'인 행(보호처분·인정 건수 등)은 한 건이 지급 대상 한 사람에 해당할 때만 고르세요. 조문 집단과 정확히 같은 행이 없으면 가장 가까운 공식 통계 행을 고르고 caveat에 차이를 적으세요.
- 차감 그룹(sign -1)은 기본 그룹보다 작아야 합니다.
- 서로 다른 그룹에 같은 자료(같은 의안·문서)의 다른 행을 고를 때는, 한 행이 다른 행을 포함하지 않는지(예: '현재 수령자 전체'는 '신규 대상'을 포함할 수 있음) 확인하세요. 겹치면 조문 집단에 맞는 행 하나만 쓰고 다른 그룹은 비우세요.
- 연도별 값(dict)은 추계연도를 덮는 것을 선호하세요. 추계연도를 덮는 행이 없고 과거 연도별 실적(3개 연도 이상)만 있으면 그 행을 고르고 people_trend=true로 두세요 — 코드가 최근 5개년 연평균 증감률로 추계연도까지 연장합니다(NABO 관행, 예: 수급자 실적 연평균 △8.7%). people_trend_why에 추세 연장이 맞는 이유(자연 감소·꾸준한 증가 등)를 쓰세요. 그 외에는 false, "".
  해마다 들쭉날쭉하고 뚜렷한 추세가 없는 건수·인원(처분 건수 등)은 추세 대신 최근 N개년 평균을 추계기간 내내 씁니다: people_average_years=N(보통 3~5), people_trend=false, people_trend_why에 이유.
  (NABO 관행: 대상자·건수에 'N년 평균' 67건, '연평균 증감률' 29건.) 평균을 쓰지 않으면 0.
- 이전 추계서가 낸 전망 행(NABO 자체 추정, 2026~2030 같은 dict)은 그 추계서가 쓴 기준 실적이 지금 고를 수 있는 실적보다 오래됐거나 같은 집단의 과거 연도별 실적(3개 연도 이상)이 있으면 고르지 마세요. NABO는 새 의안마다 가장 최근 실적에서 다시 연장합니다. 실적 시계열을 ledger_id에 고르고 people_trend=true로 두세요.
  실적 시계열의 마지막 연도보다 더 최근 연도의 같은 집단 실적이 한 값짜리 행으로 따로 있으면(예: 시계열 2019~2023 + '수급자 수(2024)') 그 행을 people_latest_id에 넣으세요. 코드가 시계열 끝에 붙여 최근 5개년 연평균 증감률로 연장합니다. 없으면 "".
  대상이 법령이 정한 지역의 주민 전체(예: 「○○지역 지원법」 시행령이 정한 시·군 목록의 주민)이고 원장에 그 지역 합계 행이 없으면, ledger_id를 비우고
  people_regions에 시·군·구를 하나씩 '시도 시군구'로 적으세요(예 "강원 철원군", "인천 강화군"). 코드가 행정안전부 주민등록인구(시군구, 월말)에서
  발의일 전에 공표된 최신 달의 값을 더합니다. 목록은 법령 원문(현행 법령 조회)으로 확인한 것만 쓰고, 읍·면·리 단위면 쓰지 마세요(시군구 값만 있음). 없으면 [].
  연도별 시계열은 없고 같은 집단의 한 값짜리 실적 행이 서로 다른 두 해로 따로 있으면(예: '2019년 수급자' 190,329 + '2023년 수급자' 132,479), 최근 행을 ledger_id에, 앞선 해의 행을 people_first_id에 넣으세요. 코드가 두 시점의 연평균 증감률로 추계연도까지 연장합니다(people_trend_why에 이유). 없으면 "".
- 해마다 새로 뽑은 사람에게 여러 해 나눠 주는 사업(1년차·2년차…)에서 n년차 지급인원은 n−1년 전에 뽑힌 사람들입니다(연차 코호트, 국회예산정책처 연차별 인원표 6건 — 약한 근거).
  연도별 신규 선발 인원 행(같은 지표가 연도마다 한 행)이 있으면 n년차 그룹에 그 행 하나를 고르고 people_lag_years=n−1로 두세요. 코드가 지급연도 Y에 (Y−n+1)년 선발 인원을 쓰고,
  자료가 끝난 뒤 연도는 마지막 선발 인원을 유지합니다. 그 밖에는 0.
- 인원 행이 연도가 아니라 종류별 표(예: 급여 종류별 인원 {{"참전명예수당": …, "보상금": …, "합계": …}})이면 그 행을 ledger_id에 고르고
  people_keys에 이번 조문으로 새로 대상이 되는 종류만 적으세요(합계 항목 금지, 현행법이 이미 지원하는 종류는 뺌). 코드가 더합니다.
  그 표가 한 해 값이고 같은 집단의 연도별 수급자 실적 행(3개 연도 이상)이 후보에 있으면 그 id를 people_trend_from_id에 넣으세요 —
  코드가 표의 기준연도 값을 그 실적의 연평균 증감률로 추계연도까지 연장합니다(국회예산정책처: 종류별 인원 × 수급자 연평균 △8.7%). 없으면 [], "".
- 진료비 지원처럼 1인당 연 이용 횟수가 곱해지는 그룹은 지급액 후보 중 단위 '회'의 연도별 수진·이용 횟수 행을 months_ledger_id에 넣으세요
  (코드가 최근 5년 연평균 증감률로 연장해 횟수로 곱함). 그 행을 amount_ledger_id에 넣지 마세요. 단가는 같은 의료기관의 진료단가 행입니다.
- [승계] 그룹: ledger_id에 원래 수당의 수급자 연도별 실적(3개 연도 이상)을 고르고 people_trend=true, rate_ledger_id에 유배우자율 행,
  extra_rate_ledger_ids에 배우자 사망률 행 하나를 넣으세요. 코드가 '수급자 감소분 × 유배우자율'을 해마다 더하고 누계에 배우자 사망률을 빼며 쌓습니다.
  승계 배우자 가운데 일부만 받는 급여(소득·연령 요건, 특정 집단만 해당)면 그 비율 행들도 extra_rate_ledger_ids에 이어서 넣으세요 —
  코드가 누계 인원에 그 비율들을 차례로 곱합니다(유배우자율·배우자 사망률 뒤에 적은 행).
  셋 중 하나라도 없으면 비워 두세요(부처 자료 요청).
- 지급률 후보가 붙은 그룹은 rate_ledger_id에 비율 행을 고르세요. 기존 사업 확대면 바로 그 사업의 집행계수·집행률 행이어야 합니다(다른 사업의 지급률을 빌리지 않음). 같은 사업의 비율 행이 여러 개면 공개일이 가장 최근인 행(목록 맨 앞)을 고르세요. 맞는 행이 없으면 "".
  비율이 둘 이상 곱해지면(예: 0~17세 인구 × 둘째 자녀 비율 × 그 사업 집행계수) 첫 비율을 rate_ledger_id에, 나머지를 extra_rate_ledger_ids에 넣으세요. 아니면 [].
  비율 행이 연도별 값이면 추계연도 값은 그대로 쓰고, 없는 연도는 rate_trend_years=N(최근 N개년 연평균 증감률로 연장, 예 10) 또는 0(최근 값 유지)으로 정하세요.
  rate_in_people: 고른 인원 행이 이미 조문 집단 그 자체라(예: 인구감소지역 89개 시·군·구 총인구 합계, 이미 저소득만 센 대상자 수)
  곱할 구성비·연령 비율이 필요 없으면 true(rate_why에 왜 그 행이 집단 전체인지 적음). 비율을 곱해야 하는데 행이 없으면 false.
  지급률·집행률(신청·수령 실적)이 없을 뿐이면 이 칸과 상관없이 false로 둡니다.
- 지급액 후보가 붙은 그룹은 amount_ledger_id에 1인당 지급액 행(원 단위)을 고르고 amount_pick_why에 이유를 쓰세요. 고른 행의 값이 연도가 아니라 구분별(거주기간별·등급별·대상별)로 여러 금액이면 이 그룹에 맞는 구분 이름을 amount_key에 값에 적힌 그대로 넣으세요(코드가 그 금액만 씁니다). 그 밖에는 amount_key="". 행이 'N일분·N일 상한' 금액이고 그룹이 일 단위로 지급되면(times_per_year=지급 일수) 그 행을 그대로 고르세요 — 코드가 N으로 나눠 1일 단가로 씁니다. 맞는 행이 없거나 지급액 후보가 없는 그룹은 "".
- 그룹의 금액이 인원 × 단가가 아니라 한 해 총액(사업의 연간 예산·집행액, 단위 원/년 등)으로 정해지면 — 예: 새 급여가 생기면서 끝나는 기존 사업의 연간 예산을 통째로 빼는 차감 그룹 — ledger_id는 ""로 두고 total_ledger_id에 그 총액 행(지급액 후보나 인원 후보에 실린 원 단위 행)을 넣으세요. 코드가 그 금액을 해마다 그대로 더하거나 뺍니다. 인원을 지어내지 않습니다. 해당 없으면 "".
- 비율이 아니라 1보다 큰 배수(예: 가구당 평균 자녀 수 1.4명/가구)를 곱해야 하고 그 행이 인원 후보에 있으면 extra_rate_ledger_ids에 넣으세요 — 코드가 100으로 나누지 않고 그대로 곱합니다.
- caveat: 범위가 정확히 맞지 않거나 오래된 값이면 그 한계를 한 문장으로.
- split: 조문에 분담비율이 없을 때만 선례 행을 고르고, 그 행의 값/인용에 적힌 국고 비율을 national_ratio(0~1)로 씁니다. 적절한 행이 없으면 ledger_id="" 와 national_ratio=0.
  한 의안에 보조율이 다른 사업이 함께 있으면(예: 아동수당 75.55%와 부모급여 68.34% — 국회예산정책처 2/2건 사업별 보조율, 약한 근거)
  주된 사업의 행을 ledger_id에, 다른 사업 그룹은 by_group에 {{group: 그룹 이름, ledger_id: 그 사업의 보조율 행, national_ratio, why}}로 쓰세요. 아니면 by_group=[].

발의일: {cutoff}
지급연도: {years}
=== 그룹과 후보 ===
{groups}
=== 분담비율 후보 ===
{split}"""


WEB_PROMPT = """당신은 NABO 비용추계 담당자입니다. 기준정보 원장에 아래 값이 없습니다. 웹 검색으로 공식 자료를 찾아 주세요.
각 줄의 [인원]은 대상자 수, [단가]는 1인당 지급액입니다. 줄마다 groups 항목 하나(name, kind 그대로)를 답하세요.

공통 규칙
- 발의일 {cutoff} 이전에 공표된 자료만 씁니다(published_at은 YYYY-MM-DD, 공표일을 모르면 그 자료는 쓰지 않음).
- 통계청(KOSIS)·정부부처·공공기관 보도자료/통계표/고시를 우선합니다. 국회도서관·국회 자료도 됩니다. 언론보도는 최후 수단이며 caveat에 적으세요.
- 각 숫자는 parts 하나입니다. url은 값이 실제로 적힌 페이지/PDF 주소, quote는 그 페이지에 적힌 숫자를 포함한 원문 문장(그대로 복사), value는 원문 숫자 그대로, unit은 원문 단위.
- share는 보통 1, share_url·share_quote는 "". year는 그 값의 기준연도(모르면 0).
- 찾지 못하면 found=false, parts=[], missing에 왜 공개 자료가 없는지와 어느 부처·기관이 그 자료를 가지고 있는지 적으세요(예: "지원 요건 해당자 수는 공개 통계 없음 — 보건복지부 자료 필요"). 찾았으면 missing="".

[인원]
- 개인에게 지급하는 돈이면 반드시 사람 수(명)를 찾으세요. 가구 수·농가 수·경영주 수는 사람 수가 아닙니다.
- 행정 등록자료·처분·인정 건수(수급자 현황, 피해 인정 건수 등)가 조문 대상에 더 가까우면 표본조사보다 우선합니다.
- 조문 대상이 서로 다른 통계의 합이면(예: 교정시설 수용인원 + 치료감호시설 수용인원) 통계마다 parts를 하나씩 넣으세요. 값은 더해집니다. 겹치지 않는 이유를 why에 쓰세요.
- 조문 대상보다 훨씬 큰 집단(예: 전체 등록 장애인)을 그대로 넣지 마세요. 그 안에서 조문 대상이 차지하는 비율이 공식 자료에 있으면 share(0~1)에 넣고 그 비율이 적힌 share_url·share_quote를 쓰세요. 비율 근거가 없으면 그 집단은 빼고 caveat에 적으세요.
- 범위가 조문과 조금 다르면 가장 가까운 집단을 쓰고 caveat에 한계를 적으세요.
- 기존 제도 수급자·등록자처럼 해마다 늘거나 주는 인원이면 발의일 이전에 공표된 최근 연도별 값(3~5개년)을 각각 parts로 넣으세요. 같은 집단은 label을 같게, year만 다르게 씁니다. 코드가 최근 연평균 증감률로 추계연도까지 연장합니다(한 해 값을 추계기간 내내 고정하지 않음).
- 여러 시·군·구를 더해야 나오는 값처럼 한 페이지에 숫자로 적혀 있지 않은 값은 found=false로 두고, missing에 "집계 필요: (어느 공식 통계표)에서 (무엇을) 합산"을 적으세요. 그 값은 기준정보 원장에 미리 채워 둡니다.

[단가]
- 1인당 원 단위 금액(월액이면 월액)을 찾으세요. 고시·공고·사업안내·보도자료에 적힌 그 제도의 공식 금액이어야 합니다.
- 시장 통계(평균 월세·평균 임금 등)는 단가로 쓰지 않습니다. 조문이 실제 비용으로 금액을 정해도 정부 제도의 기준 금액으로 근사합니다. 빌리는 제도의 금액을 찾지 못하면 found=false로 두세요.
- 지역·가구원수 등에 따라 금액이 여러 개면(예: 가구원수별·지역별 금액) 조문 대상에 맞는 금액을 각각 parts로 넣으세요. 최소·최대가 하한·상한이 됩니다.
- 발의일에 가장 가까운 연도의 금액을 쓰고 as_of·year에 그 연도를 쓰세요.
- 매년 새로 정해지는 금액(최저임금, 기준중위소득, 매년 고시되는 단가 등)이면 발의일 이전에 공표된 최근 연도별 값(3~5개년)도 각각 parts로 넣으세요. 같은 금액의 연도별 값은 label을 같게, year만 다르게 씁니다. 코드가 최근 연평균 증가율로 추계연도까지 연장합니다.

발의일: {cutoff}
=== 찾을 값 ===
{groups}"""


def _fetch_text(url: str) -> str:
    req = request.Request(url, headers={"User-Agent": "Mozilla/5.0 (cost-estimate verifier)"})
    with request.urlopen(req, timeout=25) as res:
        data, ctype = res.read(8_000_000), res.headers.get("Content-Type", "")
    if data[:4] == b"%PDF" or "pdf" in ctype:
        with fitz.open(stream=data, filetype="pdf") as doc:
            return "".join(p.get_text() for p in doc)
    html = data.decode(res.headers.get_content_charset() or "utf-8", "replace")
    return re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", html))


def _official_url(url: str) -> bool:
    host = re.sub(r"^https?://", "", url).split("/")[0].lower()
    # korea.kr: 정부 정책브리핑(부처 보도자료 원문 게재)
    return host == "korea.kr" or host.endswith((".go.kr", "kosis.kr", ".re.kr", ".or.kr", "nabo.go.kr", "law.go.kr", ".korea.kr"))


def _number_on_page(page: str, value: float) -> bool:
    from backend.nabo_style.support_amounts import won_list
    if value in won_list(page):  # '월 30만 원' carries 300,000
        return True
    # '14만 마리', '4만 3천두', '34만7785건', '25만 2,000건', '25만 4천 3백 명' — numbers written with 만·천·백
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*만", page):
        n, tail = float(m.group(1)) * 1e4, page[m.end():m.end() + 24]
        while (t := re.match(r"\s*(\d[\d,]*)\s*(천|백)?", tail)):  # 만 뒤에 이어 적힌 자리까지 읽어 전체 수 하나로
            part = float(t.group(1).replace(",", "") or 0)
            if not t.group(2):
                n += part if part < 1e4 else 0
                break
            n += part * (1e3 if t.group(2) == "천" else 1e2)
            tail = tail[t.end():]
        if abs(n - value) < 1e-6:
            return True
    for m in re.finditer(r"(?<![\d만])(\d+)\s*천(?!\s*원)", page):
        if abs(float(m.group(1)) * 1e3 - value) < 1e-6:
            return True
    for token in re.findall(r"\d[\d,]*(?:\.\d+)?", page):
        try:
            if abs(float(token.replace(",", "")) - value) < 1e-9:
                return True
        except ValueError:
            continue
    return False


def verify_web(hit: dict, cutoff: str) -> tuple[bool, str]:
    """Open the cited page ourselves; the number must be printed there."""
    if hit["published_at"] > cutoff:
        return False, f"공표일 {hit['published_at']}이 발의일 이후"
    url = hit["url"]
    if "law.go.kr/DRF/" in url:  # 법령 API 주소는 이 서버의 OC로 연다(AI가 적은 OC는 다른 IP에 묶였을 수 있음)
        url = re.sub(r"([?&]OC=)[^&]*", lambda m: m.group(1) + current_law._oc(), url)
    try:
        page = _fetch_text(url)
    except Exception as exc:  # noqa: BLE001 — any fetch failure just means "not verified"
        return False, f"원문을 열지 못함({type(exc).__name__})"
    if "사용자 정보 검증에 실패" in page:
        return False, "법령정보센터가 조회를 거부함(등록되지 않은 IP) — 숫자 확인 못 함"
    if not _number_on_page(page, hit["value"]):
        return False, "원문에서 숫자를 찾지 못함"
    quoted = re.sub(r"\s+", "", hit["quote"]) in re.sub(r"\s+", "", page)
    if not quoted and abs(hit["value"]) < 1000:  # small numbers appear by chance; demand the sentence too
        return False, "작은 숫자라 인용문 일치가 필요한데 원문에 같은 문장이 없음"
    return True, "원문에서 숫자 확인" + (" · 인용문 일치" if quoted else "")


def _verify_part(part: dict, cutoff: str) -> tuple[bool, str]:
    ok, note = verify_web(part, cutoff)
    if not ok or part["share"] >= 1:
        return ok, note
    try:
        page = _fetch_text(part["share_url"])
    except Exception as exc:  # noqa: BLE001
        return False, f"비율 원문을 열지 못함({type(exc).__name__})"
    # a bare percentage turns up by chance in a long report; the sentence holding it must be there too
    quote = part.get("share_quote") or ""
    in_quote = _number_on_page(quote, round(part["share"] * 100, 6)) or _number_on_page(quote, part["share"])
    if not (in_quote and re.sub(r"\s+", "", quote) in re.sub(r"\s+", "", page)):
        return False, f"비율 {part['share']:.2%}가 적힌 인용문을 비율 원문에서 찾지 못함"
    return True, f"{note} · 비율 {part['share']:.2%} 인용문 확인"


def merge_web(hit: dict, cutoff: str) -> tuple[dict | None, list[str]]:
    """One web answer → a value the calculator can use, every part checked against its page.

    People parts are disjoint statistics and add up (each scaled by its share of a larger group);
    unit-price parts are alternatives (급지별 금액 등) whose min and max become 하한·상한.
    """
    parts, rejected = [], []
    for part in hit["parts"] if hit["found"] else []:
        label = f"{hit['name']}({hit['kind']}) {part['label']}"
        if part["value"] <= 0:
            continue
        if hit["kind"] == "인원" and any(w in part["unit"] for w in ("가구", "농가", "어가", "세대")):
            rejected.append(f"{label}: {part['value']:,.0f}{part['unit']}는 사람 수가 아님 → 사람 수(명) 자료를 찾으세요")
            continue
        if hit["kind"] == "단가" and "원" not in part["unit"]:
            rejected.append(f"{label}: 단위 {part['unit']}가 금액이 아님 → 원 단위 금액을 찾으세요")
            continue
        part = {**part, "share": part["share"] if 0 < part["share"] < 1 else 1}
        ok, note = _verify_part(part, cutoff)
        parts.append({**part, "verified": ok, "verify_note": note})
        if not ok:
            rejected.append(f"{label}: {part['url']} — {note}")
    if not parts:
        return None, rejected
    merged = dict(name=hit["name"], kind=hit["kind"], parts=parts, url=parts[0]["url"],
                  quote=" / ".join(x["quote"] for x in parts),
                  publisher=" + ".join(dict.fromkeys(x["publisher"] for x in parts)),
                  document=" + ".join(dict.fromkeys(x["document"] for x in parts)),
                  as_of=" + ".join(dict.fromkeys(x["as_of"] for x in parts)),
                  published_at=max(x["published_at"] for x in parts), why=hit["why"], caveat=hit["caveat"],
                  verified=all(x["verified"] for x in parts),
                  verify_note="; ".join(f"{x['label']} {x['verify_note']}" for x in parts) if len(parts) > 1
                  else parts[0]["verify_note"])
    if hit["kind"] == "인원":
        by_label: dict[str, dict[int, float]] = {}
        for x in parts:
            year = x.get("year") or int((re.findall(r"20\d\d", x["as_of"]) or [cutoff[:4]])[0])
            by_label.setdefault(x["label"], {})[year] = x["value"] * UNIT_SCALE.get(x["unit"], 1) * x["share"]
        latest = sum(h[max(h)] for h in by_label.values())
        merged.update(value=round(latest), unit="명")
        common = set.intersection(*(set(h) for h in by_label.values()))
        if len(common) >= 3:  # yearly counts of the same groups → a series the calculator extends
            merged["series"] = {y: sum(h[y] for h in by_label.values()) for y in sorted(common)}
    else:
        merged.update(values=[round(x["value"] * support_amounts.won_scale(x["unit"])) for x in parts], unit="원")
    return merged, rejected


def _dedupe_clauses(design: dict) -> None:
    """Same article cited twice (본문 + 단서) → unique ids; point each amount at the clause holding it."""
    seen: dict[str, int] = {}
    for c in design["clauses"]:
        n = seen[c["id"]] = seen.get(c["id"], 0) + 1
        c["base"] = c["id"]
        if n > 1:
            c["id"] = f"{c['id']}({n})"
    for g in design["groups"]:
        same = [c for c in design["clauses"] if c["base"] == g["amount_clause_id"]]
        holding = [c for c in same if g["amount_min_won"] in _won_values(c["quote"])]
        if holding:
            g["amount_clause_id"] = holding[0]["id"]
    for c in design["clauses"]:
        c.pop("base")


def _locate_pages(design: dict, pages: list[str]) -> None:
    """PDF page (1-based) where each quote starts, so the page can open the bill at that spot."""
    flat = [re.sub(r"\s+", "", re.sub(r"-\s*\d{1,3}\s*-", "", p)) for p in pages]
    joined, starts, pos = "".join(flat), [], 0
    for f in flat:
        starts.append(pos)
        pos += len(f)
    for c in design["clauses"]:
        at = joined.rfind(re.sub(r"\s+", "", c["quote"]))  # last hit: operative text, not the 제안이유
        c["page"] = max(i for i, st in enumerate(starts) if st <= at) + 1 if at >= 0 else None


def _shared_source(picks: dict, design: dict) -> str:
    """Two added-to groups whose people rows come from one source (an earlier bill's estimate, or one document
    on one day): one may contain the other ('보상금 수령자 전체' ⊃ '신규 승계자'). '' when none do."""
    sign = {g["name"]: g["sign"] for g in design["groups"]}
    seen: dict[str, tuple[str, str]] = {}
    for p in picks["groups"]:
        row = _row(p.get("ledger_id") or "") if sign.get(p["name"], 1) > 0 else None
        if not row:
            continue
        src = row.get("source_bill") or f"{row.get('document') or row.get('publisher')}|{row['published_at']}"
        if src in seen and seen[src][1] != row["id"]:
            other, rid = seen[src]
            return (f"그룹 '{other}'({rid})와 '{p['name']}'({row['id']})가 같은 자료({src.split('|')[0]})의 서로 다른 행을 씁니다. "
                    "한 행이 다른 행의 사람을 포함하면(현재 수령자 전체 ⊃ 신규 대상 등) 같은 사람을 두 번 셉니다. "
                    "겹치면 조문 집단에 맞는 행 하나만 남기고 다른 그룹은 비우세요. 겹치지 않으면 두 그룹 why/caveat에 겹치지 않는 근거를 쓰세요.")
        seen.setdefault(src, (p["name"], row["id"]))
    return ""


LOCAL_PAYER = re.compile(r"지방자치단체|시ㆍ도지사|시·도지사|시장|군수|구청장|교육감|조례")
# 공단·기금이 사회보험 급여를 주면 국가 쪽 지출(지방 분담 없음): 산재·고용·건강보험(2207530: "공단은 … 우선 지급")
NATIONAL_PAYER = re.compile(r"국가|장관|청장|처장|위원장|시험실시기관|국가기관|(?<!시설관리)(?<!도시)공단|보험기금")
# 급여를 법률이 정한 사회보험 기금에서 주는 법: 조문에 주체가 없어도 국가 쪽(2205761: 고용보험법 제76조 "… 금액을 지급한다")
FUND_LAW = re.compile(r"^(고용보험법|산업재해보상보험법|국민연금법)")  # 건강·장기요양은 국고지원분이 있어 제외


def _own_payer_problem(payer: str, clause: dict | None, bill_title: str, operative: str = "") -> str:
    """'' when the cited clause names a payer of that side: the institution paying from its own budget.
    A quote cut from a long sentence ('… 보상금을 지급한다') is read with the start of its sentence ('①국가는 …')."""
    if not clause:
        return "own_payer_clause_id가 clauses에 없음"
    flat = re.sub(r"\s+", "", clause["quote"])
    body = re.sub(r"\s+", "", operative)
    if flat and (at := body.find(flat)) > 0:
        start = max(body.rfind(c, 0, at) for c in (".", "①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨"))
        if at - start <= 300:
            flat = body[start + 1:at] + flat
    if "지급" not in flat and "지원" not in flat:
        return (f"own_payer 조문 “{clause['quote'][:60]}”에 지급·지원 문구가 없음 — 개정 문구에 지급 주체가 없으면 "
                "신·구조문대비표에서 지급 주체를 정한 현행 조문(예: '○○장관은 … 급여를 지급한다')을 clauses에 넣고 그 id를 쓰세요")
    local_law = re.sub(r"\s+", "", bill_title).startswith("지방")  # 지방공무원법: 임용시험실시기관 = 지자체
    if payer == "지방" and not (LOCAL_PAYER.search(flat) or local_law):
        return f"own_payer=지방인데 조문 “{clause['quote'][:60]}”에 지방자치단체·지자체장·조례가 없음"
    fund_law = FUND_LAW.search(re.sub(r"\s+", "", bill_title))
    if payer == "국가" and (local_law or LOCAL_PAYER.search(flat) or not (NATIONAL_PAYER.search(flat) or fund_law)):
        return f"own_payer=국가인데 조문 “{clause['quote'][:60]}”의 지급 주체가 국가기관으로 확인되지 않음"
    return ""


def _check_read(design: dict, operative: str, cutoff: str, title: str = "") -> list[str]:
    problems = []
    ids = set()
    for c in design["clauses"]:
        ids.add(c["id"])
        if re.sub(r"\s+", "", c["quote"]) not in operative:
            problems.append(f"조문 인용이 개정 조문 원문에 없음: {c['id']} “{c['quote']}”")
    by_id = {c["id"]: c for c in design["clauses"]}
    for g in design["groups"]:
        added = [x for x in design["groups"] if x["sign"] > 0]
        problems += [f"{g['name']}: {p}" for p in _check_amount(g, by_id, cutoff, added)]
        if (g["sign"] > 0 and g["amount_kind"] == "법령 금액" and g["amount_indexed"] and not g.get("amount_cpi_linked")
                and re.search(r"물가(상승률|변동률)?[을를]?(고려|반영)하여.{0,30}(지급액|금액)", operative)):
            # 2204987: '보상금액은 물가상승률을 고려하여 책정' — 현행 시행령 금액을 과거 인상률(0%)이 아니라 물가 전망으로 올림
            problems.append(f"{g['name']}: 개정 조문이 금액을 물가에 맞춰 정하게 함 → amount_cpi_linked=true "
                            "(현행 금액의 과거 인상률이 아니라 국회예산정책처 물가 전망으로 연장)")
        written = g["amount_phase"] and all(_ratio_in(operative, x["ratio"]) for x in g["amount_phase"])
        if g["amount_phase"] and not written and re.search(r"공포후\d+(개월|년)이경과한날", operative) \
                and not re.search(r"\d{4}년\d+월\d+일부터시행", operative):
            # 부칙 '3년 내 단계적 상향'(비율 미기재): 시행일이 공포 후 n개월이면 첫 추계연도부터 목표 비율 전액
            # (국회예산정책처 참전명예수당 2건 — 공포 후 6개월 1건 전액, 날짜로 정한 시행일 1건만 1/3씩 단계; 약한 근거)
            problems.append(f"{g['name']}: 부칙이 단계 비율을 정하지 않았고 시행일이 '공포 후 n개월'이라 첫 추계연도부터 "
                            "목표 비율 전액으로 추계합니다(국회예산정책처 1/1건, 시행일이 날짜로 정해진 경우만 단계 가정) — amount_phase=[]")
        cut = [x for x in g.get("amount_scenarios") or [] if 0 < x < 1]
        if cut and "승계" in g["name"] + g["who"] + g["amount_why"] and not re.search(r"달리정할|감액", operative):
            # 승계 지급액을 대통령령에만 맡기면 현행 단가 그대로(2201833·2201100·2206302·2206305, 4/4건 — 약한 근거);
            # 70%·100% 두 시나리오는 법안이 '금액과 달리 정할 수 있다'고 쓴 경우(2205638, 1/1건)
            problems.append(f"{g['name']}: 감액 시나리오 {', '.join(f'{x:.0%}' for x in cut)}의 근거가 원문에 없음 — "
                            "승계 수당의 지급액을 대통령령에 맡기기만 하고 '달리 정할 수 있다'·감액 문구가 없으면 "
                            "현행 단가 100% 하나로 추계(국회예산정책처 4/4건 — 약한 근거). amount_scenarios=[1]")
        for part in g.get("bill_share_parts") or []:
            clause = by_id.get(part["clause_id"])
            if not clause or not _ratio_in(clause["quote"], part["ratio"], operative):
                problems.append(f"{g['name']}: 법정 비율 {part['ratio']}가 조문 '{part['clause_id']}' 인용에 없음")
        scale = g.get("coverage_scale_parts") or []
        for part in scale:
            clause = by_id.get(part["clause_id"])
            if not clause or not _ratio_in(clause["quote"], part["ratio"], operative):
                problems.append(f"{g['name']}: 대상 비율 {part['ratio']}가 조문 '{part['clause_id']}' 인용에 없음")
        if (mult := g.get("people_multiplier") or {}).get("value", 0) > 1:
            try:
                quote, bad = support_amounts.multiplier_in_law(mult["law"], mult["article"], cutoff, mult["value"])
            except Exception as exc:  # noqa: BLE001 — law service down: keep the reading, shown as unverified
                quote, bad = "", ""
                mult["unverified"] = f"법령정보센터 조회 실패({type(exc).__name__})"
            mult["quote"] = quote
            if bad:
                problems.append(f"{g['name']}: 인원 배수 {bad} — 법령 조문의 배수가 아니면 people_multiplier.value=0")
        if scale and sorted(x["role"] for x in scale) != ["new", "old"]:
            problems.append(f"{g['name']}: coverage_scale_parts는 개정(new)·현행(old) 비율 한 쌍이어야 함")
    sp = design["split"]
    if sp.get("own_payer"):
        clause = by_id.get(sp.get("own_payer_clause_id") or "")
        if bad := _own_payer_problem(sp["own_payer"], clause, title or design["bill_title"], operative):
            problems.append(f"분담비율: {bad}")
    if not sp["in_bill"] and sp.get("national_program_article"):
        try:
            quote, bad = support_amounts.national_program(title or design["bill_title"], sp["national_program_article"], cutoff)
        except Exception as exc:  # noqa: BLE001 — law service down: keep the reading, shown as unverified
            quote, bad = "", ""
            sp["national_program_unverified"] = f"법령정보센터 조회 실패({type(exc).__name__})"
        sp["national_program_quote"] = quote
        if bad:
            problems.append(f"분담비율: {bad} — 국가 직접 지급 조문이 아니면 national_program_article을 비우세요")
    if sp["in_bill"]:
        clause = by_id.get(sp["clause_id"])
        if not clause or not _ratio_in(clause["quote"], sp["national_ratio"]):
            problems.append(f"분담비율 {sp['national_ratio']}가 조문 '{sp['clause_id']}' 인용에 없음")
    return problems


# amounts looked up by search words: the ledger (단가표) is shown first, the web only when it has no row
LEDGER_FIRST = ("원장 금액", "웹 단가", "연동 상승분")


def _average_months_row(months: float, cutoff: str) -> str:
    """The ledger row (public on the cutoff) that prints an average paid-months figure: 평균지급횟수 5.2개월."""
    for r in ledger.all_rows():
        if (r["published_at"] <= cutoff and re.search(r"개월|횟수", (r.get("name") or "") + (r.get("unit") or ""))
                and isinstance(r["value"], (int, float)) and abs(r["value"] - months) < 1e-9):
            return r["id"]
    return ""


def _period_days(row: dict) -> int:
    """N for a row whose amount covers N days ('KRW/5days', '원/5일', '5일 상한', '상한액(20일)'), else 0."""
    m = (re.search(r"/\s*(\d+)\s*(?:days?|일)\b", row.get("unit") or "")
         or re.search(r"(\d+)\s*일\s*(?:분|상한)", row.get("name") or "")
         or re.search(r"(?:상한액|지원단가|급여액)\s*\(\s*(\d+)\s*일\s*\)", row.get("name") or ""))
    return int(m.group(1)) if m and int(m.group(1)) > 1 else 0


def _grows(g: dict) -> bool:
    return bool(g["amount_indexed"] or g.get("amount_cpi_linked") or g["amount_kind"] in ("조문 산식", "연동 상승분"))


def _check_amount(g: dict, by_id: dict, cutoff: str, added: list[dict] = ()) -> list[str]:
    kind, clause = g["amount_kind"], by_id.get(g["amount_clause_id"])
    out = []
    if kind in ("조문 금액", "조문 산식") and not clause:
        return [f"지급액 조문 id '{g['amount_clause_id']}'가 clauses에 없음"]
    if kind == "조문 금액":
        found = _won_values(clause["quote"])
        out += [f"금액 {v:,}원이 인용 “{clause['quote']}”에 글자로 없음 — 금액이 산식·시행령·고시에 있으면 amount_kind를 바꾸세요"
                for v in {g["amount_min_won"], g["amount_max_won"]} if v not in found]
    elif kind == "조문 산식":
        if g["amount_base"] not in support_amounts.BASES:
            out.append(f"amount_base '{g['amount_base']}'는 지원하지 않음({', '.join(support_amounts.BASES)} 중 하나)")
        assumed = g["amount_scenarios"] and g["amount_why"].strip() and all(0 < x <= 5 for x in g["amount_scenarios"])
        if not (0 < g["amount_ratio"] <= 5 and (_ratio_in(clause["quote"], g["amount_ratio"]) or assumed)):
            out.append(f"비율 {g['amount_ratio']}가 인용 “{clause['quote']}”에 없음 — 조문에 비율이 없으면 amount_scenarios에 "
                       "가정 비율과 amount_why에 근거를 쓰세요")
        out += [f"amount_phase {p['year']}년 비율 {p['ratio']}가 최종 비율 {g['amount_ratio']}를 넘거나 0 이하"
                for p in g["amount_phase"] if not 0 < p["ratio"] <= g["amount_ratio"]]
        if g["amount_phase"] and not g["amount_why"].strip():
            out.append("amount_phase를 쓰면 amount_why에 단계 가정의 근거가 필요")
    elif kind == "법령 금액":
        if not (g["amount_law"] and g["amount_article"] and g["amount_min_won"] > 0):
            out.append("법령 금액은 amount_law·amount_article·amount_min_won이 모두 필요")
        elif bad := support_amounts.check_law(g["amount_law"], g["amount_article"], cutoff,
                                              {g["amount_min_won"], g["amount_max_won"]}):
            out.append(bad)
        elif g["sign"] < 0 and added and not any(_grows(x) for x in added):
            # 각 금액은 자기 근거대로: 정부가 바꿀 수 있는 현행 단가는 개정 금액과 같은 방식으로 간다 — 개정 금액이 고정이면
            # 현행도 동결해 1인당 증가액을 일정하게 둔다(2205095 전직지원금 55·77만원 → 99만원, 증가액 44·22만원 고정)
            if g["amount_indexed"]:
                out.append("더하는 개정 금액이 모두 고정이라 빼는 현행 단가도 동결합니다 — amount_indexed=false "
                           "(국회예산정책처: 현행 금액은 개정 금액과 같은 방식으로 연장 43/56건, 나머지 13건은 법률에 고정된 현행 금액)")
        elif not g["amount_indexed"] and (g["sign"] > 0 or any(_grows(x) for x in added)) and len(
                raised := support_amounts.past_amounts(g["amount_law"], g["amount_article"], cutoff, g["amount_min_won"])) >= 3:
            # 시행령으로 해마다 올려 온 금액은 최근 인상률로 연장(참전명예수당 월 42만원, 2206065)
            out.append(f"「{g['amount_law']}」 {g['amount_article']} 금액이 최근 해마다 올랐음("
                       + ", ".join(f"{y}년 {v:,}원" for y, v in sorted(raised.items()))
                       + ") → amount_indexed=true로 최근 인상률을 이어 가세요(시행령으로 올려 온 금액은 자기 인상률대로; "
                         "개정 금액도 오르는 경우 국회예산정책처 43/56건이 현행도 같은 방식으로 연장)")
    elif kind == "원장 금액" and not g["amount_queries"]:
        out.append("원장 금액은 amount_queries가 필요")
    elif kind == "연동 상승분" and not (g["amount_queries"] and g["amount_indexed"]):
        out.append("연동 상승분은 amount_queries(연동 단가 검색어)와 amount_indexed=true가 필요")
    elif kind == "웹 단가" and not (g["amount_queries"] and g["amount_analog"]):
        out.append("웹 단가는 amount_queries(찾을 단가 설명)와 amount_analog(빌리는 제도)가 필요")
    if not 0 <= (g.get("first_year_months") or 0) <= 12 or (g.get("first_year_months") and g["times_per_year"] != 12):
        out.append("first_year_months는 월 지급(times_per_year=12)일 때 1~12, 아니면 0")
    if g.get("pay_months") and g["times_per_year"] > 1:
        out.append("pay_months(N개월분 1회)를 쓰면 times_per_year=1")
    if (m := g.get("pay_months") or 0) and m != int(m) and not _average_months_row(m, cutoff):
        out.append(f"평균 지급 개월 {m}이 발의일 이전 원장 행(평균지급횟수·지급개월)에 없음 — 확인된 값을 쓰거나 최대 개월(정수)")
    if g["amount_analog"]:
        if not g["amount_scenarios"] or not all(0 < x <= 2 for x in g["amount_scenarios"]):
            out.append("다른 제도 금액을 빌리면 amount_scenarios(0~2 비율)가 필요")
        if not g["amount_why"].strip():
            out.append("다른 제도 금액을 빌리면 amount_why에 그 제도·비율을 고른 이유가 필요")
    return out


def _background(fn, *args, **kw) -> Future:
    """서로 기다릴 필요 없는 AI 단계를 동시에 돌린다. 결과·예외는 .result()에서 받는다."""
    ex = ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(fn, *args, **kw)
    ex.shutdown(wait=False)
    return fut


def _settle_bg(fut: Future | None) -> None:
    """버리는 동시 작업도 끝까지 기다린다 — 끝나기 전에 다음 단계가 같은 계산을 다시 돌리면 기록이 섞인다."""
    if fut:
        try:
            fut.result()
        except Exception:  # noqa: BLE001 — 결과를 쓰지 않는 작업
            pass


def run(pdf: bytes, *, filename: str = "bill.pdf", log: Log | None = None, overrides: dict | None = None) -> dict:
    events: list[dict] = []
    sink = log or (lambda *_a: None)
    t0 = time.time()

    def log(step: str, status: str, text: str, data: dict | None) -> None:
        events.append(dict(t=round(time.time() - t0, 1), step=step, status=status, text=text, data=data))
        sink(step, status, text, data)

    out = _run(pdf, log, overrides or {}, t0)
    out["events"] = events
    out["filename"] = filename
    return out


def _run(pdf: bytes, log: Log, overrides: dict, t0: float) -> dict:

    # 1. 문서 읽기 -------------------------------------------------------
    log("read", "running", "PDF에서 텍스트와 의안번호·발의일을 읽는 중", None)
    pages = bill_pages(pdf)
    ident = bill_identity(pages)
    raw = re.sub(r"\n\s*-\s*\d{1,3}\s*-\s*\n", "\n", "".join(pages))  # page numbers split clauses
    operative = _bill_text(ident["bill_no"], raw)
    if not ident["propose_date"]:
        raise ValueError("발의일을 PDF에서 찾지 못했어요.")
    cutoff = ident["propose_date"]
    # a member may ask NABO before introducing the bill; when NABO's own reply date is known and earlier, nothing
    # published after that reply may be used either
    reply = _reply_dates().get(ident["bill_no"] or "")
    if reply and reply < cutoff:
        cutoff = reply
    basis = f"발의일 {ident['propose_date']}" + (f" · 사전 회답일 {cutoff}" if cutoff != ident["propose_date"] else "")
    log("read", "done", f"{len(pages)}쪽 · 의안번호 {ident['bill_no'] or '미확인'} · {basis} → "
        f"{cutoff} 이전에 공개된 자료만 사용", dict(pages=len(pages), **ident))

    # 1b. GPT: 회답 유형 판정 ---------------------------------------------
    log("triage", "running", f"AI가 재정수반요인을 찾고 회답 유형(비용추계서·미첨부사유서·사유서 불필요)을 판단하는 중", None)
    tri, decision, tri_problems, tri_retried, tri_info = triage.run(ident["bill_no"], cutoff, raw, operative, ident.get("title", ""), pdf=pdf,
                                                                       committee=ident.get("committee", ""))
    n_fiscal = len(decision["factors"])
    log("triage", "done", f"{decision['label']} · 재정수반요인 {n_fiscal}개"
        + (f" (추계 {sum(f['decision'] == '추계' for f in decision['factors'])}개)" if n_fiscal else "")
        + (" · 1회 재작성" if tri_retried else ""),
        dict(triage=tri, decision=decision, problems=tri_problems, usage=tri_info.get("usage")))
    triaged = dict(kind="triage", triage=tri, decision=decision, ident=ident, cutoff=cutoff, model=MODEL,
                   usage=[tri_info.get("usage")])
    from backend.nabo_style import guidebook
    if guidebook.ON and not tri.get("exempt"):
        from backend.nabo_style import cash_basis
        cash_args = (gpt, raw, operative, ident["bill_no"] or "", cutoff, ident.get("title", ""), log)
        # 현금지원 선례 판정은 의안 원문만 읽으므로 사실 확인·방법 결정과 동시에 돌린다(방법 결정은 요인 유형을 바꾸지 않는다)
        cash_job = (_background(cash_basis.run, *cash_args)
                    if any(f.get("cost_type") in CASH_TYPES for f in decision["factors"]) else None)
        decision = _settle(pdf, raw, operative, ident, cutoff, triaged, log)
        # 선례 찾기는 요인마다 한 번만: 현금지원 조문은 22대 현금 사례 전체에서 같은 제도·같은 상황 선례를 찾고(넓은 후보),
        # 그렇게 선례가 붙은 요인은 아래 선례 고르기에서 뺀다 — 같은 요인을 좁은 후보로 한 번 더 찾지 않는다
        covered: set[str] = set()
        if not any(f.get("cost_type") in CASH_TYPES for f in decision["factors"]):
            _settle_bg(cash_job)
        else:
            try:
                triaged["cash_basis"] = cash_job.result() if cash_job else cash_basis.run(*cash_args)
                arts = set().union(*[cash_basis._arts(x.get("clause", "")) for x in triaged["cash_basis"]["items"] if x.get("picks")] or [set()])
                covered = {f["clause_id"] for f in decision["factors"]
                           if f.get("cost_type") in CASH_TYPES and cash_basis._arts(f["clause_id"]) & arts}
            except Exception as exc:  # noqa: BLE001
                log("cash_basis", "error", f"현금지원 선례 근거를 건너뜀: {exc}", None)
            decision = _follow_cash_precedent(triaged, decision, log)
        # 나머지 판단마다 가장 비슷한 22대 선례(화면 근거용) — 판단·금액은 바꾸지 않으므로 실패해도 진행한다
        from backend.nabo_style import precedent_pick
        try:
            triaged["precedent_basis"] = precedent_pick.run(gpt, triaged, log, skip=covered)
            found = precedent_pick.conflicts(triaged["precedent_basis"], tri["factors"], triaged["decision"]["factors"])
            triaged["decision"].update(conflicts=found, conflict_warning=precedent_pick.conflict_warning(found))
            decision = triaged["decision"]
        except Exception as exc:  # noqa: BLE001
            log("precedent", "error", f"선례 고르기를 건너뜀: {exc}", None)
    if decision["kind"] != "비용추계서":
        if triaged.get("method") and any(b["method"] != "현금지원 산식" for b in _method_rows(triaged, alt=True)):
            _run_by_method(pdf, operative, ident, cutoff, decision, triaged, log, alt_only=True)
        return dict(status="triaged", state=triaged)
    if triaged.get("method") and not CASH_TYPES & set(decision["calculators"]):
        return _run_by_method(pdf, operative, ident, cutoff, decision, triaged, log)
    # 보상금(1인당 정액 × 대상자)도 현금지원금 계산기로 — 위원회와 같이 있으면 위원회 경로로만 빠져 보상금이 통째로 빠졌다(2209911)
    # 고용보험 급여(인원 × 1일 단가 × 늘어난 일수)·보험료 지원(인원 × 월 단가 × 개월)도 같은 구조 — 현금지원 161건 중 38건
    if not CASH_TYPES & set(decision["calculators"]):
        # a repealed committee clause judged 재정영향없음 is not a committee to price (2203879: 일몰 조문 삭제)
        idle = {x["clause_id"] for x in tri.get("factors", []) if "effect" in x and triage._no_cost(x)}
        todo = [f for f in decision["factors"] if f["decision"] == "추계" and f["clause_id"] not in idle]
        # 총액형(과거 집행액·재원 비율·보수표·현행 총소요)을 먼저 — 과거에 운영된 위원회도 수당이 아니라 집행액으로(2203830·2203569)
        lump_ans = _run_lump(pdf, operative, ident, cutoff, todo, triaged, log) if todo else None
        taken = {it["factor"] for it in (lump_ans or {}).get("items", [])}
        committees = [f for f in todo if f["cost_type"] == "위원회·협의체" and f["clause_id"] not in taken]
        if committees:
            return _run_committee(pdf, operative, ident, cutoff, decision, committees, triaged, log, lump_ans)
        if lump_ans and lump_ans["items"]:
            return _lump_only(ident, cutoff, todo, lump_ans, triaged, log)
        triaged["unsupported"] = (f"추계 대상 유형({', '.join(decision['calculators'])})의 계산기는 준비 중이에요. "
                                  "재정수반요인과 추계 여부 판단까지 제공합니다.")
        return dict(status="triaged", state=triaged)

    # 현금 산식 밖 기구(총액형·위원회)는 방법 결정표만 보면 되므로 아래 조문 분석 → 원장 → 근거 선택과 동시에 돌린다
    calc_job = (_background(_method_calcs, pdf, operative, ident, cutoff, decision, triaged, log)
                if triaged.get("method") else None)

    # 2. GPT: 조문 분석 -------------------------------------------------
    log("clauses", "running", f"AI가 개정 조문을 읽고 지급대상·지급액·지급연도를 설계하는 중", None)
    text = "\n".join(f"[p.{i + 1}]\n{p}" for i, p in enumerate(pages))[:60000]
    prompt = READ_PROMPT.format(bill_no=ident["bill_no"], cutoff=cutoff, text=text,
                                bases=", ".join(f'"{b}"' for b in support_amounts.BASES))
    method = precedents.method_lessons_block(text, cutoff, ident["bill_no"])
    prompt += method + companion.prompt_block(raw, cutoff, ident["bill_no"] or "") + _frames(operative, ident, triaged)
    prompt += _law_full(triaged)
    if triaged.get("cash_basis"):  # 같은 제도·같은 상황 선례의 산식과 그 회답 원문의 추계 대목을 따라 설계하게 한다
        from backend.nabo_style import cash_basis
        prompt += cash_basis.design_block(triaged["cash_basis"])
    design, info = gpt("bill_design", prompt, READ_SCHEMA)
    _dedupe_clauses(design)
    problems = _check_read(design, operative, cutoff, ident.get("title", ""))
    retried = False
    if problems:
        log("clauses", "running", f"검증 실패 {len(problems)}건 → AI에 되돌려 다시 작성시키는 중", dict(problems=problems))
        design, info = gpt("bill_design", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n"
                           + "\n".join(problems), READ_SCHEMA)
        _dedupe_clauses(design)
        problems, retried = _check_read(design, operative, cutoff, ident.get("title", "")), True
    if not design["is_cash_support"]:
        log("clauses", "error", f"현금 지원금 법안이 아니에요: {design['not_supported_reason']}", dict(design=design))
        triaged["unsupported"] = f"현금 지원금 계산기를 적용할 수 없어요: {design['not_supported_reason']}"
        _settle_bg(calc_job)  # 현금 기구까지 총액형으로 다시 계산하므로 동시 작업 결과는 쓰지 않는다
        return _rest_by_method(pdf, operative, ident, cutoff, decision, triaged, log)
    bad = {p.split(":")[0] for p in problems}
    design["clauses"] = [c for c in design["clauses"] if re.sub(r"\s+", "", c["quote"]) in operative]
    _locate_pages(design, pages)
    kept = {c["id"] for c in design["clauses"]}
    # decree and ledger amounts need no bill clause; the others must point at a clause that survived
    design["groups"] = [g for g in design["groups"] if g["name"] not in bad
                        and (g["amount_clause_id"] in kept or g["amount_kind"] in ("법령 금액",) + LEDGER_FIRST)]
    if design["split"]["in_bill"] and (design["split"]["clause_id"] not in kept or "분담비율" in bad):
        design["split"]["in_bill"] = False
    if design["split"].get("own_payer") and (design["split"].get("own_payer_clause_id") not in kept or "분담비율" in bad):
        design["split"]["own_payer"] = ""
    if not design["groups"]:
        log("clauses", "error", "검증을 통과한 지급 그룹이 없어요", dict(problems=problems))
        triaged["unsupported"] = "지급대상·지급액 조문을 원문과 대조하지 못해 계산하지 못했어요: " + "; ".join(problems[:3])
        _settle_bg(calc_job)
        return _rest_by_method(pdf, operative, ident, cutoff, decision, triaged, log)
    log("clauses", "done",
        f"조문 {len(design['clauses'])}개 원문 확인 · 대상 그룹 {len(design['groups'])}개 · "
        f"지급연도 {design['payment_years'][0]}~{design['payment_years'][-1]}" + (" (1회 재작성)" if retried else ""),
        dict(design=design, problems=problems, usage=info))

    # 3. 원장 검색 ------------------------------------------------------
    log("search", "running", "기준정보 원장에서 발의일 이전 공개 자료를 검색하는 중", None)
    found, hits = {}, {}
    for g in design["groups"]:
        hits[g["name"]] = _hit_ids(g["search_queries"], cutoff, ident["bill_no"])
        found[g["name"]] = dict(people=people_candidates(g["search_queries"], cutoff, ident["bill_no"],
                                                         design["payment_years"]),
                                rate=_rate_candidates(g["rate_queries"], cutoff, ident["bill_no"]) if g["needs_rate"] else [],
                                amount=candidates(g["amount_queries"], cutoff, ident["bill_no"], 14,
                                                  keep=lambda r: bool(re.search(r"원|KRW", r.get("unit") or ""))
                                                  or r.get("unit") in ("회", "회/년"))  # 이용·지급 횟수 → months_ledger_id
                                if g.get("amount_kind") in LEDGER_FIRST else [])
    split_cands = ([] if design["split"]["in_bill"]
                   else candidates(design["split"]["search_queries"] + ["재원분담", "국고보조율", "분담비율"],
                                   cutoff, ident["bill_no"], 10, keep=_split_row))
    log("search", "done", " · ".join(f"{k} 후보 {len(v['people'])}개" for k, v in found.items()),
        dict(found={k: dict(queries=next(g for g in design["groups"] if g["name"] == k)["search_queries"],
                            people=[_brief(r) for r in v["people"]], rate=[_brief(r) for r in v["rate"]])
                    for k, v in found.items()},
             split=[_brief(r) for r in split_cands]))

    # 3b. GPT: 원장 재검색 — 후보에 맞는 행이 없으면 AI가 검색어를 바꿔 한 번 더(코드가 같은 기준으로 거름) ---------
    more_txt = "\n\n".join(
        f"[그룹] {g['name']} — {g['who']}\n" + "\n".join(
            f"({kind}) 검색어 {qs}\n" + ((_people_txt(rows, hits[g["name"]]) if kind == "인원" else
                                        "\n".join(json.dumps(_brief(r), ensure_ascii=False) for r in rows)) or "(후보 없음)")
            for kind, qs, rows in (("인원", g["search_queries"], found[g["name"]]["people"]),
                                   ("지급률", g["rate_queries"], found[g["name"]]["rate"]),
                                   ("단가", g.get("amount_queries", []), found[g["name"]]["amount"]))
            if kind == "인원" or (kind == "지급률" and g["needs_rate"]) or (kind == "단가" and g.get("amount_kind") in LEDGER_FIRST))
        for g in design["groups"])
    more, info_more = gpt("ledger_more", MORE_PROMPT.format(cutoff=cutoff, groups=more_txt), MORE_SCHEMA)
    added = []
    for m in more["groups"]:
        g = next((x for x in design["groups"] if x["name"] == m["name"]), None)
        if not g or m["ok"] or not m["more_queries"]:
            continue
        slot = {"인원": "people", "지급률": "rate", "단가": "amount"}[m["kind"]]
        new_rows = (people_candidates(m["more_queries"], cutoff, ident["bill_no"], design["payment_years"]) if slot == "people"
                    else _rate_candidates(m["more_queries"], cutoff, ident["bill_no"]) if slot == "rate"
                    else candidates(m["more_queries"], cutoff, ident["bill_no"], 14,
                                    keep=lambda r: bool(re.search(r"원|KRW", r.get("unit") or ""))))
        have = {r["id"] for r in found[g["name"]][slot]}
        fresh = [r for r in new_rows if r["id"] not in have]
        found[g["name"]][slot] += fresh
        if slot == "people":
            hits[g["name"]] |= _hit_ids(m["more_queries"], cutoff, ident["bill_no"])
        added.append(f"{g['name']} {m['kind']} +{len(fresh)}")
    log("search", "done", "원장 재검색: " + (" · ".join(added) or "추가 검색 없음(후보가 맞거나 부처 자료로 판단)"),
        dict(more=more, usage=info_more.get("usage")))

    # 4. GPT: 근거 선택 -------------------------------------------------
    log("pick", "running", "AI가 후보 중에서 조문 범위·기준시점이 맞는 근거를 고르는 중", None)
    groups_txt = "\n\n".join(
        f"[그룹] {g['name']} (sign {g['sign']}){' [승계]' if g.get('succession') else ''} — {g['who']}\n인원 후보:\n"
        + (_people_txt(found[g["name"]]["people"], hits[g["name"]]) or "(없음)")
        + (("\n지급률 후보:\n" + ("\n".join(json.dumps(_brief(r), ensure_ascii=False)
                                     for r in found[g["name"]]["rate"]) or "(없음)")) if g["needs_rate"] else "")
        + (("\n지급액 후보:\n" + ("\n".join(json.dumps(_brief(r), ensure_ascii=False)
                                     for r in found[g["name"]]["amount"]) or "(없음)"))
           if g.get("amount_kind") in LEDGER_FIRST else "")
        for g in design["groups"])
    split_txt = ("조문에 분담비율 있음 — 고르지 마세요" if design["split"]["in_bill"]
                 else "\n".join(json.dumps(_brief(r), ensure_ascii=False) for r in split_cands) or "(없음)")
    picks, info2 = gpt("evidence_pick", PICK_PROMPT.format(cutoff=cutoff, years=design["payment_years"],
                                                          groups=groups_txt, split=split_txt) + method,
                       _named(PICK_SCHEMA, [g["name"] for g in design["groups"]]))
    if overlap := _shared_source(picks, design):  # 같은 자료의 두 행이 두 그룹에 → 같은 사람을 두 번 셀 수 있음
        picks, info2 = gpt("evidence_pick", PICK_PROMPT.format(cutoff=cutoff, years=design["payment_years"],
                                                              groups=groups_txt, split=split_txt)
                           + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + overlap,
                           _named(PICK_SCHEMA, [g["name"] for g in design["groups"]]))
        if still := _shared_source(picks, design):
            log("pick", "running", f"같은 자료 행 중복 사용 유지 — 검토 필요: {still}", None)
    if skipped := "\n".join(x for x in (_skipped_amounts(picks, design, found), _older_people(picks, design, found)) if x):  # 원장 단가 후보를 두고 웹으로 가려 함(2211034 시간당 3,000원 → 서울형 30만원)
        picks, info2 = gpt("evidence_pick", PICK_PROMPT.format(cutoff=cutoff, years=design["payment_years"],
                                                              groups=groups_txt, split=split_txt) + method
                           + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + skipped,
                           _named(PICK_SCHEMA, [g["name"] for g in design["groups"]]))
    log("pick", "done", "근거 선택 완료 — 코드가 공개일·단위·자기 의안 여부를 재검증", dict(picks=picks, usage=info2))

    # 4b. 원장에 없으면 GPT 웹 검색 → 코드가 원문을 직접 열어 숫자 확인 --------------------
    pick_by = {p["name"]: p for p in picks["groups"]}
    asks = [(g, "인원") for g in design["groups"]
            if not pick_by.get(g["name"], {}).get("ledger_id") and not pick_by.get(g["name"], {}).get("total_ledger_id")
            and g["name"] not in (overrides or {})]
    asks += [(g, "단가") for g in design["groups"]
             if g.get("amount_kind") in LEDGER_FIRST and not pick_by.get(g["name"], {}).get("amount_ledger_id")
             and not pick_by.get(g["name"], {}).get("total_ledger_id")]
    web_hits, web_amounts, web_missing = {}, {}, {}
    if asks:
        log("web", "running", f"원장에 없는 {len(asks)}개 값을 AI가 웹에서 찾는 중 (발의일 이전 공표 자료만)", None)
        web_prompt = WEB_PROMPT.format(cutoff=cutoff, groups="\n".join(
            f"- [{kind}] {g['name']}: " + (g["who"] if kind == "인원" else
                                           f"{' / '.join(g['amount_queries']) or g['amount_analog']} (조문 {g['amount_clause_id']})")
            for g, kind in asks))
        for attempt in range(2):
            hits, info3 = gpt("web_lookup", web_prompt, _named(WEB_SCHEMA, sorted({g["name"] for g, _ in asks})), web=True)
            rejected = []
            for h in hits["groups"]:
                key = f"{h['name']}|{h['kind']}"
                merged, problems = merge_web(h, cutoff)
                rejected += problems
                if merged:
                    (web_hits if h["kind"] == "인원" else web_amounts)[h["name"]] = merged
                    web_missing.pop(key, None)
                elif not h["found"] and h.get("missing"):
                    web_missing[key] = h["missing"]
            if not rejected or attempt:
                break
            log("web", "running", f"검증 실패 {len(rejected)}건 → AI에 되돌려 다시 찾게 하는 중", dict(problems=rejected))
            web_prompt += "\n\n=== 이전 답의 검증 실패(다른 자료를 찾으세요) ===\n" + "\n".join(rejected)
        log("web", "done", " · ".join([f"{k}: {v['value']:,.0f}명 ({v['verify_note']})" for k, v in web_hits.items()]
                                      + [f"{k} 단가: {' / '.join(f'{x:,.0f}' for x in v['values'])}원 ({v['verify_note']})"
                                         for k, v in web_amounts.items()]
                                      + [f"{k}: 공개 자료 없음 — {v}" for k, v in web_missing.items()]) or "웹에서도 찾지 못함",
            dict(hits=web_hits, amounts=web_amounts, missing=web_missing,
                 searches=info3.get("searches"), usage=info3.get("usage")))

    # 5. 검증 + 계산 ----------------------------------------------------
    log("calc", "running", "선택된 근거를 검증하고 산식에 값을 넣어 계산하는 중", None)
    aside = unpriced_factors(dict(design=design, decision=decision))
    if calc_job:  # 가이드북 경로: 현금 산식 밖 기구는 방법 결정표대로 계산기에 나눠 보낸다(위에서 동시에 시작)
        lump_ans, committee_ans = calc_job.result()
    else:
        lump_ans = _run_lump(pdf, operative, ident, cutoff, [f for f in decision["factors"]
                                                              if f["clause_id"] in {m["clause_id"] for m in aside}],
                             triaged, log) if aside else None
        # 과거 운영 실적이 없는 새 위원회는 총액형이 넘기므로(위원 수 × 회의 × 수당) 위원회 계산기로
        lumped = {it["factor"] for it in (lump_ans or {}).get("items", [])}
        new_committees = [f for f in decision["factors"] if f["clause_id"] in {m["clause_id"] for m in aside}
                          and f["cost_type"] == "위원회·협의체" and f["clause_id"] not in lumped]
        committee_ans = _committee_design(pdf, operative, ident, cutoff, new_committees, triaged, log) if new_committees else None
    state = dict(design=design, picks=picks, ident=ident, cutoff=cutoff, raw=raw, web_hits=web_hits, lump=lump_ans,
                 method=triaged.get("method"), facts=triaged.get("facts"),
                 committee=committee_ans, ledger_more=more,
                 web_amounts=web_amounts, web_missing=web_missing,
                 found={k: dict(people=[_brief(r) for r in v["people"]], rate=[_brief(r) for r in v["rate"]],
                                amount=[_brief(r) for r in v["amount"]])
                        for k, v in found.items()},
                 split_cands=[_brief(r) for r in split_cands], model=MODEL, triage=tri, decision=decision,
                 usage=[tri_info.get("usage"), info.get("usage"), info2.get("usage")])
    out = compute(state, overrides)
    log("calc", "done", f"계산 완료 ({time.time() - t0:.0f}초)"
        + (f" · 근거 없는 값 {len(out['needs_input'])}개" if out["needs_input"] else ""), dict(checks=out["checks"]))
    return out


START_YEAR = "추계 시작 연도"
AMOUNT_KEY = "지급액"  # 입력값 키: "<그룹 이름>|지급액"


def shift_period(state: dict, start) -> dict:
    """분석관이 추계 시작 연도를 바꾸면 지급연도·그룹별 한정 연도·위원회·총액 항목의 연도를 같은 햇수만큼 옮긴 사본.
    추계 시작 연도는 부칙·심사기간·같은 제도 선례에 따라 갈려 규칙 하나로 정해지지 않으므로, AI가 잡은 기간을 기본으로 두고 바꿀 수 있게 한다."""
    years = (state.get("design") or {}).get("payment_years") or []
    if not start or not years:
        return state
    by = int(start["value"] if isinstance(start, dict) else start) - min(years)
    if not by or abs(by) > 5:
        return state
    move = lambda ys: [y + by for y in ys]  # noqa: E731
    design = dict(state["design"], payment_years=move(years),
                  payment_years_why=f"분석관 지정: {min(years) + by}년부터({state['design'].get('payment_years_why', '')})",
                  groups=[dict(g, only_years=move(g.get("only_years") or [])) for g in state["design"]["groups"]])
    out = dict(state, design=design)
    for key, rows in (("committee", "factors"), ("lump", "items")):
        if state.get(key) and state[key].get(rows):
            out[key] = dict(state[key], **{rows: [dict(r, years=move(r.get("years") or [])) for r in state[key][rows]]})
    return out


def compute(state: dict, overrides: dict | None = None) -> dict:
    """Deterministic part only: verify GPT's picks, apply user inputs, calculate. No model call."""
    state = dict(state, decision=triage.settle(state.get("decision")))  # 옛 실행에도 바뀐 일반 규칙(3호 요청·수입 증가)
    if state.get("kind") == "method":
        return compute_method(state, overrides)
    state = shift_period(state, (overrides or {}).get(START_YEAR))
    design, cutoff = state["design"], state["cutoff"]
    spec, checks, needs = build_spec(design, state["picks"], state["found"], state["split_cands"], state["ident"],
                                     cutoff, state["raw"], overrides or {}, state["web_hits"],
                                     state.get("web_amounts"), state.get("web_missing"),
                                     payers={b["payer"] for f in (state.get("method") or {}).get("factors", [])
                                             for b in f["bodies"] if b.get("method") == "현금지원 산식"})
    result = estimate(spec)
    for name, sc in result["scenarios"].items():
        bad_years = [y for y, v in sc["per_year_won"].items() if v <= 0]
        if bad_years:
            checks.append(dict(item=f"합계 점검({name})", ok=False,
                               text=f"{', '.join(bad_years)}년 합계가 0 이하 — 차감 그룹이 기본 그룹보다 크거나 기본 대상 근거가 없음"))
            needs = needs or [dict(name=g["name"], who=g["who"], reason="합계가 0 이하라 대상 근거 재확인 필요",
                                   sign=g["sign"], queries=g["search_queries"])
                              for g in design["groups"] if g["sign"] > 0]
            break
    missing = unpriced_factors(state)
    lump_out = None
    alt = _alt_clauses(state.get("method"))
    lump_main, lump_alt = _split_lump(state.get("lump"), alt)
    com_main, com_alt = _split_committee(state.get("committee"), alt)
    if lump_main:
        lump_factors = [f for f in state["decision"]["factors"] if f["clause_id"] in {m["clause_id"] for m in missing}]
        lump_out = lump.compute(lump_main, lump_factors, state["ident"]["bill_no"], cutoff)
        lump.merge(result, lump_out)
        priced = {it["factor"] for it in lump_main["items"] if it["amount_won"] > 0}
        missing = [m for m in missing if m["clause_id"] not in priced]
    if com_main:
        from backend.nabo_style import committee_calc
        ids = {f["clause_id"] for f in com_main["factors"]}
        cres = committee_calc.compute(com_main, [f for f in state["decision"]["factors"] if f["clause_id"] in ids],
                                      state["ident"]["bill_no"], cutoff, state["ident"].get("title", ""),
                                      payers=_payers(state.get("method")))
        _add_committee(result, cres)
        missing = [m for m in missing if m["clause_id"] not in ids]
    if alt:
        result["alternatives"] = _alternatives(lump_alt, com_alt, state["decision"], state["ident"], cutoff,
                                               state.get("method"))
    for f in missing:
        checks.append(dict(item=f"추계 요인 미산출({f['clause_id']})", ok=False,
                           text=f"{f['title']}: 추계 대상으로 판단했지만 현금지원 산식 밖이라 총액에 빠져 있음 — {f['why']}"))
    requests = data_requests(needs) + [dict(item=f"{f['title']} 소요액", who=f["clause_id"], why=f["why"],
                                            kind="부처 자료 요청" if f["agency_data"] else "공개 자료 보강(원장·웹)", sign=1)
                                       for f in missing if not (lump_out and any(r["who"] == f["clause_id"] for r in lump_out["requests"]))]
    if lump_out:
        requests += lump_out["requests"]
    return dict(status="needs_input" if needs else "partial" if missing else "done", spec=spec, result=result,
                checks=checks, needs_input=needs + _entered(design, overrides or {}, cutoff, needs),
                data_requests=requests, missing_factors=missing, state=state,
                overrides=overrides or {})


def _add_committee(result: dict, cres: dict) -> None:
    """The committee calculator's 기본 years onto every cash scenario (국가 부담 — 위원회 계산기는 국비만 셈)."""
    base = cres["scenarios"]["기본"]
    per = base["per_year_won"]
    for sc in result["scenarios"].values():
        for y, v in per.items():
            sc["per_year_won"][y] = sc["per_year_won"].get(y, 0) + v
        sc["total_won"] += sum(per.values())
        sc["national_won"] += base.get("national_won", sum(per.values()))
        sc["local_won"] = sc.get("local_won", 0) + base.get("local_won", 0)
    result["evidence"] = result.get("evidence", []) + cres["evidence"]


def _book_picks(triaged: dict) -> list[str]:
    return [p["section"] for p in _book_pick_rows(triaged)]


def _book_pick_rows(triaged: dict) -> list[dict]:
    """목차에서 고른 절(위원회 절은 단계 태그 포함) — guidebook.for_step이 단계별로 나눈다."""
    return (triaged.get("triage") or {}).get("guide_picks") or []


def _book_committee(triaged: dict, ident: dict) -> str | None:
    """가이드북 경로: 위원회 장을 펴면 늘 읽는 산식·칸·단가 절 + 목차에서 고른 판단 절. 꺼져 있으면 None(기존 경로)."""
    from backend.nabo_style import guidebook
    if not guidebook.ON:
        return None
    ids = guidebook.for_step(_book_pick_rows(triaged), "수당")
    return guidebook.render(ids, ident["bill_no"] or "", triaged.get("cutoff") or "9999", ident.get("title", ""))


def _frames(operative: str, ident: dict, triaged: dict) -> str:
    from backend.nabo_style import guidebook
    if not guidebook.ON:
        return guides.frames_block(operative, ident["bill_no"] or "")
    # 총액형 단계는 수당 칸 절을 뺀 고른 절(현금지원 틀·위원회총액·용역·시스템·인력 등)을 함께 읽는다
    ids = guidebook.for_step(_book_pick_rows(triaged), "총액")
    return ("\n\n=== 가이드북: 목차에서 고른 절(산식 틀·총액형 관행) ===\n"
            + guidebook.render(ids, ident["bill_no"] or "", triaged.get("cutoff") or "9999", ident.get("title", ""))) if ids else ""


def _law_full(triaged: dict) -> str:
    """판정 단계가 받아 둔 '의안이 고치는 조의 현행 전문' — 바뀌지 않는 항의 현행 정수·상한·기간을 뒤 단계도 쓰게 한다."""
    return current_law.amended_block((triaged.get("triage") or {}).get("current_law"))


def _book_all(triaged: dict, ident: dict) -> str:
    """사실 확인·방법 결정이 읽는 절: 목차에서 고른 판단 절 전부(칸·단가 절은 계산 단계에서)."""
    from backend.nabo_style import guidebook
    ids = guidebook.for_step(_book_pick_rows(triaged), "판정")
    return guidebook.render(ids, ident["bill_no"] or "", triaged.get("cutoff") or "9999", ident.get("title", "")) if ids else ""


def _settle(pdf: bytes, raw: str, operative: str, ident: dict, cutoff: str, triaged: dict, log: Log) -> dict:
    """가이드북 경로: 1차 판정 → 사실 확인 → 방법 결정 → 최종 판정으로 회답 유형을 다시 정한다.
    방법 결정이 검증을 못 넘으면 1차 판정을 그대로 쓴다."""
    from backend.nabo_style import inquiry, method
    tri = triaged["triage"]
    fiscal = [f for f in tri["factors"] if f["effect"] in triage.FISCAL]
    if not fiscal:
        return triaged["decision"]
    guide, text, bill = _book_all(triaged, ident), (triage.PDF_ATTACHED if pdf else raw[:60000]), ident["bill_no"] or ""
    ids = {f["clause_id"] for f in fiscal}
    asked = [q for q in tri["questions"] if q.get("factor") in ids] if "questions" in tri else None  # 1차 판정이 함께 적은 질문
    log("inquiry", "running", "1차 판정이 확인할 사실을 적지 않아 사실 확인을 건너뜀" if asked == [] else
        f"AI가 판정 전에 확인할 사실(유사·전신 기구, 조례, 부처 용역 등)을 찾는 중", None)
    # '의안 본문' 인용은 제안이유·신구조문대비표까지 의안 문서 전체에서 찾는다(제안이유의 노선 연장·현황 수치도 의안이 밝힌 사실)
    facts, problems, usage = inquiry.run(gpt, fiscal, guide, bill, cutoff, text, raw or operative, pdf=pdf, asked=asked,
                                         law=tri.get("current_law"))
    triaged["facts"] = facts
    triaged.setdefault("usage", []).extend(usage)
    log("inquiry", "done", f"확인한 사실 {len(facts)}개(찾음 {sum(x['found'] for x in facts)}개)"
        + (f" · 출처 검증 실패 {len(problems)}건은 '확인 불가'로" if problems else ""), dict(facts=facts, problems=problems))
    log("method", "running", f"AI가 요인별 최종 판정과 기구별 추계 방법을 정하는 중", None)
    ans, problems, usage = method.run(gpt, tri, inquiry.table_block(facts), guide, bill, cutoff, text, pdf=pdf)
    triaged["usage"].extend(usage)
    if ans is None:
        log("method", "error", "방법 결정이 검증을 통과하지 못했어요 — 1차 판정으로 진행합니다", dict(problems=problems))
        return triaged["decision"]
    method.apply(tri, ans)
    decision = triage.decide(tri)
    triaged.update(decision=decision, method=ans)
    changed = [f["clause_id"] for f in tri["factors"] if f.get("first_decision") not in (None, f["decision"])]
    log("method", "done", f"{decision['label']} · 기구 {sum(len(f['bodies']) for f in ans['factors'])}개"
        + (f" · 1차 판정 변경 {len(changed)}개({', '.join(changed[:4])})" if changed else ""), dict(method=ans))
    return decision


def _method_rows(state: dict, *, alt: bool) -> list[dict]:
    from backend.nabo_style import method
    return method.bodies(state["method"], alt=alt) if state.get("method") else []


def _alt_clauses(m: dict | None) -> set[str]:
    from backend.nabo_style import method
    return {b["clause_id"] for b in method.bodies(m, alt=True)} if m else set()


def _payers(m: dict | None) -> dict[str, str]:
    return {b["id"]: b["payer"] for f in (m or {}).get("factors", []) for b in f["bodies"]}


def _split_lump(ans: dict | None, alt: set[str]) -> tuple[dict | None, dict | None]:
    """총액형 답을 합계에 넣을 몫과 3호·1호의 '추계한다면' 참고 몫으로 나눈다(요인 조문 기준)."""
    if not ans:
        return None, None
    part = lambda keep: dict(ans, items=[it for it in ans["items"] if (it["factor"] in alt) == keep],
                             not_estimated=[n for n in ans["not_estimated"] if any(c in n["item"] for c in alt) == keep])
    main, other = part(False), part(True)
    return main if main["items"] or main["not_estimated"] else None, other if other["items"] else None


def _split_committee(ans: dict | None, alt: set[str]) -> tuple[dict | None, dict | None]:
    if not ans:
        return None, None
    main = dict(ans, factors=[f for f in ans["factors"] if f["clause_id"] not in alt])
    other = dict(ans, factors=[f for f in ans["factors"] if f["clause_id"] in alt])
    return main if main["factors"] else None, other if other["factors"] else None


def _alternatives(lump_alt: dict | None, com_alt: dict | None, decision: dict, ident: dict, cutoff: str,
                  m: dict | None) -> list[dict]:
    """3호·1호로 둔 요인의 '추계한다면' 금액(합계 제외) — 요인마다 따로."""
    from backend.nabo_style import committee_calc
    by = {f["clause_id"]: f for f in decision["factors"]}
    out = []
    for c in sorted(_alt_clauses(m)):
        per: dict[str, float] = {}
        evidence = []
        if com_alt and any(f["clause_id"] == c for f in com_alt["factors"]):
            one = dict(com_alt, factors=[f for f in com_alt["factors"] if f["clause_id"] == c])
            cres = committee_calc.compute(one, [by[c]] if c in by else [], ident["bill_no"], cutoff, ident.get("title", ""),
                                          payers=_payers(m))
            for y, v in cres["scenarios"]["기본"]["per_year_won"].items():
                per[y] = per.get(y, 0) + v
            evidence += cres["evidence"]
        if lump_alt and any(it["factor"] == c for it in lump_alt["items"]):
            one = dict(lump_alt, items=[it for it in lump_alt["items"] if it["factor"] == c])
            lo = lump.compute(one, [by[c]] if c in by else [], ident["bill_no"], cutoff)
            for y, v in lo["per_year"].items():
                per[y] = per.get(y, 0) + v
            evidence += lo["evidence"]
        f = by.get(c, {})
        out.append(dict(clause_id=c, title=f.get("title", ""), decision=f.get("decision", ""), reason=f.get("reason", ""),
                        per_year_won=per, total_won=sum(per.values()), evidence=evidence,
                        bodies=[b for b in _method_rows(dict(method=m), alt=True) if b["clause_id"] == c]))
    return out


def _method_calcs(pdf: bytes, operative: str, ident: dict, cutoff: str, decision: dict, triaged: dict, log: Log,
                  alt_only: bool = False, cash_path: bool = True) -> tuple[dict | None, dict | None]:
    """방법 결정표대로: 수당 산식 기구는 위원회 계산기로, 그 밖(결산·예산 준용, 인건비, 용역·시스템 단가, 부처 자료)은
    총액형으로. 현금지원 산식은 현금 경로가 다룬다 — 현금 경로가 열리지 않는 의안(요인 유형이 서비스·바우처 등)이면
    그 기구도 총액형(인원 × 횟수 × 단가 칸)으로 보내 통째로 빠지지 않게 한다. 3호·1호 요인의 참고 기구도 함께 보낸다."""
    from backend.nabo_style import method
    rows = (([] if alt_only else _method_rows(triaged, alt=False)) + _method_rows(triaged, alt=True))
    if cash_path:
        rows = [b for b in rows if b["method"] != method.CASH]
    by = {f["clause_id"]: f for f in decision["factors"]}
    of = lambda rs: [by[c] for c in dict.fromkeys(b["clause_id"] for b in rs) if c in by]
    lump_rows = [b for b in rows if b["method"] != method.ALLOWANCE]
    com_rows = [b for b in rows if b["method"] == method.ALLOWANCE]
    lump_ans = _run_lump(pdf, operative, ident, cutoff, of(lump_rows), triaged, log, bodies=lump_rows) if lump_rows else None
    # 추계기간은 의안마다 한 번: 총액 설계가 정한 기간을 위원회 계산에도 그대로 넘긴다(단계마다 따로 세면 1년씩 어긋남)
    period = None
    if lump_ans and lump_ans.get("period_start"):
        start = lump_ans["period_start"]
        period = (start, start + max(1, lump_ans.get("period_length") or 5) - 1, lump_ans.get("period_why", ""))
    com_ans = (_committee_design(pdf, operative, ident, cutoff, of(com_rows), triaged, log, bodies=com_rows, period=period)
               if com_rows else None)
    return lump_ans, com_ans


def _follow_cash_precedent(triaged: dict, decision: dict, log: Log) -> dict:
    """방법 결정이 미추계(3호·1호)로 둔 현금 요인인데, 같은 제도에서 같은 것을 바꾼 선례가 추계로 처리됐으면(근거 '강함')
    그 선례를 따라 추계(부처 자료)·현금지원 산식으로 바꾼다 — 방법 결정은 현금 선례를 보기 전에 내려지기 때문."""
    from backend.nabo_style import cash_basis, method
    ans, tri = triaged.get("method"), triaged["triage"]
    strong = [x for x in (triaged.get("cash_basis") or {}).get("items", [])
              if x.get("decision") == "추계" and x.get("strength") == "강함" and x.get("picks")]
    if not ans or not strong:
        return decision
    cash = {f["clause_id"] for f in decision["factors"] if f.get("cost_type") in CASH_TYPES}
    used = {b["id"] for f in ans["factors"] for b in f["bodies"]}
    changed = []
    for f in ans["factors"]:
        hit = next((x for x in strong if cash_basis._arts(f["clause_id"]) & cash_basis._arts(x.get("clause", ""))), None)
        if f["clause_id"] not in cash or f["decision"] not in ("3호", "1호") or not hit:
            continue
        payer = next((b["payer"] for b in f["bodies"]), "국가")
        bid = next(f"B{i}" for i in range(1, 99) if f"B{i}" not in used | {b["id"] for b in f["bodies"]})
        f.update(decision="추계(부처 자료)", reason_type="해당없음", reason=hit.get("formula") or hit.get("reason", ""),
                 why=f"같은 제도·같은 변경 선례가 추계로 처리돼 그 처리를 따름({hit.get('strength_why', '')}) · 방법 결정 단계의 판단: {f['why']}",
                 bodies=[dict(id=bid, name=hit.get("name") or f["clause_id"], method=method.CASH, payer=payer,
                              includes=hit.get("formula", ""), alt=False, why=hit.get("reason", ""))])
        used.add(bid)
        changed.append(f["clause_id"])
    if not changed:
        return decision
    method.apply(tri, ans)
    decision = triage.decide(tri)
    triaged.update(decision=decision, method=ans)
    log("method", "done", f"같은 제도 선례를 따라 추계로 바꿈 {len(changed)}개({', '.join(changed[:4])}) → {decision['label']}", dict(method=ans))
    return decision


def _rest_by_method(pdf: bytes, operative: str, ident: dict, cutoff: str, decision: dict, triaged: dict, log: Log) -> dict:
    """현금 조문은 있지만 계산할 지급 그룹이 없는 섞인 의안: 현금 요인은 미산출로 두고 나머지 요인(용역·위원회·총액)은
    방법 결정표대로 계산한다 — 현금 설계가 비었다고 의안 전체를 멈추지 않는다."""
    from backend.nabo_style import method
    if triaged.get("method") and any(b["method"] != method.CASH for b in _method_rows(triaged, alt=False)):
        return _run_by_method(pdf, operative, ident, cutoff, decision, triaged, log)
    return dict(status="triaged", state=triaged)


def _run_by_method(pdf: bytes, operative: str, ident: dict, cutoff: str, decision: dict, triaged: dict, log: Log,
                   alt_only: bool = False) -> dict:
    """현금지원이 없는 의안(가이드북 경로): 방법 결정표대로 계산하고, 3호·1호의 참고 금액은 따로 붙인다."""
    from backend.nabo_style import committee_calc
    lump_ans, com_ans = _method_calcs(pdf, operative, ident, cutoff, decision, triaged, log, alt_only=alt_only, cash_path=False)
    alt = _alt_clauses(triaged.get("method"))
    lump_main, lump_alt = _split_lump(lump_ans, alt)
    com_main, com_alt = _split_committee(com_ans, alt)
    alternatives = _alternatives(lump_alt, com_alt, decision, ident, cutoff, triaged.get("method")) if alt else []
    if alt_only:  # 미첨부: 합계 없이 참고 금액만
        triaged["alternatives"] = alternatives
        triaged["lump"], triaged["committee"] = lump_ans, com_ans
        return dict(status="triaged", state=triaged)
    state = dict(triaged, kind="method", design=com_ans, lump=lump_ans, raw=operative)
    out = compute_method(state, {})
    base = out["result"]["scenarios"]["기본"]["total_won"]
    log("calc", "done", f"합계 {base / 1e6:,.0f}백만원" + (f" · 미산출 {len(out['missing_factors'])}개" if out["missing_factors"] else "")
        + (f" · 3호 참고 {len(alternatives)}개" if alternatives else ""), dict(result=out["result"]))
    return out


EDIT_FIELDS = (("units", "설치 수", "곳"), ("members", "지급 인원", "명"), ("meetings", "연 회의 횟수", "회"), ("unit_won", "1회 단가", "원"))


def _edited(com_ans: dict | None, lump_ans: dict | None, overrides: dict) -> tuple[dict | None, dict | None]:
    """분석관이 고친 칸 값을 위원회·총액 설계 답의 사본에 넣는다. 키: '위원회|조문|기구|칸', '총액|번호|칸', '총액|번호|곱|번호'."""
    import copy
    com, lmp = copy.deepcopy(com_ans), copy.deepcopy(lump_ans)
    for key, v in (overrides or {}).items():
        val, part = float(v["value"] if isinstance(v, dict) else v), key.split("|")
        if part[0] == "위원회" and com and len(part) == 4:
            for f in com["factors"]:
                for b in f["bodies"]:
                    if f["clause_id"] == part[1] and b["body_id"] == part[2] and part[3] in b:
                        slot = b[part[3]]
                        slot.update(value=val, min=min(slot["min"], val), max=max(slot["max"], val), kind="분석관 입력")
        elif part[0] == "총액" and lmp and len(part) >= 3 and part[1].isdigit() and int(part[1]) < len(lmp["items"]):
            it = lmp["items"][int(part[1])]
            if part[2] == "곱" and len(part) == 4 and part[3].isdigit() and int(part[3]) < len(it.get("multipliers") or []):
                it["multipliers"][int(part[3])].update(value=val, agency_data=False)
            elif part[2] in ("amount_won", "quantity", "ratio", "growth_rate"):
                it[part[2]] = val
    start = (overrides or {}).get(START_YEAR)
    rows = [f for f in (com or {}).get("factors", [])] + [it for it in (lmp or {}).get("items", [])]
    first = min((y for r in rows for y in r.get("years") or []), default=None)
    if start and first:
        by = int(start["value"] if isinstance(start, dict) else start) - first
        if by and abs(by) <= 5:
            for r in rows:
                r["years"] = [y + by for y in r.get("years") or []]
    return com, lmp


def _editable(com: dict | None, lmp: dict | None) -> list[dict]:
    """화면에서 고칠 수 있는 칸 목록(지금 값과 함께)."""
    out = []
    for f in (com or {}).get("factors", []):
        for b in f["bodies"]:
            out += [dict(key=f"위원회|{f['clause_id']}|{b['body_id']}|{k}", group=f"{b['name']} ({f['clause_id']})", label=label,
                         value=b[k]["value"], unit=unit, basis=b[k].get("kind", "")) for k, label, unit in EDIT_FIELDS if k in b]
    for i, it in enumerate((lmp or {}).get("items", [])):
        group = f"{it['name']} ({it['factor']})"
        out.append(dict(key=f"총액|{i}|amount_won", group=group, label=f"기준 금액({it['amount_year']}년)", value=it["amount_won"], unit="원", basis=it["basis"]))
        out += [dict(key=f"총액|{i}|곱|{j}", group=group, label=m["name"], value=m["value"], unit=m["unit"],
                     basis="값 없음 — 부처 자료 필요" if not m["value"] else "부처 확인 필요" if m.get("agency_data") else "") for j, m in enumerate(it.get("multipliers") or [])]
        if it["quantity"] != 1:
            out.append(dict(key=f"총액|{i}|quantity", group=group, label="수량", value=it["quantity"], unit="", basis=""))
        if it["ratio"] != 1:
            out.append(dict(key=f"총액|{i}|ratio", group=group, label="비율", value=it["ratio"], unit="", basis=""))
    return out


def compute_method(state: dict, overrides: dict | None = None) -> dict:
    """방법 결정 경로(위원회 수당·총액형)의 계산만: 저장된 설계 답에 분석관이 고친 값을 넣어 다시 계산한다. AI 호출 없음."""
    from backend.nabo_style import committee_calc
    decision, ident, cutoff = state["decision"], state["ident"], state["cutoff"]
    com_ans, lump_ans = _edited(state.get("design"), state.get("lump"), overrides or {})
    alt = _alt_clauses(state.get("method"))
    lump_main, lump_alt = _split_lump(lump_ans, alt)
    com_main, com_alt = _split_committee(com_ans, alt)
    alternatives = _alternatives(lump_alt, com_alt, decision, ident, cutoff, state.get("method")) if alt else []
    todo = [f for f in decision["factors"] if f["decision"] == "추계"]
    if com_main:
        result = committee_calc.compute(com_main, [f for f in todo if f["clause_id"] in {x["clause_id"] for x in com_main["factors"]}],
                                        ident["bill_no"], cutoff, ident.get("title", ""), payers=_payers(state.get("method")))
    else:
        result = lump.empty_result(ident["bill_no"], cutoff, ident.get("title", ""))
    result["clauses"] = [dict(id=f["clause_id"], quote=f.get("quote", "")) for f in todo]
    lump_out = lump.compute(lump_main, todo, ident["bill_no"], cutoff) if lump_main else None
    if lump_out:
        lump.merge(result, lump_out)
    result["alternatives"] = alternatives
    priced = {x["clause_id"] for x in (com_main or {}).get("factors", [])} | \
             {it["factor"] for it in (lump_main or {}).get("items", [])
              if it["amount_won"] > 0 and all(m["value"] for m in it.get("multipliers") or [])}
    asked = {r["who"] for r in (lump_out or {}).get("requests", [])}
    missing = [dict(clause_id=f["clause_id"], title=f["title"], agency_data=str(f.get("agency_data")) == "True",
                    why="기준 금액 부처 자료 대기 — 금액 미포함" if f["clause_id"] in asked
                    else "계산 단계가 검증을 통과하지 못해 금액 미포함") for f in todo if f["clause_id"] not in priced]
    requests = (lump_out or {}).get("requests", []) + [
        dict(item=f"{m['title']} 소요액", who=m["clause_id"], why=m["why"],
             kind="부처 자료 요청" if m["agency_data"] else "공개 자료 보강(원장·웹)", sign=1)
        for m in missing if m["clause_id"] not in asked]
    return dict(status="partial" if missing else "done", spec=dict(bill_no=ident["bill_no"], cutoff=cutoff, design=com_ans),
                result=result, checks=[], needs_input=[], data_requests=requests, missing_factors=missing,
                state=state, overrides=overrides or {}, editable=_editable(com_main, lump_main))


def _method_table(bodies: list[dict] | None, triaged: dict, what: str) -> str:
    """계산 단계에 붙이는 방법 결정표·사실 확인 표(가이드북 경로)."""
    from backend.nabo_style import inquiry, method
    if bodies is None:
        return ""
    return (f"\n\n=== 방법 결정표: 이 단계에서 다룰 기구 ({what}) ===\n" + method.table_block(bodies)
            + "\n- 위 기구만 다룹니다. 항목·기구마다 body_id에 [B…] 번호를 그대로 적습니다. 표에 없는 기구를 더하지 않습니다."
            + "\n- '추계한다면' 참고 기구도 같은 방식으로 채웁니다(코드가 합계에서 빼고 참고 금액으로 보여 줌)."
            + "\n\n=== 사실 확인 표(판정 전에 확인한 것 — 숫자는 여기 근거를 먼저 씀) ===\n"
            + inquiry.table_block(triaged.get("facts") or []))


def _committee_design(pdf: bytes, operative: str, ident: dict, cutoff: str, committees: list[dict], triaged: dict,
                      log: Log, bodies: list[dict] | None = None, period: tuple | None = None) -> dict | None:
    """위원회 칸(지급인원·회의 횟수·단가)을 AI가 근거와 함께 채우고 코드가 검증 — 못 넘으면 None(미산출로 남음)."""
    from backend.nabo_style import committee_calc
    log("committee", "running", f"AI가 위원회 {len(committees)}개의 지급인원·회의 횟수·단가를 정하는 중", None)
    prompt = committee_calc.prompt(ident["bill_no"], cutoff, committees, operative,
                                   triaged["triage"].get("precedents"), ident.get("committee", ""),
                                   law=ident.get("title", ""), guide_text=_book_committee(triaged, ident), period=period)
    prompt += _method_table(bodies, triaged, "수당 산식") + _law_full(triaged)
    span = period[:2] if period else None
    ans, info = gpt("committee_design", prompt, committee_calc.SCHEMA, pdf=pdf)
    problems = committee_calc.check(ans, committees, operative, bodies=bodies, period=span)
    if problems:
        ans, info = gpt("committee_design", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n"
                        + "\n".join(problems), committee_calc.SCHEMA, pdf=pdf)
        problems = committee_calc.check(ans, committees, operative, bodies=bodies, period=span)
    triaged.setdefault("usage", []).append(info.get("usage"))
    if problems:
        log("committee", "error", "위원회 칸 검증을 통과하지 못했어요 — 미산출로 남깁니다", dict(problems=problems))
        return None
    log("committee", "done", f"기구 {sum(len(f['bodies']) for f in ans['factors'])}개", dict(design=ans, usage=info.get("usage")))
    # 값마다 22대가 같은 류의 위원회에서 쓴 방식·건수·사례(화면 근거용) — 값은 바꾸지 않으므로 실패해도 진행한다
    from backend.nabo_style import committee_practice
    try:
        from backend.nabo_style import guidebook as _gb
        triaged["committee_practice"] = committee_practice.run(gpt, ans, committees, log, "9999" if _gb.TIMELESS else cutoff,
                                                               ident.get("bill_no") or "")
    except Exception as exc:  # noqa: BLE001
        log("practice", "error", f"위원회 관행 근거 붙이기를 건너뜀: {exc}", None)
    return ans


def _articles(text: str) -> set[str]:
    return set(re.findall(r"제\d+조(?:의\d+)?", re.sub(r"부칙\s*제\d+조", "", text or "")))


CASH_TYPES = {"현금지원금", "보상·배상", "사회보험"}


def unpriced_factors(state: dict) -> list[dict]:
    """추계 factors the cash design set aside (not_estimated) and no group prices: the total leaves them out, so the
    run must not read as a finished estimate (2204276 진료비 면제, 2204642 위원회 운영비)."""
    design, decision = state.get("design") or {}, state.get("decision") or {}
    factors = [f for f in decision.get("factors", []) if f.get("decision") == "추계"]
    if len(factors) < 2:  # one factor is the cash design itself, even when its groups name no clause
        return []
    priced = set().union(*[_articles(g.get("amount_clause_id")) for g in design.get("groups", [])])
    out = []
    for f in factors:
        own = _articles(f.get("clause_id")) - priced
        hit = [n for n in design.get("not_estimated", []) if own & _articles(n["item"] + " " + n["reason"])]
        # 위원회·사무국처럼 현금 산식 밖 유형은 설계가 not_estimated에 안 적어도 빠진다(2204909·2206114·2213951: 조용히 0원)
        other = bool(f.get("cost_type")) and f["cost_type"] not in CASH_TYPES and not hit
        if own and (hit or other) and not (_articles(f.get("clause_id")) & priced):
            out.append(dict(clause_id=f["clause_id"], title=f.get("title") or f["clause_id"],
                            agency_data=str(f.get("agency_data")) == "True",
                            why=hit[0]["reason"] if hit else f"현금지원 산식 밖 요인({f.get('cost_type')})"))
    return out


def data_requests(needs: list[dict]) -> list[dict]:
    """The analyst's data request: what only the ministry knows goes to the ministry; a public statistic we failed to
    find is our own gap (원장·웹 보강), not something to ask for."""
    out = []
    for n in needs:
        ministry = bool(re.search(r"부처 자료|부처자료", n["reason"]))
        out.append(dict(item=n["name"], who=n["who"], why=n["reason"],
                        kind="부처 자료 요청" if ministry else "공개 자료 보강(원장·웹)",
                        sign=n["sign"]))
    return out


@lru_cache(maxsize=1)
def _reply_dates() -> dict[str, str]:
    from backend.erce_web.config import GENERATED_DIR
    path = GENERATED_DIR / "nabo_style" / "reply_dates.json"
    if not path.exists():
        return {}
    return {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v or "")}


# 총액형 기준 금액·증가율이 자주 쓰는 원장 계열(보수 인상률 전망·청사 단가·과거 집행액) — 요인 제목 검색과 함께 늘 찾는다
LUMP_BASE_QUERIES = ["공무원임금 평균상승률", "명목임금상승률", "임차료 관리비", "시설공사비", "자산취득비", "인건비 업무지침",
                     "위원회 운영", "집행액", "운영비 예산", "시스템 구축", "시스템 유지", "연구용역",
                     "기본계획 수립", "종합계획", "실태조사", "통계조사"]
LUMP_MORE_PROMPT = """당신은 NABO 비용추계 담당자입니다. 아래 총액형 재정수반요인의 기준 금액(과거 집행액·예산, 보수 단가, 청사·집기 단가)과
증가율(공무원임금·명목임금 전망)을 기준정보 원장(발의일 {cutoff} 이전 공개 자료만)에서 찾고 있습니다. 웹으로 가기 전 단계입니다.
요인마다:
- 본 비용과 함께 딸린 비용(정보시스템 구축·유지, 사무공간 임차·시설공사, 집기·자산취득)도 찾습니다.
- 후보 중에 같은 기구·사업·단가 행이 있으면 ok=true, more_queries=[].
- 없으면 ok=false, more_queries에 다른 검색어 2~6개 — 기구의 다른 이름(일몰 전 이름 '안전운임' ↔ 새 이름 '표준운임'), 세부사업명,
  '집행액'·'운영비'·'예산' 같은 말, 짧은 단어 1~3개짜리로(공백으로 구분된 단어는 모두 포함되어야 검색됨). why에 지금 후보가 왜 안 맞는지.
- 부처만 아는 값이라 공개 자료에 원래 없다고 판단되면 ok=false, more_queries=[], why에 이유.
- 시설·기관 수가 필요한 요인(설치·배치·지원 대상 시설 수): 원장에 전국 시설 수 공식 통계가 해마다 한 행씩 있습니다(최신 해만 후보로 나옴) —
  '유치원·초등학교·중학교·고등학교·특수학교 학교 수(원아·학생·교원 수)', '고등교육기관(대학) 학교 수', '어린이집 수',
  '요양기관(병원·의원·보건소·약국) 수'(설립 전체·국립·공립), '노인복지시설 시설 수'(경로당·노인복지관·노인요양시설 등).
  검색어 예: '경로당 수', '초등학교 학교 수', '어린이집 수', '요양기관 수 공립'.

{factors}

=== 지금 후보 ===
{rows}
"""
TAX_BASE_QUERIES = {"소득세": ["근로소득 실효세율", "종합소득 실효세율", "근로소득 연말정산 과세표준 1인당 총급여 구간별", "종합소득세 신고 과세표준 1인당 종합소득금액 구간별",
                              "NABO 전망 명목임금상승률", "NABO 전망 경상GDP 증가율",
                              "NABO 전망 명목경제성장률", "NABO 전망 소비자물가상승률"],
                    "법인세": ["법인세 실효세율", "nts_corp_base_H003", "nts_corp_base_H001_T02", "NABO 전망 법인세"], "부가가치세": ["NABO 전망 부가가치세"]}
# nts_corp_base_H003·H001_T02: 법인세 과세표준 구간별 과세표준·신고법인 수(이름은 구간표마다 '과세표준'이 들어가 ID로 찾음)
# NABO 전망 행: 세법 추계서는 기준연도 세수효과를 국회예산정책처 세목·거시 전망 증감률로 늘린다(정답지 인용 전망, answer_rows)


def _tax_base_queries(title: str) -> list[str]:
    """법 이름의 세목 실효세율만 기본으로(소득세법 의안에 법인세·연금 실효세율이 섞이지 않게). 조특법 등 세목이 법 이름에 없으면
    소득세·법인세 둘 다. 세목별 세수(24행)는 기본으로 싣지 않는다 — 후보 40칸에서 조세지출 실적 행이 밀려서, 재검색으로만."""
    hit = [q for k, qs in TAX_BASE_QUERIES.items() if k in title for q in qs]
    return hit or [q for qs in TAX_BASE_QUERIES.values() for q in qs]
TAX_TABLES_HINT = """
※ 세수 요인: 원장에는 국세청 「국세통계연보」 구간표가 해마다 한 행씩 있습니다(발의일 직전 최신 해만 후보로 나옴). 검색어는 행 이름의 낱말로:
- '근로소득 연말정산 <항목> 인원 / 금액 / 1인당 평균 금액 — 총급여 구간별'(항목: 과세대상근로소득(총급여)·비과세 식대·자녀 세액공제·
  교육비·의료비·월세액·기부금·보험료 세액공제·신용카드 등 소득공제·인적공제·과세표준·산출세액·결정세액 등), '근로소득 실효세율(결정세액÷총급여)'
- '근로소득 연말정산 <항목> — 과세표준 구간별', '종합소득세 신고 <항목> — 종합소득금액 구간별 / 과세표준 구간별', '종합소득 실효세율'
- '법인세 신고 <수입금액·소득금액·과세표준·총부담세액> — 과세표준 구간별 / 수입금액 구간별 / 법인규모별', '법인세 실효세율'
- '연금소득 연말정산 <인원·총연금액·소득세 결정세액> — 총연금수령액 구간별', '국세 세수 실적 <세목> 징수액'
- 연도별 '<항목> 합계 추이 — 2014~<해>년 귀속/신고'(구간표 합계의 연도 계열: 공제 인원·공제액 연평균 증가율용, 근로소득은 '(결정세액 있는 자)' 계열도)
- 'NABO 전망 <법인세 증감률·부가가치세수 증감률·명목임금상승률·경상GDP 증가율·명목경제성장률·소비자물가상승률·명목 민간소비 증감률>(<전망 연월>)'
  (앞선 추계서가 인용한 국회예산정책처 전망: 기준연도 세수효과를 늘리는 증가율로 씀)
"""
LUMP_MORE_SCHEMA = _obj({"factors": ARR(_obj({"factor": S, "ok": B, "more_queries": ARR(S), "why": S}))})


def _lump_keep(r: dict) -> bool:
    """금액·비율 행 — 세법 구간표(국세통계연보)는 인원 행도(구간별 인원 × 1인당 금액 × 실효세율로 세수 효과를 잡는다)."""
    return bool(re.search(r"원|KRW|%", r.get("unit") or "")) or (r.get("indicator") or "").startswith(YEARLY_TABLES)


def _lump_keep_any(r: dict) -> bool:
    """AI·교훈이 이름을 대고 다시 찾는 행은 단위를 가리지 않는다 — 곱하는 칸(multipliers)은 1인당 면적(㎡)·안장률·사망률·
    인원처럼 금액이 아닌 값이다(산업안전보건청: '1인당 사무실 면적'을 찾았는데 ㎡ 행이 금액 거름망에 걸려 면적 0으로 남음)."""
    return True


def _lump_line(r: dict) -> str:
    b = _brief(r)
    return (f"- {r['id']} | {b['name']} | {json.dumps(b['value'], ensure_ascii=False)} {b['unit'] or ''} | "
            f"원출처 {b['publisher']} | {r.get('document', '')[:70]} | 공개 {r['published_at']}"
            + (f" | {r['scope']}" if r.get("scope") else ""))


def _lump_ledger(factors: list[dict], ident: dict, cutoff: str, log: Log, taxed: bool = False,
                 hint: str = "", lesson_queries: list[str] | None = None) -> dict[str, dict]:
    """원장 후보: 코드 검색(요인 제목 + 늘 쓰는 계열) → AI가 모자란 요인의 검색어를 바꿔 한 번 더. 웹은 그 다음 설계 단계에서.
    세수 요인이 있으면 국세통계연보 구간표의 실효세율·세목별 세수를 기본으로 싣고, 재검색 AI에게 표 이름 형식을 알려 준다."""
    queries = list(LUMP_BASE_QUERIES)
    # 세수 요인의 기본 행(실효세율·NABO 세목 전망)은 자리를 따로 둔다: 한 목록에서 순위를 매기면 늘 싣는 계열(위원회 단가 등)의
    # 검색어에 더 많이 걸린 행이 40칸을 채워 잘린다(2217206: 법인세 전망 행이 후보에 없어 앞선 추계서 결과를 그대로 옮김)
    rows = {r["id"]: r for q in (_tax_base_queries(ident.get("title") or "") if taxed else [])
            for r in candidates([q], cutoff, ident["bill_no"], 4, keep=_lump_keep)}  # 검색어마다 4칸(서로 밀어내지 않게)
    for f in factors:
        words = [w for w in re.findall(r"[가-힣A-Za-z]{2,}", re.sub(r"\(.*?\)|안\s*제\d+조\S*", " ", f.get("title", "")))
                 if w not in ("설치", "운영", "등", "및", "관한", "신설")]
        queries += [w for w in words if len(w) >= 4] + ([" ".join(words[:2])] if len(words) >= 2 else [])
    for r in candidates(list(dict.fromkeys(queries)), cutoff, ident["bill_no"], 40, keep=_lump_keep):
        rows.setdefault(r["id"], r)
    for q in lesson_queries or []:  # 교훈이 쓰라는 지표(건설공사비지수·안장률 등): 검색어마다 3칸
        for r in candidates([q], cutoff, ident["bill_no"], 3, keep=_lump_keep_any):
            rows.setdefault(r["id"], r)
    shown = "\n".join(f"- {f['clause_id']} {f.get('title', '')}: {f.get('content', '')[:200]}" for f in factors)
    more, info = gpt("lump_more", LUMP_MORE_PROMPT.format(cutoff=cutoff, factors=shown,
                                                          rows="\n".join(map(_lump_line, rows.values())) or "(없음)")
                     + (TAX_TABLES_HINT if taxed else "")
                     # 정답지 교훈이 쓰라는 값(건설공사비지수·안장률 등)을 재검색어로 찾게 한다 — 후보에 없으면 설계가 못 쓴다
                     + (hint and "\n\n아래 교훈이 쓰는 지표·단가가 후보에 없으면 그 이름으로도 검색어를 내세요." + hint), LUMP_MORE_SCHEMA)
    added = 0
    for m in more["factors"]:
        if not m["ok"] and m["more_queries"]:
            # 검색어마다 자리를 따로 준다: 한 목록에서 순위를 매기면 흔한 검색어(소비자물가 전망 등)에 걸린 행이 14칸을 다 채워
            # 정작 이 요인의 행(안장률·건설공사비지수)이 빠진다(국립묘지 안장대상 확대 의안)
            for q in dict.fromkeys(m["more_queries"]):
                for r in candidates([q], cutoff, ident["bill_no"], 5, keep=_lump_keep_any):
                    if r["id"] not in rows:
                        rows[r["id"]] = r
                        added += 1
    log("lump", "running", f"원장 후보 {len(rows)}개(AI 재검색 +{added})", dict(more=more, usage=info.get("usage"),
                                                                    rows=[_brief(r) for r in rows.values()]))
    return rows


def _nearest_block(triaged: dict, ids: set[str], cutoff: str) -> str:
    """요인마다 고른 가장 가까운 선례(판단이 같은 것)의 산식·값 — 금액 설계가 그 구조를 칸으로 펼치게 한다."""
    lines = []
    for f in triaged.get("precedent_basis") or []:
        if f["clause_id"] in ids:
            lines += [f"[{f['clause_id']}] 회답 {p['reply_date']}\n{p['text']}" for p in f["picks"]
                      if p.get("agrees") and p.get("text") and (p.get("reply_date") or "9") <= cutoff]  # 발의일 뒤 회답의 값은 싣지 않는다
    if not lines:
        return ""
    return ("\n\n## 요인별 가장 가까운 선례가 쓴 산식·값\n"
            "아래는 이 요인과 상황이 가장 가깝다고 고른 선례 추계서의 요약입니다. 선례가 산식을 썼으면 그 산식의 구조를 그대로 "
            "항목과 multipliers 칸으로 펼치세요(수당 종류마다 한 항목, 인원·건수·횟수·개월 수는 칸 하나씩). 선례의 값(인원·건수·횟수·단가)은 "
            "원장 후보에 같은 값이 없으면 선례에서 가져오되 source에 '가장 가까운 선례 추계서(회답 연-월-일)', quote에 아래 글의 문장을 그대로, "
            "published_at에 그 회답일, agency_data=true로 적습니다(분석관이 이 의안 기준으로 확인·수정). 이 의안의 조문이 선례와 "
            "다른 부분(대상 범위·인원·단가를 정한 문구)은 의안을 따르고 why에 차이를 적습니다. 선례에도 없는 값은 지어내지 말고 "
            "value=0 칸으로 남깁니다.\n\n" + "\n\n".join(lines))


def _run_lump(pdf: bytes, operative: str, ident: dict, cutoff: str, factors: list[dict], triaged: dict,
              log: Log, bodies: list[dict] | None = None) -> dict | None:
    """총액형 요인: AI가 기준 금액(과거 집행액·재원 전망·보수표·현행 총소요)과 수량·비율·증가율을 근거와 함께 정하고,
    코드가 출처·공개일·인용 숫자를 검증한다. 기준 금액은 원장 → 웹 → 부처 자료 요청 순서로 찾는다.
    검증을 끝내 못 넘으면 None — 그 요인은 미산출로 남는다."""
    from backend.nabo_style import committee_calc
    from backend.nabo_style import method as _method
    effects = {f["clause_id"]: f.get("effect") for f in (triaged.get("triage") or {}).get("factors") or []}
    taxed = (any(b.get("method") == _method.TAX for b in bodies or [])  # 세법 추계서는 감면 실적·증가율·징수 시기 문장을 본다
             or any((f.get("effect") or effects.get(f["clause_id"])) == "수입감소" for f in factors))
    log("lump", "running", f"총액형 요인 {len(factors)}개의 기준 금액을 원장에서 찾는 중", None)
    lessons = precedents.method_lessons_block(operative, cutoff, ident["bill_no"])
    rows = _lump_ledger(factors, ident, cutoff, log, taxed=taxed, hint=lessons,
                        lesson_queries=precedents.lesson_queries(operative, cutoff, ident["bill_no"]))
    log("lump", "running", f"AI가 총액형 요인 {len(factors)}개의 기준 금액·수량·비율을 근거와 함께 정하는 중", None)
    twins = committee_calc._twins_block(committee_calc.twin_premises(triaged["triage"].get("precedents") or [],
                                                                     factors, ident["bill_no"], cutoff,
                                                                     law=ident.get("title", ""), k=3 if not taxed else 2,
                                                                     premise=committee_calc.TAX_PREMISE if taxed
                                                                     else committee_calc.LUMP_PREMISE))
    prompt = lump.prompt(ident["bill_no"], cutoff, factors, operative, twins,
                         ledger="\n".join(map(_lump_line, rows.values())))
    prompt += _nearest_block(triaged, {f["clause_id"] for f in factors}, cutoff) + _law_full(triaged)
    # 정답지에서 배운 산식·숫자 교훈(키워드가 모두 든 의안, 발의일 이전 회답만): 현금 경로뿐 아니라 총액형 설계에도 싣는다
    prompt += lessons
    if any(f.get("cost_type") == "세외수입" for f in factors):  # 수수료·사용료 면제: 건당 금액은 하위법령에 있다(부처 자료 아님)
        prompt += current_law.fee_block(ident.get("title", ""), cutoff)
    if cutoff != ident.get("propose_date"):  # 발의 전에 의뢰해 회답일이 이미 확인된 의안: 발의일 + 1개월 가정을 쓰지 않는다
        prompt += (f"\n\n※ 이 의안은 발의 전 사전 회답일이 {cutoff}로 확인됩니다(실제 발의일 {ident.get('propose_date')}). "
                   f"추계기간 시작연도 규칙의 회답일은 가정하지 말고 {cutoff}를 그대로 씁니다.")
    # 위원회를 과거 결산으로 잡을지 수당으로 쌓을지는 이 단계에서 정해지므로 같은 계열 산식 틀을 여기에도 싣는다
    prompt += _frames(operative, ident, triaged)
    prompt += _method_table(bodies, triaged, "결산·예산 준용, 인건비, 용역·시스템 단가, 부처 자료 등")
    if bodies is not None:
        prompt += ("\n- 계획·조사 용역 단가는 가이드북 절이 정한 방법(가장 비슷한 1건, 소관 부처 최근 n건 평균 등)이 있으면 "
                   "위 '4건·2건 평균' 대신 그 방법을 따릅니다(analogs 1~5건). 주기·첫해 계상도 그 절을 따릅니다.")
    ans, info = gpt("lump_design", prompt, lump.SCHEMA, web=True, pdf=pdf)
    law_ok = operative + " " + current_law.amended_text((triaged.get("triage") or {}).get("current_law"))  # 현행 쪽 문장은 현행 전문에서도
    lump.normalize(ans, factors)
    problems = lump.check(ans, factors, cutoff, rows, law_ok, bodies=bodies)
    if problems:
        log("lump", "running", f"검증 실패 {len(problems)}건 → AI에 되돌려 다시 작성시키는 중", dict(problems=problems))
        ans, info = gpt("lump_design", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n"
                        + "\n".join(problems), lump.SCHEMA, web=True, pdf=pdf)
        lump.normalize(ans, factors)
        problems = lump.check(ans, factors, cutoff, rows, law_ok, bodies=bodies)
        saved = lump.salvage(ans, problems, factors, cutoff, rows, operative, bodies=bodies) if problems else None
        if saved:  # 한 항목의 근거 문제로 나머지 요인까지 버리지 않는다
            ans, dropped = saved
            log("lump", "running", f"검증을 못 넘은 항목 {len(dropped)}개만 미산출로 빼고 나머지를 계산", dict(dropped=dropped, problems=problems))
            problems = []
    if not problems:
        lump.attach_rows(ans, rows)
        lump.apply_studies(ans, rows)
    triaged.setdefault("usage", []).append(info.get("usage"))
    if problems:
        log("lump", "error", "총액형 설계가 검증을 통과하지 못했어요 — 해당 요인은 미산출로 남깁니다", dict(problems=problems))
        return None
    # 기준 금액은 있어도 곱하는 칸(인원·비율 등)이 부처 자료로 비어 있으면 금액이 0이니 '부처 자료 요청'으로 센다
    known = sum(it["amount_won"] > 0 and it.get("quantity", 1) and it.get("ratio", 1)
                and all(m.get("value") for m in it.get("multipliers") or []) for it in ans["items"])
    log("lump", "done", f"항목 {len(ans['items'])}개(기준 금액 확인 {known}개 · 부처 자료 요청 {len(ans['items']) - known}개)"
        + (f" · 제외 {len(ans['not_estimated'])}개" if ans["not_estimated"] else ""), dict(design=ans, usage=info.get("usage")))
    return ans


def _lump_only(ident: dict, cutoff: str, factors: list[dict], ans: dict, triaged: dict, log: Log) -> dict:
    out = lump.compute(ans, factors, ident["bill_no"], cutoff)
    result = lump.empty_result(ident["bill_no"], cutoff, ident.get("title", ""))
    result["clauses"] = [dict(id=f["clause_id"], quote=f.get("quote", "")) for f in factors]
    lump.merge(result, out)
    taken = {it["factor"] for it in ans["items"]}
    missing = [dict(clause_id=f["clause_id"], title=f["title"], agency_data=str(f.get("agency_data")) == "True",
                    why="총액형 설계에서 제외: " + "; ".join(n["reason"] for n in ans["not_estimated"]
                                                    if f["clause_id"] in n["item"])[:300])
               for f in factors if f["clause_id"] not in taken]
    missing += [dict(clause_id=r["who"], title=r["title"] or r["who"], agency_data=r["kind"] == "부처 자료 요청",
                     why=f"{r['item']} 미확인 — {r['why']}") for r in out["requests"]]
    requests = out["requests"] + [dict(item=f"{m['title']} 소요액", who=m["clause_id"], why=m["why"],
                                       kind="부처 자료 요청" if m["agency_data"] else "공개 자료 보강(원장·웹)", sign=1)
                                  for m in missing if m["clause_id"] not in taken]
    total = result["scenarios"]["기본"]["total_won"]
    log("calc", "done", f"총액형 합계 {total / 1e6:,.0f}백만원" + (f" · 미확인 {len(requests)}건" if requests else ""),
        dict(result=result))
    state = dict(triaged, kind="lump", design=ans)
    return dict(status="partial" if missing else "done", spec=dict(bill_no=ident["bill_no"], cutoff=cutoff, design=ans),
                result=result, checks=[], needs_input=[], data_requests=requests, missing_factors=missing,
                state=state, overrides={})


def _run_committee(pdf: bytes, operative: str, ident: dict, cutoff: str, decision: dict, committees: list[dict],
                   triaged: dict, log: Log, lump_ans: dict | None = None) -> dict:
    """위원회·협의체 요인: AI가 기구별 칸을 근거와 함께 채우고, 코드가 검증·계산한다."""
    from backend.nabo_style import committee_calc
    log("clauses", "running", f"AI가 위원회 {len(committees)}개의 기구별 지급인원·회의 횟수·단가를 근거와 함께 정하는 중", None)
    prompt = committee_calc.prompt(ident["bill_no"], cutoff, committees, operative,
                                   triaged["triage"].get("precedents"), ident.get("committee", ""),
                                   law=ident.get("title", ""), guide_text=_book_committee(triaged, ident))
    prompt += _law_full(triaged)
    ans, info = gpt("committee_design", prompt, committee_calc.SCHEMA, pdf=pdf)
    problems, retried = committee_calc.check(ans, committees, operative), False
    if problems:
        log("clauses", "running", f"검증 실패 {len(problems)}건 → AI에 되돌려 다시 작성시키는 중", dict(problems=problems))
        ans, info = gpt("committee_design", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n"
                        + "\n".join(problems), committee_calc.SCHEMA, pdf=pdf)
        problems, retried = committee_calc.check(ans, committees, operative), True
    if problems:
        log("clauses", "error", "위원회 칸 검증을 통과하지 못했어요", dict(problems=problems))
        triaged["unsupported"] = "위원회 칸을 검증하지 못해 계산하지 못했어요: " + "; ".join(problems[:3])
        return dict(status="triaged", state=triaged)
    log("clauses", "done", f"기구 {sum(len(f['bodies']) for f in ans['factors'])}개 · 추계기간 "
        f"{min(min(f['years']) for f in ans['factors'])}~{max(max(f['years']) for f in ans['factors'])}"
        + (" (1회 재작성)" if retried else ""), dict(design=ans, usage=info))
    result = committee_calc.compute(ans, committees, ident["bill_no"], cutoff, ident.get("title", ""))
    lump_out = None
    if lump_ans and lump_ans["items"]:
        lumped = [f for f in decision["factors"] if f["clause_id"] in {it["factor"] for it in lump_ans["items"]}]
        lump_out = lump.compute(lump_ans, lumped, ident["bill_no"], cutoff)
        lump.merge(result, lump_out)
    lumped_ids = {it["factor"] for it in (lump_ans or {}).get("items", []) if it["amount_won"] > 0}
    others = [f for f in decision["factors"] if f["decision"] == "추계" and f not in committees
              and f["clause_id"] not in lumped_ids]
    asked = {r["who"] for r in (lump_out or {}).get("requests", [])}
    result["excluded"] = result.get("excluded", []) + [
        dict(item=f"{f['clause_id']}({f['title']})", reason="기준 금액 부처 자료 대기 — 금액 미포함(일부추계)" if f["clause_id"] in asked
             else f"{f['cost_type']} 계산기 준비 중 — 금액 미포함(일부추계)") for f in others]
    checks = [dict(item="계산기 미지원 요인", ok=False, text="; ".join(e["item"] for e in result["excluded"]))] if others else []
    base, lo, hi = (result["scenarios"][k]["total_won"] for k in ("기본", "하한", "상한"))
    log("calc", "done", f"위원회 5년 합계 {base / 1e6:,.0f}백만원 (범위 {lo / 1e6:,.0f}~{hi / 1e6:,.0f}백만원)", dict(result=result))
    state = dict(triaged, kind="committee", design=ans, raw=operative)
    missing = [dict(clause_id=f["clause_id"], title=f["title"], agency_data=str(f.get("agency_data")) == "True",
                    why="기준 금액 부처 자료 대기 — 금액 미포함" if f["clause_id"] in asked
                    else f"{f['cost_type']} 계산기 준비 중 — 금액 미포함") for f in others]
    requests = [dict(item=f"{m['title']} 소요액", who=m["clause_id"], why=m["why"],
                     kind="부처 자료 요청" if m["agency_data"] else "공개 자료 보강(원장·웹)", sign=1)
                for m in missing if m["clause_id"] not in asked] + (lump_out or {}).get("requests", [])
    if lump_ans:
        state["lump"] = lump_ans
    return dict(status="partial" if missing else "done", spec=dict(bill_no=ident["bill_no"], cutoff=cutoff, design=ans),
                result=result, checks=checks, needs_input=[], data_requests=requests, missing_factors=missing,
                state=state, overrides={})


def _base_year(row: dict) -> int:
    """The latest actual year a projection row stands on: its own past years, else the newest year among the
    same estimate's rows on the same subject (2205638 수급자 추정 ← 2019~2023 실적 = 2023; 2204276 ← 2024)."""
    def years(r):
        v, pub = r.get("value"), int(r["published_at"][:4])
        ys = [int(y) for y in v if y.isdigit() and int(y) <= pub] if isinstance(v, dict) else []
        ys += [int(y) for y in re.findall(r"(20\d\d)", (r.get("as_of") or "") + (r.get("name") or "")) if int(y) <= pub]
        return ys
    own = years(row)
    if own or not row.get("source_bill"):
        return max(own or [0])
    core = re.sub(r"추정|전망|\(.*?\)|\s", "", row.get("name") or "")
    g0 = {core[i:i + 2] for i in range(len(core) - 1)}
    sib = []
    for r in ledger.all_rows():
        if r.get("source_bill") == row["source_bill"] and r["id"] != row["id"] and r.get("unit") == row.get("unit"):
            n = re.sub(r"\(.*?\)|\s", "", r.get("name") or "")
            if g0 and len(g0 & {n[i:i + 2] for i in range(len(n) - 1)}) / len(g0) >= 0.5:
                sib += years(r)
    return max(sib or [0])


def _older_people(picks: dict, design: dict, found: dict) -> str:
    """A projection picked although another candidate projects the same people from a newer actual year
    (2207832: 2023 실적 기반 2205638 대신 2024 실적 기반 2204276 — NABO는 최신 실적에서 다시 추정)."""
    pick_by = {p["name"]: p for p in picks["groups"]}
    out = []
    for g in design["groups"]:
        rid = pick_by.get(g["name"], {}).get("ledger_id")
        row = _row(rid) if rid else None
        if not row or not isinstance(row.get("value"), dict):
            continue
        mine = _base_year(row)
        def grams(n):
            n = re.sub(r"추정|전망|실적|\(.*?\)|[^가-힣A-Za-z]", "", n or "")
            return {n[i:i + 2] for i in range(len(n) - 1)}
        g0 = grams(row.get("name"))
        newer = [(r["id"], b) for r in found.get(g["name"], {}).get("people") or []
                 if r["id"] != rid and isinstance(r.get("value"), dict) and g0
                 and len(g0 & grams(r.get("name"))) / len(g0) >= 0.5
                 and (b := _base_year(_row(r["id"]) or r)) > mine]
        if mine and newer:
            out.append(f"{g['name']}: 고른 {rid}는 {mine}년 실적 기반인데 후보 {', '.join(f'{i}({b}년 실적)' for i, b in newer[:3])}가 더 최근 "
                       "실적 기반입니다 — 최신 실적 기반 행을 고르거나, 그 행이 다른 집단이면 why에 이유를 쓰세요.")
    return "\n".join(out)


def _skipped_amounts(picks: dict, design: dict, found: dict) -> str:
    """Groups whose amount the model left blank although the ledger offered amount rows: the web is for
    amounts the ledger lacks, so it must either take a row or say why each one does not fit (once)."""
    pick_by = {p["name"]: p for p in picks["groups"]}
    out = []
    for g in design["groups"]:
        p = pick_by.get(g["name"], {})
        rows = found.get(g["name"], {}).get("amount") or []
        if g.get("amount_kind") in LEDGER_FIRST and rows and not p.get("amount_ledger_id") \
                and not re.search(r"후보.{0,40}(맞지|다른|아님|없)", p.get("amount_pick_why") or ""):
            out.append(f"{g['name']}: 지급액 후보 {len(rows)}개({', '.join(r['id'] for r in rows[:5])}…)가 있는데 비워 둠 — "
                       "원장 단가가 우선입니다. 이 급여와 성격이 같은 사업(특히 소득 차등이 없는 보편 사업)의 단가가 있으면 "
                       "amount_ledger_id로 고르고, 정말 맞는 행이 없으면 amount_pick_why에 '후보 …는 …라서 맞지 않음'을 쓰세요.")
    return "\n".join(out)



def _latest_year(row: dict) -> int | None:
    """The single year a one-value actual row stands for: reference_year, else '2024년'/'(2024)' in as_of or name."""
    if row.get("reference_year"):
        return int(row["reference_year"])
    years = re.findall(r"(20\d\d)", f"{row.get('as_of') or ''} {row.get('name') or ''}")
    return int(years[-1]) if len(set(years)) == 1 else None


def _phase_on_gap(design: dict, groups: list, years: list, checks: list) -> None:
    """A phased raise toward a formula amount, net of the subtracted current amount, when the AI wrote the phase as
    fractions of the target (목표 비율 × 1/3·2/3·3/3): the target-year gap (목표 − 현행) × 1/3, 2/3, 3/3
    (2206065: 112·225·337천원 = 337천원 × k/3). 비율을 그 해 기준금액에 직접 곱하는 단계(2211360: 30%·35%·40%)는
    그대로 둔다 — 국회예산정책처 같은 제도 2건이 1:1로 갈려 가장 비슷한 선례를 AI가 고른다."""
    by_name = {g["name"]: g for g in groups}
    for d in design["groups"]:
        new = by_name.get(d["name"])
        if not (new and d["sign"] > 0 and d["amount_kind"] == "조문 산식" and len(d["amount_phase"]) > 1
                and isinstance(new["amount"].get("min"), dict)):
            continue
        rid = new.get("recipients", {}).get("ledger_id")
        cur = next((by_name[x["name"]] for x in design["groups"] if x["sign"] < 0 and x["name"] in by_name
                    and rid and by_name[x["name"]].get("recipients", {}).get("ledger_id") == rid), None)
        if not cur or not isinstance(cur["amount"].get("min"), (dict, int, float)):
            continue
        steps = sorted((x["year"], x["ratio"]) for x in d["amount_phase"])
        r0 = steps[0][1] - (steps[-1][1] - steps[0][1]) / (len(steps) - 1)
        # 0.133333·0.266667·0.4 → r0 = −5e-7(반올림): 목표의 1/3·2/3·3/3로 적은 단계다. r0가 0이 아니면(30%·35%·40%) 직접 비율
        r0 = 0.0 if abs(r0) < 1e-3 else r0
        low, last = d["amount_ratio"], steps[-1][0]
        if r0 != 0.0 or str(last) not in new["amount"]["min"]:
            continue
        frac = {str(y): (r - r0) / (low - r0) for y, r in steps}
        c = lambda k, y: cur["amount"][k].get(str(y), 0) if isinstance(cur["amount"][k], dict) else cur["amount"][k]
        for k in ("min", "max"):
            gap = new["amount"][k][str(last)] - c(k, last)
            new["amount"][k] = {y: (round(c(k, y) + frac[y] * gap) if y in frac else v) for y, v in new["amount"][k].items()}
        shown = ", ".join(f"{y}년 {f:.0%}" for y, f in frac.items())
        new["amount"]["card"] = dict(new["amount"]["card"], why=new["amount"]["card"]["why"]
                                     + f" · 단계 인상: {last}년 목표 차액(목표 − 현행)의 {shown}를 현행 금액에 더함(국회예산정책처 1/1건, 약한 근거)")
        checks.append(dict(item=f"{d['name']} 단계 인상", ok=True, text=f"{last}년 목표 차액 기준 {shown}"))


def _age_span(text: str) -> tuple[int, float] | None:
    """[low, high) ages a phrase covers: '1세 미만' → (0, 1), '1세 이상 2세 미만' → (1, 2), '0세' → (0, 1)."""
    lo, hi = 0, float("inf")
    bounds = re.findall(r"(\d+)세\s*(이상|미만|이하|초과)", text)
    for n, kind in bounds:
        n = int(n)
        if kind == "이상": lo = max(lo, n)
        elif kind == "초과": lo = max(lo, n + 1)
        elif kind == "미만": hi = min(hi, n)
        else: hi = min(hi, n + 1)
    if bounds:
        return lo, hi
    if m := re.search(r"(\d+)\s*[~∼-]\s*(\d+)세", text):
        return int(m.group(1)), int(m.group(2)) + 1
    if m := re.search(r"(\d+)세", text):
        return int(m.group(1)), int(m.group(1)) + 1
    return None


def _ages_within(row_text: str, target: str) -> bool:
    """The row counts only ages inside the target's range (0세 인구 for '1세 미만 아동', 2206822)."""
    row, want = _age_span(row_text), _age_span(target)
    return bool(row and want and want[0] <= row[0] and row[1] <= want[1])


def _latest_actual(lid: str, hist: dict, row: dict, allowed: set, cutoff: str, bill_no: str) -> tuple:
    """(year, value) when a later one-value actual can extend a yearly series, else (None, reason)."""
    lrow = _row(lid)
    if lid not in allowed or not lrow:
        return None, "후보에 없는 id"
    if lrow["published_at"] > cutoff or lrow.get("source_bill") == bill_no:
        return None, "발의일 이후 공개이거나 이 의안 자신의 값"
    if not isinstance(lrow["value"], (int, float)) or _usable_people(lrow):
        return None, "한 값짜리 인원 행이 아님"
    if UNIT_SCALE.get(lrow["unit"], 1) != UNIT_SCALE.get(row["unit"], 1):
        return None, "시계열과 단위가 다름"
    year = _latest_year(lrow)
    last = max(int(k) for k in hist if k.isdigit())
    if not year or year <= last or year > int(cutoff[:4]):
        return None, f"기준연도({year})가 시계열 끝({last})보다 뒤가 아님"
    return year, lrow["value"]

def build_spec(design: dict, picks: dict, found: dict, split_cands: list, ident: dict, cutoff: str, raw: str,
               overrides: dict, web_hits: dict | None = None, web_amounts: dict | None = None,
               web_missing: dict | None = None, payers: dict | None = None) -> tuple[dict, list, list]:
    web_hits, web_amounts, web_missing = web_hits or {}, web_amounts or {}, web_missing or {}
    checks, needs, groups = [], [], []
    pick_by = {p["name"]: p for p in picks["groups"]}
    allowed = {k: {r["id"] for r in v["people"]} for k, v in found.items()}
    allowed_rate = {k: {r["id"] for r in v["rate"]} for k, v in found.items()}
    years = sorted(set(design["payment_years"]))
    for g in design["groups"]:
        p = pick_by.get(g["name"], {})
        mine = found.get(g["name"], {})
        shared = {r["id"]: r for v in [mine] + list(found.values()) for r in v.get("amount", [])}  # own first
        quotes = " ".join(c["quote"] for c in design["clauses"] if c["id"] == g["amount_clause_id"])
        lag = 1 if re.search(r"전년도", re.sub(r"\s+", "", quotes)) and g["amount_kind"] in ("원장 금액", "조문 산식", "연동 상승분") else 0
        amount, bad = _amount(g, p, dict(mine, amount=list(shared.values())), design, ident, cutoff,
                              sorted({y - lag for y in years} | set(years)),
                              web_amounts.get(g["name"]), web_missing.get(f"{g['name']}|단가"))
        if ua := overrides.get(f"{g['name']}|{AMOUNT_KEY}"):
            # 분석관이 넣은 1회 지급액(기준연도 값): 연동·인상 규칙은 설계 그대로 적용해 지급 연도로 옮긴다
            y0 = int(ua.get("year") or cutoff[:4])
            vals, note = _user_growth(float(ua["value"]), y0, years, ua.get("growth") or "", g, cutoff, ident["bill_no"])
            per = {str(y): round(x) for y, x in vals.items()}
            amount, bad = dict(clause=g["amount_clause_id"], times=(g.get("pay_months") or 0) or max(1, g["times_per_year"]),
                               min=per, max=per,
                               card=dict(grade="사용자 입력", source=f"사용자 입력: {ua.get('source') or '출처 미기재'}", quote=None,
                                         why=f"{y0}년 기준 1회 지급액 {float(ua['value']):,.0f}원을 분석관이 입력 · {note}")), ""
        if lag and not bad:
            for k in ("min", "max"):
                if isinstance(amount.get(k), dict):
                    amount[k] = {str(y): amount[k].get(str(y - 1), amount[k].get(str(y))) for y in years}
            amount["card"] = dict(amount["card"], why=amount["card"]["why"] + " · 조문이 '전년도' 금액을 하한으로 정해 1년 전 금액 적용")
        if (mid := p.get("months_ledger_id")) and not bad and (mrow := _row(mid)) and isinstance(mrow["value"], (int, float)) \
                and mrow["published_at"] <= cutoff and mrow.get("source_bill") != ident["bill_no"] \
                and re.search(r"개월|횟수", (mrow.get("name") or "") + (mrow.get("unit") or "")) \
                and (0 < mrow["value"] <= amount.get("times", 12) or "회/년" in (mrow.get("unit") or "")):
            checks.append(dict(item=f"{g['name']} 지급 개월", ok=True,
                               text=f"연 지급 횟수 {mrow['value']:g}회({mid})" if "회/년" in (mrow.get("unit") or "") else
                               f"최대 {amount.get('times')}개월 대신 실적 평균 {mrow['value']}개월({mid})"))
            amount["times"] = mrow["value"]
        elif mid and not bad and (mrow := _row(mid)) and isinstance(mrow["value"], dict) and mrow.get("unit") == "회" \
                and mrow["published_at"] <= cutoff and mrow.get("source_bill") != ident["bill_no"] \
                and mid in {r["id"] for r in mine.get("amount", []) + mine.get("rate", []) + mine.get("people", [])} \
                and sum(k.isdigit() for k in mrow["value"]) >= 3:
            # 1인당 연 진료(이용) 횟수 실적 → 최근 5개년 연평균 증감률로 연장해 단가와 곱함(유족 위탁병원 수진횟수 △7.9%)
            hist = {int(k): x for k, x in mrow["value"].items() if k.isdigit()}
            ext, note = support_amounts.extend(hist, years, True)
            amount["times"] = ext
            if amount.get("card"):
                amount["card"] = dict(amount["card"], why=amount["card"]["why"] + f" · 1인당 연 이용 횟수 {mrow['name']} {note}")
            checks.append(dict(item=f"{g['name']} 이용 횟수", ok=True, text=f"{mid} {min(hist)}~{max(hist)}년 → {note}"))
        if bad:
            checks.append(dict(item=f"{g['name']} 지급액", ok=False, text=bad))
            needs.append(dict(name=g["name"], who=g["who"], reason=f"지급액 근거 없음 — {bad}", sign=g["sign"],
                              key=f"{g['name']}|{AMOUNT_KEY}", label="1회 지급액(원)", year=int(cutoff[:4]),
                              queries=g.get("amount_queries") or g["search_queries"]))
        elif amount.get("card"):
            checks.append(dict(item=f"{g['name']} 지급액", ok=True, text=amount["card"]["source"]))
        out = dict(name=g["name"], amount=amount)
        if parts := g.get("bill_share_parts"):
            share = sum(x["sign"] * x["ratio"] for x in parts)
            if 0 < share <= 1:
                by_id = {c["id"]: c for c in design["clauses"]}
                out["bill_share"] = dict(value=share, why=" − ".join(
                    f"{x['clause_id']} {x['ratio']:.0%}" for x in parts) + f" = {share:.1%} (법률이 정한 비율)",
                    quote=" / ".join(by_id[x["clause_id"]]["quote"] for x in parts if x["clause_id"] in by_id))
                checks.append(dict(item=f"{g['name']} 법정 비율", ok=True, text=out["bill_share"]["why"]))
        if (scale := {x["role"]: x for x in g.get("coverage_scale_parts") or []}).keys() == {"new", "old"} \
                and scale["old"]["ratio"] > 0:
            new, old = scale["new"], scale["old"]
            by_id = {c["id"]: c for c in design["clauses"]}
            out["coverage_scale"] = dict(
                value=new["ratio"] / old["ratio"],
                why=f"대상 비율 {old['ratio']:.0%} → {new['ratio']:.0%}: 현행 범위 실적 비율 × {new['ratio']:.0%}/{old['ratio']:.0%}"
                    " (대상이 넓어져도 유형별 수급자 비중 유지 가정)",
                quote=" / ".join(by_id[x["clause_id"]]["quote"] for x in (new, old) if x["clause_id"] in by_id))
            checks.append(dict(item=f"{g['name']} 대상 확대 보정", ok=True, text=out["coverage_scale"]["why"]))
        if (mult := g.get("people_multiplier") or {}).get("value", 0) > 1 and (mult.get("quote") or mult.get("unverified")):
            out["people_multiplier"] = dict(value=mult["value"], quote=mult.get("quote") or None,
                                            grade="법령 확인" if mult.get("quote") else "가정(법령 조문 미확인)",
                                            source=f"「{mult['law']}」 {mult['article']}" + (f" — {mult['unverified']}" if mult.get("unverified") else ""),
                                            why=mult.get("why") or "법정 시험 배수")
            checks.append(dict(item=f"{g['name']} 인원 배수", ok=bool(mult.get("quote")),
                               text=f"× {mult['value']:g} — {out['people_multiplier']['source']}"))
        if g["only_years"]:
            out["years"] = g["only_years"]
        user = overrides.get(g["name"])
        rid, reason = p.get("ledger_id", ""), ""
        row = _row(rid) if rid else None
        extras = [] if user else _extra_parts(g, p, rid, allowed.get(g["name"], set()), ident, cutoff, years, checks)
        if extras:
            out["name"] = f"{g['name']} · {clean_label(row) if row else rid}"
        if user:
            flow = bool(user.get("accumulate"))  # 넣은 값이 해마다 새로 생기는 인원이면 지급 연도마다 쌓는다(사망·탈락 미반영)
            out["recipients"] = dict(value={str(y): user["value"] * g["sign"] * (i + 1) for i, y in enumerate(sorted(years))}
                                     if flow else user["value"] * g["sign"], grade="user",
                                     source=f"사용자 입력: {user.get('source') or '출처 미기재'}",
                                     why=f"원장에 근거가 없어 사용자가 입력 · {g['who']}"
                                         + (f" · 매년 {user['value']:g}명씩 새로 생겨 누적(사망·탈락 미반영)" if flow else ""))
            checks.append(dict(item=g["name"], ok=True, text="사용자가 입력한 값 사용"))
        elif (tid := p.get("total_ledger_id") or "") and not rid:
            # 인원 × 단가가 아니라 한 해 총액으로 정해지는 그룹(끝나는 기존 사업의 연간 예산을 통째로 차감) — 총액 행을 그대로 더하거나 뺀다
            trow = _row(tid)
            tv = trow["value"] if trow else None
            shown = {r["id"] for v in found.values() for k in ("amount", "people") for r in v.get(k, [])}
            tbad = ("후보에 없는 id" if not trow or tid not in shown else
                    "발의일 이후 공개이거나 이 의안 자신의 값" if trow["published_at"] > cutoff or trow.get("source_bill") == ident["bill_no"] else
                    "단위가 원이 아님" if not re.search(r"원", trow.get("unit") or "") else
                    "값이 한 금액이나 연도별 금액이 아님" if not (isinstance(tv, (int, float)) or (
                        isinstance(tv, dict) and tv and all(k.isdigit() and isinstance(x, (int, float)) for k, x in tv.items()))) else
                    f"연도별 값에 {[y for y in years if str(y) not in tv]} 없음" if isinstance(tv, dict) and any(str(y) not in tv for y in years) else "")
            if tbad:
                reason = f"총액 행 {tid} → {tbad}, 거부"
            else:
                k = support_amounts.won_scale(trow.get("unit"))
                per = {str(y): tv[str(y)] * k for y in years} if isinstance(tv, dict) else tv * k
                src = ledger.provenance(trow, cutoff)
                out["amount"] = dict(min=per, max=per, clause="", times=1, label=f"연간 총액({g['name']})",
                                     card=dict(grade=trow["grade"], source=src, quote=trow.get("quote"),
                                               why=f"인원 × 단가가 아니라 연간 총액을 그대로 {'뺌' if g['sign'] < 0 else '더함'} · AI 선택 이유: {p.get('why', '')}"))
                out["recipients"] = dict(value=g["sign"], grade="official", lump=True, source=src,
                                         why=f"{g['who']} · 연간 총액 행({tid})을 그대로 반영")
                needs[:] = [n for n in needs if n["name"] != g["name"]]
                checks.append(dict(item=g["name"], ok=True, text=f"{tid} 연간 총액을 그대로 {'차감' if g['sign'] < 0 else '반영'} · 공개 {trow['published_at']} ≤ 발의일 {cutoff}"))
        elif rid and rid not in allowed.get(g["name"], set()):
            reason = f"AI가 후보에 없는 id를 냄({rid}) → 거부"
        elif row and row["published_at"] > cutoff:
            reason = f"발의일 이후 공개({row['published_at']}) → 거부"
        elif row and row.get("source_bill") == ident["bill_no"]:
            reason = "이 의안 자신의 추계서 값 → 거부"
        elif row and (bad := _usable_people(row)):
            reason = f"{bad} → 거부"
        elif row:
            out["recipients"] = dict(ledger_id=rid, sign=g["sign"],
                                     why=f"{g['why']} · AI 선택 이유: {p['why']}"
                                         + (f" · 한계: {p['caveat']}" if p.get("caveat") else ""))
            _people_keys(g, p, row, out, allowed.get(g["name"], set()), cutoff, ident["bill_no"], checks)
            avg = p.get("people_average_years") or 0
            if avg >= 2 and isinstance(row["value"], dict):
                if sum(k.isdigit() and isinstance(v, (int, float)) for k, v in row["value"].items()) >= avg:
                    out["recipients"]["average"] = avg
                    out["recipients"]["why"] += f" · 최근 {avg}개년 평균 사용: {p.get('people_trend_why') or '추세 없음'}"
                else:
                    checks.append(dict(item=f"{g['name']} 평균", ok=False, text=f"{rid}에 {avg}개 연도 값이 없어 평균 안 함"))
            if p.get("people_trend") and "average" not in out["recipients"]:
                hist = row["value"] if isinstance(row["value"], dict) else {}
                if sum(k.isdigit() and isinstance(v, (int, float)) for k, v in hist.items()) >= 3:
                    out["recipients"]["trend"] = p.get("people_trend_why") or "과거 실적 추세 연장"
                    if (lid := p.get("people_latest_id") or "") and (latest := _latest_actual(lid, hist, row, allowed.get(g["name"], set()), cutoff, ident["bill_no"]))[0]:
                        out["recipients"]["latest"] = dict(ledger_id=lid, year=latest[0])
                        checks.append(dict(item=f"{g['name']} 최근 실적", ok=True, text=f"{lid} · {latest[0]}년 {latest[1]:,} → 실적 시계열 끝에 붙여 연장"))
                    elif lid:
                        checks.append(dict(item=f"{g['name']} 최근 실적", ok=False, text=f"{lid} → {latest[1]}, 붙이지 않음"))
                else:
                    checks.append(dict(item=f"{g['name']} 추세", ok=False, text=f"{rid}는 3개 연도 이상 실적이 아니라 추세 연장 안 함"))
            if (fid := p.get("people_first_id") or "") and isinstance(row["value"], (int, float)):
                # 2206065: 수급자 2019 190,329 → 2023 132,479 (연평균 △8.7%) carried to the payment years
                frow, y1 = _row(fid), _latest_year(row)
                y0 = _latest_year(frow) if frow else None
                bad = ("후보에 없는 id" if fid not in allowed.get(g["name"], set()) or not frow else
                       "발의일 이후 공개이거나 이 의안 자신의 값" if frow["published_at"] > cutoff or frow.get("source_bill") == ident["bill_no"] else
                       _usable_people(frow) or ("한 값짜리 행이 아님" if not isinstance(frow["value"], (int, float)) else "") or
                       ("단위가 다름" if UNIT_SCALE.get(frow["unit"], 1) != UNIT_SCALE.get(row["unit"], 1) else "") or
                       (f"기준연도({y0}→{y1})를 알 수 없거나 순서가 맞지 않음" if not (y0 and y1 and y0 < y1) else "") or
                       ("두 값의 차이가 너무 커 같은 집단으로 보기 어려움" if not 0.2 <= row["value"] / frow["value"] <= 5 else ""))
                if bad:
                    checks.append(dict(item=f"{g['name']} 증감률", ok=False, text=f"{fid} → {bad}, 연장 안 함"))
                else:
                    rate = (row["value"] / frow["value"]) ** (1 / (y1 - y0)) - 1
                    out["recipients"]["pair"] = dict(ledger_id=fid, year0=y0, year1=y1, rate=rate,
                                                     why=p.get("people_trend_why") or "실적 두 시점의 연평균 증감률로 연장")
                    checks.append(dict(item=f"{g['name']} 증감률", ok=True,
                                       text=f"{fid} {y0}년 {frow['value']:,} → {rid} {y1}년 {row['value']:,} · 연평균 {rate:+.1%}"))
            if (lag := p.get("people_lag_years") or 0) > 0 and not {"trend", "average", "pair"} & set(out["recipients"]):
                from backend.nabo_style.support_payment import cohort_series
                series = cohort_series(row, cutoff, ident["bill_no"])
                need = sorted({y - lag for y in years})
                if isinstance(row["value"], (int, float)) and series and need[0] >= min(series):
                    out["recipients"]["lag"] = lag
                    checks.append(dict(item=f"{g['name']} 연차 코호트", ok=True,
                                       text=f"{row['indicator']} {min(series)}~{max(series)}년 선발 · 지급연도 Y ← (Y−{lag})년 선발"
                                            + (f", {max(series)}년 이후는 {series[max(series)]:,} 유지" if need[-1] > max(series) else "")))
                else:
                    checks.append(dict(item=f"{g['name']} 연차 코호트", ok=False,
                                       text=f"{rid}: {need[0]}년 선발 인원이 원장에 없음(있는 해 {sorted(series)}) → 코호트 안 씀"))
            if isinstance(row["value"], dict) and not {"trend", "average", "keys"} & set(out["recipients"]):
                gap = [y for y in years if str(y) not in row["value"]]
                have = sorted(int(k) for k, x in row["value"].items() if k.isdigit() and isinstance(x, (int, float)))
                if gap and len(have) >= 2 and all(have[0] < y < have[-1] for y in gap):
                    # 원장에 첫 해·끝 해만 적립된 전망값(2026·2030): 사이 연도는 앞뒤 값 사이를 직선으로 잇는다 — 범위 밖 연도는 채우지 않음
                    out["recipients"]["fill"] = True
                    checks.append(dict(item=f"{g['name']} 사이 연도", ok=True,
                                       text=f"{rid}에 {gap}년 값이 없어 {have}년 값 사이를 직선으로 이어 채움 — 출처 표의 해당 연도 값 확인 필요"))
                elif gap:
                    reason = f"연도별 값에 {gap} 없음 → 해당 연도 0이 되므로 거부"
                    out.pop("recipients")
            if "recipients" in out and (alt := p.get("alt_ledger_id") or "") and alt != rid:
                arow = _row(alt)
                bad = ("후보에 없는 id" if alt not in allowed.get(g["name"], set()) or not arow else
                       f"발의일 이후 공개({arow['published_at']})" if arow["published_at"] > cutoff else
                       "이 의안 자신의 추계서 값" if arow.get("source_bill") == ident["bill_no"] else
                       _usable_people(arow) or
                       ("연도별 값이 기본 행과 같은 모양이 아님" if isinstance(arow["value"], dict) != isinstance(row["value"], dict)
                        or (isinstance(arow["value"], dict) and any(str(y) not in arow["value"] for y in years)) else "") or
                       ("" if (p.get("alt_why") or "").strip() else "두 가정의 차이(alt_why)가 없음"))
                checks.append(dict(item=f"{g['name']} 시나리오2", ok=not bad,
                                   text=f"{alt} → {bad}, 시나리오 안 만듦" if bad else
                                   f"{alt} · 공개 {arow['published_at']} ≤ 발의일 {cutoff} · {p['alt_why'][:80]}"))
                if not bad and not {"trend", "average"} & set(out["recipients"]):
                    out["recipients"]["alt"] = dict(ledger_id=alt, why=p["alt_why"])
            if "recipients" in out:
                checks.append(dict(item=g["name"], ok=True,
                                   text=f"{rid} · 공개 {row['published_at']} ≤ 발의일 {cutoff} · 단위 {row['unit']}"
                                        + (f" (×{UNIT_SCALE[row['unit']]:,} 환산)" if row["unit"] in UNIT_SCALE else "")))
        else:
            reason = p.get("why") or "후보 없음"
        if "recipients" not in out and (labels := [x for x in p.get("people_regions") or [] if x.strip()]):
            pop = regions.population(labels, cutoff)
            if pop["value"] and not pop["problems"]:
                shown = ", ".join(f"{name} {n:,}" for _, name, n in pop["parts"])
                out["recipients"] = dict(
                    value=pop["value"] * g["sign"], grade="official",
                    source=f"{pop['source']} {pop['month'][:4]}년 {int(pop['month'][4:])}월말 (공표 {pop['published']}) {pop['url']}",
                    why=f"{g['who']} · 법령이 정한 지역 {len(pop['parts'])}곳 합산: {shown} · 추계기간 동안 유지")
                checks.append(dict(item=g["name"], ok=True,
                                   text=f"시군구 {len(pop['parts'])}곳 주민등록인구 합 {pop['value']:,}명 ({pop['month']}, 공표 {pop['published']} ≤ {cutoff})"))
            else:
                checks.append(dict(item=f"{g['name']} 지역 합산", ok=False, text=" · ".join(pop["problems"])))
        if "recipients" not in out and (h := web_hits.get(g["name"])):
            value = h["value"] * (1 if "parts" in h else UNIT_SCALE.get(h["unit"], 1)) * g["sign"]
            trend = ""
            if h.get("series"):
                ext, trend = support_amounts.extend(h["series"], years, True)
                value = {y: round(v) * g["sign"] for y, v in ext.items()}
            out["recipients"] = dict(
                **({"hist": {str(y): v for y, v in h["series"].items()}, "sign": g["sign"]}
                   if h.get("series") and len(h["series"]) >= 3 else {}),
                value=value, grade=("web_unverified" if not h["verified"] else
                                    "web" if _official_url(h["url"]) else "web_press"),
                source=f"{h['publisher']} 「{h['document']}」 (기준 {h['as_of']}, 공개 {h['published_at']}) {h['url']}",
                why=f"원장에 없어 AI 웹 검색 · {h['why']}" + (f" · 실적 {trend}" if trend else "")
                    + (f" · 한계: {h['caveat']}" if h.get("caveat") else ""),
                quote=h["quote"], url=h["url"], note=h["verify_note"])
            checks.append(dict(item=g["name"], ok=h["verified"],
                               text=f"웹 {h['url']} · {h['verify_note']}" + ("" if h["verified"] else " → 가정으로 표시")))
        if "recipients" not in out and (missing := web_missing.get(f"{g['name']}|인원")):
            reason = f"공개 자료 없음 — 부처 자료 필요: {missing}"
        if "recipients" not in out:
            checks.append(dict(item=g["name"], ok=False, text=reason))
            needs.append(dict(name=g["name"], who=g["who"], reason=reason, sign=g["sign"],
                              queries=g["search_queries"]))
            out["recipients"] = dict(value=0, grade="missing", source=f"근거 없음 — {reason}",
                                     why=f"{g['who']} · 값을 입력하면 다시 계산합니다")
        rate_ids = [x for x in dict.fromkeys([p.get("rate_ledger_id", "")] + (p.get("extra_rate_ledger_ids") or [])) if x]
        based = bool(user and user.get("apply_rates"))  # 분석관이 넣은 값이 비율을 곱하기 전 모집단(주민 수 등)
        if g["needs_rate"] and rate_ids and (based or "user" not in (out["recipients"].get("grade") or "")) and not out["recipients"].get("lump"):
            kept = []
            for rate_id in rate_ids:
                rrow = _row(rate_id)
                times = bool(rrow) and _is_multiplier(rrow) and rate_id in allowed.get(g["name"], set())  # 인원 후보에 실린 배수 행
                ok = ((rate_id in allowed_rate.get(g["name"], set()) or times) and rrow and rrow["published_at"] <= cutoff
                      and rrow.get("source_bill") != ident["bill_no"] and (_is_ratio(rrow) or times))
                if ok:
                    kept.append(rate_id)
                checks.append(dict(item=f"{g['name']} 비율", ok=bool(ok),
                                   text=f"{rate_id} 배수 {rrow['value']:g}{rrow['unit']}을 그대로 곱함" if ok and times else
                                   f"{rate_id} 사용" if ok else f"{rate_id} 부적합(후보 밖·비율 아님·공개일) → 미적용"))
            if kept and g.get("succession"):
                # 승계 배우자 누계: 수급자 감소분(사망자) × 유배우자율, 전년 누계 × (1 − 배우자 사망률) + 신규
                death = [x for x in kept if "사망" in (_row(x) or {}).get("name", "")]
                married = [x for x in kept if x not in death]
                if death and married and (out["recipients"].get("trend") or out["recipients"].get("hist")):
                    out["recipients"]["succession"] = dict(spouse_rate=married[0], spouse_death=death[0])
                    rest = [x for x in kept if x not in (married[0], death[0])]
                    if rest:  # 누계 인원 가운데 요건(소득·연령·해당 집단)에 맞는 비율 — 누계 뒤에 차례로 곱한다
                        out["rate"] = dict(ledger_id=rest[0], extra=rest[1:], why=p.get("rate_why", ""),
                                           trend_years=p.get("rate_trend_years") or 0)
                    kept = [married[0], death[0]]
                    checks.append(dict(item=f"{g['name']} 승계 누계", ok=True,
                                       text=f"수급자 감소분 × {kept[0]}, 누계 × (1 − {kept[1]})"))
                else:
                    reason = ("승계 그룹은 수급자 연도별 실적(추세 연장)과 유배우자율·배우자 사망률 두 비율 행이 필요"
                              f"(고른 비율 {kept}, 추세 {'있음' if out['recipients'].get('trend') else '없음'})")
                    checks.append(dict(item=g["name"], ok=False, text=reason))
                    needs.append(dict(name=g["name"], who=g["who"], reason=reason, sign=g["sign"], queries=g["rate_queries"]))
                    out["recipients"] = dict(value=0, grade="missing", source=f"근거 없음 — {reason}",
                                             why=f"{g['who']} · 값을 입력하면 다시 계산합니다")
            elif kept:
                out["rate"] = dict(ledger_id=kept[0], extra=kept[1:], why=p.get("rate_why", ""),
                                   trend_years=p.get("rate_trend_years") or 0)
        # 근거 고르기 AI가 첫 비율(rate_ledger_id)을 비우고 뒤에 곱할 비율(집행계수 등)만 골랐으면 첫 비율이 없는 것이다 —
        # 뒤 비율만 곱하면 모집단 전체가 대상이 된다(2215965: 출국 아동 비중 없이 0~7세 전체 × 집행계수 → 11.5조)
        primary_missing = bool(g["needs_rate"] and out.get("rate") and not p.get("rate_ledger_id")
                               and not out["recipients"].get("succession"))
        # a group that needs a share of its population (다자녀 가구 비율, 연령 비율) but got none must not count the
        # whole population (2208749: 0~17세 전체 × 10만원 → 35.5조 vs 24.0조); a missing 집행률 only rounds down a little
        if (g["needs_rate"] and (not out.get("rate") or primary_missing) and not out["recipients"].get("succession")
                and out["recipients"].get("grade") not in ("missing", "user") and not out["recipients"].get("lump")
                and "user" not in (out["recipients"].get("grade") or "")):
            share = [q for q in g["rate_queries"] if not re.search(r"집행|지급률|수령률|수급률|이용률|신청률|탈락|이탈|정착률|유지율", q)]
            # 2211080: the picked row (배우자 생계지원금 대상자 수) already holds the 저소득 share
            # 인원 행이 이미 집단 그 자체인지는 근거 선택 AI가 판단한다(rate_in_people) — 옛 답은 설명 문구로 본다
            if share and (p.get("rate_in_people")
                          or re.search(r"이미.{0,40}(반영|곱|포함|적용|한정)|다시\s*곱하지", p.get("rate_why", ""))):
                checks.append(dict(item=f"{g['name']} 비율", ok=True,
                                   text=f"인원 행에 비율이 이미 반영됨(AI 설명: {p['rate_why'][:60]}) — 출처 행 확인"))
            elif share or primary_missing:
                reason = (f"곱해야 할 첫 비율({' / '.join(share) or '집단 비율'})을 근거 고르기에서 찾지 못함 — "
                          f"뒤 비율({out['rate']['ledger_id']})만 곱하면 전체 인원이 대상이 되어 과대 · 비율 필요" if primary_missing else
                          f"비율({' / '.join(share)})이 필요한 그룹인데 비율 행이 없음 → 전체 인원을 그대로 쓰면 과대 · 비율 필요")
                out.pop("rate", None)
                checks.append(dict(item=g["name"], ok=False, text=reason))
                needs.append(dict(name=g["name"], who=g["who"], reason=reason, sign=g["sign"], queries=g["rate_queries"]))
                out["recipients"] = dict(value=0, grade="missing", source=f"근거 없음 — {reason}",
                                         why=f"{g['who']} · 비율을 입력하면 다시 계산합니다")
            else:
                checks.append(dict(item=f"{g['name']} 비율", ok=False, text="집행률 행이 없어 100%로 계산 — 실제보다 약간 클 수 있음"))
        # '65세 이상 특수임무공로자' counted from a row of all ages overstates by the age share (2212348: 2,757 vs 371)
        age = re.search(r"(\d+)세\s*(이상|미만|이하|초과)", g["who"] + " " + g["name"])
        if age and (rid := out["recipients"].get("ledger_id")) and not out.get("rate") and not out.get("bill_share"):
            row = _row(rid) or {}
            seen = re.sub(r"\s+", "", f"{row.get('name', '')} {row.get('locator', '')} {row.get('quote') or ''}")
            # a program's recipient count already carries its own age rule (기초연금 수급자 = 65세 이상)
            if (f"{age.group(1)}세" not in seen and not _ages_within(seen, g["who"] + " " + g["name"])
                    and not re.search(r"수급자|수급권자|지급대상자|지급인원|노인|어르신", seen)):
                reason = (f"대상은 {age.group(0)}인데 고른 인원 행({rid})에 연령 구분이 없음 → 연령 비율 없이 쓰면 과대 · "
                          "연령별 인원(부처 자료) 또는 연령 비율 필요")
                checks.append(dict(item=g["name"], ok=False, text=reason))
                needs.append(dict(name=g["name"], who=g["who"], reason=reason, sign=g["sign"], queries=g["search_queries"]))
                out["recipients"] = dict(value=0, grade="missing", source=f"근거 없음 — {reason}",
                                         why=f"{g['who']} · 값을 입력하면 다시 계산합니다")
        groups.append(out)
        if "ledger_id" in out["recipients"]:
            for x in extras:
                groups.append(dict(out, name=x["name"], recipients=x["recipients"]))

    split = {}
    sp = design["split"]
    if sp["in_bill"]:
        split = dict(national=sp["national_ratio"], clause=sp["clause_id"])
    elif sp.get("own_payer") and sp.get("own_payer_clause_id") in {c["id"] for c in design["clauses"]}:
        split = dict(national=1.0 if sp["own_payer"] == "국가" else 0.0, clause=sp["own_payer_clause_id"],
                     why=f"지급 기관이 자기 예산으로 지급({sp['own_payer']} 100%) · {sp['why']}")
        checks.append(dict(item="분담비율", ok=True, text=f"지급 주체 {sp['own_payer']} — 원문 {sp['own_payer_clause_id']}"))
    elif sp.get("national_program_quote"):
        split = dict(national=1.0, law_quote=sp["national_program_quote"], why=sp["why"])
        checks.append(dict(item="분담비율", ok=True, text=f"국가 직접 지급 — {sp['national_program_quote'][:80]}"))
    elif (rule := guides.rule_applies("local_allowance_subsidy", raw)) and not picks["split"]["ledger_id"]:
        # the cost is the gap the state pays on top of local allowances: national by construction
        split = dict(national=1.0, assumed=True, why=rule["conditions"][0]["then"]["how"][:120],
                     source=f"국회예산정책처 관행: 지자체 수당 차액을 국가가 100% 보조({guides.support(rule['conditions'][0], ident['bill_no'])})")
        checks.append(dict(item="분담비율", ok=True, text="지자체 수당 국가 보조 조문 → 차액 국가 100% 가정(가이드 규칙)"))
    elif sp.get("national_program_article") and sp.get("national_program_unverified"):
        split = dict(national=1.0, assumed=True, source=f"현행 「{current_law.target_law(ident.get('title') or design['bill_title'])}」 {sp['national_program_article']} — 국가 직접 지급(조문 미확인)",
                     why=f"AI가 읽은 국가 직접 지급 급여 · {sp['national_program_unverified']}로 조문 확인 못 함 · {sp['why']}")
        checks.append(dict(item="분담비율", ok=False,
                           text=f"국가 직접 지급으로 국가 100% 가정 — {sp['national_program_unverified']}, 조문 원문 확인 필요"))
    elif not picks["split"]["ledger_id"] and sp.get("new_without_rule"):
        split = dict(national=0.5, assumed=True, why="조문에 분담 비율이 없는 신설 급여 — NABO 관행대로 국비·지방비 50:50 가정")
        checks.append(dict(item="분담비율", ok=True, text="신설 급여·분담 규정 없음 → 50:50 가정(NABO 기본소득 추계 5/5건)"))
    elif (sid := picks["split"]["ledger_id"]):
        srow = _row(sid)
        ratio = picks["split"]["national_ratio"]
        nums = (list(srow["value"].values()) if isinstance(srow["value"], dict) else [srow["value"]]) if srow else []
        pcts = " ".join(f"{v}%" for v in nums if isinstance(v, (int, float))) if srow and srow["unit"] == "%" else ""
        text = f"{json.dumps(srow['value'], ensure_ascii=False)} {pcts} {srow.get('quote') or ''} {srow['name']}" if srow else ""
        if srow and sid in {r["id"] for r in split_cands} and 0 < ratio <= 1 and _ratio_in(text, ratio):
            split = dict(ledger_id=sid, national=ratio, why=picks["split"]["why"])
            checks.append(dict(item="분담비율", ok=True, text=f"{sid} 국고 {ratio:.0%} (값이 근거 행에 있음)"))
            names = {g["name"] for g in groups}
            for b in picks["split"].get("by_group") or []:  # 사업마다 보조율이 다름(2206822: 부모급여 68.34%)
                brow = _row(b["ledger_id"]) if b.get("ledger_id") else None
                btext = (f"{json.dumps(brow['value'], ensure_ascii=False)} {brow.get('quote') or ''} {brow['name']}"
                         + (" " + " ".join(f"{v}%" for v in (brow["value"].values() if isinstance(brow["value"], dict) else [brow["value"]])
                                           if isinstance(v, (int, float))) if brow.get("unit") == "%" else "")) if brow else ""
                if (brow and b["group"] in names and b["ledger_id"] in {r["id"] for r in split_cands}
                        and 0 < b["national_ratio"] <= 1 and _ratio_in(btext, b["national_ratio"])):
                    split.setdefault("by_group", {})[b["group"]] = dict(ledger_id=b["ledger_id"], national=b["national_ratio"], why=b["why"])
                    checks.append(dict(item="분담비율", ok=True, text=f"{b['group']}: {b['ledger_id']} 국고 {b['national_ratio']:.2%}"))
                else:
                    checks.append(dict(item="분담비율", ok=False, text=f"{b['group']}: {b.get('ledger_id')} 비율 {b.get('national_ratio')} 확인 안 됨 → 주 사업 비율 사용"))
        else:
            checks.append(dict(item="분담비율", ok=False,
                               text=f"{sid} 비율 {ratio}이 근거 행에서 확인되지 않음 → 기본 선례(재난지원금 분담) 사용"))
    elif payers and payers <= {"국가"} or payers and payers <= {"지방"}:
        # 조문·원장에 분담 근거가 없으면 방법 결정표가 정한 부담 주체를 따른다(국가 급여를 지자체 분담 선례로 나누지 않음)
        who = next(iter(payers))
        split = dict(national=1.0 if who == "국가" else 0.0, assumed=True,
                     why=f"방법 결정표의 부담 주체가 {who} · {picks['split'].get('why') or sp.get('why') or ''}")
        checks.append(dict(item="분담비율", ok=True, text=f"분담 근거 행 없음 → 방법 결정표의 부담 주체({who} 100%)"))
    else:
        checks.append(dict(item="분담비율", ok=False,
                           text="분담 근거 행을 고르지 않음 → 기본 선례(재난지원금 분담) 사용 · 총액은 같고 국비·지방비 나눔만 가정"))
    for n in needs:  # 인원 입력 칸: AI가 고른 비율이 있으면 '입력값이 모집단이면 이 비율을 곱함'을 고를 수 있게 보여 준다
        pk, gd = pick_by.get(n["name"], {}), next((x for x in design["groups"] if x["name"] == n["name"]), {})
        ids = [x for x in dict.fromkeys([pk.get("rate_ledger_id", "")] + (pk.get("extra_rate_ledger_ids") or [])) if x]
        if not n.get("key") and gd.get("needs_rate") and ids:
            n["rates"] = [f"{r['name']} {r['value']}{r.get('unit') or ''}" for r in map(_row, ids)
                          if r and isinstance(r["value"], (int, float))]
    _phase_on_gap(design, groups, years, checks)
    spec = dict(bill_no=ident["bill_no"] or "upload", cutoff=cutoff, bill_title=design["bill_title"], bill_text=raw,
                clauses=[dict(id=c["id"], quote=c["quote"], page=c.get("page")) for c in design["clauses"]],
                groups=groups, payment_years=years, split=split,
                excluded=[dict(item=e["item"], reason=e["reason"]) for e in design["not_estimated"]])
    return spec, checks, needs


def _amount(g: dict, p: dict, found: dict, design: dict, ident: dict, cutoff: str,
            years: list[int], web: dict | None = None, missing: str | None = None) -> tuple[dict, str]:
    """Per-person amount for each payment year with its evidence card, or the reason it has none."""
    months = g.get("pay_months") or 0  # "N개월분" paid once: the monthly amount times N, once a year
    times = months or max(1, g["times_per_year"])
    base = dict(clause=g["amount_clause_id"], times=times, **({"months": months} if months else {}))
    none = dict(base, min=0, max=0, card=dict(grade="근거 없음", source="지급액 근거 없음", quote=None,
                                         why="지급액 근거를 찾지 못함 — 값을 확인하면 다시 계산합니다"))
    kind = g.get("amount_kind", "조문 금액")  # runs saved before amount kinds existed
    if kind == "조문 금액" and not g.get("first_year_months") and not g["amount_indexed"]:
        return dict(base, min=g["amount_min_won"], max=g["amount_max_won"]), ""
    quote = next((c["quote"] for c in design["clauses"] if c["id"] == g["amount_clause_id"]), "")
    top = None
    if kind == "조문 금액":  # per-year values: tied to prices, or cut in a mid-year first year
        by_year, top, note = {str(y): g["amount_min_won"] for y in years}, {str(y): g["amount_max_won"] for y in years}, ""
        if g["amount_indexed"]:  # the bill ties the amount to prices: NABO grows it by its own CPI forecast
            by_year, note = support_amounts.grow_by_cpi(g["amount_min_won"], years, cutoff, ident["bill_no"])
            top, _ = support_amounts.grow_by_cpi(g["amount_max_won"], years, cutoff, ident["bill_no"])
            by_year, top = {y: round(v) for y, v in by_year.items()}, {y: round(v) for y, v in top.items()}
        card = dict(grade="법안 명시" + (" · 물가 전망은 가정" if note else ""), source=f"원문 {g['amount_clause_id']}",
                    quote=quote, why="법안에 금액 명시" + (f" · {note}" if note else ""))
    elif kind in LEDGER_FIRST and not p.get("amount_ledger_id") and (web or kind != "원장 금액"):
        if not web:
            return none, f"공개 자료 없음 — 부처 자료 필요: {missing}" if missing else "웹에서 단가를 찾지 못함"
        series: dict[str, dict[int, float]] = {}
        for x, v in zip(web["parts"], web["values"]):
            year = x.get("year") or int((re.findall(r"20\d\d", x["as_of"]) or [cutoff[:4]])[0])
            series.setdefault(x["label"], {})[year] = v
        if kind == "연동 상승분":  # the yearly rise of the linked price, not cumulative: price(y) - price(y-1)
            span = sorted({y - 1 for y in years} | set(years))
            extended = {label: support_amounts.extend(h, span, True) for label, h in series.items()}
            rise = {label: {str(y): e[str(y)] - e[str(y - 1)] for y in years} for label, (e, _) in extended.items()}
            by_year = {str(y): round(min(r[str(y)] for r in rise.values())) for y in years}
            top = {str(y): round(max(r[str(y)] for r in rise.values())) for y in years}
        else:
            extended = {label: _grow(h, years, g, cutoff, ident["bill_no"]) for label, h in series.items()}
            longest = max(series.values(), key=len)
            if g["amount_indexed"] and not g.get("amount_cpi_linked") and len(longest) >= 3:
                # one 별표 raises every grade together: a grade with 1~2 years takes the longest grade's rate
                # instead of staying flat beside a growing one (2205810: 하한 2,249천원 고정, 상한만 인상)
                rate, why = support_amounts.growth(longest)
                for label, h in series.items():
                    if len(h) < 3 and rate is not None:
                        last = max(h)
                        extended[label] = ({str(y): h.get(y, h[last] * (1 + rate) ** (y - last)) for y in years},
                                           f"{label}은 연도별 값이 {len(h)}개라 같은 표의 다른 구분 인상률({why})을 적용")
            by_year = {str(y): round(min(e[str(y)] for e, _ in extended.values())) for y in years}
            top = {str(y): round(max(e[str(y)] for e, _ in extended.values())) for y in years}
        shown = " / ".join(f"{label} " + ", ".join(f"{y}년 {v:,.0f}원" for y, v in sorted(h.items()))
                           for label, h in series.items())
        note = " · ".join(dict.fromkeys(n for _, n in extended.values()))
        card = dict(grade=("웹 공식자료" if web["verified"] and _official_url(web["url"]) else
                           "웹 자료" if web["verified"] else "가정(웹 원문 미확인)"),
                    source=f"{web['publisher']} 「{web['document']}」 (기준 {web['as_of']}, 공개 {web['published_at']}) {web['url']}",
                    quote=web["quote"],
                    why=(f"연동 단가의 해마다 오른 금액(그해 − 전년, 누적 아님): " + ", ".join(f"{y}년 {v:,}원" for y, v in by_year.items())
                         + " · " if kind == "연동 상승분" else "") + f"{shown} · {web['why']} · {note}"
                        + (f" · 한계: {web['caveat']}" if web.get("caveat") else ""))
    elif kind == "조문 산식":
        series = support_amounts.base_series(g["amount_base"], cutoff)
        if not series:
            return none, f"{g['amount_base']} 공표값이 {cutoff} 이전에 없음"
        values, note = _grow(series, years, g, cutoff, ident["bill_no"])
        phase = {str(x["year"]): x["ratio"] for x in g["amount_phase"]}
        ratio = {str(y): phase.get(str(y), g["amount_ratio"]) for y in years}
        by_year = {y: round(values[y] * ratio[y]) for y in values}
        assumed = [] if _ratio_in(quote, g["amount_ratio"]) else sorted(g["amount_scenarios"] or [])
        if assumed and not phase:  # 2207832: '최저생계비' → 기준중위소득 32%(생계급여) ~ 60%(회생 생계비)
            by_year = {y: round(values[y] * assumed[0]) for y in values}
            top = {y: round(values[y] * assumed[-1]) for y in values}
        elif assumed and len(assumed) > 1:  # 2206065: the same phase-in (차액 1/3·2/3·3/3) toward each scenario
            steps = [r for _, r in sorted(phase.items())]
            low = g["amount_ratio"]
            start = steps[0] - (steps[-1] - steps[0]) / (len(steps) - 1) if len(steps) > 1 else None
            if start is not None and low > start:
                top = {y: round(values[y] * (start + (assumed[-1] - start) * (ratio[y] - start) / (low - start)))
                       for y in values}
            else:
                top = {y: round(values[y] * (ratio[y] * assumed[-1] / low if low else assumed[-1])) for y in values}
        shown = ", ".join(f"{y} {v:,}" for y, v in sorted(series.items())[-5:])
        quotes = " ".join(c["quote"] for c in design["clauses"])
        written = phase and all(_ratio_in(quotes, r) for r in phase.values())  # 부칙이 연도별 비율을 적어 둔 경우
        card = dict(grade="가정(비율 미명시)" if assumed else "법안 명시" + (" · 단계 비율은 가정" if phase and not written else ""),
                    source=f"원문 {g['amount_clause_id']} · {g['amount_base']} 공표값(원장, {shown}원)",
                    quote=quote,
                    why=(f"{g['amount_base']} × 가정 비율 {', '.join(f'{x:.0%}' for x in assumed)} — {g['amount_why']}" if assumed else
                         f"{g['amount_base']} × {g['amount_ratio']:.0%}")
                        + (f" ({'부칙 단계' if written else '단계 가정'}: {', '.join(f'{y}년 {r:.0%}' for y, r in sorted(phase.items()))} — {g['amount_why']})" if phase else "")
                        + f" · {note}")
    elif kind == "법령 금액":
        try:
            law = support_amounts.law_amount(g["amount_law"], g["amount_article"], cutoff, g["amount_min_won"],
                                             years, g["amount_indexed"])
        except Exception as exc:  # noqa: BLE001
            return none, f"「{g['amount_law']}」 {g['amount_article']} 금액을 확인하지 못함({type(exc).__name__})"
        if g.get("amount_cpi_linked"):  # 2206822: the bill ties the decree amount (부모급여 100만원) to prices
            values, note = support_amounts.grow_last_by_cpi({int(cutoff[:4]): g["amount_min_won"]}, years, cutoff,
                                                            ident["bill_no"])
            law = dict(law, by_year=values, note=note)
        by_year = {y: round(v) for y, v in law["by_year"].items()}
        card = dict(grade="법령 확인", source=law["source"], quote=law["quote"],
                    why=f"{law['note']}" + (f" · 연도별 조문 금액 {law['history']}" if g["amount_indexed"]
                                            and not g.get("amount_cpi_linked") else ""))
    else:
        rid = p.get("amount_ledger_id", "")
        row = _row(rid) if rid else None
        # an amount row shown among another list's candidates (people) is still a shown candidate
        shown = {r["id"] for k in ("amount", "people") for r in found.get(k, [])}
        if row and rid not in shown:  # the same number cited by another estimate (shown once after de-duplication)
            same = {json.dumps([r["value"], r.get("unit")], sort_keys=True, ensure_ascii=False) for r in found.get("amount", [])}
            if json.dumps([row["value"], row.get("unit")], sort_keys=True, ensure_ascii=False) in same:
                shown.add(rid)
                found = dict(found, amount=found.get("amount", []) + [row])
        if not row or rid not in shown or (rid not in {r["id"] for r in found.get("amount", [])}
                                           and not re.search(r"원|KRW", row.get("unit") or "")):
            return none, (f"AI가 후보에 없는 id를 냄({rid})" if rid else
                          f"원장에 지급액 행이 없음 · 공개 자료 없음 — 부처 자료 필요: {missing}" if missing else
                          "원장에 지급액 행이 없음")
        if row["published_at"] > cutoff or row.get("source_bill") == ident["bill_no"]:
            return none, f"{rid}는 발의일 이후 공개이거나 이 의안 자신의 값"
        if row.get("unit") in ("회", "회/년"):
            return none, f"{rid}는 이용 횟수 행(단위 회)이라 지급액이 아님 — months_ledger_id에 넣고 단가 행을 따로 고름"
        v, k = row["value"], support_amounts.won_scale(row.get("unit"))
        year0 = int(row.get("reference_year") or cutoff[:4])
        if isinstance(v, dict) and all(y.isdigit() for y in v):
            series = {int(y): x * k for y, x in v.items()}
        elif isinstance(v, (int, float)):  # one row per year: gather the same indicator's earlier years
            series = {y: x * k for y, x in support_amounts.indicator_series(row, cutoff, ident["bill_no"]).items()}
        elif isinstance(v, dict) and v and all(isinstance(x, (int, float)) for x in v.values()):
            if p.get("amount_key") in v:  # 그룹마다 구분이 다르면(10년 미만·10년 이상) AI가 고른 구분의 금액만
                v = {p["amount_key"]: v[p["amount_key"]]}
            # amounts by category (거주기간별 등): the lowest and highest become 하한·상한
            series = {year0: min(v.values()) * k}
            if len(v) > 1:
                high, _ = support_amounts.extend({year0: max(v.values()) * k}, years, g["amount_indexed"])
                top = {y: round(x) for y, x in high.items()}
        else:
            return none, f"{rid} 값이 연도별 금액이 아님({str(v)[:40]})"
        history = ""
        if (g["sign"] < 0 and not g.get("amount_indexed") and kind == "원장 금액" and len(series) >= 3
                and any(_grows(x) for x in design["groups"] if x["sign"] > 0)
                and series[max(series)] > series[min(series)]):
            # 해마다 올려 온 현행 단가를 빼는 그룹: 개정 금액이 오르면 현행도 자기 인상률로 연장(국회예산정책처 43/56건,
            # 참전명예수당 2019~2024 7.0%) — 동결하면 차액이 해마다 과대
            g = dict(g, amount_indexed=True)
            history = f"현행 단가가 {min(series)}~{max(series)}년 해마다 올라 개정 금액처럼 최근 인상률로 연장(동결하지 않음)"
        if g.get("amount_indexed") and len(series) < 3:  # 1~2 years cannot give a rate (2211098: 2024·2025 rows only)
            series, history = _amount_history(series, found.get("amount", []), cutoff, ident["bill_no"]) or (series, "")
        if kind == "연동 상승분":  # same yearly rise as the web branch, from the ledger series
            span = sorted({y - 1 for y in years} | set(years))
            ext, note = support_amounts.extend(series, span, True)
            values = {str(y): ext[str(y)] - ext[str(y - 1)] for y in years}
            note = "연동 단가의 해마다 오른 금액(그해 − 전년, 누적 아님) · " + note
        else:
            values, note = _grow(series, years, g, cutoff, ident["bill_no"])
        by_year = {y: round(x) for y, x in values.items()}
        if top:
            note += f" · 구분별 금액 {', '.join(f'{c} {x * k:,.0f}원' for c, x in v.items())} → 하한·상한"
        if history:
            note += f" · {history}"
        card = dict(grade=row["grade"], source=ledger.provenance(row, cutoff), quote=row.get("quote"),
                    why=f"{p.get('amount_pick_why', '')} · {note}")
        if times > 1 and not months and re.search(r"[·/]연\b|[·/]년\b|\(연\)|^연간?$", row.get("unit") or ""):
            # a yearly amount (원/인·연) times 12 counts a year twelve times (2207573: 연 608만원 × 12)
            times = 1
            base["times"] = 1
            card["why"] += f" · 고른 행이 연액({row['unit']})이라 연 지급 횟수 {g['times_per_year']}회 대신 1회로 계산"
        if (span := _period_days(row)) and times > 1 and not months:
            # a cap for several days paid per day counts those days twice (2204061: 5일 상한 401,910원 × 10일)
            lo_div = {y: round(x / span) for y, x in by_year.items()}
            by_year, top = lo_div, {y: round(x / span) for y, x in top.items()} if top else None
            card["why"] += f" · 고른 행이 {span}일분 금액({row.get('unit')})이라 {span}으로 나눠 1일 단가로 계산"
    lo, hi = by_year, top or by_year
    if (first := g.get("first_year_months") or 0) and times == 12:
        y0 = str(min(int(y) for y in lo))
        lo, hi = {**lo, y0: round(lo[y0] * first / 12)}, {**hi, y0: round(hi[y0] * first / 12)}
        card["why"] += f" · {y0}년은 시행일 이후 {first}개월분만 지급"
    if g.get("amount_analog") and g["amount_scenarios"] and kind != "조문 산식":  # 산식의 시나리오는 위에서 비율로 씀
        s = g["amount_scenarios"]
        lo = {y: round(v * min(s)) for y, v in lo.items()}
        hi = {y: round(v * max(s)) for y, v in hi.items()}
        card.update(grade=f"가정(유사 제도 {g['amount_analog']} 준용)",
                    why=f"{card['why']} · 준용 비율 {', '.join(f'{x:.0%}' for x in s)} — {g['amount_why']}")
    return dict(base, min=lo, max=hi, card=card), ""


def _amount_history(series: dict[int, float], candidates: list[dict], cutoff: str, bill_no: str):
    """A one-year amount the model picked (참전명예수당 2025년 45만원) plus the yearly record of the same amount
    among the candidates (2019~2025 실적) → the record, so an indexed amount grows at its own past rate
    instead of staying flat (2212348·2211098: NABO 연평균 7.1% 인상 반영)."""
    y0 = max(series)
    x0 = series[y0]
    best = None
    for c in candidates:
        r = _row(c["id"]) if c.get("id") else None
        v = (r or {}).get("value")
        if r and isinstance(v, (int, float)) and r.get("reference_year"):  # one row per year (고시 단가)
            v = {str(y): x for y, x in support_amounts.indicator_series(r, cutoff, bill_no).items()}
        if (not isinstance(v, dict) or not all(y.isdigit() for y in v) or str(y0) not in v
                or r["published_at"] > cutoff or r.get("source_bill") == bill_no):
            continue
        k = support_amounts.won_scale(r.get("unit"))
        past = {int(y): x * k for y, x in v.items() if int(y) <= y0 and isinstance(x, (int, float))}
        if len(past) >= max(3, len(series) + 1) and abs(past[y0] - x0) <= 0.005 * x0 and (not best or len(past) > len(best[0])):
            best = (past, r)
    if not best:
        return None
    past, r = best
    return past, f"같은 금액의 연도별 실적 {r['id']}({min(past)}~{max(past)}년)으로 인상률 산출"


def _entered(design: dict, overrides: dict, cutoff: str, needs: list[dict]) -> list[dict]:
    """분석관이 이미 넣은 값 — 화면에서 다시 고칠 수 있게 입력 칸 목록에 남긴다(needs와 같은 모양, done=True)."""
    who = {g["name"]: g["who"] for g in design["groups"]}
    open_keys = {n.get("key") or n["name"] for n in needs}
    out = []
    for key, v in overrides.items():
        name, _, kind = key.partition("|")
        if name not in who or key in open_keys or kind not in ("", AMOUNT_KEY):
            continue
        out.append(dict(name=name, who=who[name], reason="분석관이 넣은 값 — 고치면 다시 계산합니다", sign=1, done=True, current=v,
                        **(dict(key=key, label="1회 지급액(원)", year=int(cutoff[:4])) if kind else {})))
    return out


def _user_growth(value: float, y0: int, years: list[int], mode: str, g: dict, cutoff: str, bill_no: str) -> tuple[dict[str, float], str]:
    """분석관이 넣은 기준연도 금액을 지급 연도로 옮긴다. mode: ""(설계대로) · "임금"(국회예산정책처 명목임금 전망) · "물가" · "고정"."""
    if mode == "고정":
        return {str(y): value for y in years}, "분석관 지정: 금액 고정"
    if mode == "물가":
        return support_amounts.grow_last_by_cpi({y0: value}, years, cutoff, bill_no)
    if mode == "임금":
        rows = [r for r in ledger.all_rows() if "명목임금" in (r.get("name") or "") and isinstance(r["value"], dict)
                and r.get("unit") == "%" and r["published_at"] <= cutoff and r.get("source_bill") != bill_no
                and sum(k.isdigit() for k in r["value"]) >= 3]
        if not rows:
            return {str(y): value for y in years}, "발의일 이전 명목임금 전망이 원장에 없어 금액 고정 — 상승률 확인 필요"
        row = max(rows, key=lambda r: (r["published_at"], len(r["value"])))
        rates = {int(k): x / 100 for k, x in row["value"].items() if k.isdigit()}
        out, v = {}, value
        for y in range(y0 + 1, max(years) + 1):
            v *= 1 + rates.get(y, rates[min(rates)] if y < min(rates) else rates[max(rates)])
            if y in years:
                out[str(y)] = v
        out.update({str(y): value for y in years if y <= y0})
        return out, (f"{y0}년 값에서 국회예산정책처 명목임금상승률 전망({row['id']}, 공개 {row['published_at']}; "
                     + ", ".join(f"{y} {r:.1%}" for y, r in sorted(rates.items()) if y0 < y <= max(years)) + ")으로 매년 인상")
    return _grow({y0: value}, years, g, cutoff, bill_no)


def _grow(series: dict[int, float], years: list[int], g: dict, cutoff: str, bill_no: str) -> tuple[dict[str, float], str]:
    """Payment-year values of an announced amount: CPI forecast when the law ties it to prices, else recent growth."""
    if g.get("amount_cpi_linked"):
        return support_amounts.grow_last_by_cpi(series, years, cutoff, bill_no)
    ahead = sum(y > int(cutoff[:4]) for y in series) >= 3  # a projection row (2026~2029) is already a trend
    return support_amounts.extend(series, years, g["amount_indexed"] or ahead)


def clean_label(row: dict) -> str:
    from backend.nabo_style.display import clean_name
    return clean_name(row["name"])


def _people_keys(g: dict, p: dict, row: dict, out: dict, allowed: set, cutoff: str, bill_no: str, checks: list) -> None:
    """A one-year table by kind (보훈급여금 종류별 참전유공자 수: 참전명예수당·보상금·고엽제수당…): sum the kinds the
    bill newly covers, then carry that year to the payment years at the yearly change of the same population's
    recipient series (국회예산정책처: 2023년말 종류별 인원 × 참전명예수당 수급자 연평균 △8.7%)."""
    v = row["value"]
    keys = [k for k in dict.fromkeys(p.get("people_keys") or []) if k]
    if not keys or not isinstance(v, dict) or any(k.isdigit() for k in v):
        return
    bad = [k for k in keys if not isinstance(v.get(k), (int, float))]
    total = [k for k in keys if re.search(r"합계|전체|계$", k)]
    if bad or total:
        checks.append(dict(item=f"{g['name']} 항목 합산", ok=False,
                           text=f"{row['id']}에 없는 항목 {bad}" if bad else f"합계 항목 {total}을 다른 항목과 함께 고름 → 안 씀"))
        return
    out["recipients"]["keys"] = keys
    checks.append(dict(item=f"{g['name']} 항목 합산", ok=True,
                       text=" + ".join(f"{k} {v[k]:,}" for k in keys) + f" = {sum(v[k] for k in keys):,}"))
    fid = p.get("people_trend_from_id") or ""
    if not fid:
        return
    frow = _row(fid)
    m = re.search(r"(20\d\d)", str(row.get("reference_year") or "") + " " + (row.get("as_of") or "") + " " + row.get("name", ""))
    hist = {k: x for k, x in (frow or {}).get("value", {}).items() if k.isdigit()} if frow and isinstance(frow["value"], dict) else {}
    bad = ("후보에 없는 id" if fid not in allowed or not frow else
           "발의일 이후 공개이거나 이 의안 자신의 값" if frow["published_at"] > cutoff or frow.get("source_bill") == bill_no else
           "연도별 실적이 3개 연도 미만" if len(hist) < 3 else
           "인원 표의 기준연도를 알 수 없음" if not m else "")
    if bad:
        checks.append(dict(item=f"{g['name']} 증감률", ok=False, text=f"{fid} → {bad}, 기준연도 값 유지"))
        return
    out["recipients"]["trend_from"] = dict(ledger_id=fid, year=int(m.group(1)))
    checks.append(dict(item=f"{g['name']} 증감률", ok=True,
                       text=f"{m.group(1)}년 인원을 {fid}({min(hist)}~{max(hist)}년) 연평균 증감률로 연장"))


def _extra_parts(g: dict, p: dict, rid: str, allowed: set, ident: dict, cutoff: str, years: list,
                 checks: list) -> list[dict]:
    """Rows added to the main pick for a group that is the sum of disjoint statistics (A 또는 B).

    Each extra row gets the same checks as the main one; the model must say why the
    populations cannot overlap, otherwise the extras are dropped rather than double counted.
    """
    ids = [x for x in dict.fromkeys(p.get("extra_ledger_ids") or []) if x and x != rid]
    if not ids or not rid:
        return []
    why = (p.get("overlap_why") or "").strip()
    if not why:
        checks.append(dict(item=f"{g['name']} 합산", ok=False,
                           text=f"{', '.join(ids)} — 겹치지 않는 이유가 없어 더하지 않음(중복 위험)"))
        return []
    avg = p.get("people_average_years") or 0  # extras follow the main row's N-year average
    parts, seen = [], {(_row(rid) or {}).get("indicator") or rid.rsplit(":", 1)[0]}
    for x in ids:
        row = _row(x)
        ind = (row or {}).get("indicator") or x.rsplit(":", 1)[0]
        bad = ("후보에 없는 id" if x not in allowed or not row else
               f"발의일 이후 공개({row['published_at']})" if row["published_at"] > cutoff else
               "이 의안 자신의 추계서 값" if row.get("source_bill") == ident["bill_no"] else
               "같은 통계의 다른 시점(중복)" if ind in seen else
               _usable_people(row) or
               (f"연도별 값에 {[y for y in years if str(y) not in row['value']]} 없음"
                if isinstance(row["value"], dict) and any(str(y) not in row["value"] for y in years)
                and not (avg >= 2 and sum(k.isdigit() for k in row["value"]) >= avg) else ""))
        checks.append(dict(item=f"{g['name']} 합산", ok=not bad,
                           text=(f"{x} 더함 · 공개 {row['published_at']} ≤ 발의일 {cutoff} · 겹침 없음: {why}"
                                 if not bad else f"{x} → {bad}, 더하지 않음")))
        if bad:
            continue
        seen.add(ind)
        parts.append(dict(name=f"{g['name']} · {clean_label(row)}",
                          recipients=dict(ledger_id=x, sign=g["sign"],
                                          why=f"{g['why']} · 같은 조문 집단의 일부로 합산 · 겹치지 않는 이유: {why}",
                                          **({"average": avg} if avg >= 2 and isinstance(row["value"], dict) else {}))))
    return parts


def answer_for(bill_no: str) -> dict | None:
    """NABO's own estimate for the reveal (never fed to the pipeline)."""
    if ANSWERS.exists():
        keyed = json.loads(ANSWERS.read_text(encoding="utf-8"))
        if bill_no in keyed:
            return keyed[bill_no]
    path = EXTRACTED / f"{bill_no}.json"
    if path.exists():
        d = json.loads(path.read_text(encoding="utf-8"))
        r = d.get("result") or {}
        if r.get("total_million"):
            by_year = {k: v * 1e6 for k, v in (r.get("by_year_million") or {}).items()}
            return dict(total=r["total_million"] * 1e6, by_year=by_year, formula=d.get("formula"),
                        quote=r.get("quote"), split=(d.get("payer_split") or {}).get("basis"))
    return None


def main() -> None:
    target = sys.argv[1]
    path = Path(target) if target.endswith(".pdf") else BILLS / target / "bill_text.pdf"
    out = run(path.read_bytes(), filename=path.name,
              log=lambda step, status, text, _d: print(f"[{step}:{status}] {text}", flush=True))
    for name, s in (out.get("result") or {}).get("scenarios", {}).items():
        print(f"{name}: {s['total_won'] / 1e8:,.0f}억원")
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
