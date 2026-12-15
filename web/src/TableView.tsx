import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react'
import type { Assignments, Cell, Column, Table, TableViewOptions } from './api'
import { formatCell } from './format'
import { tableBars, tableSync, usePref } from './chartPrefs'
import { nextSyncId, publish, subscribe, synced } from './chartSync'
import { paintOf } from './tableSpans'

const PAGE = 500

function compare(a: Cell, b: Cell) {
  if (typeof a === 'number' && typeof b === 'number') return a - b
  return String(a).localeCompare(String(b), 'ru', { numeric: true })
}
const cellTime = (v: Cell) => {
  if (typeof v !== 'string' || !v) return null
  const t = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(v) || !v.includes('T') ? v : v + 'Z')
  return Number.isFinite(t) ? t : null
}
const DAY = 86_400_000
const blank = (v: Cell) => v === null || v === ''

interface Props {
  table: Table
  customize?: boolean
  onDownload: (format: 'xlsx' | 'csv', view?: TableViewOptions) => Promise<void>
  onApply?: (add: string[], remove: string[], reason: string) => Promise<void>
  onAssign?: (changes: Assignments, journal: string) => Promise<void>
  onLoad?: () => Promise<Table>      // для таблицы с `deferred`: полные строки
  onRow?: (index: number) => void    // щелчок по строке (индекс в исходной таблице); для журнала проверки импорта
  selectedRowId?: string | null
  rowHint?: string
  rowOpen?: (index: number) => boolean   // строку можно открыть (иначе щелчок не работает)
  docked?: boolean                   // внутри единой области таблиц: без сворачивания, большая таблица грузится при показе
  onWell?: (well: string) => void   // «Скважина» в ячейке открывает эту скважину в приложении (приоритетнее ссылки на карты)
  mapLink?: (well: string) => string | null   // «Скважина» в ячейке ведёт на Карты ГСП (если скважина есть в проекте)
}

/** Копирование в буфер: API буфера работает не везде (окно приложения, http), тогда через скрытое поле и execCommand. */
async function copyText(text: string): Promise<void> {
  try {
    if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return }
  } catch { /* пробуем запасной путь */ }
  const box = document.createElement('textarea')
  box.value = text
  box.style.position = 'fixed'
  box.style.opacity = '0'
  document.body.appendChild(box)
  box.select()
  const ok = document.execCommand('copy')
  box.remove()
  if (!ok) throw new Error('Не удалось скопировать: браузер не дал доступ к буферу обмена.')
}

