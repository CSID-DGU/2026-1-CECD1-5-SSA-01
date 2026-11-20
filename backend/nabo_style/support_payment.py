"""Cash support payment estimator with an evidence card for every number.

NABO conventions encoded (observed across support-payment estimates):
- an amount range in the bill → report lower- and upper-bound scenarios;
- no payer split in the bill → reuse the split of the most recent comparable
  executed program public before the cutoff, labelled as an assumption;
- recipients follow the bill's wording (전국민 → 주민등록인구).
Every clause quote is checked against the bill text, so the purpose
statement can never be mistaken for the operative clause.
Run: python3 -m backend.nabo_style.support_payment SPEC.json OUT_PREFIX
"""
from __future__ import annotations

import json
import re
import sys

import fitz

from backend.nabo_style.reference_facts import facts
from backend.nabo_style.reference_miner import ROOT

BILLS = ROOT / "generated/assembly_22_pdfs/by_bill"
GRADES = {"bill": "법안 명시", "official": "공식 통계", "precedent": "선례 준용", "assumption": "가정",
          "user": "사용자 입력", "missing": "근거 없음",
          "web": "공식 통계(웹 검색·원문 확인)", "web_press": "가정(언론보도·원문 확인)",
          "web_unverified": "가정(웹 검색·원문 미확인)"}
# ledger rows count people in mixed units; recipients are always converted to 명
UNIT_SCALE = {f"{k}{sp}{u}": v for k, v in (("천", 1000), ("만", 10000)) for sp in ("", " ")
              for u in ("명", "가구", "두", "마리")}  # 천명·만 명·만 마리(가축 두수)…


def _bill_text(bill_no: str, raw: str | None = None) -> str:
    raw = raw if raw is not None else "".join(p.get_text() for p in fitz.open(BILLS / bill_no / "bill_text.pdf"))
    text = re.sub(r"\s+", "", raw)
    # operative text starts at "법률 제 호"; the purpose statement before it is not law
    return text.split("법률제", 1)[1] if "법률제" in text else text


def _check_quote(text: str, clause: dict) -> dict:
    found = re.sub(r"\s+", "", clause["quote"]) in text
    if not found:
        raise ValueError(f"quote not found in operative bill text: {clause['id']} '{clause['quote']}'")
    return {**clause, "verified_in_operative_text": True}


def _fact_card(topic: str, cutoff: str, *, reason: str, grade: str) -> tuple[dict, dict]:
    rows = facts(topic, cutoff)
    if not rows:
        raise LookupError(f"no '{topic}' fact public before {cutoff}")
    chosen = rows[0]
    card = dict(variable=topic, value=chosen["value"], unit=chosen["unit"], grade=GRADES[grade],
                source=f"{chosen['publisher']} 「{chosen['title']}」 (기준 {chosen['as_of']}, 공개 {chosen['available_at']})",
                url=chosen["url"], scope=chosen["scope"], why=reason,
                alternatives=[f"{r['title']} ({r['as_of']}): {r['value']}" for r in rows[1:]],
                learned_from_answer=chosen["learned_from_answer"], note=chosen.get("note", ""))
    return chosen, card


def _per_year(amount, year: int) -> float:
    """An amount is one number for every year, or {year: won} when it follows a base or is indexed."""
    return amount.get(str(year), 0) if isinstance(amount, dict) else amount


def _rate_by_year(row: dict, years: list[int], trend_years: int) -> tuple[float | dict[str, float], str]:
    """A ratio row as a fraction: one number, or one per payment year from a yearly series.

    Years the series does not cover follow the average change over the latest `trend_years`
    values (NABO: 출산순위별 비율 2014~2023 연평균 증가율), or keep the latest value when 0.
    """
    k = 100 if row.get("unit") == "%" else 1
    v = row["value"]
    if not isinstance(v, dict):
        return v / k, ""
    from backend.nabo_style.support_amounts import extend
    hist = {int(y): x / k for y, x in v.items() if y.isdigit()}
    out, note = extend(hist, years, bool(trend_years), trend_years or 5)
    return out, f"연도별 비율 {min(hist)}~{max(hist)}년 → {note}"



