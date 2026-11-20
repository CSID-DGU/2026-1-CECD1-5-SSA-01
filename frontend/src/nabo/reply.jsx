import { Pipeline } from './Pipeline.jsx'
import { API, STATIC, paths, won } from './util.js'

const TONE = { 비용추계서: 'ok', 미첨부사유서: 'warn', 재정수반없음: 'muted', 참고사항: 'muted', 적용예외: 'muted' }
const SHORT = { 비용추계서: '비용추계서', 미첨부사유서: '미첨부 사유서', 재정수반없음: '사유서 불필요', 참고사항: '참고사항 기재', 적용예외: '적용 예외' }
const GROUND = {
  '1호': '1호 · 연평균 10억원 미만',
  '2호': '2호 · 국가안보·군사기밀',
  '3호': '3호 · 기술적 추계 곤란',
  기존사업명문화: '기존사업 명문화',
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

export function FactorTable({ reply }) {
  if (!reply?.factors?.length) return <p className="nb-muted">재정수반요인이 없어요.</p>
  return (
    <div className="nb-evi-wrap">
      <table className="sv-factors">
        <thead><tr><th>조·항</th><th>주요내용</th><th>판단</th><th>사유</th></tr></thead>
        <tbody>
          {reply.factors.map((f) => (
            <tr key={f.clause_id + f.title}>
              <td><b>{f.clause_id}</b><small>{f.title}</small><small>{f.mandatory ? '의무규정' : '재량규정'}</small></td>
              <td>{f.content}<blockquote className="nb-quote">“{f.quote}”</blockquote></td>
              <td>
                <span className={`sv-judge ${f.decision === '추계' ? 'est' : 'no'}`}>{f.decision === '추계' ? '추계' : GROUND[f.decision] ?? f.decision}</span>
                <small>{f.cost_type}</small>
                {f.practice && <small title={`발의일 이전 회답 ${f.practice.n}건 · 넓은 분류라 이 조문과 같은 구조라는 보장은 없음`}>참고치: {f.practice.type} 추계율 {Math.round(f.practice.rate * 100)}%</small>}
                {f.precedent && (f.precedent.partial
                  ? <span className="sv-flag agency">여러 조 묶음 · 선례는 일부 조문만 해당(적용 안 함)</span>
                  : f.precedent.agree === false
                  ? <span className="sv-flag agency">선례 갈림 · 검토 필요</span>
                  : <span className="sv-flag prec">{LEVEL[f.precedent.level] ?? LEVEL.A} 따름</span>)}
                {f.agency_data && <span className="sv-flag agency">부처 확인 필요</span>}
              </td>
              <td>
                {f.explain && <p className="nb-explain">{f.explain}</p>}
                {f.reason}
                {f.existing_program && <small>기존 사업: {f.existing_program}</small>}
                {f.precedent && <small>{f.precedent.agree === false ? '최신 선례' : '선례'}: {f.precedent.bill_name}({f.precedent.bill_no}, 회답 {f.precedent.reply_date}) — {f.precedent.decision}{f.ai_judgement ? ` · AI 판단은 ‘${f.ai_judgement}’` : ''} <BillDocs docs={f.precedent} /></small>}
                {f.precedent?.split?.map((x) => <small key={x.bill_no}>반대 선례: {x.bill_name}({x.bill_no}, 회답 {x.reply_date}) — {x.decision} <BillDocs docs={x} /></small>)}
                {f.cited?.length > 0 && <small>근거로 든 의안: {f.cited.map((c) => <span key={c.bill_no} className="sv-cited">{c.bill_no} <BillDocs docs={c} /></span>)}</small>}
                <ClauseCases cases={f.cases} />
                <GuideRules rules={f.guide} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// 방법 결정표·사실 확인 표·3호 참고 금액: 판정과 방법의 근거를 실무자가 그대로 확인하고 고를 수 있게
export function Support({ support }) {
  if (!support || (!support.bodies?.length && !support.facts?.length && !support.alternatives?.length)) return null
  return (
    <div className="sv-card wide">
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
                  <td>{b.why}</td>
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
              <li key={a.clause_id}><b>{a.clause_id} {a.title}</b> — {a.decision} 판정 · 추계한다면 {won(a.total_won)}
                <small className="nb-muted"> · {a.reason}</small></li>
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
const LEVEL = { A: '같은 조문 선례', B: '같은 계열 선례' }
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
    <details className="sv-card nb-excluded" open>
      <summary>AI가 참고한 선례 의안 {bills.length}건 (발의일 이전 회답) — 최종 판단 전에 원문을 확인하세요</summary>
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
    <details className="sv-card nb-excluded">
      <summary>AI에게 보여준 교훈 {reply.lessons.length}개 (전에 틀렸던 비슷한 판단)</summary>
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
    <details className="sv-card nb-excluded">
      <summary>재정수반요인이 아니라고 본 조문 {reply.others.length}개</summary>
      <ul className="sv-plain">
        {reply.others.map((o) => <li key={o.clause_id + o.title}><b>{o.clause_id}</b> ({o.effect}) — {o.content}{o.explain && <small className="nb-explain">{o.explain}</small>}<ClauseCases cases={o.cases} /></li>)}
      </ul>
    </details>
  )
}

const LEAD = {
  미첨부사유서: '재정수반요인은 있지만 모두 추계하지 않는 사유에 해당해 비용추계서 대신 미첨부 사유서를 작성해요.',
  재정수반없음: '국가·지방자치단체의 재정지출 순증가나 재정수입 순감소를 가져올 요인이 없어요. 비용추계서·사유서 모두 필요 없어요.',
  참고사항: '이미 하고 있는 사업에 법적 근거만 마련하는 내용이라 사유서 없이 의안의 ‘참고사항’에 적어요.',
  적용예외: '재정상 조치와 무관한 의안이라 비용추계 적용 예외예요.',
  비용추계서: '추계할 재정수반요인이 있어 비용추계서 작성 대상이에요.',
}

// 22대 근거: 판단마다 가장 비슷한 선례, 위원회 값마다 같은 류의 위원회가 쓴 방식·건수·실제 사례
export function Basis({ basis }) {
  const precedents = basis?.precedents ?? []
  const practice = basis?.practice ?? []
  const cash = basis?.cash ?? []
  if (!precedents.length && !practice.length && !cash.length) return null
  const val = (e, v) => (typeof v !== 'number' ? v : e.slot === 'meetings' ? `${v}회` : e.slot === 'price' ? `${v.toLocaleString()}원` : `${v}`)
  return (
    <div className="sv-card wide">
      <h3>22대 국회예산정책처 선례 근거</h3>
      <p className="nb-muted">값과 판단이 22대 회답에서 어떻게 다뤄졌는지 보여 줘요. 추계 결과를 바꾸지는 않아요.</p>
      {practice.map((b) => (
        <div key={b.clause_id + b.body_id} className="sv-basis">
          <h4>{b.name} <small>{b.clause_id} · {b.type}{b.local ? ' · 지방' : ''}</small></h4>
          {b.evidence.map((e) => (
            <div key={e.slot} className="sv-basis-row">
              <p><b>{e.label} {e.value}</b>{e.assumed && <span className="nb-warn"> 가정값 · 확인 필요</span>}{e.rare && <span className="nb-warn"> 22대에서 드묾</span>} — {e.text}</p>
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
            <p>{c.group?.text}</p>
            {c.strength_why && <small>{c.strength_why}</small>}
            {c.reason && <small>이유: {c.reason}</small>}
            {c.formula && <small>선례의 산식: {c.formula}</small>}
            {c.confirm && <small className="nb-warn">확인할 것: {Array.isArray(c.confirm) ? c.confirm.join(' / ') : c.confirm}</small>}
          </div>
          {(c.picks ?? []).map((p) => (
            <div key={p.bill_no + p.clause} className="sv-basis-row">
              <p><b>{p.bill_name}</b> ({p.bill_no}{p.reply_date ? `, 회답 ${p.reply_date}` : ''}) {p.clause} {p.name} — {p.decision} · {p.closeness}{!p.agrees && <span className="nb-warn"> 이 판정과 다르게 처리</span>}</p>
              <small>같은 점: {p.same}</small>
              {p.diff && <small>다른 점: {p.diff}</small>}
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
              <small>같은 점: {p.same}</small>
              {p.diff && <small>다른 점: {p.diff}</small>}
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
  const counts = { 추계: 0, 미추계: 0 }
  r.factors.forEach((f) => { counts[f.decision === '추계' ? '추계' : '미추계'] += 1 })
  const actual = data.actual
  const match = actual && (actual.label === (r.kind === '비용추계서' || r.kind === '미첨부사유서' ? r.kind : '첨부없음'))
  return (
    <div className="sv-page">
      <div className="sv-head">
        <div>
          <p className="sv-crumb"><a href="#/runs">추계 내역</a> › {data.bill.no}</p>
          <h1>{data.bill.title || '업로드 의안'}</h1>
          <p className="nb-muted">{[data.bill.proposer, `의안번호 ${data.bill.no}`, `발의 ${data.bill.propose_date}`, data.bill.committee].filter(Boolean).join(' · ')}</p>
        </div>
        <div className="sv-actions">
          <ReplyBadge kind={r.kind} />
          <a className="sv-btn" href={paths.pdf(runId)} target="_blank" rel="noreferrer">의안 원문</a>
          {!STATIC && <a className="sv-btn" href={`${paths.report(runId)}?format=hwpx`}>한글 받기</a>}
          {!STATIC && <a className="sv-btn" href={`${paths.report(runId)}?format=doc`}>Word 받기</a>}
          <a className="sv-btn primary" href={paths.report(runId)} target="_blank" rel="noreferrer">{r.kind === '미첨부사유서' ? '미첨부 사유서 초안' : '판단서'}</a>
        </div>
      </div>

      <div className="sv-kpis">
        <div className="sv-kpi main"><span>회답 유형</span><b>{SHORT[r.kind]}</b><small>{r.label}</small></div>
        <div className="sv-kpi"><span>재정수반요인</span><b>{r.factors.length}개</b><small>추계 {counts.추계} · 미추계 {counts.미추계}</small></div>
        {r.grounds.length > 0 && <div className="sv-kpi"><span>미첨부 근거</span><b>{r.grounds.join(' · ')}</b><small>「의안의 비용추계 등에 관한 규칙」 제3조</small></div>}
        {actual && (
          <div className="sv-kpi">
            <span>실제 회답</span>
            <b className={match ? 'nb-ok' : 'nb-warn'}>{actual.label}{actual.grounds?.length ? ` (${actual.grounds.join('·')})` : ''}</b>
            <small>{match ? '판정과 일치' : '판정과 다름'} · 의안정보시스템 기준</small>
          </div>
        )}
      </div>

      <div className="sv-grid">
        <div className="sv-card wide">
          <h3>판단 결과</h3>
          <p className="sv-lead">{LEAD[r.kind]}</p>
          {data.unsupported && <p className="nb-note">{data.unsupported}</p>}
          {r.followed?.length > 0 && <p className="nb-muted">같은 법의 같은 조문에 대한 이전 판단이 있어 {r.followed.length}개 요인은 그 판단을 따랐어요(실제 일치율 98%).</p>}
          {r.unjudged?.length > 0 && <p className="nb-note">코드가 찾은 후보 조문 중 AI가 판단하지 않은 {r.unjudged.length}개 — 검토 필요: {r.unjudged.join(', ')}</p>}
          {r.needs_agency?.length > 0 && <p className="nb-note">부처 제출자료나 의견이 있어야 확정할 수 있는 요인이 {r.needs_agency.length}개 있어요: {r.needs_agency.join(', ')}</p>}
          <p className="nb-muted">{data.summary}</p>
        </div>
        <div className="sv-card wide">
          <h3>재정수반요인별 판단</h3>
          <p className="nb-muted">AI가 조문을 읽고 판단했고, 코드가 인용문을 원문과 대조한 뒤 규칙대로 회답 유형을 정했어요.</p>
          <FactorTable reply={r} />
        </div>
        <Basis basis={data.basis} />
        <Support support={data.support} />
      </div>
      <Precedents reply={r} />
      <Lessons reply={r} />
      <Others reply={r} />
      <div className="sv-card">
        <h3>처리 과정</h3>
        <p className="nb-muted">모델 {data.ai.model} · {state.created} 실행</p>
        <Pipeline events={state.events} running={false} />
      </div>
    </div>
  )
}
