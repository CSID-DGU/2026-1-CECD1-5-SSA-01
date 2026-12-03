"""초안 HTML → PDF. 설치된 Chrome(Chromium)의 headless 인쇄를 쓴다.

초안 HTML의 인쇄용 CSS(@page A4 여백, 상단 버튼 막대 숨김)가 그대로 적용된다.
Chrome 경로는 NABO_CHROME으로 바꿀 수 있다. 사용자의 Chrome 프로필과 섞이지 않게 매번 임시 프로필로 띄운다.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _candidates() -> list[str]:
    return [os.getenv("NABO_CHROME", ""),
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            shutil.which("google-chrome") or "", shutil.which("chromium") or "", shutil.which("chromium-browser") or ""]


def chrome() -> str:
    for path in _candidates():
        if path and Path(path).exists():
            return path
    raise RuntimeError("PDF로 바꿀 Chrome을 찾지 못했어요 (NABO_CHROME에 실행 파일 경로를 지정해 주세요).")


def from_html(html: str, timeout: int = 90) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "draft.html", Path(tmp) / "draft.pdf"
        src.write_text(html, encoding="utf-8")
        cmd = [chrome(), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               "--no-pdf-header-footer", f"--user-data-dir={Path(tmp) / 'profile'}", f"--print-to-pdf={out}", src.as_uri()]
        subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
        if not out.exists() or out.stat().st_size == 0:
            raise RuntimeError("PDF로 바꾸지 못했어요.")
        return out.read_bytes()
