"""배우자 승계 누계 · 나이별 표 비율 차단 · 단계 상향(공포 후 n개월) 규칙."""
import unittest

from backend.nabo_style import ai_pipeline
from backend.nabo_style.support_payment import succession

YEARS = [2026, 2027, 2028, 2029, 2030]
HIST = {2019: 190329, 2020: 173733, 2021: 161577, 2022: 146932, 2023: 132479}


class SuccessionTest(unittest.TestCase):
    def test_cumulates_widows_like_nabo(self):
        # 수급자 감소분 × 유배우자율 72.1%, 누계 × (1 − 8.1%) + 신규 → NABO 표와 같은 값
        spec = dict(payment_years=YEARS, cutoff="2024-12-31", bill_no="X")
        value, text, cards = succession(HIST, spec, dict(spouse_rate="nabo_support:2201833:4",
                                                         spouse_death="nabo_support:2201833:5"), "승계")
        self.assertEqual(value, {"2026": 6901, "2027": 12646, "2028": 17379, "2029": 21231, "2030": 24314})
        self.assertEqual(len(cards), 2)

    def test_rows_after_cutoff_are_refused(self):
        spec = dict(payment_years=YEARS, cutoff="2024-07-24", bill_no="X")
        with self.assertRaises(LookupError):
            succession(HIST, spec, dict(spouse_rate="nabo_support:2201833:4",
                                        spouse_death="nabo_support:2201833:5"), "승계")


class AgeTableTest(unittest.TestCase):
    def test_age_table_is_not_a_ratio(self):
        self.assertFalse(ai_pipeline._is_ratio({"value": {"65": 0.01, "99": 0.389}, "unit": ""}))
        self.assertTrue(ai_pipeline._is_ratio({"value": {"2022": 0.5, "2023": 0.4}, "unit": ""}))


GROUP = {
    "name": "수당 인상", "sign": 1, "who": "수급자", "amount_min_won": 0, "amount_max_won": 0,
    "amount_clause_id": "c7", "amount_kind": "조문 산식", "amount_base": "기준중위소득 1인가구", "amount_ratio": 0.3,
    "amount_phase": [{"year": 2026, "ratio": 0.22}, {"year": 2027, "ratio": 0.26}, {"year": 2028, "ratio": 0.3}],
    "amount_law": "", "amount_article": "", "amount_queries": [], "amount_indexed": True, "amount_cpi_linked": False,
    "amount_analog": "", "amount_scenarios": [], "amount_why": "단계 가정", "times_per_year": 12, "pay_months": 0,
    "first_year_months": 0, "only_years": [], "search_queries": ["수급자"], "needs_rate": False, "rate_queries": [],
    "succession": False, "bill_share_parts": [], "coverage_scale_parts": [],
    "people_multiplier": {"value": 0, "law": "", "article": "", "why": ""}, "why": "인상"}
QUOTE = "지급액은기준중위소득의100분의30이상으로한다"
PHASE = "참전명예수당지급액은이법시행후3년을넘지아니하는범위에서매년단계적으로상향조정하여지급한다."


class PhaseTest(unittest.TestCase):
    def design(self):
        return dict(clauses=[{"id": "c7", "quote": QUOTE, "role": "지급액"}], groups=[dict(GROUP)], bill_title="참전유공자법",
                    split={"in_bill": False, "own_payer": "", "national_program_article": ""})

    def phase_problems(self, operative):
        return [p for p in ai_pipeline._check_read(self.design(), operative, "2024-07-24") if "amount_phase=[]" in p]

    def test_months_after_promulgation_uses_full_target(self):
        self.assertTrue(self.phase_problems(QUOTE + "이법은공포후6개월이경과한날부터시행한다." + PHASE))

    def test_dated_start_keeps_phase(self):
        self.assertFalse(self.phase_problems(QUOTE + "이법은2025년1월1일부터시행한다." + PHASE))


def _extended(rid):
    from backend.nabo_style import ledger, support_amounts
    row = next(r for r in ledger.all_rows() if r["id"] == rid)
    return support_amounts.extend({int(k): v for k, v in row["value"].items()}, YEARS, True)[0]


def _medical(name, keys, rates, price, visits):
    return dict(name=name, recipients=dict(ledger_id="answer:2202217:4", keys=keys, sign=1, why="종류별 인원",
                                           trend_from=dict(ledger_id="answer:2202217:0", year=2023)),
                rate=dict(ledger_id=rates[0], extra=rates[1:], why="유배우자율"),
                amount=dict(min=_extended(price), max=_extended(price), clause="c1", times=_extended(visits),
                            card=dict(grade="부처 자료", source="원장", why="진료단가")))


