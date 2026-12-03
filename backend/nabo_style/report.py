"""비용추계서 초안 (NABO 회답서 체계) — HTML, downloaded as HWPX or PDF.

Layout follows NABO estimates: 머리표(의안번호·의뢰인·회답일·추계번호) → Ⅰ. 비용추계 결과
(❑ 요약문 + [표 1] 연도별, 단위 백만원) → Ⅱ. 재정수반요인 → Ⅲ. 비용추계의 전제와 상세내역
(추계 여부표, 총괄적 전제 + 각주 자료, 산식·연도별 상세) → Ⅳ. 검토 필요 사항.
Every sentence is generated from the verified run (no model call here), so the draft can
never state a number that is not in the calculation.
"""
from __future__ import annotations

import html
import re
import time

E = html.escape

STYLE = """@page { size: A4; margin: 22mm 20mm; }
body { font-family: 'Batang','Noto Serif KR','Malgun Gothic',serif; color:#111; max-width: 820px; margin: 24px auto; padding: 0 16px; line-height: 1.75; font-size: 14.5px; background:#fff; }
.bar { position: sticky; top: 0; background:#fff; border-bottom:1px solid #ddd; padding:10px 0; display:flex; gap:8px; justify-content:flex-end; font-family: system-ui,sans-serif; }
.bar button, .bar a { font: 600 13px system-ui; border:1px solid #1d3f8f; background:#1d3f8f; color:#fff; border-radius:8px; padding:7px 14px; cursor:pointer; text-decoration:none; }
.bar a { background:#fff; color:#1d3f8f; }
.draft { font-family: system-ui,sans-serif; font-size:12px; color:#b45309; border:1px solid #f59e0b; background:#fffbeb; padding:6px 10px; border-radius:6px; margin:12px 0; }
table { border-collapse: collapse; width:100%; margin: 8px 0 4px; font-size: 13px; }
th, td { border:1px solid #444; padding:5px 7px; vertical-align: top; }
thead th, table.meta th { background:#eef1f6; }
td { text-align: right; } td:nth-child(n) { text-align: left; } .num td { text-align:right; } .num th { text-align:left; }
tr.sub th { font-weight: normal; padding-left: 18px; }
.c { text-align:center; }
td:first-child { white-space: nowrap; } table td:nth-child(2) { min-width: 84px; } table td:last-child { min-width: 64px; }
table.meta { width: auto; margin-left:auto; font-size: 12.5px; }
h1 { text-align:center; font-size: 22px; margin: 26px 0 2px; } .sub-t { text-align:center; margin:0 0 26px; letter-spacing: .3em; }
h2 { font-size: 17px; margin: 30px 0 8px; } h3 { font-size: 15px; margin: 20px 0 6px; }
p.q { margin: 10px 0 2px; } p.d { margin: 0 0 0 18px; }
.cap { font-size: 13px; display:flex; justify-content:space-between; margin-top: 12px; }
.note { font-size: 12px; color:#333; }
ol.foot { font-size: 11.5px; color:#333; padding-left: 20px; border-top:1px solid #999; padding-top:8px; margin-top: 28px; }
ol.foot li { word-break: break-all; }
@media print { .bar { display:none; } body { margin:0; max-width:none; font-size:11.5px; line-height:1.6; }
  table { font-size:10.5px; } th, td { padding:3px 5px; } h1 { font-size:18px; } h2 { font-size:14px; margin:20px 0 6px; }
  h3 { font-size:12.5px; margin:14px 0 4px; } .note, .cap, table.meta { font-size:10px; } ol.foot { font-size:9px; } .draft { font-size:10px; } }
"""


def _won_text(won: float) -> str:
    """13,322,743,000,000 → '13조 3,227억 4,300만원' (NABO 본문 표기)."""
    n = round(won / 1e4)  # 만원
    if abs(won) >= 1e12:  # 조 단위는 억원까지 (예: 12조 8,193억원)
        n = round(won / 1e8) * 10 ** 4
    jo, rest = divmod(n, 10 ** 8)
    eok, man = divmod(rest, 10 ** 4)
    parts = ([f"{jo:,}조"] if jo else []) + ([f"{eok:,}억"] if eok else []) + ([f"{man:,}만"] if man else [])
    return (" ".join(parts) or "0") + "원"


def _mil(won: float) -> str:
    return f"{round(won / 1e6):,}"


def _eok(won: float) -> str:
    """세수 효과 표 칸(억원, 감소는 −): 10억원 미만은 소수 첫째 자리까지."""
    v = -won / 1e8
    return f"{v:,.1f}" if abs(v) < 10 else f"{round(v):,}"


def _eok_text(won: float) -> str:
    """세법 추계 본문 표기: 3조 2,741억원 · 517억원 · 1.7억원."""
    if abs(won) >= 1e12:
        jo, eok = divmod(round(won / 1e8), 10 ** 4)
        return f"{jo:,}조" + (f" {eok:,}억원" if eok else "원")
    return f"{won / 1e8:.1f}억원" if abs(won) < 1e9 else f"{round(won / 1e8):,}억원"


