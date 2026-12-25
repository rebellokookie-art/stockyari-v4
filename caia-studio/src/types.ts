// Core domain types for CAIA Studio

export interface KeyTerm {
  term: string
  definition: string
}

export interface Formula {
  label: string
  expr: string
  note?: string
}

export interface Lecture {
  id: string
  title: string
  summary: string // what you will learn
  estMinutes: number
  content: string[] // paragraphs (plain text, rendered with **bold** support)
  keyTerms: KeyTerm[]
  formulas?: Formula[]
  examTips?: string[]
}

export interface QuizQuestion {
  id: string
  question: string
  options: string[]
  correct: number // index into options
  explanation: string
}

export interface Chapter {
  id: string
  index: number
  title: string
  subtitle: string
  weight: number // share of total study hours (0-100)
  accent: string // hex used for theming the chapter
  lectures: Lecture[]
  quiz: QuizQuestion[]
}

// ---- Progress / persistence ----

export interface LectureProgress {
  completed: boolean
  minutesSpent: number
  lastStudied: string | null // ISO date
}

export interface QuizAttempt {
  chapterId: string
  score: number
  total: number
  passed: boolean
  date: string // ISO
  answers: number[] // chosen option index per question
}

export interface Settings {
  examDate: string // ISO yyyy-mm-dd
  totalHours: number // planned budget (default 300)
  examName: string
  apiKey: string // optional, for AI doubt solver
  apiBase: string // openai-compatible base url
  model: string
  useMockAI: boolean // fallback when no key
  dailyStudyHours: number // optional override
}

export interface AppState {
  version: number
  settings: Settings
  lectureProgress: Record<string, LectureProgress> // key: `${chapterId}:${lectureId}`
  quizAttempts: QuizAttempt[]
  notes: Record<string, string> // key chapterId:lectureId -> free text
  studyLog: { date: string; minutes: number }[] // daily accumulated minutes
  streak: { lastDate: string | null; count: number }
}
