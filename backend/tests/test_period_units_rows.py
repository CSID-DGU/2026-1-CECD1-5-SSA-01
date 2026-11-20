"""21대 시험에서 드러난 버그: 설치 단위 수 미곱셈, 단계마다 다른 추계기간, 사실확인 질문 단위 강등, 조문 번호 붙여 보이기."""
import unittest

from backend.nabo_style import committee_calc, inquiry, lump
from backend.tests.test_lump import F, SC, item


def slot(v, lo=None, hi=None, kind="실제자료"):
    return dict(value=v, min=v if lo is None else lo, max=v if hi is None else hi, kind=kind, source="행정안전부 행정구역 현황",
                quote="", why="")


def committee(units=None, years=range(2026, 2031)):
    body = dict(body_id="B1", name="시·군·구 위원회", members=slot(10), meetings=slot(4), unit_won=slot(100_000), unpaid=[],
                event_meetings=[])
    if units is not None:
        body["units"] = units
    return dict(factors=[dict(clause_id="안 제21조", years=list(years), years_why="부칙", bodies=[body], premises=[])])


class UnitsTest(unittest.TestCase):
    def test_local_body_is_multiplied_by_the_number_of_places(self):
        # 시·군·구마다 두는 위원회: 한 곳 10명 × 4회 × 10만원 = 400만원, 226곳이면 9억 400만원(1곳분만 세던 버그)
        per = committee_calc.compute(committee(slot(226)), [], "X", "2025-01-01", "t")["scenarios"]["기본"]["per_year_won"]
        self.assertEqual(per["2026"], 226 * 10 * 4 * 100_000)

    def test_missing_units_means_one_place_and_range_is_checked(self):
        per = committee_calc.compute(committee(), [], "X", "2025-01-01", "t")["scenarios"]["기본"]["per_year_won"]
        self.assertEqual(per["2026"], 4_000_000)
        bad = committee_calc.check(committee(slot(0)), [dict(clause_id="안 제21조")], "")
        self.assertTrue(any("units" in p and "허용 범위" in p for p in bad))

    def test_unit_card_shown_only_for_several_places(self):
        cards = committee_calc.compute(committee(slot(226)), [], "X", "2025-01-01", "t")["evidence"]
        self.assertTrue(any("설치 단위 수" in c["variable"] for c in cards))
        cards = committee_calc.compute(committee(slot(1)), [], "X", "2025-01-01", "t")["evidence"]
        self.assertFalse(any("설치 단위 수" in c["variable"] for c in cards))


class PeriodTest(unittest.TestCase):
    def test_lump_years_before_the_period_are_rejected(self):
        # 부칙 기한까지 하는 전수조사를 추계기간 첫해보다 앞선 해에 나눠 넣던 문제
        ans = dict(items=[item(years=[2021, 2022])], not_estimated=[], side_costs=SC, period_start=2022, period_length=5)
        self.assertTrue(any("추계기간 2022~2026 밖" in p for p in lump.check(ans, F, "2024-07-01")))
        ans["items"] = [item(years=[2022])]
        self.assertEqual(lump.check(ans, F, "2024-07-01"), [])

    def test_longer_period_is_allowed_when_the_law_extends_it(self):
        ans = dict(items=[item(years=list(range(2026, 2033)))], not_estimated=[], side_costs=SC, period_start=2026,
                   period_length=7)
        self.assertEqual(lump.check(ans, F, "2024-07-01"), [])

    def test_committee_keeps_the_period_set_earlier(self):
        f = [dict(clause_id="안 제21조")]
        off = committee_calc.check(committee(years=range(2027, 2032)), f, "", period=(2026, 2030))
        self.assertTrue(any("앞 단계에서 정한 추계기간 2026~2030 밖" in p for p in off))
        self.assertFalse(any("추계기간" in p for p in committee_calc.check(committee(), f, "", period=(2026, 2030))))
        text = committee_calc.prompt("X", "2023-05-11", [dict(clause_id="안 제21조", title="위원회", quote="", content="")],
                                     period=(2026, 2030, "공포 후 3년 시행"))
        self.assertIn("2026~2030년으로 정했습니다", text)

    def test_long_grace_period_rows_are_in_the_rule(self):
        self.assertIn("공포 후 2년 이상", lump.prompt("X", "2023-05-11", F, ""))


class InquiryRowTest(unittest.TestCase):
    def test_one_bad_row_does_not_sink_the_other_rows_of_the_question(self):
        # 같은 질문의 두 줄 중 하나(게시일 빈칸)만 실패 — 멀쩡한 실적 줄은 남아야 한다
        good = dict(q=1, found=True, kind="의안 본문", answer="12회", quote="위원회는 매월 회의를 연다", ref="", url="",
                    published_at="")
        bad = dict(q=1, found=True, kind="웹", answer="10회", quote="2022년 10회 개최", ref="",
                   url="https://www.moe.go.kr/x", published_at="")
        op = "제5조 위원회는 매월 회의를 연다"
        self.assertEqual(inquiry._fact_problems(good, {}, {}, "2023-01-09", op), [])
        self.assertTrue(inquiry._fact_problems(bad, {}, {}, "2023-01-09", op))
        msgs = inquiry.check(dict(facts=[good, bad]), [dict(factor="", question="", rule="")], {}, {}, "2023-01-09", op)
        self.assertTrue(msgs and all("2번째 답" in m for m in msgs))

    def test_clause_id_is_set_apart_from_the_title(self):
        text = inquiry.factors_block([dict(clause_id="안 제5조", title="국제기구 분담금 심의위원회", content="", decision="추계")])
        self.assertIn("[안 제5조] 국제기구", text)


if __name__ == "__main__":
    unittest.main()
