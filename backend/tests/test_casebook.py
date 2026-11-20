import unittest

from backend.nabo_style.research.casebook import _factors, _ground_rows, from_statement

HEAD = "1.근거규정연번조･항(조제목)미첨부등근거규정"
G1 = "◦제1호:예상되는비용이연평균10억원미만이거나한시적인경비로서총30억원미만인경우"
G3 = "◦제3호:의안의내용이선언적·권고적인형식으로규정되는등기술적으로추계가어려운경우"


class GroundTableTests(unittest.TestCase):
    def test_merged_cell_and_own_notes(self):
        # 2207951: the 1호 cell spans rows 1-3; rows 4 and 6 carry their own notes
        flat = (HEAD + "1안제6조(위원회)" + G1 + "2안제7조(위원회구성)3안제9조(추진단의설치)"
                "4안제10조(정보망)◦현재정보망(사업비50억원)이구축되어있음5안제12조(지구지정)" + G3
                + "6안제15조(민관협의회)◦추가재정소요는통상기본경비내에서집행할수있을것으로판단됨2.상세사유")
        self.assertEqual(_ground_rows(flat), {
            ("6조", "위원회"): "1호", ("7조", "위원회구성"): "1호", ("9조", "추진단의설치"): "1호",
            ("10조", "정보망"): "재정영향없음", ("12조", "지구지정"): "3호", ("15조", "민관협의회"): "재정영향없음"})

    def test_table_resumes_without_header(self):
        # 2215622: rows 3- reappear after the detail section with no header, one title missing its ')'
        flat = (HEAD + "1안제6조(심의위원회)" + G1 + "2안제7조(실태조사)2.상세사유❑…소액으로추정됨"
                "3안제8조(지원금지급)" + G3 + "4안제11조(사업계획)" + G1 + "5안제12조(학습권지원" + G3
                + "6안제13조(주민지원사업)Ⅲ.부대의견")
        self.assertEqual(_ground_rows(flat), {
            ("6조", "심의위원회"): "1호", ("7조", "실태조사"): "1호", ("8조", "지원금지급"): "3호",
            ("11조", "사업계획"): "1호", ("12조", "학습권지원"): "3호", ("13조", "주민지원사업"): "3호"})

    def test_merged_row_with_two_clauses_and_mark_column(self):
        # 2212067: '추계여부' column, row '1․2' naming two clauses before its 미대상 cell
        flat = ("연번조·항(조제목)추계여부미첨부근거규정1․2안제24조(해고의제한)안제106조의2(선출)신설—∙미대상-추가재정소요가"
                "발생하지않음3안제106조의5(지원)신설×∙미첨부-제3호:의안의내용이선언적…2.상세사유")
        self.assertEqual(_ground_rows(flat), {
            ("24조", "해고의제한"): "재정영향없음", ("106조의2", "선출"): "재정영향없음", ("106조의5", "지원"): "3호"})


class StatementLayoutTests(unittest.TestCase):
    def test_change_word_between_clause_and_title(self):
        # 2200047: '안제20조의2신설(…)' in the 근거 table; rows 1's 미대상 note covers two clauses
        flat = (HEAD.replace("미첨부등", "미첨부") + "1안제4조(수도권정비계획의수립)안제21조(수도권정비위원회의설치등)"
                "∙미대상:기존정비계획수립및수도권정비위원회예산내에서처리가능2안제20조의2신설(정비발전지구의지정등)" + G3
                + "2.상세사유")
        self.assertEqual(_ground_rows(flat), {
            ("4조", "수도권정비계획의수립"): "재정영향없음", ("21조", "수도권정비위원회의설치등"): "재정영향없음",
            ("20조의2", "정비발전지구의지정등"): "3호"})

    def test_factor_table_without_mandatory_label(self):
        # 2200015: the 요인표 is printed after the detail section and its 비고 is '-', not 의무·재량
        flat = ("【비용추계서미첨부사유서】Ⅰ.재정수반요인Ⅱ.미첨부근거규정및상세사유" + HEAD.replace("미첨부등", "미첨부")
                + "1안제121조의36(폐광지역여행객면세점에대한간접세등의특례)" + G3 + "2.상세사유❑세수효과를합리적으로추계하기어려움"
                "연번조･항(조제목)주요내용비고1안제121조의36(폐광지역여행객면세점에대한간접세등의특례)신설◦면세점판매물품의"
                "부가가치세등을면제-Ⅲ.부대의견❑없음")
        self.assertEqual(list(_factors(flat)), [("121조의36", "폐광지역여행객면세점에대한간접세등의특례")])
        rows = from_statement(dict(reply_text=flat))
        self.assertEqual([(r["clause"], r["decision"], r["mandatory"]) for r in rows], [("121조의36", "3호", None)])
        self.assertTrue(rows[0]["content"].startswith("◦면세점"))


if __name__ == "__main__":
    unittest.main()
