import { useEffect, useState } from 'react'
import DraftEdit, { DocView } from './DraftEdit.jsx'
import { ShowcaseNav } from './RunList.jsx'
import { Alerts, Basis, BillHead, FactorTable, Step, Support, Tabs, TriagePage, Verdict } from './reply.jsx'
import { Clauses, Compare, Dates, EvidenceTable, Formula, YearTable } from './sections.jsx'
import { Columns, UnitNote } from './Charts.jsx'
import { API, STATIC, factorCounts, paths, tone, won } from './util.js'

function NeedsInput({ needs, current, onSubmit, busy }) {
  const [vals, setVals] = useState(() => Object.fromEntries((needs || []).filter((n) => n.done).map((n) => [n.key || n.name, { ...n.current }])))
  if (!needs?.length) return null
  const open = needs.filter((n) => !n.done).length
  const set = (name, key, v) => setVals({ ...vals, [name]: { ...vals[name], [key]: v } })
  const filled = Object.fromEntries(Object.entries(vals).filter(([, v]) => String(v.value ?? '').trim() !== ''))
  return (
    <section className="sv-card sv-needs">
      <h3>{open ? '구해야 할 값' : '분석관이 넣은 값'} {open > 0 && <span className="sv-count">{open}</span>}</h3>
      {open > 0 && <p className="sv-sub">아래 값을 넣으면 바로 다시 계산한다.</p>}
      {needs.map((n) => { const k = n.key || n.name; return (
        <div key={k} className="ai-need">
          <div><b>{n.name}</b><p className="nb-muted">{tone(n.reason || n.who)}</p></div>
          <div className="ai-need-in">
            <input type="number" placeholder={n.label || '값'} value={vals[k]?.value ?? ''} onChange={(e) => set(k, 'value', e.target.value)} />
            {n.key && <input type="number" placeholder={`기준연도 (비우면 ${n.year})`} value={vals[k]?.year ?? ''} onChange={(e) => set(k, 'year', e.target.value)} />}
            {n.key && <select value={vals[k]?.growth ?? ''} onChange={(e) => set(k, 'growth', e.target.value)}>
              <option value="">인상: 설계대로</option><option value="임금">명목임금 전망</option><option value="물가">소비자물가 전망</option><option value="고정">고정</option>
            </select>}
          </div>
          <div className="ai-need-in">
            <input placeholder="출처 (기관 · 자료명 · 기준시점)" value={vals[k]?.source ?? ''} onChange={(e) => set(k, 'source', e.target.value)} />
            {!n.key && <label className="sv-check"><input type="checkbox" checked={!!vals[k]?.accumulate} onChange={(e) => set(k, 'accumulate', e.target.checked)} /> 해마다 새로 생기는 인원(누적)</label>}
            {n.rates?.length > 0 && <label className="sv-check"><input type="checkbox" checked={!!vals[k]?.apply_rates} onChange={(e) => set(k, 'apply_rates', e.target.checked)} /> 전체 모집단 — 비율({n.rates.join(' × ')}) 곱하기</label>}
          </div>
        </div>
      ) })}
      <div className="sv-card-foot"><button className="sv-btn primary" disabled={busy} onClick={() => onSubmit({ ...(current || {}), ...filled })}>{busy ? '계산 중…' : '다시 계산'}</button></div>
    </section>
  )
}

function EditValues({ rows, current, onSubmit, busy }) {
  const [vals, setVals] = useState({})
  if (!rows?.length) return null
  const groups = [...new Set(rows.map((r) => r.group))]
  const changed = Object.fromEntries(Object.entries(vals).filter(([, v]) => String(v).trim() !== '').map(([k, v]) => [k, { value: v, source: '분석관 입력' }]))
  return (
    <details className="sv-card sv-fold">
      <summary>값 고쳐서 다시 계산 <span className="sv-count">{rows.length}</span></summary>
      <p className="sv-sub">바꾼 값으로 다시 계산한다.</p>
      {groups.map((g) => (
        <div key={g} className="sv-edit-group">
          <b>{g}</b>
          <div className="sv-edit-row">
            {rows.filter((r) => r.group === g).map((r) => (
              <label key={r.key}>
                <span>{r.label}{r.unit ? ` (${r.unit})` : ''}</span>
                <input type="number" placeholder={String(r.value)} value={vals[r.key] ?? ''} onChange={(e) => setVals({ ...vals, [r.key]: e.target.value })} />
              </label>
            ))}
          </div>
        </div>
      ))}
      <div className="sv-card-foot"><button className="sv-btn primary" disabled={busy || !Object.keys(changed).length} onClick={() => onSubmit({ ...(current || {}), ...changed })}>{busy ? '계산 중…' : '다시 계산'}</button></div>
    </details>
  )
}

