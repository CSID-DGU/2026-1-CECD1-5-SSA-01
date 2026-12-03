// Read-only export (no server): pages read pre-exported files next to nabo.html.
export const STATIC = import.meta.env.VITE_NABO_STATIC === '1'
export const paths = {
  runs: () => (STATIC ? './data/runs.json' : `${API}/api/nabo/ai/runs`),
  showcase: () => (STATIC ? './data/showcase.json' : `${API}/api/nabo/ai/showcase`),
  run: (id) => (STATIC ? `./data/run/${id}.json` : `${API}/api/nabo/ai/run/${id}`),
  pdf: (id) => (STATIC ? `./data/pdf/${id}.pdf` : `${API}/api/nabo/ai/pdf/${id}`),
  report: (id) => (STATIC ? `./data/report/${id}.html` : `${API}/api/nabo/ai/report/${id}`),
}

export const API = (import.meta.env.VITE_NABO_API_URL ?? 'http://127.0.0.1:8010').replace(/\/$/, '')

export const GRADE = {
  bill: { label: '법안 명시', desc: '의안 조문에 적힌 값' },
  official: { label: '공식 통계', desc: '정부·통계청 공표 자료' },
  nabo: { label: 'NABO 인용', desc: '먼저 공개된 다른 추계서의 값' },
  precedent: { label: '선례 준용', desc: '같은 종류 사업의 기준을 가져옴' },
  assumption: { label: '가정', desc: '자료가 없어 명시한 가정' },
  missing: { label: '근거 없음', desc: '반영하지 않음' },
}

export function won(value) {
  if (value === null || value === undefined) return '—'
  const abs = Math.abs(value)
  const sign = value < 0 ? '−' : ''
  if (abs >= 1e12) {
    const jo = Math.floor(abs / 1e12)
    const eok = Math.round((abs % 1e12) / 1e8)
    return `${sign}${jo.toLocaleString()}조${eok ? ` ${eok.toLocaleString()}억` : ''}원`
  }
  if (abs >= 1e10) return `${sign}${Math.round(abs / 1e8).toLocaleString()}억원`
  if (abs >= 1e8) return `${sign}${+(abs / 1e8).toFixed(1)}억원` // 10억 미만은 소수 한 자리(반올림으로 합계가 안 맞아 보이지 않게)
  return `${sign}${Math.round(abs).toLocaleString()}원`
}

