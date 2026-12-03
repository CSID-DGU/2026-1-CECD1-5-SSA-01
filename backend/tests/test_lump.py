import unittest

from backend.nabo_style import lump

SC = [dict(factor="제5조", item=c, included=False, why="회의만 함") for c in __import__("backend.nabo_style.lump", fromlist=["x"]).SIDE_COSTS]
F = [dict(clause_id="제5조", title="위원회 운영", content="", cost_type="위원회·협의체", reason="")]


def item(**kw):
    base = dict(factor="제5조", name="위원회 운영비", basis="과거 집행액", amount_won=500_000_000, amount_year=2021,
                source="국토교통부 결산", quote="2021년 집행액 5억원", url="", published_at="2022-05-31",
                quantity=1, quantity_why="", ratio=1, ratio_why="", growth="동결", growth_rate=0, growth_why="",
                years=[2025, 2026], years_why="부칙 공포 후 시행", national_share=1.0, agency_data=False, why="")
    base.update(kw)
    return base


class CheckTest(unittest.TestCase):
    def test_clean_item_passes(self):
        self.assertEqual(lump.check(dict(items=[item()], not_estimated=[], side_costs=SC), F, "2024-07-01"), [])

    def test_amount_needs_source_and_date_before_cutoff(self):
        bad = item(source="", published_at="2025-01-01")
        problems = lump.check(dict(items=[bad], not_estimated=[], side_costs=SC), F, "2024-07-01")
        self.assertTrue(any("출처" in p for p in problems))
        self.assertTrue(any("발의일 이후" in p for p in problems))

    def test_quote_must_show_the_amount(self):
        problems = lump.check(dict(items=[item(quote="집행액 7억원")], not_estimated=[], side_costs=SC), F, "2024-07-01")
        self.assertTrue(any("보이지 않음" in p for p in problems))

    def test_unknown_amount_is_allowed_and_factor_coverage_checked(self):
        ok = lump.check(dict(items=[item(amount_won=0, source="", quote="", published_at="")], not_estimated=[], side_costs=SC), F, "2024-07-01")
        self.assertEqual(ok, [])
        missing = lump.check(dict(items=[], not_estimated=[], side_costs=SC), F, "2024-07-01")
        self.assertTrue(any("없음" in p for p in missing))

    def test_factor_written_with_its_title_is_read_as_the_clause(self):
        ans = dict(items=[item(factor="제5조 위원회 운영")], not_estimated=[], side_costs=SC)
        lump.normalize(ans, F + [dict(clause_id="제5조의2", title="")])
        self.assertEqual(ans["items"][0]["factor"], "제5조")
        self.assertEqual(lump.check(ans, F, "2024-07-01"), [])

    def test_survey_rounds_follow_the_guidebook_cycle_only_on_the_guidebook_path(self):
        an = [dict(name="유사 실태조사", amount_won=100_000_000, ledger_id="", source="부처 결산", quote="1억원",
                   url="", published_at="2024-01-01", why_similar="같은 대상")]
        it = item(study="통계·실태조사 용역", analogs=an, years=[2027, 2030])
        ans = dict(items=[it], not_estimated=[], side_costs=SC)
        self.assertTrue(any("한 해만" in p for p in lump._check_studies(ans, {}, "2024-07-01", exact=True)))
        self.assertFalse(any("한 해만" in p for p in lump._check_studies(ans, {}, "2024-07-01", exact=False)))


ROW = dict(id="answer:2201815:0", name="안전운임위원회 운영 집행액", value={"2021": 137}, unit="백만원/년",
           publisher="국토교통부", document="2201815 비용추계서", quote="위원회 운영 160 137 90", published_at="2024-08-26")
WAGE = dict(id="answer:2203739:9", name="공무원임금 평균상승률", value={"2025": 1.9, "2026": 2.0}, unit="%",
            publisher="국회예산정책처 전망", document="2203739 비용추계서", published_at="2024-09-20")


