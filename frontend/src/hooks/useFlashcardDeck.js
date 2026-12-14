import { useEffect, useRef, useState } from 'react'
import { askCardFollowUp, deleteConversationById, fetchConversationById, fetchConversations, generateFlashcardDeck } from '../lib/api.js'
import { INVALID_YOUTUBE_URL_MESSAGE, isValidYouTubeUrl } from '../lib/validation.js'
const historyKey = (userId) => `yt_flashcard_nav_${userId}`
export function useFlashcardDeck({ user, onSessionExpired }) {
  const [historyList, setHistoryList] = useState([])
  const [activeId, setActiveId] = useState(null)
  const [deck, setDeck] = useState(null)
  const [currentIndex, setCurrentIndex] = useState(0)
  const [isFlipped, setIsFlipped] = useState(false)
  const [loadingDeck, setLoadingDeck] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState('')
  const [transcriptError, setTranscriptError] = useState(null)
  const [followUpCache, setFollowUpCache] = useState({})
  const [followUpLoading, setFollowUpLoading] = useState({})
  const deckCache = useRef({})
  const requestRef = useRef(0)
  const cards = deck?.flashcards ?? []
  const currentCard = cards[currentIndex]
  const followUpKey = activeId ? `${activeId}_${currentIndex}` : null
  const followUps = followUpKey ? (followUpCache[followUpKey] ?? []) : []
  const followUpBusy = followUpKey ? Boolean(followUpLoading[followUpKey]) : false
  const apiOpts = { onAuthExpired: handleAuthExpired }
  function resetAll() {
    deckCache.current = {}
    requestRef.current += 1
    setHistoryList([]); setActiveId(null); setDeck(null); setCurrentIndex(0); setIsFlipped(false)
    setLoadingDeck(false); setGenerating(false); setError(''); setTranscriptError(null); setFollowUpCache({}); setFollowUpLoading({})
  }
  function handleAuthExpired() { resetAll(); onSessionExpired?.() }
  function persistHistory(userId, items) {
    try {
      const meta = items.map(({ id, title, card_range }) => ({ id, title, card_range }))
      localStorage.setItem(historyKey(userId), JSON.stringify(meta))
    } catch { /* localStorage optional */ }
  }
  useEffect(() => {
    if (!user) return
    let cancelled = false
    ;(async () => {
      try {
        const parsed = JSON.parse(localStorage.getItem(historyKey(user.id)) || 'null')
        if (Array.isArray(parsed) && !cancelled) setHistoryList(parsed)
      } catch { /* ignore malformed local metadata */ }
      if (cancelled) return
      try {
        const data = await fetchConversations(apiOpts)
        if (!cancelled && Array.isArray(data)) {
          const items = data.map(({ id, title, card_range }) => ({ id, title, card_range }))
          setHistoryList(items); persistHistory(user.id, items)
        }
      } catch { /* keep instant local history on transient network/token failure */ }
    })()
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user])
  const flipCard = () => setIsFlipped((v) => !v)
  const prevCard = () => { setCurrentIndex((v) => Math.max(0, v - 1)); setIsFlipped(false) }
  const nextCard = () => { setCurrentIndex((v) => Math.min(Math.max(cards.length - 1, 0), v + 1)); setIsFlipped(false) }
  useEffect(() => {
    function onKeyDown(event) {
      const t = event.target
      if (t?.tagName === 'INPUT' || t?.tagName === 'TEXTAREA' || t?.isContentEditable) return
      if (!deck) return
      if (event.code === 'Space') { event.preventDefault(); flipCard() }
      else if (event.key === 'ArrowLeft') prevCard()
      else if (event.key === 'ArrowRight') nextCard()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deck, cards.length])
  async function selectConversation(id) {
    const request = ++requestRef.current
    setActiveId(id); setCurrentIndex(0); setIsFlipped(false); setError('')
    if (deckCache.current[id]) { setDeck(deckCache.current[id]); return }
    setDeck(null); setLoadingDeck(true)
    try {
      const data = await fetchConversationById(id, apiOpts)
      if (requestRef.current !== request) return
      deckCache.current[id] = data; setDeck(data)
    } catch (err) {
      if (requestRef.current === request) setError(err.message || 'Could not load this conversation.')
    } finally { if (requestRef.current === request) setLoadingDeck(false) }
  }
  function startNewConversation() {
    requestRef.current += 1
    setActiveId(null); setDeck(null); setCurrentIndex(0); setIsFlipped(false); setError(''); setTranscriptError(null); setLoadingDeck(false)
  }
  async function removeConversation(id) {
    try { await deleteConversationById(id, apiOpts) }
    catch (err) { setError(err.message || 'Could not delete this conversation.'); return }
    delete deckCache.current[id]
    setFollowUpCache((p) => Object.fromEntries(Object.entries(p).filter(([k]) => !k.startsWith(`${id}_`))))
    setHistoryList((prev) => {
      const next = prev.filter((item) => item.id !== id)
      if (user) persistHistory(user.id, next)
      return next
    })
    if (activeId === id) startNewConversation()
  }
  async function createDeck(url, cardRange, pastedTranscript = null) {
    const youtubeUrl = url.trim()
    if (!youtubeUrl || generating) return
    if (!isValidYouTubeUrl(youtubeUrl)) { setError(INVALID_YOUTUBE_URL_MESSAGE); return }
    setGenerating(true); setError('')
    try {
      const data = await generateFlashcardDeck(youtubeUrl, cardRange, apiOpts, pastedTranscript)
      setTranscriptError(null)
      deckCache.current[data.id] = data
      setActiveId(data.id); setDeck(data); setCurrentIndex(0); setIsFlipped(false)
      if (user) setHistoryList((prev) => {
        const item = { id: data.id, title: data.title, card_range: data.card_range }
        const next = [item, ...prev.filter((e) => e.id !== item.id)]
        persistHistory(user.id, next)
        return next
      })
    } catch (err) {
      const message = err.message || 'Something went wrong. Please try again.'
      const code = err.code || null
      if (
        code === 'TRANSCRIPT_BLOCKED' ||
        code === 'TRANSCRIPT_UNAVAILABLE' ||
        code === 'TRANSCRIPT_TOO_SHORT'
      ) {
        // Shown inside the paste panel in BottomComposer, not the generic banner.
        setTranscriptError({ code, message }); setError('')
      } else {
        setTranscriptError(null); setError(message)
      }
    }
    finally { setGenerating(false) }
  }
  async function sendFollowUp(userPrompt) {
    const prompt = userPrompt.trim()
    if (!prompt || !currentCard || !activeId || !followUpKey || followUpLoading[followUpKey]) return
    const key = followUpKey
    const entryId = typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`
    const patch = (fields) => setFollowUpCache((p) => ({ ...p, [key]: (p[key] ?? []).map((e) => (e.id === entryId ? { ...e, ...fields } : e)) }))
    setFollowUpLoading((p) => ({ ...p, [key]: true }))
    setFollowUpCache((p) => ({ ...p, [key]: [...(p[key] ?? []), { id: entryId, prompt, reply: '' }] }))
    try {
      const reply = await askCardFollowUp({ question: currentCard.question, answer: currentCard.answer, topic_tag: currentCard.topic_tag || '', video_summary: deck?.video_summary || '', user_prompt: prompt }, apiOpts)
      patch({ reply })
    } catch (err) { patch({ error: err.message || 'The tutor could not answer. Try again.' }) }
    finally { setFollowUpLoading((p) => ({ ...p, [key]: false })) }
  }
  return {
    historyList, activeId, deck, cards, currentCard, currentIndex, isFlipped, loadingDeck,
    generating, error, transcriptError, followUps, followUpBusy, followUpKey, selectConversation,
    startNewConversation, removeConversation, createDeck, nextCard, prevCard, flipCard,
    sendFollowUp, resetAll, setError,
  }
}
