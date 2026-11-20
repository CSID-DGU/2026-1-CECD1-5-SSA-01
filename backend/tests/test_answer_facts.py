import unittest

from backend.nabo_style.research.answer_facts import check

TEXT = "진화위운영(1031-300)에 2023년 70억 2,900만원이 편성됨\n위원회 운영\n160\n137\n90"


def fact(**kw):
    base = dict(kind="예산·결산", origin="고용노동부", quote="위원회 운영 160 137 90",
                value={"2020": 160, "2021": 137, "2022": 90})
    return dict(base, **kw)


class CheckTest(unittest.TestCase):
    def test_table_row_quote_passes(self):
        self.assertEqual(check(fact(), TEXT), "")

    def test_compound_korean_amount(self):
        self.assertEqual(check(fact(quote="2023년 70억 2,900만원이 편성됨", value=7029000000), TEXT), "")

    def test_quote_not_in_text(self):
        self.assertEqual(check(fact(quote="위원회 운영 160 137 91"), TEXT), "인용문이 원문에 없음")

    def test_value_not_in_quote(self):
        self.assertEqual(check(fact(value={"2020": 161}), TEXT), "값이 인용문에 없음")

    def test_origin_required(self):
        self.assertEqual(check(fact(origin=""), TEXT), "원출처 없음")


if __name__ == "__main__":
    unittest.main()
