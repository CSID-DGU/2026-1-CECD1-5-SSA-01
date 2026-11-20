import unittest
from unittest import mock

from backend.nabo_style import ai_pipeline as ap

PAGE_A = "2023년 교정시설 1일 평균 수용인원은 56,577명이다"
PAGE_B = "치료감호시설 수용인원 1,020명"
PAGE_RATE = "그중 해당 유형은 2.5%를 차지한다"
PAGE_PRICE = "생계지원 금액: 1인 가구 623,300원, 2인 가구 1,036,800원"


def part(label, value, unit, url, quote, share=1, share_url="", share_quote=""):
    return dict(label=label, value=value, unit=unit, url=url, quote=quote, publisher="법무부", document="통계",
                as_of="2023", published_at="2024-01-10", year=0, share=share, share_url=share_url, share_quote=share_quote)


def fetch(url):
    return {"https://a.go.kr": PAGE_A, "https://b.go.kr": PAGE_B, "https://r.go.kr": PAGE_RATE,
            "https://p.go.kr": PAGE_PRICE}[url]


def group(**kw):
    g = dict(name="대상", who="해당자", sign=1, amount_clause_id="제5조", amount_kind="웹 단가", amount_min_won=0,
             amount_max_won=0, amount_base="", amount_ratio=0, amount_phase=[], amount_law="", amount_article="",
             amount_queries=["생계지원 금액"], amount_indexed=False, amount_analog="긴급복지 생계지원",
             amount_scenarios=[1], amount_why="같은 성격", times_per_year=1, pay_months=0, only_years=[])
    return {**g, **kw}


