import React from 'react'
import { useStore } from '../state/store'
import { IconFlame, IconClock, IconTarget, IconCheck, IconAward, IconBook, IconBrain } from './Icons'

export function Dashboard({ onNav, onOpenChapter }: { onNav: (v: string) => void; onOpenChapter: (id: string) => void }) {
  const { plan } = useStore()
  const studiedPct = plan.totalBudgetHours ? plan.hoursStudied / plan.totalBudgetHours : 0
  const remainPct = 1 - studiedPct

  return (
    <div className="dashboard">
      <div className="hero">
        <div className="hero-main">
          <div className="hero-kicker">{plan.examName} · study-completion target {plan.examDate}</div>
          <h1>Your 300-hour mission to {plan.examName}</h1>
          <p className="hero-sub">
            You have <strong>{plan.daysRemaining} days</strong> and <strong>{plan.hoursRemaining.toFixed(0)} study hours</strong> left in your {plan.totalBudgetHours}-hour budget.
            Stay at <strong>{plan.dailyTargetHours.toFixed(1)} h/day</strong> and you finish right on time.
          </p>
          <div className="hero-actions">
            <button className="btn-primary" onClick={() => onNav('curriculum')}><IconBook size={16} /> Start studying</button>
            <button className="btn-ghost" onClick={() => onNav('doubts')}><IconBrain size={16} /> Ask the AI tutor</button>
          </div>
        </div>
        <div className="hero-cards">
          <MiniCard icon={<IconClock size={18} />} label="Days remaining" value={`${plan.daysRemaining}`} tone="blue" />
          <MiniCard icon={<IconTarget size={18} />} label="Daily target" value={`${plan.dailyTargetHours.toFixed(1)}h`} tone="violet" />
          <MiniCard icon={<IconFlame size={18} />} label="Study streak" value={`${plan.streak}d`} tone="pink" />
          <MiniCard icon={<IconAward size={18} />} label="Chapters done" value={`${plan.completedChapters}/${plan.totalChapters}`} tone="green" />
        </div>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>Time budget</h2>
          <span>{plan.hoursStudied.toFixed(0)}h used · {plan.hoursRemaining.toFixed(0)}h left</span>
        </div>
        <div className="budget-bar">
          <div className="budget-used" style={{ width: `${Math.min(100, studiedPct * 100)}%` }} />
          <div className="budget-remain" style={{ width: `${Math.min(100, remainPct * 100)}%` }} />
        </div>
        <div className="budget-legend">
          <span><i className="dot used" /> Studied {Math.round(studiedPct * 100)}%</span>
          <span><i className="dot remain" /> Remaining {Math.round(remainPct * 100)}%</span>
        </div>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Your chapter plan</h2>
          <span>{plan.completedLectures}/{plan.totalLectures} lectures · {Math.round(plan.overallPct * 100)}% complete</span>
        </div>
        <div className="chapter-grid">
          {plan.chapters.map((c) => {
            const spent = c.spentHours
            const alloc = c.allocatedHours
            const usedPct = alloc ? Math.min(100, (spent / alloc) * 100) : 0
            return (
              <div
                key={c.chapter.id}
                className="chapter-card"
                style={{ borderColor: c.chapter.accent + '55' }}
                onClick={() => onOpenChapter(c.chapter.id)}
              >
                <div className="cc-top">
                  <span className="cc-index" style={{ background: c.chapter.accent }}>{c.chapter.index}</span>
                  <div className="cc-title">
                    <strong>{c.chapter.title}</strong>
                    <span>{c.chapter.subtitle}</span>
                  </div>
                </div>
                <div className="cc-meta">
                  <span>{c.completedLectures}/{c.totalLectures} lectures</span>
                  <span className={c.quizPassed ? 'good' : 'muted'}>{c.quizPassed ? '✓ Test passed' : 'Test pending'}</span>
                </div>
                <div className="cc-bar">
                  <div style={{ width: `${c.pctComplete * 100}%`, background: c.chapter.accent }} />
                </div>
                <div className="cc-foot">
                  <span>Plan: {alloc.toFixed(0)}h</span>
                  <span>Used: {spent.toFixed(1)}h</span>
                  <span className={usedPct > 100 ? 'warn' : ''}>Left: {c.remainingHours.toFixed(1)}h</span>
                </div>
              </div>
            )
          })}
        </div>
      </section>

      {plan.notifications.length > 0 && (
        <section className="panel">
          <div className="panel-head"><h2>Strategic alerts</h2></div>
          <div className="alert-list">
            {plan.notifications.map((n) => (
              <div key={n.id} className={`alert alert-${n.level}`}>{n.text}</div>
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

function MiniCard({ icon, label, value, tone }: { icon: React.ReactNode; label: string; value: string; tone: string }) {
  return (
    <div className={`mini-card tone-${tone}`}>
      <div className="mc-ic">{icon}</div>
      <div className="mc-text">
        <strong>{value}</strong>
        <span>{label}</span>
      </div>
    </div>
  )
}
