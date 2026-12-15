import { saveUrlAs } from './desktopDownload'
// Клиент API разделов «Проекты», «Настройки» и «Экспорт» (atlas/api_projects.py, atlas/api_export.py).
import { ApiError, type Chart, type Project } from './api'
import { classicMenu, menuPrefs } from './menuPrefs'
import type { Finding, SceneElement } from './exportStageLogic'

export type Form = Record<string, unknown>

export interface SavedExport { name: string; bytes: number; modified: string }
export interface ProjectDetails extends Project {
  version: string | null
  menu: string[]
  panels: Record<string, unknown>
  pages: string[]
  default_pages: string[]
  always_pages: string[]
  visible_pages: string[]
  exports: SavedExport[]
  log: boolean
}
export interface RestorePreview {
  kind: 'backup' | 'legacy'
  info: Record<string, unknown>
  count: number
  files?: { name: string; bytes: number }[]
  columns?: string[]
  rows?: string[][]
}
export interface DataVersion {
  snapshot: string; date: string; action: string; revision: number | null; rows: Record<string, number>
  current: boolean; before: string | null
}
export interface DatasetItem { key: string; label: string; rows: number }
export interface DatasetOption extends DatasetItem { tables: string[] }
export interface DatasetPlan { items: DatasetItem[]; total: number }
export interface DatasetDeleted { project: Project; deleted: DatasetItem[]; total: number; backup: string; undo: string | null }
export interface Caption { section: string; start: number; template: string }
export interface ExportChoices {
  modules: { id: string; label: string }[]
  default_modules: string[]
  wells: Record<string, string[]>
  groups: Record<string, string[]>
  mapping: Record<string, string>
  periods?: Record<'withdrawal' | 'injection', string[]>
  gdi_seasons?: string[]
  gdi_krs_years?: string[]
  gdi_krs_periods?: string[]
  gdi_methods?: string[]
  horizons?: string[]
  working?: string[]
  response_dates?: string[]
  water?: { periods: string[] }
  dashboard_periods?: Record<'withdrawal' | 'injection', string[]>
  asof?: string
  dashboard_charts?: { id: string; label: string }[]
  two_panels: Record<string, boolean>
  has_elpro?: boolean
  captions: Record<string, Caption>
  presets: Record<string, Form>
  style: Record<string, boolean>
  /** Данные ГГХ проекта: скважины, их горизонты и число замеров (блок «Графики ГГХ для отчёта»). */
  ggh?: { wells: string[]; horizon_of: Record<string, string>; points: Record<string, number> }
  gis?: { wells: string[]; seasons?: string[] }
  /** Вкладка «ГИС и ГВК: плитка ГНТ и Кг»: скважины, пачки и сезоны «Базы ГИС». */
  gis_tiles?: { wells: string[]; packs: string[]; seasons: string[] }
}
export interface ExportPlan { modules: string[]; charts: { name: string; module: string }[]; tables: string[]; note: string }
export interface ExportResult {
  files: string[]; planned: number; completed: number; chart_files: number
  errors: { 'График': string; 'Формат': string; 'Ошибка': string }[]
  /** Проверка раскладки Word (atlas/word_export.check_layout): что не вошло в ячейку или на лист. */
  layout_checks?: LayoutCheck[]
}

/** Находки проверки качества графиков плана выгрузки (POST /export/quality): только графики с замечаниями. */
export interface QualityReport {
  checked: number; with_findings: number; errors: { 'График': string; 'Ошибка': string }[]
  charts: { name: string; module: string; findings: { key: string; code: string; level: 'warn' | 'info'; text: string }[] }[]
}

export interface LayoutCheck { code: string; level: 'warn' | 'info'; text: string; items: string[] }

async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response
  try {
    response = await fetch(path, init)
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(0, 'Нет связи с ядром. Проверьте, что окно сервера открыто.')
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new ApiError(response.status, body.error ?? `Ошибка ${response.status}`)
  }
  return response
}
const request = async <T,>(path: string, init?: RequestInit): Promise<T> => (await send(path, init)).json() as Promise<T>
const json = (method: string, body: unknown): RequestInit =>
  ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
const upload = (file: File): RequestInit =>
  ({ method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file })
