"""총액형 추계: 기준 금액 × 수량 × 비율 × 연도별 증가 — 인원 × 1인당 지급액으로 쪼갤 수 없는 비용.

국회예산정책처는 위원회·기관·사업을 새로 설계하기보다 '같은 기능의 과거 집행액'을 물가로 늘리는 경우가 많다
(일몰 후 재시행 안전운임위원회 2021년 집행액, 효력 만료된 훈령 공무직위원회 운영비, 존속기한을 늘리는 진실화해위 예산).
그 밖에 재원 비율로 정한 총액(탄소세 세입 100% 배당), 공무원 보수표 × 증원 인원(상임위원 증원), 현행 총소요 × 지원율
변화(보험료 지원 50→70%)도 같은 꼴이다. 기준 금액은 공개 자료면 출처와 함께 채우고, 부처만 아는 값이면 비워
'부처 자료 요청'으로 남긴다. 계산은 코드가 한다.
"""
from __future__ import annotations

import re

from backend.nabo_style import support_amounts

BASIS = ["과거 집행액", "예산·계획액", "재원 전망", "인건비(보수표)", "현행 총소요", "유사 사업 단가",
         "감면 실적", "앞선 추계서 세수효과", "과세 대상 규모 × 세율·한도", "기타"]  # 뒤 셋은 세수 효과 항목용
GROWTH = ["물가", "동결", "지정 증가율"]
# 개정안 비용 − 현행 비용: 현행 제도가 이미 내는 비용(정원·구성·지원율·단가·기간 변경)은 두 줄로 계산해 코드가 뺀다
SIDES = {"증가분": 1, "개정안": 1, "현행": -1}
# 본 비용에 딸려 빠지기 쉬운 비용 — 요인마다 넣을지 말지와 이유를 적게 한다(2203879 신고센터 시스템, 2203739 사무공간)
TAX = "세수 효과(감면·세율 변화)"  # method.TAX와 같은 이름(순환 import 피함)
SIDE_COSTS = ["정보시스템 구축·유지", "사무공간(임차·시설공사)", "집기·자산취득"]
# 계획 수립·통계 작성 용역은 가장 비슷한 사례 여러 건의 평균을 쓴다(정답지 2220578·2220530·2220432: 계획 4건·조사 2~3건)
STUDY = {"계획 수립 용역": 4, "통계·실태조사 용역": 2, "해당없음": 0}


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


S, N, B = {"type": "string"}, {"type": "number"}, {"type": "boolean"}
YEARS = {"type": "array", "items": {"type": "integer"}}
SCHEMA = _obj({
    "items": {"type": "array", "items": _obj({
        "factor": S, "body_id": S, "name": S, "side": {"type": "string", "enum": list(SIDES)}, "side_quote": S,
        "basis": {"type": "string", "enum": BASIS},
        "amount_won": N, "amount_year": {"type": "integer"},
        "ledger_id": S, "source": S, "quote": S, "url": S, "published_at": S,
        "study": {"type": "string", "enum": list(STUDY)},
        "analogs": {"type": "array", "items": _obj({"name": S, "amount_won": N, "ledger_id": S, "source": S, "quote": S,
                                                    "url": S, "published_at": S, "spent_year": {"type": "integer"},
                                                    "why_similar": S})},
        "quantity": N, "quantity_why": S, "ratio": N, "ratio_why": S,
        "multipliers": {"type": "array", "items": _obj({
            "name": S, "value": N, "unit": S, "base_year": {"type": "integer"}, "growth_rate": N, "growth_why": S,
            "ledger_id": S, "source": S, "quote": S, "agency_data": B})},
        "growth": {"type": "string", "enum": GROWTH}, "growth_rate": N, "growth_ledger_id": S, "growth_why": S,
        "years": YEARS, "years_why": S, "national_share": N,
        "agency_data": B, "revenue": B, "why": S,
    })},
    "not_estimated": {"type": "array", "items": _obj({"item": S, "reason": S})},
    "period_start": {"type": "integer"}, "period_length": {"type": "integer"}, "period_why": S,
    "side_costs": {"type": "array", "items": _obj({
        "factor": S, "item": {"type": "string", "enum": SIDE_COSTS}, "included": B, "why": S})},
})

PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 아래 재정수반요인은 '인원 × 1인당 지급액'으로 쪼갤 수 없는 비용입니다.
요인마다 '기준 금액 × 수량 × 비율'에 연도별 증가를 붙인 항목(items)으로 설계하세요. 계산은 코드가 합니다.

기준 금액(basis)을 고르는 순서 — 국회예산정책처가 실제로 쓴 순서입니다:
  ① 과거 집행액: 같은 기구·사업이 과거에 운영된 적이 있으면(일몰·효력 만료 후 재시행, 존속기한 연장, 훈령→법률 상향)
     그 기구의 실제 연간 집행액(결산·운영비)을 기준으로 물가만 반영합니다. 새로 설계하지 않습니다.
  ② 예산·계획액: 같은 사업의 공개 예산서·사업설명자료 계획액.
  ③ 재원 전망: 법률이 총액을 다른 재원(세입·기금 수입)의 일정 비율로 정하면 그 재원 전망 × 비율(ratio). 대상자 수는 쓰지 않습니다.
     같은 재원을 다룬 이전 국회(21대 포함) 의안의 국회예산정책처 비용추계서가 공개돼 있으면 그 전망을 씁니다.
  ④ 인건비(보수표): 공무원·상임위원 증원은 그 직급의 연 보수(인사혁신처 「공무원 보수규정」·업무지침) × 증원 인원(quantity).
     공간·집기 같은 일회성 비용은 별도 항목으로, years에 첫해만.
  ⑤ 현행 총소요: 지원율·보조율만 바뀌면 현행 사업의 총소요(또는 1인당 실적 단가) × (새 비율 − 현행 비율)/현행 비율.
     대상·품목·기관 수가 늘면 현행 비용 ÷ 현행 규모 = 단위당 비용(amount_won) × 늘어난 수(quantity)로 둡니다
     (예: 4개 품목 조사비 9억 ÷ 4 = 2.25억 × 추가 2품목). 늘어날 수가 대통령령에 맡겨져도 본문에 나열된 수로 최소 규모를 잡습니다.
  ⑥ 유사 사업 단가: 위가 없을 때 비슷한 사업의 단가 × 수량.
