import { ProjectHome } from './ProjectHome'
import { taskSources } from './taskSources'
import type { ChartSelection } from './ExportAnyChart'
import { studyGroup, studySpaces } from './studySpaces'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { UndoButtons, useUndo, useUndoValue } from './useUndo'
import { swapEntry } from './undoStack'
import { scrollRestore } from './scrollMemory'
import { FindResult } from './FindResult'
import { pageOf } from './workflow'
import { LazyMount } from './LazyMount'
import { isHelpKey } from './shortcuts'
import { ShortcutsHelp } from './ShortcutsHelp'
import { Icon } from './Icon'
import { useProjectLooks } from './projectLooks'
import { GroupColorsButton } from './GroupColorsButton'
import { api, ApiError, defaults, type Assignments, type ModuleSpec, type Params, type Project, type Result, type SavedState } from './api'
import { ChartView } from './ChartView'
import { HeatView } from './HeatView'
import { StripView } from './StripView'
import { FigureView } from './WellFigure'
import { ChartBuilder } from './ChartBuilder'
import { CommandBar } from './CommandBar'
import { ParamBar, paramVisible } from './ParamBar'
import { WellFilter } from './WellFilter'
import type { WellFilter as WellFilterValue } from './api_wells'
import { PassportPage } from './PassportPage'
import { GaugeInputs } from './GaugeInputs'
import { GasPassport } from './GasPassport'
import { ResearchImport } from './ResearchImport'
import { FundPage } from './FundPage'
import { TableView } from './TableView'
import { TableDock } from './TableDock'
import { formatDate } from './format'
import { inMenu, PROJECT_PAGES, projectsApi, saveLink } from './api_projects'
import { MenuWindow } from './MenuWindow'
import { classicMenu, menuPrefs, PAGES_GROUP } from './menuPrefs'
import { ProjectPages } from './ProjectPage'
import { ImportPage } from './ImportPage'
import { EmptyProjectSteps, hasData, NewProjectSteps } from './FirstSteps'
import { HelpPage } from './HelpPage'
import { SectionSearch } from './SectionSearch'
import { TaskMenu } from './TaskMenu'
import { areaTitle, labelOf, type Section } from './navigation'
import { ModuleSources, sourceLink } from './SourceGuide'
import { ATLAS_DATA } from './dataHelp'
import { WindowButtons } from './WindowButtons'
import { openSecondWindow, useShared } from './windows'
import { ResourceBadge } from './ResourceBadge'
import { chartColumns, sidebarCollapsed, theme, thinCharts, usePref, type Theme } from './chartPrefs'

const remembered = {
  get: <T,>(key: string, fallback: T): T => {
    try { const v = localStorage.getItem('atlas:' + key); return v === null ? fallback : JSON.parse(v) } catch { return fallback }
  },
  has: (key: string) => { try { return localStorage.getItem('atlas:' + key) !== null } catch { return false } },
  set: (key: string, value: unknown) => { try { localStorage.setItem('atlas:' + key, JSON.stringify(value)) } catch { /* без памяти */ } },
}

type OpenExport = (selection: ChartSelection) => void

type Status = { kind: 'idle' } | { kind: 'running' } | { kind: 'error'; message: string; missing: boolean; code?: number } | { kind: 'done' }

