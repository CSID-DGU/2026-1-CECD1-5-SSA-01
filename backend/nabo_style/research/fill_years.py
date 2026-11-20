"""원장 값 행 가운데 첫 해·끝 해 두 값만 적립된 연도별 값을, 같은 추계서를 조문 단위로 해체한 결과의 연도별 칸으로 채운다.

짝은 이름이 아니라 숫자로 맞춘다: 같은 의안의 해체 칸이 원장 행의 두 해 값을 그대로 갖고 있고 사이 연도도 갖고 있을 때만.
있던 값은 바꾸지 않고 빈 연도만 더한다(행에 years_filled_from을 남김).

python3 -m backend.nabo_style.research.fill_years [--write]
"""
import json
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
OUT = Path(__file__).resolve().parents[2] / "generated" / "nabo_style" / "census" / "t25" / "out"


def sparse(v) -> bool:
    if not (isinstance(v, dict) and len(v) == 2):
        return False
    ys = sorted(int(k) for k in v if str(k).isdigit())
    return len(ys) == 2 and ys[1] - ys[0] >= 2


def yearly_slots(bill: str):
    path = OUT / f"{bill}.json"
    if not path.exists():
        return
    for f in json.loads(path.read_text(encoding="utf-8")).get("factors") or []:
        for it in f.get("items") or []:
            for s in it.get("slots") or []:
                v = s.get("value")
                if isinstance(v, dict) and v and all(str(k).isdigit() and isinstance(x, (int, float)) for k, x in v.items()):
                    yield s


def same(a: float, b: float) -> bool:
    return abs(a - b) <= max(abs(b) * 1e-6, 1e-9)


def match(row: dict):
    """그 의안의 해체 칸 중 이 행의 두 값을 그대로 가진 칸(비율은 % ↔ 소수 표기 차이를 허용). 둘 이상이 서로 다르면 None."""
    found = []
    for s in yearly_slots(str(row.get("source_bill") or "")):
        v = s["value"]
        if len(v) <= 2 or not all(k in v for k in row["value"]):
            continue
        for scale in SCALES:  # 천명·만명·억원처럼 표시 단위만 다른 칸도 같은 값으로 본다(10의 거듭제곱만)
            gap = max(abs(v[k] * scale - x) / abs(x) if x else abs(v[k]) for k, x in row["value"].items())
            if gap <= TOLERANCE:
                found.append((gap, {k: v[k] * scale for k in sorted(v)}))
                break
    if not found:
        return None
    found.sort(key=lambda f: f[0])
    best = found[0][1]
    # 두 해가 똑같이 맞는데 사이 연도가 서로 다른 칸이 있으면(다른 계열) 고르지 않는다
    if any(any(abs(o.get(k, x) - x) > abs(x) * 0.002 for k, x in best.items()) for _, o in found[1:]):
        return None
    return best


SCALES = (1, 100, 1e3, 1e4, 1e6, 1e8, 1e-2, 1e-3, 1e-4, 1e-6, 1e-8, 10, 0.1)
TOLERANCE = 5e-4  # 천 단위로 반올림해 적은 표와 원 단위 값의 차이까지


def main() -> None:
    write = "--write" in sys.argv
    path = DATA / "value_rows.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    todo = [r for r in rows if sparse(r.get("value"))]
    done = no_file = no_match = 0
    for r in todo:
        if not (OUT / f"{r.get('source_bill')}.json").exists():
            no_file += 1
            continue
        full = match(r)
        if full is None:
            no_match += 1
            continue
        r["value"] = dict(sorted({**{k: round(x, 6) for k, x in full.items()}, **r["value"]}.items()))
        r["years_filled_from"] = "조문 단위 해체(t25)"
        done += 1
    print(f"두 해만 적립된 행 {len(todo)} · 채움 {done} · 해체 없음 {no_file} · 짝 없음 {no_match}")
    if write and done:
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
        print("저장:", path)


if __name__ == "__main__":
    main()
