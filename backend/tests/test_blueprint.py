"""설계도·자료 요청서: 빈칸은 요청서로, 요청 기관은 사유 문장에서(없으면 같은 그룹의 앞 요청에서)."""
import unittest

from backend.nabo_style import blueprint

WHY = "공개 자료 없음 — 부처 자료 필요: 1구간 1인당 평균 감액액 — 국민연금공단·보건복지부 자료 필요."
OUT = dict(
    status="needs_input",
    spec=dict(bill_no="X", bill_title="t", payment_years=[2025, 2026], excluded=[],
              groups=[dict(name="g", recipients=dict(value=5, grade="공식 통계", source="s"),
                           amount=dict(min=0, card=dict(grade="근거 없음", source="")))]),
    state=dict(design=dict(groups=[dict(name="g", sign=1, who="w", times_per_year=12)],
                           split=dict(why="국가 100%")),
               decision=dict(factors=[dict(clause_id="c1", title="t", decision="추계", reason="r")])),
    data_requests=[dict(item="g", why=WHY), dict(item="g", why="비율 필요")])


class BlueprintTest(unittest.TestCase):
    def test_blank_cells_become_requests(self):
        bp = blueprint.build(OUT)
        self.assertEqual((bp["filled"], bp["cells"]), (1, 2))
        self.assertEqual(bp["requests"][0]["agencies"], ["국민연금공단", "보건복지부"])
        self.assertEqual(bp["requests"][1]["agencies"], ["국민연금공단", "보건복지부"])
        self.assertEqual(bp["requests"][0]["need"], "1구간 1인당 평균 감액액")
        self.assertIn("빈칸 → 자료 요청", blueprint.markdown(bp))



class CashFrameTest(unittest.TestCase):
    def test_leave_frame_reaches_design_and_triage_without_bill_numbers(self):
        from backend.nabo_style import guides
        text = "고용보험법 제18조의2 배우자출산휴가 급여의 지급기간을 5일에서 20일로 한다"
        block = guides.frames_block(text, "X")
        self.assertIn("÷5", block)
        self.assertNotRegex(block, r"2[12]\d{5}")
        self.assertTrue(any("추계" in l for l in guides.frames_triage(text.replace(" ", ""))))

    def test_unrelated_bill_gets_no_frame(self):
        from backend.nabo_style import guides
        self.assertEqual(guides.frames_block("도로교통법 일부개정법률안 운전면허 적성검사", ""), "")

    def test_redress_frame_tells_committee_to_use_the_old_committee_ledger(self):
        # 재시험 3건: 위원회를 위원 수당으로만 쌓거나 사무국을 빼서 과소, 규모가 다른 위원회를 빌려 과대
        from backend.nabo_style import guides
        block = guides.frames_block("납북피해자 피해위로금을 지급하고 위로금심의위원회를 둔다", "X")
        self.assertIn("사무국 인건비 포함", block)
        self.assertIn("송달 후 1년", block)


class CommitteeMethodTest(unittest.TestCase):
    """위원회 해체(카드 917장): 사무처·상임위원이 붙은 기구는 총액형 154/169, 수당 단가는 423/423 고정."""

    def _factor(self, quote):
        return dict(clause_id="안 제5조", title="위원회", quote=quote, cost_type="위원회·협의체")

    def test_body_with_secretariat_is_not_sent_to_the_allowance_calculator(self):
        from backend.nabo_style import lump
        ans = dict(items=[], side_costs=[], not_estimated=[dict(item="안 제5조", reason="위원회 수당 산식으로 추계")])
        problems = lump.check(ans, [self._factor("위원회에 사무처를 둔다")], "2025-01-01")
        self.assertTrue(any("사무처" in p for p in problems))
        problems = lump.check(ans, [self._factor("위원회는 위원 15명으로 구성한다")], "2025-01-01")
        self.assertFalse(any("사무처" in p for p in problems))

    def test_allowance_is_frozen_in_the_lump_prompt(self):
        from backend.nabo_style import lump
        text = lump.prompt("X", "2025-01-01", [self._factor("q")], "")
        self.assertIn("안건검토비는 동결", text)
        self.assertNotIn("명목임금상승률을 씁니다", text)


