"""사실 확인: 판정·추계 방법을 정하기 전에, 가이드북 규칙의 조건이 이 의안에서 성립하는지 찾아 근거표로 만든다.

가이드북 규칙은 '준용할 유사 사례가 있으면 추계', '같은 기능의 기구가 이미 운영 중이면 미대상'처럼 의안 밖의 사실에
달려 있다. 그 사실을 찾는 단계가 없으면 AI는 못 찾은 채로 3호나 임의 가정으로 넘어간다(b41: 시·도 조례 준용,
유사 위원회 실적 통째 준용, 전신 위원회 결산 준용을 모두 놓침).

1) AI가 요인마다 확인할 질문과 검색어를 적는다(규칙의 조건 중 이 의안 밖의 사실에 달린 것만).
2) 코드가 검색어로 과거 국회예산정책처 추계서 구절(발의일 이전 공개분, 이 의안 제외)과 기준정보 원장을 찾는다.
3) AI가 그 결과와 공식 웹 자료로 답하고, 코드가 인용·출처·공개일을 대조한다. 못 찾은 사실은 '없음'으로 남는다.
판단은 하지 않는다 — 다음 단계(방법 결정)가 이 표를 보고 판단한다.
"""
from __future__ import annotations

import re

S, B = {"type": "string"}, {"type": "boolean"}
KINDS = ["선례", "원장", "현행법", "웹", "의안 본문", "부처 자료 필요", "확인 불가"]
BLOCKED = ("nabo.go.kr",)  # 이 의안에 대한 국회예산정책처 회답은 근거가 아니다(과거 회답은 선례 검색으로 들어온다)


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


ASK_SCHEMA = _obj({"questions": {"type": "array", "items": _obj({
    "factor": S, "question": S, "rule": S, "queries": {"type": "array", "items": S}})}})

# 1차 판정 호출이 판정과 함께 질문을 적게 하는 지시(가이드북 경로) — 질문이 없으면 사실 확인 단계는 한 번도 돌지 않는다
ASK_IN_TRIAGE = """

=== 판정 전에 확인할 사실(questions) ===
위 요인의 판정(추계·3호·미대상)과 추계 방법을 정하기 전에 이 의안 밖에서 확인해야 할 사실을 questions에 적습니다.
- 가이드북 절의 규칙 중 조건이 의안 밖의 사실에 달린 것만 적습니다. 예: 준용할 같은 기구·전신 기구가 있었나, 같은 기능의
  기구·사업·시스템이 이미 운영 중인가, 시·도 조례로 같은 위원회를 이미 둔 곳이 있나, 부처가 대상·단가를 정한 계획이 있나,
  소관 부처의 같은 종류 계획·조사의 연구용역 금액은, 유사 위원회의 실제 위촉 인원·회의 실적은.
- 답에 따라 판정이나 추계 방법 자체가 달라지는 사실만, 요인마다 0~4개. 의안 본문만 읽으면 답이 나오는 것은 적지 않습니다.
- 금액에 넣을 값은 적지 않습니다. 가이드북 절이나 선례가 산식을 이미 정해 둔 요인(예: 대상자 수 × 단가 × 12개월 × 보조율)에서
  그 산식에 들어갈 대상자 수·단가·인상률·지급률·보조율·장래인구 같은 값은 뒤 단계가 기준정보 원장에서 찾습니다.
- factor: 그 요인의 clause_id. rule: 어느 규칙의 조건인지(가이드북 절 이름과 조건 요지).
  queries: 과거 국회예산정책처 추계서·기준정보 원장을 찾을 검색어 1~3개.
- 그런 사실이 없으면 questions는 빈 배열입니다(사실 확인 단계를 건너뜁니다).
"""

ANSWER_SCHEMA = _obj({"facts": {"type": "array", "items": _obj({
    "q": {"type": "integer"}, "found": B, "kind": {"type": "string", "enum": KINDS}, "answer": S,
    "ref": S, "quote": S, "url": S, "published_at": S})}})

