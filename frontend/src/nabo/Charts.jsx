import { useEffect, useRef, useState } from 'react'
import { num, won } from './util.js'

// 통계·금액 그래프: 라이브러리 없이 SVG로. 선은 2px, 막대는 24px 이하, 축과 격자는 옅게, 값은 끝점과 툴팁에만
function useWidth() {
  const ref = useRef(null)
  const [w, setW] = useState(0)
  useEffect(() => {
    const el = ref.current
    if (!el) return undefined
    setW(el.clientWidth)
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  return [ref, w]
}

function niceTicks(min, max, n = 4) {
  const span = max - min || Math.abs(max) || 1
  const raw = span / n
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw)
  const lo = Math.floor(min / step) * step
  const out = []
  for (let v = lo; v <= max + step * 0.999; v += step) out.push(+v.toPrecision(12))
  return out
}

const MONEY = { 원: 1, 천원: 1e3, 백만원: 1e6, 억원: 1e8 }
// 축 눈금: 단위는 '(단위: …)'에 한 번만 적고 눈금은 짧게
function axisNum(v, unit = '') {
  if (MONEY[unit]) return won(v * MONEY[unit]).replace(/원$/, '')
  if (unit.startsWith('%')) return `${+v.toFixed(2)}`
  const a = Math.abs(v)
  if (a >= 1e8) return `${(+(v / 1e8).toFixed(1)).toLocaleString('ko-KR')}억`
  if (a >= 1e4) return `${(+(v / 1e4).toFixed(a >= 1e6 ? 0 : 1)).toLocaleString('ko-KR')}만`
  return v.toLocaleString('ko-KR')
}
const unitNote = (unit) => (MONEY[unit] ? '원' : unit || '')

function Tip({ x, y, w, children }) {
  const left = Math.min(Math.max(x, 70), w - 70)
  return <div className="ch-tip" style={{ left, top: y }}>{children}</div>
}

// 시간에 따른 값 하나(인구 추이 등): 기준선은 0이 아니어도 된다(선 그래프)
export function LineChart({ points, unit, height = 220 }) {
  const [ref, w] = useWidth()
  const [hover, setHover] = useState(null)
  const pad = { l: 56, r: 28, t: 24, b: 30 }
  const vals = points.map((p) => p.v)
  const lo = Math.min(...vals)
  const hi = Math.max(...vals)
  const margin = (hi - lo || Math.abs(hi) * 0.1 || 1) * 0.15
  const ticks = niceTicks(lo - margin, hi + margin)
  const y0 = ticks[0]
  const y1 = ticks[ticks.length - 1]
  const ts = points.map((p, i) => p.t ?? i)
  const t0 = Math.min(...ts)
  const t1 = Math.max(...ts)
  const iw = Math.max(10, w - pad.l - pad.r)
  const ih = height - pad.t - pad.b
  const X = (t) => pad.l + (t1 === t0 ? iw / 2 : ((t - t0) / (t1 - t0)) * iw)
  const Y = (v) => pad.t + ih - ((v - y0) / (y1 - y0 || 1)) * ih
  const xy = points.map((p, i) => [X(ts[i]), Y(p.v)])
  const line = xy.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join('')
  const area = `${line}L${xy.at(-1)[0].toFixed(1)},${pad.t + ih}L${xy[0][0].toFixed(1)},${pad.t + ih}Z`
  const every = points.length > 8 ? Math.ceil(points.length / 6) : 1
  const last = points.length - 1
  return (
    <div className="ch" ref={ref}>
      {w > 0 && (
        <svg width={w} height={height} role="img" aria-label={`${points[0].x}부터 ${points[last].x}까지 추이`}>
          {ticks.map((t) => (
            <g key={t}>
              <line x1={pad.l} x2={w - pad.r} y1={Y(t)} y2={Y(t)} className="ch-grid" />
              <text x={pad.l - 8} y={Y(t)} className="ch-axis" textAnchor="end" dominantBaseline="middle">{axisNum(t, unit)}</text>
            </g>
          ))}
          <path d={area} className="ch-area" />
          <path d={line} className="ch-line" />
          {points.map((p, i) => (i % every === 0 || i === last) && (
            <text key={p.x} x={xy[i][0]} y={height - 8} className="ch-axis" textAnchor={i === 0 && points.length > 1 ? 'start' : i === last && points.length > 1 ? 'end' : 'middle'}>{p.x}</text>
          ))}
          {hover !== null && <line x1={xy[hover][0]} x2={xy[hover][0]} y1={pad.t} y2={pad.t + ih} className="ch-cross" />}
          {xy.map(([x, y], i) => (i === last || i === hover) && <circle key={i} cx={x} cy={y} r={5} className="ch-dot" />)}
          {hover === null && <text x={xy[last][0]} y={xy[last][1] - 12} className="ch-end" textAnchor={points.length > 1 ? 'end' : 'middle'}>{num(points[last].v, unit)}</text>}
          {xy.map(([x], i) => {
            const prev = i ? (x + xy[i - 1][0]) / 2 : pad.l
            const next = i < last ? (x + xy[i + 1][0]) / 2 : w - pad.r
            return <rect key={i} x={prev} y={pad.t} width={Math.max(1, next - prev)} height={ih} fill="transparent"
              onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} />
          })}
        </svg>
      )}
      {hover !== null && <Tip x={xy[hover][0]} y={xy[hover][1] - 14} w={w}><b>{num(points[hover].v, unit)}</b>{points[hover].label ?? points[hover].x}</Tip>}
    </div>
  )
}

