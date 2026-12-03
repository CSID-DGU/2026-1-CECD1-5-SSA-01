import { useState } from 'react'
import Feed from './Feed.jsx'
import { Pipeline, Progress } from './Pipeline.jsx'

// 진행 상태(job)는 App이 들고 있다 — 이 화면을 떠났다 와도 같은 추계를 이어서 보여 준다
export default function NewEstimate({ job, onStart }) {
  const [error, setError] = useState('')
  const [drag, setDrag] = useState(false)
  const running = job?.status === 'running'

  const upload = (file) => {
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.pdf')) { setError('PDF 파일만 올릴 수 있다.'); return }
    setError('')
    const reader = new FileReader()
    reader.onload = () => onStart({ pdf_b64: reader.result, filename: file.name }, file.name).catch((e) => setError(String(e.message || e)))
    reader.readAsDataURL(file)
  }

  return (
    <div className={`sv-page ${running ? 'wide' : 'narrow'}`}>
      <header className="sv-head">
        <div className="sv-head-text">
          <h1>새 비용추계</h1>
          <p className="sv-meta">의안 원문을 올리면 회답 유형을 판정하고, 추계 대상이면 금액과 비용추계서 초안까지 만든다.</p>
        </div>
      </header>

      {!running && (
        <div className="sv-stack">
          <div
            className={`ai-drop ${drag ? 'on' : ''}`}
            onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files[0]) }}
          >
            <b>의안 원문 PDF를 여기에 끌어다 놓는다</b>
            <span>의안정보시스템의 의안 원문 PDF</span>
            <label className="ai-file">파일 선택<input type="file" accept="application/pdf" onChange={(e) => upload(e.target.files[0])} /></label>
          </div>
          <ol className="sv-how">
            <li><b>회답 유형 판정</b><span>재정수반요인을 찾아 요인별로 추계·미첨부·추계 보류를 정한다.</span></li>
            <li><b>근거 수집</b><span>발의일 이전에 공개된 자료와 선례만 쓴다.</span></li>
            <li><b>계산</b><span>계산은 코드가 하고, 모든 숫자에 출처를 붙인다.</span></li>
            <li><b>초안</b><span>비용추계서·미첨부 사유서 초안을 HWPX·PDF로 내려받는다.</span></li>
          </ol>
        </div>
      )}

      {(error || job?.status === 'error') && <p className="nb-error">{error || job.error}</p>}

      {running && (
        <div className="fd-run">
          <section className="sv-card">
            <Progress events={job.events} label={job.label} started={job.started} />
            <Pipeline events={job.events} running />
            <p className="sv-sub">다른 화면으로 가도 추계는 계속 진행된다. 끝나면 왼쪽 메뉴에 표시한다.</p>
          </section>
          <Feed events={job.events} running />
        </div>
      )}
    </div>
  )
}
