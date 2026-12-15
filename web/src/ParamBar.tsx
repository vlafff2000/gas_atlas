import { matchTerms } from './workflow'
import { studyGroup } from './studySpaces'
import { PeriodDate, isEndParam } from './PeriodDate'
import { Fragment, useEffect, useRef, useState } from 'react'
import { Icon } from './Icon'
import { groupSections } from './paramSections'
import { api, type ModuleSpec, type Param, type Params } from './api'
import { MultiSelect } from './MultiSelect'
import { WellStepper } from './WellStepper'
import { wellPresets } from './api_wells'
import { openFilePicker } from './FilePicker'
import { paramsCollapsed, usePref } from './chartPrefs'
import { classicMenu } from './menuPrefs'
import { formatDate } from './format'
import { WellFilter, filterSummary } from './WellFilter'
import type { WellFilter as Filter } from './api_wells'

interface Props {
  spec: ModuleSpec
  project: string
  panel: number
  values: Params
  onChange: (values: Params) => void
  revision?: number          // ревизия проекта: после её смены списки скважин и групп фильтра берутся заново
}

const isWellsParam = (p: Param) => /(^|_)wells$/.test(p.name)      // пресеты скважин проекта — в списке «Скважины» любой вкладки
const same = (a: string[], b: string[]) => a.length === b.length && a.every((v, i) => v === b[i])

/** Выбор по умолчанию из вариантов: 'all' | 'first:N' | 'last:N'. */
function autoPick(rule: string, options: string[]): string[] {
  const [kind, n] = rule.split(':')
  if (kind === 'first') return options.slice(0, Number(n))
  if (kind === 'last') return options.slice(-Number(n))
  return [...options]
}

export function paramVisible(p: Param, values: Params) {
  if (!p.show_if) return true
  const conditions = Array.isArray(p.show_if) ? p.show_if : [p.show_if]
  return conditions.some(condition => Object.entries(condition).every(([k, v]) =>
    Array.isArray(v) ? v.includes(values[k]) : values[k] === v))
}

/** Одна строка-сводка свёрнутой панели: «№ 31, 45, 540 · Отбор · 2023-2024 – 2025-2026 · Q / дата». */
export function paramSummary(params: Param[], values: Params, options: Record<string, string[] | undefined>): string[] {
  const out: string[] = []
  for (const p of params) {
    if (p.chart_kind || p.kind === 'json' || !paramVisible(p, values)) continue
    const v = values[p.name]
    if (p.kind === 'multi') {
      const list = (v as string[] | undefined) ?? []
      const all = options[p.name] ?? p.options.map(o => String(o.value))
      const name = p.label.toLowerCase()
      if (!list.length) out.push(`${p.label}: ${p.empty}`)
      else if (all.length > 1 && list.length === all.length) out.push(`${p.label}: все (${all.length})`)
      else if (list.length <= 3) out.push(list.map(x => p.prefix + (p.options.find(o => String(o.value) === x)?.label ?? x)).join(', '))
      else out.push(`${name[0].toUpperCase() + name.slice(1)}: ${list.length}${all.length ? ' из ' + all.length : ''}`)
    } else if (p.kind === 'choice') {
      const o = p.options.find(o => o.value === v)
      if (o) out.push(o.label)
      else if (p.dynamic && v) out.push(p.prefix + String(v))
    } else if (p.kind === 'boolean') {
      if (v) out.push(p.label)
    } else if (p.kind === 'date') {
      if (v) out.push(`${p.label} ${formatDate(String(v))}`)
    } else if (p.kind === 'text') {
      if (v) out.push(p.label)
    } else if (p.kind === 'file') {
      if (v) out.push(`${p.label}: ${baseName(String(v))}`)
    } else if (p.kind === 'map') {
      const n = Object.keys((v as Record<string, number> | undefined) ?? {}).length
      if (n) out.push(`${p.label}: ${n}`)
    } else if (v !== null && v !== undefined && v !== '') {
      out.push(`${p.label} ${String(v).replace('.', ',')}${p.unit ? ' ' + p.unit : ''}`)
    }
  }
  return out
}

