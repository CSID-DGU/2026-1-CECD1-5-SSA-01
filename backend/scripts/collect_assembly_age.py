"""다른 대수(예: 제21대) 의안의 회답(비용추계서·미첨부 사유서)을 빠르게 모은다.

22대 수집은 의안마다 상세 페이지(약 5초)와 첨부 묶음 ZIP(약 6초)을 받았다. 여기서는
1) 열린국회 API로 의안 목록을 받고,
2) 의안마다 첨부 목록 조각(billInfo.do, 약 0.1초) 한 번으로 첨부 종류·PDF 번호(bookId)·제안이유를 얻은 뒤,
3) 회답 PDF를 받아 바로 글자로 바꿔 corpus.jsonl에 한 줄씩 적고(PDF는 저장하지 않음, 미첨부 사유서 먼저),
4) 이어서 의안원문 PDF를 받아 bill_text.jsonl에 적는다. 서버가 PDF를 초당 1.5개 남짓만 내줘서
   회답을 먼저 받아 쓰기 시작하고, 의안원문(선례 조문 대조용)은 뒤에 받는다.
중간에 끊겨도 다시 실행하면 이미 적은 의안은 건너뛴다.

  python3 -m backend.scripts.collect_assembly_age --age 21

저장 구조::

    backend/generated/assembly_<대수>_triage/
      discovery.jsonl  (의안마다 첨부 종류·PDF 번호·제안이유)
      corpus.jsonl     (22대 corpus와 같은 필드 + age, proc_result, purpose; bill_text는 비어 있음)
      bill_text.jsonl  (의안번호, 의안원문 글자)
"""
from __future__ import annotations

import argparse
import html
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from backend.erce_web.config import GENERATED_DIR
from backend.scripts.collect_assembly_22_pdfs import _valid_pdf
from backend.scripts.discover_cost_estimate_bills import fetch_bills_for_age, get_env

LIKMS = "http://likms.assembly.go.kr"
UA = "Mozilla/5.0"
SUMMARY = re.compile(r'<pre id="prntSummary"[^>]*>(.*?)</pre>', re.S)
PDF_LINK = re.compile(r'<a[^>]*href="(/filegate/servlet/FileGate\?bookId=[^"&]+&type=1)"[^>]*title="([^"]+)"')


def _get(url: str, data: dict | None = None, timeout: int = 30, retries: int = 3) -> bytes:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    headers = {"User-Agent": UA}
    if body:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=timeout) as r:
                return r.read()
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
    raise AssertionError


def _kind(title: str) -> str | None:
    flat = re.sub(r"\s+", "", title)
    if not flat.startswith("의안접수정보"):
        return None  # 검토보고서·심사보고서 등
    if "미첨부" in flat:
        return "non_attachment"
    if "요구서" in flat:
        return "request"
    if "비용추계" in flat:
        return "cost_estimate"
    if "의안원문" in flat:
        return "bill_text"
    return None


def attachments(bill_id: str) -> tuple[dict[str, str], str]:
    """(첨부 PDF 종류 → 다운로드 경로, 제안이유 및 주요내용). 상세 페이지 없이 billId·tmprAnYn·stageMemo만으로
    목록 조각이 온다."""
    frag = html.unescape(_get(f"{LIKMS}/bill/bi/bill/detail/billInfo.do",
                              dict(billId=bill_id, tmprAnYn="N", stageMemo="N")).decode("utf-8", "replace"))
    out: dict[str, str] = {}
    for href, title in PDF_LINK.findall(frag):
        kind = _kind(title)
        if kind and kind not in out:
            out[kind] = href
    m = SUMMARY.search(frag)
    return out, re.sub(r"<[^>]+>", "", m.group(1)).strip() if m else ""


def _discover(bill: dict) -> dict:
    row = {k.lower(): bill.get(k) for k in ("BILL_ID", "BILL_NO", "BILL_NAME", "AGE", "PROPOSER", "PROPOSE_DT",
                                            "COMMITTEE", "PROC_RESULT")}
    try:
        row["files"], row["purpose"] = attachments(bill["BILL_ID"])
    except Exception as exc:  # 다음 실행에서 다시 시도
        row["error"] = type(exc).__name__
    return row


def _label(files: dict) -> str | None:
    if "cost_estimate" in files:
        return "비용추계서"
    if "non_attachment" in files:
        return "미첨부사유서"
    return None


def _pdf_text(row: dict, kind: str, timeout: int) -> tuple[str, dict | None]:
    """(글자, None) 또는 ('', 실패 행)."""
    if kind not in row["files"]:
        return "", dict(bill_no=row["bill_no"], status="incomplete", missing=kind)
    try:
        data = _get(LIKMS + row["files"][kind], timeout=timeout)
    except Exception as exc:  # 다음 실행에서 다시 시도
        return "", dict(bill_no=row["bill_no"], status="download_error", error=type(exc).__name__)
    ok, text, _ = _valid_pdf(data)
    return (text, None) if ok else ("", dict(bill_no=row["bill_no"], status="bad_pdf", kind=kind))


