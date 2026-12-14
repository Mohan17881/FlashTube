import { useEffect, useState } from 'react'
import AuthGate from './components/AuthGate'
import BottomComposer from './components/BottomComposer'
import Flashcard from './components/Flashcard'
import FollowUpTutor from './components/FollowUpTutor'
import Sidebar from './components/Sidebar'
import FlashTubeLogo from './components/FlashTubeLogo'
import { useFlashcardDeck } from './hooks/useFlashcardDeck'
import { authClient, clearBearerToken, getJwtToken, getStoredBearerToken, signInWithGoogle, signOut } from './lib/auth.js'
import { isValidYouTubeUrl } from './lib/validation.js'
const SECONDARY = 'border border-[rgba(55,53,47,0.16)] bg-white rounded-[6px] text-[14px] font-medium text-[#37352F] hover:bg-[rgba(55,53,47,0.06)] transition-colors disabled:cursor-not-allowed disabled:opacity-50'
const PRIMARY = 'bg-[#2383E2] text-white rounded-[6px] text-[14px] font-medium hover:bg-[#0077D4] transition-colors disabled:cursor-not-allowed disabled:opacity-50'
function Icon({ children }) { return <svg width="16" height="16" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.75" fill="none" aria-hidden="true" className="shrink-0">{children}</svg> }
export default function App() {
  const [user, setUser] = useState(null)
  const [authLoading, setAuthLoading] = useState(true)
  const [authError, setAuthError] = useState('')
  const [signingIn, setSigningIn] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [followUpOpen, setFollowUpOpen] = useState(false)
  const [signInModalOpen, setSignInModalOpen] = useState(false)
  const deck = useFlashcardDeck({ user, onSessionExpired: handleSessionExpired })
  function handleSessionExpired() {
    setUser(null); setMobileOpen(false); setFollowUpOpen(false)
    setAuthError('Your session expired. Please sign in again.'); setAuthLoading(false)
  }
  useEffect(() => {
    let active = true
    async function restoreSession() {
      try {
        const hadStoredToken = Boolean(getStoredBearerToken())
        const result = await authClient.getSession()
        const sessionUser = result?.data?.user ?? null
        if (!sessionUser) {
          if (hadStoredToken && result?.error?.status === 401) {
            clearBearerToken()
            if (active) setAuthError('Your session expired. Please sign in again.')
          } else if (hadStoredToken) clearBearerToken()
          return
        }
        try { await getJwtToken() } catch {
          clearBearerToken()
          if (active) setAuthError('Your session expired. Please sign in again.')
          return
        }
        if (active) setUser(sessionUser)
      } catch {
        if (active) setAuthError('Could not check your session. Please sign in again.')
      } finally { if (active) setAuthLoading(false) }
    }
    void restoreSession()
    return () => { active = false }
  }, [])
  async function handleGoogleSignIn() {
    setAuthError(''); setSigningIn(true)
    try { await signInWithGoogle() }
    catch (err) { setAuthError(err?.message || 'Google sign-in failed. Please try again.'); setSigningIn(false) }
  }
  async function handleSignOut() {
    try { await signOut() } catch { /* clear local state regardless */ }
    deck.resetAll(); setUser(null); setAuthError(''); setMobileOpen(false); setFollowUpOpen(false)
  }
  const handleOpen = (id) => { deck.selectConversation(id); setMobileOpen(false) }
  const handleNew = () => { deck.startNewConversation(); setMobileOpen(false); setFollowUpOpen(false) }
  const handleCreateFromComposer = (url, cardRange, pastedTranscript = null) => {
    if (user) { deck.createDeck(url, cardRange, pastedTranscript); return }
    sessionStorage.setItem('pending_flashcard_job', JSON.stringify({ youtube_url: url.trim(), card_range: cardRange, pasted_transcript: pastedTranscript || undefined }))
    setSignInModalOpen(true)
  }
  const closeSignInModal = () => { sessionStorage.removeItem('pending_flashcard_job'); setSignInModalOpen(false) }
  useEffect(() => {
    if (!user) return
    const raw = sessionStorage.getItem('pending_flashcard_job')
    if (!raw) return
    sessionStorage.removeItem('pending_flashcard_job')
    try {
      const pending = JSON.parse(raw)
      if (isValidYouTubeUrl(pending.youtube_url)) void deck.createDeck(pending.youtube_url, pending.card_range || '1-10', pending.pasted_transcript || null)
    } catch { /* ignore malformed pending job */ }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user])
  if (authLoading) return <div className="flex h-dvh w-full items-center justify-center bg-white text-[#37352F]"><span className="h-5 w-5 animate-spin rounded-full border-2 border-[rgba(35,131,226,0.3)] border-t-[#2383E2]" /></div>
  const activeDeck = deck.deck
  const { cards, currentCard, currentIndex } = deck
  const pct = Math.round(((currentIndex + 1) / Math.max(cards.length, 1)) * 100)
  return (
    <div className="flex h-dvh w-full overflow-hidden bg-white text-[#37352F]">
      <Sidebar history={deck.historyList} activeId={deck.activeId} onOpen={handleOpen} onNew={handleNew} onDelete={deck.removeConversation} user={user} onSignOut={handleSignOut} onSignIn={handleGoogleSignIn} mobileOpen={mobileOpen} onCloseMobile={() => setMobileOpen(false)} />
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-2 border-b border-[rgba(55,53,47,0.09)] bg-white/95 px-3 backdrop-blur sm:hidden">
          <button type="button" aria-label="Open history" onClick={() => setMobileOpen(true)} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[6px] border border-[rgba(55,53,47,0.16)] bg-white text-[#37352F] transition-colors hover:bg-[rgba(55,53,47,0.06)]"><Icon><line x1="3" y1="6" x2="21" y2="6" /><line x1="3" y1="12" x2="21" y2="12" /><line x1="3" y1="18" x2="21" y2="18" /></Icon></button>
          <span className="flex min-w-0 items-center gap-2"><FlashTubeLogo className="h-7 w-7 shrink-0" /><span className="truncate text-base font-semibold tracking-tight text-[#37352F]">FlashTube</span></span>
          <button type="button" aria-label="New conversation" onClick={handleNew} className={`flex h-9 w-9 shrink-0 items-center justify-center ${PRIMARY}`}><Icon><line x1="12" y1="5" x2="12" y2="19" /><line x1="5" y1="12" x2="19" y2="12" /></Icon></button>
        </header>
        <header className="hidden border-b border-[rgba(55,53,47,0.09)] sm:block">
          <div className="mx-auto flex h-16 w-full max-w-2xl items-center justify-between px-8 py-6">
            <div className="flex min-w-0 items-center gap-2">
              <FlashTubeLogo className="h-7 w-7 shrink-0" />
              <span className="text-base font-semibold tracking-tight text-[#37352F]">FlashTube</span>
              <span className="truncate text-sm text-[#787774]">{activeDeck ? `${cards.length} cards` : 'AI study companion'}</span>
            </div>
          </div>
        </header>
        <div className="mx-auto flex min-h-0 w-full max-w-2xl flex-1 flex-col px-4 py-6 sm:px-8">
          <main className="main-safe-center flex min-h-0 flex-1 flex-col justify-center overflow-y-auto py-6 sm:py-12">
            {deck.loadingDeck ? (
              <div className="w-full"><div className="h-72 animate-pulse rounded-[10px] border border-[rgba(55,53,47,0.09)] bg-[#F1F1EF] sm:h-80" /><p className="mt-4 text-center text-sm text-[#615D59] sm:text-base">Loading saved deck...</p></div>
            ) : deck.activeId === null ? (
              <div className="mx-auto w-full max-w-xl text-center">
                <span className="inline-flex items-center gap-1.5 rounded-full border border-[rgba(55,53,47,0.16)] bg-white px-3 py-1 text-[11px] font-semibold uppercase tracking-[0.08em] text-[#615D59]">AI study companion</span>
                <h1 className="mt-4 text-2xl font-semibold leading-tight tracking-[-0.02em] text-[#37352F] sm:text-4xl">Turn any YouTube video into flashcards</h1>
                <p className="mx-auto mt-4 max-w-md text-sm text-[#615D59] sm:text-base">Paste a link below to get a summary and a deck of questions to study.</p>
              </div>
            ) : activeDeck ? (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-2 self-start">
                  <a href={`https://www.youtube.com/watch?v=${activeDeck.video_id}`} target="_blank" rel="noreferrer" className="rounded-[4px] bg-[#D3E5EF] px-2 py-0.5 text-xs font-medium text-[#183347] hover:underline">Video ID: {activeDeck.video_id}</a>
                  <span className="rounded-[4px] bg-[rgba(55,53,47,0.06)] px-2 py-0.5 text-xs font-medium text-[#37352F]">{activeDeck.card_range === '1-5' ? '1-5 cards' : '1-10 cards'}</span>
                </div>
                <div className="flex gap-3 rounded-[8px] border border-[rgba(55,53,47,0.16)] bg-[#F7F6F3] p-4">
                  <span className="mt-0.5 shrink-0 text-[#615D59]"><Icon><path d="M6 2h9l5 5v15H6z" /><polyline points="14 2 14 8 20 8" /><line x1="9" y1="13" x2="17" y2="13" /><line x1="9" y1="17" x2="17" y2="17" /></Icon></span>
                  <p className="text-sm leading-relaxed text-[#37352F]">{activeDeck.video_summary}</p>
                </div>
                {currentCard && <div className="mt-5 sm:mt-6"><Flashcard card={currentCard} flipped={deck.isFlipped} onFlip={deck.flipCard} /></div>}
                <div className="mt-5 sm:mt-6">
                  <div className="h-1 w-full overflow-hidden rounded-full bg-[rgba(55,53,47,0.08)]"><div className="h-full rounded-full bg-[#2383E2] transition-[width] duration-300" style={{ width: `${pct}%` }} /></div>
                  <div className="mt-2 flex items-center justify-between text-xs text-[#787774]"><span>Study progress</span><span>{pct}% complete</span></div>
                </div>
                <div className="mt-3 flex items-center justify-between gap-2 sm:justify-center sm:gap-4">
                  <button type="button" onClick={deck.prevCard} disabled={currentIndex === 0} className={`flex h-10 items-center gap-2 px-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2383E2] sm:px-5 ${SECONDARY}`}><Icon><line x1="19" y1="12" x2="5" y2="12" /><polyline points="12 19 5 12 12 5" /></Icon>Prev</button>
                  <span className="text-xs tabular-nums text-[#787774]">{currentIndex + 1} / {cards.length}</span>
                  <button type="button" onClick={deck.nextCard} disabled={currentIndex === cards.length - 1} className={`flex h-10 items-center gap-2 px-4 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2383E2] sm:px-5 ${SECONDARY}`}>Next<Icon><line x1="5" y1="12" x2="19" y2="12" /><polyline points="12 5 19 12 12 19" /></Icon></button>
                </div>
                {currentCard && <FollowUpTutor key={deck.followUpKey ?? 'none'} open={followUpOpen} onToggle={() => setFollowUpOpen((v) => !v)} entries={deck.followUps} busy={deck.followUpBusy} onSend={deck.sendFollowUp} />}
              </>
            ) : (
              <p className="text-center text-sm text-[#615D59] sm:text-base">Select a conversation from history to open its deck.</p>
            )}
          </main>
          <div className="w-full">
            <BottomComposer active={deck.activeId !== null} generating={deck.generating} transcriptError={deck.transcriptError} onCreate={handleCreateFromComposer} onNew={handleNew} />
            {deck.error && <p className="mt-3 rounded-[8px] border border-[#E5A19E] bg-[#FFE2DD] px-4 py-3 text-center text-sm text-[#5D1715]">{deck.error}</p>}
          </div>
        </div>
      </div>
      <AuthGate open={signInModalOpen} onClose={closeSignInModal} onSignIn={handleGoogleSignIn} signingIn={signingIn} authError={authError} />
    </div>
  )
}
