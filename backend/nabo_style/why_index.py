"""실험: 이유 목차 — 미첨부 사유서의 조문별 사유를 '왜 그런 판단이 나오나' 기준 상황으로 묶은 것(data/guides/why_index.json).

가이드북(guidebook.py)은 조문 형식(위원회·시설·인력…)으로 짜여 있어서, 형식은 달라도 판단 이유가 같은 규칙
(예: 민간·공공 공통 기준인데 재정소요는 공공이 짓는 분뿐)을 놓친다. 이 목차는 같은 이유끼리 묶었다.
AI가 의안 조문과 목차를 읽고 절을 고르고(why_pick 단계), 코드는 고른 절을 그대로 렌더링만 한다.
켜기: NABO_WHY=1 (기본은 꺼짐 — 지금 경로와 나란히 성능을 비교하는 실험용).
"""
from __future__ import annotations

import json
import os

from backend.nabo_style import guides

ON = os.environ.get("NABO_WHY") == "1"
INDEX = guides.DIR / "why_index.json"
PREFIX = "이유."  # 가이드북 절 id와 겹치지 않게

HEADER = ("(아래 이유 목차 절은 국회예산정책처 미첨부 사유서에서 조문별 사유를 판단 이유 기준으로 묶은 규칙입니다. "
          "조문 형식이 달라도 판단 이유가 같으면 적용합니다. 미첨부 사유서에서만 뽑았으므로 추계한 사례는 들어 있지 않습니다 — "
          "조건이 이 의안 조문과 맞지 않으면 따르지 않습니다. 가이드북 절과 다르면 조건이 더 정확히 맞는 쪽을 따릅니다.)\n")


def _load() -> list[dict]:
    return json.loads(INDEX.read_text(encoding="utf-8"))["chapters"] if INDEX.exists() else []


def sections(cutoff: str = "9999", skip: str = "") -> list[dict]:
    """발의일 전에 회답된 사례만 근거로 남기고(이 의안 자신 제외), 사례가 없어진 규칙·절은 뺀다."""
    out = []
    for ch in _load():
        for s in ch["sections"]:
            body = []
            for r in s["rules"]:
                if any(c["bill_no"] == skip for c in r["cases"]):
                    continue  # 이 의안 자신의 사유가 섞여 쓰인 규칙 문장은 통째로 뺀다
                n = sum(1 for c in r["cases"] if c["reply"] < cutoff)
                if not n:
                    continue
                tag = "약한 근거 1건" if n == 1 else f"{n}건"
                body.append(f"  · {r['if']} → {r['then']} [{tag}]" + (f" ({r['note']})" if r.get("note") else ""))
            if body:
                out.append(dict(id=PREFIX + s["id"], title=s["title"], when=s["when"], body=body))
    return out


def toc(cutoff: str = "9999", skip: str = "") -> str:
    secs = sections(cutoff, skip)
    lines = ["=== 이유 목차 ==="]
    for ch in _load():
        mine = [s for s in secs if s["id"].removeprefix(PREFIX).split(".")[0] == ch["chapter"]]
        if mine:
            lines.append(f"[{PREFIX}{ch['chapter']}] {ch['chapter_title']}")
            lines += [f"  - {s['id']}: {s['title']} — {s['when']}" for s in mine]
    return guides.strip_bills("\n".join(lines))


def render(ids: list[str], bill_no: str = "", cutoff: str = "9999") -> str:
    """고른 절을 원문 그대로. 이 의안 자신의 번호는 근거에서 빼고, 다른 의안 번호도 AI에게는 보내지 않는다."""
    by = {s["id"]: s for s in sections(cutoff, bill_no)}
    lines = []
    for i in dict.fromkeys(ids):
        if i in by:
            lines += [f"§ {i} — {by[i]['title']}"] + by[i]["body"] + [""]
    text = "\n".join(lines) or "(고른 절 없음)"
    return guides.strip_bills(guides._hide(text, bill_no) if bill_no else text)


PICK_PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 아래 의안을 추계하기 전에, 이유 목차에서 이 의안에 읽어야 할 절을 고릅니다.

- 이유 목차는 조문 형식이 아니라 '왜 그런 판단이 나오나'로 묶여 있습니다. 조문마다 그 조문이 무엇을 바꾸고, 누가 비용을 내며,
  규모를 정하는 데 무엇이 빠져 있는지(대상·단가·하위법령·통계 등)를 보고, 판단 이유가 같은 절을 고릅니다.
- 조문이 실제로 그 절이 다루는 상황에 해당할 때만 고릅니다(단어가 겹친다는 이유만으로 고르지 않습니다).
- 고른 절마다 근거 조문(안 제○조)과 왜 해당하는지 한 문장을 적습니다.
- 해당하는 절이 없으면 빈 목록입니다.

{toc}

=== 의안 원문 ===
{text}
"""

PICK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["picks"],
               "properties": {"picks": {"type": "array", "items": {
                   "type": "object", "additionalProperties": False, "required": ["section", "clause", "why"],
                   "properties": {"section": {"type": "string"}, "clause": {"type": "string"}, "why": {"type": "string"}}}}}}


def pick(text: str, gpt, cutoff: str = "9999", bill_no: str = "") -> tuple[list[str], list[dict]]:
    ans, _ = gpt("why_pick", PICK_PROMPT.format(toc=toc(cutoff, bill_no), text=text[:60000]), PICK_SCHEMA)
    valid = {s["id"] for s in sections(cutoff, bill_no)}
    picks = [p for p in ans.get("picks", []) if p.get("section") in valid]
    return [p["section"] for p in picks], picks
