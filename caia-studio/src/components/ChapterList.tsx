import React from 'react'
import { useStore } from '../state/store'
import { CURRICULUM } from '../data/curriculum'
import { IconCheck, IconChevron, IconClock, IconAward, IconBook } from './Icons'

export function ChapterList({ onOpenLecture, onOpenQuiz }: { onOpenLecture: (c: string, l: string) => void; onOpenQuiz: (c: string) => void }) {
  const { state } = useStore()

  return (
    <div className="chapterlist">
      <div className="cl-head">
        <h1>Curriculum</h1>
        <p>{CURRICULUM.length} chapters covering 7 official 2027 topic areas · {CURRICULUM.reduce((s, c) => s + c.lectures.length, 0)} lectures · zero-to-exam path</p>
      </div>
      {CURRICULUM.map((chapter) => {
        const total = chapter.lectures.length
        const done = chapter.lectures.filter((l) => state.lectureProgress[`${chapter.id}:${l.id}`]?.completed).length
        const quiz = state.quizAttempts.filter((a) => a.chapterId === chapter.id)
        const passed = quiz.some((a) => a.passed)
        const best = quiz.reduce((m, a) => Math.max(m, a.score / a.total), 0)
        return (
          <section key={chapter.id} className="cl-chapter" style={{ borderLeftColor: chapter.accent }}>
            <div className="cl-chapter-head">
              <span className="cl-num" style={{ background: chapter.accent }}>{chapter.index}</span>
              <div>
                <h2>{chapter.title}</h2>
                <p>{chapter.subtitle}</p>
              </div>
              <div className="cl-progress">
                <span className="cl-pct">{Math.round((done / total) * 100)}%</span>
                <span className="cl-count">{done}/{total}</span>
              </div>
            </div>

            <div className="lecture-list">
              {chapter.lectures.map((lec, i) => {
                const p = state.lectureProgress[`${chapter.id}:${lec.id}`]
                const completed = p?.completed
                return (
                  <button key={lec.id} className={`lecture-row ${completed ? 'done' : ''}`} onClick={() => onOpenLecture(chapter.id, lec.id)}>
                    <span className={`lec-check ${completed ? 'on' : ''}`}>{completed ? <IconCheck size={14} /> : i + 1}</span>
                    <span className="lec-body">
                      <strong>{lec.title}</strong>
                      <span className="lec-sum">{lec.summary}</span>
                    </span>
                    <span className="lec-meta">
                      <IconClock size={13} /> {lec.estMinutes}m
                    </span>
                    <IconChevron size={16} className="lec-chev" />
                  </button>
                )
              })}
            </div>

            <div className="cl-actions">
              <button
                className={`btn-test ${passed ? 'passed' : ''}`}
                disabled={done < total}
                onClick={() => onOpenQuiz(chapter.id)}
                title={done < total ? 'Finish all lectures first' : 'Take the chapter test'}
              >
                <IconAward size={15} />
                {passed ? `Test passed (${Math.round(best * 100)}%)` : done < total ? 'Test unlocks after lectures' : 'Take chapter test'}
              </button>
            </div>
          </section>
        )
      })}
    </div>
  )
}
