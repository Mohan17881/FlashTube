import { GoogleIcon } from './AuthGate'
import FlashTubeLogo from './FlashTubeLogo'

const CARD_RANGE_LABELS = { '1-5': '1-5 cards', '1-10': '1-10 cards' }
const PRIMARY_BUTTON =
  'bg-[#2383E2] text-white rounded-[6px] text-[14px] font-medium hover:bg-[#0077D4] transition-colors disabled:cursor-not-allowed disabled:opacity-50'
const SIDEBAR_BORDER = 'border-[rgba(55,53,47,0.09)]'

function Icon({ children }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.75" fill="none" aria-hidden="true" className="shrink-0">
      {children}
    </svg>
  )
}

function UserFooter({ user, onSignOut, onSignIn }) {
  if (!user) {
    return (
      <div className={`border-t ${SIDEBAR_BORDER} p-3`}>
        <p className="px-1 text-sm leading-relaxed text-[#615D59]">
          Sign in to sync &amp; view your saved decks
        </p>
        <button type="button" onClick={onSignIn} className={`mt-3 flex w-full items-center justify-center gap-2 px-3 py-2.5 ${PRIMARY_BUTTON}`}>
          <GoogleIcon />
          Continue with Google
        </button>
      </div>
    )
  }
  return (
    <div className={`border-t ${SIDEBAR_BORDER} p-3`}>
      <div className="flex items-center gap-2 px-1">
        {user.image ? (
          <img src={user.image} alt="" referrerPolicy="no-referrer" className="h-8 w-8 rounded-full object-cover" />
        ) : (
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[rgba(55,53,47,0.08)] text-xs font-medium text-[#37352F]">
            {(user.name || user.email || '?').slice(0, 1).toUpperCase()}
          </span>
        )}
        <div className="min-w-0">
          <p className="truncate text-sm text-[#37352F]">{user.name}</p>
          <p className="truncate text-xs text-[#787774]">{user.email}</p>
        </div>
      </div>
      <button type="button" onClick={onSignOut} className="mt-2 w-full rounded-[6px] px-3 py-2 text-left text-sm text-[#615D59] transition-colors hover:bg-[rgba(55,53,47,0.06)] hover:text-[#37352F]">
        Sign out
      </button>
    </div>
  )
}

function HistoryList({ history, activeId, onOpen, onNew, onDelete, user, onSignOut, onSignIn }) {
  return (
    <>
      <div className="flex items-center gap-2 px-4 pb-1 pt-4">
        <FlashTubeLogo className="h-6 w-6 shrink-0" />
        <span className="text-[15px] font-semibold tracking-tight text-[#37352F]">FlashTube</span>
      </div>
      <div className="p-3">
        <button type="button" onClick={onNew} className={`flex w-full items-center gap-2 px-3 py-2 text-left ${PRIMARY_BUTTON}`}>
          <Icon><line x1="12" y1="5" x2="12" y2="19" /><line x1="5" y1="12" x2="19" y2="12" /></Icon>
          New conversation
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
        <p className="px-2 pb-2 text-[11px] font-semibold uppercase tracking-[0.08em] text-[#787774]">History</p>
        {history.length === 0 ? (
          <p className="px-2 text-sm text-[#787774]">No conversations yet.</p>
        ) : (
          <ul className="space-y-1">
            {history.map((item) => (
              <li key={item.id}>
                <div className={`group flex items-stretch gap-1 rounded-[6px] transition-colors ${activeId === item.id ? 'bg-[rgba(55,53,47,0.08)]' : 'hover:bg-[rgba(55,53,47,0.06)]'}`}>
                  <button type="button" onClick={() => onOpen(item.id)} className="flex min-w-0 flex-1 flex-col items-start px-3 py-2 text-left">
                    <span className="w-full truncate text-sm text-[#37352F]">{item.title}</span>
                    <span className="text-xs text-[#787774]">{CARD_RANGE_LABELS[item.card_range] ?? item.card_range}</span>
                  </button>
                  <button
                    type="button"
                    aria-label={`Delete ${item.title}`}
                    onClick={(e) => { e.stopPropagation(); onDelete(item.id) }}
                    className="flex w-9 shrink-0 items-center justify-center rounded-[6px] text-[#787774] opacity-100 transition-colors hover:bg-[rgba(55,53,47,0.08)] hover:text-[#5D1715] sm:opacity-0 sm:group-hover:opacity-100 sm:focus-visible:opacity-100"
                  >
                    <Icon><path d="M4 7h16" /><path d="M9 7V4h6v3" /><path d="M6 7l1 13h10l1-13" /></Icon>
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      <UserFooter user={user} onSignOut={onSignOut} onSignIn={onSignIn} />
    </>
  )
}

export default function Sidebar({ history, activeId, onOpen, onNew, onDelete, user, onSignOut, onSignIn, mobileOpen, onCloseMobile }) {
  return (
    <>
      <aside className={`hidden w-60 shrink-0 flex-col border-r ${SIDEBAR_BORDER} bg-[#F7F6F3] sm:flex`}>
        <HistoryList history={history} activeId={activeId} onOpen={onOpen} onNew={onNew} onDelete={onDelete} user={user} onSignOut={onSignOut} onSignIn={onSignIn} />
      </aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 sm:hidden">
          <button type="button" aria-label="Close history" onClick={onCloseMobile} className="absolute inset-0 bg-black/40" />
          <aside className={`animate-drawer-in absolute inset-y-0 left-0 flex w-[85vw] max-w-xs flex-col border-r ${SIDEBAR_BORDER} bg-[#F7F6F3] shadow-[0_8px_30px_rgba(0,0,0,0.12)]`}>
            <div className={`flex h-14 shrink-0 items-center justify-between border-b ${SIDEBAR_BORDER} px-4`}>
              <span className="text-sm font-semibold tracking-[-0.02em] text-[#37352F]">History</span>
              <button type="button" aria-label="Close history" onClick={onCloseMobile} className="flex h-8 w-8 items-center justify-center rounded-[6px] text-[#615D59] transition-colors hover:bg-[rgba(55,53,47,0.06)] hover:text-[#37352F]">
                <Icon><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></Icon>
              </button>
            </div>
            <HistoryList history={history} activeId={activeId} onOpen={(id) => { onOpen(id); onCloseMobile() }} onNew={() => { onNew(); onCloseMobile() }} onDelete={onDelete} user={user} onSignOut={onSignOut} onSignIn={onSignIn} />
          </aside>
        </div>
      )}
    </>
  )
}
