import { useState } from 'react'

export default function FlashTubeLogo({ className = 'h-7 w-7' }) {
  const [imgError, setImgError] = useState(false)

  if (imgError) {
    return (
      <svg
        className={className}
        viewBox="0 0 48 48"
        fill="none"
        aria-hidden="true"
        role="img"
        aria-label="FlashTube logo"
      >
        <rect
          x="11"
          y="6"
          width="27"
          height="30"
          rx="5"
          fill="#FDEBC0"
          stroke="#1A1918"
          strokeWidth="2"
          transform="rotate(-8 24 24)"
        />
        <rect
          x="11"
          y="13"
          width="27"
          height="29"
          rx="5"
          fill="#FFF8E8"
          stroke="#1A1918"
          strokeWidth="2"
        />
        <polygon points="21,21 21,34 32,27.5" fill="#1A1918" />
        <circle cx="39" cy="11" r="4.5" fill="#EF4444" stroke="#1A1918" strokeWidth="1.8" />
      </svg>
    )
  }

  return (
    <img
      src="/flashtube-logo.png"
      alt="FlashTube logo"
      className={`${className} mix-blend-multiply`}
      onError={() => setImgError(true)}
    />
  )
}
