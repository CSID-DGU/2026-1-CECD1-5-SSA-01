import unittest

from backend.nabo_style import regions


@unittest.skipUnless(regions.DATA.exists(), "시군구 인구표 없음")
class RegionPopulationTest(unittest.TestCase):
    def test_border_area_sum_public_before_cutoff(self):
        labels = ["인천 강화군", "인천 옹진군", "경기 김포시", "경기 파주시", "경기 연천군", "경기 고양시", "경기 양주시",
                  "경기 동두천시", "경기 포천시", "강원 철원군", "강원 화천군", "강원 양구군", "강원 인제군", "강원 고성군", "강원 춘천시"]
        self.assertEqual(regions.population(labels, "2024-12-31")["value"], 3143388)  # 2024.11월말
        self.assertEqual(regions.population(labels, "2024-11-12")["month"], "202410")  # 11월 값은 12월 2일 공표

    def test_ambiguous_and_moved(self):
        self.assertTrue(regions.population(["고성군"], "2024-01-31")["problems"])
        self.assertEqual(regions.population(["군위군"], "2024-01-31")["problems"], [])  # 경북 → 대구 이관 코드 이어 붙임
