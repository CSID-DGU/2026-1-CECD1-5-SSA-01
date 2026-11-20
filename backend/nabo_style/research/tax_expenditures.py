"""조세지출(감면) 실적 원장 만들기: 국회예산정책처 세법 추계서의 감면 실적 표를 연도별 행으로.

세법 개정안 추계의 기준값은 그 감면의 최근 실적이다(「조세지출예산서」·「지방세통계」·「국세통계연보」).
추계서가 인용한 실적 표(연도 머리줄 + 숫자 줄, 단위 억원)를 읽어, 그 추계서 회답일부터 공개된 자료로 적립한다.
같은 표를 여러 추계서가 그대로 다시 실으면 가장 먼저 공개된 것 하나만 남긴다(값이 바뀐 표는 따로).
  python3 -m backend.nabo_style.research.tax_expenditures   → backend/nabo_style/data/tax_expenditures.json
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORPUS = ROOT / "backend/generated/assembly_22_triage/corpus.jsonl"
OUT = ROOT / "backend/nabo_style/data/tax_expenditures.json"
LAW = r"조세특례제한법|지방세특례제한법|소득세법|법인세법|부가가치세법|지방세법|관세법|상속세 및 증여세법|종합부동산세법|개별소비세법"
SRC = [(r"조세지출예산서", "정부(기획재정부) 「조세지출예산서」"), (r"지방세통계", "행정안전부 「지방세통계연감」"),
       (r"국세통계", "국세청 「국세통계연보」"), (r"행정안전부", "행정안전부 제출 자료"), (r"국세청", "국세청 자료")]
TITLE = r"실적|감면액|조세지출|감면 규모|공제액"
YEAR = r"(?:20\d\d|['’‘]\d\d)(?![~\d])\s?(?:년)?(?!\s?~)\s?(?:p|\(p\)|\(전망\)\d?\)?|\(잠정\)|\(실적\)|실적|잠정|전망|e)?"
NUM = r"[△\-]?\d[\d,]*(?:\.\d+)?"
AVG_HEAD = r"^\s?(?:['’‘]?(\d{2,4})\s?~\s?['’‘]?(\d{2,4})년?\s?(?:\(전망\))?\s?)?(?:연평균|평균)\s?\d?\)?"


def _year(tok: str) -> int:
    m = re.search(r"20(\d\d)|['’‘](\d\d)", tok)
    return 2000 + int(m.group(1) or m.group(2))


def _yy(s: str) -> int:
    return int(s) if len(s) == 4 else 2000 + int(s)


def _avg_window(years: list[int], nums: list[float], head: re.Match | None, foot: str) -> int | None:
    """끝 칸 '평균'이 몇 해 평균인지: 머리줄·주석에 적힌 기간이 있으면 그것, 없으면 값이 가장 잘 맞는 기간. 안 맞으면 None(증가율 칸 등)."""
    avg, vals = nums[-1], nums[:-1]
    fit = lambda w: abs(sum(vals[-w:]) / w - avg) <= max(0.6, abs(avg) * 0.02)
    span = (head.group(1), head.group(2)) if head and head.group(1) else None
    fm = None if span else re.search(r"(\d{2,4})\s?~\s?(\d{2,4})년?\s?(?:연)?평균", foot)
    span = span or (fm and (fm.group(1), fm.group(2)))
    if span:
        a, b = _yy(span[0]), _yy(span[1])
        if a in years and b == years[-1] and fit(b - a + 1):
            return b - a + 1
    best = [(abs(sum(vals[-w:]) / w - avg), -w) for w in range(2, len(vals) + 1) if fit(w)]
    return -min(best)[1] if best else None


def _titles(text: str):
    """[표 N] 제목: 제목 뒤에 (단위: 억원)이 붙는 배치와, 단위가 표 앞에 오고 제목이 '자료:' 줄 뒤에 붙는 배치 둘 다."""
    seen = set()
    for tm in re.finditer(r"\[표 (\d+)\] ([^\[]{4,100}?)\s?\(단위: ?억원[^)]*\)", text):
        seen.add(tm.start())
        yield tm, tm.group(1), tm.group(2).strip(), text[max(0, tm.start() - 900):tm.start()]
    for tm in re.finditer(r"\[표 (\d+)\] ([^\[(❑◦]{4,80}?)(?=\s(?:\(\d\)|❑|◦|－|―|\[표)|\s*$)", text):
        if tm.start() in seen:
            continue
        seg = text[max(0, tm.start() - 900):tm.start()]
        u = seg.rfind("(단위:")
        if u < 0 or not re.match(r"\(단위: ?억원", seg[u:]) or "자료:" not in seg[u:]:
            continue
        yield tm, tm.group(1), tm.group(2).strip(), seg[u:]


def tables(bill_no: str, bill_name: str, text: str, reply: str) -> list[dict]:
    out = []
    for tm, num, title, seg in _titles(text):
        if not re.search(TITLE, title):
            continue
        prev = None
        for prev in re.finditer(r"\[표 \d+\][^\[]{0,100}?\(단위:[^)]*\)", seg):
            pass
        seg = seg[prev.end():] if prev else seg  # 앞 표 숫자를 끌어오지 않게 앞 표가 끝난 자리부터
        src = next((lab for p, lab in SRC if re.search(p, seg[-350:])), None)
        if not src:
            continue
        cut = seg.rfind("자료:")
        body, foot = (seg[:cut], seg[cut:]) if cut >= 0 else (seg, "")
        k = body.rfind(" 주:")
        if k >= 0 and len(body) - k < 260:
            body, foot = body[:k], body[k:] + foot
        head = None
        for head in re.finditer(rf"((?:{YEAR}\s){{2,}}{YEAR})", body):
            pass
        if not head:
            continue
        years = [_year(x) for x in re.findall(YEAR, head.group(1))]
        if len(years) < 3 or years != sorted(years) or len(set(years)) != len(years):
            continue
        rest = re.sub(r"\s\(\s?[△\-]?\d+(?:\.\d+)?\s?\)(?=\s|$)", "", body[head.end():])  # 값 옆 (전년 대비 증가율) 칸은 뺌
        ah = re.match(AVG_HEAD, rest)
        rest = rest[ah.end():] if ah else rest
        lines = re.findall(rf"([가-힣A-Za-z·ㆍ\s()]{{1,40}}?)\s((?:{NUM}\s){{{len(years) - 1},}}{NUM})(?=\s|$)", rest)
        lines = [x for x in lines if not re.search(r"건수|인원|\((?:건|명|개|개소)\)", x[0])]  # 금액 아닌 줄(건수·인원)은 빼고
        pick = next((x for x in lines if re.search(r"(^|\s)(합\s?계|계|총계)\s*$", x[0])), None) or (lines[0] if lines else None)
        if not pick:
            continue
        nums = [float(x.replace(",", "").replace("△", "-")) for x in re.findall(NUM, pick[1])]
        if len(nums) not in (len(years), len(years) + 1):
            continue
        value = {str(y): v for y, v in zip(years, nums)}
        if len(nums) == len(years) + 1:
            win = _avg_window(years, nums, ah, foot) if ah or re.search(r"평균", foot) else None
            if not win:
                continue
            value[f"{years[-win]}~{years[-1]} 평균"] = nums[-1]
        last = head.group(1).split()[-1]
        label = re.sub(r"^[\s()]*(?:년\)\s*)?|\s*\([A-Za-z가-힣]?\)?$|[\s()]+$", "", pick[0]) or "실적"
        law = re.sub(r"\s*일부개정법률안.*", "", bill_name).strip()
        out.append(dict(
            id=f"tax:{bill_no}:{num}", kind="tax_expenditure", kind_label="조세지출 실적",
            name=f"{title} — {label} ({law})", value=value, unit="억원", price_year=years[-1], publisher=src,
            source_bill=bill_no, source_bill_name=bill_name, published_at=reply,
            estimate_year=years[-1] if re.search(r"p|전망|잠정|e", last) else None,
            cue=re.sub(r"\s+", " ", head.group(1) + " " + pick[0] + " " + pick[1])[:300]))
    return out


def build() -> list[dict]:
    rows = []
    for line in CORPUS.open(encoding="utf-8"):
        r = json.loads(line)
        if not re.search(LAW, r["bill_name"]):
            continue
        t = re.sub(r"\s+", " ", r.get("reply_text") or "")
        m = re.search(r"회답일\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})", t)
        if "미첨부" in t[:300] or not m:
            continue
        reply = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        rows += tables(str(r["bill_no"]), r["bill_name"], t, reply)
    rows.sort(key=lambda x: (x["published_at"], x["id"]))
    seen, out = set(), []
    for x in rows:  # 같은 표(제목 앞부분+값)가 다시 실리면 처음 공개된 것만
        key = (re.sub(r"[:：].*|\s", "", x["name"].split(" — ")[0])[:30], json.dumps(x["value"], sort_keys=True))
        if key not in seen:
            seen.add(key)
            out.append(x)
    return out


if __name__ == "__main__":
    rows = build()
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(rows), "rows from", len({x["source_bill"] for x in rows}), "estimates →", OUT)
