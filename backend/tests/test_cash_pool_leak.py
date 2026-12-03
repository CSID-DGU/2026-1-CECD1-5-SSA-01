"""현금지원 판정의 선례 목록: 짝 의안과, 발의일 뒤 회답 중 이 의안 회답과 이유 원문이 같은 사례는 빠진다."""
import unittest
from unittest import mock

from backend.nabo_style import cash_basis as cb

REASON = "현 시점에서는 가나 수급자의 가족 중 다라에 가입한 사람의 수와 그들의 기준소득월액에 관한 정보가 부재하여 추계가 어려움"


def case(bill, date, quote, name="가나법 일부개정법률안"):
    return dict(bill_no=bill, bill_name=name, reply_date=date, quote=quote)


BOOK = dict(cases=[
    case("9000001", "2025-01-09", REASON),            # 이 의안 자신
    case("9000002", "2025-01-09", "짝 의안의 다른 문장"),  # 같은 날 한 회답으로 묶인 짝 의안
    case("9000003", "2025-06-19", REASON),            # 같은 내용을 나중에 낸 의안 — 이유가 정답 원문
    case("9000004", "2024-11-12", REASON),            # 발의일 전 회답 — 분석관이 볼 수 있던 선례
    case("9000005", "2025-06-19", "다른 제도를 다룬 전혀 다른 이유 문장이라 이 의안 회답에는 없는 글입니다 그래서 남아야 합니다"),
])


class CashPoolLeakTest(unittest.TestCase):
    def setUp(self):
        self.patches = [mock.patch.object(cb, "_book", return_value=BOOK),
                        mock.patch.object(cb, "_reply", return_value="Ⅲ. 추계 전제 ❑" + REASON + " ❑따라서 제외"),
                        mock.patch.object(cb.guidebook, "companions", return_value={"9000002"}),
                        mock.patch.object(cb.guidebook, "TIMELESS", True)]  # 판정 근거에 날짜 제한을 끈 실험 설정
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_future_same_answer_and_companion_are_dropped(self):
        got = [c["bill_no"] for c in cb.pool("9000001", "2024-12-27", "가나법 일부개정법률안")]
        self.assertEqual(got, ["9000004", "9000005"])

    def test_new_bill_without_reply_keeps_everything_but_itself(self):
        with mock.patch.object(cb, "_reply", return_value=""), \
                mock.patch.object(cb.guidebook, "companions", return_value=set()):
            got = [c["bill_no"] for c in cb.pool("9000001", "2024-12-27", "가나법 일부개정법률안")]
        self.assertEqual(got, ["9000002", "9000003", "9000004", "9000005"])


if __name__ == "__main__":
    unittest.main()
