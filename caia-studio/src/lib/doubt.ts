import type { Chapter, Settings } from '../types'
import { CURRICULUM } from '../data/curriculum'

export interface Retrieved {
  chapterTitle: string
  lectureTitle: string
  paragraph: string
  keyTerms: { term: string; definition: string }[]
}

// Lightweight tokenize + score retrieval over the curriculum.
function tokenize(s: string): string[] {
  return s
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, ' ')
    .split(/\s+/)
    .filter((w) => w.length > 2)
}

function scoreParagraph(qTokens: Set<string>, text: string): number {
  const t = tokenize(text)
  let s = 0
  for (const w of t) if (qTokens.has(w)) s += 1
  return s
}

export function retrieve(question: string, limit = 3): Retrieved[] {
  const qTokens = new Set(tokenize(question))
  const scored: { score: number; item: Retrieved }[] = []
  CURRICULUM.forEach((chapter: Chapter) => {
    chapter.lectures.forEach((lec) => {
      const paragraphs = lec.content
      const local = lec.keyTerms.map((k) => k.term).join(' ')
      const full = lec.title + ' ' + lec.summary + ' ' + local + ' ' + paragraphs.join(' ')
      const sc = scoreParagraph(qTokens, full)
      if (sc > 0) {
        // pick the best paragraph
        let bestP = paragraphs[0]
        let bestScore = -1
        paragraphs.forEach((p) => {
          const ps = scoreParagraph(qTokens, p)
          if (ps > bestScore) {
            bestScore = ps
            bestP = p
          }
        })
        scored.push({
          score: sc,
          item: {
            chapterTitle: chapter.title,
            lectureTitle: lec.title,
            paragraph: bestP,
            keyTerms: lec.keyTerms,
          },
        })
      }
    })
  })
  scored.sort((a, b) => b.score - a.score)
  return scored.slice(0, limit).map((x) => x.item)
}

function offlineAnswer(question: string): string {
  const hits = retrieve(question, 3)
  if (hits.length === 0) {
    return (
      "I couldn't find a direct match for that in your CAIA Level 1 curriculum yet. " +
      'Try rephrasing, or add an OpenAI-compatible API key in Settings to unlock the full AI tutor that can reason across topics. ' +
      'In the meantime, browse the relevant chapter lectures — every term is defined there.'
    )
  }
  const parts = hits.map((h, i) => {
    const terms = h.keyTerms
      .slice(0, 4)
      .map((k) => `• **${k.term}**: ${k.definition}`)
      .join('\n')
    return `**${i + 1}. ${h.lectureTitle}** — *${h.chapterTitle}*\n${h.paragraph}\n\nKey terms:\n${terms}`
  })
  return (
    "Here's what your CAIA Level 1 curriculum says (offline mode):\n\n" +
    parts.join('\n\n') +
    '\n\nTip: add an API key in Settings for a conversational AI tutor that explains, quizzes you, and follows up.'
  )
}

export interface HistoryMsg {
  role: 'user' | 'assistant'
  content: string
}

export async function askDoubt(
  question: string,
  settings: Settings,
  history: HistoryMsg[],
  contextChapter?: string,
): Promise<string> {
  // Online mode
  if (!settings.useMockAI && settings.apiKey) {
    try {
      const hits = retrieve(question, 4)
      const contextText = hits
        .map((h) => `Lecture "${h.lectureTitle}" (${h.chapterTitle}): ${h.paragraph}`)
        .join('\n\n')
      const system =
        'You are CAIA Tutor, an expert coach for the CAIA Level 1 (Chartered Alternative Investment Analyst) exam. ' +
        'Answer clearly and simply for a complete beginner, define every technical term on first use, use short paragraphs, ' +
        'and give a remember-this takeaway. Keep responses concise and exam-focused. ' +
        (contextChapter ? `The student is currently studying: ${contextChapter}. ` : '') +
        'Base factual answers on the following curriculum excerpts when relevant:\n\n' +
        (contextText || '(no direct curriculum excerpt retrieved)')
      const messages = [
        { role: 'system', content: system },
        ...history.map((m) => ({ role: m.role, content: m.content })),
        { role: 'user', content: question },
      ]
      const res = await fetch(`${settings.apiBase.replace(/\/$/, '')}/chat/completions`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${settings.apiKey}`,
        },
        body: JSON.stringify({ model: settings.model, messages, temperature: 0.3, max_tokens: 800 }),
      })
      if (!res.ok) {
        const t = await res.text().catch(() => '')
        return `AI request failed (${res.status}). ${t.slice(0, 200)}\n\nFalling back to offline tutor:\n\n${offlineAnswer(question)}`
      }
      const data = await res.json()
      const content: string | undefined = data?.choices?.[0]?.message?.content
      if (!content) return offlineAnswer(question)
      return content
    } catch (e: any) {
      return `Could not reach the AI endpoint (${(e && e.message) || 'network error'}).\n\nOffline tutor:\n\n${offlineAnswer(question)}`
    }
  }
  // Offline mode
  return offlineAnswer(question)
}