ASK_PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 아래 재정수반요인의 판정(추계·3호·미대상)과 추계 방법을 정하기 전에,
이 의안 밖에서 확인해야 할 사실을 질문으로 적습니다. 판단은 다음 단계에서 합니다.

- 아래 가이드북 절의 규칙 중 조건이 의안 밖의 사실에 달린 것만 질문합니다. 예:
  · 준용할 수 있는 같은 기구·전신 기구(폐지·통합된 위원회, 훈령·예규 위원회)가 있었나, 그 연간 운영비·결산은?
  · 같은 소속·같은 성격의 유사 위원회의 실제 위촉 인원·회의 실적·수당 단가는?
  · 같은 기능의 기구·사업·시스템이 이미 운영 중인가(예산·근거 규정)?
  · 시·도 조례로 같은 위원회를 이미 둔 곳이 있나, 그 조례의 정원은?
  · 소관 부처가 수립한 같은 종류 계획·조사의 연구용역 금액은(최근 몇 건)?
  · 기존 기구의 정원·현원, 부처의 운영계획처럼 부처만 아는 값인가?
- 요인마다 판정·방법을 바꿀 수 있는 질문만 0~4개. 의안 본문만 읽으면 답이 나오는 것은 묻지 않습니다.
- 금액에 넣을 값은 묻지 않습니다. 가이드북 절이나 선례가 산식을 이미 정해 둔 요인(예: 대상자 수 × 단가 × 12개월 × 보조율)에서
  그 산식에 들어갈 대상자 수·단가·인상률·지급률·보조율·장래인구 같은 값은 뒤 단계가 기준정보 원장에서 찾습니다.
  답에 따라 판정(추계·3호·미대상)이나 추계 방법 자체가 달라지는 사실만 묻습니다
  (예: 부처가 대상·단가를 정한 계획이 있나, 같은 기능의 기구·사업이 이미 운영 중인가).
- 그런 사실이 없으면 questions를 빈 배열로 냅니다 — 질문이 없으면 이 단계는 건너뜁니다.
- rule: 이 질문이 어느 규칙의 조건인지(가이드북 절 이름과 조건 요지).
- queries: 과거 국회예산정책처 추계서·기준정보 원장을 찾을 검색어 1~3개(기구명·사업명·부처명·'회의참석수당' 같은 낱말 조합).

=== 재정수반요인(1차 판정) ===
{factors}

=== 가이드북: 목차에서 고른 절 ===
{guide}

의안번호: {bill_no} / 발의일: {cutoff}
=== 의안 원문 ===
{text}
"""

ANSWER_PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 아래 질문마다 사실을 찾아 근거와 함께 답합니다. 판단은 하지 않습니다.

찾는 순서와 표기(kind):
- 선례: 아래 '과거 추계서 구절'(발의일 이전 공개분)에 답이 있으면 ref에 그 구절 번호(P1 등), quote에 답이 적힌 부분을 글자 그대로.
- 원장: 아래 '기준정보 원장' 행에 답이 있으면 ref에 그 행 id, quote에 행 내용 중 답이 되는 부분 그대로.
- 현행법: 아래 '현행 … 중 이 의안이 고치는 조' 전문에 답이 있으면(현행 정수·인원 상한·기간 등) ref에 조 번호, quote에 그 구절 그대로.
- 웹: 위 셋에 없으면 공식 출처(정부·공공기관·국가법령정보센터·자치법규정보시스템·정책연구관리시스템 등)에서 찾습니다.
  url, published_at(YYYY-MM-DD, 발의일 {cutoff} 이전), quote(답이 적힌 문장 그대로). 언론 기사·블로그는 쓰지 않습니다.
  이 의안에 대한 국회예산정책처 비용추계서·미첨부 사유서는 보지도 쓰지도 않습니다.
- 의안 본문: 결국 의안 문서(제안이유·조문·신구조문대비표)에 답이 있으면 quote에 그 문장 그대로. 제안이유의 수치는 발의자가 밝힌 값이라고 answer에 적습니다.
- 부처 자료 필요: 부처 내부 자료(현원, 운영계획, 내부 단가)라 공개 자료로 확인할 수 없음. answer에 무엇이 필요한지.
- 확인 불가: 찾아봤지만 없음. answer에 찾아본 곳.
found는 답을 찾았으면 true. 질문마다 한 줄 이상(q = 질문 번호).

=== 질문 ===
{questions}

=== 과거 추계서 구절(검색어로 찾은 것, 발의일 이전 공개분) ===
{passages}

=== 기준정보 원장(검색어로 찾은 것, 발의일 이전 공개분) ===
{rows}

의안번호: {bill_no} / 발의일: {cutoff}
"""


