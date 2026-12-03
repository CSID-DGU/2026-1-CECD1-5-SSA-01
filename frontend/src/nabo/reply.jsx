import { useState } from 'react'
import { DocView } from './DraftEdit.jsx'
import { API, STATIC, factorCounts, paths, tone, won } from './util.js'

const TONE = { 비용추계서: 'blue', 미첨부사유서: 'amber', 재정수반없음: 'muted', 참고사항: 'muted', 적용예외: 'muted' }
const SHORT = { 비용추계서: '비용추계서', 미첨부사유서: '미첨부 사유서', 재정수반없음: '사유서 불필요', 참고사항: '참고사항 기재', 적용예외: '적용 예외' }
const GROUND = {
  '1호': '1호 · 연평균 10억원 미만',
  '2호': '2호 · 국가안보·군사기밀',
  '3호': '3호 · 기술적 추계 곤란',
  기존사업명문화: '기존사업 명문화',
  미대상: '미대상 · 재정수입 증가',
}

// the bill and NABO's reply to it, so a reviewer can check the precedent before accepting it
function BillDocs({ docs }) {
  const files = STATIC ? [] : docs?.files ?? []
  if (!files.length && !docs?.link) return null
  return (
    <span className="sv-docs">
      {files.map((f) => <a key={f.kind} href={`${API}${f.url}`} target="_blank" rel="noreferrer">{f.label}</a>)}
      {docs.link && <a href={docs.link} target="_blank" rel="noreferrer">의안정보시스템</a>}
    </span>
  )
}

// earlier replies on clauses like this one (title + text compared): evidence for the reviewer, not a verdict
function ClauseCases({ cases }) {
  if (!cases?.length) return null
  return (
    <details className="sv-cases">
      <summary>비슷한 조문의 이전 회답 {cases.length}건{cases.some((c) => c.same) ? ' · 같은 조문 있음' : ''}</summary>
      <ul>
        {cases.map((c) => (
          <li key={c.bill_no + c.clause}>
            <b>{c.decision}</b> · {c.bill_name}({c.bill_no}, 회답 {c.reply_date}) {c.clause} {c.title}
            <small>유사도 {c.score.toFixed(2)}{c.same ? ' · 같은 조문' : ''}</small>
            {c.reason && <small>사유: {c.reason}</small>}
            <BillDocs docs={c} />
          </li>
        ))}
      </ul>
    </details>
  )
}

// guidebook rules named in the AI's reasoning, with the answer-key bills each rule was built from
// (rules keep their cases per bill: the clause is in the linked NABO reply)
function GuideRules({ rules }) {
  if (!rules?.length) return null
  const named = rules.filter((r) => r.no)
  const bills = new Set(named.flatMap((r) => r.cases.map((c) => c.bill_no)))
  return (
    <details className="sv-cases">
      <summary>AI 근거의 가이드북 규칙 {named.length}개 · 그 규칙이 나온 정답지 {bills.size}건</summary>
      <ul>
        {named.map((r) => (
          <li key={`${r.section}#${r.no}`}>
            <b>§{r.section} 규칙 {r.no}</b> {r.if} → {r.then}
            {r.cases.map((c) => (
              <small key={c.bill_no}>{c.label || '회답'} · {c.bill_name}({c.bill_no}, 회답 {c.reply}) <BillDocs docs={c} /></small>
            ))}
          </li>
        ))}
        {rules.filter((r) => !r.no).map((r) => (
          <li key={r.section}><small>규칙 번호 없이 언급된 절: §{r.section} {r.section_title} (규칙 {r.rules}개)</small></li>
        ))}
      </ul>
    </details>
  )
}

export function ReplyBadge({ kind }) {
  return <span className={`sv-status ${TONE[kind] ?? 'muted'}`}>{SHORT[kind] ?? kind}</span>
}