class CommitteeUnitDeskTest(unittest.TestCase):
    def test_guideline_unit_follows_the_desk_of_the_standing_committee(self):
        # 지침 단가는 소관 묶음(담당 부서)마다 한 값: 국토·농해수·과방 30만원, 복지·교육 20만원, 행안·정무·산자 25만원
        from backend.nabo_style import committee_calc
        self.assertIn("지침 단가로 30만원", committee_calc._unit_style("국토교통위원회"))
        self.assertIn("지침 단가로 20만원", committee_calc._unit_style("보건복지위원회"))
        self.assertIn("지침 단가로 25만원", committee_calc._unit_style("행정안전위원회"))
        self.assertIn("2026년 7월 이후 회답은", committee_calc._unit_style("행정안전위원회"))


class CommitteeMeetingsTest(unittest.TestCase):
    def test_meeting_step_sees_event_rule_and_casewise_monthly_exception(self):
        # 재시험 3건 모두 회의 횟수만 틀림: 사건형을 매년, 건별 판정형을 연 4회, 같은 부처 유사 위원회 실적을 상한으로만
        from backend.nabo_style import committee_calc
        text = committee_calc._slot_guide()
        self.assertIn("사건 연도에만 계상", text)
        self.assertIn("연 12회를 value", text.replace("'", "").replace("매월 1회, ", ""))
        self.assertIn("인원(민간 비율)도 같은 위원회에서 빌린다", text)
        self.assertIn("결원·정기인사로 매년 다시 추천한다고 가정하지 않는다", text)
        self.assertIn("관계 중앙행정기관 소속 공무원'(직급·인원 제한 없음)이면 이 규칙이 아니다", text)
        self.assertIn("늘어난 정원 자리 수", text)
        self.assertIn("현행 민간위원 수(시행령 구성 조문)", text)
        self.assertIn("이미 운영 중인 위원회(정수 확대·구성 변경)에는 적용하지 않는다", text)
        self.assertIn("이미 운영 중인 몫은 늘어난 인원만", text)


class EventCommitteeComputeTest(unittest.TestCase):
    def test_event_committee_is_charged_only_in_event_years(self):
        # 전담재판부 추천위원회: 5명 × 35만원, 구성 시점 2회(심급별 1회) — 5년에 고르게 나누지 않는다
        from backend.nabo_style import committee_calc
        slot = lambda v: dict(value=v, min=v, max=v, kind="본문", source="", quote="", why="")
        body = dict(name="후보추천위원회", members=slot(5), meetings=slot(1), unit_won=slot(350000), unpaid=[],
                    event_meetings=[dict(year=2027, meetings=1), dict(year=2028, meetings=1)])
        ans = dict(factors=[dict(clause_id="안 제1조", years=list(range(2027, 2032)), years_why="", bodies=[body], premises=[])])
        per = committee_calc.compute(ans, [], "X", "2025-12-05", "t")["scenarios"]["기본"]["per_year_won"]
        self.assertEqual((per["2027"], per["2028"], per["2029"]), (1_750_000, 1_750_000, 0))
        text = committee_calc.prompt("X", "2026-03-12", [dict(clause_id="안 제1조", title="위원회", quote="", content="")])
        self.assertNotIn("2217409", text)  # 연도 규칙에 의안번호(정답)가 실려 새던 문제
        self.assertIn('{"year": 2027', committee_calc.prompt("X", "2025-12-05", [dict(clause_id="안 제1조", title="위원회", quote="", content="")]))
        body["event_meetings"] = [dict(year=2035, meetings=1)]
        self.assertTrue(any("추계기간" in p for p in committee_calc.check(ans, [dict(clause_id="안 제1조")], "")))


