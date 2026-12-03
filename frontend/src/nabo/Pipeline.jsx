import { useEffect, useState } from 'react'
import { ValueView } from './parts.jsx'
import { FactorTable, ReplyBadge } from './reply.jsx'
import { tone } from './util.js'

// 화면에 보이는 단계(뒤쪽 세부 단계 여러 개를 한 단계로 묶는다). w = 진행률 몫(합 100), sec = 보통 걸리는 시간
const STEPS = [
  { key: 'read', keys: ['read'], w: 3, sec: 10, title: '문서 읽기', doing: '의안 원문을 읽는다' },
  { key: 'triage', keys: ['triage', 'inquiry', 'method', 'precedent', 'cash_basis'], w: 35, sec: 90, title: '비용추계 유형 판정', doing: '재정수반요인을 찾고 회답 유형(비용추계서·미첨부 사유서·미대상)을 판정한다' },
  { key: 'clauses', keys: ['clauses'], w: 15, sec: 60, title: '조문 분석', doing: '조문에서 대상과 금액을 정리한다' },
  { key: 'design', keys: ['lump', 'committee', 'practice'], w: 20, sec: 90, title: '산식 설계', doing: '산식을 설계한다' },
  { key: 'search', keys: ['search', 'pick', 'web'], w: 15, sec: 40, title: '통계 확인', doing: '산식에 넣을 값과 통계를 찾는다' },
  { key: 'calc', keys: ['calc'], w: 7, sec: 20, title: '검증 · 계산', doing: '값을 검증하고 계산한다' },
  { key: 'draft', keys: ['draft'], w: 5, sec: 10, title: '초안 생성', doing: '비용추계서 초안을 만든다' },
]

function stepState(events, step) {
  const mine = events.filter((e) => step.keys.includes(e.step))
  if (!mine.length) return { status: 'wait', events: [] }
  return { status: mine[mine.length - 1].status, events: mine, last: mine[mine.length - 1] }
}

// 단계마다 상태: 마지막 기록이 있는 단계만 '진행 중', 다음 단계로 넘어갔는데 기록이 없으면 '건너뜀',
// 끝난 실행의 초안은 항상 만들어져 있다
function statuses(events, running) {
  const raw = STEPS.map((s) => stepState(events, s))
  const lastIdx = raw.reduce((m, st, i) => (st.status !== 'wait' ? i : m), -1)
  const last = events[events.length - 1]
  const cur = running && last ? STEPS.findIndex((s) => s.keys.includes(last.step)) : -1
  return raw.map((st, i) => {
    if (st.status === 'running' && i !== cur) return { ...st, status: 'done' }
    if (st.status !== 'wait') return st
    if (STEPS[i].key === 'draft' && !running && events.length) return { ...st, status: 'done' }
    if (i < lastIdx || (!running && events.length)) return { ...st, status: 'skip' }
    return st
  })
}

function dataOf(state, step) {
  return state.events.findLast((e) => e.step === step && e.data)?.data
}

