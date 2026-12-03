import { useState } from 'react'
import { Columns, HBars, LineChart, UnitNote } from './Charts.jsx'
import { GradeBadge, ValueView } from './parts.jsx'
import { API, compact, num, tone } from './util.js'

// 통계 찾기 결과: 같은 지표는 한 카드로 묶어 최신 값 · 추이 그래프 · 지역별 막대 · 표로 보여 준다(숫자 나열 대신)
const baseOf = (name) => {
  const i = name.lastIndexOf(' — ')
  return i > 0 ? [name.slice(0, i), name.slice(i + 3)] : [name, '']
}
// '2024-12-31' · '2025' · '2025년' → 그래프 가로축 위치
const timeOf = (s) => {
  const m = String(s ?? '').match(/^(\d{4})(?:[-.]\s*(\d{1,2}))?/)
  return m ? +m[1] + (m[2] ? (+m[2] - 1) / 12 : 0) : null
}
// 가로축 글자: 연말이면 '2024', 아니면 '2026.9'
const xLabel = (asOf) => {
  const m = String(asOf ?? '').match(/^(\d{4})(?:-(\d{2}))?/)
  if (!m) return String(asOf ?? '')
  return !m[2] || m[2] === '12' ? m[1] : `${m[1]}.${+m[2]}`
}
const cleanNote = (t) => (t || '').replace(/\s*·\s*검색어:.*$/, '').replace(/KOSIS 오픈API 수집\.?\s*/, '').trim()

function dictPoints(value) {
  const e = Object.entries(value).filter(([, v]) => typeof v === 'number')
  if (e.length < 2 || e.length !== Object.keys(value).length) return null
  const timed = e.every(([k]) => /^\d{4}/.test(k))
  return {
    timed,
    points: e.map(([k, v]) => {
      const y = k.match(/^\d{4}/)?.[0]
      return timed ? { x: y, label: `${y}년`, v, t: +y } : { x: k, label: k, v }
    }),
  }
}

function buildCards(rows) {
  const cards = []
  const groups = new Map()
  for (const r of rows) {
    if (typeof r.value === 'number') {
      const [base, region] = baseOf(r.name)
      const k = `${base}|${r.unit}`
      if (!groups.has(k)) { const c = { kind: 'group', key: k, base, unit: r.unit, rows: [] }; groups.set(k, c); cards.push(c) }
      groups.get(k).rows.push({ ...r, region })
    } else {
      cards.push({ kind: 'one', key: r.id, base: r.name, unit: r.unit, rows: [r] })
    }
  }
  return cards
}

// 카드 하나에 그릴 것: 추이(series) · 항목 비교(bars) · 표(table)
function shape(card) {
  if (card.kind === 'one') {
    const r = card.rows[0]
    const dp = r.value && typeof r.value === 'object' && !Array.isArray(r.value) ? dictPoints(r.value) : null
    return {
      title: card.base,
      series: dp?.timed ? dp.points.sort((a, b) => a.t - b.t) : [],
      bars: dp && !dp.timed ? dp.points : [],
      barsTitle: '항목별',
      table: (dp?.points ?? []).map((p) => ({ ...r, v: p.v, when: p.label, key: p.x })),
      raw: dp ? null : r,
    }
  }
  const byRegion = {}
  for (const r of card.rows) (byRegion[r.region] ??= []).push(r)
  const names = Object.keys(byRegion)
  const main = names.includes('전국') ? '전국' : [...names].sort((a, b) => byRegion[b].length - byRegion[a].length)[0]
  const seen = new Set()
  const series = byRegion[main]
    .filter((r) => !seen.has(String(r.as_of)) && seen.add(String(r.as_of)))
    .map((r) => ({ x: xLabel(r.as_of), label: r.as_of_ko || xLabel(r.as_of), v: r.value, t: timeOf(r.as_of), row: r }))
    .sort((a, b) => (a.t ?? 0) - (b.t ?? 0))
  const others = card.rows.filter((r) => r.region !== main)
  const at = others.map((r) => String(r.as_of)).sort().at(-1)
  const bars = others.filter((r) => String(r.as_of) === at).map((r) => ({ label: r.region, v: r.value, row: r })).sort((a, b) => b.v - a.v)
  return {
    title: main && names.length === 1 ? `${card.base} — ${main}` : card.base,
    seriesTitle: names.length > 1 && main ? `${main} 추이` : '추이',
    series,
    bars,
    barsTitle: `지역별${bars[0]?.row.as_of_ko ? ` (${bars[0].row.as_of_ko})` : ''}`,
    table: [...series.map((p) => ({ ...p.row, v: p.v, when: p.label })).reverse(), ...bars.map((p) => ({ ...p.row, v: p.v, when: p.row.as_of_ko, key: 'r' }))],
    hasRegion: names.length > 1,
    single: series.length === 1 ? series[0] : null,
  }
}

