"""현금지원 근거: 같은 상황의 22대 사례를 종류 단위로 세고, 고른 선례의 인용이 후보 글에 없으면 버리고, 근거 강도를 붙인다."""
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from backend.nabo_style import cash_basis as cb, guidebook

SLOTS = dict(mandatory=["의무", "재량", "불명"], target=["법에 대상·요건이 정해짐", "대상 전부를 하위법령에 맡김", "불명"],
             amount=["법에 금액·산식이 있음", "금액을 하위법령에 맡김", "불명"], existing=["같은 지원이 이미 시행 중", "없음", "불명"],
             payer=["국가", "불명"], trigger=["요건만 맞으면 지급", "신청·심사 후 지급", "불명"])
LAW = dict(mandatory="의무", target="법에 대상·요건이 정해짐", amount="법에 금액·산식이 있음", existing="같은 지원이 이미 시행 중",
           existing_name="참전명예수당", payer="국가", trigger="요건만 맞으면 지급", start="")
DECREE = dict(LAW, target="대상 전부를 하위법령에 맡김", amount="금액을 하위법령에 맡김", existing="없음", existing_name="")


def case(no, bill, name, decision, sit=LAW, reply="2025-03-01", **kw):
    return dict(id=f"{no}#1", bill_no=no, bill_name=bill, reply="비용추계서", reply_date=reply, clause="안 제6조", name=name,
                change=kw.get("change", "대상 확대"), form="수당·지원금", situation=dict(sit), decision=decision,
                reason=kw.get("reason", "부처 제출 수급자 수에 월 지급액을 곱해 추계함"),
                quote=kw.get("quote", "참전유공자 인원에 연평균증감률을 적용하여 추정함"), formula=kw.get("formula", "인원 × 월액 × 12"),
                variables=kw.get("variables", [dict(var="대상자 수", value="12만명", how="추세 연장", source_type="부처 제출 자료",
                                                    source_name="국가보훈부 제출자료", base_year="2024", searched="찾아서 씀",
                                                    quote="국가보훈부 제출자료")]),
                period="2027~2031년", annual="100억원", total="500억원")


CASES = ([case(f"220000{i}", "참전유공자 예우 및 단체설립에 관한 법률 일부개정법률안", "참전명예수당 배우자 승계", "추계") for i in (1, 2, 3)]
         + [case("2200011", "국가유공자 등 예우 및 지원에 관한 법률 일부개정법률안", "무공영예수당 배우자 승계", "추계"),
            case("2200012", "5·18민주유공자예우에 관한 법률 일부개정법률안", "생활조정수당 지급 대상 확대", "3호",
                 reason="대상자 소득 자료가 없어 추계 곤란", quote="소득인정액 자료 부재로 추가 편입되는 규모를 예측할 수 없어", formula="",
                 variables=[]),
            case("2200013", "독립유공자예우에 관한 법률 일부개정법률안", "생활지원금 대상 확대", "추계"),
            case("2200014", "고엽제후유의증 등 환자지원법 일부개정법률안", "고엽제 수당 유족 승계", "추계"),
            case("2200015", "특수임무유공자 예우법 일부개정법률안", "특수임무명예수당 신설", "추계"),
            case("2200021", "돌봄기본법안", "돌봄수당", "3호", sit=DECREE, reason="대상·금액을 대통령령에 위임", quote="지급 대상과 금액을 대통령령으로 정하도록 하고 있어",
                 formula="", variables=[])])
ITEM = dict(item_id="지원1", name="참전명예수당 배우자 승계", clause="안 제6조의2", quote="수당을 지급받던 사람이 사망한 경우 그 배우자에게 지급한다",
            summary="사망한 참전유공자의 배우자에게 수당을 승계", change="대상 확대", form="수당·지원금", situation=dict(LAW), why="")


class CashBasisTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        f = pathlib.Path(self.dir.name) / "c.json"
        f.write_text(json.dumps(dict(slots=SLOTS, change=["대상 확대", "신설"], form=["수당·지원금"], var=["대상자 수", "1인당 금액"],
                                     source_type=["부처 제출 자료", "법령·조문"], cases=CASES), ensure_ascii=False), encoding="utf-8")
        self.patches = [mock.patch.object(cb, "CASES", f), mock.patch.object(guidebook, "TIMELESS", True)]
        for p in self.patches:
            p.start()
        cb._book.cache_clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        cb._book.cache_clear()
        self.dir.cleanup()

    def test_same_bill_name_and_support_is_one_kind(self):
        # 같은 내용을 세 번 낸 의안은 한 종류 — 한 계열의 복사본이 다수를 만들지 못한다
        kinds = [c["kind"] for c in cb._book()["cases"]]
        self.assertEqual(len(set(kinds[:3])), 1)
        self.assertEqual(len(set(kinds)), 7)

    def test_own_bill_and_same_name_are_left_out(self):
        name = "참전유공자 예우 및 단체설립에 관한 법률 일부개정법률안(홍길동의원 등 10인)"
        with mock.patch.object(cb, "SAME_LAW", False):  # 블라인드 평가 설정: 같은 의안명 선례도 뺀다
            pool = cb.pool("2112345", "2021-01-01", name)
        self.assertNotIn("참전명예수당 배우자 승계", [c["name"] for c in pool])
        self.assertEqual(len(pool), 6)
        with mock.patch.object(cb, "SAME_LAW", True):  # 운영 설정: 같은 법 선례는 가장 강한 근거라 남긴다
            self.assertIn("참전명예수당 배우자 승계", [c["name"] for c in cb.pool("2112345", "2021-01-01", name)])

    def test_group_counts_kinds_and_widens_when_small(self):
        cases = cb.pool("x", "9999", "다른 법률안")
        g = cb.group(ITEM, cases)
        self.assertEqual((g["n_kinds"], g["n_cases"]), (6, 8))  # 세 번 낸 의안은 한 종류
        self.assertEqual(g["dist"], {"추계": 5, "3호": 1})
        self.assertEqual(g["slots"], ["target", "amount", "trigger", "existing", "mandatory"])
        g = cb.group(dict(ITEM, situation=dict(DECREE)), cases)  # 같은 상황이 1종뿐 → 칸을 끝까지 풀어도 1종
        self.assertEqual((g["slots"], g["n_kinds"]), (["target", "amount"], 1))

    def test_candidates_show_the_other_side_and_prompt_has_no_bill_numbers(self):
        read = dict(items=[ITEM], not_cash=[])
        prompt, by_cid, info = cb.build(read, "2112345", "2021-01-01", "새 법률안")
        shown = [by_cid[c]["case"] for c in info["지원1"]["cids"]]
        self.assertEqual(shown[0]["name"], "참전명예수당 배우자 승계")  # 같은 제도·같은 변경이 맨 앞
        self.assertIn("3호", {c["decision"] for c in shown})
        self.assertNotRegex(prompt, r"22\d{5}")
        self.assertIn("같은 내용 의안 3건", prompt)
        self.assertIn("추계 5종 · 3호 1종", prompt)

    def test_bad_quote_is_rejected_and_dropped_and_strength_follows_the_picks(self):
        read = dict(items=[ITEM], not_cash=[])
        _, by_cid, info = cb.build(read, "2112345", "2021-01-01", "새 법률안")
        cid = {v["case"]["bill_no"]: k for k, v in by_cid.items()}
        same = next(k for k, v in by_cid.items() if v["case"]["name"] == "참전명예수당 배우자 승계")  # 세 건 중 한 건만 후보
        same_no = by_cid[same]["case"]["bill_no"]
        row = dict(item_id="지원1", decision="추계", reason="같은 수당의 배우자 승계를 추계한 선례를 따름", split="", confirm=[],
                   formula="배우자 수 × 월액 × 12", why="",
                   variables=[dict(var="대상자 수", how="추세 연장", source_type="부처 제출 자료", source_name="국가보훈부 제출자료",
                                   from_cid=same)],
                   picks=[dict(cid=same, closeness=cb.CLOSE[0], same="같은 수당", diff="",
                               quote="참전유공자 인원에 연평균증감률을 적용하여 추정함"),
                          dict(cid=cid["2200012"], closeness=cb.CLOSE[2], same="", diff="", quote="지어낸 문장으로 곤란하다고 적음")])
        bad = cb.check_judge(dict(items=[row]), by_cid, info)
        self.assertTrue(any("글자 그대로 없음" in m for m in bad) and len(bad) == 1)
        out = cb.attach(read, dict(items=[row]), by_cid, info)[0]
        self.assertEqual([(p["bill_no"], p["agrees"]) for p in out["picks"]], [(same_no, True)])
        self.assertEqual(out["strength"], "강함")
        self.assertEqual(out["variables"][0]["source_case"]["bill_name"], "참전유공자 예우 및 단체설립에 관한 법률 일부개정법률안")
        row = dict(row, picks=[dict(row["picks"][0], closeness=cb.CLOSE[2])])
        self.assertEqual(cb.attach(read, dict(items=[row]), by_cid, info)[0]["strength"], "보통")  # 5/6 = 83%가 추계
        row = dict(row, decision="3호", formula="", variables=[])
        self.assertEqual(cb.attach(read, dict(items=[row]), by_cid, info)[0]["strength"], "갈림")

    def test_estimate_needs_a_formula_and_others_must_not_have_one(self):
        read = dict(items=[ITEM], not_cash=[])
        _, by_cid, info = cb.build(read, "2112345", "2021-01-01", "새 법률안")
        row = dict(item_id="지원1", decision="추계", reason="r", picks=[], split="", confirm=[], formula="", variables=[], why="")
        self.assertTrue(any("formula" in m for m in cb.check_judge(dict(items=[row]), by_cid, info)))
        self.assertTrue(any("항목에 대한 줄이 없음" in m for m in cb.check_judge(dict(items=[]), by_cid, info)))

    def test_read_quote_must_be_in_the_bill(self):
        op = "제6조의2(수당의 승계) 수당을 지급받던 사람이 사망한 경우 그 배우자에게 지급한다."
        self.assertEqual(cb.check_read(dict(items=[ITEM], not_cash=[]), op), [])
        self.assertTrue(cb.check_read(dict(items=[dict(ITEM, quote="배우자에게 수당을 승계하여 지급하도록 한다")], not_cash=[]), op))

    def test_run_reads_then_judges_and_drops_unquoted_items(self):
        op = "제6조의2 수당을 지급받던 사람이 사망한 경우 그 배우자에게 지급한다."
        calls = []

        def gpt(name, prompt, schema, **_k):
            calls.append(name)
            if name == "cash_read":
                return dict(items=[ITEM, dict(ITEM, item_id="지원2", quote="의안에 없는 문장을 지어내어 적어 둔 항목입니다")], not_cash=[]), {}
            return dict(items=[dict(item_id="지원1", decision="3호", reason="자료 없음", picks=[], split="", confirm=[], formula="",
                                    variables=[], why="")]), {}
        out = cb.run(gpt, op, op, "2112345", "2021-01-01", "새 법률안", lambda *a: None)
        self.assertEqual(calls, ["cash_read", "cash_read", "cash_browse", "cash_judge"])  # 닮은 선례 훑어보기가 판정 앞에 한 번
        self.assertEqual([r["item_id"] for r in out["items"]], ["지원1"])
        self.assertEqual(out["items"][0]["strength"], "갈림")

    def test_same_program_precedent_comes_first_even_when_situation_differs(self):
        # 상황 칸은 돌봄수당(하위법령 위임) 쪽과 같아도, 제도 이름이 같은 선례가 후보 맨 앞에 온다
        cases = cb._book()["cases"]
        for c in cases:
            c["program"], c["change_kind"], c["family"] = ("고엽제수당" if "고엽제" in c["name"] else "다른제도" + c["bill_no"]), "대상 확대(자격·범위)", "보훈 급여·수당"
        item = dict(ITEM, name="수당 승계", situation=dict(DECREE), program="고엽제수당", change_kind="대상 확대(자격·범위)", family="보훈 급여·수당")
        top = cb.candidates(item, cases)
        self.assertEqual(top[0]["name"], "고엽제 수당 유족 승계")
        stat = cb.program_stat(item, cases)
        self.assertEqual((stat["n_kinds"], stat["dist"], stat["same_change_n"]), (1, {"추계": 1}, 1))
        self.assertIn("인원 × 월액 × 12", cb._card_text(cb.program_card(item, cases)))
        self.assertEqual(cb.program_sim("생활조정수당", "보훈급여금생활조정수당"), 0.9)

    def test_design_block_carries_precedent_formula_and_reply_excerpt_without_bill_numbers(self):
        basis = dict(items=[
            dict(clause="안 제6조의2", name="참전명예수당 배우자 승계", program="참전명예수당", decision="추계", strength="강함", reason="같은 제도 선례가 추계",
                 confirm=["배우자 생존율 자료"], formula="승계 배우자 수 × 월액 × 12", variables=[dict(var="대상자 수", how="사망자 수 × 유배우율", source_type="공식 통계", source_name="생명표")],
                 picks=[dict(bill_no="2200001", name="참전명예수당 배우자 승계", agrees=True, decision="추계", reply_date="2025-03-01", closeness="같은 제도·같은 변경")]),
            dict(clause="안 제9조", name="돌봄수당", program="돌봄수당", decision="3호", strength="보통", reason="대상·금액을 대통령령에 위임", confirm=[], formula="", variables=[], picks=[])])
        with mock.patch.object(cb, "_reply", lambda no: "Ⅲ. 비용추계의 전제 ❑참전명예수당 배우자 승계 인원은 의안 2200001 과 같이 연 1.2만명으로 추정함"):
            text = cb.design_block(basis)
        self.assertIn("승계 배우자 수 × 월액 × 12", text)
        self.assertIn("연 1.2만명으로 추정함", text)
        self.assertIn("돌봄수당 (제도: 돌봄수당) → 선례에 따른 처리: 3호", text)
        self.assertNotRegex(text, r"22\d{5}")
        self.assertEqual(cb.design_block(dict(items=[])), "")


if __name__ == "__main__":
    unittest.main()