def _value(v, unit: str) -> str:
    if isinstance(v, dict) and "national" in v:
        return f"국가 {v['national']:.0%} · 지방자치단체 {v['local']:.0%}"
    if isinstance(v, dict):
        if (unit or "").startswith("원") and any(isinstance(x, (int, float)) and abs(x) >= 1e8 for x in v.values()):
            return ", ".join(f"{k}년 {_won_text(abs(x))}{unit[1:]}" for k, x in v.items())  # 2026년 2조원
        return ", ".join(f"{k}년 {x:,.0f}" for k, x in v.items()) + f" {unit}"
    if isinstance(v, list):  # 하한 ~ 상한 (각각 연도별 값일 수도 있다)
        return " ~ ".join(_value(x, "").strip() if isinstance(x, dict) else f"{x:,.0f}" for x in v) + f" {unit}"
    if isinstance(v, float) and abs(v) < 1:
        return f"{v:.2%}"
    if isinstance(v, (int, float)) and abs(v) >= 1e8 and (unit or "").startswith("원"):  # 2조원 · 52억 8,100만원/년
        return _won_text(abs(v)) + unit[1:]
    return f"{abs(v):,.0f} {unit}" if isinstance(v, (int, float)) else f"{v} {unit}"


def _josa(word: str, pair: str = "은는") -> str:
    """Korean particle after a word: 은/는, 이/가, 을/를, 으로/로."""
    word = re.sub(r"\s*\([^()]*\)\s*$", "", word)  # particle follows the word before a trailing (…)
    ch = (word.rstrip(" )]」") or " ")[-1]
    code = ord(ch) - 0xAC00
    if not 0 <= code <= 11171:
        batchim = ch.isdigit() and ch in "013678"  # '%'(퍼센트)·영문 약어 등은 받침 없음
    else:
        batchim = code % 28 != 0
    if pair == "으로":
        return "로" if not batchim or code % 28 == 8 else "으로"
    return pair[0] if batchim else pair[1]


def _short(name: str) -> str:
    """'수용자 · 교정시설 수용자 수(…) 대상자 수' → '교정시설 수용자 수(…)' for parts of a summed group."""
    name = re.sub(r"\s*대상자 수$", "", name)
    return name.split(" · ", 1)[1] if " · " in name else name


def _clean_origin(origin: str) -> str:
    return re.sub(r"\s*·\s*⚠.*$", "", origin)


def _amount_words(g: dict) -> str:
    """Per-person amount as the estimate states it; formula, decree and ledger amounts say where they come from."""
    kind = g.get("amount_kind", "조문 금액")
    lo, hi = g["amount_min_won"], g["amount_max_won"]
    if kind == "조문 산식":
        text = f"{g['amount_base']}의 {g['amount_ratio']:.0%}"
    elif kind == "법령 금액":
        text = f"「{g['amount_law']}」 {g['amount_article']}의 {lo:,}원" + ("" if lo == hi else f"~{hi:,}원")
    elif kind == "원장 금액":
        text = "고시·지침상 금액"
    else:
        return f"{lo:,}원" + ("" if lo == hi else f"~{hi:,}원")
    if g.get("amount_analog"):
        text = f"{g['amount_analog']} 기준({text})의 " + "·".join(f"{x:.0%}" for x in g["amount_scenarios"])
    return text