- side — 늘어나는 만큼만 추계합니다. 현행 제도가 이미 같은 비용을 내고 있으면(정원·위원 구성·지원율·단가·기간이 바뀌는 경우)
  개정안대로의 비용 항목(side="개정안")과 현행대로의 비용 항목(side="현행")을 같은 방식·같은 연도로 각각 만드세요.
  코드가 개정안 − 현행으로 뺍니다(예: 위원장 1·상임위원 4·비상임 4 − 위원장 1·상임위원 1·비상임 7). 1인당 금액이 인원에 따라
  달라지는 항목(비상임위원 경비 총액 ÷ 인원)도 이렇게 두 줄로. 순수 신설·연장처럼 현행 비용이 없는 항목은 side="증가분".
  side가 개정안·현행이면 side_quote에 그 인원·비율·기간이 적힌 의안 문장(신·구조문 대비표의 개정안 또는 현행 쪽)을 그대로
  옮기세요. 대비표가 줄표로 줄인 현행 값(바뀌지 않는 항의 정원·상한·기간)은 아래 '현행 … 중 이 의안이 고치는 조' 전문의
  문장을 옮깁니다. 증가분이면 "".
- 기준 금액을 찾는 순서: 아래 '기준정보 원장 후보' → 웹 → 부처 자료 요청. 원장 후보에 같은 기구·사업의 금액(과거 집행액·예산,
  보수 단가, 임차료·시설공사비·집기 단가 등)이 있으면 ledger_id에 그 행 id를 넣고 amount_won은 그 행의 값을 원 단위로
  환산해 쓰세요(백만원이면 ×1,000,000). source·quote·published_at은 그 행의 원출처·인용·공개일을 그대로 옮깁니다.
  원장에 없을 때만 웹에서 찾고, 그때 ledger_id="".
- 같은 기능의 과거 집행액·예산은 대개 부처만 압니다. 공개 자료로 못 찾으면 amount_won=0, agency_data=true로 두세요
  — '부처 자료 요청'으로 남고, 값이 들어오면 다시 계산합니다. 공개 통계·공개 추계서에 있는 값을 요청으로 돌리지 마세요.
- amount_won>0이면 source(기관·문서명), quote(숫자가 적힌 문장 그대로), published_at(YYYY-MM-DD, 발의일 {cutoff} 이전),
  가능하면 url을 쓰세요. amount_year는 그 금액의 기준연도. 그 금액이 앞선 추계서가 인용한 부처 제출 실적(징수·집행 실적 등)이면
  agency_data=true로 둡니다 — 금액은 그대로 반영되고 '부처 확인 필요(최신 실적으로 갱신)'로 표시됩니다(부처가 실적을 고쳐 낸 사례가 있음).
- quantity: 증원 인원·품목 수·기구 수처럼 곱할 수량(없으면 1). ratio: 세입 비율·지원율 차이처럼 곱할 비율(없으면 1).
- multipliers: 산식이 '대상 인원 × 이용 횟수 × 단가'처럼 여러 칸의 곱이면, 단가(amount_won) 말고 나머지 칸을 하나씩 적습니다
  (없으면 빈 배열). 칸마다 name, value(기준연도 값), unit, base_year(그 값의 기준연도), growth_rate(그 칸만 해마다 느는 율 —
  대상 인원의 최근 연평균 증가율처럼; 고정이면 0), growth_why(율의 출처), ledger_id(원장 후보에서 골랐으면 그 id, 아니면 ""),
  source·quote(값이 적힌 자료와 문장 그대로), agency_data(부처가 낸 자료나 그런 값을 쓴 선례에서 가져온 값이면 true —
  금액에는 쓰되 '부처 확인 필요'로 표시됩니다). 값을 찾지 못한 칸(부처만 아는 처리 건수·대상 인원 등)도 산식에서 지우지 않습니다:
  그 칸을 value=0, agency_data=true, ledger_id="", source에 필요한 자료 이름(기관·자료)으로 남기면 금액은 0으로 계산되고 분석관이
  값을 넣는 순간 계산됩니다. 단가를 찾았으면 amount_won에 그대로 두세요(칸 하나를 몰라도 단가를 0으로 지우지 않음). 칸을 미리 곱해 quantity 하나로 뭉치지 마세요: 분석관이 칸별로 값을 확인하고 고칩니다.
  multipliers를 쓰면 quantity는 1로 두고, 단가의 증가율은 growth에, 칸의 증가율은 그 칸의 growth_rate에 따로 적습니다
  (인원 증가율과 단가 상승률을 하나로 합치지 않습니다). 코드가 연도 Y에 value × (1 + growth_rate)^(Y − base_year)를 곱합니다.
- growth: 물가(국회예산정책처 소비자물가 전망, 운영비·용역비의 기본) · 동결(법정 고정액) · 지정 증가율(공무원 보수 인상률처럼
  공개된 율 — growth_rate에 0.03처럼, growth_why에 출처). 공무원 인건비는 공무원임금 평균상승률을 씁니다. 민간 위원 회의참석수당·
  안건검토비는 동결입니다(정답지 수당 산식 423/423건이 추계기간 내내 단가 고정). 그 연도별 전망이 원장 후보에 있으면 growth_ledger_id에 그 행 id를 넣으세요 — 코드가 연도별 율을
  그대로 적용합니다(growth_rate는 첫해 율). 없으면 growth_ledger_id="".
- period_start·period_length: 이 의안의 추계기간 첫해(아래 시작연도 규칙대로, 부칙 시행일 기준)와 길이(보통 5, 존속기한·지원기한을
  늘리는 개정처럼 늘어난 기간 전체를 세는 경우만 그 길이). 위원회 계산 등 다른 단계도 이 기간을 그대로 씁니다.
  period_why에 부칙 문구와 적용한 규칙 줄.
- years: 비용이 드는 회계연도 — 추계기간 안의 해만. 상시 비용은 추계기간 5년,
  존속기한·조사기간이 끝나면 그 해까지만, 일회성은 그 해만. 기한이 '시행 후 ○년까지'여도 추계기간 첫해보다 앞선 해에는 넣지 않습니다.
  years_why에 부칙 시행일과 연도 규칙을 적용한 이유.
- national_share: 국가 부담 비율(국가 사업 1.0).
- 위원회·협의체 요인은 조직이 붙는지로 나눕니다(정답지 위원회 카드 694장 집계).
  · 사무처·사무국·사무기구·지원단·조사관·상임위원을 두는 기구(진상규명·조사위원회, 중앙행정기관형 위원회 등)는 여기서 다룹니다
    — 정답지 169장 중 154장이 수당이 아니라 총액형. 같은 업무를 했던 과거·현행 기구가 있으면 그 결산 연평균(인건비·운영비 각각,
    사무국 인건비 포함), 없으면 규모가 비슷한 기구(단일 사건이면 단일 사건 기구)의 예산·정원 비율, 그래도 없으면 정원 × 직급별 보수.
    인건비는 공무원임금 평균상승률, 운영비는 물가. 공개 자료가 없으면 amount_won=0, agency_data=true. 그 기구의 비상임위원 수당은
    결산에 들어 있으면 따로 쌓지 않습니다.
    정원·직급이 하위법령 위임이어도 원장 후보에 같은 부처(또는 같은 형태) 기존 위원회 사무기구·사무처의 운영예산·정원이 있으면
    그 값을 준용해 금액을 냅니다 — '정원 × 보수'의 정원을 0(부처 자료)으로 비워 미산출로 두는 것은 준용할 운영예산도 정원 사례도
    후보에 없을 때만입니다. 준용한 기구와 다른 점(상임 위원장 유무, 임차료·민간위탁 사업 제외 등)은 그 항목만 빼고 why에 적습니다.
  · 이미 같은 기구가 운영됐거나(훈령·과거 기수·다른 지역의 같은 지원위원회) 그 운영비가 공개돼 있으면 여기서 그 평균 운영비로 다룹니다.
  · 회의만 하는 심의·자문·추천위원회(조직 없음), 정수 확대, 시·도 단위 확대는 여기서 다루지 말고 not_estimated에
    '위원회 수당 산식으로 추계'라고 적으세요 — 정답지 525장 중 408장이 위원 수 × 회의 횟수 × 수당(위원회 계산기가 합니다).
