"""법안이 고치는 법률의 '발의일 당시' 현행 조문을 가져와, 요인마다 관련된 현행 조문을 붙인다.

국회예산정책처 담당자는 '이미 하고 있는 제도인가'를 현행법과 예산 자료로 확인한다
(예: 2220217 응급이송통합관리시스템 → 현행 제15조 응급의료정보통신망이 이미 있어 순증 특정 불가, 3호).
법안 문구만 보는 AI는 이 단계를 못 하므로, 현행 조문을 코드가 찾아 붙인다.

- 출처: 국가법령정보 공동활용 API (law.go.kr DRF). NABO_LAW_OC 환경변수(미설정 시 공개 시험값 'test').
- 버전: 발의일 이전에 시행된 가장 최근 버전(시행예정·이후 개정은 쓰지 않음).
- 캐시: generated/nabo_style/laws/
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from functools import lru_cache

from backend.erce_web.config import GENERATED_DIR
from backend.nabo_style.precedents import _grams

API = "https://www.law.go.kr/DRF"
CACHE = GENERATED_DIR / "nabo_style" / "laws"
UA = {"User-Agent": "Mozilla/5.0 (cost-estimate research)"}


def _oc() -> str:
    return os.getenv("NABO_LAW_OC", "test")


class LawServiceRefused(RuntimeError):
    """law.go.kr answered with an error (e.g. OC 미등록 IP) instead of data — never cached."""


def _get(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as res:
        data = json.loads(res.read().decode("utf-8"))
    if isinstance(data, dict) and "result" in data and "msg" in data:
        raise LawServiceRefused(f"{data['result']} {data['msg']} (NABO_LAW_OC 확인)")
    return data


def target_law(bill_name: str) -> str:
    """'응급의료에 관한 법률 일부개정법률안' → '응급의료에 관한 법률'. 제정안·폐지안은 고칠 현행법이 없다."""
    name = re.sub(r"\s+", " ", bill_name or "").strip()
    m = re.match(r"(.+?)\s*(일부개정법률안|전부개정법률안)$", name)
    return m.group(1).strip() if m else ""


def _flat(s: str) -> str:
    # 법안 제목은 '·'(U+00B7), 법령명은 'ㆍ'(U+318D)를 써서 — 그대로 찾으면 옛 법령명의 2012년판이 잡힌다
    return re.sub(r"[·・•‧]", "ㆍ", re.sub(r"\s+", "", s or ""))


@lru_cache(maxsize=512)
def version_at(law: str, cutoff: str) -> dict | None:
    """The version of `law` in force on `cutoff` (YYYY-MM-DD): latest 시행일자 ≤ cutoff among promulgated versions."""
    CACHE.mkdir(parents=True, exist_ok=True)
    idx = CACHE / f"versions_{_flat(law)}.json"
    if idx.exists():
        rows = json.loads(idx.read_text(encoding="utf-8"))
    else:
        found = []
        for page in range(1, 11):  # nw=1,2,3: 연혁·시행예정·현행 all — the default lists only current versions
            q = urllib.parse.urlencode(dict(OC=_oc(), target="eflaw", type="JSON", query=re.sub(r"[·・•‧]", "ㆍ", law), display=100,
                                            nw="1,2,3", page=page))
            got = _get(f"{API}/lawSearch.do?{q}").get("LawSearch", {})
            batch = got.get("law") or []
            found += batch if isinstance(batch, list) else [batch]
            if page * 100 >= int(got.get("totalCnt") or 0):
                break
        rows = [dict(mst=x.get("법령일련번호"), effective=x.get("시행일자"), promulgated=x.get("공포일자"),
                     status=x.get("현행연혁코드"), name=x.get("법령명한글"))
                for x in found if _flat(x.get("법령명한글")) == _flat(law)]
        if rows:  # an empty answer may be a passing fault; ask again next time instead of freezing it
            idx.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    day = cutoff.replace("-", "")
    ok = [r for r in rows if r["effective"] and r["effective"] <= day and (r["promulgated"] or "0") <= day]
    return max(ok, key=lambda r: r["effective"]) if ok else None


def pending_at(law: str, cutoff: str) -> dict | None:
    """A version already promulgated on `cutoff` that takes effect later (시행 예정): the law the payment years run under.
    Call after version_at, which fills the version index."""
    idx = CACHE / f"versions_{_flat(law)}.json"
    if not idx.exists():
        return None
    day = cutoff.replace("-", "")
    rows = json.loads(idx.read_text(encoding="utf-8"))
    # a version's text is the law as in force on its 시행일, folding in every amendment promulgated by then — so a
    # version taking effect on or after the first amendment promulgated after the cutoff would leak that amendment
    leak = min((r["effective"] for r in rows if r["effective"] and (r["promulgated"] or "0") > day), default="99999999")
    later = [r for r in rows if r["effective"] and day < r["effective"] < leak and r["promulgated"] and r["promulgated"] <= day]
    return max(later, key=lambda r: r["effective"]) if later else None


def _text(node) -> str:
    """Flatten 조문 → 항 → 호 → 목 into one string."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return " ".join(_text(n) for n in node)
    parts = [node.get(k, "") for k in ("조문내용", "항내용", "호내용", "목내용") if isinstance(node.get(k), str)]
    for k in ("항", "호", "목"):
        parts.append(_text(node.get(k)))
    return " ".join(p for p in parts if p)