@mock.patch.object(ap, "_fetch_text", side_effect=fetch)
class WebLookupTests(unittest.TestCase):
    def test_people_parts_add_up_with_their_share(self, _):
        hit = dict(name="대상", kind="인원", found=True, why="합", caveat="", missing="", parts=[
            part("교정", 56577, "명", "https://a.go.kr", "1일 평균 수용인원은 56,577명"),
            part("감호", 1020, "명", "https://b.go.kr", "치료감호시설 수용인원 1,020명", 0.025, "https://r.go.kr", "2.5%")])
        merged, problems = ap.merge_web(hit, "2024-06-01")
        self.assertEqual(problems, [])
        self.assertEqual(merged["value"], round(56577 + 1020 * 0.025))
        self.assertTrue(merged["verified"])

    def test_share_missing_from_its_page_is_rejected(self, _):
        hit = dict(name="대상", kind="인원", found=True, why="", caveat="", missing="", parts=[
            part("감호", 1020, "명", "https://b.go.kr", "치료감호시설 수용인원 1,020명", 0.3, "https://r.go.kr", "30%")])
        merged, problems = ap.merge_web(hit, "2024-06-01")
        self.assertFalse(merged["verified"])
        self.assertEqual(len(problems), 1)

    def test_unit_prices_become_low_and_high(self, _):
        hit = dict(name="대상", kind="단가", found=True, why="가구원수별", caveat="", missing="", parts=[
            part("1인", 623300, "원", "https://p.go.kr", "1인 가구 623,300원"),
            part("2인", 1036800, "원", "https://p.go.kr", "2인 가구 1,036,800원")])
        web, _problems = ap.merge_web(hit, "2024-06-01")
        amount, bad = ap._amount(group(pay_months=6), {}, {}, dict(clauses=[]), dict(bill_no="x"), "2024-06-01",
                                 [2025, 2026], web)
        self.assertEqual(bad, "")
        self.assertEqual(amount["min"], {"2025": 623300, "2026": 623300})
        self.assertEqual(amount["max"]["2026"], 1036800)
        self.assertEqual((amount["times"], amount["months"]), (6, 6))

    def test_yearly_announced_price_is_grown_from_its_history(self, _):
        web = dict(parts=[dict(label="월액", year=y, as_of=str(y)) for y in (2022, 2023, 2024)],
                   values=[100, 110, 121], verified=True, url="https://p.go.kr", publisher="고용노동부",
                   document="고시", as_of="2024", published_at="2023-08-04", quote="", why="", caveat="")
        amount, bad = ap._amount(group(amount_indexed=True), {}, {}, dict(clauses=[]), dict(bill_no="x"),
                                 "2024-06-01", [2024, 2025], web)
        self.assertEqual(bad, "")
        self.assertEqual(amount["min"], {"2024": 121, "2025": 133})

    def test_no_public_data_says_which_ministry(self, _):
        amount, bad = ap._amount(group(), {}, {}, dict(clauses=[]), dict(bill_no="x"), "2024-06-01", [2025], None,
                                 "공개 통계 없음 — 보건복지부 자료 필요")
        self.assertIn("부처 자료 필요", bad)
        self.assertEqual(amount["min"], 0)

    def test_linked_rise_is_the_yearly_increase_of_the_linked_price(self, _):
        web = dict(parts=[dict(label="0세반", year=y, as_of=str(y)) for y in (2022, 2023, 2024, 2025)],
                   values=[499000, 514000, 540000, 567000], verified=True, url="https://p.go.kr", publisher="보건복지부",
                   document="보육사업안내", as_of="2025", published_at="2025-07-10", quote="", why="", caveat="")
        g = group(amount_kind="연동 상승분", amount_indexed=True, amount_analog="", amount_scenarios=[], times_per_year=12)
        amount, bad = ap._amount(g, {}, {}, dict(clauses=[]), dict(bill_no="x"), "2025-08-06", [2025, 2026, 2027], web)
        self.assertEqual(bad, "")
        self.assertEqual(amount["min"]["2025"], 27000)  # 567,000 - 540,000, not 100만원 × rate
        self.assertAlmostEqual(amount["min"]["2026"], 567000 * ((567 / 499) ** (1 / 3) - 1), delta=2)
        self.assertGreater(amount["min"]["2027"], amount["min"]["2026"])  # this year's rise only, not the sum
        self.assertLess(amount["min"]["2027"], 2 * amount["min"]["2026"])

    def test_linked_rise_reads_the_ledger_series_first(self, _):
        row = dict(id="voucher:2025", name="보육료 지원단가", value={"2022": 499000, "2023": 514000, "2024": 540000,
                   "2025": 567000}, unit="원/월", reference_year=2025, published_at="2025-07-10", grade="법령·고시")
        g = group(amount_kind="연동 상승분", amount_indexed=True, amount_analog="", amount_scenarios=[], times_per_year=12)
        with mock.patch.object(ap, "_row", return_value=row), \
                mock.patch.object(ap.ledger, "provenance", return_value="보건복지부"):
            amount, bad = ap._amount(g, dict(amount_ledger_id="voucher:2025"), dict(amount=[row]), dict(clauses=[]),
                                     dict(bill_no="x"), "2025-08-06", [2025, 2026])
        self.assertEqual(bad, "")
        self.assertEqual(amount["min"]["2025"], 27000)

    def test_amount_tied_to_prices_grows_by_the_latest_forecast_covering_the_first_year(self, _):
        rows = [dict(id="a", name="소비자물가상승률 전망", value={"2026": 2.2, "2027": 2.1}, published_at="2024-08-01"),
                dict(id="b", name="소비자물가상승률 전망", value={"2025": 2.5, "2026": 2.0, "2027": 2.0},
                     published_at="2024-07-01", source_bill="2200001"),
                dict(id="c", name="소비자물가상승률 전망", value={"2025": 9.9, "2026": 9.9, "2027": 9.9},
                     published_at="2025-01-01")]  # after the cutoff
        g = group(amount_kind="조문 금액", amount_min_won=100000, amount_max_won=100000, amount_indexed=True,
                  times_per_year=12)
        with mock.patch.object(ap.support_amounts.ledger, "all_rows", return_value=rows):
            amount, bad = ap._amount(g, {}, {}, dict(clauses=[]), dict(bill_no="x"), "2024-09-01", [2025, 2026])
        self.assertEqual(bad, "")
        self.assertEqual(amount["min"], {"2025": 102500, "2026": 104550})

    def test_first_year_pays_only_the_months_after_it_takes_effect(self, _):
        g = group(amount_kind="조문 금액", amount_min_won=300000, amount_max_won=300000, times_per_year=12,
                  first_year_months=10)
        amount, bad = ap._amount(g, {}, {}, dict(clauses=[]), dict(bill_no="x"), "2025-08-06", [2026, 2027])
        self.assertEqual(bad, "")
        self.assertEqual(amount["min"], {"2026": 250000, "2027": 300000})