// 부처 자료 요청(추계 보류): '무슨 값이 필요한지 → 바로 입력'. 부처에 보낼 요청 목록 전문은 접어 둔다
const blank = (r) => !Number(r.value)
const ofAsk = (rows, q) => (rows || []).filter((r) => r.group.includes(q.clause_id))

function AskValues({ reply, rows, current, onSubmit, busy }) {
  const asks = reply?.asks ?? []
  const all = asks.flatMap((q) => ofAsk(rows, q))
  // 이미 채운 값은 흐린 안내문이 아니라 실제 값으로 넣어 둔다 — 바꾼 칸만 다시 계산에 보낸다
  const [vals, setVals] = useState(() => Object.fromEntries(all.filter((r) => !blank(r)).map((r) => [r.key, String(r.value)])))
  const [hint, setHint] = useState('')
  if (!asks.length) return null
  const orig = Object.fromEntries(all.map((r) => [r.key, blank(r) ? '' : String(r.value)]))
  const changed = Object.fromEntries(Object.entries(vals).filter(([k, v]) => String(v).trim() !== '' && String(v) !== orig[k])
    .map(([k, v]) => [k, { value: v, source: '부처 자료(분석관 입력)' }]))
  const submit = () => {
    const empty = all.filter((r) => blank(r) && !String(vals[r.key] ?? '').trim())
    if (empty.length) return setHint(`${empty.map((r) => name(r)[0]).join(', ')} 값이 필요하다.`)
    setHint('')
    onSubmit({ ...(current || {}), ...changed })
  }
  return (
    <section className="sv-card sv-asks">
      <h3>필요한 값</h3>
      {asks.map((q) => {
        const mine = ofAsk(rows, q)
        const ordered = [...mine.filter(blank), ...mine.filter((r) => !blank(r))]
        return (
          <div key={q.clause_id} className="sv-ask">
            <p className="sv-ask-lead"><span className="sv-ministry">{q.ministry}</span> 자료를 넣으면 바로 계산한다.</p>
            {ordered.map((r) => { const [n, sub] = name(r); const need = blank(r); return (
              <div key={r.key} className={`sv-ask-row${need ? ' need' : ''}`}>
                <div>
                  <b>{n}{r.unit ? ` (${r.unit})` : ''}</b><span className="sv-ask-tag">{need ? '부처 자료 필요' : '선례 값'}</span>
                  {sub && <small>{sub}</small>}
                </div>
                {STATIC ? <em>{need ? '—' : Number(r.value).toLocaleString('ko-KR')}</em>
                  : <input type="number" placeholder={need ? '값 입력' : ''} value={vals[r.key] ?? ''} onChange={(e) => setVals({ ...vals, [r.key]: e.target.value })} />}
              </div>
            ) })}
            {!mine.length && <ul className="sv-ask-items">{q.items.map((it) => <li key={it}>{it}</li>)}</ul>}
            <details className="sv-ask-more"><summary>계산식 · 부처 요청 목록</summary>
              <p className="sv-ask-formula"><span>계산</span>{q.formula}</p>
              <ul className="sv-ask-items">{q.items.map((it) => <li key={it}>{it}</li>)}</ul>
              <p className="sv-ask-formula">부처도 값이 없으면 3호(추계 곤란)로 회답한다.</p>
            </details>
          </div>
        )
      })}
      {!STATIC && all.length > 0 && (
        <div className="sv-card-foot">
          {hint && <span className="sv-ask-hint">{hint}</span>}
          <button className="sv-btn primary" disabled={busy} onClick={submit}>{busy ? '계산 중…' : '계산하기'}</button>
        </div>
      )}
    </section>
  )
}
// '추가 대상 인원(70세 이상 …)' → 이름은 굵게, 괄호 속 설명은 아래 줄에
function name(r) { const m = r.label.match(/^([^(]+)\((.+)\)$/); return m ? [m[1].trim(), m[2]] : [r.label, ''] }

function Review({ data }) {
  const items = [
    ...data.ai.checks.filter((c) => !c.ok).map((c) => `${c.item}: ${tone(c.text)}`),
    ...data.sources.filter((s) => ['assumption', 'missing'].includes(s.grade_key)).map((s) => `${s.name}: ‘${s.grade}’ 근거 — 원 통계로 대체 검토`),
  ]
  if (!items.length) return null
  return (
    <section className="sv-card">
      <h3>검토 필요 사항 <span className="sv-count">{items.length}</span></h3>
      <ul className="sv-plain">{items.map((t) => <li key={t}>{t}</li>)}</ul>
    </section>
  )
}

const TABS = [
  ['summary', '요약'],
  ['draft', '초안'],
  ['evidence', '근거'],
  ['clauses', '조문'],
  ['compare', '공식 추계 대조'],
]

export default function RunPage({ runId, onPick }) {
  const [state, setState] = useState(null)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('summary')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let live = true
    fetch(paths.run(runId)).then((r) => r.json())
      .then((d) => { if (live) (d.error ? setError(d.error) : setState(d)) })
      .catch(() => live && setError('결과를 불러오지 못했다.'))
    return () => { live = false }
  }, [runId])

  if (error) return <p className="nb-error">{error}</p>
  if (!state) return <p className="nb-loading">불러오는 중…</p>
  if (state.case.kind === 'triage') return <><TriagePage state={state} runId={runId} /><ShowcaseNav runId={runId} /></>
  const data = state.case
  const r = data.reply
  const pick = (s) => onPick(s && { ...s, cutoff: data.cutoff })
  const pdf = STATIC ? null : paths.pdf(runId) // 보관본은 PDF를 못 열어 의안정보시스템 쪽으로 보낸다
  const original = STATIC ? data.bill.link : pdf
  const report = paths.report(runId)
  const scen = Object.entries(data.scenarios)
  const main = scen[0]?.[1] ?? { total: 0, by_year: {} }
  const years = Object.keys(main.by_year ?? {}).sort()
  const upper = data.scenarios['상한']
  const needs = data.ai.needs_input?.filter((n) => !n.done).length ?? 0
  const asks = r?.asks?.length ?? 0
  const missing = data.ai.missing_factors ?? []
  const hasAmount = main.total > 0 && years.length > 0
  const tabs = TABS.filter(([k]) => k !== 'compare' || data.answer)
  const editRows = data.ai.editable?.filter((e) => !(r?.asks ?? []).some((q) => e.group.includes(q.clause_id)))

  const recompute = async (vals) => {
    setBusy(true)
    try {
      const res = await fetch(`${API}/api/nabo/ai/recompute`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ run_id: runId, overrides: vals }) })
      const c = await res.json()
      if (c.error) throw new Error(c.error)
      setState({ ...state, case: c })
    } catch (e) {
      setError(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const amountSub = [
    upper && `상한 ${won(upper.total)}`,
    main.local > 0 && `국비 ${won(main.national)} · 지방비 ${won(main.local)}`,
    hasAmount && asks > 0 && '부처 자료 요청분 제외',
  ].filter(Boolean).join(' · ')
  const shift = !STATIC && years.length > 1 && (
    <div className="sv-shift">
      {[-1, 1].map((d) => <button key={d} disabled={busy} title="추계 시작 연도를 바꿔 다시 계산(AI 호출 없음)"
        onClick={() => recompute({ ...(data.ai.overrides || {}), '추계 시작 연도': { value: Number(years[0]) + d, source: '분석관 지정' } })}>
        {d < 0 ? '◀ 1년 앞' : '1년 뒤 ▶'}</button>)}
    </div>
  )

  return (
    <div className={`sv-page${tab === 'draft' ? ' sv-wide' : ''}`}>
      <ShowcaseNav runId={runId} />
      <BillHead bill={data.bill}>
        {original && <a className="sv-btn ghost" href={original} target="_blank" rel="noreferrer">의안 원문</a>}
        {!STATIC && <a className="sv-btn ghost" href={`${report}?format=hwpx`}>HWPX</a>}
        {!STATIC && <a className="sv-btn ghost" href={`${report}?format=pdf`}>PDF</a>}
        {!STATIC && <a className="sv-btn primary" href={report} target="_blank" rel="noreferrer">비용추계서 초안</a>}
      </BillHead>

      <Verdict kind={r?.kind ?? '비용추계서'} label={r?.partial ? '일부추계' : r?.label} note={data.ai.summary} cells={[
        { k: `추가재정소요${scen.length > 1 ? ` (${scen[0][0]})` : ''}`,
          v: main.total > 0 ? won(main.total) : asks ? '부처 자료 대기' : '—', tone: main.total > 0 ? '' : 'muted', sub: amountSub },
        hasAmount && { k: '추계기간', v: years.length === 1 ? `${years[0]}년` : `${years[0]}~${years.at(-1)}`,
          sub: years.length > 1 ? `${years.length}년 · 연평균 ${won(main.total / years.length)}` : '단년도', extra: shift },
        r?.factors?.length > 0 && { k: '재정수반요인', v: `${r.factors.length}개`, sub: factorCounts(r) },
      ]} />

      <Tabs tabs={tabs} tab={tab} setTab={setTab} />

      {tab === 'summary' && (
        <div className="sv-stack">
          <Alerts reply={r} extra={[
            needs > 0 && `근거를 찾지 못한 값 ${needs}개 — 3단계에서 값을 넣으면 다시 계산한다.`,
            !asks && missing.length > 0 && `금액에 넣지 못한 요인 — ${missing.map((m) => m.clause_id).join(', ')}`,
          ]} />
          {r && (
            <Step n={1} title="요인 판정" lead="조문마다 추계할지, 미첨부(3호 등)로 둘지 정한다.">
              <section className="sv-card"><FactorTable reply={r} /></section>
            </Step>
          )}
          <Step n={2} title="금액 계산" lead={hasAmount ? '추계 대상 요인만 연도별로 계산한다.' : asks ? '부처 자료가 오면 계산한다.' : '계산할 금액이 없다.'}>
            <AskValues key={JSON.stringify(data.ai.editable)} reply={r} rows={data.ai.editable} current={data.ai.overrides} onSubmit={recompute} busy={busy} />
            {hasAmount && (
              <section className="sv-card">
                <h3>연도별 추가재정소요 <UnitNote unit="원" /></h3>
                {years.length > 1 && <Columns points={years.map((y) => ({ x: `${y}년`, v: main.by_year[y] ?? 0 }))} />}
                <YearTable data={data} />
                {data.ai.payment_years_why && <p className="sv-sub">{tone(data.ai.payment_years_why)}</p>}
              </section>
            )}
          </Step>
          {!STATIC && (data.ai.needs_input?.length > 0 || editRows?.length > 0) && (
            <Step n={3} title="값 확인 · 다시 계산" lead="근거가 없는 값이나 바꿀 값을 넣으면 바로 다시 계산한다.">
              <NeedsInput key={JSON.stringify(data.ai.needs_input)} needs={data.ai.needs_input} current={data.ai.overrides} onSubmit={recompute} busy={busy} />
              <EditValues key={JSON.stringify(data.ai.editable)} current={data.ai.overrides} onSubmit={recompute} busy={busy} rows={editRows} />
            </Step>
          )}
        </div>
      )}
      {tab === 'draft' && !STATIC && <DraftEdit runId={runId} edits={data.ai.edits} report={report} onDone={(run) => run && setState(run)} />}
      {tab === 'draft' && STATIC && <DocView src={report} title="비용추계서 초안" />}
      {tab === 'evidence' && (
        <div className="sv-stack">
          {data.formula.tokens.length > 0 && <section className="sv-card"><h3>산식 <small>숫자를 누르면 출처</small></h3><Formula data={data} onPick={pick} /></section>}
          {data.sources.length > 0 && <section className="sv-card"><h3>근거표</h3><EvidenceTable data={data} pdf={pdf} onPick={pick} /></section>}
          {data.sources.length > 0 && <section className="sv-card"><h3>공개일</h3><Dates data={data} onPick={pick} /></section>}
          <Support support={data.support} />
          <Basis basis={data.basis} />
          <Review data={data} />
        </div>
      )}
      {tab === 'clauses' && <section className="sv-card"><h3>재정수반 조문</h3><Clauses data={data} pdf={pdf} /></section>}
      {tab === 'compare' && data.answer && <section className="sv-card"><h3>국회예산정책처 추계서와 대조</h3><Compare data={data} /></section>}
    </div>
  )
}
