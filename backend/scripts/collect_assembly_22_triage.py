"""제22대 국회 의안의 회답 유형(비용추계서·미첨부사유서·첨부 없음) 정답 자료를 모은다.

``cost_estimate_discovery_22.json``의 전수조사 결과를 정답 라벨로 쓰고, 미첨부사유서와
첨부 없는 의안의 의안원문을 내려받는다. 비용추계서 의안은 ``assembly_22_pdfs``에 이미 있다.

  python3 -m backend.scripts.collect_assembly_22_triage --none-sample 800

저장 구조::

    backend/generated/assembly_22_triage/
      by_bill/<의안번호>/bill_text.pdf, non_attachment.pdf, metadata.json
      corpus.jsonl   (의안번호, 라벨, 의안원문 텍스트, 사유서 텍스트)
"""
from __future__ import annotations

import argparse
import io
import json
import random
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from backend.erce_web.config import GENERATED_DIR
from backend.scripts.collect_assembly_22_pdfs import _decoded_name, _download_zip, _valid_pdf

DISCOVERY = GENERATED_DIR / "cost_estimate_discovery_22.json"
OUT = GENERATED_DIR / "assembly_22_triage"
COST_PAIRS = GENERATED_DIR / "assembly_22_pdfs" / "by_bill"


def _kind(name: str) -> str | None:
    flat = re.sub(r"\s+", "", name)
    if not flat.lower().endswith(".pdf"):
        return None
    if "미첨부" in flat:
        return "non_attachment"
    if "의안원문" in flat:
        return "bill_text"
    if "요구서" in flat:
        return "request"
    return None


def _docs(zip_bytes: bytes) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        return out
    with archive:
        for info in archive.infolist():
            kind = _kind(_decoded_name(info))
            if not kind:
                continue
            if kind == "request":
                out["request"] = {"text": ""}
                continue
            data = archive.read(info)
            ok, text, pages = _valid_pdf(data)
            if ok and len(text) > len(out.get(kind, {}).get("text", "")):
                out[kind] = {"data": data, "text": text, "pages": pages, "name": _decoded_name(info)}
    return out


def _label(row: dict) -> str:
    if row.get("has_cost_estimate"):
        return "비용추계서"
    if row.get("has_non_attachment"):
        return "미첨부사유서"
    return "첨부없음"


def _process(row: dict, timeout: int) -> dict:
    bill_no, label = str(row["BILL_NO"]), _label(row)
    folder = OUT / "by_bill" / bill_no
    meta_path = folder / "metadata.json"
    if meta_path.exists():
        return json.loads(meta_path.read_text(encoding="utf-8"))
    try:
        docs = _docs(_download_zip(str(row["BILL_ID"]), timeout))
    except Exception as exc:  # network errors are retried on the next run
        return {"bill_no": bill_no, "status": "download_error", "error": repr(exc)}
    if label == "첨부없음" and "request" in docs:
        return {"bill_no": bill_no, "status": "pending_reply"}  # 요구서만 있고 회답 전: 라벨 불확실
    need = ["bill_text"] + (["non_attachment"] if label == "미첨부사유서" else [])
    if any(k not in docs for k in need):
        return {"bill_no": bill_no, "status": "incomplete", "missing": [k for k in need if k not in docs]}
    folder.mkdir(parents=True, exist_ok=True)
    for kind in need:
        (folder / f"{kind}.pdf").write_bytes(docs[kind]["data"])
    meta = {
        "bill_no": bill_no, "bill_id": row["BILL_ID"], "bill_name": row.get("BILL_NAME"),
        "proposer": row.get("PROPOSER"), "propose_date": row.get("PROPOSE_DT"),
        "committee": row.get("COMMITTEE"), "label": label, "status": "complete",
        "bill_text": docs["bill_text"]["text"],
        "reply_text": docs.get("non_attachment", {}).get("text", ""),
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return meta


def _cost_pair(row: dict) -> dict | None:
    """Bills with an estimate are already on disk; read their text instead of downloading."""
    import fitz  # type: ignore[import-untyped]
    folder = COST_PAIRS / str(row["BILL_NO"])
    if not (folder / "bill_text.pdf").exists():
        return None
    def text(p: Path) -> str:
        with fitz.open(p) as doc:
            return "\n".join(page.get_text() for page in doc)
    return {"bill_no": str(row["BILL_NO"]), "bill_name": row.get("BILL_NAME"), "proposer": row.get("PROPOSER"),
            "propose_date": row.get("PROPOSE_DT"), "committee": row.get("COMMITTEE"), "label": "비용추계서",
            "status": "complete", "bill_text": text(folder / "bill_text.pdf"),
            "reply_text": text(folder / "cost_estimate.pdf")}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--none-sample", type=int, default=800, help="첨부없음 의안 표본 수")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--none-before", default="2026-06-30", help="첨부없음 표본의 발의일 상한")
    args = ap.parse_args()

    rows = [r for r in json.loads(DISCOVERY.read_text(encoding="utf-8"))["results"]
            if not r.get("error") and r.get("has_bill_text") and str(r.get("AGE")) == "22"]
    non = [r for r in rows if _label(r) == "미첨부사유서"]
    # 최근 발의 의안은 회답이 아직 안 붙었을 수 있어 첨부없음 표본에서 뺀다
    none = [r for r in rows if _label(r) == "첨부없음" and (r.get("PROPOSE_DT") or "") <= args.none_before]
    random.Random(args.seed).shuffle(none)
    todo = non + none[:args.none_sample]
    print(f"미첨부사유서 {len(non):,} + 첨부없음 표본 {min(len(none), args.none_sample):,}", flush=True)

    results = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [pool.submit(_process, r, args.timeout) for r in todo]
        for i, f in enumerate(as_completed(futures), 1):
            results.append(f.result())
            if i % 200 == 0 or i == len(futures):
                done = sum(r.get("status") == "complete" for r in results)
                print(f"{i:,}/{len(futures):,} (완료 {done:,})", flush=True)

    cost = [m for m in (_cost_pair(r) for r in rows if _label(r) == "비용추계서") if m]
    corpus = [m for m in results if m.get("status") == "complete"] + cost
    corpus.sort(key=lambda m: m["bill_no"])
    with (OUT / "corpus.jsonl").open("w", encoding="utf-8") as fh:
        for m in corpus:
            fh.write(json.dumps({k: m.get(k) for k in ("bill_no", "bill_name", "proposer", "propose_date",
                                                      "committee", "label", "bill_text", "reply_text")},
                                ensure_ascii=False) + "\n")
    errors = [r for r in results if r.get("status") != "complete"]
    print(f"corpus {len(corpus):,}건, 실패 {len(errors):,}건", flush=True)


if __name__ == "__main__":
    main()
