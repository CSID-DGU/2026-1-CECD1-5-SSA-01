"""시행령에 적힌 급여 단가(보훈 수당·보상금 조문과 별표, 부모급여)를 법령정보센터 연혁본에서 받아 기준단가표에 채운다.

NABO는 참전명예수당·보상금 추계에서 해마다 오른 시행령 금액의 최근 5년 연평균 증가율(7.0%)로 단가를
연장하고(2206065·2205638), '보상금 최고금액'은 별표 4 상이등급 1급1항으로 본다(2205810).
연도마다 그해 7월 1일에 시행 중인 판의 금액을 한 행으로 두고, 그 판의 시행일을 공개일로 둔다.
있는 행은 덮어쓰지 않는다. 추계 중에는 부르지 않는다.

  NABO_LAW_OC=… python3 -m backend.nabo_style.research.veterans_amounts
"""
from __future__ import annotations

import json
from datetime import date
import re
import urllib.parse
import urllib.request

from backend.nabo_style import current_law
from backend.nabo_style.ledger import LEDGER
from backend.nabo_style.support_amounts import won_list

YEARS = range(2019, 2027)
HONOR = "참전유공자 예우 및 단체설립에 관한 법률 시행령"
MERIT = "국가유공자 등 예우 및 지원에 관한 법률 시행령"
CHILD = "아동수당법 시행령"  # 부모급여(2세 미만 추가 지급액): 2023.9.14 판이 2024년 금액(0세 100만·1세 50만원)을 정함


def _tables(mst: str) -> dict[str, str]:
    """별표 title → flattened text of one decree version."""
    q = urllib.parse.urlencode(dict(OC=current_law._oc(), target="law", MST=mst, type="XML"))
    with urllib.request.urlopen(urllib.request.Request(f"{current_law.API}/lawService.do?{q}", headers=current_law.UA),
                                timeout=60) as res:
        xml = res.read().decode("utf-8")
    if "사용자 정보 검증에 실패" in xml:
        raise current_law.LawServiceRefused("법령정보센터가 조회를 거부함(등록되지 않은 IP) — NABO_LAW_OC 확인")
    out = {}
    for unit in re.findall(r"<별표단위.*?</별표단위>", xml, re.S):
        title = re.search(r"<별표제목>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</별표제목>", unit, re.S)
        body = re.search(r"<별표내용>(.*?)</별표내용>", unit, re.S)
        if title and body:
            text = re.sub(r"<!\[CDATA\[|\]\]>", "", body.group(1))
            out[title.group(1).strip()] = re.sub(r"[\s│┌┐└┘├┤┬┴┼─]+", " ", text)
    return out


def _thousand(text: str, pattern: str) -> int | None:
    m = re.search(pattern, text)
    return int(m.group(1).replace(",", "")) * 1000 if m else None


# (지표, 이름, 별표 제목 앞부분, 금액 패턴(천원), 위치)
MERIT_ITEMS = [
    ("merit_comp_top", "국가유공자 보상금 최고액(상이등급 1급1항, 월)", "보상금 지급 구분표",
     r"1급 ?1항 ([\d,]+)", "[별표 4] 보상금 지급 구분표 1. 상이등급 1급 1항"),
    ("merit_comp_bereaved_spouse", "전몰·순직군경 유족 보상금(배우자, 월)", "보상금 지급 구분표",
     r"전몰군경 및 순직군경의 유족 1\) 배우자 ([\d,]+)", "[별표 4] 보상금 지급 구분표 3.가.1) 배우자"),
    ("war_child_allowance_none", "6·25전몰군경자녀수당 기본급(유족이 보상금을 전혀 받지 못한 경우, 월)", "6ㆍ25전몰군경자녀수당",
     r"1\.[^.]*?기본급: ?([\d,]+)천원", "[별표 5의5] 1호 기본급"),
    ("war_child_allowance_after1998", "6·25전몰군경자녀수당 기본급(1998.1.1 이후 보상금 수급권 소멸, 월)", "6ㆍ25전몰군경자녀수당",
     r"4\.[^.]*?기본급: ?([\d,]+)천원", "[별표 5의5] 4호 기본급"),
]


