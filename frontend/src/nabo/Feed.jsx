import { useEffect, useRef } from 'react'

// 추계 진행 기록: 서버 단계 기록(events)을 쉬운 말 한 줄씩으로 바꿔 보여 준다. 새 줄이 오면 아래로 따라간다
const DOING = {
  read: '의안 원문을 읽고 있다',
  triage: '재정수반요인을 찾고 있다',
  inquiry: '판정에 필요한 바깥 사실(과거 실적·선례)을 찾아보고 있다',
  method: '요인별로 최종 판정을 정하고 있다',
  precedent: '비슷한 22대 선례를 고르고 있다',
  cash_basis: '현금지원 조문을 선례와 맞춰 보고 있다',
  clauses: '조문을 읽고 지급 대상과 금액을 정리하고 있다',
  committee: '위원회 인원과 회의 횟수를 정하고 있다',
  practice: '비슷한 위원회 선례를 찾아보고 있다',
  search: '필요한 통계를 찾아보고 있다',
  pick: '찾은 통계 중 맞는 것을 고르고 있다',
  web: '원장에 없는 값을 찾아보고 있다',
  lump: '기준 금액을 찾아보고 있다',
  calc: '검증하고 계산하고 있다',
  draft: '초안을 만들고 있다',
}
// 실제로 돌고 있는 모듈 이름
const MODULE = {
  read: '원문 읽기', triage: '재정수반요인 찾기', inquiry: '사실 확인', method: '요인별 최종 판정', precedent: '선례 대조',
  cash_basis: '현금지원 선례 판정', clauses: '조문 분석', committee: '위원회 설계', practice: '위원회 선례', search: '원장 검색',
  pick: '통계 선택', web: '웹 확인', lump: '기준 금액 설계', calc: '검증 · 계산', draft: '초안 생성',
}
const JUDGE = { 추계: '추계', '3호': '미첨부(3호)', '1호': '미첨부(1호)', '2호': '미첨부(2호)', 재정영향없음: '재정수반 없음' }
const cut = (t, n = 70) => {
  // 내부 식별자('현금급여절차.payment_in_local_currency' 같은 것)는 지운다
  const s = String(t ?? '').replace(/['‘"「]?[A-Za-z_][\w]*(?:\.[\w]+)+['’"」]?/g, '').replace(/\s{2,}/g, ' ').trim()
  return s.length > n ? `${s.slice(0, n)}…` : s
}
const won = (v) => (typeof v === 'number' ? `${Math.round(v).toLocaleString()}원` : '')

// 조항 번호만: '안 제5조제1항·제2항, 안 제6조제1항' → '제5조·제6조'
const art = (c) => {
  const m = [...new Set(String(c ?? '').match(/제\d+조(?:의\d+)?/g) ?? [])]
  return m.length ? m.join('·') : cut(c, 16)
}
// 조 제목은 앞부분만: '민생회복지원금의 지급 대상 및 금액 / …' → '지급 대상 및 금액'
const title = (t) => cut(String(t ?? '').split(' / ')[0].replace(/^[^ ]+의 (?=\S)/, ''), 18)
const judge = (d) => JUDGE[d] ?? d
const few = (lines, n = 4) => (lines.length > n ? [...lines.slice(0, n), `외 ${lines.length - n}개`] : lines)

function result(e, ctx) {
  const d = e.data ?? {}
  switch (e.step) {
    case 'read':
      return { text: `${d.pages ?? ''}쪽 의안을 읽었다` }
    case 'triage': {
      const fs = d.decision?.factors ?? []
      const rest = (d.triage?.factors?.length ?? 0) - fs.length
      return {
        text: fs.length ? `돈이 드는 조문 ${fs.length}개 → ${d.decision?.label ?? ''}` : `돈이 드는 조문이 없다 → ${d.decision?.label ?? ''}`,
        lines: [...few(fs.map((f) => `${art(f.clause_id)} ${title(f.title)} → ${judge(f.decision)}`)),
          ...(rest > 0 ? [`나머지 ${rest}개 조문은 재정소요 없음`] : [])],
      }
    }
    case 'inquiry': {
      const fs = d.facts ?? []
      const hit = fs.filter((f) => f.found).length
      return {
        text: !fs.length ? '따로 확인할 사실은 없다'
          : hit === 0 ? `필요한 사실 ${fs.length}개를 못 찾아 기본 원칙대로 판정한다`
            : `필요한 사실 ${fs.length}개 중 ${hit}개를 찾아 판정에 쓴다`,
      }
    }
    case 'method': {
      // 최종 판정: 조문 → 판정 · 핵심 이유 한 줄(gist)
      const fs = d.method?.factors ?? []
      return {
        text: '최종 판정을 정했다',
        lines: few(fs.map((f) => `${art(f.clause_id)}${ctx.titles[f.clause_id] ? ` ${ctx.titles[f.clause_id]}` : ''} → ${judge(f.decision)}${f.gist ? ` · ${cut(f.gist, 30)}` : ''}`)),
      }
    }
    case 'precedent': {
      const fs = d.precedent_basis ?? []
      return { text: '비슷한 선례를 붙였다', lines: few(fs.flatMap((f) => (f.picks ?? []).slice(0, 1).map((p) => `${art(f.clause_id)} ← 「${cut(p.bill_name, 22)}」`)), 3) }
    }
    case 'cash_basis': {
      const fs = d.cash_basis ?? []
      return { text: fs.length ? `현금지원 ${fs.length}개를 선례와 맞춰 봤다` : '현금지원 조문은 없다', lines: few(fs.map((f) => `${cut(f.name, 22)}${f.decision ? ` → ${judge(f.decision)}` : ''}`)) }
    }
    case 'clauses': {
      const g = d.design
      if (!g?.groups) return { text: '조문 정리를 마쳤다' }
      return { text: '지급 대상과 금액을 정리했다', lines: few(g.groups.map((x) => `${cut(x.name, 22)} ${won(x.amount_min_won)}`)) }
    }
    case 'search':
      return { text: '통계 후보를 모았다' }
    case 'pick': {
      const gs = d.picks?.groups ?? []
      const ok = gs.filter((g) => g.ledger_id).length
      return { text: `쓸 통계를 골랐다 (${ok}/${gs.length}개 찾음)` }
    }
    case 'web': {
      const hs = Object.values(d.hits ?? {})
      return { text: hs.length ? `원장에 없던 값 ${hs.length}개를 찾았다` : '원장에 없는 값은 찾지 못했다' }
    }
    case 'lump': {
      const it = d.design?.items ?? []
      return { text: '기준 금액을 정했다', lines: few(it.map((x) => `${cut(x.name, 22)}: ${x.amount_won ? won(x.amount_won) : '부처 자료 요청'}`)) }
    }
    case 'committee':
      return { text: '위원회 인원과 회의 횟수를 정했다' }
    case 'calc':
      return { text: e.text?.startsWith('계산 완료') ? '계산을 마쳤다' : cut(e.text, 40) }
    case 'draft':
      return { text: '초안을 만들었다' }
    default:
      return null
  }
}

function narrate(events) {
  const out = []
  const seen = new Set()
  const tri = events.findLast((e) => e.step === 'triage' && e.data?.decision)
  const ctx = { titles: Object.fromEntries((tri?.data.decision.factors ?? []).map((f) => [f.clause_id, title(f.title)])) }
  for (const e of events) {
    if (e.status === 'running') {
      if (/검증 실패/.test(e.text ?? '')) out.push({ t: e.t, step: e.step, kind: 'warn', text: '검증에서 걸린 답이 있어 다시 쓰게 했다' })
      else if (!seen.has(e.step) && DOING[e.step]) out.push({ t: e.t, step: e.step, kind: 'doing', text: DOING[e.step] })
      seen.add(e.step)
    } else if (e.status === 'done') {
      const r = result(e, ctx)
      if (r) out.push({ t: e.t, step: e.step, kind: 'done', ...r })
    } else if (e.status === 'error') {
      out.push({ t: e.t, step: e.step, kind: 'warn', text: cut(e.text, 80) })
    }
  }
  return out
}

const clock = (t) => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`

export default function Feed({ events, running }) {
  const box = useRef(null)
  const items = narrate(events)
  const n = items.length
  const last = events[events.length - 1]
  const now = running && last?.status === 'running' ? MODULE[last.step] : null
  const follow = useRef(true)  // 읽으려고 위로 올려 두면 따라 내려가지 않는다
  useEffect(() => {
    const el = box.current
    if (el && follow.current) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  }, [n])
  return (
    <aside className="fd-feed">
      <header>
        {running && <i className="fd-live" />}진행 기록
        {now && <span className="fd-now">지금 · {now}</span>}
      </header>
      <div className="fd-feed-list" ref={box}
        onScroll={(e) => { const el = e.currentTarget; follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60 }}>
        {n === 0 && <p className="fd-feed-empty">의안을 올리는 중</p>}
        {items.map((it, i) => (
          <div key={i} className={`fd-item ${it.kind}`}>
            <span className="fd-t">{clock(it.t)}</span>
            <div>
              {it.step && MODULE[it.step] && <span className="fd-mod">{MODULE[it.step]}</span>}
              <p>{it.text}</p>
              {it.lines?.length > 0 && <ul>{it.lines.map((l, j) => <li key={j}>{l}</li>)}</ul>}
            </div>
          </div>
        ))}
        {running && n > 0 && <div className="fd-item typing"><span className="fd-t" /><p><span className="ai-dots" /></p></div>}
      </div>
    </aside>
  )
}
