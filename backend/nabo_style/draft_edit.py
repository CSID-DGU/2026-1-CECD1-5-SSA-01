"""AI로 비용추계서 초안 고치기 — 담당자가 말로 지시하면 초안을 고친다.

숫자는 계산에서만 나온다는 원칙을 지킨다.
- 값을 바꾸라는 지시(단가·대상 수·비율 등)는 문장을 고치지 않는다. 실행의 '바꿀 수 있는 값' 칸을 바꿔 다시 계산하고, 초안 전체를 새 결과로 다시 만든다.
- 문장 지시(표현·설명 보완·삭제)는 초안의 문단만 고친다. 표는 계산 결과라 고치지 않는다.
- 문장 편집은 '고치기 전 문단 글'을 기준점으로 저장한다. 다시 계산해 그 문단이 바뀌었으면 다시 적용하지 못한 편집으로 알린다.
- 편집 문장에 계산·지시에 없는 숫자가 새로 들어오면 경고한다.
기록은 실행 저장 파일(ai_runs/<run>.json)의 draft_ops·draft_edits에 남고, 마지막 편집부터 되돌릴 수 있다.
"""
from __future__ import annotations

import html
import json
import re
import time

from backend.nabo_style.hwpx import html_blocks

E = html.escape
TEXT_KINDS = {"h1", "sub-t", "draft", "h2", "h3", "q", "d", "p", "li", "note", "foot"}
KIND_KO = {"h1": "제목", "sub-t": "부제", "draft": "안내", "h2": "장 제목", "h3": "절 제목", "q": "❑ 문단",
           "d": "◦ 문단", "p": "문단", "li": "검토 항목", "note": "주", "foot": "각주"}
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")

_ops = {"type": "string", "enum": ["set_input", "replace", "insert_after", "delete"]}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["reply", "ops"], "properties": {
    "reply": {"type": "string"},
    "ops": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                       "required": ["op", "target", "text", "value", "kind"], "properties": {
        "op": _ops, "target": {"type": "string"}, "text": {"type": "string"}, "value": {"type": "number"},
        "kind": {"type": "string", "enum": ["q", "d", "p", "note", "h3"]}}}}}}


# ── 블록 ↔ HTML ──────────────────────────────────────────────────────────────
def _as_lists(blocks: list) -> list[list]:
    return [list(b) for b in blocks]


def _shape(s: str) -> str:
    """숫자·금액 단위를 뺀 문단 꼴 — 다시 계산해 숫자만 바뀐 문단을 같은 문단으로 찾는다."""
    return re.sub(r"[\d,.\s조억만천백원%]", "", s)


def apply_ops(blocks: list, ops: list[dict]) -> tuple[list[list], list[dict]]:
    """문장 편집을 차례로 적용. 기준 문단을 찾지 못한 편집은 missed로 돌려준다.

    기준 문단 글이 그대로면 그 문단에, 숫자만 바뀌었으면 추가·삭제는 같은 꼴의 문단에 적용한다.
    고쳐 쓰기(replace)는 숫자가 바뀐 문단에 옛 숫자를 다시 쓰게 되므로 적용하지 않고 missed로 알린다.
    """
    out, missed = _as_lists(blocks), []
    for o in ops:
        exact = [k for k, b in enumerate(out) if b[0] in TEXT_KINDS and b[1] == o["anchor"]]
        loose = [] if exact or o["op"] == "replace" else [
            k for k, b in enumerate(out) if b[0] in TEXT_KINDS and _shape(b[1]) == _shape(o["anchor"])]
        cands = exact or loose
        qs = [k for k, b in enumerate(out) if b[0] == "q"]
        if not cands and o["op"] != "replace" and o.get("q_nth") is not None and o["q_nth"] < len(qs):
            cands = [qs[o["q_nth"]]]  # 같은 순번의 ❑ 문단(글은 다시 계산돼 바뀌었어도 자리는 같다)
        i = min(cands, key=lambda k: abs(k - o.get("at", k))) if cands else None
        if i is None:
            missed.append(o)
        elif o["op"] == "replace":
            out[i][1] = o["text"]
        elif o["op"] == "delete":
            out.pop(i)
        elif o["op"] == "insert_after":
            out.insert(i + 1, [o["kind"], o["text"]])
    return out, missed