function Delta({ cur, prev, unit }) {
  if (!prev?.v || (unit ?? '').startsWith('%')) return null
  const d = ((cur.v - prev.v) / Math.abs(prev.v)) * 100
  if (!Number.isFinite(d)) return null
  return <span className={`st-delta ${d > 0 ? 'up' : d < 0 ? 'down' : ''}`}>{d > 0 ? '▲' : d < 0 ? '▼' : '–'} {Math.abs(d).toFixed(1)}% <small>{prev.label} 대비</small></span>
}

function Sources({ rows }) {
  const r = rows[0]
  const pubs = [...new Set(rows.map((x) => x.published_at).filter(Boolean))].sort()
  return (
    <p className="st-src">
      <GradeBadge gradeKey={r.grade_key}>{r.grade}</GradeBadge>
      <span className="st-where" title={r.where}>{(r.where || '').replace(/\s*\d{4}년\s*\d{0,2}월?말?\s*$/, '')}</span>
      {pubs.length > 0 && <span>공개 {pubs.length > 1 ? `${pubs[0]} ~ ${pubs.at(-1)}` : pubs[0]}</span>}
    </p>
  )
}

function Table({ rows, unit, region, note }) {
  return (
    <div className="st-tablewrap">
      <div className="nb-evi-wrap">
        <table className="st-table">
          <thead><tr><th>기준시점</th>{region && <th>지역</th>}<th className="r">값{unit ? ` (${unit})` : ''}</th><th>출처</th><th>공개일</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id + (r.key ?? '')}>
                <td>{r.when}</td>
                {region && <td>{r.region || '—'}</td>}
                <td className="r"><b>{typeof r.v === 'number' ? r.v.toLocaleString('ko-KR') : String(r.v)}</b></td>
                <td>{r.url ? <a href={r.url} target="_blank" rel="noreferrer">{r.where} ↗</a> : r.where}</td>
                <td>{r.published_at ?? '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {note && <p className="st-note">참고 · {note}</p>}
    </div>
  )
}

function StatCard({ card }) {
  const [open, setOpen] = useState(false)
  const s = shape(card)
  const full = card.unit || ''
  const unit = full.replace(/\s*\(.*\)$/, '') // '명(65세 이상 인구)' → 숫자 옆에는 '명', 설명은 '단위:'에
  const few = s.series.length <= 3
  const first = card.rows[0]
  const hero = s.series.at(-1)
  const note = cleanNote(first.note)
  return (
    <article className={`st-card g-${first.grade_key}`}>
      <header className="st-head">
        <div className="st-title">
          <h4>{s.title}</h4>
          <Sources rows={card.rows} />
        </div>
        {hero && (
          <div className="st-hero">
            <b>{compact(hero.v, unit)}</b>
            <small>{compact(hero.v, unit) === num(hero.v, unit) ? '' : `${num(hero.v, unit)} · `}{hero.label} 기준</small>
            {s.series.length > 1 && <Delta cur={hero} prev={s.series.at(-2)} unit={unit} />}
          </div>
        )}
      </header>
      {s.raw && <div className="st-fallback"><ValueView value={s.raw.value} unit={s.raw.unit} /></div>}
      {(s.series.length > 1 || s.bars.length > 1) && (
        <div className="st-charts">
          {s.series.length > 1 && (
            <figure className={few ? 'st-few' : ''}>
              <figcaption><span>{few ? (s.seriesTitle ?? '추이').replace('추이', '비교') : s.seriesTitle ?? '추이'} · {s.series[0].label} ~ {hero.label}</span><UnitNote unit={full} /></figcaption>
              {few ? <Columns points={s.series.map((p) => ({ ...p, x: p.label }))} unit={unit} height={180} /> : <LineChart points={s.series} unit={unit} />}
            </figure>
          )}
          {s.bars.length > 1 && (
            <figure>
              <figcaption><span>{s.barsTitle}</span><UnitNote unit={full} /></figcaption>
              <HBars rows={s.bars} unit={unit} />
            </figure>
          )}
        </div>
      )}
      <div className="st-foot">
        {s.table.length > 1 && <button type="button" className="st-toggle" onClick={() => setOpen(!open)}>{open ? '표 닫기' : `표로 보기 (${s.table.length}개 값)`}</button>}
        {first.url && <a className="st-link" href={first.url} target="_blank" rel="noreferrer">원자료 열기 ↗</a>}
      </div>
      {open && <Table rows={s.table} unit={full} region={s.hasRegion} note={note} />}
    </article>
  )
}

export default function StatCards({ rows }) {
  return <div className="st-cards">{buildCards(rows).map((c) => <StatCard key={c.key} card={c} />)}</div>
}