export function App() {
  const [modules, setModules] = useState<ModuleSpec[] | null>(null)
  const [projects, setProjects] = useState<Project[] | null>(null)
  const [fatal, setFatal] = useState<string | null>(null)
  const [projectId, setProjectId] = useState<string | null>(remembered.get('project', null))
  const [moduleId, setModuleId] = useState<string | null>(location.hash.slice(2).split('?')[0] || remembered.get('module', null))

  const transfer = useRef<ChartSelection | null>(null)
  const openExport: OpenExport = selection => {
    transfer.current = selection
    location.hash = '#/@export'
  }
  useEffect(() => { transfer.current = null }, [projectId])
  useShared('project', projectId, setProjectId)
  const loadProjects = useCallback(() => api.projects().then(setProjects), [])
  useEffect(() => {
    Promise.all([api.modules().then(setModules), loadProjects()]).catch(e => setFatal((e as Error).message))
  }, [loadProjects])

  const project = projects?.find(p => p.id === projectId) ?? projects?.[0] ?? null
  const spec = modules?.find(m => m.id === moduleId) ?? modules?.[0] ?? null
  const page = moduleId?.startsWith('@') ? moduleId : null      // служебные страницы: «Импорт», «Экспорт», «Проекты», «Настройки», «Паспорт»
  const updateProject = useCallback((next: Project) =>
    setProjects(list => list?.map(p => (p.id === next.id ? next : p)) ?? list), [])

  useEffect(() => { if (project) remembered.set('project', project.id) }, [project])
  useProjectLooks(project)          // вид рядов («Настройка») — из оформления проекта
  useEffect(() => {
    if (!spec || page) return
    remembered.set('module', spec.id)
    if (location.hash.split('?')[0] !== '#/' + spec.id) history.replaceState(null, '', '#/' + spec.id)
  }, [spec, page])
  useEffect(() => {
    const onHash = () => {
      const next = location.hash.slice(2).split('?')[0]
      if (next !== '@export') transfer.current = null
      setModuleId(next)
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const groups = useMemo(() => {
    const out = new Map<string, ModuleSpec[]>()
    for (const m of modules ?? []) out.set(m.group, [...(out.get(m.group) ?? []), m])
    return [...out.entries()]
  }, [modules])

  // быстрый переход к разделу: Ctrl+K (⌘K) из любого места
  const collapsed = usePref(sidebarCollapsed)
  const classic = usePref(classicMenu)
  const currentTheme = usePref(theme)
  const [search, setSearch] = useState(false)
  const [help, setHelp] = useState(false)
  const menu = usePref(menuPrefs)
  const hiddenGroups = new Set(menu?.groups ?? [])
  const [menuOpen, setMenuOpen] = useState(false)
  const closeMenu = useCallback(() => setMenuOpen(false), [])
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K' || e.code === 'KeyK')) { e.preventDefault(); setSearch(o => !o) }
      else if (isHelpKey(e)) { e.preventDefault(); setHelp(o => !o) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const spaces = studySpaces(modules ?? [], project)
  const space = !page && studySpaces(modules ?? [], project, spec?.id).find(s => s.tabs.some(t => t.id === spec?.id))
  const sections = useMemo<Section[]>(() => [
    ...(!hiddenGroups.has(studyGroup) ? spaces.flatMap(s => s.tabs.map(t => ({
      id: t.id, title: t.title, group: s.title, hint: t.label + ' ' + s.title + ' ' + (modules?.find(m => m.id === t.id)?.description ?? ''), missing: !t.ready,
    }))) : []),
    { id: '@import', title: 'Импорт данных', group: 'Данные', hint: 'загрузка файлов' },
    { id: '@help', title: 'Справка: форматы данных', group: 'Данные', hint: 'какие файлы и колонки принимает каждый модуль FAQ' },
    ...groups.filter(([group]) => group !== studyGroup && !hiddenGroups.has(group)).flatMap(([group, items]) => items.filter(m => inMenu(m.id, project)).map(m => ({ id: m.id, title: m.title, group, hint: m.description, missing: !!project && taskSources(m, project.tables).missing }))),
    ...(project && !hiddenGroups.has(PAGES_GROUP) ? PROJECT_PAGES.filter(p => inMenu(p.id, project)).map(p => ({ id: p.id, title: p.title, group: PAGES_GROUP })) : []),
  ], [groups, project, menu, classic])

  const current = page?.startsWith('@import') ? '@import' : page?.startsWith('@help') ? '@help' : page ?? spec?.id
  const activeSection = sections.find(s => s.id === current)
  const searchItems = useMemo(() => [...sections,
    ...ATLAS_DATA.filter(d => d.href?.startsWith('#/@import')).map(d => ({
      id: sourceLink(d)!.slice(2), title: 'Загрузить · ' + d.title, hint: d.format, group: 'Импорт данных',
    })),
  ], [sections])
  const openProject = (id: string) => { loadProjects().then(() => setProjectId(id)) }
  const startProject = async (id: string) => {
    await loadProjects()
    setProjectId(id)
    if (!classic && !page?.startsWith('@import')) location.hash = '#/overview'
  }
  const createDemo = async (large = false) => {
    const { id } = await api.createDemo(large)
    await startProject(id)
  }

  if (fatal) return <div className="fatal"><h1>Газовый атлас</h1><p>{fatal}</p></div>

  const picker = (
    <div className="project-picker">
      <label className="project-picker-field">
        <span>Объект</span>
        <select value={project?.id ?? ''} disabled={!projects?.length} onChange={e => setProjectId(e.target.value)}>
          {!projects?.length && <option value="">нет проектов</option>}
          {projects?.map(p => <option key={p.id} value={p.id}>{p.name}{p.demo ? ' (демо)' : ''}</option>)}
        </select>
      </label>
      <SidebarNewProject onCreated={startProject} />
    </div>
  )

  return (
    <div className={'shell' + (classic ? '' : ' task-mode') + (collapsed ? ' collapsed' : '')}>
      <aside className="sidebar">
        <div className="brand">
          <svg className="atlas-symbol" viewBox="0 0 36 30" aria-hidden="true">
            <path d="M2 16C4 10 10 11 15 6S25 0 30 7 36 20 29 24 16 26 10 24 0 22 2 16Z" />
            <path d="M7 17C9 13 14 14 18 9S26 6 29 12 30 20 24 22 5 21 7 17Z" />
            <path d="M14 17C16 14 20 9 23 12S26 18 22 19 12 20 14 17Z" />
          </svg>
          <span className="brand-name">Газовый атлас</span>
          <button type="button" className="side-toggle" onClick={() => sidebarCollapsed.set(!collapsed)}
            aria-expanded={!collapsed} title={collapsed ? 'Показать меню' : 'Свернуть меню'}>
            <Icon name={collapsed ? 'chevron-right' : 'chevron-left'} />
          </button>
        </div>
        <button type="button" className="side-search" onClick={() => setSearch(true)} title="Найти раздел (Ctrl+K)">
          <Icon name="search" />
          <span className="side-label">Поиск по задачам</span><kbd className="side-label">Ctrl K</kbd>
        </button>
        <button type="button" className="side-menu" onClick={() => setMenuOpen(true)} title="Какие разделы и группы показывать в меню">
          <Icon name="menu" />
          <span className="side-label">Разделы меню</span>
        </button>
        {classic && picker}
        {!classic ? <TaskMenu sections={sections} current={current} /> : (
        <nav aria-label="Разделы">
          <section><h2>Данные</h2><ul><li><a href="#/@import" aria-current={page?.startsWith('@import') ? 'page' : undefined}>Импорт данных</a></li>
            <li><a href="#/@help" aria-current={page?.startsWith('@help') ? 'page' : undefined}>Справка: форматы данных</a></li></ul></section>
          {groups.filter(([group, items]) => !hiddenGroups.has(group) && (group === studyGroup ? spaces.length > 0 : items.some(m => inMenu(m.id, project)))).map(([group, items]) => (
            <section key={group}>
              <h2>{group}</h2>
              <ul>
                {group === studyGroup ? spaces.map(s => {
                  const current = s.tabs.find(t => !page && t.id === spec?.id)
                  const target = current ?? s.tabs.find(t => t.ready) ?? s.tabs[0]
                  return <li key={s.title}><a href={'#/' + target.id} aria-current={current ? 'page' : undefined}
                    className={s.tabs.some(t => t.ready) ? undefined : 'no-data'}
                    title={s.tabs.map(t => t.title).join(' · ')}>{s.title}</a></li>
                }) : items.filter(m => inMenu(m.id, project)).map(m => {
                  const missing = project && taskSources(m, project.tables).missing
                  return (
                    <li key={m.id}>
                      <a href={'#/' + m.id} aria-current={!page && m.id === spec?.id ? 'page' : undefined}
                         className={missing ? 'no-data' : undefined}
                         title={missing ? 'В проекте нет нужных данных' : m.description}>
                        {m.title}
                      </a>
                    </li>
                  )
                })}
              </ul>
            </section>
          ))}
          {project && !hiddenGroups.has(PAGES_GROUP) && (
            <section>
              <h2>{PAGES_GROUP}</h2>
              <ul>{PROJECT_PAGES.filter(p => inMenu(p.id, project)).map(p => (
                <li key={p.id}><a href={'#/' + p.id} aria-current={page === p.id ? 'page' : undefined}>{p.title}</a></li>
              ))}</ul>
            </section>
          )}
        </nav>)}
        <button type="button" className="side-menu" onClick={() => classicMenu.set(!classic)}
          title={classic ? 'Перейти к меню по задачам' : 'Вернуть привычное меню'}>
          <Icon name="layers" /><span className="side-label">{classic ? 'Меню по задачам' : 'Классическое меню'}</span>
        </button>
        <WindowButtons page={moduleId ?? ''} />
        <div className="theme-switch segmented" role="radiogroup" aria-label="Тема">
          {([['light', 'Светлая'], ['dark', 'Тёмная'], ['system', 'Авто']] as [Theme, string][]).map(([t, label]) => (
            <button key={t} type="button" role="radio" aria-checked={currentTheme === t} onClick={() => theme.set(t)}
              title={t === 'system' ? 'Как в системе' : label + ' тема'}>
              <Icon name={t === 'light' ? 'sun' : t === 'dark' ? 'moon' : 'screen'} />
              <span className="side-label">{label}</span>
            </button>
          ))}
        </div>
        <ResourceBadge url={'/api/resources' + (project ? '?project=' + project.id : '')} />
      </aside>
      {help && <ShortcutsHelp onClose={() => setHelp(false)} />}
      <SectionSearch sections={searchItems} open={search} onClose={() => setSearch(false)} onGo={id => { location.hash = '#/' + id }} />
      {menuOpen && <MenuWindow groups={groups} project={project} onClose={closeMenu} />}

      <main className="workspace">
        {!classic && <div className="context-bar">
          {picker}
          {activeSection && <div className="context-path"><span>{areaTitle(activeSection)}</span>
            {labelOf(activeSection) !== areaTitle(activeSection) && <><Icon name="chevron-right" /><strong>{labelOf(activeSection)}</strong></>}
          </div>}
          <button type="button" className="quiet small" onClick={() => setHelp(true)}>Горячие клавиши</button>
        </div>}
        {project && !page && spec?.id === 'overview' && !classic && <ProjectHome key={project.id} project={project}
          modules={(modules ?? []).filter(m => sections.some(s => s.id === m.id))} sections={sections} />}
        {page?.startsWith('@help') ? (
          <HelpPage key={page} tab={page.slice(6)} />
        ) : page?.startsWith('@import') ? (
          <ImportPage key={page} project={project} modules={(modules ?? []).filter(m => sections.some(s => s.id === m.id))} onProject={updateProject} pressure={page.startsWith('@import/pressure')} researchFiles={page.startsWith('@import/research')} guideId={page.split('/guide/')[1]}
                      onCreated={async id => { await loadProjects(); setProjectId(id) }} />
        ) : projects && projects.length === 0 ? (
          <NewProjectSteps onDemo={createDemo} onOpen={openProject} classic={classic} />
        ) : page === '@funds' && project ? (
          <FundPage key={project.id} project={project} onProject={updateProject} />
        ) : page === '@passport' && project ? (
          <PassportPage key={project.id} project={project} onProject={updateProject} />
        ) : page && project && projects ? (
          <ProjectPages page={page} initialChart={transfer.current?.project === project.id ? transfer.current : undefined} project={project} projects={projects} onProject={updateProject} onOpen={openProject} />
        ) : spec && project && spec.id === 'overview' && !hasData(project) && !project.demo ? (
          classic ? <EmptyProjectSteps project={project} /> : null
        ) : spec && project ? (
          <>
            {space && <header className="study-heading">
              <h1>{space.title}</h1>
              {space.tabs.length > 1 && <nav aria-label={space.title}>
                {space.tabs.map(t => <a key={t.id} href={'#/' + t.id} aria-current={spec.id === t.id ? 'page' : undefined}
                  title={t.ready ? t.title : t.title + ' · требуется импорт данных'}>{t.label}{!t.ready && ' · нет данных'}</a>)}
              </nav>}
            </header>}
            <ModuleView key={spec.id + project.id} openExport={openExport} spec={spec} project={project} onProject={updateProject} />
          </>
        ) : (
          <p className="muted loading-line">Загрузка…</p>
        )}
      </main>
    </div>
  )
}

/** «+ Новый проект» под списком объектов в левой панели. */
function SidebarNewProject({ onCreated }: { onCreated: (id: string) => Promise<void> }) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const close = () => { setOpen(false); setName(''); setFailure('') }
  const create = async () => {
    if (!name.trim()) { setFailure('Введите название объекта'); return }
    setBusy(true); setFailure('')
    try {
      const { id } = await projectsApi.create(name.trim())
      close()
      await onCreated(id)
    } catch (e) { setFailure((e as Error).message) } finally { setBusy(false) }
  }
  if (!open) return <button type="button" className="side-new-project" onClick={() => setOpen(true)}>+ Новый проект</button>
  return (
    <form className="side-new-project-form" onSubmit={e => { e.preventDefault(); create() }}>
      <input value={name} onChange={e => setName(e.target.value)} placeholder="Название объекта" aria-label="Название объекта" autoFocus />
      <div className="side-new-project-actions">
        <button type="submit" className="primary" disabled={busy}>Создать</button>
        <button type="button" className="quiet" onClick={close}>Отмена</button>
      </div>
      {failure && <div className="note warning">{failure}</div>}
    </form>
  )
}

/** Значения общих настроек проекта (Param.setting) поверх параметров. */
function withSettings(spec: ModuleSpec, params: Params, project: Project): Params {
  const out = { ...params }
  for (const p of spec.params) if (p.setting && project.settings[p.setting] != null) out[p.name] = project.settings[p.setting]
  return out
}

const PAGE_SIZES = [1, 2, 4, 6, 10, 20]

function ModuleView({ spec, project, onProject, openExport }: { openExport: OpenExport; spec: ModuleSpec; project: Project; onProject: (p: Project) => void }) {
  const isHome = !usePref(classicMenu) && spec.id === 'overview'
  const [two, setTwo] = useState<boolean>(spec.panels > 1 && remembered.get(`two:${spec.id}`, false))
  const toggleTwo = (on: boolean) => { setTwo(on); remembered.set(`two:${spec.id}`, on) }
  return (
    <>
      {spec.group !== studyGroup && (!isHome || spec.panels > 1) && <header className="module-title">
        {!isHome && <div>
          <h1>{spec.title}</h1>
          {spec.description && <p className="lede">{spec.description}</p>}
        </div>}
        {spec.panels > 1 && (
          <label className="toggle" title="Две независимые панели с собственными фильтрами рядом">
            <input type="checkbox" checked={two} onChange={e => toggleTwo(e.target.checked)} />
            <span>Две независимые панели</span>
          </label>
        )}
      </header>}
      <ModuleSources spec={spec} project={project} />
      <div className={'panels' + (two ? ' two' : '')}>
        {Array.from({ length: two ? 2 : 1 }, (_, i) => (
          <ModulePanel key={i} panel={i} openExport={openExport} labelled={two} spec={spec} project={project} onProject={onProject} />
        ))}
      </div>
    </>
  )
}

/** Вид графиков раздела — в верхнем тулбаре, чтобы сразу было видно, что можно построить. */
function ChartKinds({ spec, values, onChange }: { spec: ModuleSpec; values: Params; onChange: (v: Params) => void }) {
  const kinds = spec.params.filter(p => p.chart_kind && p.options.length > 1
    && paramVisible(p, values))
  if (!kinds.length) return null
  return (
    <div className="chart-kinds">
      {kinds.map(p => (
        <div key={p.name} className="kind-group" role="radiogroup" aria-label={p.label}>
          <span className="kind-label">{p.label}</span>
          {p.options.map(o => (
            <button key={String(o.value)} type="button" role="radio" aria-checked={o.value === values[p.name]}
              className={'kind' + (o.value === values[p.name] ? ' on' : '')}
              onClick={() => { if (o.value !== values[p.name]) onChange({ ...values, [p.name]: o.value }) }}>
              {o.label}
            </button>
          ))}
        </div>
      ))}
    </div>
  )
}

function ModulePanel({ spec, project, onProject, panel, labelled, openExport }:
  { openExport: OpenExport; spec: ModuleSpec; project: Project; onProject: (p: Project) => void; panel: number; labelled: boolean }) {
  // «Показать на карте»: адрес Карт ГСП из настроек сервера и скважины проекта (кнопка только для скважин проекта)
  const [mapsUrl, setMapsUrl] = useState('')
  const [wells, setWells] = useState<Set<string>>(new Set())
  useEffect(() => { api.appLinks().then(r => setMapsUrl(r.maps_url.replace(/\/+$/, ''))).catch(() => setMapsUrl('')) }, [])
  useEffect(() => { api.projectWells(project.id).then(w => setWells(new Set(w))).catch(() => setWells(new Set())) }, [project.id, project.revision])
  const mapLink = mapsUrl ? (well: string) => wells.has(well) && /^\d+$/.test(well) ? `/api/app/maps?well=${well}` : null : undefined
  const storeKey = `params:${project.id}:${spec.id}` + (panel ? `:${panel}` : '')
  const [params, setParams] = useState<Params | null>(null)
  const [saved, setSaved] = useState<SavedState | null>(null)
  const [result, setResult] = useState<Result | null>(null)
  const [status, setStatus] = useState<Status>({ kind: 'idle' })
  const [excludeMode, setExcludeMode] = useState(false)
  const [researchPoint, setResearchPoint] = useState<string | null>(null)
  const [stageMode, setStageMode] = useState('1')
  const [stagePick, setStagePick] = useState<{ start?: number; kind?: "mode" | "recovery" | "flow" } | null>(null)
  const research = spec.id === 'research'
  useShared(research ? `research:${project.id}` : '', research ? params : null, next => {
    if (research && next) setParams(next)
  })
  useEffect(() => {
    setResearchPoint(null)
    setStageMode('1')
    setStagePick(null)
  }, [params?.view, params?.research, params?.well, params?.season, params?.record])
  const [toast, setToast] = useState<{ text: string; undo: boolean } | null>(null)
  const [pageSize, setPageSize] = useState<number>(remembered.get('chartPage', 6))
  const [page, setPage] = useState(1)
  const builder = spec.id === 'builder'      // конструктор графиков: свой макет слева вместо панели параметров
  const output = useRef<HTMLDivElement>(null)
  const resultItems = useMemo(() => result ? [
    ...result.charts.map(c => ({ title: c.title || c.id, kind: 'График',
      keywords: [...new Set(c.series.map(s => s.name))].join(' ') })),
    ...result.tables.map(t => ({ title: t.title || t.id, kind: 'Таблица', hint: t.count.toLocaleString('ru-RU') + ' строк' })),
  ] : [], [result])
  const exportable = useMemo(() => result?.charts.filter(c => !c.figure) ?? [], [result])
  const computed = useRef<Params | null>(null)
  const grid = useRef<HTMLDivElement>(null)
  const tables = useRef<HTMLDivElement>(null)
  const selectTable = useRef<((id: string) => void) | null>(null)
  const [display, setDisplay] = useState<'charts' | 'tables' | 'both'>('both')
  const canSwitch = !!(result?.charts.length && result.tables.length) && !builder
  const mode = canSwitch && !stagePick ? display : 'both'
  const [resets, setResets] = useState(0)
  const controller = useRef<AbortController | null>(null)
  const hasAuto = spec.params.some(p => p.auto)

  // Начальные параметры: последние в 6 → сохранённый вид проекта (общий с 5.8) → умолчания.
  useEffect(() => {
    let alive = true
    api.savedState(project.id, spec.id, panel).catch(() => ({ panel: null, history: [] }) as SavedState).then(state => {
      if (!alive) return
      setSaved(state)
      const base = { ...defaults(spec), ...(state.panel ?? {}) }
      const local = remembered.has(storeKey) ? remembered.get<Params>(storeKey, {}) : {}
      // прежний общий фильтр проекта — начальный фильтр вкладки, у которой своего ещё нет
      const legacy = project.settings.well_filter
      const own = 'well_filter' in local || 'well_filter' in (state.panel ?? {}) || !legacy ? {} : { well_filter: legacy }
      const query = new URLSearchParams(location.hash.split('?')[1])
      const well = query?.get('well')
      const view = query.get('view')
      const inputScreening = research && query.get('variant') === 'screened' ? { view: 'gdi', variant: 'screened' } : {}
      const fromOverview = research && !well && view && ['trace', 'gdi', 'reports', 'las', 'gis'].includes(view)
        ? { view } : {}
      const fromPassport = well && (spec.id === 'gdi' || spec.id === 'gdi_trend')
        ? { wells: [well], well_filter: null, ...(spec.id === 'gdi' ? { seasons: [], date_from: null, date_to: null } : {}) }
        : research && well ? { well, well_filter: null, season: '', research: query.get('card') ?? '', gis_seasons: [],
        view: query.get('view') === 'gis' ? 'gis' : 'gdi', record: '', report: '', variant: 'calculated',
        diagnosis_modes: '', diagnosis_windows: '', diagnosis_journal: '', diagnosis_order: false, diagnosis_steady: false,
        pressure_static_confirm: false, pressure_static_record: '', pressure_flow_record: '', pressure_static_window: '' } : {}
      setParams(withSettings(spec, { ...base, ...own, ...local, ...fromOverview, ...fromPassport, ...inputScreening }, project))
    })
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spec, project.id, storeKey])

  const [groupNames, setGroupNames] = useState<string[]>([])
  useEffect(() => { api.projectGroups(project.id).then(setGroupNames).catch(() => setGroupNames([])) }, [project.id, project.revision])
  const thin = usePref(thinCharts)
  const columns = usePref(chartColumns)
  const run = useCallback((values: Params) => {
    controller.current?.abort()
    const ctrl = new AbortController(); controller.current = ctrl
    setStatus({ kind: 'running' })
    api.run(spec.id, project.id, values, ctrl.signal, thin)
      .then(r => {
        if (ctrl.signal.aborted) return
        computed.current = values
        setResult(r); setStatus({ kind: 'done' })
      })
      .catch(e => {
        if ((e as Error).name === 'AbortError') return
        const err = e as ApiError
        if (err.status === 400) remembered.set(storeKey, {})     // сохранённые параметры устарели
        setStatus({ kind: 'error', message: err.message, missing: err.status === 409, code: err.status })
        if (err.status === 409 || err.status === 422) setResult(null)
      })
  }, [spec.id, project.id, storeKey, thin])

  // Пересчёт при изменении параметров или ревизии проекта (исключения, настройки — в т. ч. из 5.8).
  useEffect(() => {
    if (!params) return
    remembered.set(storeKey, Object.fromEntries(Object.entries(params).filter(([k]) => !spec.params.find(p => p.name === k)?.setting)))
    if (!spec.auto_run) return
    const timer = setTimeout(() => run(params), 200)
    return () => clearTimeout(timer)
  }, [params, project.revision, spec, run, storeKey])
  useEffect(() => () => controller.current?.abort(), [])
  useEffect(() => { setPage(1) }, [params])
  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 9000)
    return () => clearTimeout(timer)
  }, [toast])

  // Прокрутка раздела: запоминаем и возвращаем туда, где были, когда результат отрисован (пока страница дорастает — до 3 с).
  const scrollKey = `scroll:${project.id}:${spec.id}` + (panel ? `:${panel}` : '')
  const scrollArmed = useRef(false)      // писать позицию можно только после возврата: смена раздела сама сбрасывает окно вверх
  const scrollRestored = useRef('')
  const scrollKeyNow = useRef(scrollKey)
  scrollKeyNow.current = scrollKey
  useEffect(() => {
    let raf = 0
    const save = () => {
      if (!scrollArmed.current) return
      cancelAnimationFrame(raf); raf = requestAnimationFrame(() => remembered.set(scrollKey, Math.round(window.scrollY)))
    }
    window.addEventListener('scroll', save, { passive: true })
    return () => { window.removeEventListener('scroll', save); cancelAnimationFrame(raf); scrollArmed.current = false }
  }, [scrollKey])
  useEffect(() => {
    if (status.kind !== 'done' || !result || scrollRestored.current === scrollKey) return
    scrollRestored.current = scrollKey
    const saved = remembered.get<number | null>(scrollKey, null)
    let stop = false, tries = 0, timer = 0
    const cancel = () => { stop = true }
    const events = ['wheel', 'keydown', 'touchstart', 'pointerdown'] as const
    events.forEach(n => window.addEventListener(n, cancel, { once: true, passive: true }))
    const step = () => {
      if (stop) { scrollArmed.current = true; return }       // пользователь сам начал листать: не перебиваем
      const r = scrollRestore(saved, document.documentElement.scrollHeight, window.innerHeight)
      window.scrollTo(0, r.y)
      if (r.done || ++tries > 30) { scrollArmed.current = true; events.forEach(n => window.removeEventListener(n, cancel)); return }
      timer = window.setTimeout(step, 100)
    }
    step()
    return () => {
      clearTimeout(timer); events.forEach(n => window.removeEventListener(n, cancel))
      if (scrollKeyNow.current === scrollKey) scrollArmed.current = true      // пересчёт посреди возврата: дальше пишем позицию как обычно
    }
  }, [status.kind, result, scrollKey])

  const refreshProject = useCallback(() => api.project(project.id).then(onProject), [project.id, onProject])

  const changeParams = async (next: Params) => {
    if (research && params) {
      const traceViews = ['trace', 'buildup', 'pressure_trace']
      const sameTrace = traceViews.includes(String(next.view)) && traceViews.includes(String(params.view))
      if (next.view !== params.view && next.well === params.well && !sameTrace)
        next = { ...next, research: '', gis_seasons: [], record: '', report: '', las_curves: [], las_passes: [] }
      else if (next.well !== params.well && next.research === params.research && next.view === params.view)
        next = { ...next, research: '', gis_seasons: [], record: '', report: '', las_curves: [], las_passes: [] }
      else if (next.season !== params.season && next.research === params.research) next = { ...next, research: '' }
      if (next.record !== params.record || next.well !== params.well)
        next = { ...next, regime_windows: '', regime_mode: 'auto', trace_recovery: false, trace_depth_recovery: false, trace_rates: '', trace_pr: 0, shut_in: '', shut_end: '',
          flow_from: '', flow_to: '', flow_confirm: false, hydrostatic_confirm: false, horner_confirm: false }
      if (next.research !== params.research || next.well !== params.well || next.season !== params.season)
        next = { ...next, diagnosis_order: false, diagnosis_steady: false, diagnosis_windows: '', diagnosis_journal: '', diagnosis_modes: '',
          pressure_static_window: '', pressure_reservoir_source: 'report', pressure_flow_record: '', pressure_static_record: '', pressure_static_confirm: false }
    }
    for (const p of spec.params) {
      if (p.setting && next[p.name] !== params?.[p.name]) {
        try { onProject(await api.saveSettings(project.id, { [p.setting]: next[p.name] })) }
        catch (e) { setToast({ text: (e as Error).message, undo: false }); return }
      }
    }
    setParams(next)
  }
  const setStageBoundary = (time: number) => {
    if (!params || !stagePick) return
    const second = Math.round(time / 1000) * 1000
    const first = stagePick.start
    if (first === undefined) {
      setStagePick({ ...stagePick, start: second })
      return
    }
    if (second <= first) {
      setToast({ text: 'Укажите конец позже начала режима.', undo: false })
      return
    }
    const format = (value: number) => new Date(value).toISOString().slice(0, 19).replace('T', ' ')
    if (params.view === 'trace') {
      const start = format(first), end = format(second)
      if (stagePick.kind === 'recovery') changeParams({ ...params, trace_recovery: true, trace_depth_recovery: false, shut_in: start, shut_end: end, horner_confirm: false })
      else if (stagePick.kind === 'flow') changeParams({ ...params, flow_from: start, flow_to: end, flow_confirm: false })
      else {
        const lines = params.regime_mode === 'manual' ? String(params.regime_windows || '').split('\n').filter(Boolean) : []
        if (lines.some(line => {
          const [, from = '', to = ''] = line.split(';').map(field => field.trim().replace(' ', 'T'))
          return Date.parse(from + 'Z') < second && Date.parse(to + 'Z') > first
        })) {
          setToast({ text: 'Интервал пересекается с размеченным режимом.', undo: false })
          return
        }
        const windows = [...lines, `Режим ${lines.length + 1}; ${start}; ${end}`].join('\n')
        if (windows.length > 5000) { setToast({ text: 'Превышен лимит разметки в 5000 символов.', undo: false }); return }
        changeParams({ ...params, regime_mode: 'manual', regime_windows: windows })
      }
      setStagePick(null)
      return
    }
    const existing = String(params.diagnosis_windows || '').split('\n').filter(line => line.trim() && line.split(';')[0].trim() !== stageMode)
    const utc = (value: string) => Date.parse(value.replace(' ', 'T') + (/Z$|[+-]\d\d:\d\d$/.test(value) ? '' : 'Z'))
    if (existing.some(line => {
      const [, start = '', end = ''] = line.split(';').map(field => field.trim())
      return utc(start) < second && utc(end) > first
    })) {
      setToast({ text: 'Новый интервал пересекается с соседним режимом.', undo: false })
      return
    }
    const windows = [...existing, `${stageMode}; ${format(first)}; ${format(second)}`].join('\n')
    if (windows.length > 5000) {
      setToast({ text: 'Текст разметки превышает 5000 символов.', undo: false })
      return
    }
    setStagePick(null)
    void changeParams({ ...params, diagnosis_windows: windows })
  }
  // Единая история раздела: параметры и фильтры, макет графика и исключения точек откатываются Ctrl+Z / Ctrl+Y (журнал очищается при смене раздела и проекта).
  const pageUndo = useUndo({ onNotice: text => setToast({ text, undo: false }) })
  const latest = useRef({ params, changeParams })
  latest.current = { params, changeParams }
  const paramsKey = JSON.stringify(params ?? null)
  const stableParams = useMemo(() => params, [paramsKey])   // eslint-disable-line react-hooks/exhaustive-deps
  useUndoValue(stableParams, p => { if (p) void latest.current.changeParams(p) }, pageUndo, builder ? 'правка графика' : 'изменение параметров', project.id + spec.id + resets + (params ? '+' : '-'))

  const exclusionDone = async (text: string, undo = true) => {
    setToast({ text, undo })
    await refreshProject()          // новая ревизия → пересчёт
  }
  const excludePoint = async (dataset: string, id: string) => {
    try {
      const r = await api.exclude(project.id, dataset, [id], [], 'Исключено кликом на графике')
      if (r.added) {
        pageUndo.push(swapEntry('исключение точки', (add, remove) => api.exclude(project.id, dataset, add, remove, 'Исключено кликом на графике').then(refreshProject), [id], []))
        await exclusionDone(`Точка исключена. Всего исключено: ${r.excluded}.`)
      }
    } catch (e) { setToast({ text: (e as Error).message, undo: false }) }
  }
  // последний список подтверждённых точек, сохранённый в этой сессии: два подтверждения подряд не затирают друг друга
  const confirmed = useRef<{ pid: string; ids: string[] } | null>(null)
  const confirmPoint = async (dataset: string, id: string) => {
    if (dataset !== 'gdi') return
    const done = confirmed.current?.pid === project.id ? confirmed.current.ids
      : (project.settings.gdi_confirmed_points as string[] | undefined) ?? []
    if (done.includes(id)) return
    const ids = [...done, id]
    confirmed.current = { pid: project.id, ids }
    try {
      onProject(await api.saveSettings(project.id, { gdi_confirmed_points: ids }))
      setToast({ text: 'Точка подтверждена: остаётся в расчетах и на графике без красной подсветки.', undo: false })
    } catch (e) { confirmed.current = null; setToast({ text: (e as Error).message, undo: false }) }
  }
  const applyTable = (dataset: string) => async (add: string[], remove: string[], reason: string) => {
    const r = await api.exclude(project.id, dataset, add, remove, reason)
    if (r.added || r.removed) pageUndo.push(swapEntry('фильтр точек', (a, rm) => api.exclude(project.id, dataset, a, rm, reason).then(refreshProject), add, remove))
    await exclusionDone(`Фильтр сохранен: исключено ${r.added}, возвращено ${r.removed}. Кривые и таблицы пересчитаны.`)
  }
  const assignGroups = async (changes: Assignments, journal: string) => {
    onProject(await api.assignGroups(project.id, changes, journal))      // новая ревизия → пересчёт
    setToast({ text: `Сохранено назначений: ${Object.keys(changes).length}. Группы обновлены во всех разделах.`, undo: false })
  }
  const assignCategories = async (changes: Assignments) => {
    onProject(await api.assignCategories(project.id, changes))
    setToast({ text: `Сохранено категорий: ${Object.keys(changes).length}. Их видит и версия 5.8.`, undo: false })
  }
  const assignWellCategories = async (changes: Assignments) => {
    onProject(await api.assignWellCategories(project.id, changes))
    setToast({ text: `Сохранено категорий скважин: ${Object.keys(changes).length}. Снятая правка возвращает подсказку.`, undo: false })
  }
  const assignGisComments = async (changes: Assignments) => {
    onProject(await api.assignGisComments(project.id, changes))
    setToast({ text: `Сохранено комментариев: ${Object.keys(changes).length}. Пустой текст снимает комментарий.`, undo: false })
  }
  const assignWfStatus = async (changes: Assignments) => {
    onProject(await api.assignWfStatus(project.id, changes))
    setToast({ text: `Сохранено ручных значений ВФ: ${Object.keys(changes).length}. Пустое значение возвращает подсказку.`, undo: false })
  }
  const undo = async () => {
    try {
      const r = await api.undo(project.id)
      await exclusionDone(r.removed ? `Возвращено точек: ${r.removed}.` : 'Отменять нечего.', false)
    } catch (e) { setToast({ text: (e as Error).message, undo: false }) }
  }
  const saveView = async () => {
    if (!params) return
    try {
      onProject(await api.saveState(project.id, spec.id, params, panel))
      setSaved(await api.savedState(project.id, spec.id, panel))
      setToast({ text: research ? 'Вариант ГДИ принят и записан в проект.'
        : 'Сохранено в проекте; параметры будут открываться по умолчанию.', undo: false })
    } catch (e) { setToast({ text: (e as Error).message, undo: false }) }
  }
  const reset = () => { changeParams(withSettings(spec, defaults(spec), project)); setResets(n => n + 1) }

  if (!params) return <p className="muted loading-line">Загрузка…</p>

  const changed = hasAuto || JSON.stringify(params) !== JSON.stringify(withSettings(spec, defaults(spec), project))
  const selectable = !!result?.charts.some(c => c.series.some(s => s.ids))
  const sendChart = (i: number) => {
    const chart = exportable[i]
    if (computed.current && chart) openExport({ project: project.id, module: spec.id, chart: chart.id, params: computed.current })
  }
  const jump = (index: number) => {
    if (!result) return
    const table = result.tables[index - result.charts.length]
    if (table) {
      if (mode === 'charts') setDisplay('tables')
      selectTable.current?.(table.id)
    } else {
      if (mode === 'tables') setDisplay('charts')
      setPage(pageOf(index, pageSize))
    }
    requestAnimationFrame(() => {
      const target = table ? tables.current : grid.current?.children[index % pageSize]
      if (target instanceof HTMLElement) {
        target.scrollIntoView({ block: 'start' })
        target.tabIndex = -1
        target.focus({ preventScroll: true })
      }
    })
  }
  const pages = Math.max(1, Math.ceil((result?.charts.length ?? 0) / pageSize))
  const shown = result?.charts.slice((Math.min(page, pages) - 1) * pageSize, Math.min(page, pages) * pageSize) ?? []

  return (
    <section className="panel">
      <div className="panel-head">
        {labelled && <strong>Панель {panel + 1}</strong>}
        {spec.group === studyGroup && <details className="study-hint"><summary>О разделе</summary>{spec.description}</details>}
        {!!(result?.charts.length || result?.tables.length) && <button type="button" className="quiet small"
          onClick={() => output.current?.scrollIntoView({ block: 'start' })}>К результатам ↓</button>}
        {result && result.charts.length + result.tables.length > 1 && <FindResult
          label="Найти график или таблицу" disabled={!!stagePick || status.kind === 'running'} onPick={jump}
          items={resultItems} />}
        <span className="spacer" />
        {groupNames.length > 1 && <GroupColorsButton groups={groupNames} onChange={() => params && run(params)} />}
        {status.kind === 'running' && <span className="pulse">Считаю…</span>}
        {status.kind === 'running' && <button type="button" className="quiet small" onClick={() => { controller.current?.abort(); setStatus({ kind: 'idle' }) }} title="Остановить расчёт; прежний результат останется на экране">Остановить</button>}
        {status.kind === 'done' && result && <span className="muted">{result.prepared ? 'Готовый расчёт' : 'Расчёт'} · {Math.round(result.elapsed_ms)} мс</span>}
        {changed && <button type="button" className="quiet" onClick={reset}>Сбросить параметры</button>}
        {!spec.auto_run && <button type="button" className="primary" onClick={() => run(params)}>Рассчитать</button>}
      </div>

      <ChartKinds spec={spec} values={params} onChange={changeParams} />
      {research && (params.view !== 'trace'
        ? <button type="button" className="quiet" onClick={() => changeParams({ ...params, view: 'trace' })}>ГДИ по манометрам</button>
        : <p>Выберите запись или загрузите файл. Проверьте границы режимов на первом графике. Включите пересчёт на глубину и при наличии остановки выделите КВД.</p>)}
      {research && <details className="study-import"><summary>Загрузить записи, отчёты или LAS</summary><ResearchImport key={project.id} project={project.id}
        view={String(params.view)} well={String(params.well ?? '')} onProject={(updated, well, record, target, inputs) => {
          onProject(updated)
          setParams(old => old && (old.view === 'trace' && (target === 'gdi' || target === 'reports')
            ? old
            : { ...old, view: target, well, record, research: '', report: '', season: '', las_curves: [],
            las_passes: [], ...inputs, ...(target === 'trace' ? { regime_mode: 'auto', trace_overlay: true, regime_windows: '', trace_recovery: false, trace_depth_recovery: false, trace_rates: '', trace_pr: 0, shut_in: '', shut_end: '',
              flow_from: '', flow_to: '', flow_confirm: false, hydrostatic_confirm: false, horner_confirm: false } : {}) }))
        }} /></details> }


      {research && params.view === 'trace' &&
        <GaugeInputs key={JSON.stringify([project.id, project.revision, params.well, params.record])} project={project.id} params={params}
          apply={inputs => changeParams({ ...params, ...inputs, trace_convert: true })} />}
      {research && (params.view === 'trace' || params.view === 'pressure_trace' || (params.view === 'gdi' && params.variant === 'trace')) &&
        <GasPassport key={project.id} project={project.id} apply={gas_gravity => changeParams({ ...params, gas_gravity, trace_convert: true })} />}
      {/* ключ с ревизией: после смены групп списки «Скважины» берутся заново; фильтр скважин — часть параметров этой вкладки */}
      {!builder && <ParamBar key={`${resets}:${project.revision}`} spec={spec} project={project.id} panel={panel} values={params} revision={project.revision}
            onChange={changeParams} />}

      <div className="toolbar">
        {builder && <WellFilter project={project.id} revision={project.revision} value={params.well_filter as WellFilterValue | null}
          onChange={v => changeParams({ ...params, well_filter: v })} />}
        {research && params.view === 'gdi' && !!params.well && <a className="study-link"
          href={'#/gdi?well=' + encodeURIComponent(String(params.well))}>Сравнить ГДИ скв. {String(params.well)} →</a>}
        {['gdi', 'gdi_trend'].includes(spec.id) && Array.isArray(params.wells) && params.wells.length === 1 &&
          <a className="study-link" href={'#/research?well=' + encodeURIComponent(String(params.wells[0]))}>
            Интерпретация скв. {String(params.wells[0])} →
          </a>}
        {['gdi', 'gdi_trend'].includes(spec.id) &&
          <a className="study-link" href={'#/research?view=gdi&variant=screened' +
            (Array.isArray(params.wells) && params.wells.length === 1 ? '&well=' + encodeURIComponent(String(params.wells[0])) : '')}>
            Входной контроль ГДИ →
          </a>}
        {selectable && (
          <label className={'toggle mode' + (excludeMode ? ' on' : '')}>
            <input type="checkbox" checked={excludeMode} onChange={e => setExcludeMode(e.target.checked)} />
            <span>Исключать точки кликом</span>
          </label>
        )}
        {project.excluded > 0 && <button type="button" className="quiet" onClick={undo}>Отменить последнее исключение</button>}
        {project.excluded > 0 && <span className="muted">Исключено в проекте: {project.excluded}</span>}
        <span className="spacer" />
        {saved && saved.history.length > 0 && (
          <label className="inline-field">Сохраненный расчет
            <select value="" onChange={e => {
              const item = saved.history[Number(e.target.value)]
              if (item) changeParams(withSettings(spec, { ...defaults(spec), ...item.params }, project))
            }}>
              <option value="">открыть…</option>
              {saved.history.map((h, i) => <option key={i} value={i}>{formatDate(h.date)}{research && h.params.research ? ' · ' + String(h.params.research).split(' [')[0] : ''}</option>)}
            </select>
          </label>
        )}
        {research && params.view === 'trace' && params.regime_mode === 'auto' && status.kind === 'done' &&
          result?.tables.some(t => t.id === 'trace-regime-analysis') && (
          <button type="button" className="quiet" onClick={() => {
            const found = result.tables.find(t => t.id === 'trace-regime-analysis')
            if (!found) return
            const [names, starts, ends] = found.rows
            const lines = names.flatMap((name, i) => starts[i] === ends[i] ? [] : [`${name}; ${starts[i]}; ${ends[i]}`])
            const manual = lines.join('\n')
            if (manual.length > 5000) {
              setToast({ text: 'Слишком много интервалов для переноса одним полем. Скопируйте нужные строки из таблицы.', undo: false })
              return
            }
            changeParams({ ...params, regime_mode: 'manual', regime_windows: manual })
          }}>Править предложенные границы</button>)}
        {research && <button type="button" className="quiet" onClick={() => openSecondWindow(spec.id)}>В отдельное окно</button>}
        <UndoButtons undo={pageUndo} />
        {result && spec.save_label && (!research || (params.view === 'gdi' && status.kind === 'done' && result.charts.length > 0)) && <button type="button" className="quiet" onClick={saveView}>{spec.save_label}</button>}
        {spec.id === 'withdrawal-planning' && <>
          <button type="button" className="quiet" onClick={() =>
            api.withdrawalFile('schedule-template', project.id, params).catch(e => setToast({text: e.message, undo: false}))}>
            Шаблон проектных расходов
          </button>
          {status.kind === 'done' && result?.tables.some(t => t.id === 'withdrawal-wells' && t.columns.some(c => c.key === 'rate')) &&
            <button type="button" className="primary" title="SCHEDULE · METRIC. Конец сезона включительно"
              onClick={() => api.withdrawalFile('schedule', project.id, params, result.revision).catch(e => setToast({text: e.message, undo: false}))}>
              Скачать INCLUDE
            </button>}
        </>}
        {spec.id === 'production_lab' && result && status.kind === 'done' && result.tables.length > 0 && (
          <button type="button" className="primary" title="Сводка, тепловая карта, редактируемые графики и все таблицы в одной книге"
            onClick={() => api.exportLab(project.id, params, result.revision).catch(e => setToast({ text: (e as Error).message, undo: false }))}>
            Отчёт фонда XLSX
          </button>
        )}
        {status.kind === 'done' && result && exportable.length > 0 && (exportable.length === 1
          ? <button className="quiet" type="button" onClick={() => sendChart(0)}>В экспорт графика</button>
          : <FindResult label="В экспорт графика" items={resultItems.filter((_, i) => result.charts[i] && !result.charts[i].figure)}
              onPick={sendChart} />)}
        {result && result.tables.length > 0 && (
          <button type="button" className="quiet" onClick={() => api.exportTables(spec.id, project.id, params, undefined, 'xlsx', undefined, result.revision).catch(e => setToast({ text: (e as Error).message, undo: false }))}>
            Все таблицы XLSX
          </button>
        )}
        {result && !builder && (
          <button type="button" className="quiet" title="Данные вкладки с учётом исключённых точек, в структуре книги импорта"
            onClick={() => saveLink(projectsApi.correctedDbUrl(project.id, spec.id))}>Исправленная БД XLSX</button>
        )}
      </div>

      <div className={builder ? 'builder-layout' : 'panel-output'}>
      {builder && <ChartBuilder key={resets} project={project.id} revision={project.revision} value={params.layout}
        onChange={layout => changeParams({ ...params, layout })} />}
      <div className={builder ? 'builder-chart' : 'panel-output'}>
      {status.kind === 'error' && (
        <div className={'note ' + (status.missing ? 'info' : 'warning')} role="alert">
          {status.message}
          {status.missing && <> <a href={spec.needs.includes('pressure_match') ? '#/@import/pressure' : '#/@import'}>Открыть импорт</a></>}
          {status.code === 500 && (
            <div style={{ marginTop: 6, display: "flex", gap: 8 }}>
              <button type="button" className="quiet" onClick={() => saveLink(projectsApi.logUrl)}>Скачать журнал</button>
              <button type="button" className="quiet" onClick={() => { navigator.clipboard?.writeText(status.message).catch(() => undefined) }}>Копировать текст ошибки</button>
            </div>
          )}
        </div>
      )}

      {!result && status.kind === 'running' && (
        <div className="skeleton-page" aria-busy="true" aria-label="Идёт расчёт">
          <div className="skeleton" /><div className="skeleton tall" /><div className="skeleton tall" />
        </div>
      )}

      {result && (
        <div ref={output} className={'results' + (status.kind === 'running' ? ' stale' : '')}>
          {!!result.summary?.length && (
            <dl className="summary-strip" aria-label="Итоги выборки">
              {result.summary.map(st => (
                <div key={st.label} title={st.hint || undefined}><dt>{st.label}</dt><dd>{st.value}</dd></div>
              ))}
            </dl>
          )}
          {result.notes.map((n, i) => <div key={i} className={'note ' + n.level}>{n.text}</div>)}
          {spec.id === 'gdi' && status.kind === 'done' && result.tables.filter(t => t.id === 'gdi-stability').map(t => {
            const field = (name: string) => t.rows[t.columns.findIndex(c => c.key === name)]
            const wells = field('well'), errors = field('error')
            return <label className="toolbar" key={t.id}>Открыть исследование
              <select value="" onChange={event => { if (event.target.value) location.hash = event.target.value }}>
                <option value="">По убыванию максимальной ошибки…</option>
                {field('card').map((card, i) => <option key={String(card)}
                  value={'#/research?' + new URLSearchParams({well: String(wells[i]), card: String(card)})}>
                  {String(card).split(' [')[0]} · {typeof errors[i] === 'number' ? Number(errors[i]).toFixed(1) + ' %' : field('status')[i]}
                </option>)}
              </select>
            </label>
          })}
          {research && params.view === 'trace' && status.kind === 'done' && result.charts.length > 0 &&
            <div className="toolbar">
              {stagePick ? <>
                <strong role="status">Нажмите на первом графике {stagePick.start === undefined ? 'начало' : 'конец'} интервала · UTC</strong>
                <button type="button" className="quiet" onClick={() => setStagePick(null)}>Отмена</button>
              </> : <>
                <button type="button" onClick={() => { setPage(1); setStagePick({ kind: 'mode' }) }}>{params.regime_mode === 'manual' ? 'Добавить режим' : 'Разметить режимы вручную'}</button>
                <button type="button" className="quiet" onClick={() => { setPage(1); setStagePick({ kind: 'recovery' }) }}>Выделить КВД</button>
                {!!params.trace_convert && params.pressure_method === 'two_sections' &&
                  <button type="button" className="quiet" onClick={() => { setPage(1); setStagePick({ kind: 'flow' }) }}>Интервал постоянного Q</button>}
              </>}
            </div>}
          <CommandBar result={result} project={project.id} onDone={text => exclusionDone(text, false)} onError={text => setToast({ text, undo: false })} />
          {research && params.view === 'gdi' && status.kind === 'done' &&
            (result.tables.some(table => table.id === 'research-stage-proposals') || result.charts.some(chart => chart.id.includes('-trace-'))) && (
            <div className="toolbar" aria-label="Границы режимов ГДИ">
              {result.tables.some(table => table.id === 'research-stage-proposals') && (
                <button type="button" className="quiet" onClick={() => {
                  const [modes, starts, ends] = result.tables.find(table => table.id === 'research-stage-proposals')!.rows
                  const existing = String(params.diagnosis_windows || '').trim()
                  const windows = [existing, ...modes.map((mode, i) => `${mode}; ${starts[i]}; ${ends[i]}`)].filter(Boolean).join('\n')
                  if (windows.length > 5000) {
                    setToast({ text: 'Подтвердите выбранные интервалы по одному на графике.', undo: false })
                    return
                  }
                  setStagePick(null)
                  void changeParams({ ...params, diagnosis_windows: windows })
                }}>Подтвердить предложенные границы</button>
              )}
              {result.charts.some(chart => chart.id.includes('-trace-')) && <>
              <label className="inline-field">Строка режима
                <select value={stageMode} onChange={event => { setStageMode(event.target.value); setStagePick(null) }}>
                  {result.tables.find(table => table.id === 'research-diagnostics')?.rows[0].map(mode =>
                    <option key={String(mode)} value={String(mode)}>{String(mode)}</option>)}
                </select>
              </label>
              <button type="button" className="quiet" aria-pressed={!!stagePick}
                onClick={() => setStagePick(stagePick ? null : {})}>{stagePick ? 'Отменить разметку' : 'Задать границы на графике'}</button>
              {stagePick && <span role="status">{stagePick.start === undefined
                ? 'Щёлкните начало режима на графике давления.'
                : 'Щёлкните конец режима на графике давления.'}</span>}
              </>}
            </div>)}
          {canSwitch && <div className="result-mode segmented" role="group" aria-label="Вид результата">
            {([['charts', 'Графики'], ['tables', 'Таблицы'], ['both', 'Вместе']] as const).map(([id, title]) =>
              <button type="button" key={id} disabled={!!stagePick} aria-pressed={mode === id}
                onClick={() => setDisplay(id)}>{title}</button>)}
          </div>}
          {result.charts.length > 0 && (
            <div className="result-charts" hidden={mode === 'tables'}>
              {excludeMode && <div className="note info">Щелкните по измеренной точке, чтобы исключить ее из расчета. Расчетные кривые и серые исключенные точки не выбираются.</div>}
              {result.charts.length > 1 && (
                <div className="chart-bulk">
                  <button type="button" className="quiet" onClick={() => api.exportCharts(spec.id, project.id, params!, 'zip').catch(e => setToast({ text: (e as Error).message, undo: false }))}
                    title="Все графики результата: по PNG-файлу на график, одним ZIP">Все PNG (ZIP)</button>
                  <button type="button" className="quiet" onClick={() => api.exportCharts(spec.id, project.id, params!, 'sheet', columns || 2).catch(e => setToast({ text: (e as Error).message, undo: false }))}
                    title="Все графики одним листом PNG; в ряд — как выбрано справа (по ширине — 2)">Плитка PNG</button>
                  <button type="button" className="quiet" onClick={() => window.print()} title="Печать страницы с графиками">Печать</button>
                </div>
              )}
              {result.charts.length > 1 && (
                <label className="inline-field chart-columns">В ряд
                  <select value={columns} onChange={e => chartColumns.set(Number(e.target.value))}>
                    <option value={0}>по ширине</option><option value={1}>1</option><option value={2}>2</option><option value={3}>3</option>
                  </select>
                </label>
              )}
              <div ref={grid} className={'chart-grid' + (columns ? ' fixed-cols' : '')} style={columns ? ({ '--cols': columns } as React.CSSProperties) : undefined}>
                {shown.map(c => c.figure ? (
                  <FigureView key={c.id} chart={c} module={spec.id} />
                ) : c.strips ? (
                  <StripView key={c.id} chart={c} module={spec.id}
                    onCopy={() => api.chartPng(spec.id, project.id, params, c.id)}
                    onDownload={(format, dpi) => api.exportChart(spec.id, project.id, params, c.id, format, dpi)} />
                ) : c.heat ? (
                  <HeatView key={c.id} chart={c} module={spec.id}
                    onCopy={() => api.chartPng(spec.id, project.id, params, c.id)}
                    onDownload={(format, dpi) => api.exportChart(spec.id, project.id, params, c.id, format, dpi)} />
                ) : (
                  <LazyMount key={c.id}><ChartView selectedPoint={research ? researchPoint : undefined}
                    onTimePick={research && stagePick && ((params.view === 'gdi' && c.id.includes('-trace-')) || (params.view === 'trace' && c === result.charts[0])) ? setStageBoundary : undefined}
                    onPointSelect={research ? setResearchPoint : undefined} chart={c} module={spec.id} excludeMode={excludeMode} onExclude={excludePoint} onConfirm={confirmPoint} onNote={text => setToast({ text, undo: false })}
                    mapLink={mapLink}
                    onOpenWell={spec.id === 'pressure' && params ? (well, date) => changeParams({
                      ...params, view: 'dynamics', wells: [well], groups: [], scope_groups: [], scope_wells: [], focus: `${well}|${date}` }) : undefined}
                    fetchWindow={(x0, x1, raw) => api.window(spec.id, project.id, params, c.id, x0, x1, raw, result.revision)}
                    onCopy={view => api.chartPng(spec.id, project.id, params, c.id, view)}
                    onDownload={(format, dpi, view) => api.exportChart(spec.id, project.id, params, c.id, format, dpi, view)} /></LazyMount>
                ))}
              </div>
              {result.charts.length > 1 && (
                <div className="pager">
                  <label className="inline-field">Графиков на странице
                    <select value={pageSize} onChange={e => { const v = Number(e.target.value); setPageSize(v); remembered.set('chartPage', v); setPage(1) }}>
                      {PAGE_SIZES.map(n => <option key={n} value={n}>{n}</option>)}
                    </select>
                  </label>
                  <button type="button" className="quiet" disabled={page <= 1} onClick={() => setPage(p => p - 1)}>Назад</button>
                  <span>Страница {Math.min(page, pages)} из {pages}, всего графиков {result.charts.length}</span>
                  <button type="button" className="quiet" disabled={page >= pages} onClick={() => setPage(p => p + 1)}>Вперед</button>
                </div>
              )}
            </div>
          )}
          <div ref={tables} className="result-tables" hidden={mode === 'charts' || !result.tables.length}>
          <TableDock selectRef={selectTable} tables={result.tables} scope={spec.id} render={t => (
            <TableView key={t.id} table={t} mapLink={mapLink} docked
              selectedRowId={research && t.id === 'points' ? researchPoint : undefined}
              rowHint={research ? 'Выбрать исследование или режим' : undefined}
              onRow={research && t.id === 'research-register'
                ? i => changeParams({ ...params, research: t.rows[0][i] })
                : research && t.id === 'points' ? i => setResearchPoint(t.action?.ids?.[i] ?? null) : undefined}
              customize
              onDownload={(format, view) => api.exportTables(spec.id, project.id, params, t.id, format, view, result.revision)}
              onLoad={t.deferred ? () => api.table(spec.id, project.id, params, t.id) : undefined}
              onApply={t.action?.kind === 'exclude' && t.action.dataset ? applyTable(t.action.dataset) : undefined}
              onAssign={t.action?.kind !== 'assign' ? undefined : t.action.target === 'object-categories' ? assignCategories
                : t.action.target === 'well-categories' ? assignWellCategories
                : t.action.target === 'wf-status' ? assignWfStatus
                : t.action.target === 'gis-comments' ? assignGisComments : assignGroups} />
          )} />
          </div>
        </div>
      )}
      </div>
      </div>

      {toast && (
        <div className="toast" role="status">
          <span>{toast.text}</span>
          {toast.undo && <button type="button" onClick={() => { setToast(null); undo() }}>Отменить</button>}
          <button type="button" aria-label="Закрыть" onClick={() => setToast(null)}>×</button>
        </div>
      )}
    </section>
  )
}
