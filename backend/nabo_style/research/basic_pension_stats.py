"""보건복지부 「통계로 본 OOOO년 기초연금」에서 수급자·국비 비율 시계열을 기준단가표에 채운다.

판마다(연 1회) 그 판의 게시일을 공개일로 두고 같은 지표의 이전 판을 대체한다.
추계 중에는 부르지 않는다. 미리 받아 두고, 추계는 원장만 본다.

  python3 -m backend.nabo_style.research.basic_pension_stats <PDF 받을 빈 폴더>
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import fitz
import requests

from backend.nabo_style.ledger import LEDGER

VIEW_URL = "https://www.mohw.go.kr/board.es?mid=a10411010100&bid=0019&act=view&list_no={}"
FILE_URL = "https://www.mohw.go.kr/boardDownload.es?bid=0019&list_no={}&seq=1"
# (통계 기준연도, 게시글 번호, 게시일) — 게시일은 보건복지부 게시판 등록일
EDITIONS = [(2020, 368592, "2021-11-26"), (2021, 373312, "2022-10-21"), (2022, 378583, "2023-10-18"),
            (2023, 1483858, "2024-12-06"), (2024, 1488507, "2026-01-05")]
OWNED = "basic_pension_"
RECIPIENT_COLS = [  # 가구유형별 수급자 현황 표의 열 순서
    ("elderly_pop", "65세 이상 노인인구(기초연금 통계)", "명"), ("recipients_total", "기초연금 수급자 수(계)", "명"),
    ("recipients_single", "기초연금 수급자 수(단독가구)", "명"), ("recipients_couple", "기초연금 수급자 수(부부가구 소계)", "명"),
    ("recipients_couple_one", "기초연금 수급자 수(부부가구 1인 수급)", "명"),
    ("recipients_couple_two", "기초연금 수급자 수(부부가구 2인 수급, 부부감액 대상)", "명"),
    ("receipt_rate", "기초연금 수급률(65세 이상 대비)", "%")]
SHARES = {"single": "기초연금 단독가구 수급자", "couple_one": "기초연금 부부가구 1인 수급자",
          "couple_two": "기초연금 부부 2인 수급자(부부감액 대상)"}
EXTRA = {"share_couple_two": " · 검색어: 부부 동시 수급자 비율·65세 이상 대비 · 수급자 수 ÷ 65세 이상 노인인구로 코드가 계산",
         "share_single": " · 수급자 수 ÷ 65세 이상 노인인구로 코드가 계산",
         "share_couple_one": " · 수급자 수 ÷ 65세 이상 노인인구로 코드가 계산",
         "recipients_couple_two": " · 검색어: 부부 동시 수급자·부부감액", "receipt_rate": " · 검색어: 소득하위 70%",
         "national_share": " · 검색어: 국고보조율·국가부담"}


def _num(tok: str) -> float:
    return float(tok.replace(",", ""))


def _year_rows(text: str, width: int) -> dict[str, list[str]]:
    toks, out = text.split(), {}
    for i, tok in enumerate(toks):
        m = re.fullmatch(r"(20\d\d)년", tok)
        if m and m.group(1) not in out:
            vals = [t for t in toks[i + 1:i + 1 + width * 3] if re.fullmatch(r"[\d,]+(\.\d+)?", t)][:width]
            if len(vals) == width:
                out[m.group(1)] = vals
    return out


def parse(pdf: Path) -> tuple[dict, dict, int, int]:
    doc = fitz.open(pdf)
    recip = share = None
    for i in range(5, 25):
        t = doc[i].get_text()
        if recip is None and "가구유형별 수급자 현황" in t and "2인" in t:
            recip, recip_page = _year_rows(t, 7), i + 1
        if share is None and "소요예산" in t and "국비" in t and "총 예산" in t:
            share = {y: v[2] for y, v in _year_rows(t.replace("(", " ").replace(")", " "), 5).items()}
            share_page = i + 1
    return recip, share, recip_page, share_page


def rows(folder: Path) -> list[dict]:
    out, prev = [], {}
    for year, list_no, posted in EDITIONS:
        pdf = folder / f"basic_pension_{year}.pdf"
        if not pdf.exists():
            pdf.write_bytes(requests.get(FILE_URL.format(list_no), timeout=120).content)
        recip, share, rp, sp = parse(pdf)
        series = {key: {y: _num(v[j]) for y, v in sorted(recip.items())} for j, (key, _n, _u) in enumerate(RECIPIENT_COLS)}
        series["national_share"] = {y: _num(v) for y, v in sorted(share.items())}
        # 65세 이상 인구 대비 유형별 수급자 비율: 장래인구추계 65세 이상 × 이 비율로 추계연도 인원을 센다
        for key, label in SHARES.items():
            series[f"share_{key}"] = {y: round(n / series["elderly_pop"][y] * 100, 3)
                                      for y, n in series[f"recipients_{key}"].items()}
        labels = {k: (n, u, rp) for k, n, u in RECIPIENT_COLS} | {
            "national_share": ("기초연금 국비 부담 비율(전국, 확정내시 기준)", "%", sp)} | {
            f"share_{k}": (f"65세 이상 인구 대비 {lab} 비율", "%", rp) for k, lab in SHARES.items()}
        for key, values in series.items():
            name, unit, page = labels[key]
            values = {y: (int(v) if unit == "명" else v) for y, v in values.items()}
            rid = f"basic_pension_{key}:{year}"
            out.append(dict(
                id=rid, indicator=f"basic_pension_{key}", name=name, category="복지", value=values, unit=unit,
                reference_year=year, as_of=f"{year}-12-31", publisher="보건복지부",
                document=f"통계로 본 {year}년 기초연금", locator=f"{page}쪽 · "
                + ("가구유형별 수급자 현황(각 연도 12월 기준)" if key != "national_share" else "소요예산(국비 비율)"),
                published_at=posted, published_at_confirmed=True, url=VIEW_URL.format(list_no), grade="공식 통계",
                update_cycle_years=1, supersedes=prev.get(key), learned_from_answer=False,
                note="보건복지부 게시판 PDF에서 코드가 표를 읽어 적재 · 공개일은 게시판 등록일" + EXTRA.get(key, "")))
            prev[key] = rid
    return out


def main() -> None:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    new = rows(folder)
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    kept = [r for r in ledger if not r["indicator"].startswith((OWNED + "recipients", OWNED + "share_"))
            and r["indicator"] not in {f"basic_pension_{k}" for k in ("elderly_pop", "receipt_rate", "national_share")}]
    LEDGER.write_text(json.dumps(kept + new, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"기초연금 통계 행 {len(new)} → ledger {len(kept) + len(new)} rows")


if __name__ == "__main__":
    main()
