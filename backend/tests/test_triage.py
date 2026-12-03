import unittest

from backend.nabo_style.triage import check, corpus_label, decide, grounds_in


def factor(**kw):
    base = dict(clause_id="안 제5조", title="지원", quote="국가는 대상자에게 수당을 지급한다", content="수당 지급",
                effect="지출증가", mandatory=True, nature="신규", existing_program="", cost_type="현금지원금",
                decision="추계", reason_type="해당없음", reason="")
    return {**base, **kw}


def triage(*factors, exempt=False):
    return dict(summary="", exempt=exempt, exempt_reason="", factors=list(factors))


class DecideTests(unittest.TestCase):
    def test_no_fiscal_factor_needs_no_statement(self):
        d = decide(triage(factor(effect="재정영향없음"), factor(effect="수입증가")))
        self.assertEqual(d["kind"], "재정수반없음")
        self.assertEqual(corpus_label(d["kind"]), "첨부없음")
        self.assertTrue(d["revenue_up"])

    def test_only_codifying_existing_programme_goes_to_reference_note(self):
        d = decide(triage(factor(nature="기존사업명문화", decision="기존사업명문화", existing_program="○○사업")))
        self.assertEqual(d["kind"], "참고사항")

    def test_any_estimable_factor_makes_an_estimate_partial_when_others_are_not(self):
        d = decide(triage(factor(), factor(clause_id="안 제9조", decision="3호", reason_type="재량규정·수요불확실",
                                           reason="신청 건수를 합리적으로 예측할 수 없음", cost_type="위원회·협의체")))
        self.assertEqual(d["kind"], "비용추계서")
        self.assertTrue(d["partial"])
        self.assertEqual(d["calculators"], ["현금지원금"])

    def test_all_factors_not_estimated_gives_non_attachment_statement(self):
        d = decide(triage(factor(decision="3호", reason_type="하위법령위임", reason="대상과 규모를 시행령에 위임함")))
        self.assertEqual(d["kind"], "미첨부사유서")
        self.assertEqual(d["grounds"], ["3호"])

    def test_exempt_bill(self):
        self.assertEqual(decide(triage(factor(), exempt=True))["kind"], "적용예외")


class CheckTests(unittest.TestCase):
    operative = "제5조(지원) 국가는 대상자에게 수당을 지급한다."

    def test_quote_must_be_in_operative_text(self):
        problems = check(triage(factor(quote="국가는 모든 국민에게 지급한다")), self.operative)
        self.assertTrue(any("원문에 없음" in p for p in problems))

    def test_ground_and_reason_type_must_agree(self):
        problems = check(triage(factor(decision="3호", reason_type="소액", reason="금액이 작아서 추계하지 않음")),
                         self.operative)
        self.assertTrue(any("3호인데" in p for p in problems))

    def test_codified_programme_needs_its_name(self):
        problems = check(triage(factor(nature="기존사업명문화", decision="기존사업명문화")), self.operative)
        self.assertTrue(any("사업명이 비어" in p for p in problems))

    def test_consistent_answer_passes(self):
        self.assertEqual(check(triage(factor()), self.operative), [])


class GroundsTests(unittest.TestCase):
    def test_reads_table_and_rule_citation_out_of_order(self):
        text = "1.근거규정 2.상세사유 … 연번 조･항 미첨부 근거 규정 1 안제6조 ◦제3호: 의안의 내용이 … 「규칙」 제3조제1항제3호의 미첨부 사유에 해당"
        self.assertEqual(grounds_in(text), ["3호"])

    def test_ignores_unrelated_item_numbers(self):
        self.assertEqual(grounds_in("「산업교육진흥법」 제2조제6호에 따른 산학연협력"), [])

    def test_statement_row_shows_the_clause_reason_not_the_bill_summary(self):
        # 미첨부 행의 reason은 사유서 앞부분(의안 소개)이라, 조문별로 골라 원문 대조한 근거 문장이 있으면 그걸 보인다
        from backend.nabo_style import precedents
        row = dict(bill_no="2200083", clause="7조", reason="개정안은 의료급여의 범위에 간병을 추가하는 내용임")
        picked = {"2200083": {"7조": dict(quote="수가기준과 계산방법 등은 하위법령으로 위임하고 있어", reason_type="하위법령위임")}}
        self.assertIn("하위법령으로 위임", precedents._clause_reason(row, picked))
        self.assertEqual(precedents._clause_reason(dict(row, clause="8조"), picked), row["reason"])



