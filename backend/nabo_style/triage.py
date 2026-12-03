"""회답 유형 판정: 재정수반요인을 찾고 비용추계서 / 미첨부사유서 / 사유서 불필요를 가린다.

국회예산정책처의 실제 판단 순서(docs/nabo_style/NABO_PROCESS.md)를 따른다.
- AI는 조문을 읽고 요인별로 재정 효과·성격·추계 가능성을 판단한다.
- 코드는 인용문이 개정 조문 원문에 있는지, 판단끼리 모순이 없는지 확인하고,
  회답 유형은 요인별 판단을 규칙대로 합쳐서 코드가 정한다.
- 실무에서 1호(연평균 10억원 미만)는 드물다. 추계할 수 있으면 금액이 작아도 비용추계서를 쓴다
  (예: 2212761 통지 우편료 연평균 9,900만원도 추계서). 그래서 계산 결과로 1호를 자동 판정하지 않는다.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache

# 선례 의안의 판단을 가져다 쓰지 않는다(기본): 자동 뒤집기 12건 중 맞게 5·틀리게 5로 득실 0이었고, 제목 매칭이 엉뚱한
# 선례를 붙였다(2212323·2213352·2215510). 판단은 조문 자체와 일반 가이드·교훈으로. NABO_PRECEDENTS=1이면 예전 방식.
PRECEDENTS = os.environ.get("NABO_PRECEDENTS", "0") == "1"

EFFECTS = ["지출증가", "수입감소", "수입증가", "민간부담", "재정영향없음"]
NATURES = ["신규", "기존사업확대", "기존사업명문화"]
DECISIONS = ["추계", "1호", "2호", "3호", "기존사업명문화"]
REASONS = ["해당없음", "재량규정·수요불확실", "선언적·권고적", "하위법령위임", "유사사례·자료없음",
           "소액", "국가안보·군사기밀", "기존사업"]
COST_TYPES = ["현금지원금", "사회보험", "서비스·바우처", "사업·기관보조", "융자·이차보전", "보상·배상",
              "인력·기관신설", "위원회·협의체", "연구용역·실태조사", "정보시스템", "교육·홍보", "운영·기타경비",
              "시설·자산", "출연·출자", "조세감면", "세외수입", "기타"]
THREE = {"재량규정·수요불확실", "선언적·권고적", "하위법령위임", "유사사례·자료없음"}
FISCAL = {"지출증가", "수입감소"}
PENAL = re.compile(r"몰수|추징|벌금|징역")  # criminal penalties are never listed, even as revenue

S, B = {"type": "string"}, {"type": "boolean"}


def _enum(values: list[str]) -> dict:
    return {"type": "string", "enum": values}


def _obj(props: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


SCHEMA = _obj({
    "summary": S,
    "exempt": B,
    "exempt_reason": S,
    "factors": {"type": "array", "items": _obj({
        "clause_id": S, "title": S, "quote": S, "before": S, "change": S, "content": S,
        "effect": _enum(EFFECTS), "mandatory": B,
        "nature": _enum(NATURES), "existing_program": S,
        "cost_type": _enum(COST_TYPES),
        "decision": _enum(DECISIONS), "reason_type": _enum(REASONS), "reason": S, "basis": S, "explain": S,
        "agency_data": B,
    })},
})

PRECEDENT_SECTION = """=== 비슷한 조문에 대한 국회예산정책처의 실제 판단 (발의일 이전 회답, 22대) ===
[추계]=비용추계서에서 금액 추계 · [3호]·[1호]·[2호]=미첨부 근거 · [재정영향없음]=기존 인력·기존 사업으로 비용 없음
[같은 주제 이전 의안]=이름이 거의 같은 이전 법안의 모든 판단. 국회예산정책처는 같은 주제 법안을 같은 방식으로 판단하므로 가장 강한 근거입니다. 같은 조항이면 그 판단을 따르고, 다르게 판단하면 조문이 어떻게 달라졌는지 basis에 적으세요(예: 기존 계획이 이미 있다는 이유로 미대상).
[같은 계열 이전 의안]=이름은 다르지만 제안이유가 비슷한 이전 법안(예: 같은 사건의 다른 피해 지원법)의 모든 판단. 조문이 달라 그대로 따르지는 말고, 비슷한 성격의 조항(소액·한시 경비를 1호로 묶었는지, 핵심 지원을 3호로 봤는지 등)을 어떻게 처리했는지 참고하세요.
실무자처럼 선례를 먼저 봅니다: ① 같은 법·같은 조문 선례 → ② 같은 계열 이전 의안의 비슷한 조항 → ③ 일반 가이드·유형별 추계율 순.
선례가 '하위법령 위임'으로 3호였으면 그 선례가 위임한 항목(지급 시기·기한·일수·금액·대상)을 이번 법안이 법률에 직접 적었는지 먼저 봅니다 — 적었으면 그 선례를 따르지 말고 적힌 조건으로 추계합니다(예: 휴가 일수나 지급 기한을 대통령령에 맡긴 선례는 3호였어도, 이번 법안이 일수·기한을 법률에 적었으면 추계 — 약한 근거). 일부 항목(특정 대상의 인정 기준·절차 등)이 여전히 대통령령에 남아도, 지급이 일어나는 핵심 조건(기한 경과·대상)이 법률에 있으면 그 부분은 추계하고 위임된 부분만 추계 제외로 적습니다(일부추계). 필요한 실적(신청 건수·승인률·지급일수)이 부처 자료뿐이면 판단은 추계, agency_data=true로 둡니다.
선례는 다수결로 세지 말고, 이 조문과 가장 비슷한 의안 하나를 골라 하나하나 대조합니다: 바꾸는 내용(일수·금액·대상),
누가 돈을 내는지(국가·보험·사업주), 그 선례 이후 현행 조문이 바뀌었는지. 코드는 가장 비슷한 선례를 따르되,
[현행 조문 변경 전] 표시가 붙은 선례는 따르지 않습니다 — 그때와 지금 현행법이 달라 같은 개정이 다른 재정효과를 냅니다
(예: 보험이 휴가의 '최초 며칠'만 지급할 때는 휴가 일수를 늘려도 사업주 부담이라 재정영향없음이지만, 휴가 기간 전체를
지급하도록 바뀐 뒤에는 일수를 늘리면 추계). basis에 대조한 선례 의안번호와 같은 점·다른 점을 적으세요.
{precedents}
- 위 사례는 같은 유형 조문을 실무에서 어떻게 판단했는지 보여 줍니다. 조문 내용이 같은 성격이면 사례의 판단을 따르고,
  다르면(의무/재량, 대상 범위, 단가 근거 유무) 그 차이를 basis에 적으세요. 따른 사례가 있으면 basis에 (참고: 의안번호)를 붙이세요.