@lru_cache(maxsize=256)
def articles(mst: str, effective: str = "") -> tuple[dict, ...]:
    """조문 of one version. One MST can carry several 시행일 (공포 즉시 + 몇 달 뒤): without `effective` the
    service returns the last stage, so a provision not yet in force on the 발의일 would leak in — pass the
    version's 시행일자 (version_at gives it) to get the text as it stood then."""
    path = CACHE / (f"{mst}_{effective}.json" if effective else f"{mst}.json")
    if path.exists():
        return tuple(json.loads(path.read_text(encoding="utf-8")))
    q = urllib.parse.urlencode(dict(OC=_oc(), target="eflaw", MST=mst, efYd=effective, type="JSON") if effective
                               else dict(OC=_oc(), target="law", MST=mst, type="JSON"))
    units = _get(f"{API}/lawService.do?{q}").get("법령", {}).get("조문", {}).get("조문단위") or []
    units = units if isinstance(units, list) else [units]
    out = []
    for u in units:
        if u.get("조문여부") != "조문":
            continue
        no = f"제{u.get('조문번호')}조" + (f"의{u['조문가지번호']}" if u.get("조문가지번호") else "")
        title = re.sub(r"^제\d+조(의\d+)?\(([^)]*)\).*", r"\2", u.get("조문내용", "").strip()) if "(" in u.get("조문내용", "") else ""
        out.append(dict(article=no, title=u.get("조문제목") or title, text=re.sub(r"\s+", " ", _text(u))[:1200]))
    if out:
        path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return tuple(out)


def for_bill(bill_name: str, cutoff: str) -> dict | None:
    law = target_law(bill_name)
    if not law:
        return None
    try:
        v = version_at(law, cutoff)
        if not v:
            return None
        out = dict(law=law, effective=v["effective"], mst=v["mst"], articles=list(articles(v["mst"], v["effective"])))
        if (p := pending_at(law, cutoff)) and p["mst"] != v["mst"]:
            now = {a["article"]: a["text"] for a in out["articles"]}
            changed = [a for a in articles(p["mst"], p["effective"]) if now.get(a["article"]) != a["text"]]
            out["pending"] = dict(effective=p["effective"], promulgated=p["promulgated"], articles=changed)
        return out
    except Exception:  # noqa: BLE001 — the law service is optional context
        return None


GENERIC = re.compile(r"^(목적|정의|벌칙|과태료|양벌규정|시행일)")
# the same function under different names: a new '통합관리시스템' vs the existing '응급의료정보통신망'
FUNCTIONS = {
    "정보시스템": r"시스템|정보통신망|정보망|전산|데이터베이스|정보체계|플랫폼|통합관리",
    "위원회": r"위원회|협의회|심의회|협의체",
    "전담기관": r"센터|전담기관|지원기관|진흥원|공단",
    "계획": r"기본계획|종합계획|시행계획|실행계획",
    "조사": r"실태조사|조사|통계",
    "교육·홍보": r"교육|훈련|홍보|인식개선",
    "급여·지원": r"수당|급여|지원금|보조|지급|지원",
}


def _functions(text: str) -> set[str]:
    return {k for k, pat in FUNCTIONS.items() if re.search(pat, text or "")}


def related(law: dict | None, candidate: dict, k: int = 3) -> list[dict]:
    """Current articles a candidate touches: the article it amends, plus the most similar existing duties."""
    if not law:
        return []
    arts = law["articles"]
    same = [a for a in arts if a["article"] == candidate["article"]]
    g = _grams(candidate.get("title", "") + candidate.get("text", ""))
    funcs = _functions(candidate.get("title", "") + candidate.get("text", "")[:120]) - {"급여·지원"}
    scored = []
    for a in arts:
        if a in same or GENERIC.match(a["title"] or ""):
            continue
        ag = _grams(a["title"] + a["text"][:400])
        sim = len(g & ag) / max(1, len(g)) if ag else 0.0
        if funcs & _functions(a["title"]):  # an existing article for the same function (by its title)
            sim += 0.5
        scored.append((sim, a))
    scored.sort(key=lambda z: -z[0])
    return same + [a for s, a in scored[:k] if s >= 0.25]


def prompt_block(law: dict | None, cands: list[dict]) -> str:
    if not law:
        return "(현행법 없음 — 제정안이거나 조회 실패)"
    lines = [f"「{law['law']}」 (시행 {law['effective']} 버전, 발의일 당시 현행)"]
    for c in cands:
        rel = related(law, c)
        if not rel:
            continue
        lines.append(f"- 후보 {c['article']}({c['title'] or c['kind']}) 관련 현행 조문:")
        lines += [f"    · {a['article']}({a['title']}) {a['text'][:220]}" for a in rel]
    if (p := law.get("pending")) and p["articles"]:
        # 국회예산정책처는 지급연도에 시행되는 법을 현행으로 봄(발의 전 공포·발의 후 시행된 배우자출산휴가 20일 등)
        lines.append(f"※ 발의일 전에 공포되어 {p['effective']}부터 시행되는 개정판이 있습니다. 지급연도가 그 이후면 아래 조문을 현행으로 보고 "
                     "늘어나는 부분(차액)을 계산하세요:")
        lines += [f"    · {a['article']}({a['title']}) {a['text'][:300]}" for a in p["articles"][:12]]
    return "\n".join(lines)