if __name__ == "__main__":
    unittest.main()


def ledger_row(rid, value, year, published="2024-08-31", source_bill=None, indicator=None, unit="명"):
    return dict(id=rid, indicator=indicator or rid.split(":")[0], name=rid, value=value, unit=unit,
                reference_year=year, published_at=published, source_bill=source_bill, document="")


class PeopleCandidateTests(unittest.TestCase):
    ROWS = (ledger_row("farmers:2018", 100, 2018), ledger_row("farmers:2023", 120, 2023),
            ledger_row("nabo_support:2200001:2", {"2026": 130}, None, "2024-07-05", "2200001", "support:대상자수"),
            ledger_row("nabo_support:2200009:2", {"2026": 999}, None, "2025-01-01", "2200009", "support:대상자수"))

    def run_with(self):
        with mock.patch.object(ap, "_rows", return_value=self.ROWS), \
                mock.patch.object(ap, "candidates", return_value=[]):
            return [r["id"] for r in ap.people_candidates(["농업"], "2024-10-28", "2209999", [2026])]

    def test_latest_reference_year_of_one_release_is_shown(self):
        ids = self.run_with()
        self.assertIn("farmers:2023", ids)
        self.assertNotIn("farmers:2018", ids)

    def test_earlier_estimate_rows_are_not_pushed_in_without_a_keyword_hit(self):
        ids = self.run_with()
        self.assertNotIn("nabo_support:2200001:2", ids)
        self.assertNotIn("nabo_support:2200009:2", ids)


class PopulationProjectionTests(unittest.TestCase):
    def test_total_population_projection_is_an_official_row(self):
        ids = [r["id"] for r in ap.people_candidates(["장래 총인구"], "2024-10-28", "2209999", [2026, 2027])]
        self.assertIn("population_projection_total:2022-2072", ids)


class YearlyRatioTests(unittest.TestCase):
    def test_a_yearly_share_follows_its_trend_into_the_payment_years(self):
        from backend.nabo_style.support_payment import _rate_by_year
        row = dict(unit="%", value={"2021": 40.0, "2022": 38.0, "2023": 36.1})
        rate, _ = _rate_by_year(row, [2023, 2024], 3)
        self.assertAlmostEqual(rate["2023"], 0.361)
        self.assertAlmostEqual(rate["2024"], 0.361 * (36.1 / 40) ** 0.5, places=6)

    def test_a_single_number_stays_one_fraction(self):
        from backend.nabo_style.support_payment import _rate_by_year
        self.assertEqual(_rate_by_year(dict(unit="%", value=99.6), [2026], 0)[0], 0.996)

    def test_yearly_shares_count_as_ratios(self):
        self.assertTrue(ap._is_ratio(dict(unit="%", value={"2022": 33.7, "2023": 32.3})))
        self.assertFalse(ap._is_ratio(dict(unit="%", value={"2022": 133.7})))



class LedgerFactsTests(unittest.TestCase):
    def test_a_yearly_series_reads_back_one_row_per_year(self):
        from backend.nabo_style import ledger
        con = ledger.to_sqlite()
        got = con.execute("select year, value from facts where row_id = 'birth_order_share_second:2023' "
                          "and year in (2014, 2023) order by year").fetchall()
        self.assertEqual(got, [(2014, 38.1), (2023, 32.3)])
