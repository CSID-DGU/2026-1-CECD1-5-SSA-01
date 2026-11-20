"""이유 목차(실험): 발의일 전 사례만, 이 의안 자신의 사유가 섞인 규칙은 빼고, 의안번호 없이 AI에게 간다."""
import json

from backend.nabo_style import guides, why_index

INDEX = {"chapters": [{"chapter": "공공부담분", "chapter_title": "민간·공공 공통 기준 중 공공 부담분만 재정소요", "sections": [
    {"id": "공공부담분.시설기준", "title": "공통 시설기준의 공공 설치분", "when": "민간·공공 모두가 지켜야 할 시설 기준을 새로 둘 때",
     "rules": [
         {"if": "공공이 직접 짓는 분의 수·규모 통계가 없음", "then": "3호", "note": "",
          "cases": [{"bill_no": "2210001", "clause": "20조", "reply": "2025-01-10"},
                    {"bill_no": "2210002", "clause": "5조", "reply": "2025-03-02"}]},
         {"if": "설치 기준을 대통령령에 위임", "then": "3호", "note": "",
          "cases": [{"bill_no": "2210003", "clause": "7조", "reply": "2025-06-01"}]}]}]},
    {"chapter": "명문화", "chapter_title": "이미 시행 중인 사업의 명문화", "sections": [
        {"id": "명문화.예산사업", "title": "예산사업 명문화", "when": "현재 예산으로 하는 사업을 법에 적을 때",
         "rules": [{"if": "같은 사업이 이미 예산에 반영됨(2210009 참고)", "then": "재정영향없음", "note": "",
                    "cases": [{"bill_no": "2210009", "clause": "3조", "reply": "2025-02-01"}]}]}]}]}


def _use(tmp_path, monkeypatch):
    p = tmp_path / "why_index.json"
    p.write_text(json.dumps(INDEX, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(why_index, "INDEX", p)


def test_sections_gate_by_cutoff_and_hide_own_bill(tmp_path, monkeypatch):
    _use(tmp_path, monkeypatch)
    by = {s["id"]: s for s in why_index.sections("2025-04-01")}
    assert by["이유.공공부담분.시설기준"]["body"] == ["  · 공공이 직접 짓는 분의 수·규모 통계가 없음 → 3호 [2건]"]
    assert "이유.명문화.예산사업" in by
    early = {s["id"]: s for s in why_index.sections("2025-02-01")}
    assert early["이유.공공부담분.시설기준"]["body"][0].endswith("[약한 근거 1건]")
    assert "이유.명문화.예산사업" not in early  # 회답일이 발의일과 같으면 아직 못 본 사례
    own = {s["id"] for s in why_index.sections("9999", skip="2210009")}
    assert "이유.명문화.예산사업" not in own


def test_toc_and_render_have_no_bill_numbers(tmp_path, monkeypatch):
    _use(tmp_path, monkeypatch)
    toc = why_index.toc()
    assert "[이유.공공부담분]" in toc and "이유.명문화.예산사업" in toc
    text = why_index.render(["이유.명문화.예산사업", "이유.없는절"], bill_no="2299999")
    assert "§ 이유.명문화.예산사업" in text and "없는절" not in text
    assert not guides.BILL_NO.findall(toc + text)


def test_pick_keeps_only_listed_sections(tmp_path, monkeypatch):
    _use(tmp_path, monkeypatch)
    seen = {}

    def fake_gpt(stage, prompt, schema):
        seen["stage"], seen["prompt"] = stage, prompt
        return {"picks": [{"section": "이유.공공부담분.시설기준", "clause": "안 제20조", "why": "공통 기준"},
                          {"section": "공공부담분.시설기준", "clause": "안 제20조", "why": "접두어 빠짐"}]}, {}

    ids, picks = why_index.pick("제20조 ...", fake_gpt, "9999", "2299999")
    assert seen["stage"] == "why_pick" and "=== 이유 목차 ===" in seen["prompt"]
    assert ids == ["이유.공공부담분.시설기준"] and len(picks) == 1
