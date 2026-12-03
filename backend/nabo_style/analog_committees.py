"""비슷한 기존 위원회의 실제 구성(시행령·법률 조문, 국회예산정책처가 인용한 구성)을 찾아 위원회 칸의 '실제자료'로 준다.

본문에 민간위원 수가 없으면 국회예산정책처는 비슷한 기존 위원회의 실제 구성을 가장 많이 빌린다(145건 중 38계열).
그 구성은 대개 공개된 시행령에서 셀 수 있다: 예) 제주특별자치도 지원위원회 실무위원회는 법률 정원 25명 이내,
시행령 제5조에 차관급 18명 + 부지사 1명이 위원으로 열거되어 있어 민간 위촉은 약 6명이다.

- SEEDS: 비교 대상이 될 기존 위원회와 그 근거 법령(발견할 때마다 추가해 쌓는다).
- data/guides/analog_quotes.json: 국회예산정책처 추계서가 인용한 기존 위원회 구성(회답일 = 공개일).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from backend.nabo_style import current_law

DIR = Path(__file__).resolve().parent / "data" / "guides"

# (위원회 이름, 소속, 종류 키워드, 법률, 시행령)
SEEDS = [
    ("제주특별자치도 지원위원회", "국무총리", "지역지원",
     "제주특별자치도 설치 및 국제자유도시 조성을 위한 특별법", "제주특별자치도 설치 및 국제자유도시 조성을 위한 특별법 시행령"),
    ("강원특별자치도 지원위원회", "국무총리", "지역지원", "강원특별자치도 설치 등에 관한 특별법", None),
    ("세종특별자치시지원위원회", "국무총리", "지역지원", "세종특별자치시 설치 등에 관한 특별법", None),
]
OFFICIAL = re.compile(r"(장관|차관|실장|차장|처장|청장|도지사|부지사|시장|교육감|총장|본부장|원장)$")
CAP = re.compile(r"(\S{0,20}위원회)는\s*위원장\s*1명을\s*포함(?:하여|한)\s*(?:(\d+)명\s*이상\s*)?(\d+)명\s*(?:이내|이하)")


def _articles(law: str | None, cutoff: str) -> tuple[dict, ...]:
    if not law:
        return ()
    try:
        v = current_law.version_at(law, cutoff)
        return current_law.articles(v["mst"], v["effective"]) if v else ()
    except Exception:  # noqa: BLE001 — the law service is optional context
        return ()


def _officials(text: str) -> list[str]:
    """Officials listed by title in '1. 기획재정부장관ㆍ교육부장관 … 및 법제처장 2. 제주특별자치도지사' items."""
    out = []
    for item in re.split(r"\s\d{1,2}\.\s", " " + text):
        if re.search(r"학식|경험|위촉하는 사람|추천하는 사람|전문가", item):
            continue
        for part in re.split(r"[ㆍ·,]|\s및\s", re.sub(r"\(.*?\)|<.*?>|이 경우.*", "", item)):
            p = part.strip().rstrip(".")
            if OFFICIAL.search(p):  # '법 제44조제2항에 따른 제주특별자치도의 부지사' → '부지사'
                out.append(p if len(p) <= 25 else p.split()[-1].split("의")[-1])
    return out


def _composition(name: str, law: str, decree: str | None, cutoff: str) -> list[dict]:
    caps = {}
    for a in _articles(law, cutoff):
        for m in CAP.finditer(a["text"]):
            body = "실무위원회" if "실무" in m.group(1) else "본위원회"
            caps.setdefault(body, dict(min=int(m.group(2)) if m.group(2) else None, max=int(m.group(3)),
                                       where=f"{law} {a['article']}"))
    out = []
    for a in _articles(decree, cutoff):
        title = a["title"] or ""
        if not re.search(r"구성", title) or not re.search(r"지원위원회|실무위원회|" + re.escape(name.replace(" ", "")[:6]), title.replace(" ", "")):
            continue
        body = "실무위원회" if "실무" in title else "본위원회"
        officials = _officials(a["text"])
        cap = caps.get(body)
        private = None if not cap else cap["max"] - len(officials) - (1 if body == "본위원회" else 0)
        out.append(dict(committee=name, body=body, cap=cap, officials=len(officials),
                        official_titles=officials[:6], private_est=private,
                        source=f"{decree} {a['article']}({a['title']})", text=a["text"][:500]))
    for body, cap in caps.items():
        if not any(o["body"] == body for o in out):
            out.append(dict(committee=name, body=body, cap=cap, officials=None, official_titles=[], private_est=None,
                            source=cap["where"], text="시행령 구성 조문을 찾지 못함(정원만 확인)"))
    return out


GENERIC = {"실무", "심의", "정책", "위원", "운영", "종합", "지원", "협의", "추진", "전문", "기본", "관리", "발전", "진흥"}


def _grams(s: str) -> set[str]:
    s = re.sub(r"[^가-힣]", "", s.replace("위원회", ""))
    return {s[i:i + 2] for i in range(len(s) - 1)} - GENERIC


MINISTRY = re.compile(r"(기획재정부|교육부|과학기술정보통신부|외교부|통일부|법무부|국방부|행정안전부|국가보훈부|문화체육관광부|"
                      r"농림축산식품부|산업통상자원부|산업통상부|보건복지부|기후에너지환경부|환경부|고용노동부|여성가족부|성평등가족부|"
                      r"국토교통부|해양수산부|중소벤처기업부|인사혁신처|식품의약품안전처|국가보훈처|금융위원회|공정거래위원회|"
                      r"국민권익위원회|개인정보보호위원회|원자력안전위원회|방송통신위원회|경찰청|소방청|산림청|특허청|질병관리청|해양경찰청)")


def _ministry(text: str) -> str:
    """가장 많이 나온 중앙행정기관 이름(없으면 빈 문자열) — 후보를 넓히는 데만 쓴다(판단은 AI가 한다)."""
    names = MINISTRY.findall(re.sub(r"\s+", "", text or ""))
    return max(set(names), key=names.count) if names else ""


def _bill_ministry(bill_no: str) -> str:
    from backend.nabo_style.committee_calc import _estimate_texts
    return _ministry(_estimate_texts().get(bill_no, ""))


def _quotes(operative: str, cutoff: str, k: int = 5, same: int = 2) -> list[dict]:
    """NABO-quoted compositions of committees whose names look like the bill's committees (published before cutoff).
    이름이 닮지 않아도 같은 부처 위원회를 빌린 인용은 same건까지 더한다 — 국회예산정책처는 같은 부처의 기존 심의위원회를
    기능이 똑같지 않아도 빌린다(고용노동부 과징금부과심의위원회 → 같은 부처 임금체불정보심의위원회 민간 7명)."""
    path = DIR / "analog_quotes.json"
    if not path.exists():
        return []
    names = set(re.findall(r"([가-힣]{2,20}위원회)", re.sub(r"\s+", "", operative)))
    want = set().union(*(_grams(n) for n in names)) if names else set()
    mine = _ministry(operative)
    scored, near = [], []
    for q in json.loads(path.read_text(encoding="utf-8")):
        if q.get("reply_date", "9") >= cutoff:
            continue
        score = len(want & (_grams(q["analog"]) | _grams(q["composition"])))
        if score >= 3:
            scored.append((score, q))
        elif mine and _bill_ministry(q["bill_no"]) == mine:
            near.append(dict(q, same_ministry=mine))
    near = sorted(near, key=lambda q: q["reply_date"], reverse=True)[:same]
    return [q for _, q in sorted(scored, key=lambda x: -x[0])[:k]] + near


def find(operative: str, cutoff: str, k: int = 4) -> list[dict]:
    """Seeds that look like the bill's committee (same 소속, same kind), with their actual composition at cutoff."""
    flat = re.sub(r"\s+", "", operative)
    kinds = {"지역지원"} if re.search(r"(특별자치|특례시|지방분권|자치도|자치시)[^.]{0,80}지원위원회|지원위원회[^.]{0,200}(특례시|자치도)", flat) else set()
    org = "국무총리" if "국무총리소속" in flat else ("대통령" if "대통령소속" in flat else "")
    hits = [s for s in SEEDS if (s[2] in kinds) and (not org or s[1] == org)][:k]
    out = []
    for name, _org, _kind, law, decree in hits:
        out += _composition(name, law, decree, cutoff)
    return out


def prompt_block(operative: str, cutoff: str) -> str:
    rows = find(operative, cutoff)
    lines = []
    for r in rows:
        cap = r["cap"]
        cap_s = f"정원 {cap['min']}~{cap['max']}명" if cap and cap["min"] else (f"정원 {cap['max']}명 이내" if cap else "정원 미확인")
        est = f", 열거된 공무원 위원 {r['officials']}명({'·'.join(r['official_titles'][:4])} 등)" if r["officials"] else ""
        priv = f" → 민간(위촉) 약 {r['private_est']}명 = 정원 − 공무원{' − 위원장' if r['body'] == '본위원회' else ''}" \
            if r["private_est"] is not None else ""
        lines.append(f"- [법령] {r['committee']} {r['body']}: {cap_s}{est}{priv} — 출처 {r['source']}")
    for q in _quotes(operative, cutoff):
        tag = f"국회예산정책처 인용·같은 부처({q['same_ministry']})" if q.get("same_ministry") else "국회예산정책처 인용"
        lines.append(f"- [{tag}] {q['analog']}: {q['composition']} — 출처 {q['bill_no']}({q['reply_date']}) “{q['quote'][:90]}”")
    return "\n".join(lines) or "(비슷한 기존 위원회 자료 없음)"
