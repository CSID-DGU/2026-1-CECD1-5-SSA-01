"""기준정보 원장: versioned, citable unit prices and reference values.

Modelled on how NABO and council budget offices keep "단가 및 기준정보":
each row names the indicator, its reference year, the exact document and
locator (고시번호, 쪽·표), when it became public, and how often it is renewed.
Rows are never overwritten; a new value is a new row that supersedes the old.
NABO forecast series mined from earlier estimates are exposed through the same
lookup so every number answers "몇 년도, 어디 근거인가".

  python3 -m backend.nabo_style.ledger list
  python3 -m backend.nabo_style.ledger show resident_population --cutoff 2024-06-18
  python3 -m backend.nabo_style.ledger sql "select year, value, published_at from facts where indicator like 'birth_order_share_second%'"
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

from backend.nabo_style.reference import forecast

LEDGER = Path(__file__).with_name("data") / "reference_ledger.json"
FORECASTS = {"civil_wage_growth": "공무원임금 평균상승률", "employer_rate": "공무원 기관부담금요율",
             "asset_per_person": "정부기관 1인당 자산취득비", "cpi": "소비자물가상승률",
             "nominal_wage_growth": "명목임금상승률"}


def rows() -> list[dict]:
    data = json.loads(LEDGER.read_text(encoding="utf-8"))
    ids = [r["id"] for r in data]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate ledger id")
    return data


ERCE_DB = Path(__file__).resolve().parents[1] / "generated/erce_variable_evidence.sqlite3"
_ERCE_GRADE = {"official_standard": "공식(법령·통계)", "precedent_assumption": "선례·기준정보",
               "calculated_estimate": "계산값", "target_current_actual": "대상사업 실적"}


def erce_rows() -> list[dict]:
    """Read-only view of ERCE evidence in ledger shape; bill-only rows are left out.

    ERCE's available_at often holds the reference date rather than the release
    date, so published_at is marked unconfirmed here. ERCE itself is untouched.
    """
    import sqlite3
    from contextlib import closing
    if not ERCE_DB.exists():
        return []
    from backend.nabo_style.reference import _texts
    replied = {d["bill_no"]: (d["reply_date"], d.get("estimate_no")) for d in _texts()}
    out = []
    with closing(sqlite3.connect(f"file:{ERCE_DB}?mode=ro", uri=True)) as db:
        for (raw,) in db.execute("SELECT row_json FROM erce_variable_evidence"):
            r = json.loads(raw)
            if r.get("reuse_policy") == "target_only":
                continue
            year = r.get("price_year") or r.get("valid_from_year") or (r.get("value_years") or [None])[0]
            # A precedent read off a NABO estimate became public on that estimate's reply date.
            reply = replied.get(str(r.get("source_bill_no")))
            published, confirmed = (reply[0], True) if reply else (r["available_at"], False)
            out.append(dict(
                id=f"erce:{r['evidence_key']}", indicator=f"erce:{r['variable_key']}",
                name=f"{r['variable_key']} — {r.get('scope', '')}", category=r.get("policy_domain", ""),
                value=r["value"], unit=r.get("unit", ""), reference_year=year, as_of=r.get("reference_date"),
                publisher=r.get("agency", ""), document=r.get("source_ref", ""),
                locator=f"ERCE {r['evidence_key']} (출처 의안 {r.get('source_bill_no')})",
                published_at=published, published_at_confirmed=confirmed,
                # 출처 의안을 다른 원장 행과 같은 칸에 둬야 '이 의안 자신의 값은 뺀다' 거르기가 걸린다
                source_bill=str(r["source_bill_no"]) if r.get("source_bill_no") else None,
                source_estimate=(f"{r.get('source_bill_no')} 비용추계서 {reply[1] or ''} (회답 {reply[0]})" if reply else ""),
                url=r.get("source_url", ""), grade=_ERCE_GRADE.get(r.get("source_class"), r.get("source_class")),
                update_cycle_years=None, supersedes=None,
                learned_from_answer=r.get("obtained_from") == "reviewed_answer",
                reuse_policy=r.get("reuse_policy"), note=r.get("limitation", "")))
        for year, schedule, name, table, grade, step, won, unit, url in db.execute(
                "SELECT year, schedule, schedule_name, regulation_table, grade, step, monthly_base_won, unit,"
                " source_url FROM erce_official_salary_rates"):
            out.append(dict(
                id=f"erce:salary:{year}:{schedule}:{grade}:{step}", indicator=f"civil_salary:{schedule}:{grade}급",
                name=f"{name} {grade}급 {step}호봉 월 봉급", category="인건비", value=won, unit=unit,
                reference_year=year, publisher="인사혁신처", document="공무원보수규정",
                locator=f"{table} {name}", published_at=f"{year - 1}-12-31", published_at_confirmed=False,
                url=url, grade="법령·고시", update_cycle_years=1, supersedes=None,
                learned_from_answer=False, note="ERCE 공식 봉급표(읽기 전용)"))
    return out


SUPPORT_EXTRACTED = Path(__file__).resolve().parents[1] / "generated/nabo_style/support/extracted"


def support_rows() -> list[dict]:
    """Variables read off NABO support-payment estimates (quote-verified extraction).

    Public from the estimate's reply date; the original source NABO cited is kept
    so a user can follow it to the primary document.
    """
    from backend.nabo_style.reference import _texts
    replied = {d["bill_no"]: (d["reply_date"], d.get("estimate_no"), d["bill_name"]) for d in _texts()}
    out = []
    for f in sorted(SUPPORT_EXTRACTED.glob("*.json")) if SUPPORT_EXTRACTED.exists() else []:
        data = json.loads(f.read_text(encoding="utf-8"))
        bill = data["bill_no"]
        reply, est, title = replied.get(bill, (None, None, ""))
        if not reply:
            continue
        for i, v in enumerate(data.get("variables") or []):
            out.append(dict(
                id=f"nabo_support:{bill}:{i}", indicator=f"support:{v.get('role')}",
                name=v.get("name", ""), category="지원금 선례", value=v.get("value"), unit=v.get("unit", ""),
                reference_year=None, as_of=str(v.get("as_of") or ""),
                publisher=v.get("source") or "국회예산정책처", document=f"{bill} {title} 비용추계서 {est or ''}".strip(),
                locator=(f"{v['source_locator']} · " if v.get("source_locator") else "")
                        + f"인용: “{(v.get('quote') or '')[:80]}”",
                published_at=reply, published_at_confirmed=True,
                url=v.get("source_url") or "",
                grade=f"NABO 인용·{v['source_type']}" if v.get("source_type") else "선례·기준정보",
                update_cycle_years=None, supersedes=None,
                learned_from_answer=True, quote=v.get("quote"), source_bill=bill,
                note=f"원 출처: {v.get('source') or '문서에 미기재'} / 기준시점 {v.get('as_of') or '미기재'}"))
    return out


WEB_LEDGER = Path(__file__).with_name("data") / "web_ledger.json"


def web_rows() -> list[dict]:
    """Rows a user added from a verified web search (원장 화면의 '원장에 추가')."""
    return json.loads(WEB_LEDGER.read_text(encoding="utf-8")) if WEB_LEDGER.exists() else []


ANALOG_COSTS = Path(__file__).with_name("data") / "analog_costs.json"
ANALOG_STUDIES = Path(__file__).with_name("data") / "analog_studies.json"


def analog_rows() -> list[dict]:
    """유사사례 단가: 국회예산정책처가 비용추계서에서 준용한 시스템·연구용역 비용 (Claude가 원문을 읽고 골라 인용 대조).
    analog_studies.json은 추계서가 인용한 계획·조사·연구 용역 금액(research/analog_studies.py).

    Public from the citing estimate's reply date, so a bill only sees analogs NABO had already published.
    """
    out = []
    for path in (ANALOG_COSTS, ANALOG_STUDIES):
        if not path.exists():
            continue
        for r in json.loads(path.read_text(encoding="utf-8")):
            out.append(dict(
                id=r["id"], indicator=f"analog:{r['kind']}", name=f"{r['kind_label']} — {r['name']}",
                category="유사사례 단가", value=r["value"], unit=r.get("unit", "원"), reference_year=r.get("price_year"),
                publisher=r["publisher"], document=f"{r['source_bill']} {r['source_bill_name']} 비용추계서",
                locator=f"인용: “{r['cue']}”", published_at=r["published_at"], published_at_confirmed=True,
                url="", grade="NABO 인용·유사사례", update_cycle_years=None, supersedes=None,
                learned_from_answer=True, source_bill=r["source_bill"], kind=r["kind"],
                note=f"가격 기준연도 {r.get('price_year') or '미기재'}"))
    return out


TAX_EXPENDITURES = Path(__file__).with_name("data") / "tax_expenditures.json"


def tax_rows() -> list[dict]:
    """조세지출(감면) 실적: 세법 추계서가 인용한 「조세지출예산서」·「지방세통계」 실적 표(research/tax_expenditures.py).
    세수 효과 추계의 기준값이다. 그 추계서 회답일부터 공개된 자료로 본다."""
    if not TAX_EXPENDITURES.exists():
        return []
    return [dict(id=r["id"], indicator="tax_expenditure", name=r["name"], category="조세지출 실적", value=r["value"],
                 unit=r["unit"], reference_year=r["price_year"], publisher=r["publisher"],
                 document=f"{r['source_bill']} {r['source_bill_name']} 비용추계서", locator=f"인용: “{r['cue'][:120]}”",
                 published_at=r["published_at"], published_at_confirmed=True, url="", grade="NABO 인용·공식통계",
                 update_cycle_years=1, supersedes=None, learned_from_answer=True, source_bill=r["source_bill"],
                 kind=r["kind"], note=("마지막 해는 전망·잠정치" if r.get("estimate_year") else ""))
            for r in json.loads(TAX_EXPENDITURES.read_text(encoding="utf-8"))]


def analogs(kind: str, cutoff: str, *, exclude_bill: str | None = None) -> list[dict]:
    """Analog unit costs of one kind that were public by `cutoff`, newest first."""
    rows_ = [r for r in analog_rows() if r["kind"] == kind and r["published_at"] <= cutoff
             and r["source_bill"] != exclude_bill]
    return sorted(rows_, key=lambda r: r["published_at"], reverse=True)


def _yearly(r: dict) -> dict:
    """Some ERCE rows keep a year series as a list starting at reference_year; give it year keys like the rest."""
    v, start = r.get("value"), r.get("reference_year")
    if isinstance(v, list) and isinstance(start, int) and all(isinstance(x, (int, float)) for x in v):
        return dict(r, value={str(start + i): x for i, x in enumerate(v)})
    return r


COURT_STATS = Path(__file__).with_name("data") / "court_stats.json"


def court_rows() -> list[dict]:
    """사법연감 통계를 NABO 추계서 표에서 읽은 행(research/court_stats.py), 그 추계서 회답일부터 공개."""
    return json.loads(COURT_STATS.read_text(encoding="utf-8")) if COURT_STATS.exists() else []


PRICE_ROWS = Path(__file__).with_name("data") / "price_rows.json"


def price_rows() -> list[dict]:
    """추계서 단가 문장에서 Claude가 읽고 코드가 인용 대조한 단가(research/price_rows.py), 그 추계서 회답일부터 공개."""
    return json.loads(PRICE_ROWS.read_text(encoding="utf-8")) if PRICE_ROWS.exists() else []


ANSWER_ROWS = Path(__file__).with_name("data") / "answer_rows.json"


def answer_rows() -> list[dict]:
    """정답지에서 Claude가 골라 적고 코드가 인용 대조한 값(research/answer_facts.py), 그 추계서 공개일부터 쓰임."""
    return json.loads(ANSWER_ROWS.read_text(encoding="utf-8")) if ANSWER_ROWS.exists() else []


VALUE_ROWS = Path(__file__).with_name("data") / "value_rows.json"
_VALUE_ROWS: list[dict] | None = None


def value_rows() -> list[dict]:
    """22대 추계서·사유서가 실제로 쓴 값을 숫자·단위·연도로 나눈 행(현금지원 제도별, 위원회별). 그 회답일부터 공개.
    행마다 program(현금 제도) 또는 committee·committee_type·level(위원회), reuse(그대로/참고값/이 의안 한정), public(공개 자료인지)."""
    global _VALUE_ROWS
    if _VALUE_ROWS is None:
        _VALUE_ROWS = json.loads(VALUE_ROWS.read_text(encoding="utf-8")) if VALUE_ROWS.exists() else []
    return _VALUE_ROWS


def values_for(cutoff: str, *, program: str = "", committee: str = "", exclude_bill: str | None = None, match=None) -> list[dict]:
    """한 제도(현금) 또는 한 위원회의 값, 최근 회답부터. '이 의안 한정' 값은 빼고, match(행의 이름, 찾는 이름)가 같다고 한 것만."""
    want, field = (program, "program") if program else (committee, "committee")
    same = match or (lambda a, b: a == b)
    return sorted((r for r in value_rows() if r[field] and r["reuse"] != "이 의안 한정" and r["published_at"] <= cutoff
                   and r["source_bill"] != exclude_bill and same(r[field], want)), key=lambda r: r["published_at"], reverse=True)


COMMITTEE_VALUES = Path(__file__).with_name("data") / "guides" / "committee_values.json"
COMMITTEE_KINDS = {"unit_cost": ("committee_actual_allowance", "1인 1회 지급액"),
                   "meetings_per_year": ("committee_meetings_actual", "연간 회의 개최 실적"),
                   "composition": ("committee_composition", "위원 구성"),
                   "meeting_budget": ("committee_meeting_budget", "회의·운영 예산")}


def committee_rows() -> list[dict]:
    """위원회 단가·실적: 지침 참석비와 위원회별 실제 지급액·개최 실적·구성(추계서가 공개한 값, data/guides/committee_values.json).

    지침 단가는 국회예산정책처가 처음 인용한 회답일부터, 실적은 그 추계서 회답일부터 공개로 본다.
    """
    if not COMMITTEE_VALUES.exists():
        return []
    v = json.loads(COMMITTEE_VALUES.read_text(encoding="utf-8"))
    out = []
    for i, p in enumerate(v.get("guideline_unit_prices", [])):
        quoted = sorted((q for q in p.get("quoted_by", []) if q.get("reply_date")), key=lambda q: q["reply_date"])
        if not quoted:
            continue
        first = quoted[0]
        value = {k: p[f] for k, f in (("기본", "base_won"), ("2시간 이상 추가", "over_2h_won"), ("서면", "written_won"))
                 if p.get(f) is not None}
        out.append(dict(
            id=f"committee_guideline:{i}", indicator="meeting_allowance_guideline",
            name=f"위원회 참석비({p['guideline_year']}년도 {p['guideline']})", category="위원회 단가·실적",
            value=value, unit="원/인·회", reference_year=p["guideline_year"], publisher=p["publisher"],
            document=p["guideline"], locator=f"{p.get('locator_as_quoted', '')} · 인용: “{first['quote'][:80]}”",
            published_at=first["reply_date"], published_at_confirmed=False, url="", grade="법령·고시",
            update_cycle_years=1, supersedes=None, learned_from_answer=True, source_bill=first["bill_no"],
            quote=first["quote"], kind="guideline", agenda_review=p.get("agenda_review", ""),
            note=f"공개일은 국회예산정책처 최초 인용 회답일({first['bill_no']})"))
    for i, a in enumerate(v.get("committee_actuals", [])):
        ind, label = COMMITTEE_KINDS.get(a["kind"], ("committee_actual", a["kind"]))
        year = re.search(r"\d{4}", str(a.get("years_covered") or ""))
        out.append(dict(
            id=f"committee_actual:{a['bill_no']}:{i}", indicator=f"{ind}:{a['committee']}",
            name=f"{a['committee']} {label}", category="위원회 단가·실적", value=a["value"], unit=a.get("unit", ""),
            reference_year=int(year.group(0)) if year else None, as_of=a.get("years_covered", ""),
            publisher=a.get("institution") or "국회예산정책처 인용", scope=a["committee"],
            document=f"{a['bill_no']} 비용추계서 인용" + (f" ({a['note']})" if a.get("note") else ""),
            locator=f"인용: “{a.get('quote', '')[:80]}”", published_at=a["reply_date"], published_at_confirmed=True,
            url="", grade="NABO 인용·부처 자료", update_cycle_years=None, supersedes=None, learned_from_answer=True,
            source_bill=a["bill_no"], quote=a.get("quote", ""), kind=a["kind"], institution=a.get("institution", ""),
            years_covered=a.get("years_covered", ""), note=a.get("note", "")))
    return out


def all_rows() -> list[dict]:
    return [_yearly(r) for r in rows() + web_rows() + erce_rows() + support_rows() + analog_rows() + tax_rows() + court_rows()
            + price_rows() + answer_rows() + committee_rows() + value_rows()]


FACT_COLUMNS = ("row_id", "indicator", "name", "year", "item", "value", "unit", "reference_year", "published_at",
                "publisher", "document", "grade", "source_bill", "learned_from_answer", "url")


def facts() -> list[tuple]:
    """Every ledger number as one (row, year) record, so a yearly series reads like a table."""
    out = []
    for r in all_rows():
        v = r.get("value")
        # yearly dicts give one record per year; other dicts (가구원수별, 직급별) one per item in the reference year
        items = [(int(k), "", x) if k.isdigit() else (r.get("reference_year"), k, x) for k, x in v.items()] \
            if isinstance(v, dict) else [(r.get("reference_year"), "", v)]
        for year, item, x in items:
            if isinstance(x, (int, float)):
                out.append((r["id"], r.get("indicator") or r["id"].split(":")[0], r.get("name", ""), year, item, x,
                            r.get("unit", ""), r.get("reference_year"), r.get("published_at", ""),
                            r.get("publisher", ""), r.get("document", ""), r.get("grade", ""), r.get("source_bill"),
                            int(bool(r.get("learned_from_answer"))), r.get("url", "")))
    return out


def to_sqlite(path: str = ":memory:") -> sqlite3.Connection:
    """The ledger as one `facts` table; JSON stays the source, this is a rebuilt read-only view."""
    con = sqlite3.connect(path)
    con.execute("drop table if exists facts")
    con.execute(f"create table facts ({', '.join(FACT_COLUMNS)})")
    con.executemany(f"insert into facts values ({', '.join('?' * len(FACT_COLUMNS))})", facts())
    con.execute("create index facts_indicator on facts (indicator, year, published_at)")
    con.commit()
    return con


def search(text: str, cutoff: str, *, limit: int = 10, exclude_bill: str | None = None) -> list[dict]:
    """Keyword search across curated + ERCE rows public on/before cutoff (never the target's own answer)."""
    terms = text.split()
    hits = [r for r in all_rows() if r["published_at"] <= cutoff and (exclude_bill is None or r.get("source_bill") != exclude_bill) and all(
        t in f"{r['id']} {r['name']} {r['document']} {r.get('note', '')}" for t in terms)]
    hits.sort(key=lambda r: (r["grade"] != "공식(법령·통계)" and r["grade"] != "공식 통계"
                             and r["grade"] != "법령·고시", r["published_at"]), reverse=False)
    return hits[:limit]


def lookup(indicator: str, cutoff: str, *, reference_year: int | None = None) -> dict:
    """Newest row public on/before cutoff (optionally for a given reference year)."""
    if indicator in FORECASTS:
        fc = forecast(indicator, cutoff)
        return dict(id=f"nabo_forecast:{indicator}:{fc['newest_quote']}", indicator=indicator,
                    name=FORECASTS[indicator], category="NABO 전망", value=fc["values"],
                    unit="thousand KRW/person" if indicator == "asset_per_person" else "%",
                    reference_year=None, publisher="국회예산정책처",
                    document="비용추계서에 인용된 NABO 전망치(합의값)",
                    locator=f"인용 추계서 {', '.join(fc['sources'])}; 연도별 지지 {fc['support']}",
                    published_at=fc["newest_quote"], published_at_confirmed=True,
                    grade="NABO 전망", update_cycle_years=0.5, learned_from_answer=False,
                    note="최근 인용 추계서들의 최빈값. 원 전망 보고서 미대조")
    candidates = [r for r in rows() if r["indicator"] == indicator and r["published_at"] <= cutoff
                  and (reference_year is None or r["reference_year"] == reference_year)]
    if not candidates:
        raise LookupError(f"'{indicator}' 기준정보 없음 (공개일 ≤ {cutoff})")
    return max(candidates, key=lambda r: (r["published_at"], str(r.get("as_of") or r.get("reference_year") or "")))


def staleness(row: dict, cutoff: str) -> str:
    cycle = row.get("update_cycle_years")
    as_of = row.get("as_of") or (f"{row['reference_year']}-12-31" if row.get("reference_year") else None)
    if not cycle or not as_of:
        return ""
    try:
        age = (date.fromisoformat(cutoff) - date.fromisoformat(str(as_of))).days / 365.25
    except ValueError:  # free-text 기준시점 ("2023년 말"): no age check rather than a crash
        return ""
    return f"기준시점이 {age:.1f}년 전(갱신주기 {cycle}년) — 최신값 확인 필요" if age > cycle * 1.5 else ""


def provenance(row: dict, cutoff: str = "") -> str:
    """One line a user can verify: 몇 년도, 어느 기관, 어떤 문서, 어디, 언제 공개."""
    year = row.get("as_of") or row.get("reference_year") or "연도별"
    confirmed = "" if row.get("published_at_confirmed") else "(공개일 추정)"
    doc = row["document"] if "「" in row["document"] else f"「{row['document']}」"
    parts = [f"{row['name']} {year} 기준", f"{row['publisher']} {doc} {row['locator']}",
             f"공개 {row['published_at']}{confirmed}", f"[{row['grade']}]"]
    if row.get("learned_from_answer"):
        parts.append("NABO 추계서 인용값")
    if cutoff and (warn := staleness(row, cutoff)):
        parts.append(f"⚠{warn}")
    return " · ".join(parts)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("stats")
    find = sub.add_parser("search")
    find.add_argument("text")
    find.add_argument("--cutoff", default=date.today().isoformat())
    show = sub.add_parser("show")
    show.add_argument("indicator")
    show.add_argument("--cutoff", default=date.today().isoformat())
    show.add_argument("--year", type=int)
    query = sub.add_parser("sql")
    query.add_argument("query")
    export = sub.add_parser("export")
    export.add_argument("--out", default="ledger_facts.sqlite3")
    args = parser.parse_args()
    if args.cmd == "sql":
        cur = to_sqlite().execute(args.query)
        print("\t".join(d[0] for d in cur.description))
        for rec in cur:
            print("\t".join("" if x is None else str(x) for x in rec))
        return
    if args.cmd == "export":
        to_sqlite(args.out).close()
        print(args.out)
        return
    if args.cmd == "list":
        for r in sorted(rows(), key=lambda r: (r["category"], r["indicator"], r["published_at"])):
            print(f"{r['category']:6s} {r['id']:40s} {r['value']} {r['unit']}  ← {provenance(r)}")
        for key, name in FORECASTS.items():
            print(f"NABO전망 {key:38s} (추계서 인용 시계열, 시점별 조회)  {name}")
        return
    if args.cmd == "stats":
        from collections import Counter
        allr = all_rows()
        print("총", len(allr), "행 (원장", len(rows()), "+ ERCE 읽기전용", len(allr) - len(rows()), ") + NABO 전망", len(FORECASTS), "종")
        print("등급별", Counter(r["grade"] for r in allr).most_common())
        print("정답에서 처음 확인", sum(r["learned_from_answer"] for r in allr),
              "/ 공개일 확인됨", sum(bool(r.get("published_at_confirmed")) for r in allr))
        return
    if args.cmd == "search":
        for r in search(args.text, args.cutoff):
            print(f"- {r['value']} {r['unit']}  ← {provenance(r, args.cutoff)}")
        return
    row = lookup(args.indicator, args.cutoff, reference_year=args.year)
    print(json.dumps(row, ensure_ascii=False, indent=2))
    print("근거:", provenance(row, args.cutoff))


if __name__ == "__main__":
    main()
