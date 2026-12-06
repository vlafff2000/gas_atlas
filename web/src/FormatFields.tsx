import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import type { AxisFormat } from './chartFormat'
import type { Annotation, Axis, AxisStyle, ChartStyle } from './api'
import { boundText, fitHint, outlierText } from './axisFit'
import { HEAT_LABELS, HEAT_SCALES } from './heatScale'
import { LINE_STYLES, type Look } from './chartStyle'
import { HEX } from './ChartSettings'
import { FONT_CHOICES } from './chartTheme'
import { RichField } from './RichField'
import { labelPicker, pointText, usePicking } from './labelPick'
import { effectiveInverse, parseStep } from './chartAxes'

// Общие поля настройки оформления: используются панелью «Формат» на графике (FormatPane) и окнами конструктора.
// Всё необязательно: пустое поле — авто, в документе оформления его нет.

export const CollapsibleFormatFields = createContext(false)

export function FormatGroup({ title, children }: { title: ReactNode; children: ReactNode }) {
  const collapsible = useContext(CollapsibleFormatFields)
  return collapsible
    ? <details className="format-group"><summary>{title}</summary><div>{children}</div></details>
    : <fieldset><legend>{title}</legend>{children}</fieldset>
}

/** Убирает пустые значения: пусто — авто, в макете не хранится (ложь остаётся: «без линии», «обычный» — тоже выбор). */
const MAX_RENAMED = 60      // полей переименования категорий в окне (остальные не переименовываются)

export function compact<T extends object>(value: T): T {
  const out = {} as Record<string, unknown>
  for (const [k, v] of Object.entries(value)) if (v !== undefined && v !== '' && !(typeof v === 'number' && Number.isNaN(v))) out[k] = v
  return out as T
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <label>{label}{children}</label>
}

/** Список из вариантов с пунктом «авто»: пустое значение — в макете поля нет. */
export function Choice<T extends string>({ label, value, options, onChange, auto = 'авто' }:
  { label: string; value: T | undefined; options: { value: T; label: string }[]; onChange: (v: T | undefined) => void; auto?: string }) {
  return (
    <Field label={label}>
      <select value={value ?? ''} onChange={e => onChange((e.target.value || undefined) as T | undefined)}>
        <option value="">{auto}</option>
        {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </Field>
  )
}

export function Num({ label, value, min, max, step = 1, unit, onChange }:
  { label: string; value: number | undefined; min: number; max: number; step?: number; unit?: string; onChange: (v: number | undefined) => void }) {
  return (
    <Field label={label}>
      <span className="cs-range">
        <input type="number" min={min} max={max} step={step} value={value ?? ''} placeholder="авто"
          onChange={e => { const n = e.target.value === '' ? undefined : Number(e.target.value); onChange(n !== undefined && Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : undefined) }} />
        {unit && <output>{unit}</output>}
      </span>
    </Field>
  )
}

export function Text({ label, value, placeholder, onChange }: { label: string; value: string | undefined; placeholder: string; onChange: (v: string) => void }) {
  return <Field label={label}><input type="text" value={value ?? ''} placeholder={placeholder} onChange={e => onChange(e.target.value)} /></Field>
}

/** Текстовое поле, которое применяется по Enter или при выходе из поля: недописанная дата или число не даёт ошибку на каждом знаке. */
export function Commit({ label, value, placeholder, onChange }: { label: string; value: string | undefined; placeholder: string; onChange: (v: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  const done = () => { if (draft !== null && draft !== (value ?? '')) onChange(draft.trim()); setDraft(null) }
  return (
    <Field label={label}>
      <input type="text" value={draft ?? value ?? ''} placeholder={placeholder} onChange={e => setDraft(e.target.value)} onBlur={done}
        onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); done() } }} />
    </Field>
  )
}

export function Color({ label, value, onChange }: { label: string; value: string | undefined; onChange: (v: string | undefined) => void }) {
  return (
    <Field label={label}>
      <span className="cs-range">
        <input type="color" value={value && HEX.test(value) ? value : '#888888'} onChange={e => onChange(e.target.value)} />
        <button type="button" className="cs-auto" disabled={value === undefined} onClick={() => onChange(undefined)} title="Вернуть: авто">авто</button>
      </span>
    </Field>
  )
}

export function Flag({ label, value, onChange, title }: { label: string; value: boolean | undefined; onChange: (v: boolean) => void; title?: string }) {
  return <label className="cs-check" title={title}><input type="checkbox" checked={!!value} onChange={e => onChange(e.target.checked)} /> {label}</label>
}

export const FONT_OPTIONS = FONT_CHOICES.map(f => ({ value: f.value, label: f.label }))


// ---------- группы полей: одни и те же на графике и в конструкторе ----------

type Opt<T extends string> = { value: T; label: string }[]
export const LEGENDS: Opt<NonNullable<ChartStyle['legend']>> = [
  { value: 'bottom', label: 'Снизу' }, { value: 'top', label: 'Сверху' }, { value: 'right', label: 'Справа' }, { value: 'left', label: 'Слева' }, { value: 'hide', label: 'Скрыть' }]
export const GRIDS: Opt<NonNullable<ChartStyle['grid']>> = [
  { value: 'both', label: 'Горизонтальная и вертикальная' }, { value: 'h', label: 'Только горизонтальная' },
  { value: 'v', label: 'Только вертикальная' }, { value: 'none', label: 'Без сетки' }]