- study — 계획 수립·통계 작성 용역은 사례 하나를 고르지 말고 가장 비슷한 사례 여러 건의 평균을 씁니다(국회예산정책처 방식):
  · "계획 수립 용역": 기본계획·종합계획·발전계획 수립 연구용역. 가장 비슷한 4건을 analogs에.
  · "통계·실태조사 용역": 통계 작성·실태조사(의무·재량, 대통령령 위임이어도). 가장 비슷한 2건을 analogs에.
    주기가 법에 없으면 5년에 한 번으로 보고 years에 첫해 한 해만. 주기가 있으면 그 주기대로.
  · 그 밖의 항목은 "해당없음"이고 analogs는 [].
  analogs 각각에 근거를 반드시 적습니다: 원장 후보면 ledger_id와 그 행 금액(원), 아니면 source·quote(금액이 적힌 문장)·url·
  published_at(발의일 이전). spent_year에 그 사례 금액이 쓰인 사업연도(인용 문장·사례표에 적힌 연도, 예: '연구 2,700만원(2020년)' → 2020;
  원장 행이면 0으로 두면 행의 기준연도를 씀; 정말 모르면 0). why_similar에 왜 가장 비슷한지(같은 부처·같은 종류의 계획·같은 분야 조사). 
  비슷함의 순서: ① 계획·조사의 내용 분야가 같은 것(교육 계획이면 교육 분야 기본계획 용역, 복지 조사면 복지 분야 실태조사)
  ② 그다음이 같은 소관 부처 ③ 선례 의안이 쓴 사례는 분야·부처가 이 의안과 같을 때만 그대로 따릅니다. 선례가 다른 부처 용역을
  썼고 후보에 이 의안과 같은 분야의 용역이 있으면 같은 분야 것을 고르세요. 같은 분야 사례가 정한 건수보다 적으면 분야가 다른
  사례로 채우지 말고 있는 건수만 넣습니다(1건이어도 됨).
  예외: 같은 제도를 다룬 앞선 의안(같은 주제 선례) 회답들이 같은 사례 묶음을 되풀이해 썼으면(2건 이상) 그 묶음은 부처가 제출한
  사례라서, 분야가 달라도 그 묶음 그대로(같은 사례, 같은 평균) 씁니다 — 국회예산정책처는 같은 주제 앞선 회답 10건이 쓴 두 사례
  평균을 다음 회답에도 그대로 썼다. 이때 analogs에는 그 선례가 인용한 사례를 source·quote로 넣고 why_similar에 '같은 주제 선례 묶음'이라고 적습니다.
  amount_won은 코드가 analogs 평균으로 덮어씁니다. 평균의 기준연도는 사례의 마지막 연도(원장 행의 기준연도)이고, 2025년 하반기
  이후 회답 대부분(22건 중 19건)은 그 해부터 계상 연도까지 물가를 붙였습니다 — 기본은 growth=물가. 가장 비슷한 선례가 평균을
  물가 없이 그대로 썼으면 growth=동결로 두고 why에 그 선례를 적습니다.
  영역·분야를 나눠 따로 조사하라고 본문이 나열하면 quantity = 영역 수.
- side_costs: 추계하는 요인마다 아래 딸린 비용 3가지를 하나씩 검토해 적습니다 — 정보시스템 구축·유지, 사무공간(임차·시설공사),
  집기·자산취득. 필요하면 included=true로 두고 items에 별도 항목(일회성은 첫해만, 시스템 유지비는 무상 하자보수 1년 뒤부터)을 만드세요.
  필요 없으면 included=false와 이유(예: 회의만 하는 위원회라 기존 회의실 사용). 부처 의견·과거 추계서에 그 비용이 있으면 넣습니다.
- revenue: 방법 결정표에서 '세수 효과(감면·세율 변화)'인 기구의 항목만 true(재정수입 감소). 나머지 지출 항목은 false.
  세수 효과 항목의 basis는 '감면 실적'(조세지출 실적에서), '앞선 추계서 세수효과'(같은 조의 앞선 추계서 결과표 값),
  '과세 대상 규모 × 세율·한도'(대상 대수·금액에 감면율·한도를 곱함) 중 하나.
  세수 효과 항목은 국회예산정책처 세법 추계 방식대로 잡습니다:
  · amount_won = 그 감면 항목의 연간 감면액(조세지출 실적: 「조세지출예산서」·「국세통계연보」·「지방세통계」·부처 제출 실적,
    같은 조문을 다룬 이전 추계서가 인용한 실적 — 원장의 '조세지출 실적' 행). 기본은 최근 3~5년(마지막 해는 전망·잠정치) 연평균을
    유지(growth=동결). 원장 실적 행에 'YYYY~YYYY 평균' 칸이 있으면 그 값을 쓰고 기간을 why에 적습니다. 해마다 증감이
    들쭉날쭉하면 더 긴 기간 평균, 실적이 뚜렷하게 늘면 최근 실적 × 관련 지표 증가율(설비투자 증감률·명목GDP 성장률·명목임금상승률
    — growth=지정 증가율, 출처). amount_year = 그 실적의 귀속연도. 억원이면 × 100,000,000으로 원 단위.
  · 아래 '같은 주제 이전 추계서'에 같은 조의 '결과표(억원)' 줄이 있으면 겹치는 연도는 그 연도별 값을 그대로 씁니다(항목을 연도별로
    나누거나 amount_year=첫 연도 + 그 추계서의 증감 가정으로 growth; source=그 추계서, published_at=그 회답일, quote=그 줄의 숫자).
    겹치지 않는 뒤 연도는 그 추계서가 밝힌 증감 가정(최근 5년 연평균 감소율 유지 등)으로 이어 늘립니다.
  · 기한 연장은 현행 일몰 뒤 늘어나는 귀속연도만큼만, 신설·확대·율 변경은 시행 후 5개 연도, 일몰 삭제만 있으면 현행 일몰 다음
    5개 연도(율 변경과 함께면 시행 연도부터 5년 — 추계기간을 늘리지 않음). 공제율·한도 상향은 늘어나는 몫만
    (현행 감면액 × (새 공제율 − 현행 공제율) / 현행 공제율을 ratio로, 또는 side=개정안·현행 두 줄).
  · years는 징수 기준(세금이 실제 걷히는 해): 소득세(종합소득·연말정산)·법인세는 귀속연도 t의 감면이 t+1년에 세수에 반영
    (법인세 중간예납을 반영하면 첫해에 일부), 원천징수분·개별소비세·관세·취득세 등 지방세는 대개 같은 해, 일반과세자 부가가치세는
    분기 신고라 당해 귀속분 3/4은 같은 해·1/4은 다음 해(ratio 0.75·0.25 두 줄).
    period_start·period_length도 이 징수 연도로(기한 연장이면 늘어난 연도 수). years_why에 귀속→징수 변환을 적습니다.
  · 농어촌특별세 상쇄(multipliers '농어촌특별세 상쇄' value=0.8)는 감면받은 법인세·소득세의 20%를 농어촌특별세로 걷는 세액공제·감면
    (통합투자세액공제 등)에서, 같은 감면을 다룬 앞선 추계서가 그렇게 했을 때만 넣습니다. 비과세·소득공제, 농어업인·농어가 저축 등
    농어촌특별세 비과세 대상 감면, 지방세는 넣지 않습니다(세법 추계서 대부분은 감면액 그대로 냅니다).
  · 지방세 감면은 national_share=0, 국세는 1, 부가가치세는 0.747(지방소비세 25.3%). 납세자 행태 변화는 고려하지 않는다고 why에 적습니다.
  · 세수 효과만 있는 요인은 side_costs(시스템·공간·집기)를 적지 않아도 됩니다.