def _collect(row: dict, timeout: int) -> dict:
    label = _label(row["files"])
    reply, fail = _pdf_text(row, "cost_estimate" if label == "비용추계서" else "non_attachment", timeout)
    if fail:
        return fail
    return dict(bill_no=row["bill_no"], bill_name=row["bill_name"], proposer=row["proposer"],
                propose_date=row["propose_dt"], committee=row["committee"], label=label,
                bill_text="", reply_text=reply, age=str(row["age"]), proc_result=row["proc_result"],
                purpose=row.get("purpose", ""), status="complete")


def _collect_bill_text(row: dict, timeout: int) -> dict:
    text, fail = _pdf_text(row, "bill_text", timeout)
    return fail or dict(bill_no=row["bill_no"], bill_text=text, status="complete")


def _done(path: Path, ok=lambda r: True) -> dict[str, dict]:
    if not path.exists():
        return {}
    rows = (json.loads(line) for line in path.open(encoding="utf-8") if line.strip())
    return {r["bill_no"]: r for r in rows if ok(r)}


def _run(items: list, fn, out: Path, concurrency: int, what: str) -> list[dict]:
    lock, results = threading.Lock(), []
    with out.open("a", encoding="utf-8") as fh, ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(fn, it) for it in items]
        for i, f in enumerate(as_completed(futures), 1):
            r = f.result()
            results.append(r)
            if r.get("status", "complete") == "complete" and not r.get("error"):
                with lock:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                    fh.flush()
            if i % 500 == 0 or i == len(futures):
                bad = sum(bool(x.get("error")) or x.get("status", "complete") != "complete" for x in results)
                print(f"  {what} {i:,}/{len(futures):,} (실패 {bad:,})", flush=True)
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--age", required=True)
    ap.add_argument("--concurrency", type=int, default=6)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--max-bills", type=int, default=0)
    ap.add_argument("--skip-bill-text", action="store_true", help="회답까지만 받는다")
    args = ap.parse_args()
    out = GENERATED_DIR / f"assembly_{args.age}_triage"
    out.mkdir(parents=True, exist_ok=True)
    disc_path, corpus_path, text_path = out / "discovery.jsonl", out / "corpus.jsonl", out / "bill_text.jsonl"

    t = time.time()
    print(f"[1] 제{args.age}대 의안 목록", flush=True)
    bills = fetch_bills_for_age(args.age, get_env("OPEN_ASSEMBLY_API_KEY"), args.max_bills)
    seen = _done(disc_path)
    todo = [b for b in bills if str(b.get("BILL_NO")) not in seen]
    print(f"[2] 첨부 목록 — {len(bills):,}건 중 남은 {len(todo):,}건", flush=True)
    _run(todo, _discover, disc_path, args.concurrency, "첨부 목록")
    disc = _done(disc_path)
    labels = {k: _label(r.get("files") or {}) for k, r in disc.items()}
    print(f"    추계서 {sum(v == '비용추계서' for v in labels.values()):,} · "
          f"미첨부 {sum(v == '미첨부사유서' for v in labels.values()):,} · "
          f"그 밖 {sum(v is None for v in labels.values()):,} ({(time.time() - t) / 60:.0f}분)", flush=True)

    have = _done(corpus_path)
    want = [r for k, r in disc.items() if labels[k] and k not in have]
    want.sort(key=lambda r: (labels[r["bill_no"]] != "미첨부사유서", r["bill_no"]))  # 미첨부 먼저
    print(f"[3] 회답 PDF — 남은 {len(want):,}건(미첨부 먼저)", flush=True)
    res = _run(want, lambda r: _collect(r, args.timeout), corpus_path, args.concurrency, "회답")
    fails = [r for r in res if r.get("status") != "complete"]
    print(f"    회답 {len(_done(corpus_path)):,}건, 이번 실패 {len(fails):,}건 ({(time.time() - t) / 60:.0f}분)", flush=True)
    if args.skip_bill_text:
        return

    have = _done(text_path)
    corpus = _done(corpus_path)
    want = sorted((disc[k] for k in corpus if k not in have), key=lambda r: (corpus[r["bill_no"]]["label"] != "미첨부사유서",
                                                                             r["bill_no"]))
    print(f"[4] 의안원문 PDF — 남은 {len(want):,}건", flush=True)
    res = _run(want, lambda r: _collect_bill_text(r, args.timeout), text_path, args.concurrency, "의안원문")
    print(f"끝 — 회답 {len(corpus):,}건 · 의안원문 {len(_done(text_path)):,}건, 이번 실패 "
          f"{sum(r.get('status') != 'complete' for r in res):,}건 ({(time.time() - t) / 60:.0f}분). "
          "실패는 다시 실행하면 재시도", flush=True)


if __name__ == "__main__":
    main()
