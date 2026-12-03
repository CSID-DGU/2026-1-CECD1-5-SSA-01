"""한 회답으로 묶인 짝 의안(같은 날 회답, 거의 같은 추계서)은 이 의안 자신처럼 규칙 근거에서 뺀다."""
import unittest
from unittest import mock

from backend.nabo_style import guidebook

BODY = ("❑8개 보훈관계법 개정안에 따라 공공의료기관을 지정하여 보훈병원에 준하여 진료지원을 하는 경우 추가재정소요는 "
        "5년간 총 289억원으로 추계됨 ❑이동 인원은 부처 예측모형을 활용함 ❑진료비 지원단가는 최근 5년 연평균 증감율을 적용함")
TEXTS = {"2290001": "참전유공자법 " + BODY, "2290002": "고엽제법 " + BODY,
         "2290003": "전혀 다른 위원회 설치 추계서로 회의 수당만 계산함 연 4회 25만원", "2290004": "고엽제법 " + BODY}
DATES = {"2290001": "2025-12-02", "2290002": "2025-12-02", "2290003": "2025-12-02", "2290004": "2025-06-01"}


class CompanionTest(unittest.TestCase):
    def setUp(self):
        guidebook._COMP.clear()
        self.p = [mock.patch("backend.nabo_style.committee_calc._estimate_texts", return_value=TEXTS),
                  mock.patch.object(guidebook, "_reply_dates", return_value=DATES)]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()
        guidebook._COMP.clear()

    def test_same_day_near_identical_reply_is_a_companion(self):
        self.assertEqual(guidebook.companions("2290001"), {"2290002"})  # 다른 날 같은 글·같은 날 다른 글은 아님

    def test_companion_counts_as_own_in_rule_basis(self):
        basis = guidebook._Basis({"case_names": {}}, "2025-11-17", "2290001", "참전유공자 예우 및 단체설립에 관한 법률")
        self.assertTrue(basis.own({"bill_no": "2290002", "reply": "2025-12-02"}))
        self.assertFalse(basis.own({"bill_no": "2290004", "reply": "2025-06-01"}))

    def test_new_bill_without_reply_has_no_companions(self):
        self.assertEqual(guidebook.companions("2299999"), set())


if __name__ == "__main__":
    unittest.main()