- 기준 금액도 규모도 가늠할 근거가 전혀 없는 요인은 not_estimated에 이유와 함께.

의안: {bill_no} · 발의일 {cutoff}

=== 추계기간 시작연도 규칙 ===
{years_rule}

=== 재정수반요인 ===
{factors}

=== 기준정보 원장 후보(발의일 이전 공개 자료만 · 코드 검색 + AI 재검색) ===
{ledger}

=== 같은 주제 이전 추계서가 쓴 전제(참고) ===
{twins}
(이전 추계서가 고른 기준 사업·산식 구조는 따르되, 그 기준 사업의 더 최근 연도 예산·실적이 위 원장 후보에 있으면 최근 값으로 바꿉니다 — 같은 주제 회답도 기준 사업은 유지하고 기준 연도 예산을 새로 받아 갱신한 사례가 있음)

=== 의안 조문 ===
{operative}
"""


def prompt(bill_no: str, cutoff: str, factors: list[dict], operative: str, twins: str = "", ledger: str = "") -> str:
    shown = "\n".join(f"- {f['clause_id']} {f.get('title', '')}: {f.get('content', '')} "
                      f"(유형 {f.get('cost_type', '')}, 판단 이유: {f.get('reason', '')})" for f in factors)
    from backend.nabo_style import guides
    return PROMPT.format(bill_no=bill_no, cutoff=cutoff, factors=shown, twins=twins or "(없음)", ledger=ledger or "(없음)",
                         operative=operative[:40000], years_rule=guides.strip_bills(guides._load("committee")["formula"]["years"]))


def _row_numbers(row: dict) -> list[float]:
    """행 값의 숫자 전부 — 연도별·항목별로 중첩된 값({"요율(%)": {"2027": 11.749, …}})도 펼친다."""
    def walk(v):
        if isinstance(v, bool):
            return []
        if isinstance(v, (int, float)):
            return [float(v)]
        if isinstance(v, dict):
            return [x for y in v.values() for x in walk(y)]
        if isinstance(v, (list, tuple)):
            return [x for y in v for x in walk(y)]
        return []
    return walk(row.get("value"))


def _pct_keys(v) -> bool:
    if isinstance(v, dict):
        return any("%" in str(k) or "율" in str(k) or "비중" in str(k) or _pct_keys(x) for k, x in v.items())
    return isinstance(v, (list, tuple)) and any(_pct_keys(x) for x in v)


def _in_row(row: dict, won: float) -> bool:
    """The amount is one of the row's numbers in some unit (원·천원·만원·백만원·억원)."""
    return any(abs(x * scale - won) <= max(1, won * 0.005) for x in _row_numbers(row) for scale in (1, 1e3, 1e4, 1e6, 1e8))


def _in_row_mult(row: dict, v: float) -> bool:
    """곱하는 칸 값이 원장 행의 숫자와 같은지 — 비율 칸은 % 행(72.1)을 소수(0.721)로 넣어도 같은 값으로 본다.
    100%를 넘는 비중(인건비 대비 기본경비 102.8% → 1.028)도 같다."""
    if _in_row(row, v):
        return True
    pct = "%" in (row.get("unit") or "") or "율" in (row.get("name") or "") or "비중" in (row.get("name") or "") \
        or _pct_keys(row.get("value"))
    return pct and 0 < v <= 10 and any(abs(x / 100 - v) <= max(1e-6, v * 0.005) for x in _row_numbers(row))


def _base_text(it: dict) -> str:
    """카드 설명 첫 줄: 세수 효과는 세법 추계서처럼 '기준 감면액 127억원(2024년)', 지출은 원 단위 그대로."""
    if not it.get("revenue"):  # 1억원 이상은 본문 표기(2조원 · 52억 8,100만원) — 13자리 숫자는 읽히지 않는다
        from backend.nabo_style.report import _won_text
        return _won_text(it["amount_won"]) if it["amount_won"] >= 1e8 else f"{it['amount_won']:,.0f}원"
    eok = it["amount_won"] / 1e8
    return f"기준 감면액 {eok:,.1f}억원({it['amount_year']}년)" if eok < 10 else f"기준 감면액 {eok:,.0f}억원({it['amount_year']}년)"


def _flat(s: str) -> str:
    return re.sub(r"[\s·ㆍ\-–―]", "", s or "")


def normalize(ans: dict, factors: list[dict]) -> None:
    """프롬프트의 요인 목록은 '조문 제목'으로 보이므로 AI가 factor에 제목까지 붙여 적기도 한다 — 조문 번호만 남긴다."""
    ids = sorted({f["clause_id"] for f in factors}, key=len, reverse=True)
    for it in ans["items"] + ans.get("side_costs", []):
        if it["factor"] not in ids:
            it["factor"] = next((i for i in ids if it["factor"].startswith(i + " ")), it["factor"])


