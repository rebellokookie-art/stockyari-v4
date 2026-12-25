import React, { useState } from 'react'
import { useStore } from '../state/store'
import { IconTrash, IconCheck } from './Icons'
import { OFFICIAL_EXAM_WINDOWS } from '../data/curriculum'

export function Settings() {
  const { state, updateSettings, resetAll } = useStore()
  const s = state.settings
  const [confirm, setConfirm] = useState(false)
  const [saved, setSaved] = useState(false)

  function set<K extends keyof typeof s>(k: K, v: (typeof s)[K]) {
    updateSettings({ [k]: v } as any)
    setSaved(true)
    setTimeout(() => setSaved(false), 1500)
  }

  return (
    <div className="settings">
      <div className="cl-head">
        <h1>Settings</h1>
        <p>Customize your exam target, study budget, and the AI tutor.</p>
      </div>

      <section className="panel">
        <div className="panel-head"><h2>Exam & plan</h2></div>
        <div className="form-grid">
          <label>
            <span>Exam name</span>
            <input value={s.examName} onChange={(e) => set('examName', e.target.value)} />
          </label>
          <label>
            <span>Study-completion target (first day of exam window)</span>
            <input type="date" value={s.examDate} onChange={(e) => set('examDate', e.target.value)} />
          </label>
          <label>
            <span>Total study budget (hours)</span>
            <input type="number" min={1} value={s.totalHours} onChange={(e) => set('totalHours', Math.max(1, +e.target.value))} />
          </label>
          <label>
            <span>Daily study target override (h, 0 = auto)</span>
            <input type="number" min={0} step={0.5} value={s.dailyStudyHours} onChange={(e) => set('dailyStudyHours', +e.target.value)} />
          </label>
        </div>
        <div className="window-presets">
          <span>Official 2027 Level I windows:</span>
          {OFFICIAL_EXAM_WINDOWS.map((window) => (
            <button
              key={window.start}
              className={`btn-ghost window-preset ${s.examDate === window.start ? 'active-preset' : ''}`}
              onClick={() => set('examDate', window.start)}
            >
              {window.label} · {window.start} to {window.end}
            </button>
          ))}
        </div>
        <p className="hint">CAIA does not offer a Level I exam in April. The planner splits your {s.totalHours}h budget across chapters by exam weight and calculates the daily hours needed to finish by {s.examDate}. March 2027 registration closes on 1 February 2027.</p>
      </section>

      <section className="panel">
        <div className="panel-head"><h2>AI Doubt Solver</h2></div>
        <div className="toggle-row">
          <div>
            <strong>Use built-in offline tutor</strong>
            <p>When on, answers come from your curriculum (no key needed). Turn off to use a live AI API instead.</p>
          </div>
          <button className={`switch ${s.useMockAI ? 'on' : ''}`} onClick={() => set('useMockAI', !s.useMockAI)}>
            <span className="knob" />
          </button>
        </div>

        <div className="form-grid">
          <label>
            <span>API base URL (OpenAI-compatible)</span>
            <input value={s.apiBase} onChange={(e) => set('apiBase', e.target.value)} placeholder="https://api.openai.com/v1" />
          </label>
          <label>
            <span>Model</span>
            <input value={s.model} onChange={(e) => set('model', e.target.value)} placeholder="gpt-4o-mini" />
          </label>
          <label className="full">
            <span>API key (stored only in this browser)</span>
            <input type="password" value={s.apiKey} onChange={(e) => set('apiKey', e.target.value)} placeholder="sk-…" />
          </label>
        </div>
        <p className="hint">
          Works with any OpenAI-compatible endpoint (OpenAI, Azure, local LLMs like Ollama/LM Studio via their /v1). Your key stays in this browser's localStorage and is sent only to the API base you set.
        </p>
      </section>

      <section className="panel danger">
        <div className="panel-head"><h2>Data</h2></div>
        {!confirm ? (
          <button className="btn-danger" onClick={() => setConfirm(true)}><IconTrash size={16} /> Reset all progress</button>
        ) : (
          <div className="confirm-row">
            <span>Erase all lectures, quizzes, notes & settings?</span>
            <div>
              <button className="btn-ghost" onClick={() => setConfirm(false)}>Cancel</button>
              <button className="btn-danger" onClick={() => { resetAll(); setConfirm(false) }}>Yes, reset</button>
            </div>
          </div>
        )}
      </section>

      {saved && <div className="saved-toast"><IconCheck size={16} /> Saved</div>}
    </div>
  )
}