class TwinCommitteeTest(unittest.TestCase):
    def test_earlier_estimate_of_the_same_law_reaches_the_committee_step(self):
        # 같은 법률·같은 위원회를 먼저 추계한 공개 추계서는 인원·회의 횟수를 그대로 다시 쓴다(경찰법 수사심의위원회 2건)
        from backend.nabo_style import committee_calc
        f = [dict(clause_id="안 제16조의3", title="경찰수사심의위원회", content="", quote="")]
        law = "국가경찰과 자치경찰의 조직 및 운영에 관한 법률 일부개정법률안"
        twins = committee_calc.twin_premises([], f, "2220489", "2026-08-07", law=law)
        if not twins:
            self.skipTest("추계서 텍스트 없음")
        self.assertTrue(any("월 2회" in x for t in twins for x in t["sentences"]))
        self.assertEqual(committee_calc.twin_premises([], f, "2220489", "2026-08-07", law="도로교통법 일부개정법률안"), [])
        self.assertEqual(committee_calc.twin_premises([], f, "2220489", "2026-07-20", law=law), [])  # 회답 전이면 안 보임

    def test_same_law_twin_clause_reaches_triage_below_the_similarity_floor(self):
        from backend.nabo_style import precedents
        cand = [dict(article="제16조의3", title="경찰수사심의위원회", text="① 경찰수사심의위원회를 둔다 ⑤ 회의는 회의 시마다 위원 15명으로 구성한다")]
        law = "국가경찰과 자치경찰의 조직 및 운영에 관한 법률 일부개정법률안"
        if not precedents._book():
            self.skipTest("케이스북 없음")
        found = precedents.similar_clauses(cand, "2026-08-07", "2220489", bill_name=law)
        self.assertTrue(any(r["bill_no"] == "2219997" for rows in found.values() for r in rows))
        self.assertFalse(precedents.similar_clauses(cand, "2026-08-07", "2220489", bill_name="도로교통법 일부개정법률안"))


class PeriodDaysTest(unittest.TestCase):
    def test_cap_named_with_days_in_brackets_is_divided(self):
        # '배우자 출산휴가 급여 상한액(20일)'을 1일 단가로 쓰면 20배 과대(재시험에서 발견)
        from backend.nabo_style import ai_pipeline
        self.assertEqual(ai_pipeline._period_days({"name": "배우자 출산휴가 급여 상한액(20일)", "unit": "원"}), 20)
        self.assertEqual(ai_pipeline._period_days({"name": "1일 지원단가", "unit": "원"}), 0)