// 항목끼리 크기 비교(지역별 등): 0에서 시작하는 가로 막대, 값은 막대 끝에
export function HBars({ rows, unit }) {
  const [ref, w] = useWidth()
  const max = Math.max(...rows.map((r) => r.v), 0) || 1
  const labelW = Math.min(150, Math.max(...rows.map((r) => r.label.length)) * 14 + 12)
  const valW = 120
  const bw = Math.max(10, w - labelW - valW)
  const H = 22
  const gap = 12
  const height = rows.length * (H + gap) - gap + 4
  return (
    <div className="ch" ref={ref}>
      {w > 0 && (
        <svg width={w} height={height} role="img" aria-label="항목별 비교">
          {rows.map((r, i) => {
            const y = i * (H + gap) + 2
            const len = Math.max(2, (r.v / max) * bw)
            return (
              <g key={r.label}>
                <title>{`${r.label} ${num(r.v, unit)}`}</title>
                <text x={0} y={y + H / 2} className="ch-label" dominantBaseline="middle">{r.label}</text>
                <path d={`M${labelW},${y}h${len - 4}a4,4 0 0 1 4,4v${H - 8}a4,4 0 0 1 -4,4h${-(len - 4)}z`} className="ch-bar" />
                <text x={labelW + len + 8} y={y + H / 2} className="ch-val" dominantBaseline="middle">{num(r.v, unit)}</text>
              </g>
            )
          })}
        </svg>
      )}
    </div>
  )
}

// 연도별 금액: 0에서 올라가는 세로 막대. 값은 가장 큰 해와 마지막 해에만, 나머지는 툴팁과 표에
export function Columns({ points, unit = '원', height = 200 }) {
  const [ref, w] = useWidth()
  const [hover, setHover] = useState(null)
  const pad = { l: 56, r: 16, t: 26, b: 30 }
  const ticks = niceTicks(0, Math.max(...points.map((p) => p.v), 1), 3)
  const top = ticks[ticks.length - 1]
  const iw = Math.max(10, w - pad.l - pad.r)
  const ih = height - pad.t - pad.b
  const band = iw / points.length
  const cw = Math.min(24, band * 0.6)
  const Y = (v) => pad.t + ih - (v / top) * ih
  const maxI = points.reduce((m, p, i) => (p.v > points[m].v ? i : m), 0)
  const fmt = (v) => (MONEY[unit] ? won(v * MONEY[unit]) : num(v, unit))
  return (
    <div className="ch" ref={ref}>
      {w > 0 && (
        <svg width={w} height={height} role="img" aria-label="연도별 금액">
          {ticks.map((t) => (
            <g key={t}>
              <line x1={pad.l} x2={w - pad.r} y1={Y(t)} y2={Y(t)} className={t === 0 ? 'ch-base' : 'ch-grid'} />
              <text x={pad.l - 8} y={Y(t)} className="ch-axis" textAnchor="end" dominantBaseline="middle">{axisNum(t, unit)}</text>
            </g>
          ))}
          {points.map((p, i) => {
            const cx = pad.l + band * (i + 0.5)
            const y = Y(p.v)
            const h = pad.t + ih - y
            const r = Math.min(4, h)
            return (
              <g key={p.x} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                <rect x={cx - band / 2} y={pad.t} width={band} height={ih} fill="transparent" />
                {h > 0 && <path className={`ch-bar${hover === i ? ' on' : ''}`}
                  d={`M${cx - cw / 2},${pad.t + ih}v${-(h - r)}a${r},${r} 0 0 1 ${r},${-r}h${cw - 2 * r}a${r},${r} 0 0 1 ${r},${r}v${h - r}z`} />}
                {(points.length <= 3 || i === maxI || i === points.length - 1) && hover === null && <text x={cx} y={y - 8} className="ch-end" textAnchor="middle">{fmt(p.v)}</text>}
                <text x={cx} y={height - 8} className="ch-axis" textAnchor="middle">{p.x}</text>
              </g>
            )
          })}
        </svg>
      )}
      {hover !== null && <Tip x={pad.l + band * (hover + 0.5)} y={Y(points[hover].v) - 10} w={w}><b>{fmt(points[hover].v)}</b>{points[hover].label ?? points[hover].x}</Tip>}
    </div>
  )
}

export function UnitNote({ unit }) {
  const u = unitNote(unit)
  return u ? <span className="ch-unit">단위: {u}</span> : null
}
