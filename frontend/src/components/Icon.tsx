import type { ReactNode } from 'react'

export type IconName =
  | 'play'
  | 'pause'
  | 'stop'
  | 'loop'
  | 'arrow-left'
  | 'close'
  | 'notes'
  | 'studio'
  | 'sliders'
  | 'download'
  | 'info'
  | 'trash'
  | 'upload'
  | 'check'
  | 'warning'

const GLYPHS: Record<IconName, ReactNode> = {
  play: <path d="M8.5 5.5v13l10-6.5-10-6.5Z" />,
  pause: (
    <>
      <rect x="7" y="5.5" width="3.2" height="13" rx="1" />
      <rect x="13.8" y="5.5" width="3.2" height="13" rx="1" />
    </>
  ),
  stop: <rect x="7" y="7" width="10" height="10" rx="1.5" />,
  loop: (
    <>
      <path d="M17 3.5l3 3-3 3" />
      <path d="M4 11V9a2.5 2.5 0 0 1 2.5-2.5H20" />
      <path d="M7 20.5l-3-3 3-3" />
      <path d="M20 13v2a2.5 2.5 0 0 1-2.5 2.5H4" />
    </>
  ),
  'arrow-left': (
    <>
      <path d="M19 12H5" />
      <path d="M11 6l-6 6 6 6" />
    </>
  ),
  close: (
    <>
      <path d="M6 6l12 12" />
      <path d="M18 6L6 18" />
    </>
  ),
  notes: (
    <>
      <path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-3-3L5 17v3Z" />
      <path d="M13.5 6.5l3 3" />
    </>
  ),
  studio: (
    <>
      <path d="M4 5h9" />
      <path d="M4 9h7" />
      <path d="M4 13h5" />
      <path d="M4 17h4" />
      <path d="M15.2 18.2l4.3-4.3a1.8 1.8 0 0 1 2.6 2.6l-4.3 4.3h-2.6v-2.6Z" />
    </>
  ),
  sliders: (
    <>
      <path d="M4 6h10" />
      <path d="M18 6h2" />
      <circle cx="16" cy="6" r="2" />
      <path d="M4 12h4" />
      <path d="M12 12h8" />
      <circle cx="10" cy="12" r="2" />
      <path d="M4 18h10" />
      <path d="M18 18h2" />
      <circle cx="16" cy="18" r="2" />
    </>
  ),
  download: (
    <>
      <path d="M12 3v12" />
      <path d="M7.5 10.5L12 15l4.5-4.5" />
      <path d="M5 20h14" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5" />
      <path d="M12 7.8h.01" />
    </>
  ),
  trash: (
    <>
      <path d="M4 7h16" />
      <path d="M9 7V4.5h6V7" />
      <path d="M6.5 7l.8 12.5h9.4L17.5 7" />
      <path d="M10 11v5" />
      <path d="M14 11v5" />
    </>
  ),
  upload: (
    <>
      <path d="M12 16V4" />
      <path d="M7 9l5-5 5 5" />
      <path d="M5 20h14" />
    </>
  ),
  check: <path d="M5 12.5l4.5 4.5L19 7" />,
  warning: (
    <>
      <path d="M12 4L21 19H3L12 4Z" />
      <path d="M12 10v4" />
      <path d="M12 17h.01" />
    </>
  ),
}

interface Props {
  name: IconName
  size?: number
  className?: string
}

export default function Icon({ name, size = 20, className }: Props) {
  return (
    <svg
      className={className ? `icon ${className}` : 'icon'}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {GLYPHS[name]}
    </svg>
  )
}
