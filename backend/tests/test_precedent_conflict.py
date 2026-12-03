"""상황이 가장 가까운 선례(closest)와 최종 판정이 다르면 경고한다. 1차 판정을 뒤집은 경우는 따로 표시한다."""
import unittest

from backend.nabo_style import precedent_pick as pp

POOL = {"P1": dict(bill_no="9000001", reply_date="2024-04-05", rule="r", text="법제위원회를 신설하여 추계함"),
        "P2": dict(bill_no="9000002", reply_date="2024-05-01", rule="r", text="조직 규모를 예측하기 어려워 제3호")}


def ans(closest, agrees2=False):
    return {"factors": [{"clause_id": "안 제21조제5항", "closest": closest, "why": "",
                         "picks": [dict(pid="P1", row="1조", same="", diff="", quote="법제위원회를 신설하여 추계함", agrees=True),
                                   dict(pid="P2", row="2조", same="", diff="", quote="조직 규모를 예측하기 어려워 제3호", agrees=agrees2)]}]}


class PrecedentConflictTest(unittest.TestCase):
    first = [dict(clause_id="안 제21조제5항", decision="3호")]
    final = [dict(clause_id="안 제21조제5항", decision="추계")]

    def test_closest_disagreeing_after_flip_is_flagged(self):
        basis = pp.attach(ans("P2"), POOL)
        found = pp.conflicts(basis, self.first, self.final)
        self.assertEqual([(f["clause_id"], f["bill_no"], f["flipped"]) for f in found], [("안 제21조제5항", "9000002", True)])
        self.assertIn("1차 판정을 뒤집었는데", pp.conflict_warning(found))

    def test_closest_agreeing_is_quiet(self):
        basis = pp.attach(ans("P1"), POOL)
        self.assertEqual(pp.conflicts(basis, self.first, self.final), [])
        self.assertEqual(pp.conflict_warning([]), "")

    def test_no_flip_still_warns_without_flip_note(self):
        basis = pp.attach(ans("P2"), POOL)
        found = pp.conflicts(basis, self.final, [dict(clause_id="안 제21조제5항", decision="추계(부처 자료)")])
        self.assertEqual([f["flipped"] for f in found], [False])
        self.assertNotIn("뒤집었는데", pp.conflict_warning(found))

    def test_check_requires_closest_among_picks(self):
        pool_ids = ["안 제21조제5항"]
        self.assertTrue(any("closest" in p for p in pp.check(ans(""), POOL, pool_ids)))
        self.assertTrue(any("closest" in p for p in pp.check(ans("P9"), POOL, pool_ids)))
        self.assertFalse(any("closest" in p for p in pp.check(ans("P2"), POOL, pool_ids)))


if __name__ == "__main__":
    unittest.main()