"""

PROMPT = """당신은 국회예산정책처 비용추계 담당자입니다. 아래 의안을 읽고 비용추계 회답 유형을 판단하기 위해 재정수반요인을 요인별로 분석하세요.
[담당자 작업 순서 — 모든 의안에 같은 순서로]
1 읽기: 개정 조문·제안이유·현행법. 무엇이 생기고, 무엇이 바뀌고, 무엇이 없어지는지(제안이유가 밝힌 폐지·통합 포함). 지급연도에 시행되는 법이 발의일 법과 다르면 그 법을 현행으로 봄.
2 요인·판단: 조문마다 추계 / 1·2·3호 / 재정영향없음. 금액·기준을 위임했거나 재량이어도 빌릴 근거(유사 법률 산식·유사 사례 금액·공개 계획액·과거 같은 기능 결산)가 있으면 추계(국회예산정책처 지급 조문 79/101).
3 선례: 가장 비슷한 선례 1건과 그 뒤 현행법 변경을 대조(다수결 아님).
4 전제: 추계기간, 물가·임금 전망, 빌린 금액의 비율·횟수 가정(근거 문장과 함께).
5 변수: 대상 × 단가 × 기간. 금액마다 자기 근거대로 연장(법률 고정액 동결 · 시행령으로 올려 온 금액은 과거 인상률 · 개정안이 물가 연동을 정하면 물가 전망 · 개정 금액이 고정이면 빼는 현행 금액도 동결). 감액 규정이 있으면 법정액 대신 실지급 평균.
6 자료 요청: 공개 자료(법령·공식 통계·예산서·선례)로 채울 수 있는 값은 직접 채움. 부처만 아는 값만 비워 두어 요청 — 공개 통계를 요청으로 넘기지 않음.
7 계산·결과: 코드가 계산하고 합계·전제를 점검.

판단 기준 (「의안의 비용추계 등에 관한 규칙」·「규정」, 2023.1 시행 서식)
- 재정수반요인: 국가·지방자치단체의 재정지출 순증가 또는 재정수입 순감소를 가져올 것으로 예상되는 요인.
  의무 규정, 재량('할 수 있다') 규정, 하위법령 위임으로 생기는 비용 모두 포함.
  법원·행정청·공공기관의 통지 의무 신설처럼 건수 통계가 있는 업무는 금액이 작아도 지출증가입니다(예: 통지 → 우편송달비).
- 재정 효과(effect)
  · 지출증가 / 수입감소: 재정수반요인.
  · 수입증가(과태료·부담금 신설 등), 민간부담(사업자·개인이 부담), 재정영향없음(절차·명칭·자격·벌칙 정비 등): 재정수반요인 아님.
- 성격(nature): 신규 / 기존사업확대(이미 하는 사업의 대상·금액 확대 → 순증분만 추계) /
  기존사업명문화(이미 예산으로 시행 중인 사업에 법적 근거만 마련 → existing_program에 사업명).
- 판단(decision)
  · 추계: 대상·단가·기간을 공식 통계나 선례로 합리적으로 정할 수 있음. 금액이 작아도 추계할 수 있으면 추계입니다.
  · 1호: 예상 비용이 연평균 10억원 미만(한시적 경비면 총 30억원 미만)이 명백하지만 건수·단가 자료로 정밀하게 추계하기도
    어려운 경우에만(실무에서 드묾). reason에 근거를 쓰고 숫자를 만들지 마세요.
  · 2호: 국가안전보장·군사기밀.
  · 3호: 기술적으로 추계 곤란. reason_type 중 하나 — 재량규정·수요불확실(신청·발생 건수를 합리적으로 예측할 수 없음),
    선언적·권고적, 하위법령위임(대상·규모를 시행령 등에 위임), 유사사례·자료없음.
  · 기존사업명문화: nature가 기존사업명문화일 때만.
- NABO는 불확실해도 가정을 세워 추계합니다. 3호는 규모를 가정할 근거 자체가 없을 때만 고르세요.
  · 재량 규정이라도 대상과 단가를 정할 수 있으면 추계(예: '지원할 수 있다'인 수당도 대상 인구 × 지급액).
  · 현금 지급의 대상 인구는 법이 정한 요건에 해당하는 사람 수를 그대로 씁니다(농어촌기본소득: 읍·면 거주자 전체,
    생활조정수당: 요건 해당자 8명). 신청률·수령률·실제 이용 비율 같은 비율은 기존 사업 실적이 있을 때만 곱하고,
    그 비율을 모른다는 이유로 3호로 하지 않습니다. 요건 해당자를 셀 통계(처분·등록·인정·발생 건수 등)가 있고
    금액을 법률 산식이나 비슷한 제도의 단가로 정할 수 있으면 추계입니다. 3호는 지급 사유가 언제 얼마나 생길지
    알 수 없거나(재난·사고가 나면 지급 등) 금액을 정할 기준이 전혀 없을 때입니다.
  · 지급수준이 시행령에 위임돼도 기존 사업 단가로 시나리오를 세움(예: 수당 승계 → 기존 수당의 100%·70% 두 경우).
  · 유사사례 단가(연구용역·위원회 수당·검사 수수료), 과거 실적 추세(검사·처분 건수), 기존 조세감면 실적(특례 기한 연장)을 씀.
  · 대상 지역·범위 확대는 확대된 대상 수 × 기존 지급 기준으로 추계.
- 단순 처리 업무(인가·등기·신고 접수·보고 접수·과태료 부과·처분 통보 등 기존 인력이 하는 절차)는 재정영향없음입니다.
- 일반회계가 기금에 보험료 수입의 일정 비율을 전입·부담하게 하거나 기금 사업의 재원을 일반회계로 바꾸는 조문은 국가 회계 간
  내부거래라 국가재정 지출 순증이 아니므로 재정영향없음(미대상, 「의안의 비용추계 등에 관한 규칙」 제2조)입니다.
  기금이 새로 지출하는 급여만 추계합니다(2202227·2202820 고용보험기금 국고부담).
  반면 새로 생기는 평가·점검·실태조사·심사(예: 갱신허가 때 시설·인력·운영실태 평가), 위원회 운영, 연구용역,
  시스템 구축, 건수를 셀 수 있는 통지·송달은 금액이 작아도 지출증가입니다.
- 정부·공공기관도 내는 부담금·보험료·사용료가 오르면 공공부문 부담분은 지출증가입니다(민간부담만이 아님).
- 벌칙·형벌(징역·벌금)의 신설·상향·문구 정비와 그에 딸린 몰수·추징은 재정수반요인이 아닙니다(수입 요인으로도 적지 않음).
  다만 벌금·과태료 조항을 삭제·폐지하거나 금액(상한)을 낮춰 세외수입이 줄면 수입감소로 적습니다(건수를 예측할 수 없으면 3호).
- 과태료·과징금·부담금·수수료 신설·인상은 effect=수입증가로 적습니다. 재정수입의 증가는 「의안의 비용추계 등에 관한 규칙」
  제2조에 따라 비용추계 대상이 아니라 금액을 내지 않습니다(decision='추계'로 두면 표에 '미대상(재정수입의 증가)'로 적힘,
  부과 건수를 예측할 수 없다는 사유로 적으려면 3호).
  국회예산정책처는 같은 법안에 지출 요인이 있으면 이런 수입 요인도 재정수반요인 표에 '×'로 함께 적습니다.
  수입 요인만 있는 법안은 재정수반요인이 없는 것으로 봅니다.
- 정부 출연금·보조금으로 운영되는 기관(한국소비자원 등 준정부기관)의 새 업무 비용은 지출증가로 봅니다.
  자체 수입으로 운영하는 공기업의 의무는 국고 지원을 정한 경우만 지출증가입니다.