def verdict(level="A", split=(), **row):
    return dict(row, level=level, n=1 + len(split), agree=not split, split=list(split))


class FollowPrecedentTests(unittest.TestCase):
    def setUp(self):
        from backend.nabo_style import precedents
        self.mod = precedents
        self.saved = (precedents.exact, precedents.rate_for, precedents.series_bills, precedents.series)
        precedents.rate_for = lambda *a, **k: dict(type="위원회·협의체", n=100, est=63, three=30, none=7, rate=0.63)
        precedents.series_bills = lambda *a, **k: []
        precedents.series = lambda *a, **k: None

    def tearDown(self):
        self.mod.exact, self.mod.rate_for, self.mod.series_bills, self.mod.series = self.saved

    def run_with(self, precedent, f, series=None):
        from backend.nabo_style.triage import follow_precedents
        self.mod.exact = lambda *a, **k: precedent
        self.mod.series = lambda *a, **k: series
        t = triage(f)
        follow_precedents(t, "", "2026-01-01", "2200001", "어느 법률 일부개정법률안")
        return t["factors"][0]

    def test_same_clause_precedent_overrides_model(self):
        f = self.run_with(verdict(bill_no="2100001", bill_name="어느 법률 일부개정법률안", reply_date="2025-05-01",
                                  decision="추계", clause="제9조", title="위원회", content="", reason=""),
                          factor(decision="3호", reason_type="재량규정·수요불확실", reason="회의 횟수를 알 수 없음"))
        self.assertEqual(f["decision"], "추계")
        self.assertEqual(f["ai_judgement"], "지출증가 · 3호")
        self.assertIn("2100001", f["reason"])
        self.assertEqual(f["practice"]["rate"], 0.63)

    def test_precedent_on_one_article_does_not_regrade_a_grouped_factor(self):
        f = self.run_with(verdict(bill_no="2100003", bill_name="", reply_date="2025-05-01", decision="재정영향없음",
                                  clause="제6조", title="지급금액및지급방법", content="", reason="위원회 운영비는 기본경비"),
                          factor(clause_id="안 제5조·제6조제1항·제2항", decision="추계"))
        self.assertEqual((f["effect"], f["decision"]), ("지출증가", "추계"))
        self.assertTrue(f["precedent"]["partial"])

    def test_precedent_of_no_cost_removes_the_factor(self):
        f = self.run_with(verdict(bill_no="2100002", bill_name="", reply_date="2025-05-01", decision="재정영향없음",
                                  clause="제9조", title="위원회", content="", reason="기존 위원회 활용"), factor())
        self.assertEqual(f["effect"], "재정영향없음")
        self.assertEqual(decide(triage(f))["kind"], "재정수반없음")

    def test_split_precedents_leave_the_model_judgement(self):
        # 2217274: the same 18세 clause was 추계 once and 미대상 later — not followed, shown for review
        split = [dict(bill_no="2205127", bill_name="", reply_date="2024-12-10", decision="추계")]
        f = self.run_with(verdict(split=split, bill_no="2210574", bill_name="", reply_date="2025-07-09",
                                  decision="재정영향없음", clause="제3조", title="위원회", content="", reason=""),
                          factor(decision="3호", reason_type="재량규정·수요불확실", reason="회의 횟수를 알 수 없음"))
        self.assertEqual((f["effect"], f["decision"]), ("지출증가", "3호"))
        self.assertFalse(f["precedent"]["agree"])
        self.assertNotIn("ai_judgement", f)

    def test_same_series_precedent_overrides_when_no_same_clause(self):
        f = self.run_with(None, factor(decision="추계", reason_type="해당없음", reason="유사 위원회 단가로 추계"),
                          series=verdict(level="B", bill_no="2204992", bill_name="해상풍력 법률안", reply_date="2024-12-01",
                                         decision="1호", clause="제6조", title="위원회", content="", reason=""))
        self.assertEqual(f["decision"], "1호")
        self.assertIn("같은 계열", f["reason"])

    def test_no_precedent_keeps_model_judgement(self):
        f = self.run_with(None, factor(decision="3호", reason_type="선언적·권고적", reason="책무 규정이라 규모를 가정할 수 없음"))
        self.assertEqual(f["decision"], "3호")
        self.assertNotIn("ai_judgement", f)



