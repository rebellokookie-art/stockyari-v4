import React, { useEffect, useRef, useState } from 'react'
import { useStore } from '../state/store'
import { CURRICULUM } from '../data/curriculum'
import { Rich } from '../lib/rich'
import { IconArrowLeft, IconCheck, IconClock, IconNote, IconChevron } from './Icons'

export function LectureReader({ chapterId, lectureId, onBack, onOpenLecture, onTakeQuiz }: {
  chapterId: string
  lectureId: string
  onBack: () => void
  onOpenLecture: (c: string, l: string) => void
  onTakeQuiz: (c: string) => void
}) {
  const { state, toggleLecture, startLectureSession, saveNote } = useStore()
  const chapter = CURRICULUM.find((c) => c.id === chapterId)!
  const idx = chapter.lectures.findIndex((l) => l.id === lectureId)
  const lec = chapter.lectures[idx]
  const progress = state.lectureProgress[`${chapterId}:${lectureId}`]
  const completed = !!progress?.completed

  const [note, setNote] = useState(state.notes[`${chapterId}:${lectureId}`] || '')
  const [elapsed, setElapsed] = useState(0) // seconds spent this visit
  const [glossaryOpen, setGlossaryOpen] = useState(false)
  const startRef = useRef<number>(Date.now())
  const loggedRef = useRef(false)

  // live timer (updates every second for display)
  useEffect(() => {
    startRef.current = Date.now()
    loggedRef.current = false
    setElapsed(0)
    const t = setInterval(() => setElapsed(Math.floor((Date.now() - startRef.current) / 1000)), 1000)
    return () => {
      clearInterval(t)
      const mins = Math.floor((Date.now() - startRef.current) / 60000)
      if (mins > 0 && !loggedRef.current) {
        loggedRef.current = true
        startLectureSession(chapterId, lectureId, mins)
      }
    }
  }, [chapterId, lectureId])

  const prev = idx > 0 ? chapter.lectures[idx - 1] : null
  const next = idx < chapter.lectures.length - 1 ? chapter.lectures[idx + 1] : null
  const allDone = chapter.lectures.every((l) => state.lectureProgress[`${chapter.id}:${l.id}`]?.completed)

  const fmt = (s: number) => `${Math.floor(s / 60)}m ${s % 60}s`

  return (
    <div className="reader">
      <div className="reader-top">
        <button className="btn-ghost" onClick={onBack}><IconArrowLeft size={16} /> Curriculum</button>
        <div className="reader-crumb">
          <span style={{ color: chapter.accent }}>{chapter.index}. {chapter.title}</span>
          <strong>{lec.title}</strong>
        </div>
        <span className="reader-timer"><IconClock size={14} /> {fmt(elapsed)}</span>
      </div>

      <div className="reader-grid">
        <article className="reader-main">
          <h1>{lec.title}</h1>
          <div className="reader-summary">{lec.summary}</div>

          <div className="reader-content">
            {lec.content.map((p, i) => <Rich key={i} text={p} />)}
          </div>

          {lec.formulas && lec.formulas.length > 0 && (
            <div className="block">
              <h3>Key formulas</h3>
              <div className="formula-list">
                {lec.formulas.map((f, i) => (
                  <div key={i} className="formula">
                    <span className="formula-label">{f.label}</span>
                    <code>{f.expr}</code>
                    {f.note && <span className="formula-note">{f.note}</span>}
                  </div>
                ))}
              </div>
            </div>
          )}

          {lec.examTips && lec.examTips.length > 0 && (
            <div className="block exam-tips">
              <h3>Exam tips</h3>
              <ul>
                {lec.examTips.map((t, i) => <li key={i}>{t}</li>)}
              </ul>
            </div>
          )}

          <div className="reader-nav">
            {prev ? (
              <button className="btn-ghost" onClick={() => onOpenLecture(chapter.id, prev.id)}><IconChevron size={16} className="flip" /> {prev.title}</button>
            ) : <span />}
            {next ? (
              <button className="btn-ghost" onClick={() => onOpenLecture(chapter.id, next.id)}>{next.title} <IconChevron size={16} /></button>
            ) : (
              <button className="btn-primary" disabled={!allDone} onClick={() => onTakeQuiz(chapter.id)}>Take chapter test →</button>
            )}
          </div>
        </article>

        <aside className="reader-side">
          <button
            className={`mark-btn ${completed ? 'on' : ''}`}
            onClick={() => toggleLecture(chapterId, lectureId)}
          >
            <IconCheck size={16} /> {completed ? 'Marked complete' : 'Mark as complete'}
          </button>

          <div className="side-block">
            <div className="side-head"><IconNote size={15} /> My notes</div>
            <textarea
              value={note}
              placeholder="Jot down anything you want to remember…"
              onChange={(e) => setNote(e.target.value)}
              onBlur={() => saveNote(`${chapterId}:${lectureId}`, note)}
            />
          </div>

          <div className="side-block">
            <button className="side-head toggle" onClick={() => setGlossaryOpen((o) => !o)}>
              Key terms ({lec.keyTerms.length})
            </button>
            {glossaryOpen && (
              <div className="glossary">
                {lec.keyTerms.map((k, i) => (
                  <div key={i} className="gloss-item">
                    <strong>{k.term}</strong>
                    <span>{k.definition}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="side-progress">
            <span>{idx + 1} / {chapter.lectures.length} lectures</span>
            <div className="side-bar"><div style={{ width: `${((idx + 1) / chapter.lectures.length) * 100}%`, background: chapter.accent }} /></div>
          </div>
        </aside>
      </div>
    </div>
  )
}
