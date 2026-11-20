import unittest

from backend.nabo_style.research.court_stats import adds_up, parse_table

TABLE = "\n".join(["[표 3] 가정보호사건 처리 현황: 2021~2023", "자료: 대법원 사법연감", "2021", "2022", "2023", "합계",
                   "보호", "처분", "1호 접근행위제한", "31 ", "71 ", "39 ", "141 ", "4호 사회봉사", "2,208 ", "2,751 ", "2,628 ",
                   "7,587 ", "불처분", "-", "1 ", "　", "1 ", "합계(A)", "2,239 ", "2,823 ", "2,667 ", "7,729 ", "다음 문단"])


class CourtStatsTests(unittest.TestCase):
    def test_flattened_table_rows_by_year(self):
        years, rows, _ = parse_table(TABLE, 0)
        self.assertEqual(years, [2021, 2022, 2023])
        self.assertEqual(rows[0], ("보호 처분 1호 접근행위제한", [31, 71, 39]))
        self.assertEqual(rows[2], ("불처분", [0, 1, None]))
        self.assertTrue(adds_up(years, rows))

    def test_mixed_up_table_is_refused(self):
        years, rows, _ = parse_table(TABLE.replace("2,628 ", "9,999 "), 0)
        self.assertFalse(adds_up(years, rows))


if __name__ == "__main__":
    unittest.main()