export function ParamBar({ spec, project, panel, values, onChange, revision = 0 }: Props) {
  const [options, setOptions] = useState<Record<string, string[]>>({})
  const [dynamic, setDynamic] = useState<Record<string, string[] | undefined>>({})
  // параметр с requires_dataset показываем, только если набор данных есть в проекте (проверяем тем же списком значений)
  const [hasData, setHasData] = useState<Record<string, boolean>>({})
  const classic = usePref(classicMenu)
  const collapsed = usePref(paramsCollapsed) ?? (!classic && ['response', 'production', 'gdi', 'seasonal', 'seasonal_groups'].includes(spec.id))
  const latest = useRef(values)
  latest.current = values
  const filterKey = JSON.stringify(values.well_filter ?? null)      // у другой вкладки — другой фильтр и другие списки

  useEffect(() => {
    let alive = true
    setOptions({})
    setHasData({})
    for (const p of spec.params) {
      if (p.requires_dataset) {
        api.options(project, p.requires_dataset, 'well', latest.current.well_filter)
          .then(list => { if (alive) setHasData(h => ({ ...h, [p.name]: list.length > 0 })) })
          .catch(() => { if (alive) setHasData(h => ({ ...h, [p.name]: false })) })
      }
      if (!p.source || p.dynamic) continue
      api.options(project, p.source.dataset, p.source.column, latest.current.well_filter)
        .then(list => { if (alive) setOptions(o => ({ ...o, [p.name]: list })) })
        .catch(() => { if (alive) setOptions(o => ({ ...o, [p.name]: [] })) })
    }
    return () => { alive = false }
  }, [spec, project, filterKey])

  // Несколько вызовов в одном такте (автовыбор нескольких списков) складываются, а не затирают друг друга.
  const set = (name: string, value: unknown) => {
    latest.current = { ...latest.current, [name]: value }
    onChange(latest.current)
  }

  const [unfolded, setUnfolded] = useState<Record<string, boolean>>({})
  const sections = groupSections(spec.params.filter(p => !(p.chart_kind || p.kind === 'json' || !paramVisible(p, values))
    && !(p.requires_dataset && hasData[p.name] !== true)))

  const summary = [filterSummary(values.well_filter as Filter | null), ...paramSummary(spec.params, values, { ...options, ...dynamic })].filter(Boolean)
  const setFilter = (v: Filter | null) => set('well_filter', v)
  // фильтр стоит в разделе со списком «Скважины» (иначе — в первом разделе), рядом с ним
  const isWells = isWellsParam
  const home = Math.max(0, sections.findIndex(([, ps]) => ps.some(isWells)))
  const before = sections[home]?.[1].find(isWells)      // перед этим списком стоит фильтр; нет такого — в начале раздела
  const [query, setQuery] = useState('')
  const many = sections.reduce((n, [,ps]) => n + ps.length, 0) > 7
  const filter = many ? query.trim() : ''
  const matches = matchTerms(filter)
  const hits = sections.map(([title, ps], index) => !filter || matches(title)
    || (index === home && matches('Фильтр скважин'))
    || ps.some(p => matches([title, p.label, p.unit, ...(p.options ?? []).map(o => o.label)].join(' '))))
  const filterField = <WellFilter project={project} revision={revision} value={values.well_filter as Filter | null} onChange={setFilter} />
  return (
    <div className={'param-bar' + (collapsed ? ' collapsed' : '')}>
      <button type="button" className="param-summary" aria-expanded={!collapsed} onClick={() => paramsCollapsed.set(!collapsed)}
        title={collapsed ? 'Изменить параметры · ' + summary.join(' · ') : 'Свернуть параметры в одну строку'}>
        <Icon name={collapsed ? 'chevron-right' : 'chevron-down'} />
        <span className="param-summary-label">Параметры</span>
        {collapsed && <span className="param-summary-text">{summary.join(' · ')}</span>}
        <span className="param-summary-action">{collapsed ? 'Изменить' : 'Свернуть'}</span>
      </button>
      {/* свёрнутые поля остаются на странице: списки сами подбирают варианты по умолчанию */}
      <div className="param-sections" hidden={collapsed}>
      {many && <div className="param-search">
        <input type="search" value={query} onChange={e => setQuery(e.target.value)}
          aria-label="Найти параметр" placeholder="Найти параметр…" />
        {filter && <><span role="status">{hits.some(Boolean) ? 'Разделов найдено ' + hits.filter(Boolean).length : 'Параметр не найден'}</span>
          <button type="button" className="quiet small" onClick={() => setQuery('')}>Показать все параметры</button></>}
      </div>}
      {sections.length === 0 && (
        <fieldset className="param-section" aria-label="Фильтр скважин"><span className="param-title" aria-hidden="true">Выбор данных</span>
          <div className="param-fields">{filterField}</div></fieldset>
      )}
      {sections.map(([title, params], at) => {
        const folding = spec.group === studyGroup && !!title && at !== home && at !== 0
        const expanded = !!filter || !folding || !!unfolded[title]
        return (
        <fieldset key={title || '-'} hidden={!hits[at]} className="param-section" aria-label={title || undefined}>
          {folding && !filter ? <button className="study-fold" type="button" aria-expanded={expanded}
            onClick={() => setUnfolded(old => ({ ...old, [title]: !expanded }))}>
            {expanded ? '▾' : '▸'} {title}</button> : <span className="param-title" aria-hidden="true">{title}</span>}
          <div className="param-fields" hidden={!expanded}>
            {at === home && !before && filterField}
            {params.map(p => <Fragment key={p.name}>{at === home && p === before && filterField}{p.kind === 'map'
              ? <DynamicMap key={p.name} spec={spec} project={project} param={p} values={values} onChange={v => set(p.name, v)} />
              : p.dynamic && p.kind === 'choice'
              ? <DynamicChoice key={p.name} spec={spec} project={project} param={p}
                               values={values} onChange={v => set(p.name, v)}
                               onOptions={list => setDynamic(d => (d[p.name] === list ? d : { ...d, [p.name]: list }))} />
              : p.dynamic
              ? <DynamicMulti key={p.name} spec={spec} project={project} panel={panel} param={p}
                              values={values} onChange={v => set(p.name, v)}
                              onOptions={list => setDynamic(d => (d[p.name] === list ? d : { ...d, [p.name]: list }))} />
              : <Field key={p.name} param={p} project={project} value={values[p.name]} options={options[p.name]} onChange={v => set(p.name, v)} />}</Fragment>)}
          </div>
        </fieldset>
      )})}
      {spec.id === 'injection-decline' && <TechEndDates project={project} spec={spec} values={values} onChange={v => set('manual', v)} onBalance={v => set('balance_dates', v)} />}
      {spec.id === 'injection-decline' && <BalancePanel values={values} onChange={v => set('balance', v)} />}
      {spec.id === 'balance-model' && <BalanceScenarios project={project} values={values} onChange={v => set('scenarios', v)} />}
      </div>
    </div>
  )
}