class GuidebookTest(unittest.TestCase):
    def test_card_rules_show_only_cases_replied_before_the_bill(self):
        # 카드 절의 근거는 발의일 전 회답만 — 이 의안 자신·이후 회답은 사례 수에서도 빠진다
        from unittest import mock
        import json, tempfile, pathlib
        from backend.nabo_style import guidebook
        data = {"chapters": [{"chapter": "위원회총액", "chapter_title": "t", "sections": [
            {"id": "위원회총액.연장", "title": "한시 위원회 연장", "when": "활동기간을 늘릴 때",
             "rules": [{"if": "활동기간 연장", "then": "최신 예산 × 연장 개월 월할",
                        "cases": [{"bill_no": "2212546", "reply": "2025-09-03"}, {"bill_no": "2219538", "reply": "2026-09-09"}]}]}]}]}
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "c.json"
            f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(guidebook, "CARDS", f):
                early = guidebook.render(["위원회총액.연장"], "2219999", "2026-06-26")
                self.assertIn("약한 근거 1건", early)
                self.assertNotRegex(early, r"2[12]\d{5}")
                self.assertNotIn("월할", guidebook.render(["위원회총액.연장"], "2219538", "2026-12-01"))  # 자기 정답이 섞인 규칙은 통째로 빠짐
                self.assertIn("2건", guidebook.render(["위원회총액.연장"], "", "2026-12-01"))
                self.assertNotIn("위원회총액.연장", guidebook.toc("2025-01-01"))

    def test_condition_split_section_follows_the_general_rule_it_overrides(self):
        # 일반 위원회 규칙과 정답지가 갈려 조건을 나눈 절은, 일반 규칙만 골라도 바로 뒤에 붙고 우선한다고 적힌다
        from unittest import mock
        import json, tempfile, pathlib
        from backend.nabo_style import guidebook
        data = {"chapters": [{"chapter": "위원회수당", "chapter_title": "t", "sections": [
            {"id": "위원회수당.재량하위기구", "title": "재량 하위기구", "when": "둘 수 있다",
             "rules": [{"if": "분과 수가 법률에 있음", "then": "추계", "cases": [{"bill_no": "2212546", "reply": "2025-09-03"}]}]}],
            "resolved_conflicts": [{"existing": "sub_bodies: 재량 하위기구는 3호", "to": "위원회수당.재량하위기구"}]}]}
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "c.json"
            f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(guidebook, "CARDS", f):
                text = guidebook.render(["위원회.sub_bodies"], "2219999", "2026-06-26")
        self.assertLess(text.index("§ 위원회.sub_bodies"), text.index("§ 위원회수당.재량하위기구"))
        self.assertIn("그 절이 우선", text)

    def test_append_mode_adds_sections_and_drops_rules_naming_bills(self):
        from unittest import mock
        import json, tempfile, pathlib
        from backend.nabo_style import guidebook
        from backend.nabo_style.research import guidebook_build
        old = {"chapters": [{"chapter": "위원회판정", "chapter_title": "t", "sections": [
            {"id": "위원회판정.기존", "title": "a", "when": "a", "rules": [{"if": "x", "then": "y", "cases": [{"bill_no": "2200001", "reply": "2024-01-01"}]}]}]}]}
        add = [{"chapter": "위원회판정", "mode": "append", "chapter_title": "t", "sections": [
            {"id": "위원회판정.새절", "title": "b", "when": "b", "rules": [
                {"if": "설치 의무·단위 수 확정", "then": "추계", "cases": ["2200002"]},
                {"if": "2200003 의안처럼", "then": "3호", "cases": ["2200003"]}]}]}]
        with tempfile.TemporaryDirectory() as d:
            cards, new = pathlib.Path(d) / "c.json", pathlib.Path(d) / "n.json"
            cards.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
            new.write_text(json.dumps(add, ensure_ascii=False), encoding="utf-8")
            with mock.patch.object(guidebook, "CARDS", cards), \
                 mock.patch.object(guidebook_build, "_replies", return_value={"2200002": "2025-01-01", "2200003": "2025-01-01"}):
                guidebook_build.add_chapters([new])
            ch = json.loads(cards.read_text(encoding="utf-8"))["chapters"][0]
        self.assertEqual([s["id"] for s in ch["sections"]], ["위원회판정.기존", "위원회판정.새절"])
        self.assertEqual([r["if"] for r in ch["sections"][1]["rules"]], ["설치 의무·단위 수 확정"])  # 번호가 든 규칙은 뺌

    def test_table_cells_are_not_glued_when_matching_quoted_amounts(self):
        # '52 4,315'(백만원 표)에서 공백을 지우면 524,315가 되어 4,315백만원을 못 찾던 문제
        from backend.nabo_style import lump
        self.assertTrue(lump._number_in("(단위: 백만원) 기관운영 4,263 - - 52 - 52 4,315", 4_315_000_000))


if __name__ == "__main__":
    unittest.main()