def _tag(c: dict) -> str:
    return "th" if c["th"] else "td"


def _cls(name: str | None) -> str:
    return f' class="{E(name)}"' if name else ""


def blocks_html(blocks: list, title: str, banner: str = "") -> str:
    """블록 → 초안 HTML(report.STYLE). html_blocks로 다시 읽으면 같은 블록이 나온다."""
    from backend.nabo_style.report import STYLE
    parts, i = [], 0
    while i < len(blocks):
        b = blocks[i]
        k = b[0]
        if k == "table":
            t = b[1]
            rows = [r for r in t["rows"] if r["cells"]]
            head = rows[:1] if rows and all(c["th"] for c in rows[0]["cells"]) else []

            def tr(r):
                cells = "".join(f"<{_tag(c)}{_cls(c.get('cls'))}>" + "<br>".join(E(x) for x in c["lines"]) + f"</{_tag(c)}>"
                                for c in r["cells"])
                return f"<tr{_cls(r.get('cls'))}>{cells}</tr>"
            parts.append(f"<table{_cls(t.get('cls'))}>" + (f"<thead>{''.join(tr(r) for r in head)}</thead>" if head else "")
                         + f"<tbody>{''.join(tr(r) for r in rows[len(head):])}</tbody></table>")
        elif k == "cap":
            parts.append(f"<div class='cap'><span>{E(b[1])}</span><span>{E(b[2])}</span></div>")
        elif k in ("li", "foot"):
            items = []
            while i < len(blocks) and blocks[i][0] == k:
                text = blocks[i][1]
                text = re.sub(r"^◦\s*", "", text) if k == "li" else re.sub(r"^\d+\)\s*", "", text)
                items.append(f"<li>{E(text)}</li>")
                i += 1
            parts.append(f"<ul>{''.join(items)}</ul>" if k == "li" else f"<ol class='foot'>{''.join(items)}</ol>")
            continue
        elif k in ("h1", "h2", "h3"):
            parts.append(f"<{k}>" + "<br>".join(E(x) for x in b[1].split("\n")) + f"</{k}>")
        else:
            cls = {"sub-t": "sub-t", "draft": "draft", "q": "q", "d": "d", "note": "note"}.get(k, "")
            parts.append(f"<p{_cls(cls)}>"
                         + "<br>".join(E(x) for x in b[1].split("\n")) + "</p>")
        i += 1
    bar = ('<div class="bar"><a href="?format=hwpx">HWPX로 받기</a><a href="?format=pdf">PDF로 받기</a>'
           '<a href="?original=1">AI 수정 전 초안</a></div>')
    note = f"<p class='draft'>{E(banner)}</p>" if banner else ""
    return (f"<!doctype html><html lang='ko'><head><meta charset='utf-8'><title>{E(title)}</title>"
            f"<style>\n{STYLE}</style></head><body>\n{bar}\n{note}\n" + "\n".join(parts) + "\n</body></html>")


# ── 지시문 ───────────────────────────────────────────────────────────────────
def _view(blocks: list) -> str:
    lines = []
    for i, b in enumerate(blocks):
        if b[0] == "table":
            rows = [" | ".join(" ".join(c["lines"]) for c in r["cells"]) for r in b[1]["rows"] if r["cells"]]
            lines.append(f"t{i} [표 — 계산 결과라 문장 편집 불가]\n    " + "\n    ".join(rows[:12])
                         + (f"\n    … (행 {len(rows) - 12}개 더)" if len(rows) > 12 else ""))
        elif b[0] == "cap":
            lines.append(f"t{i} [표 제목] {b[1]} {b[2]}")
        else:
            lines.append(f"p{i} [{KIND_KO.get(b[0], b[0])}] {b[1]}")
    return "\n".join(lines)


def _inputs(editable: list[dict]) -> str:
    if not editable:
        return "(이 실행에는 바꿀 수 있는 계산 값이 없음 — 값 변경 지시는 따를 수 없다고 답한다)"
    return "\n".join(f"- {e['key']} · {e['group']} · {e['label']} = {e['value']:,} {e.get('unit') or ''}"
                     + (f" ({e['basis']})" if e.get("basis") else "") for e in editable)


