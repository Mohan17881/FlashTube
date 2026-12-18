import { useState } from 'react'
import {
  INVALID_YOUTUBE_URL_MESSAGE,
  isValidYouTubeUrl,
} from '../lib/validation.js'

const CARD_RANGES = ['1-5', '1-10']
const CARD_RANGE_LABELS = { '1-5': '1-5 cards', '1-10': '1-10 cards' }


function Icon({ children }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.75" fill="none" aria-hidden="true" className="shrink-0">
      {children}
    </svg>
  )
}

// URL-only composer: the backend fetches the transcript automatically via
// Monid, so there is no manual paste step. The generate API returns one
// final JSON response (no streaming stage events), so the loading copy is
// deliberately general rather than claiming stages that have not happened.
// Transcript failures surface through the generic error banner in App.
export default function BottomComposer({ active, generating, onCreate, onNew }) {
  const [url, setUrl] = useState('')
  const [cardRange, setCardRange] = useState('1-10')
  const [showUrlError, setShowUrlError] = useState(false)

  // Adjust state during render when props change (React-recommended
  // alternative to effects for prop-driven state): returning from an
  // active conversation to a new one ("New Conversation") resets this
  // composer's own input state — the actual source of the URL value —
  // so the previous conversation's URL/range/error never carry over.
  // Switching between decks (active stays true) leaves state untouched,
  // and a failed generation (active stays false) keeps the URL for retry.
  const [prevActive, setPrevActive] = useState(active)
  if (active !== prevActive) {
    setPrevActive(active)
    if (!active) {
      setUrl('')
      setCardRange('1-10')
      setShowUrlError(false)
    }
  }

  if (active) {
    return (
      <div className="bottom-composer-safe-area pb-5 pt-2 px-3 sm:px-6">
        <div className="flex flex-col gap-3 rounded-[8px] border border-[rgba(55,53,47,0.16)] bg-[#F7F6F3] p-4 pb-4 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-sm text-[#37352F]">One deck per conversation</p>
          <button
            type="button"
            onClick={onNew}
            className="flex items-center justify-center gap-2 rounded-[6px] bg-[#2383E2] px-4 py-2.5 text-[14px] font-medium text-white transition-colors hover:bg-[#0077D4] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2383E2]"
          >
            <Icon><line x1="12" y1="5" x2="12" y2="19" /><line x1="5" y1="12" x2="19" y2="12" /></Icon>
            New conversation
          </button>
        </div>
      </div>
    )
  }

  return (
    <div className="bottom-composer-safe-area pb-5 pt-2 px-3 sm:px-6">
      <div className="mb-3 flex flex-wrap justify-center">
        <div className="inline-flex rounded-[6px] border border-[rgba(55,53,47,0.16)] bg-[#F7F6F3] p-0.5">
          {CARD_RANGES.map((range) => (
            <button
              key={range}
              type="button"
              onClick={() => setCardRange(range)}
              className={`rounded-[4px] px-3 py-1.5 text-xs font-medium transition-colors ${cardRange === range ? 'bg-white text-[#37352F] shadow-[0_1px_2px_rgba(0,0,0,0.08)]' : 'text-[#615D59] hover:text-[#37352F]'}`}
            >
              {CARD_RANGE_LABELS[range]}
            </button>
          ))}
        </div>
      </div>
      {showUrlError && (
        <p className="mb-3 rounded-[8px] border border-[rgba(55,53,47,0.16)] bg-[#F7F6F3] px-4 py-3 text-sm text-[#37352F]">
          {INVALID_YOUTUBE_URL_MESSAGE}
        </p>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault()
          if (generating) return
          if (!isValidYouTubeUrl(url)) {
            setShowUrlError(true)
            return
          }
          setShowUrlError(false)
          onCreate(url.trim(), cardRange)
        }}
        className="flex h-12 items-center gap-2 rounded-[6px] border border-[rgba(55,53,47,0.16)] bg-white px-3 transition-colors focus-within:border-[#2383E2] focus-within:outline-2 focus-within:outline-[#2383E2]/30"
      >
        <input
          type="text"
          value={url}
          onChange={(e) => { setUrl(e.target.value); setShowUrlError(false) }}
          placeholder="Paste a YouTube video link..."
          aria-label="YouTube video link"
          disabled={generating}
          className="min-w-0 flex-1 bg-transparent text-sm text-[#37352F] placeholder:text-[#A39E98] focus:outline-none disabled:cursor-not-allowed disabled:opacity-60 sm:text-base"
        />
        <button
          type="submit"
          disabled={!url.trim() || generating}
          aria-label="Generate flashcards"
          className="flex w-9 h-9 shrink-0 min-w-[36px] min-h-[36px] items-center justify-center rounded-[6px] bg-[#2383E2] text-white transition-colors hover:bg-[#0077D4] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2383E2] disabled:cursor-not-allowed disabled:opacity-50"
        >
          {generating ? (
            <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/40 border-t-white" />
          ) : (
            <Icon><line x1="12" y1="19" x2="12" y2="5" /><polyline points="5 12 12 5 19 12" /></Icon>
          )}
        </button>
      </form>
      {generating && (
        <p role="status" className="mt-3 text-center text-sm text-[#615D59]">
          Generating your learning materials...
        </p>
      )}
    </div>
  )
}
