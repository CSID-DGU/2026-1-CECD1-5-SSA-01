import { useState } from 'react'
import { LedgerSearch } from './Stats.jsx'
import { Tabs } from './reply.jsx'
import { API, tone } from './util.js'

// 통계 · 유사 선례 찾기 (부가기능): 추계 중이 아니어도 자료와 선례를 바로 찾아본다
const TABS = [['stats', '통계 찾기'], ['bills', '유사 선례 찾기']]
const REPLY_TONE = { 비용추계서: 'blue', 미첨부사유서: 'amber' }
const JUDGE_TONE = (d) => (d === '추계' ? 'est' : d.startsWith('미첨부') ? 'amber' : 'no')

function BillCard({ b }) {
  const hit = b.factors.filter((f) => f.matched)
  const rest = b.factors.filter((f) => !f.matched)
  return (
    <article className="fd-bill">
      <header>
        <div>
          <b>{b.bill_name}</b>
          <p className="sv-meta">{b.bill_no} · 발의 {b.propose_date} · 회답 {b.reply_date}</p>
        </div>
        <span className={`sv-status ${REPLY_TONE[b.reply] ?? 'muted'}`}>{b.reply === '미첨부사유서' ? '미첨부 사유서' : b.reply}</span>
      </header>
      {b.point && <p className="fd-point">{tone(b.point)}</p>}
      <ul className="fd-factors">
        {hit.map((f) => (
          <li key={f.clause + f.title}>
            <span className="fd-ftitle">{f.clause} {f.title}</span>
            <span className={`sv-judge ${JUDGE_TONE(f.decision)}`}>{f.decision}</span>
          </li>
        ))}
      </ul>
      {rest.length > 0 && (
        <details className="fd-rest">
          <summary>이 의안의 다른 요인 {rest.length}개</summary>
          <ul className="fd-factors">
            {rest.map((f) => (
              <li key={f.clause + f.title}>
                <span className="fd-ftitle">{f.clause} {f.title}</span>
                <span className={`sv-judge ${JUDGE_TONE(f.decision)}`}>{f.decision}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="fd-links">
        {(b.docs?.files ?? []).map((d) => <a key={d.kind} className="sv-btn ghost" href={`${API}${d.url}`} target="_blank" rel="noreferrer">{d.label}</a>)}
        {b.docs?.link && <a className="sv-btn ghost" href={b.docs.link} target="_blank" rel="noreferrer">의안정보시스템 ↗</a>}
      </div>
    </article>
  )
}

function BillSearch({ cutoff }) {
  const [q, setQ] = useState('')
  const [data, setData] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const go = async () => {
    setError('')
    setBusy(true)
    try {
      const d = await fetch(`${API}/api/nabo/bills/search`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ q, cutoff }) }).then((r) => r.json())
      if (d.error) throw new Error(d.error)
      setData(d)
    } catch (e) {
      setError(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="lg-wrap">
      <form className="nb-search lg-search" onSubmit={(e) => { e.preventDefault(); go() }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="찾을 의안 내용을 적는다 — 예: 임산부 지원, 위원회 설치" />
        <button disabled={busy || !q.trim()}>검색</button>
      </form>
      {!data && !busy && <div className="lg-start"><p>22대 국회 국회예산정책처 회답에서 AI가 비슷한 의안을 골라 판정과 함께 보여 준다.</p></div>}
      {busy && <p className="lg-busy"><span className="ai-spinner small" />비슷한 선례를 찾는 중…</p>}
      {error && <p className="nb-error">{error}</p>}
      {data && !busy && (
        <div className="fd-bills">
          {data.how?.core?.length > 0 && (
            <p className="lg-how">
              AI 검색어 {data.how.core.map((w) => <span key={w} className="ai-q">{w}</span>)}
            </p>
          )}
          {data.bills.length === 0 && <p className="nb-muted">비슷한 선례를 찾지 못했다. 다른 말로 다시 찾는다.</p>}
          {data.bills.map((b) => <BillCard key={b.bill_no} b={b} />)}
        </div>
      )}
    </section>
  )
}

export default function FindPage() {
  const [tab, setTab] = useState('stats')
  const [cutoff, setCutoff] = useState(new Date().toISOString().slice(0, 10))
  return (
    <div className="sv-page">
      <header className="sv-head">
        <div className="sv-head-text">
          <h1>통계 · 유사 선례 찾기</h1>
          <p className="sv-meta">추계에 쓸 통계와 비슷한 의안의 국회예산정책처 판단을 찾는다. 기준일까지 공개·회답된 자료만 보여 준다.</p>
        </div>
        <label className="sv-date">기준일 <input type="date" value={cutoff} onChange={(e) => setCutoff(e.target.value || cutoff)} /></label>
      </header>
      <Tabs tabs={TABS} tab={tab} setTab={setTab} />
      {/* 탭을 바꿔도 검색 결과가 남게 둘 다 그려 두고 숨긴다 */}
      <div hidden={tab !== 'stats'}><LedgerSearch cutoff={cutoff} key={`s${cutoff}`} /></div>
      <div hidden={tab !== 'bills'}><BillSearch cutoff={cutoff} key={`b${cutoff}`} /></div>
    </div>
  )
}
