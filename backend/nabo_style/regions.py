"""대상을 지역 목록으로 정한 법안의 대상자 수: 시군구 주민등록인구의 합(발의일 전에 공표된 최신 월말).

표는 research/sigungu_population.py가 미리 받아 둔다. 공표일은 행정안전부 규정(기준월 익월 1일, 주말이면 다음 평일)으로 본다.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data" / "sigungu_population.json"
SHORT = {"충청북도": "충북", "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남",
         "경상북도": "경북", "경상남도": "경남"}


@lru_cache(maxsize=1)
def _table() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {}


def _published(month: str) -> str:
    y, m = int(month[:4]), int(month[4:])
    d = date(y + (m == 12), m % 12 + 1, 1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


def _sido_names(sido: str) -> set[str]:
    return {sido, SHORT.get(sido, sido[:2])}


def _match(label: str, regions: dict) -> list[str]:
    """'강원 고성군'·'고성군(강원)'·'인천광역시 강화군' → codes. A bare name that exists in two 시도 stays ambiguous."""
    flat = re.sub(r"[\s()·,]", "", label)
    hits = [c for c, r in regions.items() if r["name"] in flat]
    if len(hits) > 1:
        hits = [c for c in hits if any(s in flat for s in _sido_names(regions[c]["sido"]))] or hits
    if len(hits) > 1:  # '중구' inside '서울중구' and also a longer name: keep the longest match
        longest = max(len(regions[c]["name"]) for c in hits)
        hits = [c for c in hits if len(regions[c]["name"]) == longest]
    return hits


def population(labels: list[str], cutoff: str) -> dict:
    """{'value', 'month', 'published', 'parts': [(label, name, n)], 'problems'} for the latest month public on cutoff."""
    t = _table()
    if not t:
        return dict(value=0, problems=["시군구 인구표가 없음(research/sigungu_population.py로 받기)"])
    regions, values = t["regions"], t["values"]
    series, problems = [], []
    for label in labels:
        hit = _match(label, regions)
        months = [set(values.get(c, {})) for c in hit]
        # one place under two codes over time (군위군: 경북 → 대구 2023.7) has disjoint months — join them
        if len(hit) > 1 and sum(map(len, months)) == len(set().union(*months)):
            hit = [hit]
        if len(hit) != 1:
            problems.append(f"'{label}' → " + ("시군구를 찾지 못함" if not hit else
                                              "여러 곳(" + ", ".join(f"{regions[c]['sido']} {regions[c]['name']}" for c in hit)
                                              + ") — 시도를 함께 적으세요"))
            continue
        codes = hit[0] if isinstance(hit[0], list) else hit
        merged = {m: n for c in codes for m, n in values.get(c, {}).items()}
        series.append((label, f"{regions[codes[-1]]['sido']} {regions[codes[-1]]['name']}", merged))
    public = sorted({m for *_, v in series for m in v if _published(m) <= cutoff})
    month = next((m for m in reversed(public) if all(m in v for *_, v in series)), None)
    if not month or not series:
        return dict(value=0, problems=problems + ["발의일 전에 공표된 월 값이 없음"])
    parts = [(label, name, v[month]) for label, name, v in series]
    return dict(value=sum(n for *_, n in parts), month=month, published=_published(month), parts=parts,
                problems=problems, source=t["source"], url=t["url"])