class MedicalTest(unittest.TestCase):
    def test_spouse_medical_support_like_nabo(self):
        # (새 대상 종류 합 × 수급자 △8.7%) × 유배우자율 [× 75세 이상] × 수진횟수 × 진료단가 — 둘 다 5년 연평균으로 연장
        from backend.nabo_style.support_payment import estimate
        spec = dict(bill_no="X", cutoff="2025-01-01", bill_title="t", bill_text="배우자 의료지원",
                    clauses=[dict(id="c1", quote="배우자 의료지원")], payment_years=YEARS,
                    split=dict(national=1.0, clause="c1"),
                    groups=[_medical("보훈병원", ["참전명예수당", "고엽제수당"], ["answer:2202217:2"],
                                     "answer:2202217:6", "answer:2202217:7"),
                            _medical("위탁병원", ["참전명예수당", "고엽제수당", "무공영예수당"],
                                     ["answer:2202217:2", "answer:2202217:5"], "answer:2202217:9", "answer:2202217:8")])
        per_year = estimate(spec)["scenarios"]["기본"]["per_year_won"]
        nabo = {"2026": 18490, "2027": 16542, "2028": 14827, "2029": 13317, "2030": 11985}  # 백만원
        for y, v in nabo.items():
            self.assertAlmostEqual(per_year[y] / 1e6, v, delta=2)

    def test_kind_table_keys(self):
        from backend.nabo_style import ledger
        row = next(r for r in ledger.all_rows() if r["id"] == "answer:2202217:4")
        allowed = {"answer:2202217:0"}
        out, checks = dict(recipients={}), []
        ai_pipeline._people_keys({"name": "g"}, {"people_keys": ["보상금", "합계"]}, row, out, allowed, "2025-01-01", "X", checks)
        self.assertNotIn("keys", out["recipients"])
        ai_pipeline._people_keys({"name": "g"}, {"people_keys": ["참전명예수당", "고엽제수당"],
                                                "people_trend_from_id": "answer:2202217:0"},
                                 row, out, allowed, "2025-01-01", "X", checks)
        self.assertEqual(out["recipients"]["trend_from"], dict(ledger_id="answer:2202217:0", year=2023))


class GrowthTest(unittest.TestCase):
    def test_up_and_down_series_keep_five_year_average(self):
        # 첫해 급등(진료단가 2020 +16.9%)이나 오르내리는 계열은 제도 변경으로 보지 않음 — NABO 5.7%·3.8%·△7.9%
        from backend.nabo_style.support_amounts import growth
        for series, rate in (({2019: 53864, 2020: 62974, 2021: 64394, 2022: 66795, 2023: 67249}, 0.057),
                             ({2019: 19591, 2020: 21721, 2021: 20261, 2022: 24360, 2023: 22756}, 0.038),
                             ({2019: 12.1, 2020: 10.1, 2021: 8.4, 2022: 8.3, 2023: 8.7}, -0.079)):
            self.assertAlmostEqual(growth(series)[0], rate, places=3)


class WebSuccessionTest(unittest.TestCase):
    def test_web_series_gets_succession(self):
        from backend.nabo_style.support_payment import estimate
        spec = dict(bill_no="X", cutoff="2025-01-01", bill_title="t", bill_text="수급권 승계",
                    clauses=[dict(id="c1", quote="수급권 승계")], payment_years=YEARS,
                    split=dict(national=1.0, clause="c1"),
                    groups=[dict(name="승계", recipients=dict(value=1, grade="web", source="웹", why="웹 실적", sign=1,
                                                             hist={str(y): v for y, v in HIST.items()},
                                                             succession=dict(spouse_rate="answer:2202217:2",
                                                                             spouse_death="answer:2202217:3")),
                                 amount=dict(min=1, max=1, clause="c1", times=1))])
        card = next(c for c in estimate(spec)["evidence"] if c["variable"] == "승계 대상자 수")
        self.assertEqual(card["value"]["2030"], 24314)


class LivestockUnitTest(unittest.TestCase):
    def test_man_cheon_numbers_and_head_units(self):
        # '14만 마리'·'4만 3천두'도 원문 숫자로 확인되고, '만 마리'는 1만 배로 환산(이전: 14두로 계산)
        from backend.nabo_style.support_payment import UNIT_SCALE
        self.assertTrue(ai_pipeline._number_on_page("암소 14만 마리를 감축할 계획", 140000))
        self.assertTrue(ai_pipeline._number_on_page("대상물량은 한우 4만 3천두", 43000))
        self.assertEqual(UNIT_SCALE["만 마리"], 10000)
        self.assertEqual(ai_pipeline._usable_people({"value": 43000, "unit": "두"}), "")


if __name__ == "__main__":
    unittest.main()
