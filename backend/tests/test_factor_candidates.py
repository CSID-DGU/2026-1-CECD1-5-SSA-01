"""문구만 고치는 급여 조문 개정도 재정수반요인 후보가 된다(조제목은 신·구조문대비표에서)."""
import unittest

from backend.nabo_style import factor_candidates

# 국민연금법 개정안 꼴: 개정 문장에는 조제목이 없고 공공 주체도 안 나옴, 대비표에만 조제목
OPERATIVE = ("법률제호국민연금법일부개정법률안국민연금법일부를다음과같이개정한다."
             "제63조의2각호외의부분전단중“노령연금액(부양가족연금액은제외한다.이하이조에서같다)에서다음각호의구분에따른금액을뺀금액”을"
             "“노령연금액에서다음각호의구분에따른금액을뺀금액(부양가족연금액은제외한다.이하이조에서같다)”으로하고,같은조제1호를삭제한다."
             "부칙이법은공포한날부터시행한다.신ㆍ구조문대비표현행개정안"
             "제63조의2(소득활동에따른노령연금액)제61조에따른노령연금수급권자가대통령령으로정하는소득이있는업무에종사하면"
             "노령연금액에서다음각호의구분에따른금액을뺀금액을지급한다.")


class BenefitAmendmentTest(unittest.TestCase):
    def test_wording_change_of_benefit_article_is_a_candidate(self):
        cands = factor_candidates.candidates(OPERATIVE)
        self.assertEqual([(c["article"], c["title"]) for c in cands], [("제63조의2", "소득활동에따른노령연금액")])


if __name__ == "__main__":
    unittest.main()