function StepDetail({ stepKey, state }) {
  const problems = state.events.find((e) => e.data?.problems)?.data.problems
  const retry = problems?.length > 0 && (
    <div className="ai-retry"><b>검증에서 되돌려 다시 쓰게 한 답 {problems.length}건</b><ul>{problems.map((p) => <li key={p}>{p}</li>)}</ul></div>
  )
  const d = dataOf(state, stepKey)
  if (stepKey === 'triage' && d?.decision) {
    return (
      <div className="ai-detail">
        <p><ReplyBadge kind={d.decision.kind} /> {tone(d.triage.summary)}</p>
        {retry}
        <FactorTable reply={d.decision} />
      </div>
    )
  }
  if (stepKey === 'clauses' && d?.design) {
    const g = d.design
    return (
      <div className="ai-detail">
        <p>{tone(g.summary)}</p>
        {retry}
        <table className="ai-table">
          <thead><tr><th>대상 그룹</th><th>지급액</th><th>근거 조문</th></tr></thead>
          <tbody>
            {g.groups.map((x) => (
              <tr key={x.name}>
                <td><b className={x.sign < 0 ? 'neg' : 'pos'}>{x.sign < 0 ? '− ' : '+ '}{x.name}</b><small>{x.who}</small></td>
                <td>{x.amount_min_won.toLocaleString()}{x.amount_max_won !== x.amount_min_won && ` ~ ${x.amount_max_won.toLocaleString()}`}원{x.pay_months > 0 ? ` × ${x.pay_months}개월분 1회` : x.times_per_year > 1 && ` × 연 ${x.times_per_year}회`}</td>
                <td>{x.amount_clause_id}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="nb-muted">지급연도 {g.payment_years.join(', ')} — {g.payment_years_why}</p>
      </div>
    )
  }
  if (stepKey === 'search') {
    const found = dataOf(state, 'search')?.found
    const hits = dataOf(state, 'web')?.hits
    if (!found && !hits) return null
    const picks = dataOf(state, 'pick')?.picks?.groups ?? []
    return (
      <div className="ai-detail">
        {found && (
          <div className="ai-cands">
            {Object.entries(found).map(([name, f]) => {
              const chosen = picks.find((p) => p.name === name)?.ledger_id
              return (
                <div key={name}>
                  <h4>{name}</h4>
                  {f.people.length === 0 && <p className="nb-muted">원장에 이 자료가 없다.</p>}
                  <ul>
                    {f.people.slice(0, 6).map((r) => (
                      <li key={r.id} className={r.id === chosen ? 'chosen' : ''}>
                        {r.id === chosen && <span className="ai-pick">사용</span>}
                        <b>{r.label ?? r.name.replace(/^[a-z0-9_:.]+\s*—\s*/, '')}</b>
                        <span className="ai-cand-val"><ValueView value={r.value} unit={r.unit_ko ?? (r.unit === 'person' ? '명' : r.unit)} /></span>
                        <small>{[r.publisher || r.source.split(' ')[0], r.as_of_ko && `${r.as_of_ko} 기준`].filter(Boolean).join(' · ')}</small>
                      </li>
                    ))}
                  </ul>
                </div>
              )
            })}
          </div>
        )}
        {hits && (
          <ul className="ai-picks">
            {Object.values(hits).map((h) => (
              <li key={h.name} className={h.verified ? 'ok' : 'warn'}>
                <b>{h.name}</b>
                <span className="ai-num">{h.value.toLocaleString()} {h.unit}</span>
                <p>{h.publisher} 「{h.document}」</p>
                {h.quote && <blockquote className="nb-quote">“{h.quote}”</blockquote>}
                <a className="nb-link" href={h.url} target="_blank" rel="noreferrer">출처 열기 ↗</a>
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }
  if (stepKey === 'design') {
    const items = dataOf(state, 'lump')?.design?.items
    if (!items?.length) return null
    return (
      <div className="ai-detail">
        <ul className="ai-picks">
          {items.map((it) => (
            <li key={it.name} className={it.amount_won ? 'ok' : 'empty'}>
              <b>{it.name}</b>
              <p>{it.amount_won ? `${Math.round(it.amount_won).toLocaleString()}원` : '부처 자료 요청'}{it.basis ? ` · ${it.basis}` : ''}</p>
            </li>
          ))}
        </ul>
      </div>
    )
  }
  if (stepKey === 'calc' && d?.checks) {
    return (
      <div className="ai-detail">
        <ul className="nb-checks">
          {d.checks.map((c) => (
            <li key={c.item} className={c.ok ? 'yes' : 'no'}><span>{c.ok ? '✓' : '✗'}</span><b>{c.item}</b>&nbsp;{c.text}</li>
          ))}
        </ul>
      </div>
    )
  }
  return null
}

const HAS_DETAIL = ['triage', 'clauses', 'search', 'design', 'calc']

export function Pipeline({ events, running }) {
  const [open, setOpen] = useState({})
  const sts = statuses(events, running)
  return (
    <ol className="ai-steps">
      {STEPS.map((s, i) => {
        const st = sts[i]
        const can = HAS_DETAIL.includes(s.key) && st.status === 'done'
        const isOpen = can && open[s.key]
        return (
          <li key={s.key} className={`ai-step ${st.status}${isOpen ? ' open' : ''}`}>
            <div className="ai-step-head" onClick={() => can && setOpen({ ...open, [s.key]: !isOpen })}>
              <span className="ai-dot">{st.status === 'done' ? '✓' : st.status === 'error' ? '!' : st.status === 'running' ? '' : st.status === 'skip' ? '–' : i + 1}</span>
              <div>
                <b>{s.title}</b>{st.status === 'running' && <span className="ai-now">진행 중</span>}
                {st.status === 'running' && <p>{s.doing}</p>}
              </div>
              {can && <span className="ai-chev">{isOpen ? '접기' : '자세히'}</span>}
            </div>
            {isOpen && <StepDetail stepKey={s.key} state={st} />}
          </li>
        )
      })}
    </ol>
  )
}

export function Progress({ events, label, started }) {
  // 경과 시간은 추계를 시작한 시각 기준(다른 화면에 갔다 와도 0부터 다시 세지 않게)
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])
  const elapsed = Math.max(0, Math.floor((now - (started ?? now)) / 1000))
  const sts = statuses(events, true)
  // 끝난 단계는 제 몫을 다 채우고, 진행 중인 단계는 걸린 시간만큼 조금씩 차오른다(한 번에 뛰지 않게, 끝나기 전엔 90%까지만)
  const score = sts.reduce((n, st, i) => {
    if (st.status === 'done' || st.status === 'skip') return n + STEPS[i].w
    if (st.status !== 'running') return n
    const inStep = Math.max(0, elapsed - st.events[0].t)
    return n + STEPS[i].w * Math.min(0.9, 1 - Math.exp(-inStep / STEPS[i].sec))
  }, 0)
  const cur = STEPS[sts.findIndex((st) => st.status === 'running')]
  const pctDone = Math.min(99, Math.floor(score))
  return (
    <div className="ai-progress" role="status" aria-live="polite">
      <div className="ai-progress-top">
        <span className="ai-spinner" />
        <div>
          <b>{cur ? cur.title : events.length ? '다음 단계로 넘어가는 중' : '의안을 올리는 중'}<span className="ai-dots" /></b>
          <p>{cur ? cur.doing : label}</p>
        </div>
        <span className="ai-progress-num">{pctDone}%<small>{Math.floor(elapsed / 60)}:{String(elapsed % 60).padStart(2, '0')} 경과</small></span>
      </div>
      <div className="ai-bar"><i style={{ width: `${Math.max(4, pctDone)}%` }} /></div>
    </div>
  )
}
