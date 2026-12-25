import React, { useEffect, useRef, useState } from 'react'
import { useStore } from '../state/store'
import { askDoubt, type HistoryMsg } from '../lib/doubt'
import { IconSend, IconSparkles, IconBrain } from './Icons'
import { Rich } from '../lib/rich'

const SUGGESTIONS = [
  'What exactly is an alternative investment?',
  'Explain cap rate vs NOI in real estate',
  'Why is a high-water mark important in hedge funds?',
  'How does leverage create value in a buyout?',
  'What is roll yield in commodities?',
]

export function DoubtSolver({ contextChapter }: { contextChapter?: string }) {
  const { state } = useStore()
  const [messages, setMessages] = useState<HistoryMsg[]>([
    { role: 'assistant', content: "Hi! I'm your CAIA Tutor. Ask me anything from the curriculum — concepts, formulas, or exam tips. I'll define every term and keep it simple." },
  ])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const scrollRef = useRef<HTMLDivElement>(null)
  const online = !state.settings.useMockAI && !!state.settings.apiKey

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, busy])

  async function send(text: string) {
    const q = text.trim()
    if (!q || busy) return
    const next: HistoryMsg[] = [...messages, { role: 'user', content: q }]
    setMessages(next)
    setInput('')
    setBusy(true)
    const reply = await askDoubt(q, state.settings, next, contextChapter)
    setMessages([...next, { role: 'assistant', content: reply }])
    setBusy(false)
  }

  return (
    <div className="doubts">
      <div className="doubts-head">
        <div className="doubts-title">
          <IconBrain size={22} />
          <div>
            <h1>AI Doubt Solver</h1>
            <span className={online ? 'mode-online' : 'mode-offline'}>
              {online ? '● AI tutor online (API connected)' : '○ Offline tutor (add API key in Settings for full AI)'}
            </span>
          </div>
        </div>
        {contextChapter && <span className="ctx-pill">Studying: {contextChapter}</span>}
      </div>

      <div className="chat" ref={scrollRef}>
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}`}>
            {m.role === 'assistant' && <div className="msg-av"><IconSparkles size={16} /></div>}
            <div className="msg-bubble"><Rich text={m.content} /></div>
          </div>
        ))}
        {busy && (
          <div className="msg assistant">
            <div className="msg-av"><IconSparkles size={16} /></div>
            <div className="msg-bubble typing"><span /> <span /> <span /></div>
          </div>
        )}
      </div>

      <div className="chips">
        {SUGGESTIONS.map((s) => (
          <button key={s} className="chip" onClick={() => send(s)} disabled={busy}>{s}</button>
        ))}
      </div>

      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(input) }}>
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask any CAIA doubt…"
          disabled={busy}
        />
        <button type="submit" disabled={busy || !input.trim()} className="send-btn"><IconSend size={18} /></button>
      </form>
    </div>
  )
}