class MethodStageTest(unittest.TestCase):
    """방법 결정: 기구마다 방법 하나, 3호와 부처 자료 요청을 나누고, 3호의 '추계한다면'은 합계 밖 참고 금액으로."""

    def _tri(self):
        f = lambda cid, d, ct, r="": dict(clause_id=cid, title=cid, quote="q", content="c", effect="지출증가", mandatory=True,
                                          nature="신규", existing_program="", cost_type=ct, decision=d,
                                          reason_type="해당없음" if d == "추계" else "유사사례·자료없음", reason=r,
                                          agency_data=False)
        return dict(exempt=False, factors=[f("안 제16조의2", "3호", "정보시스템", "기존 설비 활용 여부를 알 수 없음"),
                                           f("안 제6조", "3호", "위원회·협의체", "위원 수를 대통령령에 위임함")])

    def _ans(self):
        body = lambda i, n, m, alt=False, payer="국가": dict(id=i, name=n, method=m, payer=payer, includes="", alt=alt, why="w")
        return dict(factors=[
            dict(clause_id="안 제16조의2", decision="추계(부처 자료)", reason_type="해당없음", reason="", why="F1 구축비는 부처 자료",
                 ask=dict(ministry="고용노동부", items=["원격영상회의 시스템 구축비"], formula="구축비 1식"),
                 bodies=[body("B1", "원격영상회의 시스템", "부처 제출 자료")]),
            dict(clause_id="안 제6조", decision="3호", reason_type="하위법령위임", reason="위원 수를 대통령령에 위임하여 추정 곤란",
                 why="위원회판정.구성위임", bodies=[body("B2", "노동위원회 증원", "수당 산식", alt=True)])])

    def test_agency_data_turns_a_statement_into_an_estimate(self):
        from backend.nabo_style import method, triage
        t = self._tri()
        self.assertEqual(triage.decide(t)["kind"], "미첨부사유서")
        ans = self._ans()
        self.assertEqual(method.check(ans, t["factors"]), [])
        method.apply(t, ans)
        d = triage.decide(t)
        self.assertEqual(d["kind"], "비용추계서")
        self.assertEqual(d["needs_agency"], ["안 제16조의2"])
        self.assertEqual(t["factors"][0]["first_decision"], "3호")
        self.assertEqual([b["id"] for b in method.bodies(ans, alt=True)], ["B2"])

    def test_check_rejects_missing_factor_mixed_alt_and_duplicate_body(self):
        from backend.nabo_style import method
        t, ans = self._tri(), self._ans()
        ans["factors"][1]["bodies"][0]["alt"] = False
        ans["factors"][0]["bodies"].append(dict(ans["factors"][0]["bodies"][0]))
        probs = method.check(dict(factors=ans["factors"]), t["factors"])
        self.assertTrue(any("alt=true" in p for p in probs))
        self.assertTrue(any("두 줄" in p for p in probs))
        self.assertTrue(any("빠짐" in p for p in method.check(dict(factors=ans["factors"][:1]), t["factors"])))

    def test_alternative_amounts_stay_out_of_the_total(self):
        from backend.nabo_style import ai_pipeline
        slot = lambda v: dict(value=v, min=v, max=v, kind="본문", source="", quote="", why="")
        com = dict(factors=[dict(clause_id="안 제6조", years=[2027, 2028], years_why="", premises=[],
                                 bodies=[dict(body_id="B2", name="증원", members=slot(10), meetings=slot(4), unit_won=slot(250000),
                                              unpaid=[], event_meetings=[])])])
        main, alt = ai_pipeline._split_committee(com, {"안 제6조"})
        self.assertIsNone(main)
        decision = dict(factors=[dict(clause_id="안 제6조", title="노동위원회", quote="q", decision="3호", reason="r")])
        out = ai_pipeline._alternatives(None, alt, decision, dict(bill_no="X", title="t"), "2026-01-01", self._ans())
        self.assertEqual(out[0]["total_won"], 2 * 10 * 4 * 250000)
        self.assertEqual(out[0]["bodies"][0]["id"], "B2")

    def test_calculators_check_body_ids_instead_of_letter_patterns(self):
        from backend.nabo_style import committee_calc, lump
        slot = lambda v: dict(value=v, min=v, max=v, kind="기본값", source="", quote="", why="")
        com = dict(factors=[dict(clause_id="안 제6조", years=[2027], years_why="한시 1년 — 부칙 제2조 유효기간", premises=[],
                                 bodies=[dict(body_id="B9", name="본위원회", members=slot(5), meetings=slot(4), unit_won=slot(250000),
                                              unpaid=[], event_meetings=[])])])
        f = [dict(clause_id="안 제6조")]
        probs = committee_calc.check(com, f, "실무위원회를 둘 수 있다", bodies=[dict(id="B2")])
        self.assertTrue(any("B2가 bodies에 없음" in p for p in probs))
        self.assertTrue(any("'B9'" in p for p in probs))
        self.assertFalse(any("둘 수 있다" in p for p in probs))
        empty = dict(items=[], side_costs=[], not_estimated=[dict(item="B3 사무국", reason="정원 미정 — 부처 자료")])
        fac = [dict(clause_id="B3 사무국", cost_type="위원회·협의체", title="사무국", quote="사무국을 둔다")]
        self.assertEqual([p for p in lump.check(empty, fac, "2026-01-01", bodies=[dict(id="B3")]) if "B3" in p and "없음" in p], [])
        self.assertTrue(lump.check(dict(empty, not_estimated=[]), fac, "2026-01-01", bodies=[dict(id="B3")]))

    def test_local_committee_allowance_is_local_money(self):
        from backend.nabo_style import committee_calc
        slot = lambda v: dict(value=v, min=v, max=v, kind="본문", source="", quote="", why="")
        com = dict(factors=[dict(clause_id="안 제10조", years=[2027], years_why="", premises=[],
                                 bodies=[dict(body_id="B1", name="시·도 자문회의", members=slot(10), meetings=slot(4),
                                              unit_won=slot(300000), unpaid=[], event_meetings=[])])])
        sc = committee_calc.compute(com, [], "X", "2026-01-01", "t", payers={"B1": "지방"})["scenarios"]["기본"]
        self.assertEqual((sc["national_won"], sc["local_won"]), (0, 12_000_000))