def check(ans: dict, factors: list[dict], cutoff: str, rows: dict | None = None, operative: str = "",
          bodies: list[dict] | None = None) -> list[str]:
    """`rows`: the ledger candidates shown to the model, by id — a ledger_id must be one of them.
    `operative`: the bill text — a 개정안/현행 line must quote it.
    `bodies`: 방법 결정표에서 이 단계로 보낸 기구(가이드북 경로) — 기구마다 항목이 있거나 not_estimated에 그 번호와
    이유가 있어야 한다. 조직이 붙은 기구를 어디로 보낼지는 그 표(AI 판단)가 정했으므로 '사무처' 글자 검사는 하지 않는다."""
    ids = {f["clause_id"] for f in factors}
    rows = rows or {}
    out = []
    sides: dict[str, set] = {}
    start, span = ans.get("period_start") or 0, max(1, ans.get("period_length") or 5)
    for it in ans["items"]:
        tag = f"{it['factor']} {it['name']}"
        side = it.get("side") or "증가분"
        sides.setdefault(it["factor"], set()).add(side)
        if side != "증가분":
            q = (it.get("side_quote") or "").strip()
            if len(_flat(q)) < 4:
                out.append(f"{tag}: side={side}이면 side_quote에 그 인원·비율·기간이 적힌 의안 문장이 필요")
            elif operative and _flat(q) not in _flat(operative):
                out.append(f"{tag}: side_quote가 의안 원문에 없음(대비표 문장이나 현행 조문 전문의 문장을 그대로)")
        lid, gid = (it.get("ledger_id") or "").strip(), (it.get("growth_ledger_id") or "").strip()
        if lid:
            if lid not in rows:
                out.append(f"{tag}: ledger_id {lid}는 원장 후보에 없음")
            elif it["amount_won"] > 0 and not _in_row(rows[lid], it["amount_won"]):
                out.append(f"{tag}: 금액 {it['amount_won']:,.0f}원이 원장 행 {lid}의 값과 다름(단위 환산 확인)")
        if gid and (gid not in rows or not _rates(rows[gid])):
            it["growth_ledger_id"] = ""  # 율 행이 아니면 버리고 growth 방식의 기본 전망을 쓴다(이 실수 하나로 설계 전체를 버리지 않음)
        if it["factor"] not in ids:
            out.append(f"{tag}: 요인 목록에 없는 조문")
        if not it["years"]:
            out.append(f"{tag}: years가 비어 있음")
        elif start and (off := [y for y in it["years"] if not 0 <= y - start < span]):
            out.append(f"{tag}: years {off}가 추계기간 {start}~{start + span - 1} 밖")
        if it["quantity"] <= 0 or it["ratio"] <= 0:
            out.append(f"{tag}: quantity·ratio는 0보다 커야 함(없으면 1)")
        mults = it.get("multipliers") or []
        if mults and it["quantity"] != 1:
            out.append(f"{tag}: multipliers를 쓰면 quantity는 1 — 같은 수량을 두 번 곱하지 않게")
        for m in mults:
            mt, mid = f"{tag} · 칸 '{m['name']}'", (m.get("ledger_id") or "").strip()
            unknown = m["value"] == 0 and m.get("agency_data") and not mid  # 부처만 아는 칸: 비워 두고 분석관이 채운다
            if m["value"] < 0 or (m["value"] == 0 and not unknown):
                out.append(f"{mt}: value는 0보다 커야 함 — 값을 모르는 칸은 지우지 말고 value=0, agency_data=true, ledger_id=\"\", "
                           "source에 필요한 부처 자료 이름을 적으세요(금액은 0으로 계산되고 분석관이 값을 넣으면 계산됩니다)")
            if unknown:
                if not m["source"].strip():
                    out.append(f"{mt}: 값을 모르는 칸은 source에 어느 기관의 어떤 자료가 필요한지 적으세요")
                continue
            if not -0.2 < m["growth_rate"] < 0.2:
                out.append(f"{mt}: growth_rate는 -20%~20% 사이(0.0655처럼 소수로)")
            elif m["growth_rate"] and not (m["base_year"] and m["growth_why"].strip()):
                out.append(f"{mt}: 증가율을 쓰면 base_year와 growth_why(율의 출처)가 필요")
            if mid:
                if mid not in rows:
                    out.append(f"{mt}: ledger_id {mid}는 원장 후보에 없음")
                elif not _in_row_mult(rows[mid], m["value"]):
                    out.append(f"{mt}: 값 {m['value']:g}이 원장 행 {mid}의 값과 다름(% 행이면 소수로: 72.1% → 0.721)")
            elif not (m["source"].strip() and m["quote"].strip()):
                out.append(f"{mt}: 원장 행이 아니면 source와 quote(값이 적힌 문장 그대로)가 필요")
        if it["amount_won"] > 0 and not (lid and lid in rows) and not STUDY.get(it.get("study") or "해당없음"):
            if not it["source"].strip() or not (it["quote"].strip() or it["url"].strip()):
                out.append(f"{tag}: 금액에 출처와 인용문(또는 url)이 없음 — 못 찾았으면 0으로 두고 부처 자료로 요청")
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", it["published_at"] or "") or it["published_at"] > cutoff:
                out.append(f"{tag}: published_at이 없거나 발의일 이후")
            elif it["quote"].strip() and not _number_in(it["quote"], it["amount_won"]):
                out.append(f"{tag}: 인용문에 금액 {it['amount_won']:,.0f}원이 보이지 않음(단위 환산이면 quote에 원래 숫자와 단위를 그대로)")
        lo, hi = (-0.5, 0.5) if it.get("revenue") else (0, 0.2)  # 감면 실적 추세는 줄기도 하고(−9.9%) 빠르게 늘기도 한다
        if it["growth"] == "지정 증가율" and not gid and not (lo < it["growth_rate"] < hi and it["growth_rate"] and it["growth_why"].strip()):
            out.append(f"{tag}: 지정 증가율은 {lo:.0%}~{hi:.0%} 사이(0이 아닌) 값과 출처가 필요")
    checked = {(c["factor"], c["item"]) for c in ans.get("side_costs", [])}
    taxed = {it["factor"] for it in ans["items"] if it.get("revenue")}
    spent = {it["factor"] for it in ans["items"] if not it.get("revenue")}
    for fid in sorted({it["factor"] for it in ans["items"] if it["factor"] in ids} - (taxed - spent)):  # 세수 효과만인 요인은 딸린 비용 검토 없음
        miss = [c for c in SIDE_COSTS if (fid, c) not in checked]
        if miss:
            out.append(f"{fid}: side_costs에 {', '.join(miss)} 검토가 없음(넣을지·뺄지와 이유)")
    for fid, ss in sides.items():
        if ("개정안" in ss) != ("현행" in ss):
            out.append(f"{fid}: 개정안 항목과 현행 항목은 짝으로 — 한쪽만 있음(현행 비용이 없으면 둘 다 '증가분'으로)")
    out += _check_studies(ans, rows, cutoff, exact=bodies is None)
    if bodies is not None:
        tax = {b["id"] for b in bodies if b.get("method") == TAX}
        for it in ans["items"]:
            if it.get("body_id") in tax and not it.get("revenue"):
                out.append(f"{it['factor']} {it['name']}: 세수 효과 기구의 항목은 revenue=true")
            elif it.get("revenue") and it.get("body_id") not in tax:
                out.append(f"{it['factor']} {it['name']}: revenue=true는 세수 효과 기구의 항목에만")
        want = {b["id"] for b in bodies}
        got = {it.get("body_id", "") for it in ans["items"]}
        skipped = {i for i in want for n in ans["not_estimated"] if i in re.findall(r"B\d+", n["item"])}
        out += [f"방법 결정표의 기구 {i}가 items(body_id)에도 not_estimated('{i} …')에도 없음" for i in sorted(want - got - skipped)]
        out += [f"body_id '{i}'는 이 단계의 방법 결정표에 없음 — 표의 기구만, 번호 그대로" for i in sorted(got - want)]
    org = re.compile(r"사무처|사무국|사무기구|지원단|조사관|상임위원")
    for f in (factors if bodies is None else []):
        deferred = [n for n in ans["not_estimated"] if f["clause_id"] in n["item"] and "수당" in n["reason"]]
        if (f.get("cost_type") == "위원회·협의체" and deferred and f["clause_id"] not in {it["factor"] for it in ans["items"]}
                and org.search((f.get("title") or "") + (f.get("quote") or ""))):
            out.append(f"{f['clause_id']}: 사무처·사무국·상임위원이 붙은 기구는 수당 계산기로 넘기지 말고 여기서 과거·유사 기구 결산"
                       "(없으면 정원×보수)으로 다루세요 — 정답지 169건 중 154건")
    covered = {it["factor"] for it in ans["items"]} | {n["item"].split()[0] for n in ans["not_estimated"] if n["item"]}
    for f in factors:
        if f["clause_id"] not in covered and not any(f["clause_id"] in n["item"] for n in ans["not_estimated"]):
            out.append(f"{f['clause_id']}: items에도 not_estimated에도 없음")
    return out


