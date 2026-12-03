import json
import pathlib
import tempfile
import unittest
from unittest import mock

from backend.nabo_style import analog_committees as ac

QUOTES = [
    {"analog": "임금체불정보심의위원회(11명 중 민간7)", "composition": "민간 7명으로 가정", "bill_no": "1000001",
     "reply_date": "2024-11-05", "quote": "민간위원 7명으로 구성", "level": "main"},
    {"analog": "소하천보조금심의위원회", "composition": "민간 10명으로 가정", "bill_no": "1000002",
     "reply_date": "2025-08-11", "quote": "민간위원 10명", "level": "main"},
]
TEXTS = {"1000001": "고용노동부 고용노동부 소관 위원회 행정안전부", "1000002": "행정안전부 행정안전부 소하천"}


class SameMinistryAnalogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        pathlib.Path(self.tmp.name, "analog_quotes.json").write_text(json.dumps(QUOTES, ensure_ascii=False), encoding="utf-8")
        self.patches = [mock.patch.object(ac, "DIR", pathlib.Path(self.tmp.name)),
                        mock.patch("backend.nabo_style.committee_calc._estimate_texts", return_value=TEXTS)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_same_ministry_quote_is_offered_even_when_names_differ(self):
        op = "고용노동부장관은 과징금 부과 여부를 심의하기 위하여 고용노동부에 과징금부과심의위원회를 둘 수 있다."
        got = ac._quotes(op, "2025-09-09")
        self.assertEqual([q["bill_no"] for q in got], ["1000001"])
        self.assertEqual(got[0]["same_ministry"], "고용노동부")
        self.assertIn("같은 부처(고용노동부)", ac.prompt_block(op, "2025-09-09"))

    def test_quotes_after_cutoff_stay_out(self):
        op = "고용노동부에 과징금부과심의위원회를 둔다."
        self.assertEqual(ac._quotes(op, "2024-11-01"), [])


if __name__ == "__main__":
    unittest.main()
