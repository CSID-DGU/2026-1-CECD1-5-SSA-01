import re

import pytest

from backend.nabo_style import ledger


def test_erce_rows_carry_source_bill_so_own_values_are_filtered():
    """ERCE 행도 출처 의안을 source_bill에 둬야 '이 의안 자신의 추계서 값'이 후보에서 빠진다."""
    rows = [r for r in ledger.erce_rows() if not r["id"].startswith("erce:salary:")]
    if not rows:
        pytest.skip("ERCE DB 없음")
    for r in rows:
        m = re.search(r"출처 의안 (\d{7})", r.get("locator", ""))
        if m:
            assert r.get("source_bill") == m.group(1), r["id"]
