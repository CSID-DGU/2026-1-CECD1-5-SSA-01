"""Export saved estimates as a read-only static site (works with the server switched off).

  cd frontend && VITE_NABO_STATIC=1 npx vite build --config vite.nabo.config.js --outDir dist-static --base ./
  python3 -m backend.nabo_style.export_static frontend/dist-static

Writes data/runs.json, data/run/{id}.json, data/report/{id}.html and data/pdf/{id}.pdf next to nabo.html.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

from backend.nabo_style.web import RUNS, _bill_docs, _load_run, ai_runs, showcase_runs

# 계산이 끝나지 않은 실행(값 입력 필요 등)은 초안을 못 만든다 — 빈 화면 대신 이유를 보여 준다.
NO_DRAFT = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>초안 없음</title>
<style>body{margin:0;padding:48px 24px;font:15px/1.7 'Noto Sans KR',system-ui,sans-serif;color:#333;background:#fff}
p{max-width:560px;margin:0 auto}</style></head><body>
<p>이 추계는 계산이 끝나지 않아(값 입력이 더 필요하거나 금액을 정하지 못함) 비용추계서 초안이 없어요.
요약 탭에서 진행 상태와 필요한 값을 볼 수 있어요.</p></body></html>"""


def export(out: Path, pdfs: bool = True) -> int:
    from backend.nabo_style import draft_edit
    data = out / "data"
    for sub in ("run", "report", "pdf"):
        (data / sub).mkdir(parents=True, exist_ok=True)
    kept, done = [], set()
    rows, show = ai_runs(latest=True), showcase_runs()  # 서비스 '추계 내역'의 두 탭(전체 · 시연)
    for r in rows + [s for s in show if s["run_id"] not in {x["run_id"] for x in rows}]:
        rid = r["run_id"]
        try:
            run = _load_run(rid)
        except Exception as e:  # 옛 형식이라 지금 코드로 열리지 않는 실행은 보관본에서 뺀다
            print(f"skip {rid}: {e!r}", file=sys.stderr)
            continue
        # 보관본은 PDF를 열 수 없어 '의안 원문'을 의안정보시스템 페이지로 연결한다
        run["case"]["bill"]["link"] = _bill_docs(r["bill_no"])["link"] if r.get("bill_no") else None
        (data / "run" / f"{rid}.json").write_text(json.dumps(run, ensure_ascii=False, default=str), encoding="utf-8")
        try:
            html = draft_edit.page(rid)  # 서버 화면과 같은 초안(AI로 고친 내용까지 반영)
            html = re.sub(r'<div class="bar">.*?</div>', "", html, flags=re.S)  # Word/print need the server
        except Exception as e:
            print(f"no draft {rid}: {e!r}", file=sys.stderr)
            html = NO_DRAFT
        (data / "report" / f"{rid}.html").write_text(html, encoding="utf-8")
        if pdfs and (RUNS / f"{rid}.pdf").exists():
            shutil.copy(RUNS / f"{rid}.pdf", data / "pdf" / f"{rid}.pdf")
        done.add(rid)
        if "showcase" not in r:
            kept.append(r)
    (data / "runs.json").write_text(json.dumps(kept, ensure_ascii=False, default=str), encoding="utf-8")
    (data / "showcase.json").write_text(json.dumps([s for s in show if s["run_id"] in done], ensure_ascii=False,
                                                   default=str), encoding="utf-8")
    return len(done)


if __name__ == "__main__":  # --no-pdf: PDF를 열 수 없는 곳(공유 페이지)에 올릴 때
    print(f"exported {export(Path(sys.argv[1]), pdfs='--no-pdf' not in sys.argv)} estimates")
