import React, { createContext, useContext, useEffect, useMemo, useState } from 'react'
import type { AppState, QuizAttempt, Settings } from '../types'
import { loadState, saveState, defaultState, resetState, defaultSettings } from '../lib/storage'
import { computePlan, type Plan } from '../lib/planner'

interface StoreCtx {
  state: AppState
  plan: Plan
  toggleLecture: (chapterId: string, lectureId: string) => void
  addMinutes: (chapterId: string, lectureId: string, minutes: number) => void
  startLectureSession: (chapterId: string, lectureId: string, minutes: number) => void
  saveQuiz: (attempt: QuizAttempt) => void
  saveNote: (key: string, text: string) => void
  updateSettings: (patch: Partial<Settings>) => void
  resetAll: () => void
}

const Ctx = createContext<StoreCtx | null>(null)

function todayISO() {
  return new Date().toISOString().slice(0, 10)
}

export function StoreProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<AppState>(() => loadState())

  useEffect(() => {
    saveState(state)
  }, [state])

  const actions = useMemo(() => {
    const key = (c: string, l: string) => `${c}:${l}`
    return {
      toggleLecture(chapterId: string, lectureId: string) {
        setState((s) => {
          const k = key(chapterId, lectureId)
          const prev = s.lectureProgress[k]
          const wasCompleted = prev?.completed
          const next = {
            completed: !wasCompleted,
            minutesSpent: prev?.minutesSpent || 0,
            lastStudied: new Date().toISOString(),
          }
          return { ...s, lectureProgress: { ...s.lectureProgress, [k]: next } }
        })
      },
      addMinutes(chapterId: string, lectureId: string, minutes: number) {
        if (minutes <= 0) return
        setState((s) => {
          const k = key(chapterId, lectureId)
          const prev = s.lectureProgress[k]
          return {
            ...s,
            lectureProgress: {
              ...s.lectureProgress,
              [k]: {
                completed: prev?.completed || false,
                minutesSpent: (prev?.minutesSpent || 0) + minutes,
                lastStudied: new Date().toISOString(),
              },
            },
          }
        })
      },
      startLectureSession(chapterId: string, lectureId: string, minutes: number) {
        // Called when leaving a lecture: logs time + updates streak
        if (minutes <= 0) return
        setState((s) => {
          const k = key(chapterId, lectureId)
          const prev = s.lectureProgress[k]
          const t = todayISO()
          const log = [...s.studyLog]
          const idx = log.findIndex((r) => r.date === t)
          if (idx >= 0) log[idx] = { date: t, minutes: log[idx].minutes + minutes }
          else log.push({ date: t, minutes })
          const last = s.streak.lastDate
          let count = s.streak.count
          if (last === t) {
            // already counted today
          } else if (last) {
            const prevDay = new Date(last + 'T00:00:00Z')
            prevDay.setUTCDate(prevDay.getUTCDate() + 1)
            const expected = prevDay.toISOString().slice(0, 10)
            count = expected === t ? count + 1 : 1
          } else {
            count = 1
          }
          return {
            ...s,
            lectureProgress: {
              ...s.lectureProgress,
              [k]: {
                completed: prev?.completed || false,
                minutesSpent: (prev?.minutesSpent || 0) + minutes,
                lastStudied: new Date().toISOString(),
              },
            },
            studyLog: log,
            streak: { lastDate: t, count },
          }
        })
      },
      saveQuiz(attempt: QuizAttempt) {
        setState((s) => ({ ...s, quizAttempts: [...s.quizAttempts, attempt] }))
      },
      saveNote(k: string, text: string) {
        setState((s) => ({ ...s, notes: { ...s.notes, [k]: text } }))
      },
      updateSettings(patch: Partial<Settings>) {
        setState((s) => ({ ...s, settings: { ...s.settings, ...patch } }))
      },
      resetAll() {
        setState(resetState())
      },
    }
  }, [])

  const plan = useMemo(() => computePlan(state), [state])

  const value: StoreCtx = { state, plan, ...actions }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useStore() {
  const v = useContext(Ctx)
  if (!v) throw new Error('useStore outside provider')
  return v
}

export { defaultSettings }
