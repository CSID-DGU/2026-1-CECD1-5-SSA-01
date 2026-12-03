import { useEffect, useState } from 'react'
import { ReplyBadge, Tabs } from './reply.jsx'
import { STATIC, paths, won } from './util.js'

function Amount({ r }) {
  if (r.total > 0) return <><b>{won(r.total)}</b>{r.upper && <small>상한 {won(r.upper)}</small>}</>
  if (r.asks) return <span className="sv-faint">부처 자료 대기</span>
  return <span className="sv-faint">{r.unsupported ? '계산기 준비 중' : '—'}</span>
}

function Status({ r }) {
  if (r.needs) return <span className="sv-status warn">입력 필요 {r.needs}</span>
  if (r.asks) return <span className="sv-status ask">자료 요청 {r.asks}</span>
  if (r.status === 'partial') return <span className="sv-status warn">일부 미산출</span>
  return <span className="sv-status ok">{r.status === 'triaged' ? '판정 완료' : '완료'}</span>
}

// 시연 목록은 목록 화면과 실행 화면(이전·다음 버튼)이 같이 쓴다
function useShowcase() {
  const [show, setShow] = useState(null)
  useEffect(() => {
    fetch(paths.showcase()).then((r) => r.json()).then((d) => setShow(Array.isArray(d) ? d : [])).catch(() => setShow([]))
  }, [])
  return show
}

const TAB_KEY = 'nb-runs-tab' // 실행을 보고 목록으로 돌아와도 보던 탭 그대로
const readTab = () => { try { return localStorage.getItem(TAB_KEY) || 'all' } catch { return 'all' } }

// 시연 실행 화면 아래에 뜨는 이전·다음 버튼
export function ShowcaseNav({ runId }) {
  const show = useShowcase()
  const i = (show ?? []).findIndex((r) => r.run_id === runId)
  if (i < 0) return null
  const go = (j) => { window.location.hash = `#/runs/${show[j].run_id}` }
  return (
    <nav className="sv-show-nav">
      <button disabled={i === 0} onClick={() => go(i - 1)}>◀ 이전</button>
      <a href="#/runs">시연 {i + 1} / {show.length} · {show[i].showcase}</a>
      <button disabled={i === show.length - 1} onClick={() => go(i + 1)}>다음 ▶</button>
    </nav>
  )
}

export default function RunList() {
  const [runs, setRuns] = useState(null)
  const show = useShowcase()
  const [tab, setTabState] = useState(readTab)
  const [q, setQ] = useState('')
  useEffect(() => {
    fetch(paths.runs()).then((r) => r.json()).then(setRuns).catch(() => setRuns([]))
  }, [])
  const setTab = (t) => { setTabState(t); try { localStorage.setItem(TAB_KEY, t) } catch { /* 저장 못 해도 동작 */ } }
  const isShow = tab === 'show'
  const list = isShow ? show : runs
  const shown = (list ?? []).filter((r) => !q.trim() || `${r.title} ${r.bill_no} ${r.proposer}`.includes(q.trim()))
  return (
    <div className="sv-page">
      <header className="sv-head">
        <div className="sv-head-text">
          <h1>추계 내역</h1>
          {list && <p className="sv-meta">{list.length}건</p>}
        </div>
        <div className="sv-actions">
          <input className="sv-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="의안명 · 의안번호 검색" />
          {!STATIC && <a className="sv-btn primary" href="#/new">새 추계</a>}
        </div>
      </header>
      <Tabs tabs={[['all', '전체 내역'], ['show', `시연${show?.length ? ` ${show.length}` : ''}`]]} tab={tab} setTab={setTab} />
      <section className="sv-card flush">
        {list === null && <p className="nb-loading">불러오는 중…</p>}
        {list?.length === 0 && <p className="sv-empty">{isShow ? '시연 사례가 없다.' : '아직 추계가 없다.'}</p>}
        {list?.length > 0 && !shown.length && <p className="sv-empty">검색 결과가 없다.</p>}
        {shown.length > 0 && (
          <div className="nb-evi-wrap">
            <table className="sv-list">
              <thead><tr>{isShow && <th>종류</th>}<th>의안</th><th>회답 유형</th><th className="r">추가재정소요</th><th>상태</th></tr></thead>
              <tbody>
                {shown.map((r) => (
                  <tr key={r.run_id} onClick={() => { window.location.hash = `#/runs/${r.run_id}` }}>
                    {isShow && <td className="sv-show-kind"><b>{(show ?? []).indexOf(r) + 1}</b>{r.showcase}</td>}
                    <td><b>{r.title}</b><small>{[r.bill_no, r.propose_date && `발의 ${r.propose_date}`].filter(Boolean).join(' · ')}</small></td>
                    <td><ReplyBadge kind={r.kind ?? '비용추계서'} /></td>
                    <td className="r"><Amount r={r} /></td>
                    <td><Status r={r} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
