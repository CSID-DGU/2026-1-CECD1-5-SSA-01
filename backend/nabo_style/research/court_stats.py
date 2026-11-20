"""사법연감 통계를 NABO 추계서 표에서 읽어 원장 행으로 만든다.

법원 사이트는 프로그램 접속을 막아 사법연감 원문을 직접 읽을 수 없다. NABO 추계서가 사법연감을
옮겨 실은 표(예: '[표 3] 가정보호사건 처리 현황: 2019~2023')는 공개 문서이므로, 그 표의 행을
연도별 값으로 읽어 둔다. 각 행은 그 추계서의 회답일부터 쓸 수 있고(발의일 필터), 원출처(사법연감)와
인용 추계서·표 번호를 함께 남긴다.

  python3 -m backend.nabo_style.research.court_stats
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend.nabo_style.reference import _texts

OUT = Path(__file__).resolve().parents[1] / "data" / "court_stats.json"
# tables NABO copied from 사법연감: (indicator, title pattern, row name prefix)
TABLES = [("family_protection", r"가정보호사건 처리 현황", "가정보호사건")]
NUM = re.compile(r"^(?:\d[\d,]*|-|　|)$")


def parse_table(text: str, at: int) -> tuple[list[int], list[tuple[str, list[int | None]]], str]:
    """Years and rows of the flattened table that starts at `at` (PDF text: one cell per line)."""
    head = text[at:at + 200]
    y0, y1 = map(int, re.search(r"(20\d\d)\s*~\s*(20\d\d)", head).groups())
    years = list(range(y0, y1 + 1))
    lines = [x.strip() for x in text[at:at + 6000].split("\n")]
    # body starts after the year header line run
    start = next(i for i in range(len(lines) - len(years))
                 if lines[i:i + len(years)] == [str(y) for y in years])
    i, label, rows = start + len(years), [], []
    if lines[i] == "합계":
        i += 1
    while i < len(lines):
        if lines[i] and not NUM.match(lines[i]):
            label.append(lines[i])
            i += 1
            continue
        cells = lines[i:i + len(years) + 1]
        if len(cells) < len(years) or not label:
            break
        vals = [int(c.replace(",", "")) if re.match(r"\d", c) else (0 if c == "-" else None) for c in cells[:len(years)]]
        name = " ".join(label)
        rows.append((name, vals))
        i += len(years) + 1
        label = []
        if name.startswith("합계"):
            break
    return years, rows, "\n".join(lines[start:i])


def adds_up(years: list[int], rows: list) -> bool:
    """The rows must add up to the table's own 합계 row in every year, or the parse is wrong."""
    total = next((v for n, v in rows if n.startswith("합계")), None)
    if not total:
        return False
    body = [v for n, v in rows if not n.startswith("합계")]
    return all(sum(v[i] or 0 for v in body) == total[i] for i in range(len(years)) if total[i] is not None)


def _clean(name: str) -> str:
    name = re.sub(r"^보호 처분 ", "", name)
    return re.sub(r"\((?:[A-F]|[A-F]\+.*)\)$", "", name).strip()


def build() -> list[dict]:
    seen, out = set(), []
    for d in sorted(_texts(), key=lambda d: d["reply_date"]):
        t = d.get("text") or ""
        for indicator, pattern, prefix in TABLES:
            for m in re.finditer(pattern + r"\s*:\s*20\d\d\s*~\s*20\d\d", t):
                if "사법연감" not in t[m.start():m.start() + 200]:
                    continue
                years, rows, raw = parse_table(t, m.start())
                if not adds_up(years, rows):
                    print(f"  건너뜀 {d['bill_no']} {t[m.start():m.end()]}: 행 합이 합계와 다름(다른 표가 섞임)")
                    continue
                names: dict[str, int] = {}
                for name, vals in rows:
                    name = _clean(name)
                    names[name] = names.get(name, 0) + 1
                    if names[name] > 1:  # '기타' appears under 보호처분 and again under 처리 결과
                        name = f"{name}({names[name]})"
                    value = {str(y): v for y, v in zip(years, vals) if v is not None}
                    key = (indicator, name, json.dumps(value, sort_keys=True))
                    if key in seen or not value:
                        continue
                    seen.add(key)
                    table_no = re.search(r"\[표\s*\d+", t[max(0, m.start() - 10):m.start() + 5])
                    out.append(dict(
                        id=f"court:{indicator}:{name}:{d['bill_no']}", indicator=f"{indicator}:{name}",
                        name=f"{prefix} {'보호처분 ' if re.match(r'[1-8](·[1-8])?호', name) else ''}{name} 건수", category="사법통계", value=value, unit="건",
                        reference_year=years[-1], as_of=f"{years[-1]}-12-31",
                        publisher="법원행정처 「사법연감」",
                        document=f"{d['bill_no']} {d['bill_name']} 비용추계서 {d.get('estimate_no') or ''}".strip(),
                        locator=f"{(table_no.group(0) + ']') if table_no else '표'} {t[m.start():m.end()]} (자료: 대법원 사법연감)",
                        published_at=d["reply_date"], published_at_confirmed=True, url="",
                        grade="NABO 인용·공식 통계", update_cycle_years=1, supersedes=None,
                        learned_from_answer=True,
                        quote=f"{name} " + " ".join(f"{v:,}" if v else "-" for v in vals),
                        source_bill=d["bill_no"],
                        note="원 출처: 법원행정처 사법연감 / NABO 추계서 표에서 읽음"))
    return out


if __name__ == "__main__":
    rows = build()
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in rows:
        print(r["published_at"], r["source_bill"], r["name"], r["value"])