function WebHits({ hits, onAdd, added }) {
  return (
    <div className="lg-web">
      <h4>웹에서 찾은 통계 {hits.length}건</h4>
      {hits.length === 0 && <p>웹에서도 조건에 맞는 공식 자료를 찾지 못했다.</p>}
      {hits.map((h) => (
        <div key={h.url + h.name} className={`lg-row ${h.verified ? (h.official ? 'g-official' : 'g-precedent') : 'g-missing'}`}>
          <div className="lg-main">
            <b>{h.name}</b>
            <span className="lg-val">{num(h.value, h.unit)}</span>
          </div>
          <p className="lg-src">
            <span className={`nb-badge ${h.official ? 'g-official' : 'g-precedent'}`}>{h.official ? '공식 기관' : '언론·기타'}</span>
            {[`${h.publisher} 「${h.document}」`, h.as_of && `${h.as_of} 기준`, `공개 ${h.published_at}`].filter(Boolean).join(' · ')}
          </p>
          <p className="lg-basis">근거 문장</p>
          <blockquote className="nb-quote">“{h.quote}”</blockquote>
          <p className={h.verified ? 'nb-ok' : 'nb-warn'}>{h.verified ? '✓' : '⚠'} {tone(h.verify_note)}</p>
          <div className="lg-actions">
            <a className="nb-link" href={h.url} target="_blank" rel="noreferrer">출처 열기 ↗ <small>{(() => { try { return new URL(h.url).hostname } catch { return '' } })()}</small></a>
            {added[h.url + h.name]
              ? <span className="nb-ok">✓ 원장에 추가됨</span>
              : <button className="sv-btn primary" disabled={!h.verified} title={h.verified ? '' : '원문에서 숫자가 확인된 자료만 추가할 수 있다'} onClick={() => onAdd(h)}>원장에 추가</button>}
          </div>
        </div>
      ))}
    </div>
  )
}

export function LedgerSearch({ cutoff }) {
  const [q, setQ] = useState('')
  const [data, setData] = useState(null)
  const [web, setWeb] = useState(null)
  const [busy, setBusy] = useState('')
  const [added, setAdded] = useState({})
  const [error, setError] = useState('')
  const post = (path, body) => fetch(`${API}${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then((r) => r.json())

  const webSearch = async () => {
    setBusy('web')
    try {
      const d = await post('/api/nabo/ledger/web', { q, cutoff })
      if (d.error) throw new Error(d.error)
      setWeb(d)
    } catch (e) {
      setError(String(e.message || e))
    } finally {
      setBusy('')
    }
  }

  const go = async (mode, text = q) => {
    setError('')
    setWeb(null)
    setBusy(mode)
    try {
      // 검색은 늘 AI가 맥락에 맞는 원장 용어로 바꿔서 한다
      const d = await post('/api/nabo/ledger/ai', { q: text, cutoff })
      if (d.error) throw new Error(d.error)
      setData({ ...d, mode })
      setBusy('')
    } catch (e) {
      setError(String(e.message || e))
      setBusy('')
    }
  }

  const add = async (h) => {
    try {
      const d = await post('/api/nabo/ledger/add', { hit: h })
      if (d.error) throw new Error(d.error)
      setAdded({ ...added, [h.url + h.name]: true })
      setData((cur) => ({ ...(cur ?? { total: 0, how: null, mode: 'basic' }), rows: [d.row, ...(cur?.rows ?? [])] }))
    } catch (e) {
      setError(String(e.message || e))
    }
  }

  const how = data?.how
  const label = { basic: '찾는 중…', ai: '통계를 찾는 중…', web: '웹에서 자료를 모으는 중…' }[busy]
  const ask = (text) => { setQ(text); go('ai', text) }
  const words = how ? [...(how.core ?? []), ...(how.extra ?? [])] : []
  return (
    <section className="lg-wrap">
      <form className="nb-search lg-search" onSubmit={(e) => { e.preventDefault(); if (q.trim()) go('ai') }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="찾을 통계를 평소 말로 적는다 — 예: 노인 인구" />
        <button disabled={!!busy || !q.trim()}>검색</button>
      </form>
      {!data && !busy && (
        <div className="lg-start">
          <p>AI가 질문을 원장 용어로 바꿔 찾는다. 같은 지표는 한 카드에 추이 그래프와 표로 묶어 보여 준다.</p>
          <div className="lg-chips">{['노인 인구', '최저임금', '청년 농업인 수', '공무원 보수 인상률'].map((w) => <button key={w} type="button" onClick={() => ask(w)}>{w}</button>)}</div>
        </div>
      )}
      {busy && <p className="lg-busy"><span className="ai-spinner small" />{label}</p>}
      {error && <p className="nb-error">{error}</p>}
      {web && <WebHits hits={web.hits} onAdd={add} added={added} />}
      {data && (
        <div className="nb-ledger">
          <div className="lg-summary">
            <p><b>{data.rows.length}건</b> 찾음 <span>원장 {data.total.toLocaleString()}행 중</span></p>
            {words.length > 0 && <p className="lg-how">AI 검색어 {words.map((w) => <span key={w} className="ai-q">{w}</span>)}</p>}
          </div>
          {data.rows.length > 0 && <StatCards rows={data.rows} />}
          {!web && busy !== 'web' && (
            <div className="lg-webask">
              <b>{data.rows.length ? '찾는 통계가 없으면 웹에서 공식 자료를 찾는다.' : '원장에서 찾지 못했다. 웹에서 공식 자료를 찾는다.'}</b>
              <button type="button" className="sv-btn" onClick={webSearch} disabled={!!busy}>웹에서 찾기</button>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
