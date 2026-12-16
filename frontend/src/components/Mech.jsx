import React from 'react'

export default function Mech({color, flip, hit, ko}) {
  return (
    <svg
      viewBox="0 0 200 200"
      className={'mech ' + (hit ? 'shake' : '')}
      role="img"
      aria-label="fighting mech"
      style={{
        transform: flip ? 'scaleX(-1)' : 'none',
        opacity: ko ? 0.35 : 1,
        filter: ko ? 'grayscale(1)' : 'drop-shadow(0 0 10px ' + color + '66)',
      }}
    >
      <rect x="70" y="22" width="60" height="42" rx="6" fill="#2b323b" stroke={color} strokeWidth="3" />
      <rect x="82" y="36" width="36" height="9" fill={color} />
      <rect x="50" y="68" width="100" height="62" rx="8" fill="#232930" stroke={color} strokeWidth="3" />
      <circle cx="100" cy="99" r="14" fill="none" stroke={color} strokeWidth="3" />
      <circle cx="100" cy="99" r="5" fill={color} />
      <rect x="18" y="70" width="28" height="22" fill="#2b323b" stroke={color} strokeWidth="3" />
      <rect x="154" y="70" width="28" height="22" fill="#2b323b" stroke={color} strokeWidth="3" />
      <polygon points="8,96 40,96 24,128" fill="#8a96a5" stroke="#cdd6df" />
      <polygon points="160,96 192,96 176,128" fill="#8a96a5" stroke="#cdd6df" />
      <rect x="60" y="134" width="30" height="50" fill="#2b323b" stroke={color} strokeWidth="3" />
      <rect x="110" y="134" width="30" height="50" fill="#2b323b" stroke={color} strokeWidth="3" />
      <rect x="54" y="184" width="42" height="10" fill="#111" stroke={color} strokeWidth="2" />
      <rect x="104" y="184" width="42" height="10" fill="#111" stroke={color} strokeWidth="2" />
    </svg>
  )
}
