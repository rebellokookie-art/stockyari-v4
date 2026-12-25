import React, { useState } from 'react'
import { useStore } from '../state/store'
import { IconBell, IconFlame, IconClock, IconTarget, IconCheck } from './Icons'

export function TopBar({ onNav }: { onNav: (v: string) => void }) {
  const { plan } = useStore()
  const [open, setOpen] = useState(false)
  const warnCount = plan.notifications.filter((n) => n.level === 'warn').length

  return (
    <header className="topbar">
      <div className="topbar-brand" onClick={() => onNav('dashboard')}>
        <div className="logo">CAIA</div>
        <div className="brand-text">
          <strong>CAIA Studio</strong>
          <span>Level 1 · Exam Prep</span>
        </div>
      </div>

      <div className="topbar-stats">
        <Stat icon={<IconClock size={16} />} label="Days left" value={`${plan.daysRemaining}`} accent={plan.daysRemaining <= 45 ? '#f59e0b' : '#38bdf8'} />
        <Stat icon={<IconTarget size={16} />} label="Daily target" value={`${plan.dailyTargetHours.toFixed(1)}h`} accent="#a78bfa" />
        <Stat icon={<IconFlame size={16} />} label="Streak" value={`${plan.streak}d`} accent="#fb7185" />
        <div className="stat">
          <div className="stat-ring">
            <svg width="40" height="40" viewBox="0 0 40 40">
              <circle cx="20" cy="20" r="16" stroke="rgba(255,255,255,.12)" strokeWidth="4" fill="none" />
              <circle
                cx="20" cy="20" r="16" stroke="#34d399" strokeWidth="4" fill="none"
                strokeDasharray={`${(plan.overallPct * 100.53).toFixed(1)} 100.53`}
                transform="rotate(-90 20 20)" strokeLinecap="round"
              />
              <text x="20" y="24" textAnchor="middle" fontSize="11" fill="#e5e7eb" fontWeight="700">
                {Math.round(plan.overallPct * 100)}%
              </text>
            </svg>
          </div>
          <div className="stat-meta"><span>Progress</span></div>
        </div>
      </div>

      <button className="bell" onClick={() => setOpen((o) => !o)} title="Notifications & plan">
        <IconBell size={20} />
        {warnCount > 0 && <span className="bell-dot">{warnCount}</span>}
      </button>

      {open && (
        <div className="notif-panel" onClick={(e) => e.stopPropagation()}>
          <div className="notif-head">
            <strong>Strategic Alerts</strong>
            <span>{plan.onTrack ? 'On track ✓' : 'Needs attention'}</span>
          </div>
          <div className="notif-list">
            {plan.notifications.map((n) => (
              <div key={n.id} className={`notif notif-${n.level}`}>
                <IconCheck size={14} className="notif-ic" />
                <span>{n.text}</span>
              </div>
            ))}
          </div>
          <button className="notif-cta" onClick={() => { setOpen(false); onNav('dashboard') }}>
            Open strategic planner
          </button>
        </div>
      )}
      {open && <div className="backdrop" onClick={() => setOpen(false)} />}
    </header>
  )
}

function Stat({ icon, label, value, accent }: { icon: React.ReactNode; label: string; value: string; accent: string }) {
  return (
    <div className="stat">
      <div className="stat-ic" style={{ color: accent }}>{icon}</div>
      <div className="stat-meta">
        <strong style={{ color: accent }}>{value}</strong>
        <span>{label}</span>
      </div>
    </div>
  )
}
