import { useState } from 'react'

const PROMPTS = [
  { label: 'Explain simply', icon: 'light', prompt: 'Explain this card simply, like I am completely new to the topic.' },
  { label: 'Real-world example', icon: 'globe', prompt: 'Give me a relatable real-world example that makes this card click.' },
  { label: 'Memory trick', icon: 'memory', prompt: 'Give me a quick memory trick or mnemonic to remember this card.' },
  { label: 'Quick quiz me', icon: 'quiz', prompt: 'Quiz me with one short question to check whether I understood this card.' },
]

function Icon({ children, className = '' }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.75" fill="none" aria-hidden="true" className={`shrink-0 ${className}`}>
      {children}
    </svg>
  )
}

function PromptIcon({ name }) {
  if (name === 'globe') return <Icon><circle cx="12" cy="12" r="9" /><line x1="3" y1="12" x2="21" y2="12" /><path d="M12 3a13.5 13.5 0 0 1 0 18" /><path d="M12 3a13.5 13.5 0 0 0 0 18" /></Icon>
  if (name === 'memory') return <Icon><path d="M7 3h10v18l-5-4-5 4z" /></Icon>
  if (name === 'quiz') return <Icon><polygon points="13 2 4 14 11 14 10 22 20 10 13 10 13 2" /></Icon>
  return <Icon><path d="M9 18h6" /><path d="M10 22h4" /><path d="M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.4 1 2.3h6c0-.9.4-1.8 1-2.3A7 7 0 0 0 12 2z" /></Icon>
}