def build(case: dict, state: dict) -> str:
    design = state.get("design") or {}
    title = case["bill"]["title"] or design.get("bill_title", "")
    kind = "개정안" if "개정" in title else "제정안"
    scen = list(case["scenarios"].items())
    main_name, main = scen[0]
    years = sorted(main["by_year"])
    # 추계할 요인이 모두 기준 자료·입력 대기라 금액이 아직 없는 실행: '0원으로 추계됨' 대신 미산출로 쓴다
    pending = not years or all(not sc["total"] for _, sc in scen)
    span = (f"{years[0]}년" if len(years) == 1 else f"{years[0]}년부터 {years[-1]}년까지 {len(years)}년간") if years else ""
    groups = [g for g in design.get("groups", []) if g["sign"] > 0]
    amount = groups[0] if groups else (design.get("groups") or [None])[0]
    single = "(단년도 추계)" if len(years) == 1 else f"(연평균 {_won_text(main['total'] / len(years))})" if years else ""
    if len(scen) > 1 and scen[1][0] == "상한":
        total_txt = f"{_won_text(main['total'])}(하한) ~ {_won_text(scen[1][1]['total'])}(상한)"
    elif len(scen) > 1:  # 선례처럼 시나리오1·2 (2207363: 4,064억원~5,119억원)
        lo, hi = sorted((main["total"], scen[1][1]["total"]))
        total_txt = f"총 {_won_text(lo)}~{_won_text(hi)}"
    else:
        total_txt = f"총 {_won_text(main['total'])}{single}" if len(years) > 1 else f"{_won_text(main['total'])}{single}"
    if amount:
        per = "매월 " if amount["times_per_year"] == 12 else ""
        words = _amount_words(amount)
        lead = (f"{kind}에 따라 지급대상자에게 1인당 {per}{words}{_josa(words, '을를')} 지급할 경우 추가재정소요는 "
                f"{span} {total_txt}으로 추계됨")
    else:  # 위원회·총액형: 인원 × 1인당 지급액이 아닌 비용
        lead = f"{kind}에 따른 추가재정소요는 {span} {total_txt}으로 추계됨"
    if pending:
        lead = f"{kind}에 따른 추가재정소요는 기준 금액 자료를 확보하지 못해 아직 산출하지 못함(자료 확보 후 산출)"
    split = main.get("national"), main.get("local")
    revenue = main.get("revenue") or 0
    tax_only = revenue > 0 and abs(main["total"] - revenue) < 1
    if revenue > 0:  # 세수 효과(재정수입 감소): 국회예산정책처 세법 추계 문장
        rev_years = sorted(main.get("revenue_by_year") or {})
        rspan = (f"{rev_years[0]}년" if len(rev_years) == 1 else
                 f"{rev_years[0]}년부터 {rev_years[-1]}년까지 {len(rev_years)}년간") if rev_years else span
        avg = f"(연평균 {_eok_text(revenue / len(rev_years))})" if len(rev_years) > 1 else ""
        rev_lead = f"재정수입은 {rspan} 총 {_eok_text(revenue)}{avg} 감소할 것으로 추계됨"
        named = [f["title"] for f in (case.get("reply") or {}).get("factors", []) if f.get("decision") == "추계"]
        about = (f"{', '.join(named[:2])}{' 등' if len(named) > 2 else ''}에 관한 " if named else "")
        lead = f"{about}{kind}에 따라 {rev_lead}" if tax_only else f"{lead[:-len('으로 추계됨')]}으로, {rev_lead}"
    tax_cards = [s for s in case["sources"] if (s.get("grade") or "").startswith("세수 효과") and isinstance(s.get("value"), dict)]
    missing = (case.get("ai") or {}).get("missing_factors") or []
    lead_more = "".join(  # 추계하기로 했지만 기준 자료가 없어 금액에 못 넣은 요인: 숨기지 않고 밝힌다
        f"<p class='d'>◦ {E(m['clause_id'])}({E(m['title'])}){_josa(m['clause_id'])} 기준 자료({'감면 실적' if revenue > 0 else '단가·수량'} 등)를 확보하지 못해 "
        + ("금액을 산출하지 못함</p>" if pending else "이번 추계 금액에 포함하지 못함"
           f" — 자료를 받아 반영하면 {'재정수입 감소' if revenue > 0 else '추가재정소요'}는 제시된 금액보다 커질 수 있음</p>")
        for m in missing)

    # Ⅰ [표 1]
    head = "".join(f"<th>{y}</th>" for y in years) + ("<th>합계</th>" if len(years) > 1 else "")
    rows = []
    unit = "억원" if tax_only else "백만원"
    if revenue > 0:
        rby = main.get("revenue_by_year") or {}
        if not tax_only:
            spend = {y: main["by_year"][y] - rby.get(y, 0) for y in years}
            rows.append(f"<tr><th>추가재정소요</th>{''.join(f'<td>{_mil(spend[y])}</td>' for y in years)}"
                        + (f"<td>{_mil(sum(spend.values()))}</td>" if len(years) > 1 else "") + "</tr>")
        fmt = _eok if tax_only else (lambda w: _mil(-w))  # 세수만이면 억원, 지출과 섞이면 백만원(감소는 −)
        per_item = len(tax_cards) + len(missing) > 1
        for c in tax_cards if per_item else []:  # 국회예산정책처 세법 추계 [표 1]: 감면 항목마다 한 줄
            cl = re.search(r"안 제\d+조(의\d+)?", c["name"])
            label = re.split(r" \(안 ", c["name"])[0] + (f" ({cl.group(0)})" if cl else "")
            rows.append(f"<tr><th>{E(label)}</th>{''.join(f'<td>{fmt(c['value'].get(y, 0))}</td>' for y in years)}"
                        + (f"<td>{fmt(sum(c['value'].values()))}</td>" if len(years) > 1 else "") + "</tr>")
        for m in missing if per_item else []:
            rows.append(f"<tr><th>{E(m['title'])} ({E(m['clause_id'])})</th><td colspan='{len(years) + (len(years) > 1)}' class='c'>"
                        "자료 확보 후 산출</td></tr>")
        rows.append(f"<tr><th>{'합계' if per_item else '재정수입 감소'}</th>{''.join(f'<td>{fmt(rby.get(y, 0))}</td>' for y in years)}"
                    + (f"<td>{fmt(revenue)}</td>" if len(years) > 1 else "") + "</tr>")
        if tax_only and split[0] and split[1]:  # 부가가치세 등: 국세·지방세(지방소비세) 몫
            nat = split[0] / main["total"]
            for label, r in (("국세", nat), ("지방세", 1 - nat)):
                rows.append(f"<tr class='sub'><th>- {label}({r:.1%})</th>{''.join(f'<td>{fmt(rby.get(y, 0) * r)}</td>' for y in years)}"
                            + (f"<td>{fmt(revenue * r)}</td>" if len(years) > 1 else "") + "</tr>")
            lead_more = (f"<p class='d'>◦ 국세는 총 {_eok_text(revenue * nat)}, 지방세는 총 {_eok_text(revenue * (1 - nat))} 감소</p>"
                         + lead_more)
    for name, sc in ([] if revenue > 0 else scen):
        label = "추가재정소요" if len(scen) == 1 else f"추가재정소요({name})"
        cells = "".join(f"<td>{_mil(sc['by_year'][y])}</td>" for y in years)
        rows.append(f"<tr><th>{E(label)}</th>{cells}{f'<td>{_mil(sc['total'])}</td>' if len(years) > 1 else ''}</tr>")
    if split[1] and revenue <= 0:  # 세수 효과는 국세·지방세 구분을 [표 1] 제목·본문으로 (국비·지방비 부담 아님)
        ratio = split[0] / main["total"] if main["total"] else 0
        for label, r in (("국비", ratio), ("지방비", 1 - ratio)):
            cells = "".join(f"<td>{_mil(main['by_year'][y] * r)}</td>" for y in years)
            tot = f"<td>{_mil(main['total'] * r)}</td>" if len(years) > 1 else ""
            rows.append(f"<tr class='sub'><th>{label}({r:.0%})</th>{cells}{tot}</tr>")
    if pending:
        head, rows = "<th>금액</th>", ["<tr><th>추가재정소요</th><td class='c'>자료 확보 후 산출</td></tr>"]
    period = (years[0] + ("" if len(years) == 1 else "~" + years[-1]) + "년") if years else "자료 확보 후 산출"

    # Ⅱ 재정수반요인
    factors = (case.get("reply") or {}).get("factors", [])
    if factors:
        fin = "".join(
            f"<tr><td>{i}</td><td>{E(f['clause_id'])}<br>({E(f['title'])})</td><td>{E(f['content'])}</td>"
            f"<td>{'의무규정' if f.get('mandatory') else '재량규정'}</td></tr>" for i, f in enumerate(factors, 1))
    else:
        fin = "".join(
            f"<tr><td>{i}</td><td>안 {E(c['id'])}</td><td>{E(c['quote'])}</td><td>{E(c.get('role') or '')}</td></tr>"
            for i, c in enumerate(case["clauses"], 1))

    # Ⅲ-1 추계 여부
    if factors:
        est_rows = [f"<tr><td>{i}</td><td>{E(f['clause_id'])}<br>({E(f['title'])})</td>"
                    f"<td class='c'>{'○' if f['decision'] == '추계' else '×'}</td>"
                    f"<td>{'-' if f['decision'] == '추계' else E(_ground(f)) + _why(f)}</td></tr>"
                    for i, f in enumerate(factors, 1)]
    else:
        est_rows = []
    est_rows = est_rows or [f"<tr><td>{i}</td><td>안 {E(c['id'])}</td><td class='c'>○</td><td>-</td></tr>"
                for i, c in enumerate([c for c in case["clauses"] if c.get("role") in ("지급대상", "지급액")], 1)]
    n0 = len(est_rows)
    if not factors:
        est_rows += [f"<tr><td>{n0 + i}</td><td>{E(e['item'])}</td><td class='c'>×</td><td>{E(e['reason'])}</td></tr>"
                     for i, e in enumerate(case["not_estimated"], 1)]
    for f in []:  # factors are already one row each above
        if f["decision"] == "추계" and f["cost_type"] == "현금지원금":
            continue
        why = (f"{_ground(f)}" if f["decision"] != "추계"
               else f"{f['cost_type']} 유형 — 자동 추계 대상 아님(담당자 추계 필요)")
        est_rows.append(f"<tr><td>{len(est_rows) + 1}</td><td>{E(f['clause_id'])}({E(f['title'])})</td>"
                        f"<td class='c'>×</td><td>{E(why)}</td></tr>")

    # Ⅲ-2 총괄적 전제 (+각주)
    notes, premises = [], []
    for s in case["sources"]:
        if s["grade_key"] == "bill":
            continue
        notes.append(f"자료: {_clean_origin(s['origin'])}" + (f" ({s['url']})" if s.get("url") else ""))
        why = re.split(r" · ((GPT|AI) 선택 이유|원장에 없어 (GPT|AI) 웹 검색)", s.get("why") or "")[0]
        why = re.sub(r"\s*·\s*한계:.*", "", why)
        why = why.split(" · 같은 조문 집단의 일부로 합산")[0]
        limit = re.search(r"한계:\s*(.*)", s.get("why") or "")
        note = "" if "정답" in (s.get("note") or "") else s.get("note") or ""
        note = "; ".join(x.strip() for x in re.split(r"[.;]\s*", note) if x.strip() and "공개일" not in x)
        if not amount:  # 위원회·총액형: 항목 이름과 연도별 금액, 산식·근거는 ◦ 줄로 나눠 적는다
            steps = [x.strip() for x in (s.get("why") or "").split(" · ") if x.strip()]
            shown = (", ".join(f"{k}년 {_eok_text(x)}" for k, x in s["value"].items())
                     if s in tax_cards else _value(s['value'], s.get('unit') or ''))
            premises.append(f"<p class='q'>❑ {E(s['name'])}: {E(shown)}"
                            f"<sup>{len(notes)})</sup></p>" + "".join(f"<p class='d'>◦ {E(x)}</p>" for x in steps)
                            + (f"<p class='d'>－ 유의사항: {E(note)}</p>" if note else ""))
            continue
        label = _short(s["name"]) if s["unit"] != "ratio" else s["name"]
        bare = re.sub(r"\s*\([^()]*\)\s*$", "", label)
        label = label if bare.endswith(("수", "인원", "인구", "액", "율", "비율")) else f"{label} 수"
        premises.append(
            f"<p class='q'>❑ {E(label)}{_josa(label)} {E(_value(s['value'], s['unit'] if s['unit'] != 'ratio' else ''))}"
            f"<sup>{len(notes)})</sup>{'을' if s['unit'] != 'ratio' else '을'} 적용함</p>"
            + (f"<p class='d'>◦ {E(why)}</p>" if why else "")
            + (f"<p class='d'>－ 한계: {E(limit.group(1))}</p>" if limit else "")
            + (f"<p class='d'>－ 유의사항: {E(note)}</p>" if note else ""))
    years_why = design.get("payment_years_why") or ""
    premises.append(f"<p class='q'>❑ 추계기간은 {E(span)}으로 설정함</p>"
                    + (f"<p class='d'>◦ {E(years_why)}</p>" if years_why.strip() else ""))
    sp = design.get("split") or {}
    if sp.get("in_bill") and sp.get("national_ratio") == 1:
        premises.append(f"<p class='q'>❑ 지급에 필요한 비용은 안 {E(sp['clause_id'])}에 따라 국가가 전액 부담하는 것으로 가정함</p>")
    for e in case["not_estimated"]:
        premises.append(f"<p class='q'>❑ {E(e['item'])}{_josa(e['item'])} 추계에서 제외함</p><p class='d'>◦ {E(e['reason'])}</p>")

    # Ⅲ-3 상세 계산
    detail, total_people = [], 0
    for g in design.get("groups", []):
        srcs = [s for s in case["sources"] if s["name"] == f"{g['name']} 대상자 수"
                or s["name"].startswith(f"{g['name']} · ")]
        nums = [s["value"] for s in srcs if isinstance(s["value"], (int, float))]
        people = sum(abs(v) for v in nums) if nums else None
        if people is not None:
            total_people += people * g["sign"]
        detail.append(
            f"<tr><td>{'－' if g['sign'] < 0 else '＋'} {E(g['name'])}</td>"
            f"<td>{E(_value(people, '명')) if people is not None else '근거 없음'}</td>"
            f"<td>{E(_amount_words(g))}"
            f"{' × 12개월' if g['times_per_year'] == 12 else ''}</td><td>안 {E(g['amount_clause_id'])}</td></tr>")
        if len(srcs) > 1:
            detail += [f"<tr class='sub'><td>　· {E(_short(s['name']))}</td><td>{E(_value(s['value'], '명'))}</td>"
                       f"<td></td><td></td></tr>" for s in srcs]
    if not amount:  # 위원회·총액형: 근거 카드마다 산식 한 줄
        detail = [f"<tr><td>{E(s['name'])}</td><td>{E(_value(s['value'], s.get('unit') or ''))}</td>"
                  f"<td>{E(s.get('why') or '')}</td><td>{E(s.get('grade') or '')}</td></tr>" for s in case["sources"]]
    simple = bool(amount) and len(years) == 1 and all(g["amount_min_won"] == g["amount_max_won"] == amount["amount_min_won"]
                                     and g["times_per_year"] <= 1 for g in design.get("groups", []))
    if simple and all("근거 없음" not in d for d in detail):
        detail.append(f"<tr><th>지급대상자 합계</th><th>{total_people:,.0f} 명</th>"
                      f"<th>{amount['amount_min_won']:,}원</th><th>{_won_text(main['total'])}</th></tr>")

    # Ⅳ 검토 필요
    review = [f"<li>{E(c['item'])}: {E(c['text'])}</li>" for c in case["ai"]["checks"] if not c["ok"]]
    review += [f"<li>{E(s['name'])}: 근거 등급 ‘{E(s['grade'])}’ — 원 통계로 대체 검토 필요</li>"
               for s in case["sources"] if s["grade_key"] in ("assumption", "missing")]
    review += [f"<li>{E(n['name'])}: 사용자 입력 필요 — {E(n['reason'])}</li>" for n in case["ai"]["needs_input"] if not n.get("done")]

    today = time.strftime("%Y. %-m. %-d.")
    foot = "".join(f"<li>{E(n)}</li>" for n in notes)
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<title>{E(title)} 비용추계서(초안)</title>
<style>
{STYLE}</style></head><body>
<div class="bar"><a href="?format=hwpx">HWPX로 받기</a><a href="?format=pdf">PDF로 받기</a></div>
<table class="meta"><tr><th>의안번호</th><td>{E(case['bill']['no'])}</td><th>의뢰인</th><td>{E((case['bill'].get('proposer') or '').split(' 등')[0].split(' 외')[0])}</td></tr>
<tr><th>작성일</th><td>{today}</td><th>추계번호</th><td></td></tr></table>
<h1>{E(title)}</h1><p class="sub-t">【비용추계서(초안)】</p>