- 새 위원회라도 기존 위원회·조직을 활용해 운영할 수 있으면 재정영향없음(미대상)입니다.
- 위원회·협의체 관행(국회예산정책처 추계서 약 300건에서 정리):
  · 같은 기능의 위원회가 이미 법령·훈령·예규로 예산을 받아 운영 중이면 순증분(위원 증원, 미설치 기관 신설, 서면→대면 등)만 추계.
    근거만 시행령·훈령에서 법률로 올리고 구성·횟수가 같으면 미대상(현행 규정 상향, 추가재정소요 없음).
    '현행법 관련 조문'에 없더라도 같은 기능의 훈령·예규 위원회가 있을 수 있으니 확인하고, 모르면 agency_data=true.
  · 수당은 민간·위촉·외부·비상임 위원만. 공무원·당연직은 소관 사무와 관련해 출석하면 지급하지 않음.
    다만 노조·단체가 추천한 공무원 대표 위원은 소관 사무 밖이라 지급 대상. 공무원만으로 구성된 협의체는 0원.
  · 실무·전문·분과위원회: 법안이 '둔다'이고 민간위원 구성을 추정할 수 있으면 본위원회와 같은 산식으로 추계,
    '둘 수 있다'이면서 구성을 대통령령에 위임하면 3호, 공무원 실무자로 구성되면 미대상.
  · 사무국은 정원·보수를 빌려올 비슷한 기관이 있을 때만 추계, 구성이 하위법령에 위임되면 3호. 지원단·추진단은 보통 3호.
  · 큰 현금급여 법안에 딸린 위원회·심의위원회 수당은 '국무총리실·시·도 기본경비로 충당 가능'으로 미대상인 경우가 많음.
- 국가·지자체 책무, 재원 확보 노력, 예산편성 반영, 임금·처우 개선 원칙 같은 일반조항은 금액을 추계하지 않습니다.
  구체 사업을 정한 조항이 따로 있으면 그 조항과 한 요인으로 묶고, 없으면 재정영향없음 또는 3호(선언적)로 둡니다.
- 의무 기본계획·종합계획은 보통 추계입니다('수립하여야' 조문 68건 중 54건): 유사 연구용역비를 수립 연도(5년 주기면 첫해)에 계상.
  같은 내용의 기존 계획이 이미 있거나 부처가 자체 수립한다고 확인된 경우(14%)만 미대상입니다.
  연도별 시행계획은 기본계획 용역을 바탕으로 부처가 자체 수립하므로 보통 미대상(51%)·3호(32%)이고 별도 추계는 드뭅니다(18%).
- 통계 작성·실태조사 조문은 의무('하여야')든 재량('할 수 있다')이든, 범위·방법을 대통령령에 맡겼든 추계합니다
  (cost_type 연구용역·실태조사): 가장 비슷한 조사 용역 2건의 평균을, 주기가 법에 없으면 5년에 한 번(첫해)으로 계상합니다.
  이미 하는 같은 조사로 대신할 수 있다는 근거(조사명·예산)가 있을 때만 미대상입니다. 3호로 두지 않습니다.
- 계획 수립 용역(기본계획·종합계획)은 가장 비슷한 계획 수립 용역 4건의 평균으로 계상합니다.
- 통계·실태조사가 아닌, 전문기관에 조사·연구를 '의뢰할 수 있다'는 재량 조문은 3호입니다(6/6).
- 보고서 작성·제출 조항(미래보고서, 연례보고서 등)은 기본계획 규칙을 적용하지 않습니다. 같은 종류 보고서의 작성·발간비 실적이 있을 때만 추계하고(진상조사 종합보고서 발간비 준용 등), 작성 방법·규모를 가늠할 근거가 없으면 3호입니다.
- 국민참여·공론화·의견수렴 절차를 의무로 두는 조항은 재정수반요인으로 적고 대개 3호입니다(82건 중 58건): 참여 규모·형태·횟수를 대통령령에 위임하면 추정 근거가 없습니다.
- 법인·단체·기관을 새로 두면 비슷한 기존 단체·기관의 인건비·운영비로 추계합니다(예: 보훈단체 신설).
  시·군·구 등 행정구역 신설은 증원 공무원·단체장·지방의원 인건비로 추계합니다.
- 국유재산을 특정 대상에 우선 매각·양여하거나 가격을 제한하면 재정수입 감소입니다.
- 대출·융자의 원금 상환 지원, 이자 지원, 금리 인하는 신청률(실제 대출을 받을 사람 비율), 1인당 대출액, 금리 중
  둘 이상이 법률에 정해지지 않으면 3호(재량규정·수요불확실)입니다(국회예산정책처 사례 9/9). 1인당 금액과 대상이 정해진
  현금 지급과 다릅니다. 기존 정책대출 실적으로 시나리오를 세우지 마세요.
- 기금을 설치·조성하는 조항은 재정수반요인으로 적고 대개 3호입니다(92건 중 79건). 재원 수단이라는 이유로 빼지 마세요.
- 지자체마다 집행 방식·계약·규모가 달라 전국 단위로 가정할 근거가 없는 부수 집행비용(지급 사무 보조인력,
  지자체별 홍보·안내, 시스템 수수료, 운영대행 등)은 3호(유사사례·자료없음)입니다. 법안이 단가·비율·인원을
  숫자로 정했거나 전국 공통 단가 근거가 있을 때만 추계합니다. 본 사업(지원금 원금 등)은 따로 추계합니다.
  예: 지원금·쿠폰을 지역사랑상품권·온누리상품권으로 주거나 상품권 운영을 지원하게 해서 늘어나는 발행·운영 부대비용
  (인쇄·카드·앱 수수료, 운영대행, 지급 보조인력 등)은 지자체마다 발행 방식·계약이 달라 규모를 예측할 수 없으므로
  3호(유사사례·자료없음)입니다. 지원금 원금만 추계합니다. 단, 법안이 할인율·수수료율·지원율을 숫자로 정하면
  기존 발행실적 × 그 비율로 추계합니다.
- 국가 목표·기준(감축목표, 기본계획 기준 등)을 바꿔 관련 재정사업 규모가 달라질 수 있으면 지출증가·3호(선언적)입니다.
- 비고의 의무/재량은 그 조의 중심 문장(본문)으로 정합니다. 각 호에 딸린 '둔다'·'하여야 한다'는 따지지 않습니다
  (예: "특례시의 장은 다음 각 호의 사무를 처리할 수 있다" → 재량규정, 각 호에 위원회를 두는 내용이 있어도 같음).
- 요인은 서식대로 '조·항 등별'로 적습니다. 같은 조라도 내용이 다른 항(예: ①항 위탁 신설, ⑤항 통지 대상 추가)은
  따로 적고, 한 사업을 이루는 항들(설치 의무 + 운영 위임 등)은 한 요인으로 묶어 그 핵심이 추계 불가면 전체를 3호로 봅니다.
- 법원·검사 등의 결정·처분에 따라 반복되는 법정 통지·송달은 기관 간이라도 우편송달(1건당 약 5천원) 비용이 있는
  재정수반요인입니다(건수 통계가 있으면 추계, 없으면 3호). 전자 처리라고 가정하지 마세요.
  반면 수사·조사 과정에서 당사자에게 사실을 알려주는 개별 안내는 일상 업무로 보아 재정수반요인으로 적지 않습니다.
- 판단 순서(국회예산정책처 담당자 순서):
  1) 국가·지자체 비용이 생기나?
  2) 대상·범위·사양·단가를 정할 전제가 법률에 있나, 하위법령에 맡겼나?
  3) 아래 '현행법 관련 조문'에 같은 기능의 기존 제도가 있나?
     · 이미 같은 의무가 있거나 '할 수 있다'를 '하여야 한다'로 바꾸는 것뿐이면 이미 시행 중일 가능성 → 재정영향없음(실시중) 검토
     · 기존 제도와 겹쳐 순증분을 구분할 수 없으면 3호(예: 기존 정보통신망이 있는데 새 통합시스템 구축)
  4) 계산할 단가 근거(유사사례·공식 통계·실적)가 있나? 있으면 추계, 없으면 3호.