class LedgerTest(unittest.TestCase):
    def test_ledger_amount_needs_no_quote_but_must_match_row(self):
        ok = item(ledger_id=ROW["id"], amount_won=137_000_000, source="", quote="", published_at="")
        self.assertEqual(lump.check(dict(items=[ok], not_estimated=[], side_costs=SC), F, "2024-10-01", {ROW["id"]: ROW}), [])
        bad = item(ledger_id=ROW["id"], amount_won=150_000_000)
        self.assertTrue(any("원장 행" in p for p in lump.check(dict(items=[bad], not_estimated=[], side_costs=SC), F, "2024-10-01",
                                                               {ROW["id"]: ROW})))

    def test_ledger_id_must_be_a_shown_candidate(self):
        problems = lump.check(dict(items=[item(ledger_id="answer:x:0")], not_estimated=[], side_costs=SC), F, "2024-10-01", {})
        self.assertTrue(any("원장 후보에 없음" in p for p in problems))

    def test_attach_copies_provenance_and_yearly_rates(self):
        it = item(ledger_id=ROW["id"], amount_won=100, amount_year=2024, quote="", growth="지정 증가율",
                  growth_rate=0.019, growth_ledger_id=WAGE["id"])
        ans = dict(items=[it], not_estimated=[], side_costs=SC)
        lump.attach_rows(ans, {ROW["id"]: ROW, WAGE["id"]: WAGE})
        self.assertIn("국토교통부", it["source"])
        self.assertEqual(it["published_at"], "2024-08-26")
        out = lump.compute(ans, F, "2200000", "2024-10-01")
        self.assertAlmostEqual(out["per_year"]["2025"], 101.9)
        self.assertAlmostEqual(out["per_year"]["2026"], 101.9 * 1.02)


BILL = "제4조①위원회는위원장을포함하여9명의위원으로구성하며,위원장및위원1명은상임위원으로한다.①------4명---."


class SideTest(unittest.TestCase):
    def pair(self, **kw):
        return [item(name="개정안 인건비", side="개정안", side_quote="위원장 및 위원 4명", amount_won=400, quote="400원", **kw),
                item(name="현행 인건비", side="현행", side_quote="위원장 및 위원 1명은 상임위원으로 한다", amount_won=100, quote="100원", **kw)]

    def test_amended_minus_current(self):
        ans = dict(items=self.pair(), not_estimated=[], side_costs=SC)
        bad = lump.check(ans, F, "2024-07-01", {}, BILL)
        self.assertTrue(any("의안 원문에 없음" in p for p in bad))  # '위원장 및 위원 4명' is not in the bill as written
        ans["items"][0]["side_quote"] = "위원장을 포함하여 9명의 위원으로 구성"
        self.assertEqual(lump.check(ans, F, "2024-07-01", {}, BILL), [])
        out = lump.compute(ans, F, "2200000", "2024-07-01")
        self.assertEqual(out["per_year"], {"2025": 300, "2026": 300})
        self.assertIn("차감", out["evidence"][1]["variable"])

    def test_one_side_alone_is_rejected(self):
        ans = dict(items=self.pair()[1:], not_estimated=[], side_costs=SC)
        self.assertTrue(any("짝으로" in p for p in lump.check(ans, F, "2024-07-01", {}, BILL)))


class SideCostTest(unittest.TestCase):
    def test_each_factor_must_review_side_costs(self):
        problems = lump.check(dict(items=[item()], not_estimated=[], side_costs=SC[:1]), F, "2024-07-01")
        self.assertTrue(any("side_costs" in p and "사무공간" in p for p in problems))


class ComputeTest(unittest.TestCase):
    def test_frozen_amount_times_quantity_and_ratio(self):
        out = lump.compute(dict(items=[item(quantity=2, ratio=0.5)], not_estimated=[], side_costs=SC), F, "2200000", "2024-07-01")
        self.assertEqual(out["per_year"], {"2025": 500_000_000, "2026": 500_000_000})
        self.assertEqual(len(out["evidence"]), 1)

    def test_set_growth_rate_from_base_year(self):
        out = lump.compute(dict(items=[item(growth="지정 증가율", growth_rate=0.1, growth_why="보수 인상률", amount_year=2024)],
                                not_estimated=[], side_costs=SC), F, "2200000", "2024-07-01")
        self.assertAlmostEqual(out["per_year"]["2025"], 550_000_000, delta=1)
        self.assertAlmostEqual(out["per_year"]["2026"], 605_000_000, delta=1)

    def test_unknown_amount_becomes_ministry_request(self):
        out = lump.compute(dict(items=[item(amount_won=0, agency_data=True)], not_estimated=[], side_costs=SC), F, "2200000", "2024-07-01")
        self.assertEqual(out["per_year"], {})
        self.assertEqual(out["requests"][0]["kind"], "부처 자료 요청")

    def test_merge_adds_to_every_scenario(self):
        result = dict(evidence=[], excluded=[], scenarios={
            k: dict(per_year_won={"2025": 1.0}, total_won=1.0, national_won=1.0, local_won=0.0) for k in ("하한", "상한")})
        lump.merge(result, lump.compute(dict(items=[item(national_share=0.5)], not_estimated=[], side_costs=SC), F, "2200000", "2024-07-01"))
        for sc in result["scenarios"].values():
            self.assertEqual(sc["per_year_won"]["2026"], 500_000_000)
            self.assertEqual(sc["total_won"], 1_000_000_001)
            self.assertEqual(sc["local_won"], 500_000_000)


