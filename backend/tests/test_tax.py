from backend.nabo_style.research import tax_expenditures as tx


def test_relief_table_reads_years_values_and_stated_average():
    """감면 실적 표: 연도 머리줄·숫자 줄·'’20~’24년 연평균' 칸을 읽고, 평균 기간은 머리줄에 적힌 대로."""
    text = ("❑(감면실적) 동 제도의 최근 연도별 감면 실적은 불규칙한 흐름을 나타내고 있음 2019 2020 2021 2022 2023 2024p "
            "’20~’24년 연평균 감면실적 116 135 191 85 114 111 127 주: p는 잠정치임 자료: 정부, 「조세지출예산서」, 각연도 "
            "[표 2] 축사용지에 대한 양도소득세 감면 실적: 2019~2024년 (단위: 억원) (2) 추계 방법")
    [row] = tx.tables("1", "조세특례제한법 일부개정법률안", text, "2025-03-20")
    assert row["value"] == {"2019": 116, "2020": 135, "2021": 191, "2022": 85, "2023": 114, "2024": 111, "2020~2024 평균": 127}
    assert row["publisher"].endswith("「조세지출예산서」") and row["unit"] == "억원" and row["estimate_year"] == 2024


def test_growth_rate_column_is_not_taken_as_average():
    """끝 칸이 평균과 맞지 않으면(증가율 등) 그 표는 버린다."""
    text = ("2018 2019 2020 2021 2022 연평균 증가율 주민세 15.1 16.2 19.5 23.5 28.4 17.0 자료: 행정안전부, 「지방세통계연감」 "
            "[표 3] 최근 5년간 농어업인 사업소의 주민세 감면실적 (단위: 억원, %)")
    assert tx.tables("1", "지방세특례제한법 일부개정법률안", text, "2024-07-04") == []


def test_revenue_items_may_shrink():
    """세수 효과 항목은 감면 실적이 줄어드는 추세(음수 증가율)도 허용, 지출 항목은 0~20%만."""
    from backend.nabo_style import lump
    base = dict(factor="안 제1조", name="감면 연장", side="증가분", basis="과거 집행액", amount_won=53e8, amount_year=2026,
                quantity=1, ratio=1, multipliers=[], growth="지정 증가율", growth_rate=-0.019, growth_why="실적 감소 추세",
                years=[2026, 2027], national_share=1, revenue=True, source="조세지출예산서", quote="53", url="",
                published_at="2025-01-01", years_why="원천징수", why="", ledger_id="", agency_data=False,
                quantity_why="", ratio_why="", side_quote="")
    msgs = lambda it: [m for m in lump.check(dict(items=[it], not_estimated=[], side_costs=[]), [dict(clause_id="안 제1조")], "2025-03-01", {})
                       if "지정 증가율" in m]
    assert not msgs(base)
    assert msgs(dict(base, revenue=False))


def test_result_row_of_same_article_is_read_from_earlier_estimate():
    """앞선 세법 추계서의 결과표에서 같은 조의 연도별 세수효과 줄을 읽는다(항목명·조항·숫자)."""
    from backend.nabo_style import committee_calc as cc
    text = ("2025 2026 2027 2028 2029 누적 연평균 여객자동차에 대한 취득세 감면 적용기한 5년 연장(안 제70조제1항) "
            "-111 -102 -93 -85 -77 -467 -93 천연가스 버스에 대한 취득세 감면(안 제71조) -48 -40 -34 -28 -24 -173 -35 [표 1]")
    rows = cc._result_rows(text, [dict(clause_id="안 제70조")])
    assert rows == ["결과표(억원) 2025 2026 2027 2028 2029 | 누적 연평균 여객자동차에 대한 취득세 감면 적용기한 5년 연장"
                    "(안 제70조제1항) -111 -102 -93 -85 -77 -467 -93"]


def test_relief_table_with_unit_first_and_growth_in_parentheses():
    from backend.nabo_style.research import tax_expenditures as te
    text = ("(단위: 억원, %) 2018 실적 2019 실적 2020 실적 2024 잠정 조세지출액 21,176 (14.2) 22,553 (6.5) 24,698 (9.5) "
            "41,183 (4.4) 주: ( ) 안은 전년대비 증가율 자료: 기획재정부, 「조세지출예산서」, 각 연도 "
            "[표 2] 신용카드 등 사용금액에 대한 소득공제 조세지출액 (2) 추계 방법")
    rows = te.tables("1", "조세특례제한법 일부개정법률안", text, "2025-01-01")
    assert len(rows) == 1 and rows[0]["value"] == {"2018": 21176.0, "2019": 22553.0, "2020": 24698.0, "2024": 41183.0}
    assert rows[0]["estimate_year"] == 2024


def test_result_rows_read_breakdown_table_without_article_label():
    from backend.nabo_style import committee_calc as cc
    text = ("일몰연장 등(안 제126조의2①,②) -939 -39,487 -41,928 [표 1] … 세수효과 2026 2027 2028 누적 연평균 "
            "전통시장 사용분 공제율 상향조정 -939 -997 -1,059 -2,995 -998 일몰 연장 -38,490 -40,869 -79,359 -39,680 "
            "합계 -939 -39,487 -41,928 -82,354 -27,451 자료: 국회예산정책처")
    rows = cc._result_rows(text, [{"clause_id": "안 제126조의2"}])
    assert any(r.endswith("| 일몰 연장 -38,490 -40,869 -79,359 -39,680") for r in rows)
    assert not any("| 합계" in r for r in rows)