export function pct(v) {
  if (v === null || v === undefined) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}%`
}

// 숫자 하나를 단위와 함께: '%'는 이미 백분율(3.9 → 3.9%), 비율(ratio)만 100을 곱한다
export function num(value, unit = '') {
  if (typeof value !== 'number') return String(value ?? '—')
  const u = unit || ''
  if (u === 'ratio' || (!u && Math.abs(value) < 1 && value !== 0)) return `${+(value * 100).toFixed(2)}%`
  if (u.startsWith('%')) return `${+value.toFixed(2)}${u}`
  if (u.startsWith('확률') && Math.abs(value) < 1) return `${+(value * 100).toFixed(2)}%${u.includes('연간') ? ' (연간)' : ''}`
  return `${value.toLocaleString('ko-KR')}${u && u !== '-' ? (u.startsWith('원') || /^[가-힣]/.test(u) ? '' : ' ') + u : ''}`
}

// 큰 수는 읽기 쉽게: 11,313,616명 → 1,131만 명, 금액은 억·조원
export function compact(value, unit = '') {
  if (typeof value !== 'number') return String(value ?? '—')
  const u = unit || ''
  const money = { 원: 1, 천원: 1e3, 백만원: 1e6, 억원: 1e8 }[u]
  if (money) return won(value * money)
  const abs = Math.abs(value)
  if (u.startsWith('%') || u === 'ratio' || u.startsWith('확률') || abs < 1e4) return num(value, u)
  const word = /^[가-힣]/.test(u) ? ` ${u}` : u
  if (abs >= 1e8) return `${+(value / 1e8).toFixed(abs >= 1e10 ? 0 : 1)}억${word}`
  return `${(Math.round(value / 1e3) / 10).toLocaleString('ko-KR')}만${word}`
}

// AI가 쓴 설명의 말투를 '~한다'로 맞춘다: '추계입니다' → '추계이다', '했습니다' → '했다', '바뀝니다' → '바뀐다'
const ADJ = ['아니', '크', '다르', '빠르', '비싸', '싸', '바쁘', '나쁘', '아프', '기쁘', '슬프', '길', '멀', '드물', '어려우', '쉬우']
const VERB_I = ['보이', '줄이', '높이', '늘이', '붙이', '쓰이', '놓이', '쌓이', '모이', '먹이', '들이', '기울이', '받아들이', '숨이']
// '-하다' 형용사: '곤란합니다' → '곤란하다'(동사처럼 '곤란한다'로 바꾸지 않게)
const HA_ADJ = ['곤란', '필요', '가능', '충분', '유사', '동일', '적절', '명확', '분명', '확실', '상당', '미미', '비슷', '중요', '타당', '적합',
  '부족', '다양', '복잡', '간단', '정확', '일정', '막대', '과다', '미흡', '용이', '마땅', '합당', '불가', '어렵', '특이', '유효', '무관', '동등', '상이', '미정']
const END = '(?=[\\s.,)(\\]·—!?”"’]|$)'
const STOP = '(?=[.(]|$)' // 개조식 끝맺음은 문장 끝('.' '(' 끝)에서만 — 괄호 속 '(선례 없음)'은 그대로
const swapJong = (ch, jong) => String.fromCharCode(ch.charCodeAt(0) - ((ch.charCodeAt(0) - 0xac00) % 28) + jong)
// 받침 있는 형용사: '같습니다' → '같다'(동사는 '받습니다' → '받는다')
const ADJ_C = ['있', '없', '같', '높', '많', '적', '넓', '작', '좋', '낮', '짧', '얇', '깊', '얕', '옳', '싫', '늦', '렵', '롭', '깝', '답', '쉽', '럽', '괜찮', '않']
const isAdj = (word) => HA_ADJ.some((a) => word.endsWith(`${a}하`)) || ADJ.some((a) => word.endsWith(a)) || ADJ_C.some((a) => word.endsWith(a))
export function tone(text) {
  if (typeof text !== 'string' || !text) return text
  return text
    .replace(new RegExp(`([가-힣]+)지 않습니다${END}`, 'g'), (all, w) => `${w}지 ${isAdj(w) ? '않다' : '않는다'}`)
    .replace(new RegExp(`([가-힣])습니다${END}`, 'g'), (all, ch) => {
      const jong = (ch.charCodeAt(0) - 0xac00) % 28
      return ch + (jong === 20 || ADJ_C.includes(ch) || ['렵', '롭', '깝', '답', '쉽', '럽'].includes(ch) ? '다' : '는다') // 했·됐·겠(ㅆ)은 '다'
    })
    .replace(new RegExp(`([가-힣]{0,3})([가-힣])니다${END}`, 'g'), (all, head, ch) => {
      if ((ch.charCodeAt(0) - 0xac00) % 28 !== 17) return all // 받침 ㅂ(-ㅂ니다)만
      const stem = head + swapJong(ch, 0)
      if (VERB_I.some((v) => stem.endsWith(v))) return head + swapJong(ch, 4) + '다'
      if (stem.endsWith('이') || ADJ.some((a) => stem.endsWith(a)) || HA_ADJ.some((a) => stem.endsWith(`${a}하`))) return stem + '다'
      return head + swapJong(ch, 4) + '다' // 동사: 합니다 → 한다, 됩니다 → 된다
    })
    // 개조식 끝맺음도 맞춘다: '있음' → '있다', '정함' → '정한다', '곤란함' → '곤란하다', '지급임' → '지급이다'
    .replace(new RegExp(`(있|없|같)음${STOP}`, 'g'), '$1다')
    .replace(new RegExp(`([가-힣]+)됨${STOP}`, 'g'), '$1된다')
    .replace(new RegExp(`([가-힣]*)함${STOP}`, 'g'), (all, w) => (['포', '결', '포괄'].includes(w) || /포$|결$/.test(w) ? all : `${w}${isAdj(`${w}하`) ? '하다' : '한다'}`))
    .replace(new RegExp(`([가-힣]+)임${STOP}`, 'g'), (all, w) => (/[책모직위]$/.test(w) ? all : `${w}이다`))
}

export function plainValue(value, unit) {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'number') return num(value, unit)
  if (Array.isArray(value)) return value.map((v) => plainValue(v, unit)).join(value.length === 2 ? ' ~ ' : ', ')
  if (typeof value === 'object') {
    if ('national' in value) return `국가 ${Math.round(value.national * 100)}% · 지자체 ${Math.round(value.local * 100)}%`
    return null
  }
  return `${value}${unit && unit !== '-' ? ` ${unit}` : ''}`
}

// 요인 판정 개수: 부처 자료 요청이 붙은 요인은 따로 센다
export function factorCounts(reply) {
  const n = { 추계: 0, 요청: 0, 미추계: 0 }
  for (const f of reply?.factors ?? []) n[f.ask ? '요청' : f.decision === '추계' ? '추계' : '미추계'] += 1
  return [n.추계 && `추계 ${n.추계}`, n.요청 && `자료 요청 ${n.요청}`, n.미추계 && `미추계 ${n.미추계}`].filter(Boolean).join(' · ')
}

// 화면에는 모델 이름을 내지 않는다: 'AI(모델명)가' → 'AI가' (옛 실행 기록의 문구도)
export const hideModel = (t) => (typeof t === 'string' ? t.replace(/AI\((?:[^()]|\([^()]*\))*\)/g, 'AI') : t)

// 진행 중인 추계: 다른 화면으로 갔다 와도(새로고침해도) 이어서 본다. 서버 작업은 화면과 무관하게 끝까지 돈다
const JOB_KEY = 'nabo_job'
export function loadJob() {
  try { const j = JSON.parse(localStorage.getItem(JOB_KEY) || 'null'); return j?.id ? { ...j, events: [] } : null } catch { return null }
}
export function saveJob(j) {
  try { localStorage.setItem(JOB_KEY, JSON.stringify({ id: j.id, label: j.label, status: j.status, started: j.started, run_id: j.run_id })) } catch { /* 저장 못 해도 진행에는 지장 없음 */ }
}
export function clearJob() {
  try { localStorage.removeItem(JOB_KEY) } catch { /* 무시 */ }
}
