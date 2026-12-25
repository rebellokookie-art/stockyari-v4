import React from 'react'

// Renders plain text with **bold** emphasis and bullet lines.
export function Rich({ text, className }: { text: string; className?: string }) {
  const lines = text.split('\n')
  return (
    <div className={className}>
      {lines.map((line, i) => {
        const trimmed = line.trim()
        if (trimmed.startsWith('• ') || trimmed.startsWith('- ')) {
          return (
            <div key={i} className="bullet">
              <span className="bullet-dot">•</span>
              <span>{renderInline(trimmed.slice(2))}</span>
            </div>
          )
        }
        if (trimmed === '') return <div key={i} className="spacer" />
        return <p key={i}>{renderInline(trimmed)}</p>
      })}
    </div>
  )
}

function renderInline(s: string): React.ReactNode[] {
  const parts = s.split(/(\*\*[^*]+\*\*)/g)
  return parts.map((p, i) => {
    if (p.startsWith('**') && p.endsWith('**')) {
      return <strong key={i}>{p.slice(2, -2)}</strong>
    }
    return <React.Fragment key={i}>{p}</React.Fragment>
  })
}