const P = (pid: string) => `/api/projects/${pid}`

/** Скачивание через ссылку: большой файл не держится в памяти страницы. */
export function saveLink(url: string) {
  saveUrlAs(url).catch(() => undefined)  // ошибку уже показал toast
}

export const projectsApi = {
  create: (name: string) => request<Project>('/api/projects', json('POST', { name })),
  details: (pid: string) => request<ProjectDetails>(`${P(pid)}/details`),
  setObject: (pid: string, object: string, revision: number) => request<Project>(`${P(pid)}/object`, json('POST', { object, revision })),
  rename: (pid: string, name: string, revision: number) => request<Project>(`${P(pid)}/rename`, json('POST', { name, revision })),
  copy: (pid: string, engine?: 'duckdb' | 'parquet') => request<Project>(`${P(pid)}/copy`, json('POST', { engine })),
  migrateDuckDB: (pid: string, revision: number) => request<Project>(`${P(pid)}/storage/duckdb`, json('POST', { revision })),
  graphCacheOptions: (pid: string) => request<{ id: string; title: string }[]>(`${P(pid)}/graph-cache`),
  prepareGraphs: (pid: string, views: { module: string; params: Record<string, unknown> }[], thin: boolean) =>
    request<{ views: { module: string; title: string; charts: number; stored: boolean; message: string }[] }>(
      `${P(pid)}/graph-cache`, json('POST', { views, thin })),
  settings: (pid: string, values: Record<string, unknown>) =>
    request<Project>(`${P(pid)}/settings`, json('PATCH', { values })),
  versions: (pid: string) => request<{ versions: DataVersion[]; keep: number }>(`${P(pid)}/versions`),
  datasets: (pid: string) => request<{ items: DatasetOption[] }>(`${P(pid)}/datasets`),
  datasetsPlan: (pid: string, keys: string[]) => request<DatasetPlan>(`${P(pid)}/datasets/delete`, json('POST', { keys })),
  datasetsDelete: (pid: string, keys: string[], revision: number) =>
    request<DatasetDeleted>(`${P(pid)}/datasets/delete`, json('POST', { keys, confirm: true, revision })),
  rollback: (pid: string, snapshot: string, revision: number) =>
    request<Project>(`${P(pid)}/rollback`, json('POST', { snapshot, revision })),
  backupUrl: (pid: string, originals: boolean) => `${P(pid)}/backup?originals=${originals ? 1 : 0}`,
  restorePreview: (file: File) =>
    request<RestorePreview>(`/api/projects/restore/preview?name=${encodeURIComponent(file.name)}`, upload(file)),
  restore: (file: File) => request<Project>(`/api/projects/restore?name=${encodeURIComponent(file.name)}`, upload(file)),
  exportUrl: (pid: string, name: string) => `${P(pid)}/exports/${encodeURIComponent(name)}`,
  logUrl: '/api/log',
  correctedDbUrl: (pid: string, module: string) => `${P(pid)}/corrected-db?module=${encodeURIComponent(module)}`,
}

export interface WordPreview {
  documents: { id: string; label: string; charts: number }[]; doc: number; page: number; pages: number; exact: boolean
  page_mm: [number, number]; image_mm: [number, number]; png: string
  layout_checks?: LayoutCheck[]
}

export interface AnyModule { id: string; title: string; group: string; order: number; ready: boolean; missing: string[] }
export interface AnySeriesItem { key: string; name: string; group: string; kind: 'points' | 'line' | 'bar' | 'box'; color: string }
export interface AnyChartInfo { group?: string; items: AnySeriesItem[]; id: string; title: string; kind: 'chart' | 'heat' | 'strips' | 'stack'; table: boolean; series: number; axes: string[]; special: boolean; facets: { name: string; values: string[] }[]; labels: Record<string, string>; range_key?: string }
export type AnySettings = Record<string, unknown>
/** Хранится в проекте (``settings.export_any``): последний выбор и настройки выгрузки каждого графика (ключ — «раздел::график»). */
export interface AnyStore { last?: { module: string; chart: string; params: Record<string, unknown> }; charts?: Record<string, AnySettings> }

