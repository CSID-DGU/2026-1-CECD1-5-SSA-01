"""Guide rules reach the AI without the bill numbers they were learned from."""
from backend.nabo_style import committee_calc, guides


def test_committee_slot_guide_has_no_bill_numbers():
    assert not guides.BILL_NO.findall(committee_calc._slot_guide())


def test_prompt_block_has_no_bill_numbers():
    op = "제5조(위원회) ① 위원회는 위원장 1명을 포함한 15명 이내의 위원으로 구성한다. 위원은 책무를 진다. 수급권자에게 지급대상"
    assert not guides.BILL_NO.findall(guides.prompt_block(op, [{"title": "책무"}], "보건복지위원회", "2299999"))


def test_strip_keeps_amounts_and_cleans_lists():
    assert guides.strip_bills("단가 2,100,000원 (2207460, 2211774) 예: 2200233 “인용”") == "단가 2,100,000원 “인용”"