def salvage(ans: dict, problems: list[str], factors: list[dict], cutoff: str, rows: dict | None = None,
            operative: str = "", bodies: list[dict] | None = None) -> tuple[dict, list[str]] | None:
    """다시 써도 검증을 못 넘은 설계에서 문제가 걸린 항목만 미산출(not_estimated)로 빼고 나머지는 살린다.
    남은 설계가 검증을 통과하면 (설계, 뺀 항목 이름들), 항목에 걸리지 않은 문제가 남으면 None."""
    tag = lambda it: f"{it['factor']} {it['name']}"
    bad = [it for it in ans["items"] if any(p.startswith(tag(it) + ":") or p.startswith(tag(it) + " ·") for p in problems)]
    # 개정안·현행 항목은 한 요인 안에서 서로 빼서 차이를 낸다: 한쪽 성분만 빠지면 부호가 뒤집히므로(2217209: 고소득 구간
    # 개정안 정액분만 빠져 세수 감소가 증가로 계산됨) 걸린 요인의 개정안·현행 항목은 모두 함께 뺀다
    paired = {it["factor"] for it in bad if (it.get("side") or "증가분") != "증가분"}
    bad += [it for it in ans["items"] if it["factor"] in paired and (it.get("side") or "증가분") != "증가분" and it not in bad]
    if not bad or len(bad) == len(ans["items"]):
        return None
    out = dict(ans, items=[it for it in ans["items"] if it not in bad], not_estimated=list(ans.get("not_estimated") or []))
    for it in bad:
        why = next((p for p in problems if p.startswith(tag(it))),
                   tag(it) + ": 같은 요인의 개정안·현행 성분이 검증을 못 넘어 차이를 낼 수 없음")
        out["not_estimated"].append(dict(item=f"{it['factor']} {it.get('body_id', '')} {it['name']}".replace("  ", " "),
                                         reason=f"근거 검증을 통과하지 못해 미산출 — 분석관 확인 필요({why[len(tag(it)):].lstrip(' :·')})"))
    if check(out, factors, cutoff, rows, operative, bodies=bodies):
        return None
    return out, [tag(it) for it in bad]


def _check_studies(ans: dict, rows: dict, cutoff: str, exact: bool = True) -> list[str]:
    """`exact=False`(가이드북 경로): 몇 건을 쓸지는 가이드북 절(가장 비슷한 1건, 소관 부처 최근 n건 평균 등)을 따르므로
    1~5건이면 된다."""
    out = []
    for it in ans["items"]:
        need = STUDY.get(it.get("study") or "해당없음", 0)
        tag = f"{it['factor']} {it['name']}"
        if not need:
            continue
        an = it.get("analogs") or []
        if exact and len(an) != need:
            out.append(f"{tag}: {it['study']}은 가장 비슷한 사례 {need}건의 평균을 씁니다 — analogs {len(an)}건")
        elif not exact and not 1 <= len(an) <= 5:
            out.append(f"{tag}: {it['study']}은 사례 1~5건(가이드북 절의 방법대로) — analogs {len(an)}건"
                       + (" · 같은 분야 사례가 없어 그 조사의 과거 집행액(부처 자료)을 기준으로 삼을 거면 study를 '해당없음'으로 두고 "
                          "값은 부처 자료 요청(0)으로 남깁니다" if not an else ""))
        for a in an:
            lid = (a.get("ledger_id") or "").strip()
            if a["amount_won"] <= 0:
                out.append(f"{tag}: 사례 '{a['name']}' 금액이 없음")
            elif lid:
                if lid not in rows:
                    out.append(f"{tag}: 사례 '{a['name']}' ledger_id {lid}는 원장 후보에 없음")
                elif not _in_row(rows[lid], a["amount_won"]):
                    out.append(f"{tag}: 사례 '{a['name']}' 금액이 원장 행 {lid} 값과 다름")
            else:
                if not a["source"].strip() or not (a["quote"].strip() or a["url"].strip()):
                    out.append(f"{tag}: 사례 '{a['name']}'에 출처와 인용문(또는 url)이 없음")
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a["published_at"] or "") or a["published_at"] > cutoff:
                    out.append(f"{tag}: 사례 '{a['name']}' published_at이 없거나 발의일 이후")
                elif a["quote"].strip() and not _number_in(a["quote"], a["amount_won"]):
                    out.append(f"{tag}: 사례 '{a['name']}' 인용문에 금액이 보이지 않음")
            if not a["why_similar"].strip():
                out.append(f"{tag}: 사례 '{a['name']}'가 왜 비슷한지(why_similar)가 비어 있음")
        # 가이드북 경로는 주기·회차를 가이드북 절과 방법 결정표가 정한다(3년 주기·5년 주기 회차를 여기서 지우지 않음)
        if exact and it["study"] == "통계·실태조사 용역" and len(set(it["years"])) != 1:
            out.append(f"{tag}: 통계·실태조사는 5년에 한 번 — years에 한 해만(법에 주기가 있으면 그 주기 안의 해들)")
    return out


