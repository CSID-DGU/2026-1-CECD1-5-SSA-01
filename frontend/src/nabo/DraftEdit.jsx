import { useEffect, useRef, useState } from 'react'
import { API, tone } from './util.js'

// 읽기 전용 보관본: 초안을 화면 안에 띄운다(보관본에선 새 창 링크가 앱 화면을 덮어 버린다).
export function DocView({ src, title }) {
  return (
    <div className="dx dx-ro">
      <div className="dx-doc">
        <div className="dx-bar"><b>{title}</b></div>
        <iframe src={src} title={title} />
      </div>
    </div>
  )
}

// 초안 편집 탭: 왼쪽 비용추계서 초안, 오른쪽 AI 대화창. 고칠 때마다 초안을 다시 불러오고 보던 위치를 지킨다.
export default function DraftEdit({ runId, edits, report, onDone }) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState(null) // 저장되지 않는 답(고친 곳 없음 · 되돌림 · 오류)
  const [pending, setPending] = useState('') // 보내는 중인 요청: 답이 오기 전에 대화창에 먼저 올린다
  const [ver, setVer] = useState(0)
  const frame = useRef(null)
  const scroll = useRef(0)
  const log = useRef(null)
  const root = useRef(null)

  // 탭을 열면 탭 줄 바로 아래부터 화면을 꽉 채우게 내려 준다(입력창이 화면 밖으로 나가지 않게).
  useEffect(() => {
    const tabs = root.current?.parentElement?.querySelector('.sv-tabs')
    const head = document.querySelector('.sv-top')?.offsetHeight ?? 0
    if (tabs) window.scrollTo({ top: Math.max(0, tabs.getBoundingClientRect().top + window.scrollY - head - 8), behavior: 'smooth' })
  }, [])

  useEffect(() => { log.current?.scrollTo(0, log.current.scrollHeight) }, [edits?.length, note, busy, pending])

  const reload = () => {
    try { scroll.current = frame.current?.contentWindow?.scrollY ?? 0 } catch { scroll.current = 0 }
    setVer((v) => v + 1)
  }
  const restore = () => {
    try { frame.current?.contentWindow?.scrollTo(0, scroll.current) } catch { /* 다른 출처면 무시 */ }
  }

  const send = async (path, body) => {
    setBusy(true)
    setNote(null)
    if (path === 'edit') {
      setPending(body.instruction)
      setText('')
    }
    try {
      const r = await fetch(`${API}/api/nabo/ai/${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      const j = await r.json()
      if (j.error) throw new Error(j.error)
      if (path === 'edit') {
        if (!j.changed) setNote({ ask: body.instruction, reply: j.reply || '고친 곳이 없다.', warnings: j.warnings })
      } else {
        setNote({ reply: j.undone ? `${j.undone}번째 수정(“${j.instruction}”)을 되돌렸다.` : '되돌릴 수정이 없다.' })
      }
      onDone(j.run)
      reload()
    } catch (e) {
      setNote({ ask: body.instruction, reply: String(e.message || e), error: true })
      if (path === 'edit') setText(body.instruction) // 실패하면 다시 보낼 수 있게 입력창에 돌려준다
    } finally {
      setPending('')
      setBusy(false)
    }
  }
  const submit = () => text.trim() && !busy && send('edit', { run_id: runId, instruction: text.trim() })

  return (
    <div className="dx" ref={root}>
      <div className="dx-doc">
        <div className="dx-bar">
          <b>비용추계서 초안</b>
          <span className="dx-bar-r">
            <a className="sv-btn" href={report} target="_blank" rel="noreferrer">새 창에서 보기</a>
          </span>
        </div>
        <iframe key={ver} ref={frame} src={report} title="비용추계서 초안" onLoad={restore} />
      </div>
      <aside className="dx-chat">
        <div className="dx-head">
          <b>AI로 초안 고치기</b>
          <p>값을 바꾸라고 하면 다시 계산하고, 문장은 문단만 고친다. 표는 계산 결과라 직접 고치지 않는다.</p>
        </div>
        <div className="dx-log" ref={log}>
          {!edits?.length && !note && !busy && !pending && (
            <div className="dx-empty">
              <p>예시</p>
              {['Ⅲ-2의 추계기간 설명을 더 짧게 써 줘', '대상 인원을 부처 자료 기준으로 ○○명으로 넣어 줘', '첫 문단을 더 간결하게 다듬어 줘'].map((s) => (
                <button key={s} onClick={() => setText(s)}>{s}</button>
              ))}
            </div>
          )}
          {edits?.map((e) => (
            <div key={e.no} className="dx-turn">
              <p className="dx-me">{e.instruction}</p>
              <div className="dx-ai">
                {e.reply && <p>{tone(e.reply)}</p>}
                {e.applied?.length > 0 && <ul>{e.applied.map((a, i) => <li key={i}>{a}</li>)}</ul>}
                {e.warnings?.length > 0 && <ul className="warn">{e.warnings.map((w, i) => <li key={i}>⚠ {w}</li>)}</ul>}
                <small>{e.no}번째 수정 · {e.at}</small>
              </div>
            </div>
          ))}
          {note && (
            <div className="dx-turn">
              {note.ask && <p className="dx-me">{note.ask}</p>}
              <div className={`dx-ai ${note.error ? 'err' : ''}`}>
                <p>{tone(note.reply)}</p>
                {note.warnings?.length > 0 && <ul className="warn">{note.warnings.map((w, i) => <li key={i}>⚠ {w}</li>)}</ul>}
              </div>
            </div>
          )}
          {busy && (
            <div className="dx-turn">
              {pending && <p className="dx-me">{pending}</p>}
              <div className="dx-ai dx-wait">고치는 중…</div>
            </div>
          )}
        </div>
        <div className="dx-input">
          <textarea rows={3} value={text} disabled={busy} placeholder="고칠 내용을 말로 적는다 (Enter 보내기 · Shift+Enter 줄바꿈)"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit() } }} />
          <div className="dx-input-bar">
            <button className="sv-btn" disabled={busy || !edits?.length} onClick={() => send('edit/undo', { run_id: runId })}>마지막 수정 되돌리기</button>
            <button className="sv-btn primary" disabled={busy || !text.trim()} onClick={submit}>{busy ? '고치는 중…' : '보내기'}</button>
          </div>
        </div>
      </aside>
    </div>
  )
}