type Transfer = { from?: string; to?: string; volume?: string }
type BalanceScenario = { name?: string; daily_text?: string; season?: string; factor?: string; from?: string; to?: string; transfers?: Transfer[] }

function BalanceScenarios({ project, values, onChange }: { project: string; values: Params; onChange: (v: BalanceScenario[]) => void }) {
  const [seasons, setSeasons] = useState<string[]>([])
  useEffect(() => {
    const ctrl = new AbortController()
    api.paramOptions('balance-model', project, 'season_options', {}, ctrl.signal).then(setSeasons)
      .catch(e => { if ((e as Error).name !== 'AbortError') setSeasons([]) })
    return () => ctrl.abort()
  }, [project])
  const scenarios = (Array.isArray(values.scenarios) ? values.scenarios : []) as BalanceScenario[]
  const change = (i: number, patch: Partial<BalanceScenario>) => onChange(scenarios.map((v, j) => i === j ? { ...v, ...patch } : v))
  const editTransfer = (i: number, j: number, patch: Partial<Transfer>) => change(i, { transfers: (scenarios[i].transfers ?? []).map((t, k) => k === j ? { ...t, ...patch } : t) })
  return <fieldset className="param-section"><span className="param-title">Варианты расчёта</span><div>
    <p>Каждый вариант создаётся от базового режима. Порядок: свои суточные расходы, коэффициент, переносы между месяцами.</p>
    {scenarios.map((v, i) => <details key={i} open className="param-section"><summary>{v.name || `Вариант ${i + 1}`}</summary><div>
      <div className="param-fields">
        <label className="field"><span className="field-label">Название</span><input value={v.name ?? ''} onChange={e => change(i, { name: e.target.value })} /></label>
        <label className="field"><span className="field-label">Сезон для коэффициента</span><select value={v.season ?? ''} onChange={e => change(i, { season: e.target.value })}><option value="">Все сезоны</option>{seasons.map(s => <option key={s}>{s}</option>)}</select></label>
        <label className="field"><span className="field-label">Коэффициент суточного расхода</span><input type="number" min="0" step="0.01" value={v.factor ?? '1'} onChange={e => change(i, { factor: e.target.value })} /></label>
        <label className="field"><span className="field-label">Дополнительно: с даты</span><input type="date" value={v.from ?? ''} onChange={e => change(i, { from: e.target.value })} /></label>
        <label className="field"><span className="field-label">По дату включительно</span><input type="date" value={v.to ?? ''} onChange={e => change(i, { to: e.target.value })} /></label>
      </div>
      <label className="field"><span className="field-label">Свои суточные расходы: дата и расход, по одной строке</span>
        <textarea rows={4} value={v.daily_text ?? ''} onChange={e => change(i, { daily_text: e.target.value })} placeholder={'01.10.2026\t1,25\n02.10.2026\t-0,8'} /></label>
      <p>млн м³/сут: закачка со знаком «+», отбор — «−». Можно вставить два столбца из Excel. Для новых дат нужны все дни подряд.</p>
      {(v.transfers ?? []).map((t, j) => <div className="param-fields" key={j}>
        <label className="field"><span className="field-label">Из месяца</span><input type="month" value={t.from ?? ''} onChange={e => editTransfer(i, j, { from: e.target.value })} /></label>
        <label className="field"><span className="field-label">В месяц</span><input type="month" value={t.to ?? ''} onChange={e => editTransfer(i, j, { to: e.target.value })} /></label>
        <label className="field"><span className="field-label">Объём, млн м³</span><input type="number" min="0" step="any" value={t.volume ?? ''} onChange={e => editTransfer(i, j, { volume: e.target.value })} /></label>
        <button type="button" onClick={() => change(i, { transfers: (v.transfers ?? []).filter((_, k) => k !== j) })}>Удалить перенос</button>
      </div>)}
      <div className="param-fields"><button type="button" onClick={() => change(i, { transfers: [...(v.transfers ?? []), {}] })}>Добавить перенос между месяцами</button>
        <button type="button" onClick={() => onChange(scenarios.filter((_, j) => i !== j))}>Удалить вариант</button></div>
      <p>Перенос сохраняет общий объём. Месяцы должны относиться к одному режиму; в пустом целевом месяце объём распределится по доступным дням.</p>
    </div></details>)}
    <button type="button" disabled={scenarios.length >= 20} onClick={() => onChange([...scenarios, { name: `Вариант ${scenarios.length + 1}`, factor: '1' }])}>Добавить вариант</button>
  </div></fieldset>
}