- 아래 '후보 조문'은 코드가 찾은 것입니다. 후보마다 factors에 한 항목씩 빠짐없이 적으세요(clause_id에 그 조 번호 포함).
  재정수반요인이 아니면 effect를 재정영향없음·민간부담 중 하나로, decision을 '추계', reason_type을 '해당없음'으로 둡니다.
  과태료·부담금 같은 수입증가는 아래 수입 요인 지침대로 decision(대개 3호)과 사유를 적습니다 — 회답 유형은 지출 요인만으로 정해집니다.
  · 책무·노력·시책 마련 규정은 아래 '유형별 판단 가이드'의 책무 조항 가이드를 따릅니다(금액은 내지 않고, 표 기재는 소관위 관행).
  · 특례(예비타당성조사 면제, 재산 평가·양여 특례 등)도 재정수반요인으로 적고 대개 3호입니다.
  · 후보에 없는 조문도 재정수반요인이면 추가하세요(적용예외에서 국가·공공기관을 빼는 문구 수정 등).

작성 규칙
- 제안이유가 아니라 '법률 제 호' 이후의 개정 조문(본문·부칙)을 근거로 합니다.
- clause_id는 '안 제5조제1항', '안 제12조', '부칙 제2조'처럼, title은 조제목(괄호 안).
- quote는 의안 원문에 글자 그대로 있는 문장만 복사(띄어쓰기만 허용, 20~150자). 개정 후 문장을 합쳐 지어내지 마세요.
  · 제정안·새로 넣는 조: 그 조문 문장.
  · 일부개정으로 바뀌는 조: 개정 지시문(예: 제46조제1항 중 “16인이상22인”을 “22인이상30인”으로) 또는 새로 넣는 항·호 문장.
- before: 바뀌기 전 현행 문장을 글자 그대로(발의일 당시 현행법 또는 신·구조문대비표의 현행 칸). 여러 문장이면 " / "로 구분.
  대비표에서 쪽 넘김이나 개정안 칸 때문에 현행 문장이 끊겨 보이면 끊긴 자리에서 " / "로 나눠 적습니다.
  새로 생기는 조·항·호면 "신설".
- change: 현행 → 개정 차이 한 줄(예: "위원 16~22인 → 22~30인, 4호 장기요양요원 대표 추가"). 제정안이면 "제정".
- content는 주요내용 한 문장.
- reason은 추계서 비고(추계 미실시 사유)·추계 전제에 그대로 실을 문장으로, 국회예산정책처 문체로 씁니다
  (예: "추가될 특례사무를 처리하기 위해 추진될 신규 사업의 내용 및 범위를 예측하기 곤란함",
  "제주특별자치도 지원위원회 사례 등을 참고하여 추계"). 추계율·건수 같은 통계, 참고 의안번호, 판단 과정은 쓰지 않습니다.