if __name__ == "__main__":
    unittest.main()


class StudyAverageTest(unittest.TestCase):
    """계획 수립 용역은 비슷한 4건, 통계·실태조사는 2건의 평균 — 사례마다 근거가 있어야 한다."""

    def _item(self, study, analogs, years=(2027,)):
        return dict(factor="안 제6조", name="용역", side="증가분", side_quote="", basis="유사 사업 단가", amount_won=0,
                    amount_year=2026, ledger_id="", source="", quote="", url="", published_at="", study=study,
                    analogs=analogs, quantity=1, quantity_why="", ratio=1, ratio_why="", growth="물가", growth_rate=0,
                    growth_ledger_id="", growth_why="", years=list(years), years_why="", national_share=1,
                    agency_data=False, why="")

    def _a(self, won, q=None):
        return dict(name="x", amount_won=won, ledger_id="", source="부처", quote=q or f"{won / 1e6:.0f}백만원",
                    url="", published_at="2025-01-01", why_similar="같은 종류 계획")

    def test_plan_needs_four_and_averages(self):
        from backend.nabo_style import lump
        ans = dict(items=[self._item("계획 수립 용역", [self._a(133e6), self._a(170e6)])], not_estimated=[], side_costs=[])
        self.assertTrue(any("4건" in p for p in lump._check_studies(ans, {}, "2026-08-01")))
        ans["items"][0]["analogs"] = [self._a(133e6), self._a(170e6), self._a(290e6), self._a(346e6)]
        self.assertEqual(lump._check_studies(ans, {}, "2026-08-01"), [])
        lump.apply_studies(ans)
        self.assertAlmostEqual(ans["items"][0]["amount_won"], 234.75e6)
        self.assertEqual(ans["items"][0]["amount_year"], 2025)  # 문서 인용 사례: 기준연도는 그 문서 공개 연도(2025-01-01)

    def test_plan_average_keeps_the_latest_case_year_when_ledger_rows_are_dated(self):
        from backend.nabo_style import lump
        an = [dict(self._a(190e6), ledger_id="r1"), dict(self._a(137e6), ledger_id="r2")]
        ans = dict(items=[self._item("계획 수립 용역", an)], not_estimated=[], side_costs=[])
        lump.apply_studies(ans, {"r1": {"price_year": 2021}, "r2": {"reference_year": 2023}})  # 후보 행은 reference_year
        self.assertEqual(ans["items"][0]["amount_year"], 2023)  # 물가는 2023년부터 계상 연도까지
        ans["items"][0]["analogs"][1]["ledger_id"] = ""
        ans["items"][0]["analogs"][1]["published_at"] = ""
        lump.apply_studies(ans, {"r1": {"price_year": 2021}})
        self.assertEqual(ans["items"][0]["amount_year"], 2027)  # 기준연도를 모르면 첫해 금액
        ans["items"][0]["analogs"][1]["published_at"] = "2025-12-17"  # 문서에서 인용한 사례는 그 문서 공개 연도까지
        lump.apply_studies(ans, {"r1": {"price_year": 2021}})
        self.assertEqual(ans["items"][0]["amount_year"], 2025)
        ans["items"][0]["analogs"][1]["spent_year"] = 2020  # 인용 문장의 사업연도가 있으면 그 해
        lump.apply_studies(ans, {"r1": {"price_year": 2019}})
        self.assertEqual(ans["items"][0]["amount_year"], 2020)

    def test_survey_two_cases_one_year(self):
        from backend.nabo_style import lump
        ans = dict(items=[self._item("통계·실태조사 용역", [self._a(787e6), self._a(482e6)], years=(2027, 2028))],
                   not_estimated=[], side_costs=[])
        self.assertTrue(any("5년에 한 번" in p for p in lump._check_studies(ans, {}, "2026-08-01")))
        ans["items"][0]["analogs"][1]["why_similar"] = ""
        self.assertTrue(any("why_similar" in p for p in lump._check_studies(ans, {}, "2026-08-01")))