/** Дата технологического конца задаётся отдельно для каждого выбранного сезона. */
function TechEndDates({ project, spec, values, onChange, onBalance }: { project: string; spec: ModuleSpec; values: Params; onChange: (v: Record<string, unknown>) => void; onBalance: (v: Record<string, unknown>) => void }) {
  const [seasons, setSeasons] = useState<string[]>([])
  useEffect(() => {
    const ctrl = new AbortController()
    api.paramOptions(spec.id, project, 'periods', {}, ctrl.signal).then(setSeasons)
      .catch(e => { if ((e as Error).name !== 'AbortError') setSeasons([]) })
    return () => ctrl.abort()
  }, [project, spec.id])
  const selected = (values.periods as string[] | undefined) ?? []
  const shown = selected.length ? seasons.filter(s => selected.includes(s)) : seasons.slice(-Number(values.seasons || 5))
  const manual = (values.manual && typeof values.manual === 'object' ? values.manual : {}) as Record<string, Record<string, unknown>>
  const balanceDates = (values.balance_dates && typeof values.balance_dates === 'object' ? values.balance_dates : {}) as Record<string, Record<string, unknown>>
  if (!shown.length) return null
  return <fieldset className="param-section"><span className="param-title">Даты для балансовой модели и технологический режим</span>
    <div className="param-fields">{shown.flatMap(season => ([['start', 'Начало закачки · баланс'], ['end', 'Конец закачки · баланс'], ['w_start', 'Начало отбора · баланс'], ['tech_end', 'Конец по технологическому режиму']] as const).map(([key, title]) => <label className="field" key={season + key}>
      <span className="field-label">{title} · {season}</span>
      <input type="date" aria-label={`${title}, сезон ${season}`}
        value={String((key === 'tech_end' ? manual[season]?.[key] : balanceDates[season]?.[key] ?? (balanceDates[season] === undefined ? manual[season]?.[key] : undefined)) ?? '')}
        onChange={e => { const source = key === 'tech_end' ? manual : balanceDates; const legacy = key !== 'tech_end' && !balanceDates[season] ? { start: manual[season]?.start, end: manual[season]?.end, w_start: manual[season]?.w_start } : {}; const entry: Record<string, unknown> = { ...legacy, ...source[season] }; if (e.target.value) entry[key] = e.target.value; else delete entry[key]
          ;(key === 'tech_end' ? onChange : onBalance)({ ...source, [season]: entry }) }} />
    </label>))}</div></fieldset>
}