<h2>Ⅰ. 비용추계 결과</h2>
<p class="q">❑ {E(lead)}</p>{lead_more}
{f"<p class='d'>◦ (국비) {_won_text(split[0])} · (지방비) {_won_text(split[1])}</p>" if split[1] and revenue <= 0 else ""}
<div class="cap"><span>[표 1] {kind}에 따른 {'재정수입 변화' if tax_only else '추가재정소요'}: {period}</span><span>(단위: {unit})</span></div>
<table class="num"><thead><tr><th>구분</th>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>
<p class="note">{"주: 세수 효과는 징수 기준이며, 감면 실적 추이에 대한 가정을 바탕으로 한 것으로 납세자의 행태 변화는 고려하지 않음" if tax_only else "주: 본 추계 결과는 지급대상자 수 및 1인당 지급금액에 대한 가정을 바탕으로 작성한 것으로, 실제 지급대상자 수 및 지급금액에 따라 재정소요액은 달라질 수 있음" if amount else "주: 본 추계 결과는 기준 금액·수량·비율 등에 대한 가정을 바탕으로 작성한 것으로, 실제 재정소요액은 달라질 수 있음"}</p>

<h2>Ⅱ. 재정수반요인</h2>
<table><thead><tr><th>연번</th><th>조·항</th><th>주요내용</th><th>비고</th></tr></thead><tbody>{fin}</tbody></table>