def cohort_series(row: dict, cutoff: str, bill_no: str) -> dict[int, float]:
    """{year: value} of every row sharing this row's indicator, public by the cutoff (yearly 선발 인원 → cohorts)."""
    from backend.nabo_style import ledger
    out = {}
    for r in ledger.all_rows():
        if (r.get("indicator") == row.get("indicator") and r.get("reference_year") and isinstance(r["value"], (int, float))
                and r["published_at"] <= cutoff and r.get("source_bill") != bill_no):
            out[int(r["reference_year"])] = r["value"]
    return out

def succession(hist: dict[int, float], spec: dict, succ: dict, name: str) -> tuple[dict[str, int], str, list[dict]]:
    """Spouses who inherit an allowance, cumulated (국회예산정책처 참전명예수당 승계 방식):
    deaths(Y) = recipients(Y−1) − recipients(Y) on the extended series, new(Y) = deaths × 유배우자율,
    total(Y) = total(Y−1) × (1 − 배우자 사망률) + new(Y), counted from the first payment year."""
    from backend.nabo_style import ledger
    from backend.nabo_style.support_amounts import extend
    years = spec["payment_years"]
    rates, cards = [], []
    for key, label in (("spouse_rate", "유배우자율"), ("spouse_death", "배우자 사망률")):
        row = next(r for r in ledger.all_rows() if r["id"] == succ[key])
        if row["published_at"] > spec["cutoff"] or row.get("source_bill") == spec["bill_no"]:
            raise LookupError(f"{row['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
        rate, _ = _rate_by_year(row, years, 0)
        rate = rate if isinstance(rate, float | int) else rate[str(years[0])]
        rates.append(rate)
        cards.append(dict(variable=f"{name} {label}", value=rate, unit="ratio", grade=row["grade"],
                          source=ledger.provenance(row, spec["cutoff"]), url=row.get("url", ""), quote=row.get("quote"),
                          why=f"승계 배우자 누계의 {label}", alternatives=[],
                          learned_from_answer=row.get("learned_from_answer", False), note=row.get("note", "")))
    married, death = rates
    ext, _ = extend(hist, [years[0] - 1] + list(years), True)
    total, out = 0.0, {}
    for y in years:
        new = max(0.0, ext[str(y - 1)] - ext[str(y)]) * married
        total = total * (1 - death) + new
        out[str(y)] = round(total)
    text = (f"승계 누계: 해마다 수급자 감소분(사망자) × 유배우자율 {married:.1%}을 더하고 누계에 배우자 사망률 {death:.1%}를 뺌 → "
            + ", ".join(f"{y}년 {v:,}" for y, v in out.items()))
    return out, text, cards


def estimate(spec: dict) -> dict:
    text = _bill_text(spec["bill_no"], spec.get("bill_text"))
    clauses = {c["id"]: _check_quote(text, c) for c in spec["clauses"]}
    cards, groups, seen_amounts = [], [], set()
    alts = []  # a second people row under another assumption (선례 시나리오2) → its own scenario
    for g in spec["groups"]:
        if "indicator" in g["recipients"]:
            from backend.nabo_style import ledger
            try:
                row = ledger.lookup(g["recipients"]["indicator"], spec["cutoff"])
            except LookupError:
                if not g["recipients"].get("optional"):
                    raise
                cards.append(dict(variable=f"{g['name']} 대상자 수", value=0, unit="명", grade="근거 없음",
                                  source=f"발의일 {spec['cutoff']} 이전 공개 기준정보 없음 → 반영하지 않음",
                                  why=g["recipients"]["why"] + " (소규모라 미반영 표시 후 진행)", alternatives=[],
                                  learned_from_answer=False))
                groups.append((g["name"], 0, g["amount"]))
                continue
            recipients = row["value"] * g["recipients"].get("sign", 1)
            card = dict(variable=f"{g['name']} 대상자", value=recipients, unit=row["unit"], grade=row["grade"],
                        source=ledger.provenance(row, spec["cutoff"]), url=row.get("url", ""),
                        why=g["recipients"]["why"], alternatives=[],
                        learned_from_answer=row.get("learned_from_answer", False), note=row.get("note", ""))
        elif "ledger_id" in g["recipients"]:
            from backend.nabo_style import ledger
            row = next(r for r in ledger.all_rows() if r["id"] == g["recipients"]["ledger_id"])
            if row["published_at"] > spec["cutoff"] or row.get("source_bill") == spec["bill_no"]:
                raise LookupError(f"{row['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
            value = row["value"]
            why = g["recipients"]["why"]
            if keys := g["recipients"].get("keys"):  # 종류별 인원 표에서 이번에 새로 대상이 되는 항목만 합산
                value = sum(value[k] for k in keys)
                why += " · " + " + ".join(f"{k} {row['value'][k]:,}" for k in keys) + f" = {value:,}"
            if g["recipients"].get("fill"):  # 첫 해·끝 해만 있는 전망값: 사이 연도는 앞뒤 값 사이를 직선으로 잇는다
                known = sorted((int(y), v) for y, v in value.items() if y.isdigit() and isinstance(v, (int, float)))
                filled = {}
                for y in spec["payment_years"]:
                    if str(y) in value:
                        filled[str(y)] = value[str(y)]
                        continue
                    (y0, v0), (y1, v1) = max(x for x in known if x[0] < y), min(x for x in known if x[0] > y)
                    filled[str(y)] = round(v0 + (v1 - v0) * (y - y0) / (y1 - y0))
                why += (" · " + ", ".join(str(y) for y in spec["payment_years"] if str(y) not in value)
                        + "년은 원장에 값이 없어 앞뒤 연도 값 사이를 직선으로 이어 채움")
                value = filled
            if tf := g["recipients"].get("trend_from"):  # 한 시점 인원 × 같은 집단 수급자 실적의 연평균 증감률
                from backend.nabo_style.support_amounts import growth
                frow = next(r for r in ledger.all_rows() if r["id"] == tf["ledger_id"])
                if frow["published_at"] > spec["cutoff"] or frow.get("source_bill") == spec["bill_no"]:
                    raise LookupError(f"{frow['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
                rate, note = growth({int(y): v for y, v in frow["value"].items() if y.isdigit()})
                value = {str(y): round(value * (1 + rate) ** (y - tf["year"])) for y in spec["payment_years"]}
                why += f" · {tf['year']}년 값에 {frow['name']} {note} 적용"
            elif g["recipients"].get("average"):  # volatile yearly counts → mean of the latest N years, held flat
                n = g["recipients"]["average"]
                hist = sorted((int(y), v) for y, v in value.items() if y.isdigit())[-n:]
                mean = sum(v for _, v in hist) / n
                value = {str(y): mean for y in spec["payment_years"]}
                why += f" · {hist[0][0]}~{hist[-1][0]}년 평균 {mean:,.1f}"
            elif lag := g["recipients"].get("lag"):  # n년차 지급인원 = (n−1)년 전 선발 코호트
                series = cohort_series(row, spec["cutoff"], spec["bill_no"])
                value = {str(y): series[min(y - lag, max(series))] for y in spec["payment_years"]}
                why += (f" · 연차 코호트: 지급연도 Y ← (Y−{lag})년 선발 인원 "
                        + ", ".join(f"{y}←{min(int(y) - lag, max(series))}년 {v:,}" for y, v in value.items()))
            elif pair := g["recipients"].get("pair"):  # two one-value actuals → their yearly average change
                frow = next(r for r in ledger.all_rows() if r["id"] == pair["ledger_id"])
                if frow["published_at"] > spec["cutoff"] or frow.get("source_bill") == spec["bill_no"]:
                    raise LookupError(f"{frow['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
                rate = (value / frow["value"]) ** (1 / (pair["year1"] - pair["year0"])) - 1
                value = {str(y): round(value * (1 + rate) ** (y - pair["year1"])) for y in spec["payment_years"]}
                why += (f" · {pair['year0']}년 {frow['value']:,} → {pair['year1']}년 {row['value']:,}"
                        f" 연평균 {rate:+.1%}로 연장 ({pair['why']})")
            elif g["recipients"].get("trend"):  # past yearly counts → payment years at the recent average change
                from backend.nabo_style.support_amounts import extend
                hist = {int(y): v for y, v in value.items() if y.isdigit()}
                if lat := g["recipients"].get("latest"):  # a later one-value actual (수급자 수(2024)) ends the series
                    lrow = next(r for r in ledger.all_rows() if r["id"] == lat["ledger_id"])
                    if lrow["published_at"] > spec["cutoff"] or lrow.get("source_bill") == spec["bill_no"]:
                        raise LookupError(f"{lrow['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
                    hist[lat["year"]] = lrow["value"]
                    why += f" · {lat['year']}년 실적 {lrow['value']:,}({lrow['document'].split()[0]})을 시계열 끝에 붙임"
                value, note = extend(hist, spec["payment_years"], True)
                value = {y: round(v) for y, v in value.items()}
                why += f" · 실적 {min(hist)}~{max(hist)}년 → {note} ({g['recipients']['trend']})"
                if succ := g["recipients"].get("succession"):
                    value, text, rate_cards = succession(hist, spec, succ, g["name"])
                    why += f" · {text}"
                    cards += rate_cards
            k = UNIT_SCALE.get(row["unit"], 1) * g["recipients"].get("sign", 1)
            recipients = ({y: v * k for y, v in value.items()} if isinstance(value, dict) else value * k)
            if alt := g["recipients"].get("alt"):
                arow = next(r for r in ledger.all_rows() if r["id"] == alt["ledger_id"])
                if arow["published_at"] > spec["cutoff"] or arow.get("source_bill") == spec["bill_no"]:
                    raise LookupError(f"{arow['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
                ka = UNIT_SCALE.get(arow["unit"], 1)
                base = {str(y): _per_year(value, y) * UNIT_SCALE.get(row["unit"], 1) for y in spec["payment_years"]}
                other = {str(y): _per_year(arow["value"], y) * ka for y in spec["payment_years"]}
                alts.append(dict(name=f"시나리오2({g['name']})", why=alt["why"],
                                 share={g["name"]: {y: other[y] / base[y] if base[y] else 1 for y in base}}))
                cards.append(dict(variable=f"{g['name']} 대상자 수(시나리오2)", value=arow["value"], unit=arow["unit"],
                                  grade=arow["grade"], source=ledger.provenance(arow, spec["cutoff"]),
                                  url=arow.get("url", ""), why=alt["why"], alternatives=[], quote=arow.get("quote"),
                                  learned_from_answer=arow.get("learned_from_answer", False), note=arow.get("note", "")))
            card = dict(variable=f"{g['name']} 대상자", value=value, unit=row["unit"], grade=row["grade"],
                        source=ledger.provenance(row, spec["cutoff"]), url=row.get("url", ""),
                        why=why, alternatives=[], quote=row.get("quote"),
                        learned_from_answer=row.get("learned_from_answer", False), note=row.get("note", ""))
        elif "fact_topic" in g["recipients"]:
            fact, card = _fact_card(g["recipients"]["fact_topic"], spec["cutoff"],
                                    reason=g["recipients"]["why"], grade="official")
            recipients = fact["value"]
        else:
            recipients, why = g["recipients"]["value"], g["recipients"]["why"]
            if (succ := g["recipients"].get("succession")) and (hist := g["recipients"].get("hist")):  # 웹 실적 시계열
                value, text, rate_cards = succession({int(y): v for y, v in hist.items()}, spec, succ, g["name"])
                recipients = {y: v * g["recipients"].get("sign", 1) for y, v in value.items()}
                why += f" · {text}"
                cards += rate_cards
            card = dict(variable=f"{g['name']} 대상자", value=recipients, unit="명",
                        grade=GRADES[g["recipients"]["grade"]], source=g["recipients"]["source"],
                        why=why, alternatives=[], learned_from_answer=False,
                        **{k: g["recipients"][k] for k in ("quote", "url", "note") if k in g["recipients"]})
        if not g["recipients"].get("lump"):  # 연간 총액 그룹은 인원이 없다
            cards.append({**card, "variable": f"{g['name']} 대상자 수"})
        for rid in ([g["rate"]["ledger_id"]] + g["rate"].get("extra", [])) if g.get("rate") else []:
            from backend.nabo_style import ledger
            row = next(r for r in ledger.all_rows() if r["id"] == rid)
            if row["published_at"] > spec["cutoff"] or row.get("source_bill") == spec["bill_no"]:
                raise LookupError(f"{row['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
            rate, note = _rate_by_year(row, spec["payment_years"], g["rate"].get("trend_years", 0))
            cards.append(dict(variable=f"{g['name']} 비율 · {row['name']}", value=rate, unit="ratio", grade=row["grade"],
                              source=ledger.provenance(row, spec["cutoff"]), url=row.get("url", ""),
                              why=g["rate"]["why"] + (f" · {note}" if note else ""), alternatives=[],
                              quote=row.get("quote"),
                              learned_from_answer=row.get("learned_from_answer", False), note=row.get("note", "")))
            if isinstance(rate, dict):
                recipients = {str(y): _per_year(recipients, y) * rate[str(y)] for y in spec["payment_years"]}
            else:
                recipients = ({y: v * rate for y, v in recipients.items()} if isinstance(recipients, dict)
                              else recipients * rate)
        if share := g.get("bill_share"):  # a population ratio written in the bill (65세 이상의 100분의 75 등)
            cards.append(dict(variable=f"{g['name']} 법정 비율", value=share["value"], unit="ratio", grade=GRADES["bill"],
                              source="원문", quote=share["quote"], why=share["why"], alternatives=[],
                              learned_from_answer=False))
            recipients = ({y: v * share["value"] for y, v in recipients.items()} if isinstance(recipients, dict)
                          else recipients * share["value"])
        if scale := g.get("coverage_scale"):  # 70%→75%: a ratio measured under the current coverage grows with it
            cards.append(dict(variable=f"{g['name']} 대상 확대 보정", value=scale["value"], unit="ratio",
                              grade=GRADES["bill"], source="원문", quote=scale["quote"], why=scale["why"],
                              alternatives=[], learned_from_answer=False))
            recipients = ({y: v * scale["value"] for y, v in recipients.items()} if isinstance(recipients, dict)
                          else recipients * scale["value"])
        if mult := g.get("people_multiplier"):  # 면접 응시자 = 선발 인원 × 법정 합격 배수(1.5배수)
            cards.append(dict(variable=f"{g['name']} 인원 배수", value=mult["value"], unit="배", grade=mult["grade"],
                              source=mult["source"], quote=mult["quote"], why=mult["why"], alternatives=[],
                              learned_from_answer=False))
            recipients = ({y: v * mult["value"] for y, v in recipients.items()} if isinstance(recipients, dict)
                          else recipients * mult["value"])
        amount = g["amount"]
        key = json.dumps([amount["min"], amount["max"], amount["clause"], amount.get("times", 1)], sort_keys=True)
        if key not in seen_amounts:
            seen_amounts.add(key)
            ranged = amount["min"] != amount["max"]
            variable = amount.get("label") or ("1인당 지급액" if len(seen_amounts) == 1 else f"1인당 지급액({g['name']})")
            t = amount.get("times", 1)
            times = (f" · 월액 × {amount['months']}개월분을 1회 지급" if amount.get("months") else
                     " · 1인당 연 이용 횟수 " + ", ".join(f"{y}년 {v:.1f}회" for y, v in t.items()) if isinstance(t, dict) else
                     f" · 연 {t}회 지급" if t > 1 else "")
            if amount.get("card"):  # formula, decree or ledger amount: per-year values with their own source
                c = amount["card"]
                cards.append(dict(variable=variable, value=[amount["min"], amount["max"]] if ranged else amount["min"],
                                  unit="원", grade=c["grade"], source=c["source"], quote=c.get("quote"),
                                  why=c["why"] + times, alternatives=[], learned_from_answer=False))
            else:
                cards.append(dict(variable=variable, value=[amount["min"], amount["max"]] if ranged else amount["min"],
                                  unit="원", grade=GRADES["bill"], source=f"원문 {amount['clause']}",
                                  quote=clauses[amount["clause"]]["quote"],
                                  why=("범위로 정해지고 세부 기준은 하위법령 위임 → 하한·상한 시나리오" if ranged
                                       else "법안에 정액으로 명시") + times,
                                  alternatives=[], learned_from_answer=False))
        groups.append((g["name"], recipients, amount))
    years = spec["payment_years"]
    options = {g["name"]: g for g in spec["groups"]}

    def people(name: str, n, year: int, variant: dict | None) -> float:
        g = options[name]
        if "years" in g and year not in g["years"]:
            return 0
        n = n.get(str(year), 0) if isinstance(n, dict) else n
        share = (variant or {}).get("share", {}).get(name, {})
        return n * share.get(str(year), 1)

    ranged = any(a["min"] != a["max"] for _, _, a in groups)
    picks = [("하한" if ranged else "기본", "min", None)] + ([("상한", "max", None)] if ranged else [])
    picks += [(v["name"], "min", v) for v in spec.get("variants", []) + alts]
    scenarios = {}
    for label, pick, variant in picks:
        by_group: dict[str, float] = {}
        for name, n, a in groups:
            by_group[name] = by_group.get(name, 0) + sum(people(name, n, y, variant) * _per_year(a[pick], y) * _per_year(a.get("times", 1), y)
                                                         for y in years)
        per_year = {str(y): sum(people(name, n, y, variant) * _per_year(a[pick], y) * _per_year(a.get("times", 1), y)
                                for name, n, a in groups)
                    for y in years}
        scenarios[label] = {"per_year_won": per_year, "total_won": sum(per_year.values()), "_by_group": by_group,
                            **({"assumption": variant["why"]} if variant else {})}
    split = spec.get("split") or {}
    if split.get("ledger_id"):
        from backend.nabo_style import ledger
        row = next(r for r in ledger.all_rows() if r["id"] == split["ledger_id"])
        if row["published_at"] > spec["cutoff"] or row.get("source_bill") == spec["bill_no"]:
            raise LookupError(f"{row['id']} not usable at {spec['cutoff']} for {spec['bill_no']}")
        share = {"national": split["national"], "local": 1 - split["national"]}
        cards.append(dict(variable="국가·지자체 분담비율", value=share, unit="ratio",
                          grade=row["grade"] if row.get("grade") == "공식 통계" else GRADES["precedent"],
                          source=ledger.provenance(row, spec["cutoff"]), quote=row.get("quote"), why=split["why"],
                          alternatives=[], learned_from_answer=row.get("learned_from_answer", True),
                          note=row.get("note", "")))
    elif split.get("law_quote"):
        share = {"national": 1.0, "local": 0.0}
        cards.append(dict(variable="국가·지자체 분담비율", value=share, unit="ratio", grade="현행법 확인",
                          source="현행 법률(법령정보센터, 발의일 당시 시행본)", quote=split["law_quote"],
                          why="현행법상 국가가 직접 지급하는 급여로 지방비 분담 없음 · " + (split.get("why") or ""),
                          alternatives=[], learned_from_answer=False))
    elif split.get("assumed"):
        share = {"national": split["national"], "local": 1 - split["national"]}
        cards.append(dict(variable="국가·지자체 분담비율", value=share, unit="ratio", grade=GRADES["assumption"],
                          source=split.get("source", "NABO 관행(분담 규정이 없는 신설 급여 50:50)"), quote=None, why=split["why"],
                          alternatives=[], learned_from_answer=False))
    elif split.get("national") is None:
        fact, card = _fact_card("현금지원금 재원분담", spec["cutoff"], grade="precedent",
                                reason="원문에 국가·지자체 분담비율이 없어 가장 최근의 동종 현금지원 사업 기준을 가정으로 준용")
        share = fact["value"]
        cards.append({**card, "variable": "국가·지자체 분담비율"})
    else:
        share = {"national": split["national"], "local": 1 - split["national"]}
        cards.append(dict(variable="국가·지자체 분담비율", value=share, unit="ratio", grade=GRADES["bill"],
                          source=f"원문 {split['clause']}", quote=clauses[split["clause"]]["quote"],
                          why=split.get("why", "법안 명시"), alternatives=[], learned_from_answer=False))
    own = split.get("by_group") or {}  # 사업마다 다른 보조율(아동수당 75.55%·부모급여 68.34%)
    if own:
        from backend.nabo_style import ledger
    for name, b in own.items():
        brow = next((r for r in ledger.all_rows() if r["id"] == b["ledger_id"]), None)
        cards.append(dict(variable=f"국가·지자체 분담비율 — {name}", value={"national": b["national"], "local": 1 - b["national"]},
                          unit="ratio", grade=GRADES["precedent"], source=ledger.provenance(brow, spec["cutoff"]) if brow else b["ledger_id"],
                          quote=(brow or {}).get("quote"), why=b["why"], alternatives=[], learned_from_answer=False))
    for s in scenarios.values():
        by_group = s.pop("_by_group")
        s["national_won"] = round(sum(v * own.get(name, {}).get("national", share["national"]) for name, v in by_group.items()))
        s["local_won"] = s["total_won"] - s["national_won"]
    return dict(bill_no=spec["bill_no"], cutoff=spec["cutoff"], title=spec["bill_title"],
                scenarios=scenarios, evidence=cards, clauses=list(clauses.values()),
                excluded=spec.get("excluded", []))


def _eok(won: float) -> str:
    return f"{won / 1e8:,.0f}억원"


def render(result: dict) -> str:
    lines = [f"# {result['title']} ({result['bill_no']}) 추계 초안", "",
             f"- 기준 시점: 발의일 {result['cutoff']} 이전 공개자료만 사용", "", "## 결과", "",
             "| 시나리오 | 총액 | 국가 | 지자체 |", "|---|---:|---:|---:|"]
    for name, s in result["scenarios"].items():
        lines.append(f"| {name} | {_eok(s['total_won'])} | {_eok(s['national_won'])} | {_eok(s['local_won'])} |")
    lines += ["", "## 근거 카드", ""]
    for c in result["evidence"]:
        flag = " · NABO 추계서 인용값(공개된 추계서에서 가져옴)" if c.get("learned_from_answer") else ""
        lines += [f"### {c['variable']} — {c['grade']}{flag}",
                  f"- 값: {c['value']} {c['unit']}", f"- 출처: {c['source']}"]
        if c.get("quote"):
            lines.append(f"- 원문 인용(개정문에서 확인됨): “{c['quote']}”")
        if c.get("url"):
            lines.append(f"- 링크: {c['url']}")
        lines.append(f"- 선택 이유: {c['why']}")
        if c.get("alternatives"):
            lines.append(f"- 검토한 다른 값: {'; '.join(c['alternatives'])}")
        if c.get("note"):
            lines.append(f"- 주의: {c['note']}")
        lines.append("")
    if result["excluded"]:
        lines += ["## 추계하지 않은 항목", ""] + [f"- {e['item']}: {e['reason']}" for e in result["excluded"]]
    return "\n".join(lines) + "\n"


def main() -> None:
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    result = estimate(spec)
    prefix = sys.argv[2]
    json.dump(result, open(prefix + ".json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    open(prefix + ".md", "w", encoding="utf-8").write(render(result))
    for name, s in result["scenarios"].items():
        print(f"{name}: 총 {_eok(s['total_won'])} (국가 {_eok(s['national_won'])}, 지자체 {_eok(s['local_won'])})")


if __name__ == "__main__":
    main()