export function BillHead({ bill, children }) {
  return (
    <header className="sv-head">
      <div className="sv-head-text">
        <p className="sv-crumb"><a href="#/runs">추계 내역</a><span>/</span>{bill.no}</p>
        <h1>{bill.title || '업로드 의안'}</h1>
        <p className="sv-meta">{[bill.proposer, bill.propose_date && `발의 ${bill.propose_date}`, bill.committee].filter(Boolean).join(' · ')}</p>
      </div>
      <div className="sv-actions">{children}</div>
    </header>
  )
}

// 결과 첫 화면: 회답 유형 옆에 금액·기간 같은 핵심 값만
export function Verdict({ kind, label, cells = [], note }) {
  const name = SHORT[kind] ?? kind
  return (
    <section className={`sv-verdict tone-${TONE[kind] ?? 'muted'}`}>
      <div className="sv-verdict-row">
        <div className="sv-verdict-main">
          <span className="sv-eyebrow">회답 유형</span>
          <b>{name}</b>
          {label && !label.includes(name) && label !== kind && <small>{label}</small>}
        </div>
        {cells.filter(Boolean).map((c) => (
          <div key={c.k} className="sv-verdict-cell">
            <span className="sv-eyebrow">{c.k}</span>
            <b className={c.tone ?? ''}>{c.v}</b>
            {c.sub && <small>{c.sub}</small>}
            {c.extra}
          </div>
        ))}
      </div>
      {note && <p className="sv-verdict-note">{tone(note)}</p>}
    </section>
  )
}

// 요약 화면의 단계: 번호 · 제목 · 한 줄 설명 아래에 그 단계 결과
export function Step({ n, title, lead, children }) {
  return (
    <section className="sv-step">
      <header className="sv-step-head">
        <span className="sv-step-no">{n}</span>
        <div><h2>{title}</h2>{lead && <p>{lead}</p>}</div>
      </header>
      <div className="sv-step-body">{children}</div>
    </section>
  )
}

export function Tabs({ tabs, tab, setTab }) {
  return (
    <nav className="sv-tabs">
      {tabs.map(([k, label]) => <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{label}</button>)}
    </nav>
  )
}

// 요인 하나의 판정 이름: 부처 자료를 받으면 계산되는 요인은 '추계 보류'(3호에는 요청이 붙지 않는다)
function judgeLabel(f) {
  if (f.ask) return f.decision === '추계' ? '추계 보류 · 부처 자료' : '부처 자료 요청'
  return f.decision === '추계' ? '추계' : GROUND[f.decision] ?? f.decision
}
const judgeTone = (f) => (f.ask ? 'ask' : f.decision === '추계' ? 'est' : 'no')
// AI 설명 끝의 근거 괄호('(같은 조문 선례 … 모두 3호, ○○ 규칙 10건)')는 본문에서 빼고 '자세히'의 근거 줄에 둔다
const REF = /\s*\([^()]*근거 \d+건[^()]*\)/g
const TAIL = /\s*\(((?:[^()]|\([^()]*\))*)\)(?=\.?\s*$)/
const tailRef = (t) => { const m = (t || '').replace(REF, '').match(TAIL); return m && /선례|규칙|\d+건/.test(m[1]) ? m : null }
const plain = (t) => { const x = (t || '').replace(REF, ''); const m = tailRef(t); return m ? x.replace(TAIL, '') : x }
const refs = (t) => [...((t || '').match(REF)?.map((x) => x.trim().slice(1, -1)) ?? []), ...(tailRef(t) ? [tailRef(t)[1]] : [])]

// 판정 → 확인할 점 → 부처 자료 요청: 두 결과 화면(추계·판정)이 같은 순서로 보여 준다
export function Alerts({ reply, extra = [] }) {
  // 잠정 판정 안내는 부처 자료 요청 카드가 대신 말한다
  const items = [!reply?.asks?.length && reply?.tentative, reply?.law_warning, reply?.conflict_warning, ...extra].filter(Boolean)
  if (!items.length) return null
  return (
    <div className="sv-alerts">
      <h3>확인할 점</h3>
      <ul>{items.map((t) => <li key={t}>{tone(t)}</li>)}</ul>
    </div>
  )
}

