"""가이드북 카드 장 합치기: 정답지 해체 → AI가 상황별 절로 묶은 결과를 data/guides/guidebook_cards.json에 넣는다.

  python3 -m backend.nabo_style.research.guidebook_build chapters <묶은 장.json> ...   # 장 추가·교체("mode": "append"면 있는 장에 절 추가)
  python3 -m backend.nabo_style.research.guidebook_build conflicts <conflicts_resolved.json>  # 위원회 충돌을 조건별 규칙으로

- 사례(cases)는 의안번호만 받아 회답일을 코드가 붙인다 — 렌더링 때 발의일 전 회답만 근거로 보이게.
- 규칙·절 문장에 의안번호가 있으면 넣지 않는다(번호는 cases에만; 프롬프트로 정답이 새지 않게).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from backend.nabo_style import guidebook, precedents

BILL = re.compile(r"\b2[12]\d{5}\b")


def _replies() -> dict[str, str]:
    from backend.nabo_style.reference import _texts
    out: dict[str, str] = {}
    for r, _, _ in precedents._book():
        if r.get("reply_date"):
            out.setdefault(r["bill_no"], r["reply_date"])
    for d in _texts():  # 판단 표가 안 읽힌 추계서도 공개일로
        out.setdefault(d["bill_no"], d["reply_date"])
    return out


def _rule(r: dict, replies: dict) -> dict | None:
    text = " ".join(str(r.get(k) or "") for k in ("if", "then", "note"))
    if BILL.search(text):
        return None
    cases = []
    for c in r.get("cases", []):
        b = c["bill_no"] if isinstance(c, dict) else str(c).split("#")[0]
        if b in replies and b not in {x["bill_no"] for x in cases}:
            cases.append(dict(bill_no=b, reply=replies[b]))
    return dict({"if": r["if"], "then": r["then"], "cases": cases}, **({"note": r["note"]} if r.get("note") else {})) if cases else None


def _section(s: dict, replies: dict) -> tuple[dict | None, int]:
    if BILL.search(f"{s['title']} {s.get('when', '')}"):
        return None, len(s.get("rules", []))
    rules = [x for x in (_rule(r, replies) for r in s.get("rules", [])) if x]
    dropped = len(s.get("rules", [])) - len(rules)
    return (dict(id=s["id"], title=s["title"], when=s.get("when") or s["title"], rules=rules) if rules else None), dropped


def add_chapters(paths: list[Path]) -> list[str]:
    data = json.loads(guidebook.CARDS.read_text(encoding="utf-8"))
    replies, log = _replies(), []
    for p in paths:
        for ch in json.loads(p.read_text(encoding="utf-8")):
            secs, dropped = [], 0
            for s in ch["sections"]:
                if not s["id"].startswith(ch["chapter"] + "."):
                    s = dict(s, id=f"{ch['chapter']}.{s['id'].split('.')[-1]}")
                sec, d = _section(s, replies)
                dropped += d
                if sec:
                    secs.append(sec)
            old = next((c for c in data["chapters"] if c["chapter"] == ch["chapter"]), None)
            if ch.get("mode") == "append" and old:  # 있는 장에 절을 더함(같은 id 절은 새것으로)
                ids = {s["id"] for s in secs}
                new = dict(old, sections=[s for s in old["sections"] if s["id"] not in ids] + secs,
                           conflicts=old.get("conflicts", []) + ch.get("conflicts", []))
            else:
                new = dict(chapter=ch["chapter"], chapter_title=ch["chapter_title"], sections=secs, conflicts=ch.get("conflicts", []))
            data["chapters"] = [c for c in data["chapters"] if c["chapter"] != ch["chapter"]] + [new]
            log.append(f"{ch['chapter']}: 절 {len(secs)}개 · 규칙 {sum(len(s['rules']) for s in secs)}개"
                       f"(약한 근거 {sum(len(r['cases']) == 1 for s in secs for r in s['rules'])}) · 뺀 규칙 {dropped}개")
    guidebook.CARDS.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return log


def resolve_conflicts(path: Path) -> list[str]:
    """충돌마다 조건별 규칙을 그 절(없으면 새 절)에 넣고 충돌 목록에서 뺀다. '판단 불가'는 남긴다."""
    data = json.loads(guidebook.CARDS.read_text(encoding="utf-8"))
    replies, log = _replies(), []
    chapters = {c["chapter"]: c for c in data["chapters"]}
    done: dict[str, set[int]] = {}
    for x in json.loads(path.read_text(encoding="utf-8")):
        ch = chapters.get(x["chapter"])
        if not ch or x["verdict"].startswith("판단 불가"):
            continue
        rules = [r for r in (_rule(r, replies) for r in x["rules"]) if r]
        if not rules:
            continue
        sec = next((s for s in ch["sections"] if s["id"] == x["section"]), None)
        if sec is None:
            sid = x["section"] if x["section"].startswith(x["chapter"] + ".") else f"{x['chapter']}.{x['section'].split('.')[-1]}"
            if BILL.search(f"{x.get('section_title', '')} {x.get('section_when', '')}"):
                continue
            sec = dict(id=sid, title=x.get("section_title") or sid, when=x.get("section_when") or x.get("section_title") or sid, rules=[])
            ch["sections"].append(sec)
        sec["rules"] += rules
        done.setdefault(x["chapter"], {})[int(x["conflict"])] = sec["id"]
        log.append(f"{x['chapter']}#{x['conflict']} → {sec['id']} 규칙 {len(rules)}개 ({x['verdict']})")
    for name, idx in done.items():
        ch = chapters[name]  # to: 조건별 규칙이 들어간 절 — 렌더링 때 일반 규칙 옆에 붙인다
        ch["resolved_conflicts"] = ch.get("resolved_conflicts", []) + [dict(c, to=idx[i]) for i, c in enumerate(ch.get("conflicts", [])) if i in idx]
        ch["conflicts"] = [c for i, c in enumerate(ch.get("conflicts", [])) if i not in idx]
    guidebook.CARDS.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return log


def main() -> None:
    cmd, args = sys.argv[1], [Path(a) for a in sys.argv[2:]]
    for line in (add_chapters(args) if cmd == "chapters" else resolve_conflicts(args[0])):
        print(line)


if __name__ == "__main__":
    main()
