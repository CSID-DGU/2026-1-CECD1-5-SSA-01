import unittest

import fitz

from backend.nabo_style import highlight as h


def _pdf(lines: list[str]) -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    for i, text in enumerate(lines):
        page.insert_text((72, 72 + 18 * i), text)
    return doc.tobytes()


class LocateTest(unittest.TestCase):
    def test_precedent_reply_and_page(self):
        src = "단가 · 부처 제출자료 「2201908 국민연금법 일부개정법률안 비용추계서 24C1996」 p.3 [표 2] · 인용: “44,281”"
        self.assertEqual(h.locate(src), dict(bill="2201908", kind="cost_estimate", page=3))

    def test_other_sources_have_no_document(self):
        self.assertIsNone(h.locate("통계청 「장래인구추계」 · 공개 2023-12-14"))


class RenderTest(unittest.TestCase):
    def test_numbers_are_marked_on_the_best_page(self):
        pdf = _pdf(["unit price 44,236 44,261", "average 44,281"])
        png, page, marks = h.render(pdf, "44,236 44,261 44,275 44,289 44,293 44,330 44,281")
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertEqual((page, marks), (1, 3))

    def test_phrase_wrapped_over_lines_is_found(self):
        pdf = _pdf(["The allowance is paid", "to children under 19."])
        _, _, marks = h.render(pdf, "allowance is paid to children")
        self.assertEqual(marks, 2)  # one mark per printed line


if __name__ == "__main__":
    unittest.main()
