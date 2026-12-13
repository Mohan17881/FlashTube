import FlashTubeLogo from './FlashTubeLogo'

export function GoogleIcon() {
  return (
    <svg viewBox="0 0 48 48" className="h-5 w-5 shrink-0" aria-hidden="true">
      <path fill="#FFC107" d="M43.611 20.083H42V20H24v8h11.303c-1.649 4.657-6.08 8-11.303 8-6.627 0-12-5.373-12-12s5.373-12 12-12c3.059 0 5.842 1.154 7.961 3.039l5.657-5.657C34.046 6.053 29.268 4 24 4 12.955 4 4 12.955 4 24s8.955 20 20 20 20-8.955 20-20c0-1.341-.138-2.65-.389-3.917z" />
      <path fill="#FF3D00" d="M6.306 14.691l6.571 4.819C14.655 15.108 18.961 12 24 12c3.059 0 5.842 1.154 7.961 3.039l5.657-5.657C34.046 6.053 29.268 4 24 4 16.318 4 9.656 8.337 6.306 14.691z" />
      <path fill="#4CAF50" d="M24 44c5.166 0 9.86-1.977 13.409-5.192l-6.19-5.238C29.211 35.091 26.715 36 24 36c-5.202 0-9.619-3.317-11.283-7.946l-6.522 5.025C9.505 39.556 16.227 44 24 44z" />
      <path fill="#1976D2" d="M43.611 20.083H42V20H24v8h11.303c-.792 2.237-2.231 4.166-4.087 5.571l6.19 5.238C36.971 39.205 44 34 44 24c0-1.341-.138-2.65-.389-3.917z" />
    </svg>
  )
}

export default function AuthGate({ open, onClose, onSignIn, signingIn, authError }) {
  if (!open) return null
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Sign in to generate your flashcards"
      onClick={onClose}
    >
      <div
        className="relative w-full max-w-sm rounded-[8px] border border-[rgba(55,53,47,0.16)] bg-white p-6 shadow-[0_8px_30px_rgba(0,0,0,0.12)]"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          aria-label="Cancel"
          onClick={onClose}
          className="absolute right-3 top-3 flex h-8 w-8 items-center justify-center rounded-[6px] text-[#615D59] transition-colors hover:bg-[rgba(55,53,47,0.06)] hover:text-[#37352F]"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.75" fill="none" aria-hidden="true">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
        <FlashTubeLogo className="mx-auto mb-3 h-12 w-12" />
        <h2 className="text-center text-lg font-semibold tracking-tight text-[#37352F]">
          Sign in to FlashTube
        </h2>
        <p className="mt-2 text-center text-sm leading-relaxed text-[#615D59]">
          Continue with Google to create and save this study deck to your history.
        </p>
        <button
          type="button"
          onClick={onSignIn}
          disabled={signingIn}
          className="mt-6 flex w-full items-center justify-center gap-3 rounded-[6px] border border-[rgba(55,53,47,0.16)] bg-white px-6 py-3 text-[14px] font-medium text-[#37352F] transition-colors hover:bg-[rgba(55,53,47,0.06)] disabled:cursor-not-allowed disabled:opacity-50"
        >
          <GoogleIcon />
          {signingIn ? 'Redirecting...' : 'Continue with Google'}
        </button>
        {authError && <p className="mt-4 text-sm text-[#5D1715]">{authError}</p>}
      </div>
    </div>
  )
}
