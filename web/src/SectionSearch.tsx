import { useEffect, useMemo, useRef, useState } from 'react'

import { taskSearch, areaTitle, type Section } from './navigation'

interface Props { sections: Section[]; open: boolean; onClose: () => void; onGo: (id: string) => void }

/** Быстрый переход к разделу: Ctrl+K, ввод нескольких букв, стрелки и Enter. */
export function SectionSearch({ sections, open, onClose, onGo }: Props) {
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const input = useRef<HTMLInputElement>(null)
  const search = useMemo(() => taskSearch(sections), [sections])
  const found = useMemo(() => search(query), [search, query])
  useEffect(() => {
    if (open) document.getElementById('palette-' + active)?.scrollIntoView({ block: 'nearest' })
  }, [open, active])
  useEffect(() => { if (open) { setQuery(''); setActive(0); setTimeout(() => input.current?.focus(), 0) } }, [open])
  useEffect(() => { setActive(0) }, [query])
  if (!open) return null
  const go = (s: Section | undefined) => { if (s) { onGo(s.id); onClose() } }
  return (
    <div className="palette-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Переход к разделу">
        <input ref={input} className="palette-input" value={query} aria-label="Поиск по задачам" placeholder="Например, «загрузить ГДИ» или «уровень жидкости»"
          role="combobox" aria-expanded="true" aria-controls="palette-list" aria-activedescendant={found[active] ? 'palette-' + active : undefined}
          onChange={e => setQuery(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'ArrowDown' && found.length) { e.preventDefault(); setActive(a => Math.min(found.length - 1, a + 1)) }
            else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(a => Math.max(0, a - 1)) }
            else if (e.key === 'Enter') { e.preventDefault(); go(found[active]) }
            else if (e.key === 'Escape') { e.preventDefault(); onClose() }
          }} />
        <ul id="palette-list" role="listbox" className="palette-list">
          {found.map((s, i) => (
            <li key={s.id} id={'palette-' + i} role="option" aria-selected={i === active}
              onMouseMove={() => setActive(i)} onClick={() => go(s)}>
              <span>{s.title}</span><small>{areaTitle(s)}</small>
            </li>
          ))}
          {!found.length && <li className="palette-empty">Ничего не найдено. Проверьте название или видимость раздела в меню.</li>}
        </ul>
        <p className="palette-foot"><kbd>↑</kbd> <kbd>↓</kbd> выбор · <kbd>Enter</kbd> открыть · <kbd>Esc</kbd> закрыть</p>
      </div>
    </div>
  )
}