export function AskList({ reply }) {
  const asks = reply?.asks ?? []
  if (!asks.length) return null
  const est = reply.factors.filter((f) => f.decision === '추계' && !f.revenue)
  const whole = est.length > 0 && est.every((f) => f.ask) // 추계 요인이 모두 자료 대기면 회답 유형 자체가 바뀔 수 있다
  return (
    <section className="sv-card sv-asks">
      <h3>부처에서 받아 와야 할 자료 <span className="sv-count">{asks.reduce((n, q) => n + q.items.length, 0)}</span></h3>
      <p className="sv-sub">받으면 아래 산식으로 계산한다. 부처도 값이 없으면 3호{whole ? '(미첨부 사유서)' : ''}로 회답한다.</p>
      <ol>
        {asks.map((q) => (
          <li key={q.clause_id}>
            <div className="sv-ask-head"><span className="sv-ministry">{q.ministry}</span><b>{q.clause_id}</b> {q.title}</div>
            <ul>{q.items.map((it) => <li key={it}>{it}</li>)}</ul>
            <p className="sv-ask-formula"><span>받으면</span>{q.formula}</p>
          </li>
        ))}
      </ol>
    </section>
  )
}

// 요인을 판정별로 묶는다: 추계 → 추계 보류 → 미첨부 → 대상 아님
const GROUPS = [
  ['est', '추계', (f) => !f.ask && f.decision === '추계'],
  ['ask', '추계 보류 · 부처 자료 대기', (f) => !!f.ask],
  ['no', '미첨부 (추계 곤란 등)', (f) => ['1호', '2호', '3호'].includes(f.decision)],
  ['etc', '추계 대상 아님', () => true],
]

function FactorRow({ f }) {
  const text = f.explain || f.reason
  const ref = refs(text)
  return (
    <li className="sv-factor">
      <div className="sv-factor-top">
        <span className="sv-factor-no">{f.clause_id}</span>
        <b className="sv-factor-title">{f.title}</b>
        <span className={`sv-judge ${judgeTone(f)}`}>{judgeLabel(f)}</span>
      </div>
      <p className="sv-factor-why">{tone(plain(text))}</p>
      <details className="sv-factor-more">
        <summary>자세히</summary>
        <dl>
          {ref.length > 0 && <><dt>근거</dt><dd>{ref.join(' · ')}</dd></>}
          <dt>조문</dt><dd>{f.content}<blockquote className="nb-quote">“{f.quote}”</blockquote></dd>
          {f.explain && f.reason && <><dt>사유</dt><dd>{f.reason}</dd></>}
          {f.existing_program && <><dt>기존 사업</dt><dd>{f.existing_program}</dd></>}
          {f.precedent && <><dt>선례</dt><dd>{f.precedent.bill_name}({f.precedent.bill_no}, 회답 {f.precedent.reply_date}) — {f.precedent.decision} <BillDocs docs={f.precedent} />
            {f.precedent.split?.map((x) => <small key={x.bill_no}>반대 선례: {x.bill_name}({x.bill_no}) — {x.decision} <BillDocs docs={x} /></small>)}</dd></>}
        </dl>
        <ClauseCases cases={f.cases} />
        <GuideRules rules={f.guide} />
      </details>
    </li>
  )
}

