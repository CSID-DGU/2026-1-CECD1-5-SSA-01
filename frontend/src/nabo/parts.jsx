import { useEffect, useState } from 'react'
import { API, GRADE, STATIC, compact, num, plainValue, tone, won } from './util.js'

export function ValueView({ value, unit }) {
  const flat = plainValue(value, unit)
  if (flat !== null) return <span className="nb-value">{flat}</span>
  const entries = Object.entries(value)
  const money = ['원', '천원', '백만원'].includes(unit)
  const show = (v) => (typeof v !== 'number' ? String(v) : money ? compact(v, unit) : num(v, unit))
  const nums = entries.map(([, v]) => v)
  // 해마다 같은 값이면 한 줄로: '4.4억원 · 2027~2031년 매년'
  if (entries.length > 1 && nums.every((v) => typeof v === 'number' && v === nums[0]) && entries.every(([k]) => /^\d{4}/.test(k))) {
    return <span className="nb-value">{show(nums[0])} <small className="nb-muted">· {entries[0][0]}~{entries.at(-1)[0]}년 매년</small></span>
  }
  return (
    <table className="nb-mini-table">
      <tbody>
        {entries.map(([k, v]) => (
          <tr key={k}>
            <th>{k}</th>
            <td>{show(v)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function CountUp({ value }) {
  const [shown, setShown] = useState(0)
  useEffect(() => {
    let frame
    const start = performance.now()
    const tick = (now) => {
      const t = Math.min(1, (now - start) / 1100)
      setShown(value * (1 - Math.pow(1 - t, 3)))
      if (t < 1) frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    const done = setTimeout(() => setShown(value), 1300)
    return () => { cancelAnimationFrame(frame); clearTimeout(done) }
  }, [value])
  return <>{won(shown)}</>
}

export function GradeBadge({ gradeKey, children }) {
  return <span className={`nb-badge g-${gradeKey}`}>{children ?? GRADE[gradeKey]?.label}</span>
}

// "조문 근거 · AI 선택 이유: … · 한계: …" → separate sections
function whyParts(why) {
  const out = []
  let rest = why || ''
  for (const [label, tag] of [['한계', ' · 한계: '], ['선택 이유', ' · AI 선택 이유: ']]) {
    const i = rest.indexOf(tag)
    if (i >= 0) { out.unshift([label, rest.slice(i + tag.length)]); rest = rest.slice(0, i) }
  }
  if (rest.trim()) out.unshift(['근거', rest.trim()])
  return out
}

// origin "이름 기준 · 기관 「문서」 위치 · 공개 … · [등급]" → the locator inside the document
function locatorOf(source) {
  if (!source.where || !source.origin) return ''
  const part = source.origin.split(' · ').find((p) => p.startsWith(source.where))
  return part ? part.slice(source.where.length).trim() : ''
}

// the page of the cited document with the quoted words painted yellow (server-rendered; not in the static export)
export function Highlight({ link, label }) {
  const [open, setOpen] = useState(false)
  const [failed, setFailed] = useState(false)
  if (!link || STATIC) return null
  const doc = new URLSearchParams(link.split('?')[1]).get('doc') || ''
  const name = label || (doc.startsWith('precedent:') ? `선례 ${doc.split(':')[1]} 추계서` : '의안 원문')
  return (
    <div className="nb-hl">
      <button className="nb-hl-btn" onClick={() => setOpen(!open)}>{open ? '원문 닫기' : `${name}에서 위치 보기`}</button>
      {open && (failed
        ? <p className="nb-muted">원문 쪽을 불러오지 못했다.</p>
        : <img className="nb-hl-img" src={`${API}${link}`} alt={`${name} — 인용 위치 표시`} onError={() => setFailed(true)} />)}
    </div>
  )
}

export function SourceDrawer({ source, cutoff, onClose }) {
  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  if (!source) return null
  const locator = locatorOf(source)
  return (
    <div className="nb-drawer-backdrop" onClick={onClose}>
      <aside className="nb-drawer" onClick={(e) => e.stopPropagation()} aria-label="출처 상세">
        <button className="nb-close" onClick={onClose} aria-label="닫기">×</button>
        <GradeBadge gradeKey={source.grade_key}>{source.grade}</GradeBadge>
        <h3>{source.name}</h3>
        <div className="nb-drawer-value"><ValueView value={source.value} unit={source.unit} /></div>
        <dl className="nb-facts">
          <dt>출처</dt>
          <dd>{source.where || source.origin}</dd>
          {locator && (<><dt>위치</dt><dd>{locator}</dd></>)}
          {(source.as_of_ko || source.as_of) && (<><dt>기준시점</dt><dd>{source.as_of_ko || String(source.as_of)}</dd></>)}
          <dt>공개일</dt>
          <dd>
            {source.published_at || source.published_label || '확인 필요'}
            {source.before_cutoff === true && <span className="nb-ok"> ✓ 발의일({cutoff}) 이전</span>}
            {source.before_cutoff === false && <span className="nb-warn"> ⚠ 발의일 이후 자료</span>}
          </dd>
        </dl>
        {source.url && (
          <a className="nb-link" href={source.url} target="_blank" rel="noreferrer">원자료 열기 ↗</a>
        )}
        {source.quote && (
          <blockquote className="nb-quote">“{source.quote}”</blockquote>
        )}
        <Highlight link={source.highlight} />
        {source.why && (
          <div className="nb-why">
            {whyParts(source.why).map(([label, text]) => (
              <section key={label} className={label === '한계' ? 'nb-why-limit' : ''}>
                <h4>{label}</h4>
                <p>{tone(text)}</p>
              </section>
            ))}
          </div>
        )}
        {source.note && (<p className="nb-note">참고 · {source.note}</p>)}
      </aside>
    </div>
  )
}

export function Timeline({ sources, cutoff, onPick }) {
  const dated = sources.filter((s) => s.published_at && s.grade_key !== 'bill')
  if (!dated.length) return null
  const times = dated.map((s) => Date.parse(s.published_at)).concat(Date.parse(cutoff))
  const min = Math.min(...times)
  const span = Math.max(1, Math.max(...times) - min)
  const x = (d) => 3 + ((Date.parse(d) - min) / span) * 72
  const sorted = [...dated].sort((a, b) => a.published_at.localeCompare(b.published_at))
  return (
    <div className="nb-timeline">
      <div className="nb-tl-axis" />
      <div className="nb-tl-cutoff" style={{ left: `${x(cutoff)}%` }}>
        <span>발의일 {cutoff}</span>
      </div>
      {sorted.map((s, i) => (
        <button
          key={s.id}
          className={`nb-tl-dot g-${s.grade_key}`}
          style={{ left: `${x(s.published_at)}%`, top: `${10 + (i % 4) * 26}px` }}
          onClick={() => onPick(s)}
          title={`${s.name} · 공개 ${s.published_at}`}
        >
          <i />
          <span>{s.name.replace(' 대상자 수', '')} <em>{s.published_at.slice(0, 7)}</em></span>
        </button>
      ))}
      <div className="nb-tl-zone" style={{ left: `${x(cutoff)}%` }}>이후 자료 사용 금지</div>
    </div>
  )
}

export function ResultBars({ rows }) {
  const max = Math.max(...rows.map((r) => r.value || 0))
  return (
    <div className="nb-bars">
      {rows.map((r) => (
        <div className={`nb-bar-row ${r.cls}`} key={r.label}>
          <div className="nb-bar-label">{r.label}</div>
          <div className="nb-bar-track">
            <div className="nb-bar-fill" style={{ width: r.value ? `${(r.value / max) * 100}%` : '0%' }} />
            <span className="nb-bar-text">{r.value ? won(r.value) : r.empty}</span>
          </div>
          <div className="nb-bar-err">{r.err}</div>
        </div>
      ))}
    </div>
  )
}
