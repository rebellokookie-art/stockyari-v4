import React, { useState } from 'react'
import { useStore } from '../state/store'
import { CURRICULUM } from '../data/curriculum'
import { IconArrowLeft, IconCheck, IconAward, IconBook } from './Icons'

const PASS_RATIO = 0.7

export function Quiz({ chapterId, onBack, onReviewLecture }: {
  chapterId: string
  onBack: () => void
  onReviewLecture: (c: string, l: string) => void
}) {
  const { state, saveQuiz } = useStore()
  const chapter = CURRICULUM.find((c) => c.id === chapterId)!
  const [answers, setAnswers] = useState<Record<string, number>>({})
  const [submitted, setSubmitted] = useState(false)

  const total = chapter.quiz.length
  const score = submitted ? chapter.quiz.filter((q) => answers[q.id] === q.correct).length : 0
  const ratio = total ? score / total : 0
  const passed = submitted && ratio >= PASS_RATIO

  function choose(qid: string, opt: number) {
    if (submitted) return
    setAnswers((a) => ({ ...a, [qid]: opt }))
  }

  function submit() {
    const s = chapter.quiz.filter((q) => answers[q.id] === q.correct).length
    const attempt = {
      chapterId,
      score: s,
      total,
      passed: s / total >= PASS_RATIO,
      date: new Date().toISOString(),
      answers: chapter.quiz.map((q) => answers[q.id] ?? -1),
    }
    saveQuiz(attempt)
    setSubmitted(true)
  }

  function retry() {
    setAnswers({})
    setSubmitted(false)
  }

  return (
    <div className="quiz">
      <div className="reader-top">
        <button className="btn-ghost" onClick={onBack}><IconArrowLeft size={16} /> Curriculum</button>
        <div className="reader-crumb">
          <span style={{ color: chapter.accent }}>{chapter.index}. {chapter.title}</span>
          <strong>Chapter test</strong>
        </div>
        {!submitted && (
          <span className="quiz-count">{Object.keys(answers).length}/{total} answered</span>
        )}
      </div>

      {submitted && (
        <div className={`quiz-result ${passed ? 'pass' : 'fail'}`}>
          <IconAward size={28} />
          <div>
            <h2>{passed ? 'You passed!' : 'Not yet — review and retry'}</h2>
            <p>Score: <strong>{score}/{total}</strong> ({Math.round(ratio * 100)}%) · Pass mark {Math.round(PASS_RATIO * 100)}%</p>
          </div>
          <div className="result-actions">
            <button className="btn-ghost" onClick={retry}>Retry test</button>
            <button className="btn-primary" onClick={() => onReviewLecture(chapter.id, chapter.lectures[0].id)}><IconBook size={15} /> Review chapter</button>
          </div>
        </div>
      )}

      <div className="quiz-list">
        {chapter.quiz.map((q, qi) => {
          const chosen = answers[q.id]
          return (
            <div key={q.id} className={`quiz-q ${submitted ? 'submitted' : ''}`}>
              <div className="q-num">Q{qi + 1}</div>
              <div className="q-body">
                <p className="q-text">{q.question}</p>
                <div className="q-options">
                  {q.options.map((opt, oi) => {
                    const isChosen = chosen === oi
                    const isCorrect = oi === q.correct
                    let cls = 'opt'
                    if (submitted) {
                      if (isCorrect) cls += ' correct'
                      else if (isChosen) cls += ' wrong'
                    } else if (isChosen) cls += ' chosen'
                    return (
                      <button key={oi} className={cls} onClick={() => choose(q.id, oi)} disabled={submitted}>
                        <span className="opt-mark">{String.fromCharCode(65 + oi)}</span>
                        <span>{opt}</span>
                        {submitted && isCorrect && <IconCheck size={15} className="opt-ic" />}
                      </button>
                    )
                  })}
                </div>
                {submitted && (
                  <div className="q-explain">
                    <strong>Explanation:</strong> {q.explanation}
                  </div>
                )}
              </div>
            </div>
          )
        })}
      </div>

      {!submitted && (
        <div className="quiz-submit">
          <button className="btn-primary big" disabled={Object.keys(answers).length < total} onClick={submit}>
            Submit test ({Object.keys(answers).length}/{total})
          </button>
          <span className="quiz-hint">Pass mark {Math.round(PASS_RATIO * 100)}% · you can retry anytime</span>
        </div>
      )}
    </div>
  )
}