export function FactorTable({ reply }) {
  if (!reply?.factors?.length) return <p className="nb-muted">재정수반요인이 없다.</p>
  const left = [...reply.factors]
  const groups = GROUPS.map(([key, label, test]) => {
    const mine = left.filter(test)
    mine.forEach((f) => left.splice(left.indexOf(f), 1))
    return [key, label, mine]
  }).filter(([, , mine]) => mine.length)
  return (
    <div className="sv-factor-groups">
      {groups.map(([key, label, mine]) => (
        <div key={key} className={`sv-factor-group ${key}`}>
          <h4><i />{label} <span className="sv-count">{mine.length}</span></h4>
          <ul className="sv-factor-list">{mine.map((f) => <FactorRow key={f.clause_id + f.title} f={f} />)}</ul>
        </div>
      ))}
    </div>
  )
}

// 방법 결정표·사실 확인 표·3호 참고 금액: 판정과 방법의 근거를 실무자가 그대로 확인하고 고를 수 있게
export function Support({ support }) {
  if (!support || (!support.bodies?.length && !support.facts?.length && !support.alternatives?.length)) return null
  return (
    <div className="sv-card">
      <h3>판정·방법의 근거</h3>
      {support.bodies?.length > 0 && (
        <div className="nb-evi-wrap">
          <table className="sv-factors">
            <thead><tr><th>기구·항목</th><th>추계 방법</th><th>부담</th><th>근거</th></tr></thead>
            <tbody>
              {support.bodies.map((b) => (
                <tr key={b.id}>
                  <td><b>{b.name}</b><small>{b.clause_id} · {b.id}</small></td>
                  <td>{b.method}{b.alt && <span className="sv-flag agency">3호·1호 참고(합계 제외)</span>}{b.includes && <small>포함: {b.includes}</small>}</td>
                  <td>{b.payer}</td>
                  <td>{tone(b.why)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {support.alternatives?.length > 0 && (
        <>
          <h4>추계하지 않은 요인을 추계한다면 (참고 금액 · 합계에 넣지 않음)</h4>
          <ul className="sv-plain">
            {support.alternatives.map((a) => (
              <li key={a.clause_id}><b>{a.clause_id} {a.title}</b> — {a.decision} 판정 · {a.total_won > 0 ? `추계한다면 ${won(a.total_won)}` : '참고 금액 없음'}
                <small className="nb-muted"> · {tone(a.reason)}</small></li>
            ))}
          </ul>
        </>
      )}
      {support.facts?.length > 0 && (
        <details className="sv-cases" open={support.facts.length <= 6}>
          <summary>판정 전에 확인한 사실 {support.facts.length}개 (찾음 {support.facts.filter((f) => f.found).length}개)</summary>
          <ul>
            {support.facts.map((f) => (
              <li key={f.id}>
                <b>{f.id}</b> [{f.factor}] {f.question}
                <small>{f.found ? `→ ${f.answer}` : `못 찾음(${f.kind}): ${f.answer}`}</small>
                {f.found && f.quote && <small>“{f.quote}” — {f.source}</small>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}

// which precedent decided the factor (replay on 22대 replies: precedents that agree are repeated ~89% of the time)
const KIND = (p) => (p.twin ? '같은 주제 이전 의안' : p.family ? '같은 계열 이전 의안' : '비슷한 조문')

// one entry per precedent bill: closest kind first, every clause decision of that bill under it
function Precedents({ reply }) {
  if (!reply?.precedents?.length) return null
  const bills = []
  for (const p of reply.precedents) {
    const b = bills.find((x) => x.bill_no === p.bill_no) ?? bills[bills.push({ ...p, rows: [] }) - 1]
    b.twin ||= p.twin
    b.family ||= p.family
    b.rows.push(p)
  }
  const rank = (b) => (b.twin ? 0 : b.family ? 1 : 2)
  bills.sort((a, b) => rank(a) - rank(b))
  return (
    <details className="sv-card sv-fold">
      <summary>참고한 선례 의안 <span className="sv-count">{bills.length}</span></summary>
      <ul className="sv-plain sv-prec-list">
        {bills.map((b) => (
          <li key={b.bill_no}>
            <span className={`sv-flag ${rank(b) < 2 ? 'prec' : ''}`}>{KIND(b)}</span> <b>{b.bill_name}</b> ({b.bill_no}, 회답 {b.reply_date}) <BillDocs docs={b} />
            <ul>
              {b.rows.map((p) => (
                <li key={p.clause + p.title}>
                  <span className={`sv-judge ${p.decision === '추계' ? 'est' : 'no'}`}>{p.decision}</span> {p.clause} <b>{p.title}</b>
                  <small className="nb-muted"> · {p.matched_title ? `이 의안 「${p.matched_title}」과 비슷` : '비슷한 문장'}{p.basis?.length ? ` · 근거: ${p.basis.join(', ')}` : ''}</small>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </details>
  )
}

function Lessons({ reply }) {
  if (!reply?.lessons?.length) return null
  return (
    <details className="sv-card sv-fold">
      <summary>전에 틀렸던 비슷한 판단 <span className="sv-count">{reply.lessons.length}</span></summary>
      <ul className="sv-plain">
        {reply.lessons.map((x) => (
          <li key={x.bill_no + x.title}><b>{x.title}</b> — 실제 {x.nabo}, 우리는 {x.ours}. 조건: {x.condition}<small className="nb-muted"> · {x.lesson}</small></li>
        ))}
      </ul>
    </details>
  )
}

function Others({ reply }) {
  if (!reply?.others?.length) return null
  return (
    <details className="sv-card sv-fold">
      <summary>재정수반요인이 아니라고 본 조문 <span className="sv-count">{reply.others.length}</span></summary>
      <ul className="sv-plain">
        {reply.others.map((o) => <li key={o.clause_id + o.title}><b>{o.clause_id}</b> ({o.effect}) — {o.content}{o.explain && <small className="nb-explain">{o.explain}</small>}<ClauseCases cases={o.cases} /></li>)}
      </ul>
    </details>
  )
}

// 22대 근거: 판단마다 가장 비슷한 선례, 위원회 값마다 같은 류의 위원회가 쓴 방식·건수·실제 사례
export function Basis({ basis }) {
  const precedents = basis?.precedents ?? []
  const practice = basis?.practice ?? []
  const cash = basis?.cash ?? []
  if (!precedents.length && !practice.length && !cash.length) return null
  const val = (e, v) => (typeof v !== 'number' ? v : e.slot === 'meetings' ? `${v}회` : e.slot === 'price' ? `${v.toLocaleString()}원` : `${v}`)
  return (
    <div className="sv-card">
      <h3>선례 근거 <small>22대 국회예산정책처 회답</small></h3>
      {practice.map((b) => (
        <div key={b.clause_id + b.body_id} className="sv-basis">
          <h4>{b.name} <small>{b.clause_id} · {b.type}{b.local ? ' · 지방' : ''}</small></h4>
          {b.evidence.map((e) => (
            <div key={e.slot} className="sv-basis-row">
              <p><b>{e.label} {e.value}</b>{e.assumed && <span className="nb-warn"> 가정값 · 확인 필요</span>}{e.rare && <span className="nb-warn"> 22대에서 드묾</span>} — {tone(e.text)}</p>
              {(e.actual ?? []).length > 0 && (
                <small>이 위원회의 실제 자료: {e.actual.map((x) => `${x.name} ${x.value}${x.year ? ` (${x.year}년)` : ''} · ${x.source}`).join(' / ')}</small>
              )}
              {(e.similar ?? []).length > 0 && (
                <details className="sv-cases">
                  <summary>같은 유형의 다른 위원회가 실제로 쓴 값 {e.similar.length}건</summary>
                  <ul>{e.similar.map((x) => (
                    <li key={x.bill_no + x.name}><b>{x.value}</b> · {x.committee} <small>{x.name} · {x.source}{x.reply_date ? ` · 회답 ${x.reply_date}` : ''}</small>
                      {x.quote && <small>원문: “{x.quote}”</small>}</li>
                  ))}</ul>
                </details>
              )}
              <details className="sv-cases">
                <summary>실제 사례 {e.examples.length}건{e.others.length > 0 ? ` · 다르게 정한 방식 ${e.others.length}가지` : ''}</summary>
                <ul>
                  {e.examples.map((x) => (
                    <li key={x.bill_no + x.committee}>
                      <b>{val(e, x.value)}</b> · {x.committee} ({x.bill_name}{x.reply_date ? `, 회답 ${x.reply_date}` : ''})
                      {x.how && <small>정한 이유: {x.how}</small>}
                      {x.quote && <small>원문: “{x.quote}”</small>}
                    </li>
                  ))}
                  {e.others.map((o) => (
                    <li key={o.basis}>
                      다르게: <b>{o.basis}</b> {o.n}건 — {o.values.map((v) => `${v.value} ${v.n}건`).join(', ')}
                      {o.example && <small>예: {o.example.committee} ({o.example.bill_name}) — {o.example.how}</small>}
                    </li>
                  ))}
                </ul>
              </details>
            </div>
          ))}
        </div>
      ))}
      {cash.map((c) => (
        <div key={c.item_id} className="sv-basis">
          <h4>{c.name} <small>{c.clause} · 현금지원{c.decision ? ` · 선례에 따른 처리: ${c.decision}` : ''}{c.strength ? ` · 근거 ${c.strength}` : ''}</small></h4>
          <div className="sv-basis-row">
            <p>{tone(c.group?.text)}</p>
            {c.strength_why && <small>{tone(c.strength_why)}</small>}
            {c.reason && <small>이유: {tone(c.reason)}</small>}
            {c.formula && <small>선례의 산식: {c.formula}</small>}
            {c.confirm && <small className="nb-warn">확인할 것: {Array.isArray(c.confirm) ? c.confirm.join(' / ') : c.confirm}</small>}
          </div>
          {(c.picks ?? []).map((p) => (
            <div key={p.bill_no + p.clause} className="sv-basis-row">
              <p><b>{p.bill_name}</b> ({p.bill_no}{p.reply_date ? `, 회답 ${p.reply_date}` : ''}) {p.clause} {p.name} — {p.decision} · {p.closeness}{!p.agrees && <span className="nb-warn"> 이 판정과 다르게 처리</span>}</p>
              <small>같은 점: {tone(p.same)}</small>
              {p.diff && <small>다른 점: {tone(p.diff)}</small>}
              <blockquote className="nb-quote">“{p.quote}”</blockquote>
            </div>
          ))}
          {(c.values ?? []).length > 0 && (
            <details className="sv-cases">
              <summary>22대가 이 제도에 실제로 쓴 값 {c.values.length}개</summary>
              <ul>{c.values.map((v) => (
                <li key={v.name + v.bill_no}><b>{v.name}</b> {v.value}{v.year ? ` (${v.year}년 기준)` : ''}
                  <small>{v.public ? '공개 자료' : '부처·내부 자료 — 부처 확인 필요'} · {v.source}{v.publisher ? ` · ${v.publisher}` : ''}{v.reply_date ? ` · 회답 ${v.reply_date}` : ''}</small>
                  {v.quote && <small>원문: “{v.quote}”</small>}</li>
              ))}</ul>
            </details>
          )}
          {(c.variables ?? []).length > 0 && (
            <details className="sv-cases">
              <summary>값을 어디서 가져오는지 {c.variables.length}개</summary>
              <ul>{c.variables.map((v) => (<li key={v.var}><b>{v.var}</b> — {v.how} <small>{v.source_type} · {v.source_name}{v.source_case ? ` · 선례 ${v.source_case.bill_name}` : ''}</small></li>))}</ul>
            </details>
          )}
        </div>
      ))}
      {precedents.map((f) => (
        <div key={f.clause_id} className="sv-basis">
          <h4>{f.clause_id} <small>가장 비슷한 선례</small></h4>
          {f.picks.map((p) => (
            <div key={p.bill_no + p.row} className="sv-basis-row">
              <p><b>{p.bill_name}</b> ({p.bill_no}{p.reply_date ? `, 회답 ${p.reply_date}` : ''}) {p.row}{!p.agrees && <span className="nb-warn"> 이 판단과 다르게 처리</span>}</p>
              <small>같은 점: {tone(p.same)}</small>
              {p.diff && <small>다른 점: {tone(p.diff)}</small>}
              <blockquote className="nb-quote">“{p.quote}”</blockquote>
            </div>
          ))}
        </div>
      ))}
    </div>
  )
}

export function TriagePage({ state, runId }) {
  const data = state.case
  const r = data.reply
  const actual = data.actual
  const match = actual && (actual.label === (r.kind === '비용추계서' || r.kind === '미첨부사유서' ? r.kind : '첨부없음'))
  const [tab, setTab] = useState('summary')
  const docName = r.kind === '미첨부사유서' ? '미첨부 사유서 초안' : '판단서'
  const original = STATIC ? data.bill.link : paths.pdf(runId)
  const tabs = [['summary', '요약'], ...(STATIC ? [['doc', docName]] : []), ['basis', '근거']]
  return (
    <div className="sv-page">
      <BillHead bill={data.bill}>
        {original && <a className="sv-btn ghost" href={original} target="_blank" rel="noreferrer">의안 원문</a>}
        {!STATIC && <a className="sv-btn ghost" href={`${paths.report(runId)}?format=hwpx`}>HWPX</a>}
        {!STATIC && <a className="sv-btn ghost" href={`${paths.report(runId)}?format=pdf`}>PDF</a>}
        {!STATIC && <a className="sv-btn primary" href={paths.report(runId)} target="_blank" rel="noreferrer">{docName}</a>}
      </BillHead>

      <Verdict kind={r.kind} label={r.label} note={data.summary} cells={[
        { k: '재정수반요인', v: `${r.factors.length}개`, sub: factorCounts(r) },
        r.grounds.length > 0 && { k: '미첨부 근거', v: r.grounds.join(' · '), sub: '비용추계 규칙 제3조' },
        actual && { k: '실제 회답', v: `${actual.label}${actual.grounds?.length ? ` (${actual.grounds.join('·')})` : ''}`, sub: match ? '판정과 일치' : '판정과 다름', tone: match ? 'ok' : 'bad' },
      ]} />

      <Tabs tabs={tabs} tab={tab} setTab={setTab} />
      {tab === 'summary' && (
        <div className="sv-stack">
          <Alerts reply={r} extra={[
            data.unsupported,
            r.unjudged?.length && `AI가 판단하지 않은 후보 조문 ${r.unjudged.length}개 — ${r.unjudged.join(', ')}`,
            !r.asks?.length && r.needs_agency?.length && `부처 자료가 있어야 확정되는 요인 — ${r.needs_agency.join(', ')}`,
          ]} />
          <Step n={1} title="요인 판정" lead="조문마다 추계할지, 미첨부(3호 등)로 둘지 정한다.">
            <section className="sv-card"><FactorTable reply={r} /></section>
          </Step>
          {r.asks?.length > 0 && <Step n={2} title="부처 자료 요청" lead="자료를 받으면 계산하고, 부처도 값이 없으면 3호로 회답한다."><AskList reply={r} /></Step>}
        </div>
      )}
      {tab === 'doc' && <DocView src={paths.report(runId)} title={docName} />}
      {tab === 'basis' && (
        <div className="sv-stack">
          <Basis basis={data.basis} />
          <Support support={data.support} />
          <Precedents reply={r} />
          <Others reply={r} />
          <Lessons reply={r} />
        </div>
      )}
    </div>
  )
}
