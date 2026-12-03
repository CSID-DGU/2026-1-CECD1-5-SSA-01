"""받으면 계산되는 요인은 추계 보류(추계(부처 자료) + 자료 요청), 3호는 받아도 계산할 수 없어 요청이 없다."""
import unittest

from backend.nabo_style import method, triage

FACTOR = dict(clause_id="안 제5조", title="지원", content="", quote="q", mandatory=False, nature="신규",
              existing_program="", cost_type="현금지원금", effect="지출증가", decision="3호",
              reason_type="재량규정·수요불확실", reason="r", basis="", explain="", agency_data=False)
ASK = dict(ministry="보건복지부", items=["90일 이상 해외 체류 아동 중 보호자가 납세의무자인 아동 수(2024년)"],
           formula="해당 아동 수 × 월 지급액 × 12")
NONE = dict(ministry="", items=[], formula="")


def ans(decision, ask, bodies=None):
    return {"factors": [dict(clause_id="안 제5조", decision=decision, reason_type="재량규정·수요불확실" if decision == "3호" else "해당없음",
                             reason="해당자 수를 파악할 수 없어 추계 곤란", why="부처 자료 전", ask=ask, bodies=bodies or [])]}


BODY = [dict(id="B1", name="지급", method="현금지원 산식", payer="국가", includes="", alt=False, why="")]


class MethodAskTest(unittest.TestCase):
    def test_three_never_carries_a_request(self):
        t = {"factors": [dict(FACTOR)], "exempt": False}
        method.apply(t, ans("3호", ASK))
        d = triage.decide(t)
        self.assertEqual(d["kind"], "미첨부사유서")
        self.assertEqual((d["asks"], d["tentative"]), ([], ""))
        self.assertNotIn("ask", d["factors"][0])

    def test_plain_three_has_no_request(self):
        t = {"factors": [dict(FACTOR)], "exempt": False}
        method.apply(t, ans("3호", NONE))
        d = triage.decide(t)
        self.assertEqual((d["asks"], d["tentative"]), ([], ""))

    def test_agency_estimate_is_on_hold_until_data(self):
        t = {"factors": [dict(FACTOR)], "exempt": False}
        method.apply(t, ans("추계(부처 자료)", ASK, BODY))
        d = triage.decide(t)
        self.assertEqual(d["kind"], "비용추계서")
        self.assertEqual([q["if_none"] for q in d["asks"]], ["3호"])
        self.assertIn("추계를 보류", d["tentative"])
        self.assertIn("미첨부 사유서(3호)로 바뀝니다", d["tentative"])  # 추계 요인이 모두 자료 대기 — 회답 유형까지 잠정

    def test_old_run_three_requests_are_hidden(self):
        old = dict(kind="미첨부사유서", factors=[dict(clause_id="안 제5조", title="지원", decision="3호", ask=dict(ASK, if_none="3호"))],
                   asks=[dict(clause_id="안 제5조", decision="3호", **ASK)], tentative="잠정")
        new = triage.without_three_asks(old)
        self.assertEqual((new["asks"], new["tentative"]), ([], ""))
        self.assertNotIn("ask", new["factors"][0])
        self.assertIs(triage.without_three_asks(new), new)

    def test_revenue_increase_is_never_estimated(self):
        fine = dict(FACTOR, clause_id="안 제36조", title="과징금", effect="수입증가", decision="추계", cost_type="세외수입",
                    reason_type="해당없음", reason="과징금 부과로 세외수입 증가")
        spend = dict(FACTOR, decision="추계", reason_type="해당없음")
        d = triage.decide({"factors": [spend, fine], "exempt": False})
        row = [r for r in d["factors"] if r.get("revenue")][0]
        self.assertEqual((row["decision"], row["reason"]), ("미대상", triage.REVENUE_UP))
        old = dict(factors=[dict(row, decision="추계")])
        self.assertEqual(triage.settle(old)["factors"][0]["decision"], "미대상")

    def test_check(self):
        f = [dict(FACTOR)]
        self.assertTrue(any("ask.items" in p for p in method.check(ans("추계(부처 자료)", NONE, BODY), f)))
        self.assertTrue(any("ask는" in p for p in method.check(ans("재정영향없음", ASK), f)))
        self.assertTrue(any("3호에는 ask" in p for p in method.check(ans("3호", ASK), f)))
        self.assertFalse(any("ask" in p for p in method.check(ans("3호", NONE), f)))
        self.assertTrue(any("ask.formula" in p for p in method.check(ans("추계(부처 자료)", dict(ASK, formula=""), BODY), f)))


if __name__ == "__main__":
    unittest.main()
