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
    # 조문 전문을 둔다(예전 캐시는 1,200자에서 잘라 긴 조문 뒤쪽 항의 정수·상한이 빠졌다 — 파일 이름을 바꿔 새로 받는다)
    path = CACHE / (f"{mst}_{effective}_full.json" if effective else f"{mst}_full.json")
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
        out.append(dict(article=no, title=u.get("조문제목") or title, text=re.sub(r"\s+", " ", _text(u))))
    if out:
        path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return tuple(out)


def for_bill(bill_name: str, cutoff: str) -> dict | None:
    return lookup(bill_name, cutoff)[0]


def lookup(bill_name: str, cutoff: str) -> tuple[dict | None, str]:
    """현행법 조문과 조회 상태: "ok" · "none"(제정안 등 고칠 현행법이 없음) · "failed"(고칠 법이 있는데 조회 실패).
    실패를 '현행법 없음'과 섞으면 이미 있는 의무·조직·사업을 새로 셀 수 있다(2220088 전부개정안) — 상태를 함께 돌려준다."""
    if not target_law(bill_name):
        return None, "none"
    law = _fetch(bill_name, cutoff)
    return law, "ok" if law else "failed"


def warning(bill_name: str, status: str) -> str:
    """조회 실패를 분석관 화면에 드러내는 문구(성공·제정안이면 빈 문자열)."""
    if status != "failed":
        return ""
    whole = "전부개정안이라 현행 조문과 맞대 보는 것이 판정의 출발점인데 " if "전부개정" in (bill_name or "") else ""
    return (f"현행법 조회 실패 — 「{target_law(bill_name)}」 현행 조문을 확인하지 못했어요. {whole}"
            "현행에 이미 있는 의무·조직·사업을 새로 셌을 수 있으니 추계 요인마다 현행 조문을 확인해 주세요.")


def _fetch(bill_name: str, cutoff: str) -> dict | None:
    law = target_law(bill_name)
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


FEE = re.compile(r"수수료|사용료|이용료|입장료|관람료|요금")


def fee_articles(bill_name: str, cutoff: str) -> list[dict]:
    """하위법령(시행령·시행규칙)의 수수료·사용료 조문(발의일 당시 시행본). 법률은 '부령으로 정하는 수수료'라고만
    두고 건당 금액은 하위법령에 있어, 수수료 면제·폐지 의안은 이 금액 × 건수로 추계한다(주민등록 등·초본 400원 등)."""
    law = target_law(bill_name)
    out = []
    for sub in ((f"{law} 시행령", f"{law} 시행규칙") if law else ()):
        try:
            v = version_at(sub, cutoff)
            if v:
                out += [dict(a, law=sub, effective=v["effective"]) for a in articles(v["mst"], v["effective"])
                        if FEE.search(a["title"] or "")]
        except Exception:  # noqa: BLE001 — optional context, like for_bill
            continue
    return out


def fee_block(bill_name: str, cutoff: str) -> str:
    arts = fee_articles(bill_name, cutoff)
    if not arts:
        return ""
    day = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:]}"  # noqa: E731
    return ("\n\n## 현행 하위법령의 수수료·사용료 조문(발의일 당시 시행본)\n"
            "건당 수수료처럼 법령이 정한 금액은 여기서 가져옵니다: source에 법령명·조문, quote에 금액이 적힌 구절 그대로, "
            "published_at에 그 시행일을 적습니다(부처 자료가 아님). 건수·징수 실적처럼 법령에 없는 값만 부처 자료로 둡니다.\n"
            + "\n".join(f"- 「{a['law']}」 {a['article']}({a['title']}) [시행 {day(a['effective'])}] {a['text']}" for a in arts))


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


AMENDED_EACH, AMENDED_ALL = 3000, 12000


