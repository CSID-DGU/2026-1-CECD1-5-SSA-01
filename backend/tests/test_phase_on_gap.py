"""단계 인상(차액 1/3·2/3·3/3): AI가 반올림한 비율(0.133333·0.266667·0.4)도 목표 차액의 1/3씩으로 읽는다."""
import unittest

from backend.nabo_style import ai_pipeline as ap


def _groups():
    new = dict(name="개정", recipients=dict(ledger_id="p"), amount=dict(
        min={"2026": 341121, "2027": 729704, "2028": 1170696, "2029": 1252135},
        max={"2026": 341121, "2027": 729704, "2028": 1170696, "2029": 1252135}, card=dict(why="")))
    cur = dict(name="현행", recipients=dict(ledger_id="p"), amount=dict(
        min={"2026": 482665, "2027": 517701, "2028": 555281, "2029": 595588},
        max={"2026": 482665, "2027": 517701, "2028": 555281, "2029": 595588}, card=dict(why="")))
    return [new, cur]


DESIGN = dict(groups=[
    dict(name="개정", sign=1, amount_kind="조문 산식", amount_ratio=0.4,
         amount_phase=[dict(year=2026, ratio=0.133333), dict(year=2027, ratio=0.266667), dict(year=2028, ratio=0.4)]),
    dict(name="현행", sign=-1, amount_kind="법령 금액", amount_ratio=0, amount_phase=[])])


class PhaseOnGapTest(unittest.TestCase):
    def test_rounded_thirds_phase_the_target_gap(self):
        groups, checks = _groups(), []
        ap._phase_on_gap(DESIGN, groups, ["2026", "2027", "2028", "2029"], checks)
        gap = 1170696 - 555281
        got = groups[0]["amount"]["min"]
        self.assertEqual(got["2026"], round(482665 + gap / 3))
        self.assertEqual(got["2027"], round(517701 + gap * 2 / 3))
        self.assertEqual(got["2028"], 1170696)
        self.assertEqual(got["2029"], 1252135)  # 단계가 끝난 뒤는 목표 비율 그대로
        self.assertTrue(any("단계 인상" in c["item"] for c in checks))

    def test_direct_ratio_steps_stay_as_ratios(self):
        groups, checks = _groups(), []
        design = dict(groups=[dict(DESIGN["groups"][0], amount_phase=[dict(year=2026, ratio=0.3), dict(year=2027, ratio=0.35),
                                                                      dict(year=2028, ratio=0.4)]), DESIGN["groups"][1]])
        before = dict(groups[0]["amount"]["min"])
        ap._phase_on_gap(design, groups, ["2026", "2027", "2028", "2029"], checks)
        self.assertEqual(groups[0]["amount"]["min"], before)
        self.assertFalse(checks)


if __name__ == "__main__":
    unittest.main()
