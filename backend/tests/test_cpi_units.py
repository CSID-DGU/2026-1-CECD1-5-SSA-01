from backend.nabo_style import support_amounts


def test_low_inflation_years_stay_percent(monkeypatch):
    """0.4%·0.5% 같은 저물가 해를 40%·50%로 읽지 않는다(한 행 안의 값은 같은 단위)."""
    row = dict(id="r", name="소비자물가상승률 전망", document="전망", unit="%", published_at="2024-01-01",
               source_bill="x", value={"2019": 0.4, "2020": 0.5, "2021": 2.5})
    monkeypatch.setattr(support_amounts.ledger, "all_rows", lambda: [row])
    rates, got = support_amounts.cpi_forecast("2025-01-01", "y", 2019)
    assert got is row
    assert rates == {2019: 0.004, 2020: 0.005, 2021: 0.025}


def test_delegation_paragraph_is_not_a_duty():
    """'…부령으로 정한다'·'요청받은 자는 따라야 한다' 문단 때문에 '할 수 있다' 조문이 의무로 바뀌지 않는다."""
    from backend.nabo_style import factor_candidates as fc
    s = ("제16조(지원시스템구축ㆍ운영) ①장관은지원시스템을구축ㆍ운영할수있다. ②장관은관계기관에자료의제공을요청할수있다. "
         "이경우요청받은자는정당한사유가없으면이에따라야한다. ③그밖에지원시스템구축ㆍ운영등에필요한사항은보건복지부령으로정한다.")
    assert [c["kind"] for c in fc.candidates(s)] == ["재량 지원"]


def test_percent_row_matches_fraction_multiplier():
    """원장 % 행(72.06)을 비율 칸에 소수(0.7206)로 넣으면 같은 값으로 인정한다."""
    from backend.nabo_style import lump
    row = dict(id="r", name="유배우자율", unit="%", value=72.06)
    assert lump._in_row_mult(row, 0.7206)
    assert not lump._in_row_mult(row, 0.5)


def test_percent_row_above_one_hundred_matches_multiplier():
    """인건비 대비 기본경비 비중 102.8% 행은 비율 칸 1.028과 같은 값이다."""
    from backend.nabo_style import lump
    row = dict(id="r", name="위원회 인건비 대비 기본경비·사업비 비중", unit="%(기본경비)", value=102.8)
    assert lump._in_row_mult(row, 1.028)
    assert not lump._in_row_mult(row, 1.5)
