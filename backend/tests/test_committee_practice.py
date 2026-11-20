"""위원회 관행 근거: 같은 류의 위원회에서 같은 방식으로 정한 사례의 건수·값·실제 사례를 표에서만 꺼내 붙인다."""
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from backend.nabo_style import committee_practice as cp


def ex(name, value, how):
    return dict(bill_no="2200001", bill_name=f"{name}법안", committee=name, clause="안 제5조", reply_date="2025-01-01", value=value, how=how,
                quote=f"{name} 인용", note="")


def tab(n, rows):
    return dict(n=n, bills=n, by_basis=[dict(basis=b, n=k, share=round(k / n, 3), values=[dict(value=v, n=c) for v, c in vals],
                                             examples=[ex(f"{b} 사례", vals[0][0], "이유")]) for b, k, vals in rows])


def with_value_examples(t):
    for b in t["by_basis"]:
        for v in b["values"]:
            v["example"] = ex(f"{v['value']} 쓴 위원회", v["value"], "이유")
    return t


BOOK = dict(counts=dict(items=100, estimated=60, bills=50),
            meetings={"전체": tab(60, [("분기 1회 가정", 30, [("4회", 30)]), ("유사 위원회 실적 준용", 25, [("4회", 10), ("3회", 9)]),
                                     ("조문에 횟수 규정", 5, [("2회", 5)])]),
                      "정책 심의·조정": tab(40, [("분기 1회 가정", 24, [("4회", 24)]), ("유사 위원회 실적 준용", 16, [("3회", 9), ("4회", 7)])]),
                      "자문": tab(5, [("분기 1회 가정", 5, [("4회", 5)])]),
                      cp.LOCAL: with_value_examples(tab(30, [("반기·연 1회 가정", 20, [("2회", 20)]), ("분기 1회 가정", 10, [("4회", 10)])]))},
            members_share={"전체": tab(60, [("상한에서 당연직·공무원을 뺌", 20, [("2/3 이상", 12)]), ("비율 가정", 40, [("절반~2/3", 30)])])},
            price={"전체": tab(60, [("예산 집행지침 참석비", 50, [("200,000원", 30), ("150,000원", 20)]), ("근거 없는 가정", 10, [("250,000원", 10)])])})
slot = lambda v, why="": dict(value=v, min=v, max=v, kind="기본값", source="", quote="", why=why)
DESIGN = dict(factors=[dict(clause_id="안 제7조", years=[2027], years_why="", premises=[], bodies=[
    dict(body_id="b1", name="○○정책위원회", units=slot(1), members=slot(12), meetings=slot(4, "실적이 없어 분기 1회"), unit_won=slot(200000),
         unpaid=[], event_meetings=[])])])
FACTORS = [dict(clause_id="안 제7조", title="○○정책위원회 설치", content="국무총리 소속으로 둔다", quote="")]
LAB = dict(clause_id="안 제7조", body_id="b1", type="정책 심의·조정", local=False, cap=18, meetings_basis="분기 1회 가정",
           members_basis="상한에서 당연직·공무원을 뺌", price_basis="예산 집행지침 참석비", why="w")


class CommitteePracticeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        f = pathlib.Path(self.dir.name) / "p.json"
        f.write_text(json.dumps(BOOK, ensure_ascii=False), encoding="utf-8")
        self.p = mock.patch.object(cp, "PRACTICE", f)
        self.p.start()
        cp._book.cache_clear()

    def tearDown(self):
        self.p.stop()
        cp._book.cache_clear()
        self.dir.cleanup()

    def test_evidence_counts_same_type_same_basis_same_value(self):
        e = cp.evidence("meetings", "정책 심의·조정", "분기 1회 가정", 4)
        self.assertEqual((e["scope"], e["scope_n"], e["basis_n"], e["same_value_n"], e["rare"]), ("정책 심의·조정", 40, 24, 24, False))
        self.assertIn("40건 중 24건(60%)", e["text"])
        self.assertEqual(e["others"][0]["basis"], "유사 위원회 실적 준용")  # 다르게 한 경우도 함께

    def test_small_type_falls_back_to_all_and_unseen_value_is_flagged(self):
        e = cp.evidence("meetings", "자문", "유사 위원회 실적 준용", 7)
        self.assertEqual((e["scope"], e["scope_n"], e["same_value_n"], e["rare"]), ("전체", 60, 0, True))
        self.assertIn("7회은 없습니다", e["text"])
        self.assertTrue(cp.evidence("meetings", "정책 심의·조정", "월 1회 이상 가정", 12)["rare"])  # 그 방식 자체가 없음

    def test_local_body_uses_local_table_and_same_value_example_first(self):
        e = cp.evidence("meetings", "정책 심의·조정", "분기 1회 가정", 4, local=True)
        self.assertEqual((e["scope"], e["scope_n"], e["basis_n"], e["same_value_n"]), (cp.LOCAL, 30, 10, 10))
        self.assertEqual(e["examples"][0]["committee"], "4회 쓴 위원회")

    def test_run_attaches_three_values_and_never_changes_design(self):
        before = json.dumps(DESIGN, ensure_ascii=False)
        calls = []

        def gpt(name, prompt, schema, **_k):
            calls.append(prompt)
            return (dict(bodies=[]) if len(calls) == 1 else dict(bodies=[LAB])), {}
        out = cp.run(gpt, DESIGN, FACTORS, lambda *a: None)
        self.assertEqual(len(calls), 2)  # 기구 줄이 빠지면 한 번 다시
        self.assertIn("실적이 없어 분기 1회", calls[0])
        self.assertEqual([e["slot"] for e in out[0]["evidence"]], ["meetings", "members", "price"])
        self.assertEqual(out[0]["evidence"][2]["same_value_n"], 30)
        m = out[0]["evidence"][1]  # 위원 수: 상한 18명 중 12명 = 2/3 이상 → 같은 방식 20건 중 12건
        self.assertEqual((m["same_value_n"], m["assumed"]), (12, True))
        self.assertIn("상한 18명 중 12명(2/3 이상)은 12건", m["text"])
        self.assertEqual(json.dumps(DESIGN, ensure_ascii=False), before)

    def test_block_lists_practice_without_bill_numbers(self):
        b = cp.block()
        self.assertIn("정책 심의·조정(40건): 분기 1회 가정 24건(4회 24)", b)
        self.assertNotIn("자문(", b)  # 사례가 적은 유형은 싣지 않는다
        self.assertNotRegex(b, r"22\d{5}")


if __name__ == "__main__":
    unittest.main()
