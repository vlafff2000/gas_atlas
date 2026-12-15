/** Общий набор значков 16×16 (контур задаётся CSS: stroke/fill кнопки). Копия лежит в all_scripts/pxg_core/web-ui. */
const PATHS = {
  home: 'M1 7 8 1.5 15 7M3 6v8h4V9h2v5h4V6',
  database: 'M2 4a6 2.5 0 1 0 12 0 6 2.5 0 1 0-12 0v8a6 2.5 0 0 0 12 0V4M2 8a6 2.5 0 0 0 12 0',
  trend: 'M2 2v12h12M4 10l3-4 3 2 4-5',
  pressure: 'M2 12a7 7 0 1 1 12 0H2ZM8 10l3-5',
  study: 'M5.5 2h5M7 2v5l-4 6q0 1 1 1h8q1 0 1-1L9 7V2M5 10h6',
  wells: 'M2 14h12M4 14 7 2h2l3 12M6 6h4M5 10h6M2 4h12',
  layers: 'M1 5 8 1.5 15 5 8 8.5ZM1 8l7 3.5L15 8M1 11l7 3.5 7-3.5',
  check: 'M4 2h8v12H4ZM6 8l1.5 1.5L10 6',
  report: 'M3 1.5h7l3 3v10H3ZM6 11V8M8 11V6M10 11V9',
  settings: 'M2 5h4m3 0h5M2 11h7m3 0h2M6 3.5h3v3H6ZM9 9.5h3v3H9Z',
  star: 'M8 1.5 10 6l5 .5-3.8 3.3 1 4.7L8 12l-4.2 2.5 1-4.7L1 6.5 6 6Z',
  'chevron-left': 'M10 3.5 5.5 8 10 12.5',
  'chevron-right': 'M6 3.5 10.5 8 6 12.5',
  'chevron-down': 'M3.5 6 8 10.5 12.5 6',
  menu: 'M2.5 4h11M2.5 8h11M2.5 12h11',
  sun: 'M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1',
  moon: 'M13 9.5A5.5 5.5 0 0 1 6.5 3a5.5 5.5 0 1 0 6.5 6.5Z',
  screen: 'M6 13.5h4',
  search: 'm10.5 10.5 3 3',
  undo: 'M6 3 2.5 6.5 6 10M2.5 6.5h6.5a4 4 0 0 1 0 8H7',
  redo: 'M10 3l3.5 3.5L10 10M13.5 6.5H7a4 4 0 0 0 0 8h2',
} as const
export type IconName = keyof typeof PATHS

export function Icon({ name }: { name: IconName }) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      {name === 'search' && <circle cx="7" cy="7" r="4.5" />}
      {name === 'sun' && <circle cx="8" cy="8" r="3" />}
      {name === 'screen' && <rect x="2" y="3" width="12" height="8" rx="1" />}
      <path d={PATHS[name]} />
    </svg>
  )
}