function BalancePanel({ values, onChange }: { values: Params; onChange: (v: Record<string, unknown> | null) => void }) {
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const active = !!(values.balance as { token?: string } | undefined)?.token
  const load = async () => {
    setBusy(true); setMessage('')
    try { const result = await api.balanceLoad(''); onChange({ token: result.token }); setMessage(`Получено записей: ${result.count}`) }
    catch (e) { setMessage((e as Error).message) }
    finally { setBusy(false) }
  }
  return <fieldset className="param-section"><span className="param-title">Балансовая модель</span><div className="param-fields">
    <button type="button" disabled={busy} onClick={load}>Загрузить DOS и Р1</button>
    {active && <button type="button" onClick={() => { onChange(null); setMessage('') }}>Убрать с графиков</button>}
    {message && <span role="status">{message}</span>}
    <span>Откройте балансовую модель в ПХГ-хабе и загрузите книгу. После нового расчёта обновите данные этой кнопкой.</span>
  </div></fieldset>
}

/** Одиночный выбор, варианты которого считает модуль (скважина ЭЛПРО при выбранном режиме). */
function DynamicChoice({ spec, project, param: p, values, onChange, onOptions }:
  { spec: ModuleSpec; project: string; param: Param; values: Params; onChange: (v: string) => void
    onOptions: (list: string[] | undefined) => void }) {
  const [options, setOptions] = useState<string[] | undefined>()
  const value = typeof values[p.name] === 'string' ? (values[p.name] as string) : ''
  const deps = JSON.stringify([p.depends.map(d => values[d]), values.well_filter ?? null])

  useEffect(() => {
    const ctrl = new AbortController()
    const current = { ...Object.fromEntries(p.depends.map(d => [d, values[d]])), well_filter: values.well_filter }
    api.paramOptions(spec.id, project, p.name, current, ctrl.signal)
      .then(setOptions)
      .catch(e => { if ((e as Error).name !== 'AbortError') setOptions([]) })
    return () => ctrl.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec.id, project, p.name, deps])

  // Пришли новые варианты: если текущего нет в списке — выбор по умолчанию (первый) или пусто.
  useEffect(() => {
    onOptions(options)
    if (!options || options.includes(value)) return
    const next = p.auto && options.length > 0 ? autoPick(p.auto, options)[0] : ''
    if (next !== value) onChange(next ?? '')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options])

  const list = options ?? []
  return (
    <label className="field" title={p.help}>
      <span className="field-label">{p.label}<HelpMark param={p} /></span>
      <select value={value} disabled={options === undefined} onChange={e => onChange(e.target.value)}>
        {value && !list.includes(value) && <option value={value}>{value}</option>}
        {list.map(o => <option key={o} value={o}>{o ? p.prefix + (spec.id === 'research' && p.name === 'research' ? o.split(' [')[0] : o) : p.empty}</option>)}
      </select>
    </label>
  )
}

