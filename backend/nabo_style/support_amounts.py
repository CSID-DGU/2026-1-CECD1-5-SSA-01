"""Where a cash benefit's per-person amount comes from when the bill does not print it in won.

NABO practice in cash-support estimates:
- formula in the bill ("1인 가구 기준중위소득의 100분의 40"): the base announced before the cutoff × the
  ratio; later years extend the base by its average growth over the latest five announced years
  (2202217·2206065: 1인가구 기준중위소득 6.1%);
- current amount set by a decree (현행 시행령 "월 45만원"): the article in force on the cutoff; an amount
  raised every year is extended the same way from the decree's own past versions;
- amount left to a decree in a new benefit: borrow a comparable program's amount and report ratio
  scenarios (e.g. 50%·75%), labelled as an assumption.
Every number is checked by code: the base against the ledger, decree amounts against law.go.kr.
"""
from __future__ import annotations

import re

from backend.nabo_style import ledger

# formula bases the bill may name → (ledger indicator, key inside the yearly value)
BASES = {"기준중위소득 1인가구": ("median_income", "1인"), "기준중위소득 4인가구": ("median_income", "4인"),
         "기초연금 기준연금액": ("basic_pension_amount", None)}
GROWTH_YEARS = 5
# ledger amounts come in mixed units; per-person amounts are always converted to 원
WON_SCALE = (("백만원", 1e6), ("억원", 1e8), ("천원", 1e3), ("만원", 1e4))


def won_scale(unit: str) -> float:
    unit = re.sub(r"\s+", "", unit or "")  # '만 원/월' is 만원
    return next((k for u, k in WON_SCALE if unit.startswith(u)), 1)


