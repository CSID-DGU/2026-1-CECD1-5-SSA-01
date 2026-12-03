"""원장 값이 연도별로 중첩돼 있어도(요율 % 표) 곱하는 칸 값과 대조된다."""
import unittest

from backend.nabo_style import lump

ROW = {"id": "answer:9000001:1", "name": "기관부담금 요율 전망", "unit": "%",
       "value": {"기관부담금 요율(%)": {"2027": 11.7, "2031": 13.1}, "명목임금상승률(%)": {"2026": 3.9}}}


class NestedRowTest(unittest.TestCase):
    def test_nested_numbers_are_flattened(self):
        self.assertEqual(sorted(lump._row_numbers(ROW)), [3.9, 11.7, 13.1])

    def test_percent_cell_matches_nested_rate(self):
        self.assertTrue(lump._in_row_mult(ROW, 0.117))
        self.assertTrue(lump._in_row_mult(dict(ROW, unit="", name="전망"), 0.131))  # 키의 (%)로도 비율 행으로 본다
        self.assertFalse(lump._in_row_mult(ROW, 0.5))


if __name__ == "__main__":
    unittest.main()