export function TableView({ table: given, customize, onDownload, onApply, onAssign, onLoad, onRow, rowOpen, selectedRowId, rowHint, onWell, mapLink, docked }: Props) {
  const [loaded, setLoaded] = useState<Table | null>(null)
  const [loading, setLoading] = useState(false)
  useEffect(() => { setLoaded(null) }, [given])
  const source = loaded ?? given
  const [editing, setEditing] = useState(false)
  const [hidden, setHidden] = useState<string[]>([])
  const [decimals, setDecimals] = useState<number | null>(null)
  // Не разрываем объединённые ячейки, ссылки формул и поля редактирования.
  const selectable = !source.header?.length && !source.merges?.length && !source.hasFormulas && !source.action
  const visible = source.columns.filter(c => !selectable || !hidden.includes(c.key))
  const shown = visible.length ? visible : source.columns
  const changedView = shown.length !== source.columns.length || decimals !== null
  const table = useMemo(() => decimals === null ? source : {
    ...source, columns: source.columns.map(c => c.kind === 'number' ? { ...c, decimals } : c),
  }, [source, decimals])
  const isHidden = (c: Column) => selectable && visible.length > 0 && hidden.includes(c.key)
  const view = changedView ? { columns: shown.map(c => c.key), decimals } : undefined
  const numbers = source.columns.some(c => c.kind === 'number')
  // колонка «Скважина»: номер со ссылкой на Карты ГСП; щелчок по ссылке не открывает строку журнала
  const cellView = (c: Column, v: Cell) => {
    if (c.key === 'well' && onWell && !blank(v)) {
      return <a href="#passport" title="Открыть паспорт скважины" onClick={e => { e.preventDefault(); e.stopPropagation(); onWell(String(v)) }}>{formatCell(v, c)}</a>
    }
    const href = c.key === 'well' && mapLink && !blank(v) ? mapLink(String(v)) : null
    return href
      ? <a href={href} target="_blank" rel="noopener" onClick={e => e.stopPropagation()}>{formatCell(v, c)}</a>
      : formatCell(v, c)
  }
  const load = (open: boolean) => {
    if (!open || !table.deferred || loading || !onLoad) return
    setLoading(true)
    onLoad().then(setLoaded).catch(e => setFailure((e as Error).message)).finally(() => setLoading(false))
  }
  useEffect(() => { if (docked) load(true) }, [docked, given])   // eslint-disable-line react-hooks/exhaustive-deps
  // Связь с графиками по времени: общий курсор (chartSync) ↔ строки таблицы с датой
  const syncOn = usePref(tableSync)
  const dateCol = table.columns.findIndex(c => c.kind === 'date')
  const times = useMemo(() => dateCol < 0 ? [] : table.rows[dateCol].map(cellTime), [table, dateCol])
  const myId = useRef(0)
  if (!myId.current) myId.current = nextSyncId()
  const [cursor, setCursor] = useState<number | null>(null)
  useEffect(() => {
    if (dateCol < 0 || !syncOn) { setCursor(null); return }
    const read = () => { const s = synced(); setCursor(s && s.source !== myId.current && s.key === 'time' ? s.x : null) }
    read()
    return subscribe(read)
  }, [dateCol, syncOn])
  useEffect(() => () => publish(myId.current, null, null), [])
  const near = useMemo(() => {     // ближайшая дата к курсору графика: все строки с этой датой (не дальше суток)
    if (cursor === null) return new Set<number>()
    let best = Infinity
    times.forEach(t => { if (t !== null) best = Math.min(best, Math.abs(t - cursor)) })
    return best > DAY ? new Set<number>() : new Set(times.flatMap((t, i) => t !== null && Math.abs(t - cursor) <= best ? [i] : []))
  }, [cursor, times])
  const scroller = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const row = scroller.current?.querySelector<HTMLElement>('tr.is-synced'), box = scroller.current
    if (!row || !box) return
    const top = row.offsetTop, h = row.offsetHeight
    if (top < box.scrollTop + 40 || top + h > box.scrollTop + box.clientHeight) box.scrollTop = Math.max(0, top - box.clientHeight / 2)
  }, [near, selectedRowId])
  const [sort, setSort] = useState<{ col: number; dir: 1 | -1 } | null>(null)
  const [limit, setLimit] = useState(PAGE)
  const action = table.action?.kind === 'exclude' ? table.action : null
  const assign = table.action?.kind === 'assign' ? table.action : null
  const [edits, setEdits] = useState<Assignments>({})
  useEffect(() => { setEdits({}) }, [assign])
  const initial = useMemo(() => new Set(action?.ids.filter((_, i) => action.checked?.[i]) ?? []), [action])
  const [checked, setChecked] = useState<Set<string>>(initial)
  const [reason, setReason] = useState(action?.reason ?? '')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  useEffect(() => { setChecked(new Set(initial)) }, [initial])
  useEffect(() => { setReason(action?.reason ?? '') }, [action?.reason])

  // мини-полоски в числовых ячейках: доля от наибольшего по модулю значения столбца
  const bars = usePref(tableBars)
  const scale = useMemo(() => table.columns.map((c, k) => {
    if (c.kind !== 'number' || c.key.startsWith('_')) return 0
    let max = 0, distinct = new Set<number>()
    for (const v of table.rows[k]) if (typeof v === 'number' && Number.isFinite(v)) { max = Math.max(max, Math.abs(v)); if (distinct.size < 3) distinct.add(v) }
    return distinct.size > 2 ? max : 0
  }), [table])
  const tone = (v: unknown, c: Column) => typeof v === 'number' && Number.isFinite(v) && c.good != null ? (v >= c.good ? ' tone-good' : ' tone-poor') : ''
  const hasBars = scale.some(m => m > 0)
  const barStyle = (v: unknown, k: number) => {
    if (!bars || !scale[k] || typeof v !== 'number' || !Number.isFinite(v)) return undefined
    const share = Math.min(100, Math.abs(v) / scale[k] * 100)
    return { '--bar-w': share.toFixed(1) + '%', '--bar-c': v < 0 ? 'var(--bar-negative)' : 'var(--bar)' } as CSSProperties
  }

  const paint = useMemo(() => paintOf(table), [table])
  const merged = paint.starts.size > 0      // объединения не сортируем и не делим на страницы: блоки должны остаться целыми
  const order = useMemo(() => {
    const idx = Array.from({ length: table.count }, (_, i) => i)
    if (sort && !merged && table.rows[sort.col]) {
      const values = table.rows[sort.col]
      idx.sort((i, j) => {
        const a = values[i], b = values[j]
        if (blank(a) || blank(b)) return blank(a) === blank(b) ? 0 : blank(a) ? 1 : -1   // пустые всегда внизу
        return compare(a, b) * sort.dir
      })
    }
    return idx
  }, [table, sort, merged])

  const toggleSort = (col: number) =>
    setSort(s => (s?.col === col ? (s.dir === 1 ? { col, dir: -1 } : null) : { col, dir: 1 }))

  const copy = () => {
    const head = table.columns.filter(c => !isHidden(c)).map(c => (c.unit ? `${c.label}, ${c.unit}` : c.label)).join('\t')
    const body = order.map(i => table.columns.flatMap((c, k) => isHidden(c) ? [] : [formatCell(table.rows[k][i], c)]).join('\t')).join('\n')
    copyText(head + '\n' + body).catch(e => setFailure((e as Error).message))
  }

  const add = action ? [...checked].filter(id => !initial.has(id)) : []
  const remove = action ? [...initial].filter(id => !checked.has(id)) : []
  const changes = add.length + remove.length
  const flip = (id: string) => setChecked(s => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n })
  const apply = async () => {
    if (!onApply || !changes) return
    setBusy(true); setFailure('')
    try { await onApply(add, remove, reason) } catch (e) { setFailure((e as Error).message) } finally { setBusy(false) }
  }

  // Назначение групп: правка ячеек и отправка изменённых (или всех) строк.
  const original = (i: number, field: string) => String(assign?.values[field]?.[i] ?? '')
  const current = (i: number, field: string) => edits[assign!.ids[i]]?.[field] ?? original(i, field)
  const edit = (i: number, field: string, value: string) =>
    setEdits(e => ({ ...e, [assign!.ids[i]]: { ...e[assign!.ids[i]], [field]: value } }))
  const rowChanged = (i: number) => !!assign && assign.fields.some(f => current(i, f) !== original(i, f))
  const assignments: Assignments = {}
  if (assign) {
    assign.ids.forEach((id, i) => {
      if (assign.submit === 'all' || rowChanged(i)) assignments[id] = Object.fromEntries(assign.fields.map(f => [f, current(i, f)]))
    })
  }
  const assignCount = Object.keys(assignments).length
  const rows = assign?.target === 'object-categories' ? 'Объектов' : 'Скважин'
  const submitAssign = async () => {
    if (!onAssign || !assign || !assignCount) return
    setBusy(true); setFailure('')
    try { await onAssign(assignments, assign.journal); setEdits({}) }
    catch (e) { setFailure((e as Error).message) } finally { setBusy(false) }
  }

  const body = (
    <>
      {editing && <div className="table-format">
        <div className="toolbar">
          {numbers && <label className="inline-field">Знаков после запятой
            <select value={decimals ?? ''} onChange={e => setDecimals(e.target.value === '' ? null : Number(e.target.value))}>
              <option value="">По столбцу</option>
              {[0,1,2,3,4,5,6].map(n => <option key={n}>{n}</option>)}
            </select>
          </label>}
          <button type="button" className="quiet small" onClick={() => { setHidden([]); setDecimals(null) }}>Сбросить вид</button>
          <button type="button" className="quiet small" onClick={() => setEditing(false)}>Готово</button>
        </div>
        {selectable ? <div className="column-options">{table.columns.map((c,k) => <label key={c.key}>
          <input type="checkbox" checked={!isHidden(c)} disabled={shown.length === 1 && !isHidden(c)}
            onChange={e => {
              if (sort?.col === k) setSort(null)
              setHidden(e.target.checked ? hidden.filter(id => id !== c.key) : [...hidden, c.key])
            }} /> {c.label}{c.unit ? ', ' + c.unit : ''}
        </label>)}</div> : <p>Состав столбцов закреплён для таблиц с группами, объединениями, формулами или редактированием.</p>}
        <p className="muted small">Копирование и выгрузка этой таблицы учитывают выбранные столбцы. Точность меняет вид чисел на экране и в XLSX. В CSV сохраняются исходные значения. Файлы сохраняют порядок строк расчёта.</p>
      </div>}
      {failure && !action && !assign && <p className="field-error" role="alert">{failure}</p>}
      {table.deferred && !loaded ? <p className="muted table-empty">{failure || 'Загружаю строки…'}</p> : table.count === 0 ? <p className="muted table-empty">Нет строк для выбранных условий.</p> : (
        <div className="table-scroll" ref={scroller} onMouseLeave={syncOn && dateCol >= 0 ? () => publish(myId.current, null, null) : undefined}>
          <table className={(action ? 'has-check' : '') + (table.columns.length > 2 ? ' frozen' : '')}>
            <thead>
              {table.header?.map((row, r) => (
                <tr key={`h${r}`} className="header-group">
                  {action && <th className="check" />}
                  {row.map(([label, span], k) => <th key={k} colSpan={span} className={label ? 'group-label' : ''}>{label}</th>)}
                </tr>
              ))}
              <tr>
                {action && <th className="check">{action.column ?? 'Исключить'}</th>}
                {table.columns.map((c, k) => isHidden(c) ? null : (
                  <th key={c.key} className={c.kind} aria-sort={sort?.col === k ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'}>
                    <button type="button" onClick={() => toggleSort(k)}>
                      {c.label}{c.unit && <span className="unit">{c.unit}</span>}
                      <span className="sort-mark">{sort?.col === k ? (sort.dir === 1 ? '▲' : '▼') : ''}</span>
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {order.slice(0, merged ? order.length : limit).map(i => {
                const id = action?.ids[i]
                const on = id !== undefined && checked.has(id)
                const changed = (id !== undefined && on !== initial.has(id)) || rowChanged(i)
                return (
                  <tr key={i} className={(on ? 'is-excluded' : '') + (changed ? ' is-changed' : '') + ((near.has(i) || (selectedRowId && id === selectedRowId)) ? ' is-synced' : '') + (onRow && (!rowOpen || rowOpen(i)) ? ' clickable' : '')}
                      onMouseEnter={syncOn && times[i] != null ? () => publish(myId.current, 'time', times[i]) : undefined}
                      onClick={onRow && (!rowOpen || rowOpen(i)) ? () => onRow(i) : undefined}
                      title={onRow && (!rowOpen || rowOpen(i)) ? rowHint ?? 'Открыть эту строку в таблице файла' : undefined}>
                    {action && <td className="check">{id ? <input type="checkbox" checked={on} onChange={() => flip(id)} aria-label={action.column ?? 'Исключить'} /> : null}</td>}
                    {table.columns.map((c, k) => isHidden(c) || paint.covered.has(i + ':' + k) ? null : assign?.editable.includes(c.key) ? (
                      <td key={c.key} className="edit">
                        <input value={current(i, c.key)} maxLength={200} aria-label={c.label}
                          onChange={e => edit(i, c.key, e.target.value)} />
                      </td>
                    ) : (
                      <td key={c.key} className={c.kind + (barStyle(table.rows[k][i], k) ? ' bar' : '') + tone(table.rows[k][i], c)}
                          style={{ ...barStyle(table.rows[k][i], k), ...paint.cell.get(i + ':' + k) }}
                          rowSpan={paint.starts.get(i + ':' + k)?.rowSpan} colSpan={paint.starts.get(i + ':' + k)?.colSpan}>
                        {cellView(c, table.rows[k][i])}
                      </td>
                    ))}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {table.count > limit && !merged && (
        <button type="button" className="quiet more" onClick={() => setLimit(l => l + PAGE)}>
          Показать ещё {Math.min(PAGE, table.count - limit)} из {table.count - limit}
        </button>
      )}
      {action && table.count > 0 && (
        <div className="table-action">
          {action.reason_editable && (
            <label className="inline-field">Причина исключения
              <input value={reason} onChange={e => setReason(e.target.value)} maxLength={300} />
            </label>
          )}
          <button type="button" className="primary" disabled={!changes || busy} onClick={apply}>
            {busy ? 'Сохраняю…' : action.label}
          </button>
          <span className="muted">
            {changes ? `Исключить: ${add.length}, вернуть: ${remove.length}` : 'Отметьте строки'}
          </span>
          {failure && <span className="field-error">{failure}</span>}
        </div>
      )}
      {assign && table.count > 0 && onAssign && (
        <div className="table-action">
          <button type="button" className="primary" disabled={!assignCount || busy} onClick={submitAssign}>
            {busy ? 'Сохраняю…' : assign.label}
          </button>
          <span className="muted">
            {assign.submit === 'all' ? `${rows}: ${assignCount}` : assignCount ? `Изменено ${rows.toLowerCase()}: ${assignCount}` : 'Измените ячейки'}
          </span>
          {failure && <span className="field-error">{failure}</span>}
        </div>
      )}
      {table.note && <p className="table-note">{table.note}</p>}
    </>
  )

  const head = (
    <>
      <h3>{table.title}</h3>
      <span className="muted">{table.count} строк</span>
      <span className="head-actions">
        {customize && !table.deferred && (selectable || numbers) && <button type="button"
          className={'quiet small' + (editing || changedView ? ' on' : '')} aria-expanded={editing}
          onClick={e => { e.preventDefault(); setEditing(!editing) }}>
          {selectable ? 'Столбцы' : 'Точность'}{shown.length !== table.columns.length && ' · ' + shown.length + ' из ' + table.columns.length}
          {decimals !== null && ' · ' + decimals + ' зн.'}
        </button>}
        {dateCol >= 0 && (
          <button type="button" className={'quiet small' + (syncOn ? ' on' : '')} aria-pressed={syncOn}
            onClick={e => { e.preventDefault(); tableSync.set(!syncOn) }} title="Связь с графиками по времени: курсор графика подсвечивает строку таблицы, наведение на строку ставит курсор на графики">Связь с графиком</button>
        )}
        {hasBars && (
          <button type="button" className={'quiet small' + (bars ? ' on' : '')} aria-pressed={bars}
            onClick={e => { e.preventDefault(); tableBars.set(!bars) }} title="Полоски в числовых ячейках: величина относительно столбца">Полоски</button>
        )}
        <button type="button" className="quiet small" onClick={e => { e.preventDefault(); copy() }} title="Скопировать для вставки в Excel">Копировать</button>
        {(['xlsx', 'csv'] as const).map(f => (
          <button key={f} type="button" className="quiet small" title={f === 'csv' ? 'CSV с разделителем «;» для Excel' : undefined}
            onClick={e => { e.preventDefault(); onDownload(f, view).catch(err => setFailure((err as Error).message)) }}>{f.toUpperCase()}</button>
        ))}
      </span>
    </>
  )

  return table.collapsed && !docked ? (
    <details className="table-block" onToggle={e => load((e.currentTarget as HTMLDetailsElement).open)}>
      <summary className="block-head">{head}</summary>
      {table.deferred ? <p className="muted table-empty">{failure || 'Загружаю строки…'}</p> : body}
    </details>
  ) : (
    <section className="table-block">
      <header className="block-head">{head}</header>
      {body}
    </section>
  )
}
