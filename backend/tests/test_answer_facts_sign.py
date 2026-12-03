from backend.nabo_style.research import answer_facts


def test_decrease_marked_with_triangle_is_read_as_negative():
    """NABO 전망은 감소를 '△23.6%'로 찍는다 — 값 -23.6이 인용문에 있는 값으로 통과해야 한다."""
    fact = dict(kind="NABO 추정", origin="국회예산정책처", value={"2023": -23.6, "2024": 5.2},
                quote="(’23) △23.6%, (’24) 5.2%")
    assert answer_facts.check(fact, "전망(%) : (’23) △23.6%, (’24) 5.2%, (’25) 10.5%") == ""


def test_unsigned_value_still_needs_its_number():
    fact = dict(kind="NABO 추정", origin="국회예산정책처", value={"2023": -9.9}, quote="(’23) △23.6%, (’24) 5.2%")
    assert answer_facts.check(fact, "(’23) △23.6%, (’24) 5.2%") == "값이 인용문에 없음"
