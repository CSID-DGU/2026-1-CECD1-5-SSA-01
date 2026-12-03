"""의안 PDF의 호환용 한자는 표준 한자로 바꾸고, 한글 가운뎃점 같은 다른 글자는 그대로 둔다."""
import unittest

from backend.nabo_style.ai_pipeline import std_hanja


class StdHanjaTest(unittest.TestCase):
    def test_compat_ideograph_becomes_standard(self):
        self.assertEqual(std_hanja("노선(路線)"), "노선(路線)")

    def test_other_characters_unchanged(self):
        s = "국가ㆍ지방자치단체 ① ２０２５ ㎡"
        self.assertEqual(std_hanja(s), s)


if __name__ == "__main__":
    unittest.main()
