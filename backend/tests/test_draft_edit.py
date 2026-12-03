import json
import shutil
from pathlib import Path

import pytest

from backend.nabo_style import ai_pipeline as ap
from backend.nabo_style import draft_edit, hwpx, web

RUN = "2208300_20261119-184044"
SRC = web.RUNS / f"{RUN}.json"


@pytest.fixture
def run(tmp_path, monkeypatch):
    if not SRC.exists():
        pytest.skip("로컬 실행 결과(ai_runs)가 없음")
    shutil.copy(SRC, tmp_path / SRC.name)
    monkeypatch.setattr(web, "RUNS", tmp_path)
    return tmp_path


def _stub(monkeypatch, ops, seen=None):
    def fake(name, instruction, schema, **_k):
        if seen is not None:
            seen.append(instruction)
        return dict(reply="고침", ops=ops), dict(model="stub")
    monkeypatch.setattr(ap, "gpt", fake)


def test_blocks_round_trip(run):
    blocks, *_ = draft_edit.current(RUN)
    again = [list(b) for b in hwpx.html_blocks(draft_edit.blocks_html(blocks, "x"))]
    assert again == blocks


def test_value_edit_recomputes_and_text_edit_keeps_anchor(run, monkeypatch):
    blocks, *_ = draft_edit.current(RUN)
    q = next(i for i, b in enumerate(blocks) if b[0] == "q")
    seen = []
    _stub(monkeypatch, [
        dict(op="set_input", target="총액|0|곱|0", text="경찰청 자료(2024년 말 미설치 구역)", value=5846, kind="d"),
        dict(op="insert_after", target=f"p{q}", text="◦ 보호구역마다 장비 1대를 둔다고 가정함(설치비 9,999만원)", value=0, kind="d"),
        dict(op="replace", target="t1", text="표 고치기", value=0, kind="d"),
    ], seen)
    res = draft_edit.edit(RUN, "미설치 구역을 5,846곳으로 하고 1대 설치 가정을 문장으로 덧붙여")
    assert "총액|0|곱|0" in seen[0] and "[분석관 지시]" in seen[0]
    assert res["changed"] and any(a.startswith("값 변경") for a in res["applied"])
    assert any("t1" in w for w in res["warnings"])          # 표는 문장 편집 불가
    assert any("9999" in w for w in res["warnings"])        # 계산·지시에 없는 숫자 경고
    saved = json.loads((run / SRC.name).read_text())
    assert saved["overrides"]["총액|0|곱|0"]["value"] == 5846
    assert saved["result"]["scenarios"]["기본"]["total_won"] > 0  # 다시 계산됨
    page = draft_edit.page(RUN)
    assert "1대를 둔다고 가정함" in page and "반영본" not in page and "자동 생성" not in page  # 안내 문구는 문서에 안 넣음
    assert "1대를 둔다고 가정함" not in draft_edit.page(RUN, original=True)
    assert "1대를 둔다고 가정함".encode() in __import__("zipfile").ZipFile(
        __import__("io").BytesIO(hwpx.from_html(page))).read("Contents/section0.xml")

    undone = draft_edit.undo(RUN)
    assert undone["undone"] == 1
    saved = json.loads((run / SRC.name).read_text())
    assert saved["overrides"] == {} and saved["draft_ops"] == []
    assert saved["result"]["scenarios"]["기본"]["total_won"] == 0


def test_unusable_instruction_changes_nothing(run, monkeypatch):
    _stub(monkeypatch, [])
    res = draft_edit.edit(RUN, "보호구역 수를 알아서 채워줘")
    assert res["changed"] is False
    assert "draft_edits" not in json.loads((run / SRC.name).read_text())