const ALIGNS: Opt<NonNullable<ChartStyle['title_align']>> = [{ value: 'left', label: 'Слева' }, { value: 'center', label: 'По центру' }, { value: 'right', label: 'Справа' }]
const TICKS: Opt<NonNullable<AxisStyle['ticks']>> = [{ value: 'out', label: 'Наружу' }, { value: 'in', label: 'Внутрь' }, { value: 'cross', label: 'Через ось' }, { value: 'none', label: 'Нет' }]
const UNITS: Opt<NonNullable<AxisStyle['units']>> = [{ value: 'auto', label: 'Автоматически по данным' }, { value: 'thousands', label: 'Крупнее в 1 000 раз (тыс. м³ → млн м³)' }, { value: 'millions', label: 'Крупнее в 10⁶ раз' }, { value: 'billions', label: 'Крупнее в 10⁹ раз' }]
const PLACES: Opt<NonNullable<AxisStyle['title_place']>> = [{ value: 'end', label: 'У конца оси' }, { value: 'middle', label: 'Вдоль оси' }]
const LABEL_PLACES: Opt<NonNullable<Look['label_position']>> = [
  { value: 'top', label: 'Сверху' }, { value: 'bottom', label: 'Снизу' }, { value: 'left', label: 'Слева' }, { value: 'right', label: 'Справа' },
  { value: 'inside', label: 'Внутри' }, { value: 'center', label: 'По центру' }]
export const DATE_FORMATS = [{ value: 'dd.MM.yyyy', label: '31.12.2025' }, { value: 'MM.yyyy', label: '12.2025' }, { value: 'yyyy', label: '2025' }, { value: 'dd.MM', label: '31.12' }]
const BOLD = [{ value: 'b', label: 'Жирный' }, { value: 'n', label: 'Обычный' }]
const boolOf = (v: string | undefined) => (v === undefined ? undefined : v === 'b')

interface Setter<T> { value: T; set: (patch: Partial<T>) => void }

/** Заголовок, текст, легенда, сетка, рамки и фоны графика. `title` — поле текста заголовка (в конструкторе оно в макете). */
const ANNOTATION_KINDS: { value: Annotation['kind']; label: string }[] = [
  { value: 'hline', label: 'Линия уровня (Y)' }, { value: 'vline', label: 'Вертикальная линия (X)' },
  { value: 'hband', label: 'Полоса по Y' }, { value: 'vband', label: 'Полоса по X' }, { value: 'text', label: 'Подпись' },
]
const NEEDS: Record<Annotation['kind'], (keyof Annotation)[]> = { hline: ['value'], vline: ['value'], hband: ['value', 'to'], vband: ['value', 'to'], text: ['x', 'y', 'text'] }
const complete = (a: Partial<Annotation>) => !!a.kind && NEEDS[a.kind].every(k => String(a[k] ?? '').trim() !== '')

