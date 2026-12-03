import { useEffect, useState } from 'react'
import NewEstimate from './NewEstimate.jsx'
import RunList from './RunList.jsx'
import RunPage from './RunPage.jsx'
import FindPage from './Find.jsx'
import { SourceDrawer } from './parts.jsx'
import { API, STATIC, clearJob, loadJob, saveJob } from './util.js'

function route() {
  const parts = window.location.hash.replace(/^#\/?/, '').split('/')
  return { page: parts[0] || (STATIC ? 'runs' : 'new'), id: parts[1] }
}

const NAV = STATIC ? [['runs', '추계 내역']] : [['new', '새 추계'], ['runs', '추계 내역'], ['ledger', '통계 · 선례 찾기']]

export default function App() {
  const [r, setR] = useState(route)
  const [picked, setPicked] = useState(null)
  const [job, setJob] = useState(loadJob) // 진행 중인 추계: 화면을 옮겨도 여기서 계속 따라간다
  useEffect(() => {
    const on = () => { setR(route()); setPicked(null); window.scrollTo(0, 0) }
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  const active = r.page === 'runs' && r.id ? 'runs' : r.page

  useEffect(() => {
    if (job?.status !== 'running') return
    let live = true
    let t
    const tick = () => fetch(`${API}/api/nabo/ai/job/${job.id}`).then((res) => res.json().then((j) => [res.status, j])).then(([code, j]) => {
      if (!live) return
      if (code === 404) { // 서버가 다시 시작돼 작업이 사라짐
        clearJob()
        setJob((cur) => ({ ...cur, status: 'error', error: '서버가 다시 시작돼 진행 중이던 추계를 찾지 못했다. 의안을 다시 올린다.' }))
        return
      }
      if (j.status === 'running') {
        setJob((cur) => ({ ...cur, events: j.events ?? [] }))
        t = setTimeout(tick, 1500)
        return
      }
      if (j.run_id) {
        clearJob()
        if (route().page === 'new') { setJob(null); window.location.hash = `#/runs/${j.run_id}` } // 보고 있던 화면이면 바로 결과로
        else setJob((cur) => ({ ...cur, status: 'done', run_id: j.run_id, events: j.events ?? cur.events }))
        return
      }
      clearJob()
      setJob((cur) => ({ ...cur, status: 'error', error: j.error || '추계를 끝내지 못했다.', events: j.events ?? cur.events }))
    }).catch(() => { if (live) t = setTimeout(tick, 3000) })
    tick()
    return () => { live = false; clearTimeout(t) }
  }, [job?.id, job?.status])

  const start = async (payload, label) => {
    const res = await fetch(`${API}/api/nabo/ai/run`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
    const j = await res.json()
    if (j.error) throw new Error(j.error)
    const next = { id: j.job, label, status: 'running', started: Date.now(), events: [] }
    saveJob(next)
    setJob(next)
  }
  return (
    <div className="sv-app">
      <aside className="sv-side">
        <a className="sv-brand" href={STATIC ? '#/runs' : '#/new'}><i>₩</i><span>법안 비용추계</span></a>
        <nav>
          {NAV.map(([k, label]) => <a key={k} href={`#/${k}`} className={active === k ? 'on' : ''}>{label}</a>)}
        </nav>
        {job?.status === 'running' && active !== 'new' && (
          <a className="sv-job" href="#/new"><span className="ai-spinner small" /><span>추계 중<small>{job.label}</small></span></a>
        )}
        {job?.status === 'done' && (
          <a className="sv-job done" href={`#/runs/${job.run_id}`} onClick={() => setJob(null)}><span>추계 완료<small>결과 보기</small></span></a>
        )}
        {STATIC && <p className="sv-side-note">읽기 전용 보관본</p>}
      </aside>
      <main className="sv-main">
        {r.page === 'new' && !STATIC && <NewEstimate job={job} onStart={start} />}
        {r.page === 'runs' && !r.id && <RunList />}
        {r.page === 'runs' && r.id && <RunPage key={r.id} runId={r.id} onPick={setPicked} />}
        {r.page === 'ledger' && !STATIC && <FindPage />}
      </main>
      <SourceDrawer source={picked} cutoff={picked?.cutoff} onClose={() => setPicked(null)} />
    </div>
  )
}
