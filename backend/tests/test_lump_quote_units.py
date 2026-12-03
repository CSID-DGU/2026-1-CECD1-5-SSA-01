from backend.nabo_style import lump


def test_compound_jo_eok_amount_is_read():
    """세법 추계서 결과 문장의 '1 조 1,291억원'(띄어쓰기 포함)을 원 단위로 읽는다."""
    assert lump._number_in("재정수입은 2025년 1 조 1,291억원 등", 1_129_100_000_000)
    assert lump._number_in("5년간 총 10.6조원", 10_600_000_000_000)


def test_compound_eok_man_amount_is_read():
    assert lump._number_in("연간 3억 2,000만원 소요", 320_000_000)


def test_wrong_amount_still_rejected():
    assert not lump._number_in("2025년 1조 1,291억원 등", 2_000_000_000_000)


def test_cheon_units_inside_man_group():
    """법 조문 상수 '1천 575만원'·'2천만원'·'3억 5천만원'(2217209: 개정 근로소득공제 정액분이 탈락)."""
    assert lump._number_in("1천 575만원 + (총급여액 - 1억원) × 2%", 15_750_000)
    assert lump._number_in("공제한도 2천만원", 20_000_000)
    assert lump._number_in("연 3억 5천만원", 350_000_000)
    assert lump.korean_amounts("1조1,291억") == [1_129_100_000_000]


def test_salvage_drops_both_sides_of_a_difference():
    item = lambda name, side: dict(factor="안 제1조", name=name, side=side)
    ans = dict(items=[item("가 구간", "증가분"), item("나 개정안", "개정안"), item("나 현행", "현행")])
    import backend.nabo_style.lump as L
    orig = L.check
    L.check = lambda *a, **k: []  # 남은 설계는 통과한다고 두고 빼는 범위만 본다
    try:
        out, dropped = L.salvage(ans, ["안 제1조 나 개정안: 인용문에 금액이 보이지 않음"], [], "2026-01-01")
    finally:
        L.check = orig
    assert [it["name"] for it in out["items"]] == ["가 구간"]
    assert set(dropped) == {"안 제1조 나 개정안", "안 제1조 나 현행"}