class CandidateTests(unittest.TestCase):
    def test_amendment_instruction_belongs_to_the_amended_article(self):
        from backend.nabo_style.factor_candidates import candidates
        text = ("법률제호 정보통신망법일부를다음과같이개정한다.제48조의2에제7항을다음과같이신설한다."
                "⑦침해사고에대응하기위하여과학기술정보통신부에침해사고조사심의위원회를둔다.")
        arts = {c["article"]: c["kind"] for c in candidates(text)}
        self.assertEqual(arts.get("제48조의2"), "의무 사업")

    def test_exhortation_and_special_case_are_candidates(self):
        from backend.nabo_style.factor_candidates import candidates
        text = ("제3조(국가의책무)국가는한궁의진흥을위하여필요한시책을마련하여야한다."
                "제17조의3(예비타당성조사실시에관한특례)기획재정부장관은예비타당성조사를면제할수있다."
                "제20조(벌칙)제5조를위반한자는1년이하의징역에처한다.")
        arts = {c["article"]: c["kind"] for c in candidates(text)}
        self.assertEqual(arts.get("제3조"), "선언·노력")
        self.assertEqual(arts.get("제17조의3"), "특례")
        self.assertNotIn("제20조", arts)

    def test_unjudged_candidates_are_reported(self):
        from backend.nabo_style.triage import check, unjudged
        cands = [dict(article="제9조", title="위원회", kind="의무 사업", text="")]
        t = triage(factor(clause_id="안 제5조"))
        self.assertEqual([c["article"] for c in unjudged(t, cands)], ["제9조"])
        self.assertTrue(any("제9조" in p for p in check(t, "국가는대상자에게수당을지급한다", cands)))



class PrecedentOnMissedCandidateTests(unittest.TestCase):
    def test_precedent_adds_a_candidate_the_model_skipped(self):
        from backend.nabo_style import precedents
        from backend.nabo_style.triage import follow_precedents
        saved = (precedents.exact, precedents.rate_for, precedents.series_bills, precedents.series)
        precedents.rate_for = lambda *a, **k: None
        precedents.series_bills, precedents.series = (lambda *a, **k: []), (lambda *a, **k: None)
        precedents.exact = lambda operative, title, *a, **k: (
            verdict(bill_no="2100009", bill_name="어느 법률 일부개정법률안", reply_date="2025-01-01", decision="추계",
                    clause="제9조", title="위원회", content="위원회를 둔다", reason="") if title == "위원회" else None)
        try:
            t = triage(factor())
            t["candidates"] = [dict(article="제9조", title="위원회", kind="의무 사업", text="위원회를둔다")]
            follow_precedents(t, "", "2026-01-01", "2200001", "어느 법률 일부개정법률안")
        finally:
            precedents.exact, precedents.rate_for, precedents.series_bills, precedents.series = saved
        added = [f for f in t["factors"] if f.get("added_by_precedent")]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]["decision"], "추계")
        self.assertEqual(added[0]["ai_judgement"], "판단 안 함")