def apply_studies(ans: dict, rows: dict | None = None) -> None:
    """After check: a study item's amount is the plain average of its analogs. Its base year is the latest case year
    (NABO: '평균금액을 2023년 발생금액으로 가정하고 물가 적용'): a ledger row's price year, else the spending year the AI
    read from the quote (spent_year), else for an analog quoted from a document the year it was published (the amount
    cannot be newer than its source). An analog with neither keeps
    the first payment year, so growth=물가 adds nothing it cannot date."""
    rows = rows or {}
    for it in ans["items"]:
        an = [a for a in it.get("analogs") or [] if a["amount_won"] > 0]
        if STUDY.get(it.get("study") or "해당없음") and an:
            it["amount_won"] = sum(a["amount_won"] for a in an) / len(an)
            # 원장 후보 행은 사례 단가의 가격 기준연도를 reference_year로 싣는다(ledger.analog_rows)
            def _year(a: dict):
                r = rows.get((a.get("ledger_id") or "").strip()) or {}
                y = r.get("price_year") or r.get("reference_year")
                if isinstance(y, int):
                    return y
                if isinstance(a.get("spent_year"), int) and 1990 < a["spent_year"] < 2100:
                    return a["spent_year"]  # 사례표의 사업연도(AI가 인용 문장에서 읽음)
                m = re.match(r"(\d{4})-", a.get("published_at") or "")
                return int(m.group(1)) if m and not (a.get("ledger_id") or "").strip() else None
            dated = [_year(a) for a in an]
            first = min(it["years"]) if it["years"] else it["amount_year"]
            it["amount_year"] = min(max(dated), first) if all(isinstance(y, int) for y in dated) else first
            it["source"] = " / ".join(f"{a['name']} {a['amount_won'] / 1e6:,.0f}백만원({a.get('source') or a.get('ledger_id')})" for a in an)
            it["quote"] = f"유사 {len(an)}건 평균: " + " · ".join(a["why_similar"] for a in an)
            it["published_at"] = max((a.get("published_at") or "") for a in an) or it["published_at"]


_BIG = {"조": 1e12, "억": 1e8, "만": 1e4}
_SMALL = {"천": 1e3, "백": 1e2}


def korean_amounts(text: str) -> list[float]:
    """Amounts written with Korean units, spaces removed: '1조1,291억' → 1.1291e12, '1천575만' → 1.575e7, '3억5천만' → 3.5e8.
    천·백 multiply inside a 만·억·조 group; a run must start with a digit."""
    out = []
    for run in re.finditer(r"\d[\d,]*(?:\.\d+)?[조억천백만](?:(?:\d[\d,]*(?:\.\d+)?)?[조억천백만])*", text):
        total = group = 0.0
        for num, unit in re.findall(r"(\d[\d,]*(?:\.\d+)?)?([조억천백만])", run.group(0)):
            v = float(num.replace(",", "")) if num else None
            if unit in _SMALL:
                group += (1 if v is None else v) * _SMALL[unit]
            else:
                total += (group + (v or 0)) * _BIG[unit]
                group = 0.0
        out.append(total + group)
    return out


def _number_in(quote: str, won: float) -> bool:
    """The quoted sentence shows the amount in some unit (원·천원·백만원·억원·만원)."""
    flat = quote.replace(" ", "")
    near = lambda v: abs(v - won) <= max(1, won * 0.005)
    # 한글 단위가 섞인 금액: '1 조 1,291억원', '10.6조원', '3억 2,000만원'(2200134), '1천 575만원'·'2천만원'(2217209 법 조문 상수)
    if any(near(v) for v in korean_amounts(flat)):
        return True
    # 표 칸은 공백으로 나뉜다('52 4,315'): 공백을 지우면 옆 칸 숫자와 붙으므로 칸 단위 숫자도 함께 본다
    tokens = re.findall(r"\d[\d,]*(?:\.\d+)?", quote) + re.findall(r"\d[\d,]*(?:\.\d+)?", flat)
    for scale in (1, 1e3, 1e4, 1e6, 1e8):
        for token in tokens:
            try:
                if abs(float(token.replace(",", "")) * scale - won) <= max(1, won * 0.005):
                    return True
            except ValueError:
                continue
    return bool(support_amounts.won_list(quote) and won in support_amounts.won_list(quote))


def _rates(row: dict) -> dict[int, float]:
    """A yearly % series ({'2025': 1.9, ...}) as {year: rate}; {} when the row is not one."""
    v = row.get("value")
    if not isinstance(v, dict) or "%" not in (row.get("unit") or ""):
        return {}
    out = {int(k): float(x) / 100 for k, x in v.items() if str(k).isdigit() and isinstance(x, (int, float))}
    return out if out and all(-0.2 < r < 0.2 for r in out.values()) else {}


def attach_rows(ans: dict, rows: dict) -> None:
    """After check: copy the cited row's provenance and yearly growth rates onto each item (compute reads only the item)."""
    for it in ans["items"]:
        for a in it.get("analogs") or []:
            row = rows.get((a.get("ledger_id") or "").strip())
            if row:
                a["source"] = a["source"] or f"{row.get('publisher', '')} — {row.get('document', '')}".strip(" —")
                a["published_at"] = row["published_at"]
        row = rows.get((it.get("ledger_id") or "").strip())
        if row:
            it["source"] = f"{row.get('publisher', '')} — {row.get('document', '')}".strip(" —")
            it["quote"] = it["quote"] or row.get("quote") or row.get("locator", "")
            it["published_at"] = row["published_at"]
        g = rows.get((it.get("growth_ledger_id") or "").strip())
        if g and it["growth"] == "지정 증가율":
            it["_rates"] = {str(y): r for y, r in _rates(g).items()}
            it["growth_why"] = f"{g['name']} ({g.get('publisher', '')}, 원장 {g['id']})"


def _grow(it: dict, cutoff: str, bill_no: str) -> tuple[dict[str, float], str]:
    years = sorted(set(it["years"]))
    base = it["amount_won"] * it["quantity"] * it["ratio"]
    if it["growth"] == "동결":
        return {str(y): base for y in years}, "금액 동결"
    if it["growth"] == "지정 증가율" and it.get("_rates"):
        # yearly published rates; a year past the series keeps its last rate
        y0, rates = it["amount_year"] or int(cutoff[:4]), {int(k): r for k, r in it["_rates"].items()}
        out, v = {}, base
        for y in range(y0 + 1, max(years) + 1):
            v *= 1 + rates.get(y, rates[max(k for k in rates if k <= y)] if any(k <= y for k in rates) else it["growth_rate"])
            out[y] = v
        return ({str(y): out.get(y, base) for y in years}, f"연도별 {it['growth_why']}")
    if it["growth"] == "지정 증가율":
        y0 = it["amount_year"] or int(cutoff[:4])
        return ({str(y): base * (1 + it["growth_rate"]) ** max(0, y - y0) for y in years},
                f"연 {abs(it['growth_rate']):.1%} {'감소' if it['growth_rate'] < 0 else '증가'}({it['growth_why']})")
    # 물가: from the amount's base year up to each payment year, by NABO's CPI forecast
    y0 = it["amount_year"] or int(cutoff[:4])
    span = list(range(y0 + 1, max(years) + 1))
    if not span:
        return {str(y): base for y in years}, "기준연도 = 지급연도"
    grown, note = support_amounts.grow_by_cpi(base, span, cutoff, bill_no)
    return {str(y): (grown.get(str(y), base)) for y in years}, note


