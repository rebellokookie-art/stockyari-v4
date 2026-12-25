import type { AppState, Settings } from '../types'
import { DEFAULT_EXAM_DATE } from '../data/curriculum'

const STORAGE_KEY = 'caia-studio-state-v1'
export const STATE_VERSION = 1

export const defaultSettings: Settings = {
  examDate: DEFAULT_EXAM_DATE,
  totalHours: 300,
  examName: 'CAIA Level 1',
  apiKey: '',
  apiBase: 'https://api.openai.com/v1',
  model: 'gpt-4o-mini',
  useMockAI: true,
  dailyStudyHours: 0, // 0 = auto-compute
}

export function defaultState(): AppState {
  return {
    version: STATE_VERSION,
    settings: { ...defaultSettings },
    lectureProgress: {},
    quizAttempts: [],
    notes: {},
    studyLog: [],
    streak: { lastDate: null, count: 0 },
  }
}

export function loadState(): AppState {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return defaultState()
    const parsed = JSON.parse(raw) as AppState
    if (!parsed || parsed.version !== STATE_VERSION) return defaultState()
    // merge settings defaults in case schema changed
    return { ...defaultState(), ...parsed, settings: { ...defaultSettings, ...parsed.settings } }
  } catch {
    return defaultState()
  }
}

export function saveState(state: AppState) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state))
  } catch {
    /* ignore quota errors */
  }
}

export function resetState(): AppState {
  const s = defaultState()
  saveState(s)
  return s
}