/** Список, варианты которого считает модуль и зависят от других параметров (группы → скважины, режим → периоды). */
function DynamicMulti({ spec, project, param: p, values, onChange, onOptions }:
  { spec: ModuleSpec; project: string; panel: number; param: Param; values: Params; onChange: (v: string[]) => void
    onOptions: (list: string[] | undefined) => void }) {
  const [options, setOptions] = useState<string[] | undefined>()
  const touched = useRef(false)
  // значение обязано быть списком: одиночный параметр с той же меткой не должен ронять весь интерфейс
  const value = Array.isArray(values[p.name]) ? (values[p.name] as string[]) : []
  const deps = JSON.stringify([p.depends.map(d => values[d]), values.well_filter ?? null])

  useEffect(() => {
    const ctrl = new AbortController()
    const current = { ...Object.fromEntries(p.depends.map(d => [d, values[d]])), well_filter: values.well_filter }
    api.paramOptions(spec.id, project, p.name, current, ctrl.signal)
      .then(setOptions)
      .catch(e => { if ((e as Error).name !== 'AbortError') setOptions([]) })
    return () => ctrl.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec.id, project, p.name, deps])

  // Пришли новые варианты: отбросить недопустимое; если ничего не осталось — выбор по умолчанию.
  useEffect(() => {
    onOptions(options)
    if (!options) return
    const kept = value.filter(v => options.includes(v))
    let next = kept
    if (p.auto && options.length > 0 && ((value.length === 0 && !touched.current) || (kept.length === 0 && value.length > 0))) {
      next = autoPick(p.auto, options)
    }
    if (!same(next, value)) onChange(next)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [options])

  const picker = <MultiSelect label={p.label} options={options ?? []} value={value} loading={options === undefined}
    emptyMeaning={p.empty} prefix={p.prefix} presets={p.wells_picker || isWellsParam(p) ? wellPresets(project) : undefined}
    onChange={v => { touched.current = true; onChange(v) }} />
  // Одна скважина выбрана — её можно листать стрелками, как в паспорте скважины
  return isWellsParam(p) && value.length === 1 && options
    ? <WellStepper options={options} value={value[0]} onChange={w => { touched.current = true; onChange([w]) }}>{picker}</WellStepper>
    : picker
}

/** Число на каждый вариант, который считает модуль (порог у каждой группы); пусто — общее значение. */
function DynamicMap({ spec, project, param: p, values, onChange }:
  { spec: ModuleSpec; project: string; param: Param; values: Params; onChange: (v: Record<string, number>) => void }) {
  const [keys, setKeys] = useState<string[]>([])
  const value = (values[p.name] as Record<string, number> | undefined) ?? {}
  const deps = JSON.stringify([p.depends.map(d => values[d]), values.well_filter ?? null])
  useEffect(() => {
    const ctrl = new AbortController()
    const current = { ...Object.fromEntries(p.depends.map(d => [d, values[d]])), well_filter: values.well_filter }
    api.paramOptions(spec.id, project, p.name, current, ctrl.signal)
      .then(setKeys)
      .catch(e => { if ((e as Error).name !== 'AbortError') setKeys([]) })
    return () => ctrl.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec.id, project, p.name, deps])
  if (keys.length === 0) return null
  const change = (key: string, text: string) => {
    const next = { ...value }
    const n = Number(text.replace(',', '.'))
    if (text.trim() === '' || !Number.isFinite(n) || n < (p.minimum ?? 0)) delete next[key]; else next[key] = n
    onChange(next)
  }
  return (
    <div className="field map" title={p.help}>
      <span className="field-label">{p.label}</span>
      <div className="map-rows">
        {keys.map(k => <MapRow key={k} label={k} value={value[k]} placeholder="общий" onCommit={t => change(k, t)} />)}
      </div>
    </div>
  )
}

function MapRow({ label, value, placeholder, onCommit }:
  { label: string; value: number | undefined; placeholder: string; onCommit: (text: string) => void }) {
  const shown = value === undefined ? '' : String(value).replace('.', ',')
  const [text, setText] = useState(shown)
  useEffect(() => { setText(shown) }, [shown])
  return (
    <label className="map-row">
      <span>{label}</span>
      <input value={text} placeholder={placeholder} inputMode="decimal" aria-label={label}
        onChange={e => setText(e.target.value)} onBlur={() => { if (text !== shown) onCommit(text) }}
        onKeyDown={e => { if (e.key === 'Enter' && text !== shown) onCommit(text) }} />
    </label>
  )
}

/** «?» у параметра, который считается по формуле: пояснение, формула и числовой пример по щелчку. */
function HelpMark({ param: p }: { param: Param }) {
  const [open, setOpen] = useState(false)
  if (!p.formula && !p.example) return null
  return (
    <span className="help-mark">
      <button type="button" className="help-button" aria-expanded={open} aria-label={`Как считается: ${p.label}`}
        title="Как это считается" onClick={e => { e.preventDefault(); setOpen(o => !o) }}>?</button>
      {open && (
        <span className="help-pop" role="note">
          {p.help && <span>{p.help}</span>}
          {p.formula && <code>{p.formula}</code>}
          {p.example && <span className="help-example">Пример. {p.example}</span>}
        </span>
      )}
    </span>
  )
}

function Field({ param: p, project, value, options, onChange }:
  { param: Param; project: string; value: unknown; options?: string[]; onChange: (v: unknown) => void }) {
  if (p.kind === 'multi') {
    if (p.name === 'gas_metrics') {
      const byValue = new Map(p.options.map(o => [String(o.value), o.label]))
      const byLabel = new Map(p.options.map(o => [o.label, String(o.value)]))
      return <MultiSelect label={p.label} options={p.options.map(o => o.label)}
        value={((value as string[]) ?? []).map(v => byValue.get(v) ?? v)}
        onChange={v => onChange(v.map(label => byLabel.get(label) ?? label))} emptyMeaning={p.empty} />
    }
    const list = options ?? p.options.map(o => String(o.value))
    return <MultiSelect label={p.label} options={list} value={(value as string[]) ?? []} onChange={onChange}
      loading={p.source !== null && options === undefined} emptyMeaning={p.empty} prefix={p.prefix}
      presets={p.wells_picker || isWellsParam(p) ? wellPresets(project) : undefined} />
  }
  if (p.kind === 'boolean') {
    return (
      <label className="toggle" title={p.help}>
        <input type="checkbox" checked={Boolean(value)} onChange={e => onChange(e.target.checked)} />
        <span>{p.label}</span><HelpMark param={p} />
      </label>
    )
  }
  if (p.kind === 'date') {
    return (
      <label className="field date" title={p.help}>
        <span className="field-label">{p.label}</span>
        <PeriodDate value={(value as string | null) ?? null} end={isEndParam(p.name)} onChange={onChange} project={project} />
      </label>
    )
  }
  if (p.kind === 'choice') {
    const index = p.options.findIndex(o => o.value === value)
    return (
      <label className="field" title={p.help}>
        <span className="field-label">{p.label}<HelpMark param={p} /></span>
        <select value={index} onChange={e => onChange(p.options[Number(e.target.value)].value)}>
          {p.options.map((o, i) => <option key={i} value={i}>{o.label}</option>)}
        </select>
      </label>
    )
  }
  if (p.kind === 'text') return <TextField param={p} value={(value as string) ?? ''} onChange={onChange} />
  if (p.kind === 'file') return <FileField param={p} value={(value as string) ?? ''} onChange={onChange} />
  return <NumberField param={p} value={value as number} onChange={onChange} />
}

/** Файл: путь выбирается только общим проводником (openFilePicker); в поле показывается имя файла, полный путь — в подсказке. */
function FileField({ param: p, value, onChange }: { param: Param; value: string; onChange: (v: unknown) => void }) {
  const pick = async () => {
    const chosen = await openFilePicker({ mode: 'file', start: value || undefined, filter: p.extensions || undefined, title: p.label })
    if (chosen) onChange(chosen.split('\n')[0])
  }
  return (
    <div className="field file" title={value || p.help}>
      <span className="field-label">{p.label}<HelpMark param={p} /></span>
      <span className="file-value">{value ? baseName(value) : 'не выбран'}</span>
      <button type="button" onClick={pick}>Выбрать…</button>
      {value && <button type="button" onClick={() => onChange('')}>Убрать</button>}
    </div>
  )
}

function baseName(path: string) {
  return path.split(/[\\/]/).pop() || path
}

function TextField({ param: p, value, onChange }: { param: Param; value: string; onChange: (v: unknown) => void }) {
  // Пересчёт — по выходу из поля, а не на каждую букву.
  const [text, setText] = useState(value)
  useEffect(() => { setText(value) }, [value])
  return (
    <label className="field text" title={p.help}>
      <span className="field-label">{p.label}</span>
      <textarea rows={2} value={text} placeholder={p.help} onChange={e => setText(e.target.value)}
        onBlur={() => { if (text !== value) onChange(text) }} />
    </label>
  )
}

function NumberField({ param: p, value, onChange }: { param: Param; value: number; onChange: (v: unknown) => void }) {
  // Локальный текст, чтобы промежуточный ввод («0,») не сбрасывался; запятая допустима.
  const [text, setText] = useState(String(value ?? '').replace('.', ','))
  useEffect(() => { setText(String(value ?? '').replace('.', ',')) }, [value])
  const number = Number(text.replace(',', '.'))
  const invalid = text.trim() === '' || !Number.isFinite(number)
    || (p.minimum !== null && number < p.minimum) || (p.maximum !== null && number > p.maximum)
  const range = [p.minimum !== null ? `от ${p.minimum}` : '', p.maximum !== null ? `до ${p.maximum}` : ''].filter(Boolean).join(' ')
  return (
    <label className={'field number' + (invalid ? ' invalid' : '')} title={p.help || range}>
      <span className="field-label">{p.label}{p.unit ? `, ${p.unit}` : ''}<HelpMark param={p} /></span>
      <input inputMode="decimal" value={text} aria-invalid={invalid}
        onChange={e => setText(e.target.value)}
        onBlur={() => { if (!invalid && number !== value) onChange(number) }}
        onKeyDown={e => { if (e.key === 'Enter' && !invalid) onChange(number) }} />
      {invalid && <span className="field-error">Число {range}</span>}
    </label>
  )
}
