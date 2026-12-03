"""총액형 산식 단계의 같은 주제 선례: 같은 법률 같은 조를 먼저 추계한 회답의 산식·대상 규모 문장이 실린다."""
import unittest
from unittest import mock

from backend.nabo_style import committee_calc as cc

LAW = "가나지역 지원에 관한 법률 일부개정법률안"
TEXT = ("Ⅲ. 비용추계의 전제 ❑안 제2조(정의) 지역 범위를 확대함 ❑개정안의 취지 등을 고려하여 확대된 지역에 현행 수준의 지원사업을 하는 것으로 가정함 "
        "❑개정안에 따른 추가재정소요는 확대된 지역의 인구 수에 현행 1인당 지원금을 곱하여 추계함 "
        "◦부처에 따르면 지역 인구 수는 1,000명에서 3,000명으로 증가함 "
        "◦따라서 추가재정소요는 연간 6억원(=30만원×(3,000명-1,000명))으로 추정됨")
ROWS = ({"bill_no": "9000001", "bill_name": LAW, "reply_date": "2024-09-04", "text": TEXT, "kind": "비용추계서"},)


class LumpTwinTest(unittest.TestCase):
    def setUp(self):
        self.patches = [mock.patch.object(cc, "_estimate_rows", return_value=ROWS),
                        mock.patch.object(cc, "_estimate_texts", return_value={"9000001": TEXT}),
                        mock.patch.object(cc, "_casebook", return_value=())]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_same_article_precedent_formula_comes_first(self):
        f = [dict(clause_id="안 제2조", title="원자력 지역 확대")]
        out = cc.twin_premises([], f, "9000009", "2025-10-28", law=LAW, premise=cc.LUMP_PREMISE)
        self.assertEqual([o["bill_no"] for o in out], ["9000001"])
        self.assertIn("30만원×(3,000명-1,000명)", out[0]["sentences"][0])
        self.assertTrue(any("1,000명에서 3,000명" in s for s in out[0]["sentences"]))

    def test_committee_premise_unchanged(self):
        f = [dict(clause_id="안 제2조", title="원자력 지역 확대")]
        self.assertEqual(cc.twin_premises([], f, "9000009", "2025-10-28", law=LAW), [])

    def test_enactment_bill_pairs_with_amendment(self):
        self.assertEqual(cc._law("가나지역 지원에 관한 법률안"), cc._law(LAW))
        self.assertEqual(cc._law("다라법안"), cc._law("다라법 일부개정법률안"))
        enact = ({**ROWS[0], "bill_name": "가나지역 지원에 관한 법률안"},)
        with mock.patch.object(cc, "_estimate_rows", return_value=enact):
            out = cc.twin_premises([], [dict(clause_id="안 제2조", title="지역 확대")], "9000009", "2025-10-28",
                                   law=LAW, premise=cc.LUMP_PREMISE)
        self.assertEqual([o["bill_no"] for o in out], ["9000001"])

    def test_result_row_and_comparison_table_come_first(self):
        text = ("비용추계 결과 ❑개정안에 따라 보수 구간을 바꾸는 경우 추가재정소요는 총 30억원으로 추계됨 구분 2027 2028 합계 연평균 "
                "가나 처우 개선 (안 제2조제2항) 1,000 2,000 3,000 1,500 [표 1] 개정안에 따른 추가재정소요 (단위: 백만원) "
                "❑가나의 보수 산정 직급을 다음 표와 같이 규정 현행 개정안 재직기간(년) 보수산정 직급 10년 미만 순경 5년 미만 순경 [표 2] "
                "❑2023년 말 재직 중인 가나 100명이 퇴직 없이 재직하는 것으로 가정함")
        rows = ({**ROWS[0], "text": text},)
        with mock.patch.object(cc, "_estimate_rows", return_value=rows), \
                mock.patch.object(cc, "_estimate_texts", return_value={"9000001": text}):
            out = cc.twin_premises([], [dict(clause_id="안 제2조제2항", title="보수 구간")], "9000009", "2025-10-28",
                                   law=LAW, premise=cc.LUMP_PREMISE)
        s = out[0]["sentences"]
        self.assertEqual(s[0], "결과표(백만원) 2027 2028 합계 연평균 | 가나 처우 개선(안 제2조제2항) 1,000 2,000 3,000 1,500")
        self.assertTrue(any(x.startswith("현행 개정안 재직기간(년) 보수산정 직급 10년 미만") for x in s))

    def test_same_proposer_sibling_law_is_used(self):
        text = ("❑본 추계에서 4개 법 개정안에 따른 이용지원은 통합하여 지원하는 것으로 가정함 안 제66조(수송 시설의 이용지원) "
                "합계 7,558 주 1. 대상인원은 2025년 기준 인원(119,080명)에 연평균증감률(△0.73%)를 적용함 "
                "2. 이용금액은 도시철도의 경우 연평균 이용횟수(41회)와 이용단가(1,550원)를 각각 적용함")
        rows = tuple({"bill_no": b, "bill_name": n, "reply_date": "2025-06-25", "text": text, "kind": "비용추계서"}
                     for b, n in (("9000001", "다라 예우에 관한 법률 일부개정법률안"), ("9000002", "마바 예우에 관한 법률 일부개정법률안")))
        lead = {"9000001": "홍길동", "9000002": "홍길동", "9000009": "홍길동"}
        with mock.patch.object(cc, "_estimate_rows", return_value=rows), \
                mock.patch.object(cc, "_estimate_texts", return_value={"9000001": text, "9000002": text}), \
                mock.patch.object(cc, "_lead", side_effect=lambda b: lead.get(b, "")):
            out = cc.twin_premises([], [dict(clause_id="안 제54조의4제2항", title="수송 시설의 이용지원")], "9000009",
                                   "2025-08-04", law=LAW, premise=cc.LUMP_PREMISE)
        self.assertEqual(len(out), 1)  # 같은 본문의 묶음 회답은 한 번만
        s = out[0]["sentences"]
        self.assertTrue(any(x.startswith("주 1. 대상인원은 2025년 기준 인원(119,080명)") for x in s))
        self.assertTrue(any("41회" in x for x in s))

    def test_reply_after_cutoff_stays_out(self):
        f = [dict(clause_id="안 제2조", title="원자력 지역 확대")]
        self.assertEqual(cc.twin_premises([], f, "9000009", "2024-09-01", law=LAW, premise=cc.LUMP_PREMISE), [])


if __name__ == "__main__":
    unittest.main()