class RevenueFactorTests(unittest.TestCase):
    def test_fines_are_listed_only_next_to_spending_factors(self):
        fine = factor(clause_id="안 제229조", title="과태료", effect="수입증가", decision="3호",
                      reason_type="재량규정·수요불확실", reason="부과 건수를 예측할 수 없음")
        with_spending = decide(triage(factor(decision="3호", reason_type="재량규정·수요불확실",
                                             reason="모니터링 규모를 정할 수 없음"), fine))
        self.assertEqual(with_spending["kind"], "미첨부사유서")
        self.assertIn("안 제229조", [r["clause_id"] for r in with_spending["factors"]])
        self.assertEqual(decide(triage(fine))["kind"], "재정수반없음")

    def test_fine_marked_estimate_does_not_make_an_estimate_reply(self):
        fine = factor(clause_id="안 제147조", title="과태료", effect="수입증가", decision="추계",
                      reason_type="해당없음", reason="과태료 부과로 수입이 늘 수 있음")
        d = decide(triage(factor(decision="3호", reason_type="재량규정·수요불확실", reason="지원 규모를 추정하기 곤란함"), fine))
        self.assertEqual(d["kind"], "미첨부사유서")



class PenaltyRevenueTests(unittest.TestCase):
    def test_confiscation_is_not_listed_as_revenue(self):
        spend = factor(decision="3호", reason_type="하위법령위임", reason="지급 기준이 대통령령에 위임됨")
        confiscation = factor(clause_id="안 제42조의2", title="몰수ㆍ추징", content="범죄수익 몰수·추징",
                              effect="수입증가", decision="3호", reason_type="재량규정·수요불확실", reason="건수 예측 불가")
        d = decide(triage(spend, confiscation))
        self.assertNotIn("안 제42조의2", [r["clause_id"] for r in d["factors"]])


class AnalogCostTest(unittest.TestCase):
    def test_only_analogs_published_by_cutoff(self):
        from backend.nabo_style.ledger import analogs
        rows = analogs("system_feature", "2025-06-01")
        self.assertTrue(rows)
        self.assertTrue(all(r["published_at"] <= "2025-06-01" for r in rows))
        # 2213395's own 43백만원 analog was published 2025-11-12, after this cutoff
        self.assertNotIn("2213395", [r["source_bill"] for r in rows])

    def test_own_bill_excluded(self):
        from backend.nabo_style.ledger import analogs
        rows = analogs("system_feature", "2026-12-31", exclude_bill="2213395")
        self.assertNotIn("2213395", [r["source_bill"] for r in rows])


class SplitRuleTest(unittest.TestCase):
    def test_state_duty_to_pay_means_full_national_share(self):
        from backend.nabo_style.ai_pipeline import _ratio_in
        duty = "국가는 제1항에 따라 지방자치단체로부터 요청받은 비용을 2024년 9월 14일까지 해당 지방자치단체에 지원하여야 한다"
        self.assertTrue(_ratio_in(duty, 1))

    def test_partial_or_discretionary_support_is_not_full(self):
        from backend.nabo_style.ai_pipeline import _ratio_in
        self.assertFalse(_ratio_in("국가는 예산의 범위에서 그 비용의 일부를 지원할 수 있다", 1))
        self.assertFalse(_ratio_in("국가는 그 비용의 100분의 80을 부담한다", 1))
        self.assertTrue(_ratio_in("국가는 그 비용의 100분의 80을 부담한다", 0.8))


class CandidateTest(unittest.TestCase):
    def test_synonym_rows_reach_the_model(self):
        # "수용인원" never matches the yearbook row "수용자 수"; the catalogue must still offer it
        from backend.nabo_style.ai_pipeline import people_candidates
        ids = [r["id"] for r in people_candidates(["교정시설 수용인원", "미결수형자 수용인원"], "2024-06-18", "2200563")]
        self.assertIn("correctional_population:2023", ids)
        self.assertNotIn("correctional_population:2022", ids)  # one row per indicator, newest usable


