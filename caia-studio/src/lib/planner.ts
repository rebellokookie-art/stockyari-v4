import type { AppState, Chapter, QuizAttempt } from '../types'
import { CURRICULUM, OFFICIAL_EXAM_WINDOWS } from '../data/curriculum'

export interface ChapterPlan {
  chapter: Chapter
  allocatedHours: number
  spentHours: number
  remainingHours: number
  totalLectures: number
  completedLectures: number
  pctComplete: number
  quizPassed: boolean
  bestQuizScore: number
}

export interface Plan {
  examName: string
  examDate: string
  todayISO: string
  daysRemaining: number
  totalBudgetHours: number
  hoursStudied: number
  hoursRemaining: number
  dailyTargetHours: number
  overallPct: number
  totalLectures: number
  completedLectures: number
  totalChapters: number
  completedChapters: number
  chapters: ChapterPlan[]
  notifications: Notification[]
  onTrack: boolean
  streak: number
}

export interface Notification {
  id: string
  level: 'info' | 'warn' | 'good'
  text: string
}

function dateOnly(d: Date): string {
  return d.toISOString().slice(0, 10)
}

function addDaysISO(iso: string, days: number): string {
  const d = new Date(iso + 'T00:00:00Z')
  d.setUTCDate(d.getUTCDate() + days)
  return d.toISOString().slice(0, 10)
}

export function computePlan(state: AppState): Plan {
  const today = new Date()
  const todayISO = dateOnly(today)
  const examDate = state.settings.examDate
  const totalBudgetHours = state.settings.totalHours

  const msPerDay = 86400000
  const exam = new Date(examDate + 'T00:00:00Z').getTime()
  const daysRemaining = Math.max(0, Math.round((exam - today.getTime()) / msPerDay))

  const minutesStudied = state.studyLog.reduce((s, r) => s + r.minutes, 0)
  const hoursStudied = minutesStudied / 60
  const hoursRemaining = Math.max(0, totalBudgetHours - hoursStudied)

  const dailyTargetHours =
    state.settings.dailyStudyHours > 0
      ? state.settings.dailyStudyHours
      : daysRemaining > 0
        ? hoursRemaining / daysRemaining
        : totalBudgetHours

  let totalLectures = 0
  let completedLectures = 0
  let totalChapters = CURRICULUM.length
  let completedChapters = 0

  const chapters: ChapterPlan[] = CURRICULUM.map((chapter) => {
    const total = chapter.lectures.length
    let completed = 0
    let spentMin = 0
    chapter.lectures.forEach((lec) => {
      const p = state.lectureProgress[`${chapter.id}:${lec.id}`]
      if (p) {
        if (p.completed) completed++
        spentMin += p.minutesSpent || 0
      }
    })
    totalLectures += total
    completedLectures += completed

    const allocatedHours = (chapter.weight / 100) * totalBudgetHours
    const spentHours = spentMin / 60
    const quizAttempts = state.quizAttempts.filter((a) => a.chapterId === chapter.id)
    const best = quizAttempts.reduce((m, a) => Math.max(m, a.score / a.total), 0)
    const quizPassed = quizAttempts.some((a) => a.passed)

    const done = completed === total && quizPassed
    if (done) completedChapters++

    return {
      chapter,
      allocatedHours,
      spentHours,
      remainingHours: Math.max(0, allocatedHours - spentHours),
      totalLectures: total,
      completedLectures: completed,
      pctComplete: total ? completed / total : 0,
      quizPassed,
      bestQuizScore: best,
    }
  })

  const overallPct = totalLectures ? completedLectures / totalLectures : 0

  // Notifications
  const notifications: Notification[] = []
  const officialWindow = OFFICIAL_EXAM_WINDOWS.find(
    (window) => examDate >= window.start && examDate <= window.end,
  )
  if (daysRemaining === 0) {
    notifications.push({ id: 'exam', level: 'warn', text: `Your study target date (${examDate}) is here — you've got this!` })
  } else {
    notifications.push({
      id: 'countdown',
      level: daysRemaining <= 45 ? 'warn' : 'info',
      text: officialWindow
        ? `${daysRemaining} days until the ${officialWindow.label} opens (${officialWindow.start}–${officialWindow.end}).`
        : `${daysRemaining} days until ${state.settings.examName} (${examDate}).`,
    })
  }

  if (officialWindow && todayISO <= officialWindow.registrationClose) {
    notifications.push({
      id: `registration-${officialWindow.start}`,
      level: 'warn',
      text: `Registration for the ${officialWindow.label} closes on ${officialWindow.registrationClose}.`,
    })
  }

  if (dailyTargetHours > 0 && dailyTargetHours < 1.5) {
    notifications.push({ id: 'light', level: 'good', text: `Comfortable pace: ~${dailyTargetHours.toFixed(1)} h/day keeps you on track.` })
  } else if (dailyTargetHours >= 1.5 && dailyTargetHours <= 3) {
    notifications.push({ id: 'moderate', level: 'info', text: `Plan ~${dailyTargetHours.toFixed(1)} focused h/day to finish in time.` })
  } else if (dailyTargetHours > 3) {
    notifications.push({ id: 'heavy', level: 'warn', text: `Behind pace: need ~${dailyTargetHours.toFixed(1)} h/day — increase study or extend budget.` })
  }

  // Behind-schedule check: compare studied fraction vs elapsed fraction
  const totalPlanDays = Math.max(1, daysRemaining + Math.ceil(hoursStudied / Math.max(0.01, dailyTargetHours || 1)))
  // simpler: expected completed fraction by now
  const totalPlanDays2 = Math.max(1, totalPlanDays)
  const elapsedFrac = totalPlanDays2 > 0 ? 1 - daysRemaining / totalPlanDays2 : 1
  const studiedFrac = totalBudgetHours ? hoursStudied / totalBudgetHours : 0
  const actuallyOnTrack = studiedFrac >= elapsedFrac - 0.05
  if (!actuallyOnTrack && daysRemaining > 0) {
    notifications.push({
      id: 'behind',
      level: 'warn',
      text: `You're ~${Math.round((elapsedFrac - studiedFrac) * 100)}% behind schedule — pick up the pace or add hours.`,
    })
  }

  // Chapters with low progress but high weight
  chapters.forEach((c) => {
    if (c.pctComplete < 0.34 && c.chapter.weight >= 16) {
      notifications.push({
        id: `low-${c.chapter.id}`,
        level: 'warn',
        text: `"${c.chapter.title}" is a big topic (${c.chapter.weight}% of plan) — only ${Math.round(c.pctComplete * 100)}% of lectures done.`,
      })
    }
  })

  // Quiz reminders
  chapters.forEach((c) => {
    if (c.completedLectures === c.totalLectures && !c.quizPassed) {
      notifications.push({
        id: `quiz-${c.chapter.id}`,
        level: 'info',
        text: `All lectures in "${c.chapter.title}" done — take the chapter test to lock it in.`,
      })
    }
  })

  if (completedChapters === totalChapters && totalChapters > 0) {
    notifications.push({ id: 'done', level: 'good', text: 'All chapters complete with passing tests — you are exam-ready!' })
  }

  return {
    examName: state.settings.examName,
    examDate,
    todayISO,
    daysRemaining,
    totalBudgetHours,
    hoursStudied,
    hoursRemaining,
    dailyTargetHours,
    overallPct,
    totalLectures,
    completedLectures,
    totalChapters,
    completedChapters,
    chapters,
    notifications,
    onTrack: actuallyOnTrack,
    streak: state.streak.count,
  }
}

export { addDaysISO, dateOnly }