class InquiryTest(unittest.TestCase):
    def test_quotes_must_be_in_the_cited_passage_and_web_must_be_official_and_early(self):
        from backend.nabo_style import inquiry
        qs = [dict(factor="안 제15조", question="전신 위원회 운영비?", rule="r", queries=["시민사회발전위원회 운영비"])]
        passages = {"P1": dict(bill_no="2200001", bill_name="b", reply_date="2025-01-01",
                               passage="시민사회발전위원회 연간 평균운영비용 1억 2,000만원")}
        ok = dict(facts=[dict(q=1, found=True, kind="선례", answer="1.2억", ref="P1", quote="연간 평균운영비용 1억 2,000만원",
                              url="", published_at="")])
        self.assertEqual(inquiry.check(ok, qs, passages, {}, "2026-01-01", ""), [])
        bad = dict(facts=[dict(ok["facts"][0], quote="연간 2억원")])
        self.assertTrue(inquiry.check(bad, qs, passages, {}, "2026-01-01", ""))
        web = dict(facts=[dict(q=1, found=True, kind="웹", answer="a", ref="", quote="운영비 1억 2천만원 집행",
                               url="https://www.nabo.go.kr/x", published_at="2027-01-01")])
        probs = inquiry.check(web, qs, passages, {}, "2026-01-01", "")
        self.assertTrue(any("공식 기관" in p for p in probs) and any("발의일 이후" in p for p in probs))
        table = inquiry.table(qs, ok, passages, {})
        self.assertIn("2200001", table[0]["source"])
        self.assertIn("[F1]", inquiry.table_block(table))

    def test_passage_search_is_public_before_cutoff_excludes_the_bill_and_ignores_spacing(self):
        from unittest import mock
        from backend.nabo_style import inquiry
        docs = [dict(bill_no="2200001", bill_name="a", reply_date="2025-01-01", text="앞 내용 " * 50 + "시민사회 발전 위원회의 연간 운영비는 1억 2,000만원임"),
                dict(bill_no="2200002", bill_name="b", reply_date="2026-03-01", text="시민사회발전위원회 운영비 3억원"),
                dict(bill_no="2200003", bill_name="c", reply_date="2025-02-01", text="시민사회발전위원회 운영비 2억원")]
        with mock.patch("backend.nabo_style.reference._texts", return_value=docs):
            hits = inquiry.passages_for("시민사회발전위원회 운영비", "2026-01-01", "2200003")
        self.assertEqual([h["bill_no"] for h in hits], ["2200001"])
        self.assertIn("1억 2,000만원", hits[0]["passage"])
