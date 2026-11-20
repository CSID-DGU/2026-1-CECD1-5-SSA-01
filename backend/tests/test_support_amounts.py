import unittest

from backend.nabo_style.support_amounts import extend, growth, won_list, won_scale


class SupportAmountTests(unittest.TestCase):
    def test_growth_uses_latest_five_years_as_nabo_reports_it(self):
        # 1인가구 기준중위소득 2021~2025 → 6.96% (2211360 추계서 각주와 같은 값)
        median = {2020: 1757194, 2021: 1827831, 2022: 1944812, 2023: 2077892, 2024: 2228445, 2025: 2392013}
        rate, _ = growth(median)
        self.assertAlmostEqual(rate, 0.0696, places=4)
        # 참전명예수당 시행령 금액 2021~2025 → 7.26%
        rate, _ = growth({2021: 340000, 2022: 350000, 2023: 390000, 2024: 420000, 2025: 450000})
        self.assertAlmostEqual(rate, 0.0726, places=4)

    def test_too_short_history_is_held_flat(self):
        values, note = extend({2024: 100, 2025: 110}, [2026, 2027], True)
        self.assertEqual(values, {"2026": 110, "2027": 110})
        self.assertIn("동결", note)

    def test_announced_years_are_kept_and_later_years_grown(self):
        values, _ = extend({2023: 100, 2024: 110, 2025: 121}, [2025, 2026], True)
        self.assertEqual(values["2025"], 121)
        self.assertAlmostEqual(values["2026"], 133.1)

    def test_not_indexed_stays_flat(self):
        values, _ = extend({2023: 100, 2024: 110, 2025: 121}, [2026, 2027], False)
        self.assertEqual(values, {"2026": 121, "2027": 121})

    def test_amounts_in_reading_order_and_units(self):
        self.assertEqual(won_list("월 45만원으로 하고 1인당 300,000원"), [450000, 300000])
        self.assertEqual(won_scale("천원"), 1e3)
        self.assertEqual(won_scale("백만원"), 1e6)
        self.assertEqual(won_scale("원/월"), 1)


if __name__ == "__main__":
    unittest.main()


def test_age_rows_inside_the_target_range():
    from backend.nabo_style.ai_pipeline import _ages_within
    assert _ages_within("장래인구추계 0세 인구", "1세 미만 아동")
    assert _ages_within("장래인구추계 1세 인구", "1세 이상 2세 미만 아동")
    assert not _ages_within("20세 이상 인구", "65세 이상 특수임무유공자")
    assert not _ages_within("전체 인구", "65세 이상")
