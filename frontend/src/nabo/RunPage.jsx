import { useEffect, useState } from 'react'
import { Pipeline } from './Pipeline.jsx'
import { FactorTable, ReplyBadge, Support, TriagePage, Basis } from './reply.jsx'
import { Clauses, Compare, Dates, EvidenceTable, Formula, YearTable } from './sections.jsx'
import { API, STATIC, paths, pct, won } from './util.js'

function NeedsInput({ needs, current, onSubmit, busy }) {
  const [vals, setVals] = useState(() => Object.fromEntries((needs || []).filter((n) => n.done).map((n) => [n.key || n.name, { ...n.current }])))
  if (!needs?.length) return null
  const open = needs.filter((n) => !n.done).length
  const set = (name, key, v) => setVals({ ...vals, [name]: { ...vals[name], [key]: v } })
  const filled = Object.fromEntries(Object.entries(vals).filter(([, v]) => String(v.value ?? '').trim() !== ''))
  return (
    <div className="sv-card sv-needs">
      <h3>{open ? `근거를 찾지 못한 값 ${open}개` : '분석관이 넣은 값'}</h3>
      <p className="nb-muted">값과 출처를 넣으면 다시 계산해요. AI를 다시 호출하지 않고, 출처에는 “사용자 입력”으로 남아요.</p>
      {needs.map((n) => { const k = n.key || n.name; return (
        <div key={k} className="ai-need">
          <div><b>{n.name}</b><p className="nb-muted">{n.who}</p><p className="nb-note">{n.reason}</p></div>
          <input type="number" placeholder={n.label || '인원(명)'} value={vals[k]?.value ?? ''} onChange={(e) => set(k, 'value', e.target.value)} />
          {n.key && <input type="number" placeholder={`기준연도 (비우면 ${n.year})`} value={vals[k]?.year ?? ''} onChange={(e) => set(k, 'year', e.target.value)} />}
          {n.key && <select value={vals[k]?.growth ?? ''} onChange={(e) => set(k, 'growth', e.target.value)}>
            <option value="">인상: 설계대로</option><option value="임금">명목임금 전망</option><option value="물가">소비자물가 전망</option><option value="고정">고정</option>
          </select>}
          {!n.key && <label className="nb-muted"><input type="checkbox" checked={!!vals[k]?.accumulate} onChange={(e) => set(k, 'accumulate', e.target.checked)} /> 넣은 값이 해마다 새로 생기는 인원이면 체크 — 지급 연도마다 누적해요</label>}
          <input placeholder="출처 (기관 · 자료명 · 기준시점)" value={vals[k]?.source ?? ''} onChange={(e) => set(k, 'source', e.target.value)} />
          {n.rates?.length > 0 && <label className="nb-muted"><input type="checkbox" checked={!!vals[k]?.apply_rates} onChange={(e) => set(k, 'apply_rates', e.target.checked)} /> 넣은 값이 전체 모집단이면 체크 — 고른 비율({n.rates.join(' × ')})을 곱해요</label>}
        </div>
      ) })}
      <button className="sv-btn primary" disabled={busy} onClick={() => onSubmit({ ...(current || {}), ...filled })}>{busy ? '계산 중…' : '이 값으로 다시 계산'}</button>
    </div>
  )
}

function EditValues({ rows, current, onSubmit, busy }) {
  const [vals, setVals] = useState({})
  if (!rows?.length) return null
  const groups = [...new Set(rows.map((r) => r.group))]
  const changed = Object.fromEntries(Object.entries(vals).filter(([, v]) => String(v).trim() !== '').map(([k, v]) => [k, { value: v, source: '분석관 입력' }]))
  return (
    <div className="sv-card sv-needs">
      <h3>값 고쳐서 다시 계산</h3>
      <p className="nb-muted">칸의 값을 바꾸면 AI를 다시 부르지 않고 바로 다시 계산해요. ‘부처 확인 필요’ 칸은 부처 자료를 받아 넣어 주세요.</p>
      {groups.map((g) => (
        <div key={g} className="sv-edit-group">
          <b>{g}</b>
          <div className="sv-edit-row">
            {rows.filter((r) => r.group === g).map((r) => (
              <label key={r.key}>
                <span>{r.label}{r.unit ? ` (${r.unit})` : ''}{r.basis ? ` · ${r.basis}` : ''}</span>
                <input type="number" placeholder={String(r.value)} value={vals[r.key] ?? ''} onChange={(e) => setVals({ ...vals, [r.key]: e.target.value })} />
              </label>
            ))}
          </div>
        </div>
      ))}
      <button className="sv-btn primary" disabled={busy || !Object.keys(changed).length} onClick={() => onSubmit({ ...(current || {}), ...changed })}>{busy ? '계산 중…' : '이 값으로 다시 계산'}</button>
    </div>
  )
}

