"""판단마다 가장 비슷한 선례: 인용한 절의 근거 사례만 후보, 의안번호는 프롬프트에 없음, 인용이 후보 글에 없으면 버림."""
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from backend.nabo_style import guidebook, precedent_pick

CARDS = {
    "case_names": {"2200001": "가법안", "2200002": "나법안", "2200003": "다법안"},
    "core_support": {}, "routes": {}, "orders": [],
    "chapters": [{"chapter": "위원회판정", "chapter_title": "t", "sections": [
        {"id": "위원회판정.상위기관묶음", "title": "t", "when": "t", "route": {},
         "rules": [{"if": "보상금 본체를 추계 못 함", "then": "위원회도 3호로 묶음",
                    "cases": [{"bill_no": "2200001", "reply": "2024-08-02"}, {"bill_no": "2200002", "reply": "2024-11-11"}],
                    "counter": [{"bill_no": "2200003", "reply": "2025-01-01"}]}]}]}]}
TEXTS = {"2200001": "안 제4조 보상금심의위원회 | 판정 3호\n이유: 보상금 산정 방법을 대통령령에 위임해 위원회도 함께 3호로 분류함",
         "2200002": "안 제4조 급여금심의위원회 | 판정 3호\n이유: 지급 대상 규모를 알 수 없어 위원회 운영비도 추계가 곤란함",
         "2200003": "안 제7조 보상위원회 | 판정 추계\n이유: 유사 위원회 운영 실적 2,000만원을 준용해 추계함"}
STATE = dict(ident=dict(bill_no="2112613", title="전사자 보상 특별법안"), cutoff="2021-09-16",
             decision=dict(factors=[dict(clause_id="안 제3조", title="보상심의위원회", content="15인 이내", decision="추계",
                                         cost_type="위원회·협의체", basis="§ 위원회판정.상위기관묶음 규칙을 봄")]),
             method=dict(factors=[dict(clause_id="안 제3조", decision="추계(부처 자료)", reason="수당 추계", why="", bodies=[])]))


class PrecedentPickTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        f = pathlib.Path(self.dir.name) / "c.json"
        f.write_text(json.dumps(CARDS, ensure_ascii=False), encoding="utf-8")
        self.patches = [mock.patch.object(guidebook, "CARDS", f), mock.patch.object(guidebook, "TIMELESS", True),
                        mock.patch.object(precedent_pick, "_text", lambda no, _f: TEXTS[no])]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    def test_candidates_come_from_the_cited_section_without_bill_numbers(self):
        prompt, pool, ids = precedent_pick.build(STATE)
        self.assertEqual(ids, ["안 제3조"])
        self.assertEqual({c["bill_no"] for c in pool.values()}, {"2200001", "2200002", "2200003"})  # 반대 사례도 후보
        self.assertNotRegex(prompt, r"22\d{5}")
        self.assertIn("위원회판정.상위기관묶음", prompt)

    def test_pick_with_a_quote_not_in_the_candidate_is_dropped(self):
        _, pool, _ = precedent_pick.build(STATE)
        p1 = next(k for k, v in pool.items() if v["bill_no"] == "2200001")
        p3 = next(k for k, v in pool.items() if v["bill_no"] == "2200003")
        ans = dict(factors=[dict(clause_id="안 제3조", why="", picks=[
            dict(pid=p1, row="안 제4조", same="보상금 산정 위임", diff="", agrees=False,
                 quote="보상금 산정 방법을 대통령령에 위임해 위원회도 함께 3호로 분류함"),
            dict(pid=p3, row="안 제7조", same="", diff="", agrees=True, quote="지어낸 문장으로 추계했다고 적음")])])
        self.assertTrue(any("글자 그대로 없음" in p for p in precedent_pick.check(ans, pool, ["안 제3조"])))
        out = precedent_pick.attach(ans, pool)
        self.assertEqual([p["bill_no"] for p in out[0]["picks"]], ["2200001"])
        self.assertEqual(out[0]["picks"][0]["bill_name"], "가법안")
        self.assertFalse(out[0]["picks"][0]["agrees"])

    def test_run_retries_once_and_never_blocks(self):
        calls = []

        def gpt(name, prompt, schema, **_k):
            calls.append(name)
            return dict(factors=[]), {}
        out = precedent_pick.run(gpt, dict(STATE), lambda *a: None)
        self.assertEqual(calls, ["precedent_pick", "precedent_pick"])
        self.assertEqual(out, [])

    def test_no_cited_section_means_no_call(self):
        st = json.loads(json.dumps(STATE))
        st["decision"]["factors"][0]["basis"] = "가이드 없음"
        self.assertEqual(precedent_pick.run(lambda *a, **k: self.fail("불렀음"), st, lambda *a: None), [])


class SummaryFallbackTest(unittest.TestCase):
    def test_case_without_casebook_rows_falls_back_to_the_reply_summary(self):
        text = "Ⅰ. 비용추계 결과 ❑개정안에 따라 ○○법원을 신설하는 경우 추가재정소요는 5년간 100억원 2. 비용추계의 총괄적 전제 ❑청사를 신축"
        with mock.patch.object(precedent_pick, "_casebook", return_value={}), \
                mock.patch("backend.nabo_style.committee_calc._estimate_texts", return_value={"9999999": text}):
            out = precedent_pick._text("9999999", {"title": "", "content": ""})
        self.assertIn("비용추계 결과 ❑개정안에 따라 ○○법원을 신설", out)
        self.assertIn("총괄적 전제 ❑청사를 신축", out)


if __name__ == "__main__":
    unittest.main()