/** «Любой график»: реестр графиков всех разделов и выгрузка одного графика с ручными настройками (atlas/export_any.py). */
export const anyApi = {
  modules: (pid: string) => request<{ modules: AnyModule[] }>(`${P(pid)}/export/any/modules`),
  charts: (pid: string, module: string, params: unknown) =>
    request<{ charts: AnyChartInfo[]; note: string }>(`${P(pid)}/export/any/charts`, json('POST', { module, params })),
  /** График для живого вида: оформление проекта и настройки формы на нём, оформление самого графика (settings.doc) накладывает экран. */
  chart: (pid: string, module: string, params: unknown, chart: string, settings: AnySettings) =>
    request<Chart>(`${P(pid)}/export/any/chart`, json('POST', { module, params, chart, settings })),
  /** Предпросмотр «как в файле»: рисунок PNG 150 DPI (data URL), его сцена, заметки и находки проверки качества (atlas/export_any.preview). */
  preview: (pid: string, module: string, params: unknown, chart: string, settings: AnySettings, order?: { token: string; seq: number }) =>
    request<{ image: string; scene: SceneElement[]; missing: string[]; notes: string[]; checks: Finding[]; stale?: boolean }>(`${P(pid)}/export/any/preview`, json('POST', { module, params, chart, settings, ...order })),
  file: async (pid: string, module: string, params: unknown, chart: string, settings: AnySettings) => {
    const response = await send(`${P(pid)}/export/any/file`, json('POST', { module, params, chart, settings }))
    const name = /filename\*=UTF-8''([^;]+)/.exec(response.headers.get('Content-Disposition') ?? '')
    const notes = JSON.parse(decodeURIComponent(response.headers.get('X-Atlas-Notes') ?? '[]')) as string[]
    return { blob: await response.blob(), name: name ? decodeURIComponent(name[1]) : 'график', notes }
  },
}

export const exportApi = {
  choices: (pid: string, exclusions: boolean) => request<ExportChoices>(`${P(pid)}/export/form?exclusions=${exclusions ? 1 : 0}`),
  /** Память экспорта: последние настройки вкладок и открытая вкладка (папка проекта, atlas/export_memory.py). */
  memory: (pid: string) => request<{ form: Form; tab: string | null }>(`${P(pid)}/export/memory`),
  saveMemory: (pid: string, form: Form, tab: string | null) => request<{ form: Form; tab: string | null }>(`${P(pid)}/export/memory`, json('POST', { form, tab })),
  resetMemory: (pid: string) => request<{ form: Form; tab: string | null }>(`${P(pid)}/export/memory/reset`, json('POST', {})),
  plan: (pid: string, form: Form) => request<ExportPlan>(`${P(pid)}/export/plan`, json('POST', { form })),
  preview: async (pid: string, form: Form, chart: string) =>
    URL.createObjectURL(await (await send(`${P(pid)}/export/preview`, json('POST', { form, chart }))).blob()),
  previewScene: (pid: string, form: Form, chart: string, extra: boolean) =>
    request<{ image: string; scene: SceneElement[]; missing: string[]; checks: Finding[] }>(
      `${P(pid)}/export/${extra ? 'extras-preview' : 'preview'}`, json('POST', { form, chart, scene: true })),
  extras: (pid: string, form: Form) => request<{ charts: { name: string; module: string }[] }>(`${P(pid)}/export/extras`, json('POST', { form })),
  extrasPreview: async (pid: string, form: Form, chart: string) =>
    URL.createObjectURL(await (await send(`${P(pid)}/export/extras-preview`, json('POST', { form, chart }))).blob()),
  chart: (pid: string, form: Form, chart: string, module?: string) => request<Chart>(`${P(pid)}/export/chart`, json('POST', { form, chart, module, for_format: !!module })),
  series: (pid: string, form: Form, chart?: string) => request<{ series: Record<string, string[]>; labels: Record<string, Record<string, string>>; chart: string[] }>(`${P(pid)}/export/series`, json('POST', { form, chart })),
  quality: (pid: string, form: Form) => request<QualityReport>(`${P(pid)}/export/quality`, json('POST', { form })),
  archive: (pid: string, form: Form) => request<ExportResult>(`${P(pid)}/export/archive`, json('POST', { form })),
  word: (pid: string, form: Form) => request<ExportResult>(`${P(pid)}/export/word`, json('POST', { form })),
  wordPreview: (pid: string, form: Form, doc: number, page: number, scale = 6) =>
    request<WordPreview>(`${P(pid)}/export/word-preview`, json('POST', { form, doc, page, scale })),
  pack: (pid: string, form: Form) => request<ExportResult>(`${P(pid)}/export/pack`, json('POST', { form })),
  ggh: (pid: string, form: Form) => request<ExportResult>(`${P(pid)}/export/ggh`, json('POST', { form })),
  gis: (pid: string, form: Form) => request<ExportResult>(`${P(pid)}/export/gis`, json('POST', { form })),
  gisHikg: (pid: string, form: Form) => request<ExportResult>(`${P(pid)}/export/gis-hikg`, json('POST', { form })),
  bundle: (pid: string, files: string[]) => request<{ file: string }>(`${P(pid)}/export/bundle`, json('POST', { files })),
  savePreset: (pid: string, name: string, form: Form) => request<Project>(`${P(pid)}/export/presets`, json('POST', { name, form })),
  sync: (pid: string) => request<Form>(`${P(pid)}/export/sync`),
}

