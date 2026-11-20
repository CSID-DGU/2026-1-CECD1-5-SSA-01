"""A bill that says it rests on another bill (「…」(의안번호 제7360호)의 의결을 전제로) is estimated as if that bill had
passed: NABO applies what the other bill changes (2207363: 난임치료휴가 6일 → 30일은 짝 법안 2207360이 바꿈, 고용보험법안은
'최초 2일'만 지움 → 추가 28일). 87 NABO replies say so. Only the other bill's own text (public on its 발의일) is read —
never its NABO reply.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache

from backend.erce_web.config import GENERATED_DIR

DISCOVERY = GENERATED_DIR / "cost_estimate_discovery_22.json"
CACHE = GENERATED_DIR / "nabo_style" / "companions"


def referenced(raw: str) -> list[str]:
    """Bill numbers this bill rests on; the short form (제7360호) is a 22대 number."""
    flat = re.sub(r"\s+", "", raw)
    out = []
    for m in re.finditer(r"의안번호(?:제)?(\d{4,7})호?\)?(?:및[^의]{0,80})?의의결을전제", flat):
        n = m.group(1)
        n = n if len(n) == 7 else "22" + n.zfill(5)
        if n not in out:
            out.append(n)
    return out


@lru_cache(maxsize=1)
def _discovery() -> dict[str, dict]:
    try:
        d = json.loads(DISCOVERY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = [r for v in d.values() if isinstance(v, list) for r in v if isinstance(r, dict) and r.get("BILL_NO")]
    return {str(r["BILL_NO"]): r for r in rows}


def _text(bill_no: str) -> str:
    """The other bill's 의안원문 text, fetched once from 의안정보시스템 and kept."""
    path = CACHE / f"{bill_no}.txt"
    if path.exists():
        return path.read_text(encoding="utf-8")
    row = _discovery().get(bill_no)
    if not row:
        return ""
    from backend.scripts.collect_assembly_22_pdfs import _download_zip
    from backend.scripts.collect_assembly_22_triage import _docs
    try:
        text = _docs(_download_zip(str(row["BILL_ID"]), 30)).get("bill_text", {}).get("text", "")
    except Exception:  # offline: the block says it could not be read
        return ""
    if text:
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return text


def prompt_block(raw: str, cutoff: str, bill_no: str) -> str:
    nums = [n for n in referenced(raw) if n != bill_no]
    if not nums:
        return ""
    parts = []
    for n in nums:
        row = _discovery().get(n, {})
        if row.get("PROPOSE_DT") and row["PROPOSE_DT"] > cutoff:
            continue
        text = re.sub(r"\s+", " ", re.sub(r"\n\s*-\s*\d{1,3}\s*-\s*\n", "\n", _text(n))).strip()
        title = row.get("BILL_NAME") or ""
        parts.append(f"--- {n} {title}\n" + (text[:3500] if text else "(원문을 가져오지 못함 — 전제 의안이 바꾸는 값은 값 입력 요청으로)"))
    if not parts:
        return ""
    return ("\n\n=== 전제 의안 원문(이 법안은 아래 의안의 의결을 전제로 함) ===\n"
            "NABO는 전제 의안이 의결된 것으로 보고, 그 의안이 바꾸는 내용(휴가 일수·대상·금액 등)을 이 법안의 추계에 반영합니다"
            "(전제 의안을 언급한 추계서 87건). 현행법 값으로 계산하지 마세요. 아래 글은 이 법안의 일부가 아니므로 인용(quote)에는 쓰지 말고,"
            " 판단·설계 이유에 '전제 의안 ○○호에 따라'로 적으세요.\n" + "\n".join(parts))
