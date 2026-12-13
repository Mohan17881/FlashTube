function difficultyClasses(difficulty) {
  if (difficulty === 'easy') {
    return 'bg-[#DBEDDB] text-[#1C3829]'
  }
  if (difficulty === 'hard') {
    return 'bg-[#FFE2DD] text-[#5D1715]'
  }
  return 'bg-[#FDECC8] text-[#402C1B]'
}

function DifficultyBadge({ difficulty }) {
  const label = difficulty
    ? difficulty.charAt(0).toUpperCase() + difficulty.slice(1)
    : 'Medium'

  return (
    <span
      className={`rounded-[4px] px-2 py-0.5 text-xs font-medium ${difficultyClasses(
        difficulty,
      )}`}
    >
      {label}
    </span>
  )
}

function TopicBadge({ topic }) {
  return (
    <span className="rounded-[4px] bg-[#D3E5EF] px-2 py-0.5 text-xs font-medium text-[#183347]">
      {topic || 'General'}
    </span>
  )
}

function Flashcard({ card, flipped, onFlip }) {
  const cardClasses =
    'rounded-[10px] border border-[rgba(55,53,47,0.16)] bg-white p-4 shadow-[0_1px_3px_rgba(0,0,0,0.08)] transition-shadow hover:shadow-[0_4px_12px_rgba(0,0,0,0.08)] sm:p-6'

  return (
    <div className="perspective h-72 w-full sm:h-80">
      <div
        role="button"
        tabIndex={0}
        aria-label={flipped ? 'Show question' : 'Show answer'}
        onClick={onFlip}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            onFlip()
          }
        }}
        className={`preserve-3d relative h-full w-full cursor-pointer select-none transition-transform duration-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#2383E2] ${
          flipped ? 'rotate-y-180' : ''
        }`}
      >
        <div
          className={`backface-hidden absolute inset-0 flex flex-col justify-between ${cardClasses}`}
        >
          <div className="flex flex-wrap items-center gap-2">
            <TopicBadge topic={card.topic_tag} />
            <DifficultyBadge difficulty={card.difficulty} />
          </div>
          <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto px-1 py-3 sm:px-2 sm:py-4">
            <p className="break-words text-center text-base font-medium leading-relaxed text-[#37352F] sm:text-xl">
              {card.question}
            </p>
          </div>
          <p className="text-center text-xs text-[#615D59]">
            Tap or press Space to reveal
          </p>
        </div>

        <div
          className={`backface-hidden rotate-y-180 absolute inset-0 flex flex-col justify-between ${cardClasses}`}
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-[4px] bg-[rgba(55,53,47,0.08)] px-2 py-0.5 text-xs font-semibold uppercase tracking-[0.04em] text-[#37352F]">
              Answer
            </span>
            <TopicBadge topic={card.topic_tag} />
            <DifficultyBadge difficulty={card.difficulty} />
          </div>
          <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto px-1 py-3 sm:px-2 sm:py-4">
            <p className="break-words text-center text-sm leading-relaxed text-[#37352F] sm:text-lg">
              {card.answer}
            </p>
          </div>
          <p className="text-center text-xs text-[#615D59]">
            Tap or press Space to flip back
          </p>
        </div>
      </div>
    </div>
  )
}

export default Flashcard
