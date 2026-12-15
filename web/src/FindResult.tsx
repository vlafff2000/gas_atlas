import { useId, useRef, useState } from 'react'
import { matchTerms, neighboring } from './workflow'
import { Icon } from './Icon'

interface Item { title: string; kind: string; hint?: string; keywords?: string }
interface Props {
  label: string
  items: Item[]
  onPick: (index: number) => void
  disabled?: boolean
}

// Индекс относится ко всему результату расчёта, включая ещё не отрисованные страницы.
export function FindResult({ label, items, onPick, disabled }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const id = useId()
  const matches = matchTerms(query)
  const results = open ? items.map((item, index) => ({ ...item, index }))
    .filter(r => matches([r.kind, r.title, r.keywords].join(' '))) : []
  const pick = (index: number) => {
    dialog.current?.close()
    onPick(index)
  }
  return <>
    <button className="quiet small find-result" type="button" disabled={disabled || !items.length} aria-haspopup="dialog"
      onClick={() => { setOpen(true); setQuery(''); dialog.current?.showModal(); search.current?.focus() }}>
      <Icon name="search" />{label}
    </button>
    <dialog className="result-finder" ref={dialog} onClose={() => setOpen(false)} aria-labelledby={id}>
      <div className="toolbar">
        <h2 id={id}>{label}</h2><span className="spacer" />
        <button type="button" className="quiet small" onClick={() => dialog.current?.close()}>Закрыть</button>
      </div>
      <input ref={search} type="search" value={query} onChange={e => setQuery(e.target.value)}
        placeholder="Название, номер скважины или сезон" aria-label="Поиск по названию"
        onKeyDown={e => {
          if (e.key === 'Enter' && results.length) { e.preventDefault(); pick(results[0].index) }
          if (e.key === 'ArrowDown') { e.preventDefault(); dialog.current?.querySelector<HTMLButtonElement>('.find-list button')?.focus() }
        }} />
      <p className="muted" role="status">{results.length ? 'Найдено ' + results.length + ' из ' + items.length : 'Совпадений нет. Попробуйте другое название или номер скважины.'}</p>
      <div className="find-list" key={query} onKeyDown={e => {
        if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return
        e.preventDefault()
        const button = (e.target as HTMLElement).closest('button')
        if (e.key === 'ArrowUp' && !button?.previousElementSibling) search.current?.focus()
        else ((e.key === 'ArrowUp' ? button?.previousElementSibling : button?.nextElementSibling) as HTMLElement | null)?.focus()
      }}>
        {results.map(r => <button key={r.index} type="button" onClick={() => pick(r.index)}>
          <span>{r.kind}</span><b>{r.title}</b><small>{r.hint}</small>
        </button>)}
      </div>
    </dialog>
  </>
}

export function ChartPager({ items, index, select }: { items: Item[]; index: number; select: (i: number) => void }) {
  if (items.length < 2) return null
  return <div className="chart-pager">
    <FindResult label="Найти график" items={items} onPick={select} />
    <button type="button" className="quiet small" disabled={!neighboring(items, index, -1)} onClick={() => select(index - 1)}
      title="Предыдущий график" aria-label="Предыдущий график">←</button>
    <span aria-live="polite">{index < 0 ? '—' : index + 1} из {items.length}</span>
    <button type="button" className="quiet small" disabled={!neighboring(items, index, 1)} onClick={() => select(index + 1)}
      title="Следующий график" aria-label="Следующий график">→</button>
  </div>
}