/** Аннотации: линии уровня, полосы и подписи в координатах данных. Неполная строка живёт в панели и в график не попадает. */
function AnnotationFields({ value, set }: { value: Annotation[] | undefined; set: (v: Annotation[] | undefined) => void }) {
  const [rows, setRows] = useState<Partial<Annotation>[]>(value ?? [])
  const sent = useRef(JSON.stringify(value ?? []))
  useEffect(() => {      // изменили снаружи (шаблон, «Сбросить всё»): строки берутся из графика
    if (JSON.stringify(value ?? []) !== sent.current) { sent.current = JSON.stringify(value ?? []); setRows(value ?? []) }
  }, [value])
  const commit = (next: Partial<Annotation>[]) => {
    setRows(next)
    const done = next.filter(complete) as Annotation[]
    sent.current = JSON.stringify(done)
    set(done)
  }
  const edit = (i: number, patch: Partial<Annotation>) => commit(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
  return (
    <FormatGroup title="Аннотации">
      {rows.map((a, i) => (
        <div key={i} className="cs-annotation">
          <Choice label="Вид" value={a.kind} options={ANNOTATION_KINDS} auto="— выберите —" onChange={v => edit(i, { kind: v })} />
          {a.kind && <>
            {(a.kind === 'hline' || a.kind === 'vline' || a.kind === 'hband' || a.kind === 'vband') && (
              <Text label={a.kind.endsWith('band') ? 'От' : 'Значение'} value={a.value} placeholder={a.kind[0] === 'v' ? 'число или дд.мм.гггг' : 'число'} onChange={v => edit(i, { value: v })} />)}
            {(a.kind === 'hband' || a.kind === 'vband') && <Text label="До" value={a.to} placeholder={a.kind === 'vband' ? 'число или дд.мм.гггг' : 'число'} onChange={v => edit(i, { to: v })} />}
            {a.kind === 'text' && <div className="cs-row">
              <Text label="X" value={a.x} placeholder="число или дата" onChange={v => edit(i, { x: v })} />
              <Text label="Y" value={a.y} placeholder="число" onChange={v => edit(i, { y: v })} />
            </div>}
            <Field label="Текст"><textarea value={a.text ?? ''} placeholder={a.kind === 'text' ? 'обязательно' : 'нет'} rows={2} onChange={e => edit(i, { text: e.target.value })} /></Field>
            <div className="cs-row">
              {a.kind !== 'text' && <Color label={a.kind.endsWith('band') ? 'Цвет полосы' : 'Цвет линии'} value={a.color} onChange={v => edit(i, { color: v })} />}
              {a.kind !== 'text' && !a.kind.endsWith('band') && <Num label="Толщина" value={a.width} min={0.5} max={8} step={0.5} onChange={v => edit(i, { width: v })} />}
              {a.kind.endsWith('band') && <Num label="Непрозрачность (0–1)" value={a.opacity} min={0} max={1} step={0.05} onChange={v => edit(i, { opacity: v })} />}
            </div>
            {(a.kind === 'hline' || a.kind === 'vline') && <Choice label="Стиль линии" value={a.dash} options={LINE_STYLES} onChange={v => edit(i, { dash: v })} />}
            <div className="cs-row"><Color label="Цвет текста" value={a.text_color ?? (a.kind === 'text' ? a.color : undefined)} onChange={v => edit(i, { text_color: v })} />
              <Num label="Размер текста" value={a.size} min={6} max={48} onChange={v => edit(i, { size: v })} />
              <Num label="Поворот, °" value={a.rotation} min={-180} max={180} onChange={v => edit(i, { rotation: v })} /></div>
            <Choice label="Шрифт текста" value={a.font} options={FONT_OPTIONS} onChange={v => edit(i, { font: v })} />
            <div className="cs-row"><Flag label="Жирный" value={a.bold} onChange={v => edit(i, { bold: v })} /><Flag label="Курсив" value={a.italic} onChange={v => edit(i, { italic: v })} /></div>
          </>}
          <div className="cs-actions"><button type="button" onClick={() => commit(rows.filter((_, j) => j !== i))}>Удалить</button></div>
        </div>))}
      <div className="cs-actions"><button type="button" disabled={rows.length >= 30} onClick={() => setRows([...rows, {}])}>Добавить аннотацию</button></div>
      <p className="cs-hint">Значения — в единицах осей: основная ось Y и ось X (число или дата дд.мм.гггг). Строка попадает на график, когда заполнена.</p>
    </FormatGroup>
  )
}

/** Цвета по умолчанию для кривых по свежести: те же, что у дат ГДИ (atlas/engine/core/config.py COLORS). */
export const FRESH_DEFAULT = ['#dc3545', '#2563eb', '#169b62', '#ed8b23', '#9955cc', '#149ba5', '#bd548d', '#8c7542']

/** Цвета кривых по свежести сразу для всех графиков: самая свежая — первый цвет, вторая — второй и т. д. */
export function FreshColorsFields({ value, set }: { value: string[] | undefined; set: (v: string[] | undefined) => void }) {
  const on = !!value?.length
  const list = value ?? []
  const put = (i: number, c: string) => set(list.map((x, j) => (j === i ? c : x)))
  return (
    <FormatGroup title="Цвета кривых по свежести">
      <Flag label="Красить кривые по свежести" value={on} onChange={v => set(v ? FRESH_DEFAULT : undefined)}
        title="Самый свежий замер — первый цвет, второй по свежести — второй и так далее, на всех графиках сразу" />
      {on && <>
        {list.map((c, i) => (
          <Field key={i} label={i === 0 ? '1-й (самый свежий)' : `${i + 1}-й по свежести`}>
            <span className="cs-range">
              <input type="color" value={HEX.test(c) ? c : '#888888'} onChange={e => put(i, e.target.value)} />
              <button type="button" className="cs-auto" disabled={list.length <= 1} onClick={() => set(list.filter((_, j) => j !== i))} title="Убрать цвет из списка">убрать</button>
            </span>
          </Field>))}
        <div className="cs-actions">
          <button type="button" disabled={list.length >= 12} onClick={() => set([...list, FRESH_DEFAULT[list.length % FRESH_DEFAULT.length]])}>Добавить цвет</button>
          <button type="button" onClick={() => set(FRESH_DEFAULT)}>Цвета по умолчанию</button>
        </div>
        <p className="cs-hint">Когда кривых больше, чем цветов, цвета повторяются по кругу. Цвет, заданный вручную для отдельной даты, главнее.</p>
      </>}
    </FormatGroup>
  )
}

export function ChartStyleFields({ value: st, set, title, fresh, heat, strips, segments, tableWells }: Setter<ChartStyle> & { title?: ReactNode; fresh?: boolean; heat?: boolean; strips?: boolean; segments?: boolean; tableWells?: boolean }) {
  return (
    <>
      {tableWells && <FormatGroup title="Таблица под графиком">
        <Choice label="В ячейках" value={st.table_cells} auto="число скважин"
          options={[{ value: 'count', label: 'Число скважин' }, { value: 'wells', label: 'Номера скважин' }]} onChange={v => set({ table_cells: v })} />
      </FormatGroup>}
      {heat && <HeatFields value={st} set={set} />}
      {strips && <StripFields value={st} set={set} />}
      {segments && <SegmentFields value={st} set={set} />}
      {fresh && <FreshColorsFields value={st.fresh_colors} set={v => set({ fresh_colors: v })} />}
      <FormatGroup title="Заголовок">
        <Flag label="Показывать заголовок" value={st.title_visible !== false} onChange={v => set({ title_visible: v })} />
        {title}
        <RichField label="Подзаголовок" value={st.subtitle} placeholder="нет" onChange={v => set({ subtitle: v || undefined })} />
        <Choice label="Шрифт" value={st.title_font} options={FONT_OPTIONS} onChange={v => set({ title_font: v })} auto="как у графика" />
        <div className="cs-row">
          <Num label="Размер" value={st.title_size} min={6} max={48} onChange={v => set({ title_size: v })} />
          <Choice label="Начертание" value={st.title_bold === undefined ? undefined : st.title_bold ? 'b' : 'n'} options={BOLD} onChange={v => set({ title_bold: boolOf(v) })} />
        </div>
        <Choice label="Выравнивание" value={st.title_align} options={ALIGNS} onChange={v => set({ title_align: v })} />
        <Color label="Цвет" value={st.title_color} onChange={v => set({ title_color: v })} />
        {st.subtitle && <Num label="Размер подзаголовка" value={st.subtitle_size} min={6} max={48} onChange={v => set({ subtitle_size: v })} />}
      </FormatGroup>
      <FormatGroup title="Текст графика">
        <Choice label="Шрифт" value={st.font} options={FONT_OPTIONS} onChange={v => set({ font: v })} />
        <Color label="Цвет текста" value={st.text_color} onChange={v => set({ text_color: v })} />
        <p className="cs-hint">Шрифт и цвет действуют на заголовок, оси и легенду, если для них не заданы свои.</p>
        <Flag label="Разделять числа по разрядам" value={st.group_digits !== false} onChange={v => set({ group_digits: v ? undefined : false })}
          title="80 000 вместо 80000: подписи осей, значения на графике, таблицы под графиком — в файлах PNG, SVG, PDF, Word и XLSX" />
      </FormatGroup>
      <FormatGroup title="Легенда">
        <Choice label="Положение" value={st.legend} options={LEGENDS} onChange={v => set({ legend: v })} auto="авто (снизу)" />
        <Choice label="Шрифт" value={st.legend_font} options={FONT_OPTIONS} onChange={v => set({ legend_font: v })} auto="как у графика" />
        <div className="cs-row">
          <Num label="Размер" value={st.legend_size} min={5} max={30} onChange={v => set({ legend_size: v })} />
          <Num label="Колонок" value={st.legend_columns} min={1} max={12} onChange={v => set({ legend_columns: v })} />
        </div>
        <Flag label="Рамка легенды" value={st.legend_border} onChange={v => set({ legend_border: v || undefined })} />
        <Color label="Фон легенды" value={st.legend_background} onChange={v => set({ legend_background: v })} />
      </FormatGroup>
      <FormatGroup title="Сетка">
        <Choice label="Сетка" value={st.grid} options={GRIDS} onChange={v => set({ grid: v })} />
        <Color label="Цвет сетки" value={st.grid_color} onChange={v => set({ grid_color: v })} />
        <div className="cs-row">
          <Num label="Толщина" value={st.grid_width} min={0.2} max={4} step={0.1} onChange={v => set({ grid_width: v })} />
          <Choice label="Штрих" value={st.grid_dash} options={LINE_STYLES} onChange={v => set({ grid_dash: v })} />
        </div>
        <Choice label="Дополнительная сетка" value={st.minor_grid} options={[{ value: 'show', label: 'Показать' }, { value: 'hide', label: 'Скрыть' }]} onChange={v => set({ minor_grid: v })} />
        {st.minor_grid === 'show' && <>
          <Color label="Цвет" value={st.minor_grid_color} onChange={v => set({ minor_grid_color: v })} />
          <div className="cs-row">
            <Num label="Толщина" value={st.minor_grid_width} min={0.2} max={4} step={0.1} onChange={v => set({ minor_grid_width: v })} />
            <Choice label="Штрих" value={st.minor_grid_dash} options={LINE_STYLES} onChange={v => set({ minor_grid_dash: v })} />
          </div>
          <p className="cs-hint">Дополнительная сетка идёт по дополнительным делениям оси (шаг задаётся у оси).</p>
        </>}
      </FormatGroup>
      <FormatGroup title="Фон и рамки">
        <Color label="Фон графика" value={st.background} onChange={v => set({ background: v })} />
        <div className="cs-row">
          <Color label="Рамка графика" value={st.border_color} onChange={v => set({ border_color: v })} />
          <Num label="Толщина" value={st.border_width} min={0.2} max={6} step={0.2} onChange={v => set({ border_width: v })} />
        </div>
        <Color label="Фон области построения" value={st.plot_background} onChange={v => set({ plot_background: v })} />
        <div className="cs-row">
          <Color label="Рамка области" value={st.plot_border_color} onChange={v => set({ plot_border_color: v })} />
          <Num label="Толщина" value={st.plot_border_width} min={0.2} max={6} step={0.2} onChange={v => set({ plot_border_width: v })} />
        </div>
      </FormatGroup>
      <AnnotationFields value={st.annotations} set={v => set({ annotations: v })} />
    </>
  )
}

/** Подбор пределов шкалы: авто (программа решает, от нуля или нет), авто от нуля, по данным. Ручные границы и шаг сильнее. */
export const FITS: Opt<NonNullable<AxisFormat['fit']>> = [
  { value: 'auto', label: 'Авто' }, { value: 'zero', label: 'Авто от нуля' }, { value: 'data', label: 'По данным (без нуля)' }]
/** Выбор режима подбора — один для панели «Формат», конструктора и «Любого графика»; старый флажок «с нуля» читается как «от нуля». */
const DATA_FITS: typeof FITS = [
  { value: 'auto', label: 'Авто (круглые пределы)' },
  { value: 'data-zero', label: 'По реальным данным от нуля' },
  { value: 'data-exact', label: 'По реальным данным' },
]

export function FitChoice({ label = 'Подбор пределов', value, fromZero, across, onChange }: {
  label?: string; value: AxisFormat['fit']; fromZero?: boolean; across?: boolean; onChange: (v: AxisFormat['fit']) => void
}) {
  const selected = value ?? (fromZero ? 'zero' : undefined)
  const options = across ? FITS : [...DATA_FITS, ...FITS.filter(item => item.value !== 'auto' && item.value === selected)]
  return <Choice label={label} value={selected} options={options} auto="как в разделе" onChange={onChange} />
}

/** Шкала оси: границы, шаг, режим подбора, логарифм, обратное направление. Общее поле «Формат» и окна оси конструктора; пусто — авто.
 *  ``axis`` — шкала показанного графика: под полями видно, какие пределы подобраны и почему, и подсказка о выбросе. */
export type ScaleFormat = Pick<AxisFormat, 'min' | 'max' | 'step' | 'minor_step' | 'calendar_step_n' | 'calendar_minor_step_n' | 'step_unit' | 'minor_step_unit' | 'log' | 'inverse' | 'from_zero' | 'fit'>
const CALENDAR_UNITS = [
  ['day', 'день'], ['week', 'неделя'], ['month', 'месяц'], ['year', 'год'],
] as const

function CalendarStepField({ label, value, unit = 'month', onChange }: {
  label: string; value?: string; unit?: AxisFormat['step_unit']; onChange: (value: string, unit: NonNullable<AxisFormat['step_unit']>) => void
}) {
  const [error, setError] = useState(false)
  return <div className="cs-row">
    <Commit label={label} value={value} placeholder="авто" onChange={v => {
      const bad = parseStep(v, unit) === 'bad'
      setError(bad)
      if (!bad) onChange(v, unit)
    }} />
    <label>Единица
      <select value={unit} aria-label={'Единица — ' + label} onChange={e => onChange(value ?? '', e.target.value as typeof unit)}>
        {CALENDAR_UNITS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
      </select>
    </label>
    {error && <span role="alert">Введите целое число больше нуля.</span>}
  </div>
}

export function AxisScaleFields({ id, value: f, set, time, inverseBase, axis }: { id: string; value: ScaleFormat; set: (patch: ScaleFormat) => void; time?: boolean; inverseBase?: boolean; axis?: Axis | null }) {
  const hint = time ? '' : fitHint(axis, id === 'x')
  const outlier = time ? undefined : axis?.auto?.hints?.find(h => h.kind === 'outlier')
  return (
    <FormatGroup title="Шкала">
      <div className="cs-row">
        <Commit key={id + 'min'} label="Минимум" value={f.min} placeholder={time ? 'авто (дата)' : 'авто'} onChange={v => set({ min: v })} />
        <Commit key={id + 'max'} label="Максимум" value={f.max} placeholder={time ? 'авто (дата)' : 'авто'} onChange={v => set({ max: v })} />
      </div>
      {time
        ? <>
          <CalendarStepField key={id + 'date-step'} label="Шаг основных делений" value={f.calendar_step_n} unit={f.step_unit}
            onChange={(calendar_step_n, step_unit) => set({ calendar_step_n, step_unit })} />
          <CalendarStepField key={id + 'date-minor'} label="Шаг дополнительных делений" value={f.calendar_minor_step_n} unit={f.minor_step_unit}
            onChange={(calendar_minor_step_n, minor_step_unit) => set({ calendar_minor_step_n, minor_step_unit })} />
        </>
        : <>
          <Commit key={id + 'step'} label="Шаг основных делений" value={f.step} placeholder="авто" onChange={v => set({ step: v })} />
          <Commit key={id + 'minor'} label="Шаг дополнительных делений" value={f.minor_step} placeholder="авто" onChange={v => set({ minor_step: v })} />
          <FitChoice across={id === 'x'} value={f.fit} fromZero={f.from_zero} onChange={v => set({ fit: v, from_zero: undefined })} />
          {hint && <p className="cs-hint" data-fit-hint>{hint}</p>}
          {outlier && <p className="cs-hint" data-fit-outlier>
            {outlierText(outlier)}{' '}
            <button type="button" onClick={() => set({ min: boundText(outlier.min), max: boundText(outlier.max) })}
              title="Пределы станут ручными: точки за ними уйдут за край поля. Вернуть — очистить поля «Минимум» и «Максимум».">
              Задать пределы {boundText(outlier.min)}…{boundText(outlier.max)}</button>
          </p>}
        </>}
      {!time && <Flag label="Логарифмическая шкала" value={f.log} onChange={v => set({ log: v })} title="Только для положительных значений" />}
      <Flag label="Обратное направление" value={effectiveInverse(inverseBase, f.inverse)} onChange={v => set({ inverse: v })} />
    </FormatGroup>
  )
}

/** Оформление оси: линия, деления, подписи, единицы, название. Границы и шаг — у вызывающего (в конструкторе — свои поля). */
export function AxisStyleFields({ value: f, set, time, categories, surface }: Setter<Omit<AxisStyle, 'minor_step' | 'cross'> & { color?: string }> & { time?: boolean; categories?: string[]; surface?: boolean }) {
  const rename = (name: string, text: string) => {
    const next = { ...(f.category_names ?? {}) }
    if (text) next[name] = text; else delete next[name]
    set({ category_names: Object.keys(next).length ? next : undefined })
  }
  return (
    <>
      {categories && categories.length > 0 && <FormatGroup title="Подписи категорий">
        <Num label="Перенос строки, знаков в строке" value={f.category_wrap} min={0} max={80} onChange={v => set({ category_wrap: v || undefined })} />
        {categories.slice(0, MAX_RENAMED).map(name => (
          <Commit key={name} label={name} value={f.category_names?.[name]} placeholder={name} onChange={v => rename(name, v)} />))}
      </FormatGroup>}
      <FormatGroup title="Линия и деления">
        <Color label="Цвет оси и подписей" value={f.color} onChange={v => set({ color: v })} />
        <Flag label="Показывать линию оси" value={f.line} onChange={v => set({ line: v })} />
        {!time && <Flag label="Числа без минуса (положительные)" value={f.positive} onChange={v => set({ positive: v })} title="Только вид подписей и подсказок: данные не меняются (уровень жидкости ниже моря)" />}
        <div className="cs-row">
          <Color label="Цвет линии" value={f.line_color} onChange={v => set({ line_color: v })} />
          <Num label="Толщина" value={f.line_width} min={0.2} max={6} step={0.2} onChange={v => set({ line_width: v })} />
        </div>
        <div className="cs-row">
          <Choice label="Основные деления" value={f.ticks} options={TICKS} onChange={v => set({ ticks: v })} />
          <Choice label="Дополнительные" value={f.minor_ticks} options={TICKS} onChange={v => set({ minor_ticks: v })} />
        </div>
      </FormatGroup>
      <FormatGroup title="Подписи делений">
        {time
          ? <Choice label="Формат даты" value={f.date_format} options={DATE_FORMATS} onChange={v => set({ date_format: v })} />
          : <div className="cs-row">
              <Num label="Знаков после запятой" value={f.decimals} min={0} max={8} onChange={v => set({ decimals: v })} />
              <Choice label="Единицы" value={f.units} options={UNITS} onChange={v => set({ units: v })} auto="как есть" />
            </div>}
        <Choice label="Шрифт" value={f.font} options={FONT_OPTIONS} onChange={v => set({ font: v })} auto="как у графика" />
        <div className="cs-row">
          <Num label="Размер" value={f.tick_size} min={5} max={30} onChange={v => set({ tick_size: v })} />
          <Num label="Поворот, °" value={f.label_rotate} min={-90} max={90} onChange={v => set({ label_rotate: v })} />
        </div>
        <div className="cs-row">
          <Flag label="Жирный" value={f.tick_bold} onChange={v => set({ tick_bold: v || undefined })} />
          <Flag label="Курсив" value={f.tick_italic} onChange={v => set({ tick_italic: v || undefined })} />
        </div>
      </FormatGroup>
      <FormatGroup title="Название оси">
        <Flag label="Показывать название оси" value={f.title_visible !== false} onChange={v => set({ title_visible: v })} />
        <div className="cs-row">
          <Num label="Размер" value={f.title_size} min={5} max={30} onChange={v => set({ title_size: v })} />
          {!surface && <Choice label="Положение" value={f.title_place} options={PLACES} onChange={v => set({ title_place: v })} />}
        </div>
        <div className="cs-row">
          <Flag label="Жирный" value={f.title_bold} onChange={v => set({ title_bold: v || undefined })} />
          <Flag label="Курсив" value={f.title_italic} onChange={v => set({ title_italic: v || undefined })} />
        </div>
      </FormatGroup>
      {surface && (['pressure', 'level'] as const).map(part => {
        const key = `surface_${part}` as const
        const pressure = part === 'pressure'
        return <FormatGroup key={part} title={pressure ? 'Подпись давления' : 'Подпись уровня жидкости'}>
          <Color label="Цвет чисел делений (авто — цвет полуоси)" value={f[`${key}_tick_color`]} onChange={v => set({ [`${key}_tick_color`]: v })} />
          <Color label="Цвет полуоси (авто — цвет ряда)" value={f[`${key}_line_color`]} onChange={v => set({ [`${key}_line_color`]: v })} />
          <Flag label="Показывать подпись" value={f[`${key}_visible`] !== false} onChange={v => set({ [`${key}_visible`]: v })} />
          <Commit label="Текст" value={f[`${key}_title`]} placeholder={pressure ? 'Давление Ризб / Руст, кгс/см²' : 'Уровень жидкости, м'} onChange={v => set({ [`${key}_title`]: v || undefined })} />
          <Choice label="Шрифт" value={f[`${key}_font`]} options={FONT_OPTIONS} onChange={v => set({ [`${key}_font`]: v })} auto="как у оси" />
          <div className="cs-row">
            <Num label="Размер" value={f[`${key}_size`]} min={5} max={30} onChange={v => set({ [`${key}_size`]: v })} />
            <Num label="Поворот, °" value={f[`${key}_rotation`]} min={-180} max={180} onChange={v => set({ [`${key}_rotation`]: v })} />
            <Color label="Цвет" value={f[`${key}_color`]} onChange={v => set({ [`${key}_color`]: v })} />
          </div>
          <div className="cs-row">
            <Flag label="Жирный" value={f[`${key}_bold`]} onChange={v => set({ [`${key}_bold`]: v })} />
            <Flag label="Курсив" value={f[`${key}_italic`]} onChange={v => set({ [`${key}_italic`]: v })} />
          </div>
        </FormatGroup>
      })}
    </>
  )
}

/** Дополнения к виду ряда (модель v2): граница маркера, полый маркер, подписи данных, имя в легенде. */
const HATCHES: { value: NonNullable<Look['hatch']>; label: string }[] = [
  { value: 'diag', label: 'Диагональная ///' }, { value: 'back', label: 'Обратная \\\\' }, { value: 'cross', label: 'Косая сетка' },
  { value: 'grid', label: 'Клетка' }, { value: 'dots', label: 'Точки' }, { value: 'horizontal', label: 'Горизонтальная' }, { value: 'vertical', label: 'Вертикальная' },
]

const TRENDS: { value: NonNullable<Look['trend']>; label: string }[] = [
  { value: 'linear', label: 'Линейная' }, { value: 'poly', label: 'Полиномиальная' }, { value: 'log', label: 'Логарифмическая' },
  { value: 'power', label: 'Степенная' }, { value: 'exp', label: 'Экспоненциальная' }, { value: 'moving', label: 'Скользящее среднее' },
]

const LIST_LIMIT = 300

/** Выбор точек, у которых показана подпись данных: «все», «ни одной», список с флажками и выбор щелчком по графику. */
function LabelPoints({ look, set, points }: { look: Look; set: (p: Partial<Look>) => void; points: string[] }) {
  const picking = usePicking()
  const [find, setFind] = useState('')
  const shown = look.label_pick ? new Set(look.label_pick) : null
  const count = shown ? points.filter(k => shown.has(k)).length : points.length
  const list = points.filter(k => !find || pointText(k).toLowerCase().includes(find.toLowerCase()))
  const flip = (k: string, on: boolean) => {
    const now = look.label_pick ?? points
    const next = on ? [...now, k] : now.filter(x => x !== k)
    set({ label_pick: next.length >= points.length ? undefined : next })
  }
  return (
    <FormatGroup title="Подписи у точек">
      <p className="cs-hint">Подписано точек: {count} из {points.length}. Ручной выбор главнее общего переключателя.</p>
      <div className="cs-actions">
        <button type="button" onClick={() => set({ label_pick: undefined })} disabled={!look.label_pick}>У всех</button>
        <button type="button" onClick={() => set({ label_pick: [] })} disabled={look.label_pick?.length === 0}>Ни у одной</button>
        <button type="button" aria-pressed={picking} onClick={() => labelPicker.set(!picking)}
          title="Пока включено, щелчок по точке на графике показывает или убирает её подпись">{picking ? 'Выбор щелчком: включён' : 'Выбрать щелчком по графику'}</button>
      </div>
      {points.length > 1 && <details>
        <summary>Список точек</summary>
        <input value={find} placeholder="Найти точку" aria-label="Найти точку" onChange={e => setFind(e.target.value)} />
        <div className="cs-pointlist" style={{ maxHeight: 180, overflow: 'auto' }}>
          {list.slice(0, LIST_LIMIT).map(k => (
            <label key={k} className="cs-flag"><input type="checkbox" checked={!shown || shown.has(k)} onChange={e => flip(k, e.target.checked)} /> {pointText(k)}</label>))}
          {list.length > LIST_LIMIT && <p className="cs-hint">Показаны первые {LIST_LIMIT} из {list.length}: уточните поиск.</p>}
        </div>
      </details>}
    </FormatGroup>
  )
}

export function SeriesExtraFields({ value: look, set, marker, labels, trend = false, hatch = false, points }: Setter<Look> & { marker: boolean; labels: boolean; trend?: boolean; hatch?: boolean; points?: string[] }) {
  return (
    <>
      {marker && <FormatGroup title="Маркер: граница">
        <Flag label="Полый маркер" value={look.hollow} onChange={v => set({ hollow: v })} />
        <div className="cs-row">
          <Color label="Цвет границы" value={look.marker_border} onChange={v => set({ marker_border: v })} />
          <Num label="Толщина" value={look.marker_border_width} min={0} max={6} step={0.2} onChange={v => set({ marker_border_width: v })} />
        </div>
      </FormatGroup>}
      {labels && <FormatGroup title="Подписи данных">
        <Flag label="Показывать подписи значений" value={look.valueLabels} onChange={v => set({ valueLabels: v })} />
        {look.valueLabels && <>
          <Choice label="Положение" value={look.label_position} options={LABEL_PLACES} onChange={v => set({ label_position: v })} />
          <div className="cs-row">
            <Num label="Знаков" value={look.label_decimals} min={0} max={8} onChange={v => set({ label_decimals: v })} />
            <Num label="Размер" value={look.label_size} min={5} max={30} onChange={v => set({ label_size: v })} />
          </div>
          {points && points.length > 0 && <LabelPoints look={look} set={set} points={points} />}
          <Num label="Угол, °" value={look.label_angle} min={-90} max={90} unit="°" onChange={v => set({ label_angle: v })} />
          <div className="cs-actions">
            <button type="button" onClick={() => set({ label_angle: 0 })}>Горизонтально</button>
            <button type="button" onClick={() => set({ label_angle: 90 })}>Вертикально</button>
            <button type="button" onClick={() => set({ label_angle: undefined })} disabled={look.label_angle === undefined}>Авто</button>
          </div>
        </>}
      </FormatGroup>}
      {hatch && <FormatGroup title="Штриховка">
        <Choice label="Рисунок" value={look.hatch} options={HATCHES} auto="нет" onChange={v => set({ hatch: v })} />
        {look.hatch && <Color label="Цвет штриха" value={look.hatch_color} onChange={v => set({ hatch_color: v })} />}
        <p className="cs-hint">Столбцы различаются рисунком, а не только цветом: график читается на чёрно-белой печати.</p>
      </FormatGroup>}
      {trend && <FormatGroup title="Погрешность">
        <Choice label="Задание" value={look.err_mode} options={[{ value: 'percent', label: 'В процентах от значения' }, { value: 'abs', label: 'Абсолютное значение' }]}
          auto="в процентах" onChange={v => set({ err_mode: v })} />
        <Num label={look.err_mode === 'abs' ? 'Величина ±' : 'Величина ±, %'} value={look.err_value} min={0} max={1e9} step={look.err_mode === 'abs' ? 1 : 0.5}
          onChange={v => set({ err_value: v })} />
        {!!look.err_value && <Choice label="Вид" value={look.err_style} options={[{ value: 'bars', label: 'Усы у каждой точки' }, { value: 'band', label: 'Две граничные линии' }]}
          auto="усы" onChange={v => set({ err_style: v })} />}
        <p className="cs-hint">Интервал задаёт инженер вручную: от каждой точки откладывается указанная величина вверх и вниз.</p>
      </FormatGroup>}
      {trend && <FormatGroup title="Линия тренда">
        <Choice label="Вид" value={look.trend} options={TRENDS} auto="нет" onChange={v => set({ trend: v })} />
        {look.trend === 'poly' && <Num label="Степень" value={look.trend_order} min={2} max={6} onChange={v => set({ trend_order: v })} />}
        {look.trend === 'moving' && <Num label="Период, точек" value={look.trend_period} min={2} max={60} onChange={v => set({ trend_period: v })} />}
        {look.trend && <>
          <div className="cs-row">
            <Color label="Цвет" value={look.trend_color} onChange={v => set({ trend_color: v })} />
            <Num label="Толщина" value={look.trend_width} min={0.5} max={12} step={0.5} onChange={v => set({ trend_width: v })} />
          </div>
          <Flag label="Уравнение и R² в подписи" value={look.trend_label} onChange={v => set({ trend_label: v })} />
          <p className="cs-hint">R² считается по самому ряду. Логарифм требует x &gt; 0, степень и экспонента — x и y &gt; 0.</p>
        </>}
      </FormatGroup>}
      <FormatGroup title="Легенда">
        <RichField label="Имя в легенде" value={look.legend_name} placeholder="как у ряда" onChange={v => set({ legend_name: v || undefined })} />
      </FormatGroup>
    </>
  )
}

/** Тепловая карта: схема и пределы шкалы, числа в ячейках, текст «нет данных», шкала цвета. Те же поля на экране и в файле (atlas/chart_style.py: heat_*). */
export function HeatFields({ value: st, set }: Setter<ChartStyle>) {
  return (
    <FormatGroup title="Тепловая карта">
      <Choice label="Цветовая шкала" value={st.heat_scale} options={HEAT_SCALES.map(v => ({ value: v, label: HEAT_LABELS[v] }))} onChange={v => set({ heat_scale: v })} auto="оранжевая" />
      <Flag label="Развернуть шкалу" value={st.heat_reverse} onChange={v => set({ heat_reverse: v || undefined })} />
      <div className="cs-row">
        <Num label="Минимум шкалы" value={st.heat_min} min={-1e9} max={1e9} step={1} onChange={v => set({ heat_min: v })} />
        <Num label="Максимум шкалы" value={st.heat_max} min={-1e9} max={1e9} step={1} onChange={v => set({ heat_max: v })} />
      </div>
      <Choice label="Порядок строк" value={st.heat_sort} auto="как в данных"
        options={[{ value: 'sum', label: 'По сумме значений (больше — выше)' }, { value: 'name', label: 'По названию' }]} onChange={v => set({ heat_sort: v })} />
      <Choice label="Итоги" value={st.heat_totals} auto="нет"
        options={[{ value: 'rows', label: 'По строкам (справа)' }, { value: 'cols', label: 'По столбцам (снизу)' }, { value: 'both', label: 'И те и другие' }]}
        onChange={v => set({ heat_totals: v })} />
      {st.heat_totals && <Choice label="Вид итога" value={st.heat_total} auto="сумма" options={[{ value: 'mean', label: 'Среднее' }]} onChange={v => set({ heat_total: v })} />}
      <Flag label="Числа в ячейках" value={st.heat_values !== false} onChange={v => set({ heat_values: v ? undefined : false })} />
      <Num label="Размер чисел в ячейках" value={st.heat_cell_size} min={5} max={30} onChange={v => set({ heat_cell_size: v })} />
      <Text label="Текст «нет данных»" value={st.heat_missing} placeholder="как у графика" onChange={v => set({ heat_missing: v || undefined })} />
      <Choice label="Шкала цвета" value={st.heat_bar} options={[{ value: 'right', label: 'Справа' }, { value: 'bottom', label: 'Снизу' }, { value: 'hide', label: 'Скрыть' }]}
        onChange={v => set({ heat_bar: v })} auto="авто" />
    </FormatGroup>
  )
}

/** Полосы «скважины × сезоны»: плиток в строке, порядок, число сезонов, легенда, текст и цвет «нет». Те же поля на экране и в файле (strip_*). */
export function StripFields({ value: st, set }: Setter<ChartStyle>) {
  return (
    <FormatGroup title="Полосы скважин">
      <Num label="Плиток в строке" value={st.strip_per_row} min={3} max={30} onChange={v => set({ strip_per_row: v })} />
      <Choice label="Порядок плиток" value={st.strip_order} auto="как в данных"
        options={[{ value: 'count', label: 'По числу сезонов (больше — раньше)' }, { value: 'number', label: 'По номеру скважины' }]} onChange={v => set({ strip_order: v })} />
      <Flag label="Число сезонов справа от плитки" value={st.strip_counts !== false} onChange={v => set({ strip_counts: v ? undefined : false })} />
      <Flag label="Легенда под плитками" value={st.strip_legend !== false} onChange={v => set({ strip_legend: v ? undefined : false })} />
      <Text label="Текст «нет ревизии»" value={st.strip_missing} placeholder="как у графика" onChange={v => set({ strip_missing: v || undefined })} />
      <Color label="Цвет квадрата «нет»" value={st.strip_empty_color} onChange={v => set({ strip_empty_color: v })} />
    </FormatGroup>
  )
}

/** Столбцы со стопкой и числами в сегментах (классы производительности): порог узкого сегмента, вид выноски, размер чисел. Те же поля на экране и в файле (segment_*). */
export function SegmentFields({ value: st, set }: Setter<ChartStyle>) {
  return (
    <FormatGroup title="Числа в сегментах">
      <Num label="Узкий сегмент: меньше, % высоты стопки" value={st.segment_narrow} min={1} max={30} step={0.5} onChange={v => set({ segment_narrow: v })} />
      <Choice label="Подпись узкого сегмента" value={st.segment_callouts} auto="как у графика"
        options={[{ value: 'box', label: 'Выноска в рамке' }, { value: 'dot', label: 'Точки по числу' }]} onChange={v => set({ segment_callouts: v })} />
      <Num label="Размер чисел" value={st.segment_text_size} min={5} max={30} onChange={v => set({ segment_text_size: v })} />
    </FormatGroup>
  )
}
