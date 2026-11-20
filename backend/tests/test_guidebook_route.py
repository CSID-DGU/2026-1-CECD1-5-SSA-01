"""가이드북 위원회 라우팅·근거 거르기: 성격·형태 → 단계별 절, 이 의안·같은 의안명 정답지는 근거에서 뺀다."""
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from backend.nabo_style import guidebook

CARDS = {
    "case_names": {"2200001": "가법안", "2200002": "나법안", "2200003": "다법안", "2200004": "라법안", "2200005": "가법안"},
    "routes": {"위원회.who_is_paid": {"stages": ["인원"], "types": ["전체"], "forms": ["전체"]}},
    "core_support": {"위원회.who_is_paid#0": {"cases": [{"bill_no": "2200002", "reply": "2025-01-01"}], "counter": [],
                                              "census": ["MEM-01"], "add_notes": []}},
    "orders": [{"stage": "회의", "types": ["전체"], "text": "1) 조문에 횟수가 있으면 그대로\n2) 없으면 유사 위원회 실적"}],
    "chapters": [{"chapter": "위원회수당", "chapter_title": "t", "sections": [
        {"id": "위원회수당.회의", "title": "회의 수", "when": "회의 수를 정할 때",
         "route": {"stages": ["회의"], "types": ["정책심의·조정형"], "forms": ["신설"]},
         "rules": [{"if": "근거 없음", "then": "연 4회", "choose": "유사 실적이 있으면 그쪽",
                    "cases": [{"bill_no": c, "reply": "2025-01-01"} for c in ("2200001", "2200002", "2200003", "2200004")],
                    "counter": [{"bill_no": "2200005", "reply": "2025-02-01"}]},
                   {"if": "좁은 상황", "then": "연 2회", "cases": [{"bill_no": "2200001", "reply": "2025-01-01"},
                                                              {"bill_no": "2200002", "reply": "2025-01-01"}]},
                   {"if": "다수와 갈린 판단", "then": "연 12회", "dropped": {"by": "MTG-01"},
                    "cases": [{"bill_no": "2200003", "reply": "2025-01-01"}]}]},
        {"id": "위원회수당.분쟁", "title": "분쟁 건수", "when": "건별 심사",
         "route": {"stages": ["회의"], "types": ["분쟁조정·심판·심사형"], "forms": ["전체"]},
         "rules": [{"if": "건별", "then": "건수 역산", "cases": [{"bill_no": "2200003", "reply": "2026-05-01"}]}]}]},
        {"chapter": "위원회판정", "chapter_title": "t", "sections": [
            {"id": "위원회판정.신설", "title": "신설 판정", "when": "신설",
             "route": {"stages": ["판정"], "types": ["전체"], "forms": ["신설"]},
             "rules": [{"if": "필수 신설", "then": "추계", "cases": [{"bill_no": "2200004", "reply": "2025-01-01"}]}]}]}]}


class GuidebookRouteTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        f = pathlib.Path(self.dir.name) / "c.json"
        f.write_text(json.dumps(CARDS, ensure_ascii=False), encoding="utf-8")
        self.patch = mock.patch.object(guidebook, "CARDS", f)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.dir.cleanup()

    def test_own_and_same_name_answers_leave_the_basis(self):
        # 가법안(2200001·2200005)을 추계하면: 넓은 규칙은 남되 그 의안명 사례는 근거·반대 수에서 빠지고, 좁은 규칙은 통째로 빠진다
        text = guidebook.render(["위원회수당.회의"], "2200001", "2026-01-01", "가법안(홍길동의원 등 10인)")
        self.assertIn("연 4회 [근거 3건]", text)
        self.assertNotIn("반대", text.split("연 4회")[1].split("\n")[0])
        self.assertNotIn("연 2회", text)
        self.assertNotIn("연 12회", text)  # 다수 판단과 갈려 뺀 규칙
        self.assertIn("↳ 고르는 법: 유사 실적이 있으면 그쪽", text)
        self.assertNotRegex(text, r"2[12]\d{5}")

    def test_cutoff_applies_unless_timeless(self):
        self.assertNotIn("§ 위원회수당.분쟁", guidebook.render(["위원회수당.분쟁"], "", "2026-01-01"))
        with mock.patch.object(guidebook, "TIMELESS", True):
            self.assertIn("건수 역산", guidebook.render(["위원회수당.분쟁"], "", "2022-01-01"))

    def test_counts_show_counter_cases(self):
        text = guidebook.render(["위원회수당.회의"], "", "2026-01-01")
        self.assertIn("[근거 4건, 반대 1건]", text)
        self.assertIn("반대가 적지 않으면", text)

    def test_route_follows_type_and_form_then_stage_order(self):
        secs = guidebook.sections("2026-01-01")
        picks = guidebook.route([{"name": "위원회", "clause": "안 제5조", "types": ["정책심의·조정형"], "forms": ["신설"]}], secs)
        ids = [p["section"] for p in picks]
        self.assertNotIn("위원회수당.분쟁", ids)  # 성격이 다른 절은 펼치지 않는다
        self.assertLess(ids.index("위원회판정.신설"), ids.index("위원회.순서.회의.1"))  # 판정 단계가 먼저
        self.assertLess(ids.index("위원회.순서.회의.1"), ids.index("위원회수당.회의"))  # 단계 안에서는 결정 순서가 먼저
        self.assertEqual(guidebook.for_step(picks, "판정"), ["위원회판정.신설"])
        calc = guidebook.for_step(picks, "수당")
        self.assertTrue(calc[0].startswith(guidebook.ALWAYS_CALC))
        self.assertIn("위원회수당.회의", calc)
        self.assertNotIn("위원회판정.신설", calc)

    def test_core_rules_carry_census_support(self):
        text = guidebook.render(["위원회.who_is_paid"], "", "2026-01-01")
        self.assertIn("[22대 전수 대조 약한 근거 1건]", text)

    def test_toc_lists_committee_menu_not_sections(self):
        with mock.patch.object(guidebook, "ROUTE", True):
            toc = guidebook.toc("2026-01-01")
        self.assertIn("committees 칸", toc)
        self.assertIn("■ 판정 단계", toc)  # 단계별 목차: 절마다 쓰이는 성격·형태를 붙여 보여 준다

    def test_saved_picks_without_stages_keep_chapter_split(self):
        picks = [{"section": "위원회수당.회의"}, {"section": "위원회판정.신설"}]
        self.assertIn("위원회수당.회의", guidebook.for_step(picks, "수당"))
        self.assertNotIn("위원회판정.신설", guidebook.for_step(picks, "수당"))
        self.assertIn("위원회판정.신설", guidebook.for_step(picks, "판정"))


if __name__ == "__main__":
    unittest.main()