def won_list(text: str) -> list[int]:
    """Money amounts in reading order: '월 45만원' → 450000."""
    scale = {"억": 1e8, "천만": 1e7, "백만": 1e6, "만": 1e4, "천": 1e3}
    out = []
    # a compound amount is summed: '1억4천만원', '1억 4,000만원' → 140,000,000
    for whole in re.findall(r"((?:\d[\d,]*(?:\.\d+)?\s*(?:억|천만|백만|만|천)\s*)*\d[\d,]*(?:\.\d+)?\s*(?:억|천만|백만|만|천)?)\s*원", text):
        out.append(round(sum(float(n.replace(",", "")) * scale.get(u, 1)
                             for n, u in re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*(억|천만|백만|만|천)?", whole))))
    return out


def base_series(base: str, cutoff: str) -> dict[int, int]:
    """Official base values by year, only those announced on or before the cutoff."""
    indicator, key = BASES[base]
    out = {int(r["reference_year"]): (r["value"][key] if key else r["value"]) for r in ledger.all_rows()
           if r.get("indicator") == indicator and r["published_at"] <= cutoff
           and (isinstance(r["value"], dict) and key in r["value"] if key else isinstance(r["value"], (int, float)))}
    return dict(sorted(out.items()))


def indicator_series(row: dict, cutoff: str, bill_no: str) -> dict[int, float]:
    """A yearly amount kept as one row per year (기준연금액 2014, 2015, …) → {year: value} up to the cutoff."""
    # rows of one indicator come in mixed units (420 천원/인·월 beside 420,000 원/인·월, 2205638):
    # each is put in the picked row's unit, a different period (/연 vs /월) is left out,
    # and the picked row keeps its own year
    k0, per = won_scale(row.get("unit")), _per(row.get("unit"))
    out = {int(r["reference_year"]): r["value"] * won_scale(r.get("unit")) / k0 for r in ledger.all_rows()
           if r.get("indicator") == row.get("indicator") and r.get("reference_year") and _per(r.get("unit")) == per
           and isinstance(r["value"], (int, float)) and r["published_at"] <= cutoff and r.get("source_bill") != bill_no}
    out[int(row.get("reference_year") or cutoff[:4])] = row["value"]
    return dict(sorted(out.items()))


def _per(unit: str | None) -> str:
    """'천원/인·월' → '/인·월': the unit without its money scale."""
    unit = re.sub(r"\s+", "", unit or "")
    return re.sub(r"^(백만원|억원|천원|만원|원|KRW)", "", unit)


def cpi_forecast(cutoff: str, bill_no: str, first: int = 0) -> tuple[dict[int, float], dict | None]:
    """NABO's latest consumer-price forecast public on the cutoff, as yearly rates (0.02 = 2%).

    NABO grows an amount the bill ties to prices ("물가상승률을 반영하여 매년 조정") by its own CPI
    forecast; the forecast is read from the newest estimate that printed it before the cutoff.
    """
    rows = [r for r in ledger.all_rows() if re.search(r"소비자물가", r.get("name") or "")
            and r.get("indicator") != "gov_cpi_forecast"  # NABO grows by its own forecast, not the government's
            and "전망" in (r.get("name") or "") + (r.get("document") or "") and isinstance(r["value"], dict)
            and r["published_at"] <= cutoff and r.get("source_bill") != bill_no
            and sum(k.isdigit() for k in r["value"]) >= 3]
    if not rows:
        return {}, None
    # the newest forecast that already covers the first payment year
    row = max(rows, key=lambda r: (str(first) in r["value"], r["published_at"],
                                   max(int(k) for k in r["value"] if k.isdigit())))
    vals = {int(k): float(v) for k, v in row["value"].items() if k.isdigit() and isinstance(v, (int, float))}
    # 한 행 안의 값은 모두 같은 단위: '%' 행이거나 1을 넘는 값이 하나라도 있으면 전부 %로 읽는다
    # (값마다 따로 판단하면 0.4%·0.5% 같은 저물가 해가 40%·50%로 읽힌다)
    pct = "%" in (row.get("unit") or "") or any(abs(v) > 1 for v in vals.values())
    rates = {y: (v / 100 if pct else v) for y, v in vals.items()}
    return rates, row


def grow_by_cpi(amount: float, years: list[int], cutoff: str, bill_no: str) -> tuple[dict[str, float], str]:
    """The bill's amount raised every payment year by the forecast, from the first payment year on."""
    rates, row = cpi_forecast(cutoff, bill_no, min(years))
    if not row:
        return {str(y): amount for y in years}, "발의일 이전 소비자물가 전망 없음 — 금액 고정"
    out, v = {}, amount
    for y in sorted(years):
        v *= 1 + rates.get(y, rates[max(rates)])
        out[str(y)] = v
    shown = ", ".join(f"{y} {r:.1%}" for y, r in sorted(rates.items()) if y in years)
    return out, f"국회예산정책처 소비자물가 전망({shown}; {row.get('source_bill') or row['id']} 인용, 공개 {row['published_at']})으로 매년 인상"


def grow_last_by_cpi(series: dict[int, float], years: list[int], cutoff: str,
                     bill_no: str) -> tuple[dict[str, float], str]:
    """An amount the law adjusts every year by consumer prices (기초연금 기준연금액 등): the latest announced
    value raised year by year by NABO's CPI forecast public on the cutoff (NABO 기초연금 추계서 7/8건)."""
    last = max(series)
    rates, row = cpi_forecast(cutoff, bill_no, last + 1)
    if not row:
        out, note = extend(series, years, True)
        return out, note + " · 발의일 이전 물가 전망이 없어 추세로 대신함"
    out, v = {}, series[last]
    for y in range(last + 1, max(years) + 1):
        v *= 1 + rates.get(y, rates[max(rates)])
        if y in years:
            out[str(y)] = v
    for y in years:
        if y <= last:
            out[str(y)] = series.get(y, series[last])
    shown = ", ".join(f"{y} {rates.get(y, rates[max(rates)]):.1%}" for y in range(last + 1, max(years) + 1))
    return out, (f"{last}년 공표값 {series[last]:,.0f}에서 국회예산정책처 소비자물가 전망({shown}; "
                 f"{row.get('source_bill') or row['id']}, 공개 {row['published_at']})으로 매년 인상")


def growth(series: dict[int, float], span: int = GROWTH_YEARS) -> tuple[float | None, str]:
    """Average yearly growth over the latest `span` values, as NABO reports '최근 5년 연평균' (or 10년)."""
    ys = sorted(series)[-span:]
    if len(ys) < 3:
        return None, f"연도별 값이 {len(ys)}개뿐이라 증가율을 구하지 않음(동결)"
    rate = (series[ys[-1]] / series[ys[0]]) ** (1 / (ys[-1] - ys[0])) - 1
    # a one-off jump from a rule change (생계급여 선정기준 30%→32%, 2024년 +14.4%) is not a trend: leave out a
    # single year rising more than twice the others' median and 5%p above it
    steps = {y: series[y] / series[x] - 1 for x, y in zip(ys, ys[1:]) if y - x == 1 and series[x]}
    if len(steps) >= 4:
        top = max(steps, key=steps.get)
        rest = sorted(v for y, v in steps.items() if y != top)
        mid = rest[len(rest) // 2]
        # only a recent spike on a rising trend: 국가유공자 유족 진료단가 2020년 +16.9%(첫해)·위탁 진료단가처럼 오르내리는
        # 계열은 NABO가 5년 연평균을 그대로 씀
        if mid > 0 and top in ys[-2:] and steps[top] > 2 * mid and steps[top] - mid > 0.05:
            # NABO takes the trend before the change (2207440: 2025년 값을 2019~2023년 5.04%로 연장, 2024·2025 제외)
            pre = [y for y in sorted(series) if y < top][-span:]
            if len(pre) >= 3:
                rate = (series[pre[-1]] / series[pre[0]]) ** (1 / (pre[-1] - pre[0])) - 1
                return rate, (f"제도 변경으로 보이는 {top}년 급등 {steps[top]:.1%} 이전 "
                              f"{pre[0]}~{pre[-1]}년 연평균 증가율 {rate:.2%}")
            kept = [1 + v for y, v in steps.items() if y != top]
            prod = 1.0
            for k in kept:
                prod *= k
            rate = prod ** (1 / len(kept)) - 1
            return rate, (f"{ys[0]}~{ys[-1]}년 연평균 증가율 {rate:.2%}"
                          f"(제도 변경으로 보이는 {top}년 급등 {steps[top]:.1%} 제외)")
    return rate, f"{ys[0]}~{ys[-1]}년 연평균 증가율 {rate:.2%}"


def extend(series: dict[int, float], years: list[int], indexed: bool,
           span: int = GROWTH_YEARS) -> tuple[dict[str, float], str]:
    """Value for every payment year: announced values as is, later years grown (indexed) or held flat."""
    last = max(series)
    rate, note = growth(series, span) if indexed else (None, "인상 미반영(정액 유지)")
    out = {}
    for y in years:
        if y in series:
            out[str(y)] = series[y]
        elif y < min(series):
            out[str(y)] = series[min(series)]
        else:
            out[str(y)] = series[last] * (1 + (rate or 0)) ** (y - last)
    told = [y for y in years if y in series]
    return out, (f"{', '.join(map(str, told))}년은 공표값" if told else f"최근 공표값 {last}년") + \
        (f" · 이후 {note}로 연장" if any(y > last for y in years) else "")


def _article(law: str, article: str, day: str) -> tuple[dict | None, dict | None]:
    from backend.nabo_style import current_law
    version = current_law.version_at(law, day)
    if not version:
        return None, None
    flat = re.sub(r"\s+", "", article)
    hit = next((a for a in current_law.articles(version["mst"], version["effective"]) if a["article"] == flat), None)
    return version, hit


def check_law(law: str, article: str, cutoff: str, amounts: set[int]) -> str:
    """'' when every amount is written in the article in force on the cutoff, else the problem."""
    try:
        version, hit = _article(law, article, cutoff)
    except Exception as exc:  # noqa: BLE001 — a failed fetch means "not verified"
        return f"「{law}」을 법령정보센터에서 열지 못함({type(exc).__name__})"
    if not version:
        return f"「{law}」의 {cutoff} 당시 시행 버전을 찾지 못함(법령 정식 명칭 확인)"
    missing = sorted(a for a in amounts if not hit or a not in won_list(hit["text"]))
    if not missing:
        return ""
    from backend.nabo_style import current_law
    holding = [f"{a['article']}({a['title']})" for a in current_law.articles(version["mst"], version["effective"])
               if all(m in won_list(a["text"]) for m in missing)]
    where = (f"{article}가 없음" if not hit else
             f"{article}에 {', '.join(f'{a:,}원' for a in missing)}이 없음: “{hit['text'][:120]}”")
    return (f"「{law}」({version['effective']} 시행)에 {where}"
            + (f" → 이 금액이 있는 조문: {', '.join(holding[:3])}" if holding else " → 이 법령의 어느 조문에도 그 금액이 없음"))


def national_program(bill_title: str, article: str, cutoff: str) -> tuple[str, str]:
    """(quote, '') when the current law has the state pay the benefit directly, else ('', problem).
    Raises when law.go.kr cannot be read, so the caller can tell "not checked" from "not national".

    A benefit the state already pays itself (국가보훈부장관이 … 지급한다) needs no local share,
    unlike a 국고보조 program run by local governments.
    """
    from backend.nabo_style import current_law
    law = current_law.target_law(bill_title)
    if not law:
        return "", "제정안이라 현행 법률 조문이 없음"
    version, hit = _article(law, article, cutoff)  # a failed fetch raises: "unverified", not "wrong"
    if not hit:
        return "", f"현행 「{law}」에 {article}가 없음"
    flat = re.sub(r"\s+", "", hit["text"])
    if re.search(r"지방자치단체.{0,30}(부담|분담|보조)", flat):
        return "", f"현행 「{law}」 {article}에 지방자치단체 부담·분담 문구가 있음"
    if re.search(r"(국가|장관|청장|처장)[은는이가].{0,80}지급", flat):
        return f"현행 「{law}」 {article}: {hit['text'][:160]}", ""
    # 보훈 laws say only '보상금을 지급한다': national when the law names a minister and no article has local
    # governments bear, share or subsidise any of it
    if "지급" in flat:
        names = {re.sub(r"\W", "", hit.get("title") or ""), re.sub(r"(에관한)?법률?$", "", re.sub(r"\s+", "", law))} - {""}
        arts = current_law.articles(version["mst"], version["effective"])
        whole = [re.sub(r"\s+", "", a["text"]) for a in arts]
        # a '비용의 분담' article handing part of the cost to 시·도·시·군·구 (기초연금법 제25조, 아동수당법 제17조)
        shared = next((f"{a['article']}({a['title']})" for a, t in zip(arts, whole)
                       if re.search(r"비용|경비|분담|부담|보조", a.get("title") or "")
                       and re.search(r"지방자치단체|시ㆍ도|시·도|시ㆍ군ㆍ구|시·군·구|특별자치시", t)
                       # about paying this benefit, not a grant to a veterans' association (특수임무유공자법 제65조)
                       and (any(n in t for n in names) or re.search(r"(급여|수당|보상금|연금|지원금)[^.]{0,10}지급에(드는|필요한|소요되는)", t))), "")
        if shared:
            return "", f"현행 「{law}」 {shared}에 지방자치단체 비용 분담이 있음"
        # local heads pay it out (아동수당법 제10조: 시장ㆍ군수ㆍ구청장은 … 지급한다) → a 국고보조 program
        payer = next((f"{a['article']}({a['title']})" for a, t in zip(arts, whole)
                      if re.search(r"(시장|군수|구청장|도지사|교육감)[은는이가][^.]{0,120}지급한다", t)), "")
        if payer:
            return "", f"현행 「{law}」 {payer}에서 지방자치단체장이 지급함"
        # only cost-sharing about this benefit counts (a 진료 article sharing medical costs is another matter)
        names = {re.sub(r"\W", "", hit.get("title") or ""), re.sub(r"(에관한)?법률?$", "", re.sub(r"\s+", "", law))} - {""}
        local = next((x[:80] for t in whole for x in t.split(".")
                      if re.search(r"지방자치단체.{0,40}(부담하|분담|보조하|보조할수)", x) and any(n in x for n in names)), "")
        if not local and any(re.search(r"(국가|[가-힣]+부장관|[가-힣]+청장|[가-힣]+처장)[은는이가]", t) for t in whole):
            return (f"현행 「{law}」 {article}: {hit['text'][:160]} (법 전체에 지방자치단체 부담·분담·보조 조문 없음)", "")
        if local:
            return "", f"현행 「{law}」에 지방자치단체 부담·분담 조문이 있음: “{local}”"
    return "", f"현행 「{law}」 {article}에 국가·중앙행정기관이 지급한다는 문구가 없음"


def law_amount(law: str, article: str, cutoff: str, amount: int, years: list[int], indexed: bool) -> dict:
    """Decree amount for each payment year with its provenance; history comes from past versions."""
    version, hit = _article(law, article, cutoff)
    pos = won_list(hit["text"]).index(amount)
    start = int(version["effective"][:4])
    history = {start: amount}
    if indexed:
        for y in range(start - GROWTH_YEARS + 1, start):
            v, h = _article(law, article, f"{y}-07-01")
            vals = won_list(h["text"]) if h else []
            if v and len(vals) > pos:
                history[y] = vals[pos]
    by_year, note = extend(history, years, indexed)
    past = ", ".join(f"{y}년 {v:,}원" for y, v in sorted(history.items()))
    return dict(by_year=by_year, note=note,
                source=f"「{law}」 {article} ({version['effective'][:4]}.{version['effective'][4:6]}.{version['effective'][6:]} 시행본, 법령정보센터)",
                quote=hit["text"][:200], history=past)


def past_amounts(law: str, article: str, cutoff: str, amount: int) -> dict[int, int]:
    """Distinct yearly amounts this decree slot took over the latest years ({} when unreadable)."""
    try:
        history = law_amount(law, article, cutoff, amount, [int(cutoff[:4])], True)["history"]
    except Exception:  # noqa: BLE001 — unreadable history: no advice
        return {}
    seen: dict[int, int] = {}
    for y, v in sorted((int(y), int(v.replace(",", ""))) for y, v in re.findall(r"(\d{4})년 ([\d,]+)원", history)):
        if v not in seen.values():
            seen[y] = v
    return seen


def multiplier_in_law(law: str, article: str, cutoff: str, value: float) -> tuple[str, str]:
    """(quote, '') when the article in force on the cutoff states this multiplier ('1.5배수', '150퍼센트'),
    else ('', problem). Raises when law.go.kr cannot be read."""
    version, hit = _article(law, article, cutoff)
    if not version:
        return "", f"「{law}」의 {cutoff} 당시 시행 버전을 찾지 못함(법령 정식 명칭 확인)"
    if not hit:
        return "", f"「{law}」({version['effective']} 시행)에 {article}가 없음"
    flat = re.sub(r"\s+", "", hit["text"])
    pct = round(value * 100)
    pat = rf"(?<![\d.]){re.escape(f'{value:g}')}배(수)?|(?<![\d.]){pct}퍼센트|100분의{pct}(?!\d)"
    if not (m := re.search(pat, flat)):
        return "", f"「{law}」 {article}에 {value:g}배({pct}퍼센트)가 없음"
    return f"「{law}」 {article} ({version['effective'][:4]}.{version['effective'][4:6]}.{version['effective'][6:]} 시행): …{flat[max(0, m.start() - 60):m.end() + 20]}…", ""