<h2>Ⅲ. 비용추계의 전제와 상세내역</h2>
<h3>1. 재정수반요인별 추계 여부</h3>
<table><thead><tr><th>연번</th><th>조·항(항목)</th><th>추계여부</th><th>비고(추계 미실시 사유)</th></tr></thead><tbody>{''.join(est_rows)}</tbody></table>
<h3>2. 비용추계의 총괄적 전제</h3>
{''.join(premises)}
<h3>3. 추계 산식 및 상세내역</h3>
<p class="q">❑ {E(case['formula']['text'])}</p>
<table><thead><tr>{"<th>대상 그룹</th><th>대상자 수</th><th>1인당 지급액</th><th>근거 조문</th>" if amount else "<th>항목</th><th>연도별 금액</th><th>산식·근거</th><th>근거 등급</th>"}</tr></thead><tbody>{''.join(detail)}</tbody></table>

<h2>Ⅳ. 검토 필요 사항</h2>
{'<ul>' + ''.join(review) + '</ul>' if review else '<p>자동 검증에서 확인이 필요한 항목이 없음</p>'}
<ol class="foot">{foot}</ol>
<p class="note">작성: 비용추계 자동화 시스템 (조문 분석·근거 선택 AI, 계산·검증 코드) · 검토자: ________</p>
</body></html>"""


GROUND = {"1호": "제1호: 예상 비용이 연평균 10억원 미만이거나 한시적인 경비로서 총 30억원 미만",
          "2호": "제2호: 비용추계의 대상이 국가안전보장·군사기밀에 관한 사항",
          "3호": "제3호: 의안의 내용이 선언적·권고적인 형식으로 규정되는 등 기술적으로 추계가 어려운 경우",
          "기존사업명문화": "기존 실시 중인 사업의 명문화"}


def _why(f: dict) -> str:
    """First sentence of the factor's own reason, so the 3호 row says why this clause cannot be estimated."""
    first = re.split(r"(?<=[다음함])[.]\s|\n", (f.get("reason") or "").strip())[0].strip().rstrip(".")
    return f"<br>－ {E(first)}" if first else ""