def factors_block(factors: list[dict]) -> str:
    # 조문 번호를 [ ]로 묶어 제목과 떼어 보인다 — 붙여 보이면 AI가 clause_id에 제목까지 적는다
    return "\n".join(f"- [{f['clause_id']}] {f.get('title', '')}: {f.get('content', '')} → 1차 판정 {f['decision']}"
                     + (f"({f.get('reason_type', '')}) {f.get('reason', '')[:120]}" if f["decision"] != "추계" else "")
                     + f" [유형 {f.get('cost_type', '')}]" for f in factors)


def _window(text: str, words: list[str], width: int = 500) -> tuple[int, str]:
    """검색어 낱말이 가장 많이 모인 구간(공백 무시하고 찾고, 보여 줄 때는 원래 띄어쓰기로)."""
    spaced = re.sub(r"\s+", " ", text)
    pos = [i for i, ch in enumerate(spaced) if ch != " "]
    bare = spaced.replace(" ", "")
    starts = [m.start() for w in words[:1] for m in re.finditer(re.escape(w), bare)][:40]
    best = (0, 0)
    for s in starts:
        lo = max(0, s - width // 3)
        part = bare[lo:lo + width]
        best = max(best, (sum(w in part for w in words), lo))
    lo = best[1]
    a, b = pos[lo] if lo < len(pos) else 0, pos[min(len(pos) - 1, lo + width)] if pos else 0
    return best[0], spaced[a:b + 1]


def passages_for(query: str, cutoff: str, bill_no: str, k: int = 3) -> list[dict]:
    """과거 국회예산정책처 추계서(공개일이 발의일 이전, 이 의안 제외)에서 검색어 낱말이 모두(안 되면 하나 빼고) 든 구절.
    최근 공개분부터 의안당 한 구절."""
    from backend.nabo_style.reference import _texts
    words = [w for w in re.split(r"\s+", query.replace("·", " ")) if len(w) >= 2][:5]
    if not words:
        return []
    docs = [d for d in _texts() if d["reply_date"] <= cutoff and d["bill_no"] != bill_no]
    out = []
    for need in (len(words), len(words) - 1):
        if need < 1:
            break
        for d in sorted(docs, key=lambda d: d["reply_date"], reverse=True):
            bare = re.sub(r"\s+", "", d["text"])
            if sum(w in bare for w in words) < need or any(h["bill_no"] == d["bill_no"] for h in out):
                continue
            order = sorted(words, key=lambda w: bare.count(w) or 10**9)  # 드문 낱말 주변부터
            score, passage = _window(d["text"], order)
            if score >= need:
                out.append(dict(bill_no=d["bill_no"], bill_name=d["bill_name"], reply_date=d["reply_date"], passage=passage))
            if len(out) >= k:
                return out
        if out:
            break
    return out


def search(questions: list[dict], cutoff: str, bill_no: str) -> tuple[dict, dict]:
    """검색어마다 과거 추계서 구절 3개·원장 행 5개. 구절은 P번호, 원장은 행 id로 돌려준다."""
    from backend.nabo_style import ledger_search
    passages, rows = {}, {}
    seen = set()
    for q in questions:
        for query in q.get("queries", [])[:3]:
            for h in passages_for(query, cutoff, bill_no):
                key = (h["bill_no"], h["passage"][:80])
                if key not in seen:
                    seen.add(key)
                    passages[f"P{len(passages) + 1}"] = h
            found, _ = ledger_search.search(query, cutoff, limit=5, exclude_bill=bill_no, latest_only=True)
            for r in found:
                rows.setdefault(r["id"], r)
    return passages, rows


def _row_text(r: dict) -> str:
    return f"{r['name']} {r.get('value')} {r.get('unit', '')} {r.get('publisher', '')} {r.get('document', '')} {r.get('locator', '')}"


def passages_block(passages: dict) -> str:
    return "\n".join(f"[{k}] {h['bill_name']}({h['bill_no']}, 공개 {h['reply_date']}): {h['passage']}"
                     for k, h in passages.items()) or "(없음)"


def rows_block(rows: dict) -> str:
    return "\n".join(f"[{rid}] {_row_text(r)} (공개 {r['published_at']})" for rid, r in rows.items()) or "(없음)"


def _flat(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _fact_problems(f: dict, passages: dict, rows: dict, cutoff: str, operative: str, law_text: str = "") -> list[str]:
    """답 한 줄의 출처 검증 — 같은 질문의 다른 줄과 따로 본다."""
    from backend.nabo_style.ai_pipeline import _official_url
    if not f["found"]:
        return []
    out = []
    q = _flat(f["quote"])
    if f["kind"] in ("부처 자료 필요", "확인 불가"):
        out.append(f"found=true인데 kind가 '{f['kind']}' — 찾았으면 출처 종류를 고르세요")
    elif f["kind"] == "선례":
        h = passages.get(f["ref"])
        if not h:
            out.append(f"ref {f['ref']}는 위 과거 추계서 구절 번호가 아님")
        elif len(q) < 6 or q not in _flat(h["passage"]):
            out.append(f"quote가 구절 {f['ref']}에 글자 그대로 없음")
    elif f["kind"] == "원장":
        r = rows.get(f["ref"])
        if not r:
            out.append(f"ref {f['ref']}는 위 원장 행 id가 아님")
        elif len(q) < 2 or q not in _flat(_row_text(r)):
            out.append(f"quote가 원장 행 {f['ref']} 내용에 없음")
    elif f["kind"] == "의안 본문":
        if len(q) < 6 or q not in _flat(operative):
            out.append("quote가 의안 원문에 없음")
    elif f["kind"] == "현행법":
        if len(q) < 6 or q not in _flat(law_text):
            out.append("quote가 아래 현행 조문 전문에 글자 그대로 없음")
    elif f["kind"] == "웹":
        url = f["url"].strip()
        if not url or not _official_url(url) or any(b in url for b in BLOCKED):
            out.append("웹 출처는 공식 기관 url이어야 함(이 의안의 국회예산정책처 회답 제외)")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", f["published_at"] or "") or f["published_at"] > cutoff:
            out.append("published_at이 없거나 발의일 이후")
        if len(q) < 6:
            out.append("답이 적힌 문장(quote)이 없음")
    return out


def check(ans: dict, questions: list[dict], passages: dict, rows: dict, cutoff: str, operative: str,
          law_text: str = "") -> list[str]:
    """인용은 그 출처에 글자 그대로 있어야 하고, 웹은 공식 출처·발의일 이전이어야 한다."""
    out = []
    answered = {f["q"] for f in ans["facts"]}
    for i in range(1, len(questions) + 1):
        if i not in answered:
            out.append(f"질문 {i}에 답이 없음 — 못 찾았으면 kind='확인 불가'와 찾아본 곳")
    seen: dict[int, int] = {}
    for f in ans["facts"]:
        if not 1 <= f["q"] <= len(questions):
            out.append(f"질문 {f['q']}: 없는 질문 번호")
            continue
        seen[f["q"]] = seen.get(f["q"], 0) + 1
        tag = f"질문 {f['q']}의 {seen[f['q']]}번째 답(“{f['answer'][:30]}”)"
        out += [f"{tag}: {p}" for p in _fact_problems(f, passages, rows, cutoff, operative, law_text)]
    return out


def table(questions: list[dict], ans: dict, passages: dict, rows: dict, law: dict | None = None) -> list[dict]:
    """다음 단계와 화면에 넘길 근거표: 질문 + 답 + 출처(의안번호·원장 id·url)."""
    out = []
    for f in sorted(ans["facts"], key=lambda f: f["q"]):
        q = questions[f["q"] - 1]
        src = ""
        if f["kind"] == "선례" and f["ref"] in passages:
            h = passages[f["ref"]]
            src = f"{h['bill_name']}({h['bill_no']}) 추계서, 공개 {h['reply_date']}"
        elif f["kind"] == "원장" and f["ref"] in rows:
            r = rows[f["ref"]]
            src = f"원장 {r['id']} — {r.get('publisher', '')} {r.get('document', '')}"
        elif f["kind"] == "웹":
            src = f"{f['url']} (공개 {f['published_at']})"
        elif f["kind"] == "현행법" and law:
            src = f"현행 「{law['law']}」 {f['ref']} (시행 {law['effective']} 버전)"
        out.append(dict(id=f"F{len(out) + 1}", factor=q["factor"], question=q["question"], rule=q["rule"],
                        found=f["found"], kind=f["kind"], answer=f["answer"], quote=f["quote"], source=src,
                        ref=f["ref"], url=f["url"], published_at=f["published_at"]))
    return out


def table_block(facts: list[dict]) -> str:
    if not facts:
        return "(확인한 사실 없음)"
    return "\n".join(f"[{x['id']}] {x['factor']} · {x['question']} → "
                     + (f"{x['answer']} — “{x['quote'][:160]}” ({x['kind']}: {x['source']})" if x["found"]
                        else f"못 찾음({x['kind']}): {x['answer']}") for x in facts)


def run(gpt, factors: list[dict], guide: str, bill_no: str, cutoff: str, text: str, operative: str,
        pdf: bytes | None = None, asked: list[dict] | None = None,
        law: dict | None = None) -> tuple[list[dict], list[str], list[dict]]:
    """질문 → 검색 → 답. 돌려주는 것: 근거표, 남은 검증 실패, AI 사용량.
    asked: 1차 판정이 이미 적은 질문(빈 목록이면 AI 호출 없이 끝난다). None이면 여기서 질문을 뽑는다."""
    usage = []
    if asked is None:
        got, info = gpt("inquiry_ask", ASK_PROMPT.format(factors=factors_block(factors), guide=guide or "(없음)",
                                                         bill_no=bill_no, cutoff=cutoff, text=text), ASK_SCHEMA, pdf=pdf)
        usage.append(info.get("usage"))
        asked = got.get("questions", [])
    questions = asked
    if not questions:
        return [], [], usage
    passages, rows = search(questions, cutoff, bill_no)
    shown = "\n".join(f"{i + 1}. [{q['factor']}] {q['question']} (조건: {q['rule']})" for i, q in enumerate(questions))
    from backend.nabo_style.current_law import amended_block, amended_text
    prompt = ANSWER_PROMPT.format(questions=shown, passages=passages_block(passages), rows=rows_block(rows),
                                  bill_no=bill_no, cutoff=cutoff) + amended_block(law)
    law_text = amended_text(law)
    ans, info = gpt("inquiry_answer", prompt, ANSWER_SCHEMA, web=True)
    problems = check(ans, questions, passages, rows, cutoff, operative, law_text)
    if problems:
        ans, info = gpt("inquiry_answer", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n" + "\n".join(problems),
                        ANSWER_SCHEMA, web=True)
        problems = check(ans, questions, passages, rows, cutoff, operative, law_text)
        # 끝내 검증을 못 넘은 답 줄만 '확인 불가'로 낮춰 남긴다(근거 없는 사실이 판단에 들어가지 않게).
        # 같은 질문의 다른 줄은 따로 검증되므로 멀쩡한 줄까지 버리지 않는다.
        for f in ans["facts"]:
            if 1 <= f["q"] <= len(questions) and _fact_problems(f, passages, rows, cutoff, operative, law_text):
                f.update(found=False, kind="확인 불가", answer=f"출처 검증 실패: {f['answer'][:120]}")
    usage.append(info.get("usage"))
    return table(questions, ans, passages, rows, law), problems, usage