- basis는 그렇게 판단한 내부 근거: 적용한 가이드·실무 규칙, 따른 사례 의안번호, 추계율, 갈린 사례를 어떻게 정리했는지.
- explain은 실무자에게 화면으로 보여줄 판단 설명 한두 문장입니다. "이 조문은 (이 의안에서 확인한 사정) 때문에 (판단)입니다"
  꼴로, 판단을 가른 조건과 그 근거(가이드 조건과 지지 건수, 같은 구조 선례 의안번호)를 함께 씁니다. 재정수반요인이 아닌 조문도 씁니다.
  (예: "수급권 확인용 현지조사 조문인데, 수급자가 농어업경영체 등록자라 기존 등록조사·현장점검과 병행할 수 있어 미대상입니다
  (같은 구조 2200800 제9조 미대상).", "새 지원금 법의 정형 환수 조문이라 재정수반요인으로 보지 않습니다(같은 구조 12/14 표에 올리지 않음).")
- cost_type은 이 요인을 추계한다면 쓰일 비용 유형.
  · 현금지원금: 사람에게 1인당 정해진 금액을 주는 것. 현금뿐 아니라 지역사랑상품권·선불카드·포인트처럼 금액으로 정해 지급하는 현금성 수단도 포함(예: "1인당 25만원에 상당하는 지역사랑상품권").
  · 서비스·바우처: 금액이 아니라 특정 서비스 이용 자체를 지원하는 이용권(보육·돌봄·의료 서비스 바우처 등).
  · 같은 지원금의 재원을 국가가 지자체에 보전하는 조문은 별도 비용이 아니므로 그 지원금과 같은 유형으로 쓰세요.
- agency_data: 판단이나 추계에 소관 부처의 제출자료·의견(기존 조직 활용 가능 여부, 사업 실적, 내부 단가 등)이 꼭 필요하면 true.
- exempt: 예산안·선출안·징계안처럼 비용추계 적용 예외 의안이면 true.
- summary: 의안 내용과 판단 요지 2~3문장.

=== 유형별 판단 가이드 (이 의안에 해당하는 부분만) ===
{guides}

=== 확인할 조 목록 (코드가 표현으로 찾은 체크리스트 — 내용은 반드시 원문에서 확인) ===
{candidates}

=== 현행법 관련 조문 (발의일 당시 시행 버전, 국가법령정보) ===
{current_law}

=== 조문 유형별 실무 추계율 (발의일 이전 회답 기준, 유형: 의무/재량별 '추계' 비율과 건수) ===
{rates}
- 이 비율은 조제목 단어로 유형을 나눠 센 대략값이라 서로 다른 상황이 섞여 있습니다(참고만). 판단은 아래 '비슷한 조문' 중
  가장 비슷한 의안 하나와의 대조로 정하고, 비슷한 의안이 없을 때만 이 비율을 기본값으로 삼으세요.

{precedent_section}
=== 전에 틀렸던 판단과 실제 근거 (비슷한 유형) ===
{lessons}
- 조건이 같으면 교훈을 따르고, 조건이 다르면 따르지 마세요(예: 통지라도 건수 통계가 있는지에 따라 판단이 갈림).

의안번호: {bill_no} / 발의일: {cutoff}
=== 의안 원문 ===
{text}"""


PDF_ATTACHED = ("(첨부한 의안 PDF를 직접 읽으세요. 제안이유가 아니라 '법률 제 호' 이후의 개정 조문과 부칙이 근거입니다. "
                "일부개정안은 개정 지시문으로 무엇이 바뀌는지 파악하고, 끝의 신·구조문대비표는 현행·개정안 두 칸을 구분해 "
                "현행 문장 확인(before)에 쓰세요. 대비표 개정안 칸은 바뀐 부분 외에 줄표(---)로 되어 있어 인용하지 않습니다.)")


def _article(clause_id: str) -> str | None:
    m = re.search(r"제(\d+)조(?:의(\d+))?", re.sub(r"\s+", "", clause_id or ""))
    return f"제{m.group(1)}조" + (f"의{m.group(2)}" if m.group(2) else "") if m else None


def unjudged(t: dict, cands: list[dict]) -> list[dict]:
    """Code-found candidate articles the model did not judge at all."""
    # one factor may group several articles ('안 제11조·제12조·제15조'): all of them count as judged
    judged = {f"제{a}조" + (f"의{b}" if b else "")
              for f in t["factors"] for a, b in re.findall(r"제(\d+)조(?:의(\d+))?", re.sub(r"\s+", "", f["clause_id"] or ""))}
    return [c for c in cands if c["article"] not in judged]


DEADLINE = re.compile(r"\d+\s*(일|개월)\s*(을|이)?\s*(초과|경과|이내|내|지나|넘)|기간\s*(을\s*)?(초과|경과)")


def _no_cost(f: dict) -> bool:
    """Judged as costing nothing, however the answer spelled it (effect 재정영향없음, or decision 재정영향없음·기존사업명문화)."""
    return f["effect"] not in FISCAL or f["decision"] in ("재정영향없음", "기존사업명문화")


SURVEY = re.compile(r"실태조사|통계(를|의)?작성|통계조사")


def reconsider(t: dict) -> list[str]:
    """Asked once, never enforced: a 3호 for delegation on a clause that itself sets when payment happens (60일을
    초과하면 우선 지급). NABO estimated the part the law fixes and left out only what stayed delegated (2208156·2207530
    — 약한 근거, 2건)."""
    out = []
    for f in t["factors"]:
        text = f"{f['quote']} {f.get('content', '')}"
        if (f["effect"] in FISCAL and f["decision"] == "3호" and f["reason_type"] == "하위법령위임"
                and DEADLINE.search(text) and re.search(r"지급|지원", text)):
            out.append(f"{f['clause_id']}: 지급이 일어나는 조건(기한)을 법률에 적었는데 '하위법령위임' 3호 — 위임된 부분만 추계 제외하고 "
                       "법률에 적힌 부분은 추계(일부추계)할지 다시 판단하세요. 그래도 3호면 reason에 법률에 적힌 부분조차 추계할 수 없는 이유를 쓰세요.")
        elif (f["effect"] in FISCAL and f["decision"] == "3호" and f["reason_type"] in ("하위법령위임", "재량규정·수요불확실")
                and re.search(r"위로금|보상금|수당|지원금|장려금|급여|지급", text)):
            # 국회예산정책처 정답지 190건: 위임·재량 조문 235개 중 134개 추계, 그중 81개가 무언가를 빌림
            out.append(f"{f['clause_id']}: 금액·기준을 위임했거나 재량이어도 국회예산정책처는 빌릴 근거가 있으면 추계합니다(위임·재량인 "
                       "지급 조문 101개 중 79개 추계 — 빌린 것: 유사 사례 금액, 유사 법률 산식, 공개 계획액, 과거 같은 기능 결산). "
                       "3호는 금액도 대상 규모도 가늠할 근거가 없을 때입니다(예: 한 번도 지급한 적 없는 집단의 위로금을 대통령령에 맡기고 "
                       "빌릴 같은 성격의 금액도 없음). "
                       "같은 성격의 현행 법률·시행령 산식(예: 다른 피해자법의 위로금 산식), 같은 부처가 과거에 운영한 같은 기능 사업의 결산, "
                       "예산 사업설명자료의 계획액, 이미 결정·등록된 대상자 수가 있는지 확인하세요. "
                       "반대로 나머지 22개는 3호였습니다: 지급 실적이 없는 새 급여 종류인데 지급요건·기간·단가가 함께 위임돼 "
                       "'세부 계획이 마련되지 않아' 규모를 가늠할 수 없는 경우(예: 고용보험 새 급여 4종, 새 의료지원금·생활지원금). "
                       "다른 급여의 산식을 빌릴 수 있다는 것만으로 새 급여를 추계하지는 않습니다. "
                       "다시 판단한 결과가 3호여도 됩니다 — reason에 빌릴 것을 찾아본 결과와 3호로 둔 이유를 쓰세요.")
        elif _no_cost(f) and re.search(r"의날|기념일", re.sub(r"\s+", "", text)):
            out.append(f"{f['clause_id']}: 기념일을 법정으로 지정하면 국회예산정책처는 기념식·홍보 비용을 같은 부처 기념일 행사의 평균 비용으로 "
                       "추계합니다(같은 부처 기념일 평균·다른 기념일 유사사례). 지금 같은 행사를 이미 하고 있어 늘어날 비용이 "
                       "없다는 근거가 있을 때만 재정영향없음으로 두세요.")
        elif (_no_cost(f)
                and re.search(r"할수있다", re.sub(r"\s+", "", f.get("before", "")))
                and re.search(r"하여야|한다", re.sub(r"\s+", "", f["quote"])) and re.search(r"지급|지원", text)):
            out.append(f"{f['clause_id']}: 지급을 '할 수 있다'에서 의무로 바꾸면 지금 신청하지 않아 받지 못하는 대상자가 새로 받게 됩니다 — "
                       "미신청·미지급 인원 × 현행 단가로 추계할지 다시 판단하세요(미신청 인원·미지급자 × 인용률).")
    return out


def check(t: dict, operative: str, cands: list[dict] | None = None, law_text: str = "", book: bool = False) -> list[str]:
    """Quotes must be in the operative text and `before` in the current law (or the 현행 column, which the
    operative text contains); per-factor judgements must not contradict each other; every candidate must be judged.
    `book`(가이드북 경로): 실태조사 3호 금지 같은 글자 패턴 판정은 하지 않는다 — 가이드북 절과 방법 결정 단계가 정한다."""
    flat = re.sub(r"\s+", "", operative)
    old = flat + re.sub(r"\s+", "", law_text)
    problems = [f"후보 {c['article']}({c['title'] or c['kind']})를 판단하지 않음 — factors에 추가"
                for c in unjudged(t, cands or [])]
    for f in t["factors"]:
        fid = f["clause_id"]
        if re.sub(r"\s+", "", f["quote"]) not in flat:
            problems.append(f"{fid}: 인용이 개정 조문 원문에 없음 “{f['quote'][:60]}”")
        # several current sentences may be joined with " / "; a leading 항 number (②) is not part of the text
        parts = [re.sub(r"\s+", "", re.sub(r"^\s*[①-⑳]\s*", "", p)) for p in f.get("before", "").split(" / ")]
        missing = [p for p in parts if p and p not in ("신설", "제정") and p not in old]
        if missing:
            problems.append(f"{fid}: before가 현행법·현행 칸에 없음 “{missing[0][:60]}” — 대비표 쪽 넘김·개정안 칸으로 끊긴 문장이면 "
                            "끊긴 자리에서 ' / '로 나눠 적으세요")
        if f["effect"] not in FISCAL:
            continue
        d, r = f["decision"], f["reason_type"]
        if (f["nature"] == "기존사업명문화") != (d == "기존사업명문화"):
            problems.append(f"{fid}: 성격이 '{f['nature']}'인데 판단이 '{d}' — 기존사업명문화는 둘이 같아야 함")
        if d == "기존사업명문화" and not f["existing_program"].strip():
            problems.append(f"{fid}: 기존사업명문화인데 기존 사업명이 비어 있음")
        if d == "3호" and not book and SURVEY.search(re.sub(r"\s+", "", f"{f.get('title', '')}{f['quote']}")):
            problems.append(f"{fid}: 통계 작성·실태조사는 3호로 두지 않습니다 — 추계(유사 조사 2건 평균, 주기가 없으면 5년에 한 번)로 바꾸세요. "
                            "이미 하는 같은 조사로 대신할 수 있으면 그 조사명·예산을 근거로 재정영향없음")
        if d == "3호" and r not in THREE:
            problems.append(f"{fid}: 3호인데 사유 유형이 '{r}' — {', '.join(sorted(THREE))} 중 하나여야 함")
        if d == "2호" and r != "국가안보·군사기밀":
            problems.append(f"{fid}: 2호는 사유 유형이 국가안보·군사기밀이어야 함")
        if d == "1호" and r != "소액":
            problems.append(f"{fid}: 1호는 사유 유형이 소액이어야 함")
        if d in ("1호", "2호", "3호") and len(f["reason"].strip()) < 10:
            problems.append(f"{fid}: {d} 사유가 구체적이지 않음")
    return problems


REPLY_TYPES = {
    "적용예외": "비용추계 적용 예외 의안",
    "재정수반없음": "재정수반요인 없음 — 사유서 불필요",
    "참고사항": "기존사업 명문화만 있음 — 의안 '참고사항'에 기재",
    "미첨부사유서": "비용추계서 미첨부 사유서",
    "비용추계서": "비용추계서",
}


def _cases(t: dict, clause_id: str) -> list[dict]:
    """Earlier replies on clauses like this factor's articles (for the reviewer; never a verdict)."""
    found = t.get("clause_cases") or {}
    arts = [f"제{a}조" + (f"의{b}" if b else "") for a, b in re.findall(r"제(\d+)조(?:의(\d+))?", re.sub(r"\s+", "", clause_id or ""))]
    return [c for a in dict.fromkeys(arts) for c in found.get(a, [])]


def ask_rows(rows: list[dict]) -> list[dict]:
    """방법 결정이 적은 부처 자료 요청(추계 보류 요인). 3호는 받아도 계산할 수 없다는 판정이라 요청이 없다."""
    return [dict(clause_id=r["clause_id"], title=r["title"], decision=r["decision"], **r["ask"])
            for r in rows if r.get("ask") and r["decision"] != "3호"]


def tentative(rows: list[dict]) -> str:
    """추계 보류(부처 자료 요청) 요인이 있으면 회답 유형은 자료를 받기 전의 잠정 판정이다.
    핵심 값이 끝내 안 오면 그 요인은 3호가 되고, 추계 요인이 모두 자료 대기면 회답 유형(비용추계서)까지 바뀔 수 있다."""
    asked = [r["clause_id"] for r in rows if r.get("ask") and r["decision"] == "추계" and not r.get("revenue")]
    if not asked:
        return ""
    estimate = [r for r in rows if r["decision"] == "추계" and not r.get("revenue")]
    whole = bool(estimate) and all(r.get("ask") for r in estimate)
    return (f"부처 자료를 받기 전의 잠정 판정이에요. {', '.join(asked)}은(는) 핵심 값이 부처 자료라 추계를 보류했습니다 — "
            "자료가 오면 추계, 부처도 값을 낼 수 없으면 3호."
            + (" 추계 요인이 모두 부처 자료에 달려 있어, 자료가 오지 않으면 회답 유형이 미첨부 사유서(3호)로 바뀝니다." if whole else ""))


REVENUE_UP = "재정수입의 증가 — 「의안의 비용추계 등에 관한 규칙」 제2조에 따라 비용추계 대상이 아님"


def revenue_not_estimated(d: dict | None) -> dict | None:
    """과태료·과징금·부담금 신설·인상(세외수입 증가)은 금액을 추계하지 않는다. 국회예산정책처는 지출 요인이 있는 법안의 표에
    '× 미대상(재정수입의 증가)'(가끔 '× 추계 곤란')로 적고 금액에 넣지 않는다(「법안비용추계 이해와 실제」 443쪽, 정답지 표기 대조).
    2026-12-02 전 실행은 이를 '추계'로 두어 계산 단계에서 빠진 요인(일부 미산출)으로 보였다."""
    rows = (d or {}).get("factors") or []
    if not any(r.get("revenue") and _fee_up(r) for r in rows):
        return d
    rows = [dict(r, decision="미대상", reason_type="해당없음", reason=REVENUE_UP) if r.get("revenue") and _fee_up(r) else r for r in rows]
    return dict(d, factors=rows)


def _fee_up(f: dict) -> bool:
    """세외수입(과태료·과징금·부담금·수수료)의 증가를 '추계'로 둔 요인. 조세 증가는 국회예산정책처가 세수 효과를 추계하므로
    (탄소세 신설 정답 +278.7조) 여기서 빼지 않는다 — 유형은 AI가 판정한 cost_type."""
    return f.get("decision") == "추계" and f.get("cost_type") == "세외수입"


def settle(d: dict | None) -> dict | None:
    """저장된 옛 판정에 바뀐 일반 규칙을 적용한다(AI 호출 없음): 3호에는 자료 요청이 없고, 수입 증가는 추계하지 않는다."""
    return revenue_not_estimated(without_three_asks(d))


def without_three_asks(d: dict | None) -> dict | None:
    """2026-12-02 전 실행은 3호에도 '추계한다면 받을 자료'를 붙였다 — 3호와 요청은 함께 설 수 없으므로 화면에 낼 때 뺀다
    (받으면 계산되는 요인은 추계 보류로 따로 판정한다)."""
    rows = (d or {}).get("factors") or []
    if not any(r.get("ask") and r.get("decision") == "3호" for r in rows):
        return d
    rows = [{k: v for k, v in r.items() if k != "ask"} if r.get("decision") == "3호" else r for r in rows]
    return dict(d, factors=rows, asks=ask_rows(rows), tentative=tentative(rows))


def decide(t: dict) -> dict:
    """Combine per-factor judgements into the reply type, exactly as the 2023 forms prescribe."""
    fiscal = [f for f in t["factors"] if f["effect"] in FISCAL]
    rows = []
    for f in fiscal:
        d = f["decision"]
        rows.append(dict(clause_id=f["clause_id"], title=f["title"], content=f["content"], quote=f["quote"],
                         before=f.get("before", ""), change=f.get("change", ""), mandatory=f["mandatory"], nature=f["nature"], existing_program=f["existing_program"],
                         cost_type=f["cost_type"], decision=d, reason_type=f["reason_type"], reason=f["reason"],
                         basis=f.get("basis", ""), explain=f.get("explain", ""),
                         agency_data=f.get("agency_data", False), practice=f.get("practice"),
                         precedent=f.get("precedent"), ai_judgement=f.get("ai_judgement"),
                         cases=_cases(t, f["clause_id"]),
                         **{k: f[k] for k in ("first_decision", "method_why", "ask") if k in f and not (k == "ask" and d == "3호")}))
    if rows:  # NABO also lists revenue increases (과태료 등) when the bill has spending factors: net burden
        for f in t["factors"]:
            if f["effect"] == "수입증가" and not PENAL.search(f"{f['title']}{f['content']}"):
                rows.append(dict(clause_id=f["clause_id"], title=f["title"], content=f["content"], quote=f["quote"],
                                 mandatory=f["mandatory"], nature=f["nature"], existing_program=f["existing_program"],
                                 cost_type=f["cost_type"], decision="미대상" if _fee_up(f) else f["decision"],
                                 reason_type="해당없음" if _fee_up(f) else f["reason_type"],
                                 reason=REVENUE_UP if _fee_up(f) else f["reason"] or
                                 "부과 건수와 금액을 예측할 수 없어 재정수입 증가 규모를 추계하기 어려움",
                                 explain=f.get("explain", ""),
                                 agency_data=f.get("agency_data", False), practice=f.get("practice"),
                                 precedent=f.get("precedent"), ai_judgement=f.get("ai_judgement"), revenue=True))
    listed = {r["clause_id"] for r in rows}
    others = [dict(clause_id=f["clause_id"], title=f["title"], effect=f["effect"], content=f["content"],
                   explain=f.get("explain", ""), cases=_cases(t, f["clause_id"]))
              for f in t["factors"] if f["effect"] not in FISCAL and f["clause_id"] not in listed]
    if t["exempt"]:
        kind = "적용예외"
    elif not rows:
        kind = "재정수반없음"
    elif all(r["decision"] == "기존사업명문화" for r in rows if not r.get("revenue")):
        kind = "참고사항"
    elif any(r["decision"] == "추계" and not r.get("revenue") for r in rows):  # 과태료 등 수입 요인만 '추계'면 지출 쪽은 모두 미추계 — 사유서
        kind = "비용추계서"
    else:
        kind = "미첨부사유서"
    estimate = [r for r in rows if r["decision"] == "추계"]
    return dict(kind=kind, label=REPLY_TYPES[kind], factors=rows, others=others, precedents=t.get("precedents", []),
                lessons=t.get("lessons", []), current_law=t.get("current_law"), law_warning=t.get("law_warning", ""),
                partial=kind == "비용추계서" and len(estimate) < len(rows),
                calculators=sorted({r["cost_type"] for r in estimate}),
                grounds=sorted({r["decision"] for r in rows if r["decision"] in ("1호", "2호", "3호")}),
                revenue_up=any(f["effect"] == "수입증가" for f in t["factors"]),
                needs_agency=[r["clause_id"] for r in rows if r["agency_data"]],
                asks=ask_rows(rows),
                tentative=tentative(rows),
                unjudged=[f"{c['article']}({c['title'] or c['kind']})" for c in t.get("unjudged", [])],
                followed=[r["clause_id"] for r in rows if r["ai_judgement"]])


def corpus_label(kind: str) -> str:
    """Map our reply type onto what the bill-information system shows (for evaluation)."""
    return {"비용추계서": "비용추계서", "미첨부사유서": "미첨부사유서"}.get(kind, "첨부없음")


def run(bill_no: str, cutoff: str, raw: str, operative: str, bill_name: str = "",
        pdf: bytes | None = None, committee: str = "") -> tuple[dict, dict, list[str], bool, dict]:
    """AI judges each factor; code checks quotes and consistency (one retry), then decides the reply type."""
    from backend.nabo_style import precedents
    from backend.nabo_style.ai_pipeline import gpt
    from backend.nabo_style import companion, current_law, factor_candidates, guidebook, guides, why_index
    cands = factor_candidates.candidates(operative)
    law, law_status = current_law.lookup(bill_name, cutoff)
    arts = factor_candidates.amended_articles(operative)  # 후보(글자 패턴)가 비어도 고치는 조의 현행 전문은 싣는다
    cases = precedents.find(operative, cutoff, bill_no, bill_name=bill_name, raw=raw) if PRECEDENTS else []
    lessons = precedents.lessons_for(operative, cutoff, bill_no)
    similar = precedents.similar_clauses(cands, cutoff, bill_no, bill_name=bill_name)  # 조문별 근거 자료(판정은 옮기지 않음)
    text = PDF_ATTACHED if pdf else raw[:60000]  # the model reads the PDF itself; flattened text garbles the 대비표
    guide_text, picks = None, []
    if guidebook.ON:  # AI가 목차에서 절을 고른다(글자 패턴 트리거 대신) — 산식·칸·단가 절은 설계 단계에서 읽는다
        ids, picks, _profiles = guidebook.pick(raw, gpt, cutoff, bill_no, bill_name)
        ids = guidebook.for_step(picks, "판정") or ids  # 위원회 절은 단계 태그로 나눠, 판정 단계 것만 읽는다
        guide_text = ("(아래 가이드북 절은 국회예산정책처 회답 사례에서 조건별로 뽑은 규칙입니다. 위 일반 지침과 다르면 가이드북 절을 "
                      "따릅니다. 1차 판정 뒤에 사실 확인·방법 결정 단계가 한 번 더 봅니다. " + guidebook.AGENCY_NOTE + ")\n"
                      + guidebook.render([i for i in ids if not i.startswith(("위원회.칸.", "위원회.단가"))], bill_no, cutoff, bill_name))
    why_picks = []
    if why_index.ON:  # 실험: 판단 이유로 묶은 목차에서도 AI가 절을 고른다(기본 꺼짐 — 지금 경로와 성능 비교용)
        why_ids, why_picks = why_index.pick(raw, gpt, cutoff, bill_no)
        guide_text = ((guide_text if guide_text is not None else guides.prompt_block(operative, cands, committee, bill_no))
                      + "\n\n" + why_index.HEADER + why_index.render(why_ids, bill_no, cutoff))
    prompt = PROMPT.format(bill_no=bill_no, cutoff=cutoff, text=text,
                           precedent_section=PRECEDENT_SECTION.format(precedents=precedents.prompt_block(cases)) if PRECEDENTS
                           else precedents.similar_block(similar),
                           rates=precedents.rates_block(cutoff),
                           lessons=precedents.lessons_block(lessons),
                           candidates=factor_candidates.prompt_block(cands),
                           guides=guide_text if guide_text is not None else guides.prompt_block(operative, cands, committee, bill_no),
                           current_law=current_law.prompt_block(law, cands, law_status, arts))
    prompt += companion.prompt_block(raw, cutoff, bill_no)
    schema = SCHEMA
    if guidebook.ON:  # 판정과 함께 '확인할 사실'을 적게 한다 — 없으면 사실 확인 단계가 돌지 않는다
        from backend.nabo_style import inquiry
        prompt += inquiry.ASK_IN_TRIAGE
        schema = dict(SCHEMA, properties={**SCHEMA["properties"], "questions": inquiry.ASK_SCHEMA["properties"]["questions"]},
                      required=SCHEMA["required"] + ["questions"])
    t, info = gpt("reply_triage", prompt, schema, pdf=pdf)
    law_text = "".join(a["text"] for a in law["articles"]) if law else ""
    # 가이드북 경로에서는 글자 패턴으로 되묻는 reconsider를 쓰지 않는다(방법 결정 단계가 사실 확인 표와 절로 다시 판단)
    asks = (lambda: []) if guidebook.ON else (lambda: reconsider(t))
    problems, retried = check(t, operative, cands, law_text, book=guidebook.ON), False
    if problems or (ask := asks()):
        problems = problems + (ask if not problems else asks())
        t, info = gpt("reply_triage", prompt + "\n\n=== 이전 답의 검증 실패(고쳐서 다시 작성) ===\n"
                      + "\n".join(problems), schema, pdf=pdf)
        problems, retried = check(t, operative, cands, law_text, book=guidebook.ON), True
    t["candidates"] = cands
    t["guide_picks"] = picks
    if why_index.ON:
        t["why_picks"] = why_picks
    t["current_law_status"] = law_status
    t["law_warning"] = current_law.warning(bill_name, law_status)
    t["current_law"] = law and dict(law=law["law"], effective=law["effective"], amended=current_law.amended(law, arts), related={
        c["article"]: [dict(article=a["article"], title=a["title"], text=a["text"][:300])
                       for a in current_law.related(law, c)] for c in cands})
    flat = re.sub(r"\s+", "", operative)
    t["factors"] = [f for f in t["factors"] if re.sub(r"\s+", "", f["quote"]) in flat]  # unverifiable quotes never reach the reply
    t["precedents"] = [{k: c.get(k) for k in ("bill_no", "bill_name", "reply_date", "clause", "title", "decision",
                                              "content", "reason", "basis", "matched_title", "score", "twin", "family")} for c in cases]
    t["lessons"] = lessons
    t["clause_cases"] = similar
    if PRECEDENTS:
        follow_precedents(t, operative, cutoff, bill_no, bill_name, raw)
    else:  # 판단은 AI 그대로; 유형별 추계율만 참고로 붙인다
        for f in t["factors"]:
            f["practice"] = precedents.rate_for(f["title"], f["mandatory"], cutoff)
    t["unjudged"] = unjudged(t, cands)
    return t, decide(t), problems, retried, info


PRECEDENT_REASON = {"추계": "해당없음", "1호": "소액", "2호": "국가안보·군사기밀"}


PRECEDENT_LEVEL = {"A": "같은 조문의 이전 판단", "B": "같은 계열 이전 의안의 비슷한 조항 판단"}


def follow_precedents(t: dict, operative: str, cutoff: str, bill_no: str, bill_name: str, raw: str = "") -> None:
    """Code, not the model, has the last word where NABO decided this clause before, as an analyst follows the
    closest earlier bill: A — (almost) the same clause of the same law; failing that, B — a similarly titled clause
    in the same series. The single most similar precedent decides (not a vote); one decided before the article
    was reworded is skipped, and when every one predates the change the model's judgement stands.
    Every factor also carries the practice rate of its clause type (a broad reference only).

    Candidate articles the model left out are checked too: an agreed same-clause precedent adds them as factors."""
    from backend.nabo_style import precedents
    bills = precedents.series_bills(bill_name, bill_no, cutoff, operative, raw)
    # one factor may group several articles ('안 제11조·제12조·제15조'): all of them count as judged
    judged = {f"제{a}조" + (f"의{b}" if b else "")
              for f in t["factors"] for a, b in re.findall(r"제(\d+)조(?:의(\d+))?", re.sub(r"\s+", "", f["clause_id"] or ""))}
    for c in t.get("candidates", []):
        if c["article"] in judged or not c.get("title"):
            continue
        p = precedents.exact(operative, c["title"], c["text"], cutoff, bill_no, bill_name)
        if p and p["agree"] and p["decision"] != "재정영향없음" and not precedents.other_group(p.get("content") or "", operative):
            t["factors"].append(dict(
                clause_id=f"안 {c['article']}", title=c["title"], quote=c["text"][:60], content=p["content"][:120],
                effect="지출증가", mandatory=c["kind"] == "의무 사업", nature="신규", existing_program="",
                cost_type="기타", decision=p["decision"], reason_type=PRECEDENT_REASON.get(p["decision"], "유사사례·자료없음"),
                reason="AI가 판단하지 않은 후보 조문", agency_data=False, added_by_precedent=True))
    for f in t["factors"]:
        f["practice"] = precedents.rate_for(f["title"], f["mandatory"], cutoff)
        p = precedents.exact(operative, f["title"], f["quote"], cutoff, bill_no, bill_name)
        if not p and f["effect"] in FISCAL:  # a series clause only re-grades a cost the model found, never adds one
            p = precedents.series(bills, f["title"], precedents.law_name(bill_name),
                                  (precedents._article(operative, f["title"]) or "") + f["quote"])
        f["precedent"] = p
        if not p or not p["agree"]:
            continue
        # '○○를 교육지원 대상에 포함' — the same clause for another group: the cost turns on that group's size and age
        # (2209659 6·3항쟁 부상자 9명 vs 무공포장수상자: NABO 교육지원·보철구 미추계), so shown, not applied
        if other := precedents.other_group(p.get("content") or "", operative):
            f["precedent"] = dict(p, other_group=other)
            continue
        # a factor grouping several articles ('안 제5조·제6조①②') is not one clause: a precedent on one of them
        # (e.g. the committee in 제6조①) must not re-grade the payment in the others — shown, not applied
        if len(set(re.findall(r"제\d+조(?:의\d+)?", re.sub(r"\s+", "", f["clause_id"] or "")))) > 1:
            f["precedent"] = dict(p, partial=True)
            continue
        # NABO lists one article as one factor: when another paragraph of the same article is already a costed
        # factor, the article's precedent is about that cost — a paragraph the model found cost-free stays so
        art = set(re.findall(r"제\d+조(?:의\d+)?", re.sub(r"\s+", "", f["clause_id"] or "")))
        if (f["effect"] not in FISCAL and p["decision"] != "재정영향없음"
                and any(o is not f and o["effect"] in FISCAL
                        and art & set(re.findall(r"제\d+조(?:의\d+)?", re.sub(r"\s+", "", o["clause_id"] or "")))
                        for o in t["factors"])):
            f["precedent"] = dict(p, counted_in_same_article=True)
            continue
        # '제5조의2부터 제5조의8까지를 각각 삭제한다' — the old article number now holds nothing: a precedent that
        # costed that number (the committee it used to create) says nothing about deleting it (2203879)
        if f["effect"] not in FISCAL and re.search(r"삭제한다", f["quote"]) and not re.search(r"신설|둔다|하여야", f["quote"]):
            f["precedent"] = dict(p, deleted_here=True)
            continue
        was = (f["effect"], f["decision"])
        if p["decision"] == "재정영향없음":
            f["effect"] = "재정영향없음"
        else:
            if f["effect"] not in FISCAL:
                f["effect"] = "지출증가"
            if f["decision"] != p["decision"] and f["decision"] != "기존사업명문화":
                f["decision"] = p["decision"]
                f["reason_type"] = PRECEDENT_REASON.get(p["decision"]) or (
                    f["reason_type"] if f["reason_type"] in THREE else "유사사례·자료없음")
        if f.get("added_by_precedent"):
            f["ai_judgement"] = "판단 안 함"
            f["reason"] = (f"{PRECEDENT_LEVEL[p['level']]}을 따름 — {p['bill_name']}({p['bill_no']}, 회답 {p['reply_date']}): "
                           f"{p['decision']}. AI가 판단하지 않은 후보 조문이었음.")
        elif (f["effect"], f["decision"]) != was:
            f["ai_judgement"] = f"{was[0]} · {was[1]}"
            f["reason"] = (f"{PRECEDENT_LEVEL[p['level']]}을 따름 — {p['bill_name']}({p['bill_no']}, 회답 {p['reply_date']}): "
                           f"{p['decision']}. AI 판단은 '{was[1]}'였음. {f['reason']}")


@lru_cache(maxsize=1)
def _actual() -> dict[str, str]:
    from backend.erce_web.config import GENERATED_DIR
    path = GENERATED_DIR / "cost_estimate_discovery_22.json"
    if not path.exists():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8")).get("results", [])
    return {str(r["BILL_NO"]): ("비용추계서" if r.get("has_cost_estimate") else
                                "미첨부사유서" if r.get("has_non_attachment") else "첨부없음")
            for r in rows if not r.get("error") and r.get("BILL_NO")}


def actual_reply(bill_no: str) -> dict | None:
    """What the bill-information system actually shows for this bill (for comparison only)."""
    from backend.erce_web.config import GENERATED_DIR
    label = _actual().get(bill_no)
    if not label:
        return None
    grounds: list[str] = []
    meta = GENERATED_DIR / "assembly_22_triage" / "by_bill" / bill_no / "metadata.json"
    if label == "미첨부사유서" and meta.exists():
        grounds = grounds_in(json.loads(meta.read_text(encoding="utf-8")).get("reply_text", ""))
    return dict(label=label, grounds=grounds)


def grounds_in(reply: str) -> list[str]:
    """근거 호 of a 미첨부사유서. PDF tables come out of order, so match the two forms the text uses:
    '제3호: 의안의 내용이…' in the 근거 규정 table and '규칙 제3조제1항제3호' in the 상세 사유."""
    flat = re.sub(r"\s+", "", reply)
    found = set(re.findall(r"제([123])호[:：]", flat)) | set(re.findall(r"제3조제1항제([123])호", flat))
    return [f"{h}호" for h in sorted(found)]
