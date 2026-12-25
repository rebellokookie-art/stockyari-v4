import React, { useState } from 'react'
import { StoreProvider, useStore } from './state/store'
import { CURRICULUM } from './data/curriculum'
import { TopBar } from './components/TopBar'
import { Dashboard } from './components/Dashboard'
import { ChapterList } from './components/ChapterList'
import { LectureReader } from './components/LectureReader'
import { Quiz } from './components/Quiz'
import { DoubtSolver } from './components/DoubtSolver'
import { Settings } from './components/Settings'
import { IconDashboard, IconBook, IconBrain, IconSettings } from './components/Icons'

type View = 'dashboard' | 'curriculum' | 'lecture' | 'quiz' | 'doubts' | 'settings'

function Shell() {
  const { state } = useStore()
  const [view, setView] = useState<View>('dashboard')
  const [chapterId, setChapterId] = useState<string>(CURRICULUM[0].id)
  const [lectureId, setLectureId] = useState<string>(CURRICULUM[0].lectures[0].id)

  const openChapter = (id: string) => {
    setChapterId(id)
    const ch = CURRICULUM.find((c) => c.id === id)!
    setLectureId(ch.lectures[0].id)
    setView('curriculum')
  }
  const openLecture = (c: string, l: string) => {
    setChapterId(c)
    setLectureId(l)
    setView('lecture')
  }
  const openQuiz = (c: string) => {
    setChapterId(c)
    setView('quiz')
  }

  const contextChapter =
    view === 'lecture' || view === 'quiz'
      ? CURRICULUM.find((c) => c.id === chapterId)?.title
      : undefined

  const nav = [
    { id: 'dashboard', label: 'Dashboard', icon: <IconDashboard size={18} /> },
    { id: 'curriculum', label: 'Curriculum', icon: <IconBook size={18} /> },
    { id: 'doubts', label: 'Doubt Solver', icon: <IconBrain size={18} /> },
    { id: 'settings', label: 'Settings', icon: <IconSettings size={18} /> },
  ] as const

  return (
    <div className="app">
      <aside className="sidebar">
        <nav>
          {nav.map((n) => (
            <button
              key={n.id}
              className={`nav-item ${view === n.id ? 'active' : ''}`}
              onClick={() => setView(n.id as View)}
            >
              {n.icon}
              <span>{n.label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="sb-exam">{state.settings.examName}</div>
          <div className="sb-date">Target {state.settings.examDate}</div>
        </div>
      </aside>

      <div className="main">
        <TopBar onNav={(v) => setView(v as View)} />
        <div className="content">
          {view === 'dashboard' && <Dashboard onNav={(v) => setView(v as View)} onOpenChapter={openChapter} />}
          {view === 'curriculum' && <ChapterList onOpenLecture={openLecture} onOpenQuiz={openQuiz} />}
          {view === 'lecture' && (
            <LectureReader
              chapterId={chapterId}
              lectureId={lectureId}
              onBack={() => setView('curriculum')}
              onOpenLecture={openLecture}
              onTakeQuiz={openQuiz}
            />
          )}
          {view === 'quiz' && (
            <Quiz key={chapterId} chapterId={chapterId} onBack={() => setView('curriculum')} onReviewLecture={openLecture} />
          )}
          {view === 'doubts' && <DoubtSolver contextChapter={contextChapter} />}
          {view === 'settings' && <Settings />}
        </div>
      </div>
    </div>
  )
}

export default function App() {
  return (
    <StoreProvider>
      <Shell />
    </StoreProvider>
  )
}