def _mult(mults: list[dict], year: int) -> float:
    """곱하는 칸들의 그 해 값: 칸마다 value × (1 + growth_rate)^(year − base_year)."""
    out = 1.0
    for m in mults:
        out *= m["value"] * (1 + m["growth_rate"]) ** (max(0, year - m["base_year"]) if m["growth_rate"] and m["base_year"] else 0)
    return out


def compute(ans: dict, factors: list[dict], bill_no: str, cutoff: str) -> dict:
    """Per-year cost of every item, its evidence card, and what still needs the ministry."""
    by_factor = {f["clause_id"]: f for f in factors}
    per_year: dict[str, float] = {}
    national: dict[str, float] = {}
    revenue: dict[str, float] = {}
    cards, requests = [], []
    for it in ans["items"]:
        if it["amount_won"] <= 0:
            f = by_factor.get(it["factor"], {})
            requests.append(dict(item=f"{it['name']} 기준 금액({it['basis']})", who=it["factor"], why=it["why"],
                                 kind="부처 자료 요청" if it["agency_data"] else "공개 자료 보강(원장·웹)", sign=1,
                                 title=f.get("title", "")))
            continue
        values, note = _grow(it, cutoff, bill_no)
        if it.get("agency_data"):  # 앞선 추계서가 인용한 부처 실적을 옮긴 기준 금액: 반영하되 최신 실적 확인을 요청한다
            f = by_factor.get(it["factor"], {})
            requests.append(dict(item=f"{it['name']} 기준 금액 {_base_text(it)}({it['amount_year']}년)", who=it["factor"],
                                 why=f"부처 자료(또는 그 값을 쓴 선례)에서 가져온 값으로 계산함 — 최신 실적 확인: {it['source']}",
                                 kind="부처 확인 필요(값은 반영됨)", sign=1, title=f.get("title", "")))
        sign = SIDES.get(it.get("side") or "증가분", 1)
        mults = it.get("multipliers") or []
        values = {y: v * sign * _mult(mults, int(y)) for y, v in values.items()}
        for m in mults:
            if not m["value"]:  # 값을 모르는 칸: 금액 0, 분석관이 채우면 계산된다
                requests.append(dict(item=f"{it['name']} — {m['name']}({m['unit']})", who=it["factor"],
                                     why=f"이 칸의 값이 없어 금액을 계산하지 못함 — 필요한 자료: {m['source']}",
                                     kind="부처 자료 요청", sign=1, title=by_factor.get(it["factor"], {}).get("title", "")))
            elif m.get("agency_data"):
                requests.append(dict(item=f"{it['name']} — {m['name']} {m['value']:g}{m['unit']}", who=it["factor"],
                                     why=f"부처 자료(또는 그 값을 쓴 선례)에서 가져온 값으로 계산함 — 최신 값 확인: {m['source']}",
                                     kind="부처 확인 필요(값은 반영됨)", sign=1, title=by_factor.get(it["factor"], {}).get("title", "")))
        for y, v in values.items():
            per_year[y] = per_year.get(y, 0) + v
            national[y] = national.get(y, 0) + v * it["national_share"]
            if it.get("revenue"):
                revenue[y] = revenue.get(y, 0) + v
        times = "".join(f" × {m['name']} {m['value']:g}{m['unit']}"
                        + (f"({m['base_year']}년 기준, 연 {m['growth_rate']:.2%} {m['growth_why']})" if m["growth_rate"] else "")
                        + ("[부처 확인 필요]" if m.get("agency_data") else "") for m in mults) + \
                (f" × {it['quantity']:g}({it['quantity_why']})" if it["quantity"] != 1 else "") + \
                (f" × {it['ratio']:g}({it['ratio_why']})" if it["ratio"] != 1 else "")
        side = it.get("side") or "증가분"
        cards.append(dict(variable=f"{it['name']} ({it['factor']}" + (f" · {side}" + (", 차감" if sign < 0 else "") if side != "증가분" else "")
                          + (" · 재정수입 감소" if it.get("revenue") else "") + ")", value={y: round(v) for y, v in values.items()},
                          unit="원", grade=f"{'세수 효과' if it.get('revenue') else '총액형'} · {it['basis']}",
                          source=f"{it['source']} (기준 {it['amount_year']}년, 공개 {it['published_at']})",
                          url=it["url"], quote=it["quote"] or None, alternatives=[], learned_from_answer=False,
                          note=" · ".join(x for x in (f"원장 {it['ledger_id']}" if it.get("ledger_id") else "",
                                                      f"의안: “{it['side_quote']}”" if it.get("side_quote") else "") if x),
                          why=f"{_base_text(it)}{times} · {note} · {it['years_why']} · {it['why']}"))
    return dict(per_year=per_year, national=national, revenue=revenue, evidence=cards, requests=requests,
                excluded=[dict(item=n["item"], reason=n["reason"]) for n in ans["not_estimated"]])


def merge(result: dict, lump: dict) -> None:
    """Add the lump-sum costs to every scenario of a calculator result (same years only, new years appended)."""
    for sc in result["scenarios"].values():
        for y, v in lump["per_year"].items():
            sc["per_year_won"][y] = sc["per_year_won"].get(y, 0) + v
        add, add_nat = sum(lump["per_year"].values()), sum(lump["national"].values())
        sc["total_won"] += add
        sc["national_won"] += add_nat
        sc["local_won"] += add - add_nat
        if lump.get("revenue"):  # 합계에 든 금액 중 재정수입 감소(세수 효과) 몫 — 초안이 지출과 나눠 적는다
            rp = sc.setdefault("revenue_per_year_won", {})
            for y, v in lump["revenue"].items():
                rp[y] = rp.get(y, 0) + v
            sc["revenue_won"] = sc.get("revenue_won", 0) + sum(lump["revenue"].values())
    result["evidence"] = result.get("evidence", []) + lump["evidence"]
    result["excluded"] = result.get("excluded", []) + lump["excluded"]


def empty_result(bill_no: str, cutoff: str, title: str) -> dict:
    return dict(bill_no=bill_no, cutoff=cutoff, title=title, evidence=[], clauses=[], excluded=[],
                scenarios={"기본": dict(per_year_won={}, total_won=0.0, national_won=0.0, local_won=0.0)})