def _ground(f: dict) -> str:
    g = GROUND.get(f["decision"], f["decision"])
    return g + (f" ({f['existing_program']})" if f["decision"] == "기존사업명문화" and f["existing_program"] else "")


def _page(title: str, sub: str, body: str, run_id: str, model: str, bill: dict) -> str:
    today = time.strftime("%Y. %-m. %-d.")
    proposer = (bill.get("proposer") or "").split(" 등")[0].split(" 외")[0]
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<title>{E(title)} {E(sub)}(초안)</title>
<style>
{STYLE}</style></head><body>
<div class="bar"><a href="?format=hwpx">HWPX로 받기</a><a href="?format=pdf">PDF로 받기</a></div>
<table class="meta"><tr><th>의안번호</th><td>{E(bill['no'])}</td><th>의뢰인</th><td>{E(proposer)}</td></tr>
<tr><th>작성일</th><td>{today}</td><th>추계번호</th><td></td></tr></table>
<h1>{E(title)}</h1><p class="sub-t">【{E(sub)}(초안)】</p>
{body}
<p class="note">작성: 비용추계 자동화 시스템 (재정수반요인 판단 AI, 인용 대조·회답 유형 결정 코드) · 검토자: ________</p>
</body></html>"""


GENERIC_WORDS = re.compile(r"(정보)?시스템|정보체계|위원회|협의회|과태료|벌칙|구축|운영|설치|지원|실시|신설|관리|"
                           r"등|기능|구성|조직|업무|사업|계획|기본계획|시행계획|조사|실태조사|교육|홍보|모니터링")


# NABO's most common basis is a comparable unit cost ('유사사례 단가'): show the closest ones for the factor's kind
ANALOGUES = [
    (r"기본계획|종합계획|시행계획|투자전략|발전계획", ["plan_study", "plan_study_local"]),
    (r"실태조사|현황조사|통계", ["survey"]),
    (r"(시스템|정보체계|전산|정보망|플랫폼).*(기능|항목|고도화|추가|연계|개선)|(기능|항목|고도화|추가|연계|개선).*(시스템|정보체계|전산)",
     ["system_feature"]),
    (r"시스템|정보체계|전산|정보망|플랫폼", ["system_build", "system_isp", "system_ops"]),
]


LOCAL = r"시ㆍ도|시·도|시ㆍ군ㆍ구|시·군·구|지방자치단체|지역계획|시장ㆍ군수|시장·군수|광역"


def _analogues(case: dict) -> list[str]:
    from backend.nabo_style.ledger import analogs
    from backend.nabo_style.precedents import _grams
    out, used = [], set()
    for f in case["reply"]["factors"]:
        text = f"{f['title']} {f['content']}"
        for pat, kinds in ANALOGUES:
            if not re.search(pat, text):
                continue
            g = _grams(text)
            for kind in kinds:
                if kind in used or (kind == "plan_study_local" and not re.search(LOCAL, text)):
                    continue
                used.add(kind)
                rows = analogs(kind, case["cutoff"], exclude_bill=case["bill"]["no"])
                rows.sort(key=lambda r: len(g & _grams(r["name"])), reverse=True)  # stable: newest first among ties
                for r in rows[:3]:
                    year = f" ({r['reference_year']}년)" if r.get("reference_year") else ""
                    out.append(f"<tr><td>{E(r['name'].split(' — ')[0])}</td><td>{E(r['name'].split(' — ', 1)[-1])}{year}</td>"
                               f"<td>{r['value'] / 1e6:,.1f} 백만원</td>"
                               f"<td>{E(r['publisher'])} · {E(r['document'][:40])}</td></tr>")
            break  # one kind group per factor: a feature change is not also a new build
    return out


def _references(case: dict) -> str:
    """[참고자료]: ledger statistics that name every keyword of a factor, and earlier NABO decisions on similar clauses."""
    from backend.nabo_style.display import as_of_ko, unit_ko
    from backend.nabo_style.ledger_search import expand, search
    d, cutoff = case["reply"], case["cutoff"]
    stats, seen = [], set()
    for f in d["factors"]:
        query = re.sub(r"(의)?(설치|구축|운영|지원|실시|신설|등|ㆍ|·)+$", "", re.sub(r"\s+", "", f["title"] or ""))
        core, _ = expand(query)
        specific = [c for c in core if not GENERIC_WORDS.fullmatch(c) and len(c) >= 2]
        if not specific:  # only generic words (시스템·위원회·과태료…) — any match would be a coincidence
            continue
        rows, _ = search(query, cutoff, limit=10, exclude_bill=case["bill"]["no"])
        for r in rows:
            name = re.sub(r"\s+", "", r.get("name", ""))
            if r["id"] in seen or not all(c in name for c in specific):
                continue
            seen.add(r["id"])
            v = r.get("value")
            val = (", ".join(f"{k}년 {x:,.0f}" for k, x in list(v.items())[-5:]) if isinstance(v, dict)
                   else f"{v:,.0f}" if isinstance(v, (int, float)) else str(v))
            stats.append(f"<tr><td>{E(r['name'][:40])}</td><td>{E(val)} {E(unit_ko(r.get('unit')) or '')}</td>"
                         f"<td>{E(as_of_ko(r.get('as_of') or r.get('reference_year')) or '')}</td>"
                         f"<td>{E((r.get('publisher') or '') + ' ' + (r.get('document') or ''))[:60]}</td></tr>")
            if len(stats) >= 6:
                break
    prec = "".join(
        f"<tr><td>{E(p['bill_name'][:28])}({E(p['bill_no'])})</td><td>{E(p['title'][:24])}</td>"
        f"<td class='c'>{E(p['decision'])}</td><td>{E(re.sub(r'^[◦❑·\-–―\s]*', '', p.get('reason') or '')[:80])}</td></tr>"
        for p in d.get("precedents", [])[:4])
    body = "<h2>[참고자료]</h2>"
    titles = ", ".join(dict.fromkeys(f["title"] for f in d["factors"] if not f.get("revenue")))
    body += ("<h3>관련 통계 (기준정보 원장, 발의일 이전 공개)</h3><table><thead><tr><th>지표</th><th>값</th><th>기준시점</th>"
             f"<th>출처</th></tr></thead><tbody>{''.join(stats)}</tbody></table>" if stats
             else f"<p class='q'>❑ 관련 통계: 기준정보 원장에서 찾지 못함 — {E(titles)}의 대상·실적 자료는 소관 부처 확인 필요</p>")
    analogues = _analogues(case)
    if analogues:
        body += ("<h3>유사사례 단가 (이전 비용추계서에서 쓴 값 — 추계한다면 참고)</h3><table><thead><tr><th>구분</th><th>항목</th>"
                 f"<th>값</th><th>출처</th></tr></thead><tbody>{''.join(analogues)}</tbody></table>")
    if prec:
        body += ("<h3>비슷한 조문에 대한 이전 판단 (국회예산정책처 회답)</h3><table><thead><tr><th>의안</th><th>조문</th>"
                 f"<th>판단</th><th>사유</th></tr></thead><tbody>{prec}</tbody></table>")
    return body


def build_reply(case: dict) -> str:
    """Draft for a bill stopped at the reply-type decision: 미첨부 사유서 (규정 별지 제1호, 2023) or a decision note."""
    d, bill = case["reply"], case["bill"]
    title = bill["title"] or "의안"
    run_id, model = case["ai"].get("run_id", "draft"), case["ai"].get("model", "")
    fin = "".join(
        f"<tr><td>{i}</td><td>{E(f['clause_id'])}<br>({E(f['title'])})</td><td>{E(f['content'])}</td>"
        f"<td>{'의무규정' if f['mandatory'] else '재량규정'}{' · 재정수입 증가' if f.get('revenue') else ''}</td></tr>"
        for i, f in enumerate(d["factors"], 1))
    fin_table = ("<table><thead><tr><th>연번</th><th>조·항(조제목)</th><th>주요내용</th><th>비고</th></tr></thead>"
                 f"<tbody>{fin}</tbody></table>")
    if d["kind"] == "미첨부사유서":
        basis = "".join(f"<tr><td>{i}</td><td>{E(f['clause_id'])}<br>({E(f['title'])})</td><td>{E(_ground(f))}</td></tr>"
                        for i, f in enumerate(d["factors"], 1))
        detail = "".join(
            f"<p class='q'>❑ {E(f['title'])}({E(f['clause_id'])})</p><p class='d'>◦ {E(f['content'])}</p>"
            f"<p class='d'>◦ {E(f['reason'])}</p>" for f in d["factors"])
        body = f"""<h2>Ⅰ. 재정수반요인</h2>{fin_table}