function AiEdit({ runId, edits, report, onDone }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [res, setRes] = useState(null)
  const [err, setErr] = useState('')
  const send = async (path, body) => {
    setBusy(true)
    setErr('')
    try {
      const r = await fetch(`${API}/api/nabo/ai/${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const j = await r.json()
      if (j.error) throw new Error(j.error)
      setRes(j)
      if (path === 'edit' && j.changed) setText('')
      onDone(j.run)
    } catch (e) {
      setErr(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="sv-card wide sv-aiedit">
      <h3>AI로 초안 고치기</h3>
      <p className="nb-muted">말로 지시하면 비용추계서 초안을 고쳐요. 단가·대상 수 같은 값은 계산 칸을 바꿔 다시 계산하고, 문장은 문단만 고쳐요. 표는 계산 결과라 직접 고치지 않아요.</p>
      <textarea rows={3} value={text} disabled={busy} placeholder="예: 미설치 보호구역 수는 경찰청 자료 5,846곳으로 넣어 줘 / Ⅲ-2의 추계기간 설명을 더 짧게 써 줘"
        onChange={(e) => setText(e.target.value)} />
      <div className="sv-aiedit-bar">
        <button className="sv-btn primary" disabled={busy || !text.trim()} onClick={() => send('edit', { run_id: runId, instruction: text })}>{busy ? '고치는 중…' : '고치기'}</button>
        {edits?.length > 0 && <button className="sv-btn" disabled={busy} onClick={() => send('edit/undo', { run_id: runId })}>마지막 수정 되돌리기</button>}
        <a className="sv-btn" href={report} target="_blank" rel="noreferrer">고친 초안 보기</a>
        <a className="sv-btn" href={`${report}?format=hwpx`}>한글 받기</a>
      </div>
      {err && <p className="nb-error">{err}</p>}
      {res && (res.undone != null ? <p className="nb-muted">{res.undone ? `${res.undone}번째 수정(“${res.instruction}”)을 되돌렸어요.` : '되돌릴 수정이 없어요.'}</p> : (
        <div className="sv-aiedit-res">
          <p>{res.reply}</p>
          {res.applied?.length > 0 && <ul>{res.applied.map((a, i) => <li key={i}>{a}</li>)}</ul>}
          {!res.changed && <p className="nb-muted">고친 곳이 없어요.</p>}
          {res.warnings?.length > 0 && <ul className="warn">{res.warnings.map((w, i) => <li key={i}>⚠ {w}</li>)}</ul>}
        </div>
      ))}
      {edits?.length > 0 && (
        <details>
          <summary>수정 기록 {edits.length}회</summary>
          <ol>{edits.map((e) => <li key={e.no}>{e.at} · “{e.instruction}” — {e.applied.join(' / ')}{e.warnings?.length ? ` (경고 ${e.warnings.length})` : ''}</li>)}</ol>
        </details>
      )}
    </div>
  )
}

function Review({ data }) {
  const items = [
    ...data.ai.checks.filter((c) => !c.ok).map((c) => `${c.item}: ${c.text}`),
    ...data.sources.filter((s) => ['assumption', 'missing'].includes(s.grade_key)).map((s) => `${s.name}: ‘${s.grade}’ 근거 — 원 통계로 대체 검토`),
  ]
  return (
    <div className="sv-card">
      <h3>검토 필요 사항</h3>
      {items.length ? <ul className="sv-plain">{items.map((t) => <li key={t}>{t}</li>)}</ul>
        : <p className="nb-ok">자동 검증에서 확인이 필요한 항목이 없어요.</p>}
    </div>
  )
}

const TABS = [
  ['summary', '요약'],
  ['evidence', '산식 · 근거'],
  ['clauses', '조문'],
  ['process', '처리 과정'],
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
      .catch(() => live && setError('결과를 불러오지 못했어요.'))
    return () => { live = false }
  }, [runId])

  if (error) return <p className="nb-error">{error}</p>
  if (!state) return <p className="nb-loading">불러오는 중…</p>
  if (state.case.kind === 'triage') return <TriagePage state={state} runId={runId} />
  const data = state.case
  const pick = (s) => onPick(s && { ...s, cutoff: data.cutoff })
  const pdf = paths.pdf(runId)
  const report = paths.report(runId)
  const scen = Object.entries(data.scenarios)
  const main = scen[0][1]
  const years = Object.keys(main.by_year).sort()
  const upper = data.scenarios['상한']
  const needs = data.ai.needs_input?.filter((n) => !n.done).length ?? 0
  const tabs = TABS.filter(([k]) => k !== 'compare' || data.answer)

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

  return (
    <div className="sv-page">
      <div className="sv-head">
        <div>
          <p className="sv-crumb"><a href="#/runs">추계 내역</a> › {data.bill.no}</p>
          <h1>{data.bill.title}</h1>
          <p className="nb-muted">{[data.bill.proposer, `의안번호 ${data.bill.no}`, `발의 ${data.bill.propose_date}`, data.bill.committee].filter(Boolean).join(' · ')}</p>
        </div>
        <div className="sv-actions">
          {data.reply && <ReplyBadge kind={data.reply.kind} />}
          <span className={`sv-status ${needs || data.ai.status === 'partial' ? 'warn' : 'ok'}`}>{needs ? `입력 필요 ${needs}` : data.ai.status === 'partial' ? `일부 요인 미산출 ${data.ai.missing_factors?.length ?? ''}` : '추계 완료'}</span>
          <a className="sv-btn" href={pdf} target="_blank" rel="noreferrer">의안 원문</a>
          {!STATIC && <a className="sv-btn" href={`${report}?format=hwpx`}>한글 받기</a>}
          {!STATIC && <a className="sv-btn" href={`${report}?format=doc`}>Word 받기</a>}
          <a className="sv-btn primary" href={report} target="_blank" rel="noreferrer">비용추계서 초안</a>
        </div>
      </div>

      <div className="sv-kpis">
        <div className="sv-kpi main">
          <span>추가재정소요{scen.length > 1 ? ` (${scen[0][0]})` : ''}</span>
          <b>{won(main.total)}</b>
          {upper && <small>상한 {won(upper.total)}</small>}
        </div>
        {main.local > 0 && <div className="sv-kpi"><span>국비</span><b>{won(main.national)}</b><small>지방비 {won(main.local)}</small></div>}
        <div className="sv-kpi"><span>추계기간</span><b>{years.length === 1 ? `${years[0]}년` : `${years[0]}~${years[years.length - 1]}`}</b><small>{years.length === 1 ? '단년도' : `${years.length}년 · 연평균 ${won(main.total / years.length)}`}</small>
          {!STATIC && years.length > 1 && <div className="sv-shift">
            {[-1, 1].map((d) => <button key={d} disabled={busy} title="추계 시작 연도를 바꿔 다시 계산합니다(AI 호출 없음)"
              onClick={() => recompute({ ...(data.ai.overrides || {}), '추계 시작 연도': { value: Number(years[0]) + d, source: '분석관 지정' } })}>
              {d < 0 ? '◀ 1년 앞으로' : '1년 뒤로 ▶'}</button>)}
          </div>}
        </div>
        <div className="sv-kpi"><span>근거</span><b>{data.sources.length}개</b><small>발의일 이전 공개 {data.sources.filter((s) => s.before_cutoff).length}개</small></div>
        {data.answer && <div className="sv-kpi"><span>공식 추계 대비</span><b>{pct(data.answer.error_pct)}</b><small>국회예산정책처 {won(Object.values(data.answer.scenarios)[0])}</small></div>}
      </div>

      <nav className="sv-tabs">
        {tabs.map(([k, label]) => (
          <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{label}</button>
        ))}
      </nav>

      {tab === 'summary' && (
        <div className="sv-grid">
          <div className="sv-card wide">
            <h3>추계 결과</h3>
            <p className="sv-lead">{data.ai.summary}</p>
            <YearTable data={data} />
          </div>
          <div className="sv-card wide">
            <h3>산식</h3>
            <Formula data={data} onPick={pick} />
            {data.ai.payment_years_why && <p className="nb-muted">추계기간 판단: {data.ai.payment_years_why}</p>}
          </div>
          {!STATIC && <NeedsInput key={JSON.stringify(data.ai.needs_input)} needs={data.ai.needs_input} current={data.ai.overrides} onSubmit={recompute} busy={busy} />}
          {!STATIC && <AiEdit runId={runId} edits={data.ai.edits} report={report} onDone={(run) => run && setState(run)} />}
          {!STATIC && <EditValues key={JSON.stringify(data.ai.editable)} rows={data.ai.editable} current={data.ai.overrides} onSubmit={recompute} busy={busy} />}
          {data.reply && (
            <div className="sv-card wide">
              <h3>재정수반요인별 추계 여부{data.reply.partial ? ' · 일부추계' : ''}</h3>
              <p className="nb-muted">추계한 요인은 위 금액에 들어 있고, 나머지 요인은 판단 사유와 함께 비용추계서 Ⅲ-1 표에 들어가요.</p>
              <FactorTable reply={data.reply} />
            </div>
          )}
          <Basis basis={data.basis} />
          <Support support={data.support} />
          <Review data={data} />
        </div>
      )}
      {tab === 'evidence' && (
        <div className="sv-grid">
          <div className="sv-card wide"><h3>산식 — 숫자를 누르면 출처</h3><Formula data={data} onPick={pick} /></div>
          <div className="sv-card wide"><h3>근거표</h3><EvidenceTable data={data} pdf={pdf} onPick={pick} /></div>
          <div className="sv-card wide"><h3>공개일</h3><Dates data={data} onPick={pick} /></div>
        </div>
      )}
      {tab === 'clauses' && <div className="sv-card"><h3>재정수반 조문 (원문 대조 완료)</h3><Clauses data={data} pdf={pdf} /></div>}
      {tab === 'process' && (
        <div className="sv-card">
          <h3>처리 과정</h3>
          <p className="nb-muted">모델 {data.ai.model} · {state.created} 실행. AI의 판단과 코드 검증 결과를 단계별로 기록해요.</p>
          <Pipeline events={state.events} running={false} />
        </div>
      )}
      {tab === 'compare' && data.answer && <div className="sv-card"><h3>국회예산정책처 추계서와 대조</h3><Compare data={data} /></div>}
    </div>
  )
}