/** Разделы 5.8, которым соответствуют модули и страницы 6: скрытые в «Составе меню» не показываются. */
const PAGE_OF: Record<string, string> = {
  production: 'Производительность скважин', water: 'Вынос воды и водный фактор', histograms: 'Гистограммы по эксплуатации скважин',
  gas_accounting: 'БД по учету газа', elpro_compare: 'Сравнение БД ЭЛПРО', plan_fact: 'План и факт по группам',
  gdi: 'Газодинамические исследования', gdi_trend: 'Динамика коэффициентов ГДИ', ggh: 'ГГХ',
  response: 'Графики реагирования', pressure: 'Кроссплот давлений', wells: 'Поскважинный анализ', groups: 'Группы', fund: 'Аналитика фонда',
  an_report: 'Авторский надзор: сезон', an_revision: 'Авторский надзор: ревизия КРУ', quality: 'Проверка данных',
  '@import': 'Импорт данных', '@export': 'Экспорт', exclusions: 'Исключенные точки', filter_history: 'История фильтра',
  overview: 'Обзор', '@projects': 'Проекты', '@passport': 'Паспорт скважины', '@funds': 'Настройки', '@settings': 'Настройки',
}
/** Всегда видны в меню: без них не настроить и не наполнить объект. */
export const alwaysInMenu = (id: string): boolean => PAGE_OF[id] === 'Настройки' || PAGE_OF[id] === 'Импорт данных'

/** Состав меню, который был у объекта (5.8): всё, чего нет в его списке разделов, скрыто. */
export function projectMenuHidden(project: Project | null): Set<string> {
  const menu = (project as (Project & { menu?: string[] }) | null)?.menu
  if (!menu) return new Set()
  return new Set(Object.keys(PAGE_OF).filter(id => PAGE_OF[id] && !menu.includes(PAGE_OF[id])))
}

/** Скрытые разделы и модули: выбор пользователя, меню объекта 5.8 применяется по умолчанию только в классическом режиме. */
export function hiddenPages(project: Project | null): Set<string> {
  const saved = menuPrefs.get()
  if (saved) return new Set(saved.hidden)
  return classicMenu.get() ? projectMenuHidden(project) : new Set()
}

export function inMenu(id: string, project: Project | null): boolean {
  return alwaysInMenu(id) || !hiddenPages(project).has(id)
}

export const PROJECT_PAGES = [
  { id: '@passport', title: 'Паспорт скважины' },
  { id: '@funds', title: 'Фонды скважин' },
  { id: '@export', title: 'Экспорт' },
  { id: '@projects', title: 'Проекты' },
  { id: '@settings', title: 'Настройки' },
]

export function bytes(n: number): string {
  return n < 1024 ** 2 ? `${Math.max(1, Math.round(n / 1024))} КБ` : `${(n / 1024 ** 2).toFixed(1).replace('.', ',')} МБ`
}
