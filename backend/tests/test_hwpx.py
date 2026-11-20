import io
import re
import zipfile
import xml.etree.ElementTree as ET

from backend.nabo_style import hwpx

PAGE = """<html><head><title>x</title><style>p{}</style></head><body>
<div class="bar"><a href="?format=hwpx">한글로 받기</a><button>인쇄</button></div>
<table class="meta"><tr><th>의안번호</th><td>2200001</td></tr></table>
<h1>테스트법 일부개정법률안</h1><p class="sub-t">【비용추계서(초안)】</p>
<h2>Ⅰ. 비용추계 결과</h2><p class="q">❑ 총 1,234억원으로 추계됨<sup>1)</sup></p><p class="d">◦ 근거 &amp; 가정</p>
<div class="cap"><span>[표 1] 추가재정소요</span><span>(단위: 백만원)</span></div>
<table class="num"><thead><tr><th>구분</th><th>2026</th></tr></thead><tbody><tr><th>합계</th><td>1,234</td></tr>
<tr><td>안 제5조<br>(위원회)</td><td class="c">○</td></tr></tbody></table>
<ul><li>검토할 점</li></ul><ol class="foot"><li>자료: 원장</li></ol></body></html>"""


def test_hwpx_package_is_valid_and_keeps_text():
    data = hwpx.from_html(PAGE)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.namelist()[0] == "mimetype" and z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
    for name in z.namelist():
        if name.endswith((".xml", ".hpf")):
            ET.fromstring(z.read(name))  # 모든 XML이 올바르게 닫혀 있다
    sec = z.read("Contents/section0.xml").decode()
    texts = re.findall(r"<hp:t>([^<]*)</hp:t>", sec)
    assert "테스트법 일부개정법률안" in texts and "❑ 총 1,234억원으로 추계됨1)" in texts
    assert "◦ 근거 &amp; 가정" in texts and "1) 자료: 원장" in texts and "◦ 검토할 점" in texts
    assert "한글로 받기" not in sec and "인쇄" not in sec  # 화면 도구 막대는 문서에 넣지 않는다
    assert "안 제5조" in texts and "(위원회)" in texts  # 칸 안 <br>은 문단으로 나눈다
    head = z.read("Contents/header.xml").decode()
    for group, item in (("charProperties", "charPr"), ("paraProperties", "paraPr"), ("borderFills", "borderFill")):
        cnt = int(re.search(rf'<hh:{group} itemCnt="(\d+)"', head).group(1))
        assert cnt == len(re.findall(rf"<hh:{item} id=", head))
    used = {int(x) for x in re.findall(r'charPrIDRef="(\d+)"', sec)}
    assert max(used) < len(re.findall(r"<hh:charPr id=", head))


def test_tax_only_draft_says_revenue_decrease():
    """세수 효과만 있는 추계는 '재정수입 … 감소', 억원 표, 음수로 적는다."""
    from backend.nabo_style import lump, report
    ans = dict(items=[dict(factor="안 제104조의10", name="톤세 감면 연장", side="증가분", basis="과거 집행액", amount_won=6548e8,
                           amount_year=2023, quantity=1, ratio=1, multipliers=[], growth="동결", years=[2026, 2027],
                           national_share=1, revenue=True, source="한국해운협회 제출자료", quote="연평균 6,548억원",
                           url="", published_at="2024-01-01", years_why="징수 기준", why="", ledger_id="",
                           agency_data=False, quantity_why="", ratio_why="", side_quote="")], not_estimated=[])
    out = lump.compute(ans, [dict(clause_id="안 제104조의10")], "x", "2024-06-01")
    res = lump.empty_result("x", "2024-06-01", "t")
    lump.merge(res, out)
    sc = res["scenarios"]["기본"]
    assert sc["revenue_won"] == sc["total_won"] == 2 * 6548e8
    main = dict(total=sc["total_won"], by_year={y: int(v) for y, v in sc["per_year_won"].items()}, national=sc["national_won"],
                local=0, revenue=sc["revenue_won"], revenue_by_year={y: int(v) for y, v in sc["revenue_per_year_won"].items()})
    case = dict(bill=dict(title="조세특례제한법 일부개정법률안", no="x", proposer=""), scenarios={"기본": main}, sources=[],
                not_estimated=[], formula=dict(text="세수"), reply=None, clauses=[], ai=dict(checks=[], needs_input=[], run_id="r"))
    page = report.build(case, dict(design={"groups": []}, model=""))
    assert "재정수입은 2026년부터 2027년까지 2년간 총 1조 3,096억원(연평균 6,548억원) 감소할 것으로 추계됨" in page
    assert "재정수입 변화" in page and "(단위: 억원)" in page and "<td>-6,548</td>" in page