class SummedGroupTest(unittest.TestCase):
    G = dict(name="수용자 제외", sign=-1, why="제5조① 단서")

    def parts(self, extra, why):
        from backend.nabo_style.ai_pipeline import _extra_parts
        checks = []
        allowed = {"correctional_population:2023", "forensic_hospital_population:2023", "correctional_daily_average:2021"}
        p = dict(extra_ledger_ids=extra, overlap_why=why)
        return _extra_parts(self.G, p, "correctional_population:2023", allowed, dict(bill_no="2200563"),
                            "2024-06-18", [2024], checks), checks

    def test_disjoint_rows_are_added(self):
        parts, _ = self.parts(["forensic_hospital_population:2023"], "동시에 두 시설에 수용될 수 없음")
        self.assertEqual([x["recipients"]["ledger_id"] for x in parts], ["forensic_hospital_population:2023"])
        self.assertEqual(parts[0]["recipients"]["sign"], -1)

    def test_no_overlap_reason_means_no_sum(self):
        parts, checks = self.parts(["forensic_hospital_population:2023"], "")
        self.assertEqual(parts, [])
        self.assertFalse(checks[0]["ok"])

    def test_rows_outside_candidates_are_refused(self):
        parts, _ = self.parts(["correctional_population:2022"], "x")
        self.assertEqual(parts, [])


if __name__ == "__main__":
    unittest.main()


class CommitteeCalcTest(unittest.TestCase):
    """Committee slots: bill values must be quoted from the bill; weak assumptions carry a range into the result."""

    def _ans(self, quote="위원장 1명을 포함한 30명 이내의 위원으로 구성"):
        slot = lambda v, k="기본값", lo=None, hi=None, q="": dict(value=v, min=v if lo is None else lo,  # noqa: E731
                                                                   max=v if hi is None else hi, kind=k, source="x", quote=q, why="")
        return dict(factors=[dict(clause_id="안 제8조", years=[2026, 2027, 2028, 2029, 2030], years_why="",
                                  bodies=[dict(name="본위원회", members=slot(15, "기본값", 9, 20), meetings=slot(4),
                                               unit_won=slot(250000, "지침"), unpaid=[]),
                                          dict(name="정원", members=slot(30, "본문", q=quote), meetings=slot(0, lo=0),
                                               unit_won=slot(250000, "지침"), unpaid=[])],
                                  premises=["…"])])

    def test_compute_ranges(self):
        from backend.nabo_style import committee_calc
        f = [dict(clause_id="안 제8조", title="위원회", content="", quote="q")]
        r = committee_calc.compute(self._ans(), f, "1", "2024-11-14", "t")
        self.assertEqual(r["scenarios"]["기본"]["total_won"], 15 * 4 * 250000 * 5)
        self.assertEqual(r["scenarios"]["하한"]["total_won"], 9 * 4 * 250000 * 5)
        self.assertEqual(r["scenarios"]["상한"]["total_won"], 20 * 4 * 250000 * 5)

    def test_bill_quote_checked(self):
        from backend.nabo_style import committee_calc
        f = [dict(clause_id="안 제8조", title="위원회", content="", quote="q")]
        op = "②지원위원회는위원장1명을포함한30명이내의위원으로구성하며"
        self.assertEqual([p for p in committee_calc.check(self._ans(), f, op) if "본문 인용" in p], [])
        bad = committee_calc.check(self._ans(quote="위원장 1명을 포함한 40명 이내의 위원으로 구성"), f, op)
        self.assertTrue(any("본문 인용이 원문에 없음" in p for p in bad))


