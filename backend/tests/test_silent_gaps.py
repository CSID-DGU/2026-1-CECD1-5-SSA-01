import unittest

from backend.nabo_style import ai_pipeline as a


class PeriodDaysTest(unittest.TestCase):
    def test_multi_day_amounts(self):
        self.assertEqual(a._period_days({"unit": "KRW/5days", "name": "배우자 출산휴가 급여 5일 상한"}), 5)
        self.assertEqual(a._period_days({"unit": "원", "name": "배우자출산휴가 급여 5일분"}), 5)

    def test_single_day_or_other_units(self):
        self.assertEqual(a._period_days({"unit": "원/인·일", "name": "1일 상한"}), 0)
        self.assertEqual(a._period_days({"unit": "원/월(22일, 참여율 50%)", "name": "월 임금"}), 0)


def _state(factors, groups, not_estimated):
    return dict(decision=dict(factors=factors), design=dict(groups=groups, not_estimated=not_estimated))


class UnpricedFactorTest(unittest.TestCase):
    cash = dict(clause_id="안 제6조제7항", title="수당", decision="추계", agency_data="True")
    care = dict(clause_id="안 제7조제1항", title="진료비 면제", decision="추계", agency_data="True")

    def test_set_aside_factor_is_reported(self):
        st = _state([self.cash, self.care], [dict(amount_clause_id="제6조⑦")],
                    [dict(item="진료비 전액 면제(안 제7조제1항 단서)", reason="현금 지급이 아님 — 부처 실적 필요")])
        self.assertEqual([f["clause_id"] for f in a.unpriced_factors(st)], ["안 제7조제1항"])

    def test_single_factor_is_the_design_itself(self):
        st = _state([self.care], [dict(amount_clause_id="")],
                    [dict(item="제7조 요건 미충족자", reason="자료 없음")])
        self.assertEqual(a.unpriced_factors(st), [])

    def test_priced_factor_and_supplementary_mentions_are_not_reported(self):
        st = _state([self.cash, dict(self.care, clause_id="안 제2조")], [dict(amount_clause_id="제6조⑦")],
                    [dict(item="위원회 운영비(안 제19조·부칙 제2조)", reason="부처 자료 필요")])
        self.assertEqual(a.unpriced_factors(st), [])

    def test_committee_left_out_of_the_design_is_still_reported(self):
        # 위로금 + 심의위원회 의안: 설계가 위원회를 not_estimated에 안 적어도 0원으로 조용히 빠지면 안 됨
        cash = dict(self.cash, cost_type="현금지원금")
        board = dict(clause_id="안 제12조의2", title="심의위원회", decision="추계", cost_type="위원회·협의체")
        st = _state([cash, board], [dict(amount_clause_id="제6조⑦")], [])
        self.assertEqual([f["clause_id"] for f in a.unpriced_factors(st)], ["안 제12조의2"])


if __name__ == "__main__":
    unittest.main()