def amended(law: dict | None, arts: list[str]) -> list[dict]:
    """의안이 고치는 조의 현행 전문(발의일 당시). 후보 조문(글자 패턴)이 못 잡은 조도 개정 지시문에 나오면 싣는다 —
    바뀌지 않는 항의 현행 정수·인원 상한·기간처럼 금액에 들어갈 값이 여기 있다."""
    if not law:
        return []
    by = {a["article"]: a for a in law["articles"]}
    out, size = [], 0
    for no in dict.fromkeys(arts):
        a = by.get(no)
        if not a or size >= AMENDED_ALL:
            continue
        text = a["text"][:AMENDED_EACH]
        size += len(text)
        out.append(dict(article=a["article"], title=a["title"], text=text))
    return out


AMENDED_HEAD = ("이 의안이 고치는 조의 현행 전문입니다(발의일 당시 시행본). 개정 지시문이 바꾸지 않는 항의 현행 정수·인원 상한·"
                "기간·금액도 여기 있습니다. 이 값을 쓰면 근거를 '현행 「법령명」 제N조'로 적고 숫자가 적힌 구절을 그대로 인용합니다.")


def amended_block(cl: dict | None) -> str:
    """뒤 단계(사실 확인·방법·설계)에 싣는 현행 전문 — 판정 단계가 저장한 decision['current_law']에서 꺼낸다."""
    arts = (cl or {}).get("amended") or []
    if not arts:
        return ""
    return (f"\n\n=== 현행 「{cl['law']}」 중 이 의안이 고치는 조 (시행 {cl['effective']} 버전) ===\n{AMENDED_HEAD}\n"
            + "\n".join(f"- {a['article']}({a['title']}) {a['text']}" for a in arts))


def amended_text(cl: dict | None) -> str:
    """인용 검증용: 뒤 단계가 현행 조문을 근거로 든 문장이 실제 현행 전문에 있는지 본다."""
    return " ".join(a["text"] for a in (cl or {}).get("amended") or [])


def prompt_block(law: dict | None, cands: list[dict], status: str = "", arts: list[str] = ()) -> str:
    if not law and status == "failed":
        return ("(현행법 조회 실패 — 고칠 현행법은 있는데 조문을 받아 오지 못했습니다. 현행에 같은 조문·기존 조직·기존 사업이 있는지 "
                "이 칸으로는 알 수 없습니다. 그 사실에 기대는 판정은 의안의 신·구조문대비표·제안이유로 확인하고, 거기서도 확인되지 않으면 "
                "새 의무로 세지 말고 agency_data=true로 두며 reason에 '현행법 확인 필요'를 적으세요.)")
    if not law:
        return "(현행법 없음 — 제정안이거나 고칠 현행법이 없음)"
    lines = [f"「{law['law']}」 (시행 {law['effective']} 버전, 발의일 당시 현행)"]
    full = amended(law, list(arts))
    if full:
        lines.append(AMENDED_HEAD)
        lines += [f"- {a['article']}({a['title']}) {a['text']}" for a in full]
    shown = {a["article"] for a in full}
    for c in cands:
        rel = [a for a in related(law, c) if a["article"] not in shown]
        if not rel:
            continue
        lines.append(f"- 후보 {c['article']}({c['title'] or c['kind']})와 비슷한 현행 조문:")
        lines += [f"    · {a['article']}({a['title']}) {a['text'][:220]}" for a in rel]
    if (p := law.get("pending")) and p["articles"]:
        # 국회예산정책처는 지급연도에 시행되는 법을 현행으로 봄(발의 전 공포·발의 후 시행된 배우자출산휴가 20일 등)
        lines.append(f"※ 발의일 전에 공포되어 {p['effective']}부터 시행되는 개정판이 있습니다. 지급연도가 그 이후면 아래 조문을 현행으로 보고 "
                     "늘어나는 부분(차액)을 계산하세요:")
        lines += [f"    · {a['article']}({a['title']}) {a['text'][:300]}" for a in p["articles"][:12]]
    return "\n".join(lines)