function stripBulletPrefix(text) {
  if (typeof text !== 'string') return ''
  return text
    .trim()
    .replace(/^[*\u2022-]+\s*/, '')
    .replace(/^#+\s*/, '')
    .replace(/\*\*/g, '')
    .trim()
}

function normalizeReply(reply) {
  if (reply && typeof reply === 'object') {
    return {
      headline: stripBulletPrefix(reply.headline),
      points: (Array.isArray(reply.points) ? reply.points : [])
        .map(stripBulletPrefix)
        .filter(Boolean),
      tip: stripBulletPrefix(reply.tip),
    }
  }
  const lines = String(reply ?? '')
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
  const isBullet = (l) => l.startsWith('- ') || l.startsWith('* ') || l.startsWith('\u2022 ')
  const isTip = (l) => /^tip\b/i.test(l)
  const headline =
    lines.length > 1 && !isBullet(lines[0]) && !isTip(lines[0]) ? stripBulletPrefix(lines[0]) : ''
  const body = headline ? lines.slice(1) : lines
  const tipLine = body.find(isTip)
  return {
    headline,
    points: body
      .filter((l) => !isTip(l))
      .map((l) => (isBullet(l) ? stripBulletPrefix(l) : stripBulletPrefix(l)))
      .filter(Boolean),
    tip: tipLine ? stripBulletPrefix(tipLine.replace(/^tip\b/i, '')) : '',
  }
}

function ReplyBlocks({ reply }) {
  const { headline, points, tip } = normalizeReply(reply)
  return (
    <div>
      {headline && (
        <p className="mb-2.5 font-semibold text-[14px] text-[#37352F]">{headline}</p>
      )}
      {points.length > 0 && (
        <ul className="list-disc space-y-1.5 pl-4 text-[13.5px] leading-relaxed text-[#37352F] marker:text-[#9B9A97]">
          {points.map((point, i) => (
            <li key={i}>{point}</li>
          ))}
        </ul>
      )}
      {tip && (
        <p className="mt-3 border-t border-[rgba(55,53,47,0.09)] pt-2.5 text-[13px] font-medium text-[#5F5E5B]">
          {tip}
        </p>
      )}
    </div>
  )
}

export default function FollowUpTutor({ open, onToggle, entries, busy, onSend }) {
  const [input, setInput] = useState('')
  const submit = (prompt) => {
    onSend(prompt)
    setInput('')
  }
  return (
    <div className="mt-4 rounded-[8px] border border-[rgba(55,53,47,0.16)] bg-[#F7F6F3]">
      <button type="button" aria-expanded={open} onClick={onToggle} className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left">
        <span className="flex items-center gap-2 text-sm font-medium text-[#37352F]">
          <span className="shrink-0 text-[#615D59]"><Icon><circle cx="12" cy="12" r="9" /><line x1="12" y1="11" x2="12" y2="16" /><line x1="12" y1="8" x2="12.01" y2="8" /></Icon></span>
          Need a deeper explanation?
        </span>
        <span className="flex shrink-0 items-center gap-1 whitespace-nowrap text-xs text-[#787774]">
          <span className="hidden sm:inline">{open ? 'Hide' : 'AI Follow-Up'}</span>
          <span aria-hidden="true" className={`transition-transform ${open ? 'rotate-180' : ''}`}>
            <Icon><polyline points="6 9 12 15 18 9" /></Icon>
          </span>
        </span>
      </button>
      {open && (
        <div className="space-y-3 border-t border-[rgba(55,53,47,0.09)] px-4 pb-4 pt-3">
          <div className="no-scrollbar flex gap-2 overflow-x-auto pb-1">
            {PROMPTS.map((item) => (
              <button key={item.label} type="button" onClick={() => submit(item.prompt)} disabled={busy} className="flex shrink-0 items-center gap-1.5 rounded-[6px] border border-[rgba(55,53,47,0.16)] bg-white px-3 py-1.5 text-xs font-medium text-[#37352F] transition-colors hover:bg-[rgba(55,53,47,0.06)] disabled:cursor-not-allowed disabled:opacity-50">
                <PromptIcon name={item.icon} />
                {item.label}
              </button>
            ))}
          </div>
          <form onSubmit={(e) => { e.preventDefault(); submit(input) }} className="flex items-center gap-2">
            <input type="text" value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask anything about this card..." aria-label="Ask a follow-up question about this card" disabled={busy} className="min-w-0 flex-1 bg-transparent py-2 text-sm text-[#37352F] placeholder:text-[#A39E98] focus:outline-none disabled:opacity-60" />
            <button type="submit" disabled={!input.trim() || busy} aria-label="Send follow-up question" className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[6px] bg-[#2383E2] text-white transition-colors hover:bg-[#0077D4] disabled:cursor-not-allowed disabled:opacity-50">
              {busy ? <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/40 border-t-white" /> : <Icon><line x1="12" y1="19" x2="12" y2="5" /><polyline points="5 12 12 5 19 12" /></Icon>}
            </button>
          </form>
          {entries.length === 0 ? (
            <p className="px-1 text-xs text-[#787774]">Tap a prompt or ask your own question about this card.</p>
          ) : (
            <div className="space-y-3">
              {entries.map((entry) => (
                <div key={entry.id} className="space-y-1.5">
                  <p className="break-words text-xs text-[#787774]"><span className="font-medium text-[#37352F]">You:</span> {entry.prompt}</p>
                  {entry.reply ? (
                    <div className="whitespace-pre-wrap break-words rounded-[8px] border border-[rgba(55,53,47,0.09)] bg-white p-4 text-sm leading-relaxed text-[#37352F]">
                      <ReplyBlocks reply={entry.reply} />
                    </div>
                  ) : entry.error ? (
                    <p className="rounded-[8px] border border-[rgba(55,53,47,0.16)] bg-[#F7F6F3] p-3 text-sm text-[#37352F]">{entry.error}</p>
                  ) : (
                    <div className="animate-pulse space-y-2 rounded-[8px] border border-[rgba(55,53,47,0.09)] bg-white p-4">
                      <div className="h-3 w-3/4 rounded-[4px] bg-[rgba(55,53,47,0.08)]" />
                      <div className="h-3 w-full rounded-[4px] bg-[rgba(55,53,47,0.06)]" />
                      <div className="h-3 w-2/3 rounded-[4px] bg-[rgba(55,53,47,0.06)]" />
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
