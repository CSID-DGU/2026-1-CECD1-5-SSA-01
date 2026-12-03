from backend.nabo_style import ai_pipeline as p

BRACKETS = {"합계": 100, "결정세액 있는 자": 80, **{f"{i}천만 이하": i for i in range(1, 16)}}


def _row(rid, year, published, unit="명", value=None):
    return dict(id=f"{rid}:{year}", indicator=rid, name=f"근로소득 연말정산 자녀 세액공제 인원 — 총급여 구간별, {year}년 귀속",
                document="국세통계연보 4-2-4", note="", published_at=published, reference_year=year, unit=unit,
                value=value or dict(BRACKETS), grade="공식 통계")


def test_yearly_table_shows_only_newest_year_before_cutoff(monkeypatch):
    rows = (_row("nts_wage_D1602_C", 2020, "2021-12-06"), _row("nts_wage_D1602_C", 2021, "2022-12-26"),
            _row("nts_wage_D1602_C", 2024, "2026-01-02"))
    monkeypatch.setattr(p, "_rows", lambda: rows)
    p._stale_yearly.cache_clear()
    got = p.candidates(["근로소득 연말정산 자녀 세액공제"], "2024-09-01", "0000000", 14, keep=p._lump_keep)
    assert [r["id"] for r in got] == ["nts_wage_D1602_C:2021"]  # 2024년 귀속은 발의일 뒤 공개, 2020년은 지난 해
    p._stale_yearly.cache_clear()


def test_tax_table_people_rows_reach_amount_design():
    assert p._lump_keep(_row("nts_wage_D1602_C", 2021, "2022-12-26"))
    assert not p._lump_keep(dict(_row("x", 2021, "2022-12-26"), indicator="resident_age_65plus_00"))


def test_bracket_table_is_not_cut_at_twelve():
    r = _row("nts_wage_D1602_C", 2021, "2022-12-26")
    assert len(p._brief(r)["value"]) == len(BRACKETS)