def prompt(blocks: list, editable: list[dict], instruction: str) -> str:
    return f"""너는 국회예산정책처 비용추계서 초안을 다듬는 편집자다. 담당 분석관의 지시대로 초안을 고친다.

지킬 것
1. 금액·인원·단가·비율·연도 같은 숫자는 계산에서 나온다. 계산에 들어가는 값을 바꾸라는 지시는 문장을 고치지 말고 op=set_input으로 [바꿀 수 있는 값]의 칸을 바꾼다(target=칸 key, value=새 값, text=값의 출처·근거 한 줄). 원 단위 칸에 '2.5억'이면 250000000처럼 칸 단위로 바꿔 넣는다. 비율 칸은 소수(20% → 0.2). 바꾸면 표와 문장이 새 결과로 다시 만들어진다.
2. 문장 편집(replace·insert_after·delete)은 p로 시작하는 문단에만 한다. target=문단 ID. 표(t…)는 고칠 수 없다.
   - replace: text=고친 문단 전체. insert_after: text=새 문단, kind=문단 모양(q=❑ 문단, d=◦ 문단, p=일반, note=주, h3=절 제목). delete: text는 빈 글.
   - 쓰지 않는 칸은 빈 글("")·0·"d"로 채운다.
3. 문장 편집에서 계산 결과 숫자를 새로 만들거나 바꾸지 않는다. 숫자는 초안에 이미 있거나 지시에서 분석관이 직접 준 것만 쓴다.
4. 지시에 없는 곳은 건드리지 않는다. 기호 체계(❑ 큰 항목, ◦ 세부, － 보충)와 비용추계서 문체(…함, …임, …으로 추계됨)를 지킨다. ❑·◦ 기호는 문단 글 맨 앞에 그대로 둔다.
5. 따를 수 없는 지시(초안에 없는 값을 지어내야 하거나, 계산 값인데 바꿀 칸이 없음)는 ops를 비우고 reply에 이유와 필요한 자료를 쓴다.
6. reply에는 무엇을 고쳤는지 한두 문장으로 쓴다.

[초안]
{_view(blocks)}

[바꿀 수 있는 값]
{_inputs(editable)}

[분석관 지시]
{instruction.strip()}
"""


# ── 편집 실행·되돌리기 ───────────────────────────────────────────────────────
def _n(v) -> str:
    v = float(v)
    return f"{v:,.0f}" if v == int(v) else f"{v:,.4g}"


def _numbers(s: str) -> set[str]:
    return {n.replace(",", "") for n in NUM.findall(s or "")}


def current(run_id: str, *, original: bool = False) -> tuple[list[list], list[dict], dict, dict]:
    """(지금 초안 블록, 다시 적용 못한 편집, case, saved)."""
    from backend.nabo_style import web
    page, case = web.report_page(run_id)
    saved = web._read(web.RUNS / f"{run_id}.json")
    blocks = _as_lists(html_blocks(page))
    if original or not saved.get("draft_ops"):
        return blocks, [], case, saved
    out, missed = apply_ops(blocks, saved["draft_ops"])
    return out, missed, case, saved


def page(run_id: str, *, original: bool = False) -> str:
    from backend.nabo_style import web
    if original:
        return web.report_page(run_id)[0]
    blocks, missed, case, saved = current(run_id)
    if not saved.get("draft_ops"):
        return web.report_page(run_id)[0]
    # 안내 문구는 문서에 넣지 않는다(HWPX·PDF로 그대로 나가므로). 적용 못 한 편집은 고칠 때 경고로 알림.
    title = f"{case['bill']['title']} 비용추계서(초안)"
    return blocks_html(blocks, title)