def _versions(law: str) -> list[dict]:
    """Promulgated versions in force from 2018 to today, oldest first."""
    current_law.version_at(law, f"{date.today()}")  # fills the version index
    rows = json.loads((current_law.CACHE / f"versions_{current_law._flat(law)}.json").read_text(encoding="utf-8"))
    today = f"{date.today():%Y%m%d}"
    return sorted((v for v in rows if "20180101" <= (v["effective"] or "") <= today), key=lambda v: v["effective"])


def _series(law: str, read) -> dict[str, list[tuple[dict, int]]]:
    """indicator → [(version, won)] for every version, from `read(version) → {indicator: won}`."""
    out: dict[str, list] = {}
    for v in _versions(law):
        for key, won in read(v).items():
            out.setdefault(key, []).append((v, won))
    return out


def _honor(v: dict) -> dict:
    hit = next((a for a in current_law.articles(v["mst"], v["effective"]) if a["article"] == "제7조"), None)
    amounts = won_list(hit["text"]) if hit else []
    return {"veterans_honor_allowance": amounts[0]} if amounts else {}


def _merit(v: dict) -> dict:
    tables = _tables(v["mst"])
    out = {}
    for key, _, title, pat, _ in MERIT_ITEMS:
        text = next((t for k, t in tables.items() if k.startswith(title)), "")
        if won := _thousand(text, pat):
            out[key] = won
    return out


def _parent(v: dict) -> dict:
    hit = next((a for a in current_law.articles(v["mst"], v["effective"]) if a["article"] == "제2조"), None)
    amounts = won_list(hit["text"]) if hit else []
    return dict(parent_benefit_age0=amounts[0], parent_benefit_age1=amounts[1]) if len(amounts) >= 2 else {}


def rows() -> list[dict]:
    """One row per year: the amount in force on July 1, public since the first version that carried it."""
    names = {"veterans_honor_allowance": ("참전명예수당 월 지급액", HONOR, f"{HONOR} 제7조")}
    names |= {k: (n, MERIT, f"{MERIT} {w}") for k, n, _, _, w in MERIT_ITEMS}
    names |= {"parent_benefit_age0": ("부모급여(0세, 월)", CHILD, f"{CHILD} 제2조제1호"),
              "parent_benefit_age1": ("부모급여(1세, 월)", CHILD, f"{CHILD} 제2조제2호")}
    out = []
    for law, read, first in ((HONOR, _honor, 0), (MERIT, _merit, 0), (CHILD, _parent, 2024)):
        for key, seq in _series(law, read).items():
            for y in (y for y in YEARS if y >= first):
                live = [i for i, (v, _) in enumerate(seq) if v["effective"] <= f"{y}0701"]
                if not live:
                    continue
                i = live[-1]
                while i > 0 and seq[i - 1][1] == seq[live[-1]][1]:
                    i -= 1
                name, lname, where = names[key]
                out.append(_row(key, name, y, seq[live[-1]][1], seq[i][0], seq[live[-1]][0], lname, where))
    return out


def _row(key: str, name: str, year: int, won: int, first: dict, version: dict, law: str, locator: str) -> dict:
    eff, since = version["effective"], first["effective"]
    return dict(id=f"{key}:{year}", indicator=key, name=name, category="급여단가", value=won, unit="원/월",
                reference_year=year, publisher="법제처(국가법령정보센터)", document=f"「{law}」",
                locator=f"{locator} ({eff[:4]}.{eff[4:6]}.{eff[6:]} 시행본)",
                published_at=f"{since[:4]}-{since[4:6]}-{since[6:]}",
                published_at_confirmed=True,
                url=f"https://www.law.go.kr/DRF/lawService.do?OC=test&target=law&MST={version['mst']}&type=XML",
                grade="법령·고시", update_cycle_years=1, learned_from_answer=False,
                note=f"{year}년 7월 1일 시행 중인 판의 금액. 이 금액이 처음 실린 판의 시행일을 공개일로 둠. 법령정보센터 연혁본 원문에서 읽음.")


def main() -> None:
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    have = {r["id"] for r in ledger}
    new = [r for r in rows() if r["id"] not in have]
    ledger += new
    LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for r in new:
        print(r["id"], f"{r['value']:,}", r["published_at"])
    print(f"{len(new)}행 추가")


if __name__ == "__main__":
    main()