<h2>Ⅱ. 미첨부 근거 규정 및 상세 사유</h2>
<h3>1. 근거 규정</h3>
<table><thead><tr><th>연번</th><th>조·항(조제목)</th><th>미첨부 근거 규정</th></tr></thead><tbody>{basis}</tbody></table>
<h3>2. 상세 사유</h3>{detail}
<h2>Ⅲ. 부대의견</h2><p class="q">❑ 없음</p>
<h2>Ⅳ. 작성자</h2><p class="q">❑ 비용추계 자동화 시스템 초안 — 담당 분석관 검토 필요</p>
{_references(case)}"""
        return _page(title, "비용추계서 미첨부 사유서", body, run_id, model, bill)

    others = "".join(f"<tr><td>{E(o['clause_id'])}<br>({E(o['title'])})</td><td>{E(o['effect'])}</td>"
                     f"<td>{E(o['content'])}</td></tr>" for o in d["others"])
    lead = {"재정수반없음": "국가·지방자치단체의 재정지출 순증가나 재정수입 순감소를 가져올 요인이 없어 비용추계서와 미첨부 사유서를 제출할 필요가 없음",
            "참고사항": "기존 실시 중인 사업을 명문화한 사항만 있어 미첨부 사유서 없이 의안의 '참고사항'에 기재함",
            "적용예외": "재정상 조치와 무관한 의안으로 비용추계 적용 예외에 해당함",
            "비용추계서": "재정수반요인이 있어 비용추계서 작성 대상이나, 자동 계산이 지원되지 않아 판단 결과까지 제공함"}[d["kind"]]
    body = f"""<h2>Ⅰ. 판단 결과</h2><p class="q">❑ {E(lead)}</p>
{f"<p class='d'>◦ {E(case['unsupported'])}</p>" if case.get('unsupported') else ""}
<p class="d">◦ {E(case.get('summary') or '')}</p>
{f"<h2>Ⅱ. 재정수반요인</h2>{fin_table}" if d["factors"] else ""}
{"<h3>재정수반요인별 추계 여부</h3><table><thead><tr><th>조·항</th><th>추계여부</th><th>비고</th></tr></thead><tbody>" + "".join(
        f"<tr><td>{E(f['clause_id'])}</td><td class='c'>{'○' if f['decision'] == '추계' else '×'}</td>"
        f"<td>{E(f['cost_type'] + ' — ' + f['reason'] if f['decision'] == '추계' else _ground(f) + ' — ' + f['reason'])}</td></tr>"
        for f in d["factors"]) + "</tbody></table>" if d["factors"] else ""}
{f"<h2>{'Ⅲ' if d['factors'] else 'Ⅱ'}. 검토한 주요 조문(재정수반요인 아님)</h2><table><thead><tr><th>조·항</th><th>판단</th><th>내용</th></tr></thead><tbody>{others}</tbody></table>" if others else ""}"""
    return _page(title, "회답 유형 판단서", body, run_id, model, bill)