class OpenSeatTest(unittest.TestCase):
    """'대통령령으로 정하는 관계 중앙행정기관의 장 + 위촉': paid = cap − 위원장 − assumed ministers, never 3호."""

    OP = ("제7조(위원회) ①국무총리 소속으로 위원회를 둔다. ②위원회는 위원장 1명을 포함한 25명 이내의 위원으로 구성하되, "
          "위원장은 국무총리가 되며, 위원은 다음 각 호의 사람이 된다. 1. 대통령령으로 정하는 관계 중앙행정기관의 장 "
          "2. 전문지식과 경험이 풍부한 사람 중에서 위원장이 위촉하는 사람 제8조(지원단) ①지원단을 둔다.")

    def _ans(self, members, unpaid):
        slot = lambda v: dict(value=v, min=v, max=v, kind="기본값", source="x", quote="", why="")  # noqa: E731
        return dict(factors=[dict(clause_id="안 제7조", years=[2027, 2028, 2029, 2030, 2031], years_why="", premises=[],
                                  bodies=[dict(name="본위원회", members=slot(members), meetings=slot(4),
                                               unit_won=slot(250000), unpaid=[dict(who=w, why="") for w in unpaid])])])

    def test_cap_found_only_for_open_seats(self):
        from backend.nabo_style import committee_calc as c
        self.assertEqual(c.open_seat_cap(c.clause_text(self.OP, "안 제7조")), 25)
        self.assertIsNone(c.open_seat_cap(c.clause_text(self.OP.replace("구성하되", "구성하되 민간위원이 과반수 이상이 되도록 하고"), "안 제7조")))

    def test_members_must_equal_cap_minus_unpaid(self):
        from backend.nabo_style import committee_calc as c
        f = [dict(clause_id="안 제7조", title="위원회", content="", quote="q")]
        ok = self._ans(18, ["국무총리(위원장)", "산업부", "기후부", "기획예산처", "국토부", "행안부", "과기부"])
        self.assertFalse([p for p in c.check(ok, f, self.OP) if "관계 중앙행정기관" in p])
        self.assertTrue([p for p in c.check(self._ans(12, ["국무총리"]), f, self.OP) if "관계 중앙행정기관" in p])


class PrincipleAskTest(unittest.TestCase):
    """General principles asked once: borrow before 3호, holiday cost, mandatory payment."""

    def _f(self, **kw):
        f = dict(clause_id="안 제12조의3", effect="지출증가", decision="3호", reason_type="하위법령위임",
                 quote="피해위로금을 지급할 수 있다", content="", before="")
        f.update(kw)
        return f

    def test_delegated_payment_asks_to_borrow(self):
        from backend.nabo_style.triage import reconsider
        self.assertTrue(any("빌릴 근거" in x for x in reconsider(dict(factors=[self._f()]))))
        self.assertEqual(reconsider(dict(factors=[self._f(quote="기본계획을 수립할 수 있다")])), [])

    def test_holiday_and_mandatory(self):
        from backend.nabo_style.triage import reconsider
        day = self._f(decision="재정영향없음", reason_type="해당없음", quote="10월 7일을 제대군인의 날로 한다")
        self.assertTrue(any("기념일" in x for x in reconsider(dict(factors=[day]))))
        must = self._f(decision="재정영향없음", reason_type="해당없음", quote="장애아동수당을 지급하여야 한다",
                       before="장애아동수당을 지급할 수 있다")
        self.assertTrue(any("미신청" in x for x in reconsider(dict(factors=[must]))))


class OwnBasisGrowthTest(unittest.TestCase):
    """A subtracted current amount follows the added amount: frozen when every added amount is fixed."""

    def test_frozen_when_added_fixed(self):
        from backend.nabo_style.ai_pipeline import _check_amount
        cur = dict(sign=-1, amount_kind="법령 금액", amount_clause_id="", amount_law="x 시행령", amount_article="제1조",
                   amount_min_won=550000, amount_max_won=550000, amount_indexed=True, amount_analog="",
                   amount_queries=[], first_year_months=0, times_per_year=12)
        new = dict(sign=1, amount_kind="원장 금액", amount_indexed=False)
        import backend.nabo_style.support_amounts as sa
        old = sa.check_law
        sa.check_law = lambda *a, **k: ""
        try:
            self.assertTrue(any("동결" in x for x in _check_amount(cur, {}, "2024-10-31", [new])))
            self.assertFalse(any("동결" in x for x in _check_amount(cur, {}, "2024-10-31", [dict(new, amount_indexed=True)])))
        finally:
            sa.check_law = old