def edit(run_id: str, instruction: str) -> dict:
    """지시 한 번 → AI가 고칠 것을 정하고, 코드가 검사해 적용·저장한다."""
    from backend.nabo_style import ai_pipeline as ap
    from backend.nabo_style import web
    if not instruction.strip():
        raise ValueError("지시가 비어 있어요.")
    blocks, _, case, saved = current(run_id)
    editable = web._load_run(run_id)["case"]["ai"].get("editable") or []  # 예전 저장분도 칸 목록을 만들어 준다
    keys = {e["key"]: e for e in editable}
    ans, meta = ap.gpt("draft_edit", prompt(blocks, editable, instruction), SCHEMA)
    known = _numbers(" ".join(b[1] for b in blocks if b[0] in TEXT_KINDS)) | _numbers(instruction)
    text_ops, inputs, applied, warnings = [], {}, [], []
    for o in ans.get("ops", []):
        t = o.get("target", "")
        if o["op"] == "set_input":
            e = keys.get(t)
            if not e:
                warnings.append(f"바꿀 수 없는 값 칸 '{t}' — 건너뜀")
                continue
            inputs[t] = dict(value=float(o["value"]), source=o.get("text") or "AI 수정 지시")
            applied.append(f"값 변경: {e['label']} {_n(e['value'])} → {_n(o['value'])} {e.get('unit') or ''}".strip())
            continue
        m = re.fullmatch(r"p(\d+)", t)
        if not m or int(m.group(1)) >= len(blocks) or blocks[int(m.group(1))][0] not in TEXT_KINDS:
            warnings.append(f"고칠 수 없는 위치 '{t}'(표 또는 없는 문단) — 건너뜀")
            continue
        anchor = blocks[int(m.group(1))][1]
        text = (o.get("text") or "").strip()
        if o["op"] in ("replace", "insert_after") and not text:
            warnings.append(f"{t}: 빈 글로 바꾸려 해 건너뜀(지우려면 삭제)")
            continue
        new = sorted(_numbers(text) - known - _numbers(anchor))
        if new:
            warnings.append(f"{t}: 계산·초안·지시에 없는 숫자 {', '.join(new)} — 확인 필요")
        at = int(m.group(1))
        # ❑ 문단은 몇 번째인지도 적어 둔다: 금액이 없던 초안에 값을 넣으면 첫 ❑ 문단이 통째로 바뀌어 글로는 못 찾는다
        nth = sum(1 for b in blocks[:at] if b[0] == "q") if blocks[at][0] == "q" else None
        text_ops.append(dict(op=o["op"], anchor=anchor, at=at, text=text, kind=o.get("kind") or "d", q_nth=nth))
        applied.append({"replace": "문장 수정", "insert_after": "문단 추가", "delete": "문단 삭제"}[o["op"]]
                       + f": {(text or anchor)[:60]}")
    if not text_ops and not inputs:
        return dict(reply=ans.get("reply", ""), applied=[], warnings=warnings, changed=False)
    prev_overrides = saved.get("overrides") or {}
    if inputs:
        web.save_overrides(run_id, {**prev_overrides, **inputs})
        saved = web._read(web.RUNS / f"{run_id}.json")
    edits = saved.get("draft_edits") or []
    no = (edits[-1]["no"] + 1) if edits else 1
    saved["draft_ops"] = (saved.get("draft_ops") or []) + [dict(o, edit=no) for o in text_ops]
    saved["draft_edits"] = edits + [dict(no=no, at=time.strftime("%Y-%m-%d %H:%M"), instruction=instruction,
                                         reply=ans.get("reply", ""), applied=applied, warnings=warnings,
                                         prev_overrides=prev_overrides if inputs else None, model=meta.get("model"))]
    (web.RUNS / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False, default=str), encoding="utf-8")
    _, missed, _, _ = current(run_id)
    if missed:
        warnings.append(f"값을 바꿔 다시 계산하면서 기준 문단이 바뀌어 앞선 문장 편집 {len(missed)}건을 적용하지 못함")
    return dict(reply=ans.get("reply", ""), applied=applied, warnings=warnings, changed=True, edit=no)


def undo(run_id: str) -> dict:
    """마지막 AI 수정 한 번을 되돌린다(값 변경이면 이전 값으로 다시 계산)."""
    from backend.nabo_style import web
    saved = web._read(web.RUNS / f"{run_id}.json")
    edits = saved.get("draft_edits") or []
    if not edits:
        return dict(undone=None)
    last = edits[-1]
    saved["draft_edits"] = edits[:-1]
    saved["draft_ops"] = [o for o in saved.get("draft_ops") or [] if o.get("edit") != last["no"]]
    (web.RUNS / f"{run_id}.json").write_text(json.dumps(saved, ensure_ascii=False, default=str), encoding="utf-8")
    if last.get("prev_overrides") is not None:
        web.save_overrides(run_id, last["prev_overrides"])
    return dict(undone=last["no"], instruction=last["instruction"])

