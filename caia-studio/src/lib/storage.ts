import type { AppState, Settings } from '../types'
import { DEFAULT_EXAM_DATE } from '../data/curriculum'

const STORAGE_KEY = 'caia-studio-state-v1'
export const STATE_VERSION = 1
// CAIA has no April Level I window. This was the incorrect first-release
// default, so existing browser saves using it are migrated automatically.
const LEGACY_INCORRECT_EXAM_DATE = '2027-04-15'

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
    // Merge settings defaults in case the schema changed, then migrate the
    // one incorrect April 2027 default to the official March 2027 window.
    const settings = { ...defaultSettings, ...parsed.settings }
    if (settings.examDate === LEGACY_INCORRECT_EXAM_DATE) {
      settings.examDate = DEFAULT_EXAM_DATE
    }
    return { ...defaultState(), ...parsed, settings }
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
