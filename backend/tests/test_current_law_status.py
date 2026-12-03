"""현행법 조회 실패를 '현행법 없음'과 가른다: 실패면 AI 지시와 분석관 화면에 그 사실이 드러난다."""
import unittest
from unittest import mock

from backend.nabo_style import current_law as cl


class CurrentLawStatusTest(unittest.TestCase):
    def test_enactment_has_no_current_law(self):
        self.assertEqual(cl.lookup("가나 지원에 관한 특별법안", "2025-01-01"), (None, "none"))
        self.assertEqual(cl.warning("가나 지원에 관한 특별법안", "none"), "")

    def test_refused_lookup_is_failed_not_none(self):
        with mock.patch.object(cl, "version_at", side_effect=cl.LawServiceRefused("거부")):
            law, status = cl.lookup("가나법 전부개정법률안", "2026-07-21")
        self.assertIsNone(law)
        self.assertEqual(status, "failed")
        self.assertIn("현행법 조회 실패", cl.warning("가나법 전부개정법률안", status))
        self.assertIn("전부개정안", cl.warning("가나법 전부개정법률안", status))
        self.assertIn("현행법 확인 필요", cl.prompt_block(None, [], status))

    def test_ok_lookup_has_no_warning(self):
        law = dict(law="가나법", effective="20250101", mst="1", articles=[])
        with mock.patch.object(cl, "_fetch", return_value=law):
            self.assertEqual(cl.lookup("가나법 일부개정법률안", "2026-07-21"), (law, "ok"))
        self.assertEqual(cl.warning("가나법 일부개정법률안", "ok"), "")


if __name__ == "__main__":
    unittest.main()
