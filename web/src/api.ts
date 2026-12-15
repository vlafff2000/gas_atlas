import { saveBlobAs } from './desktopDownload'
import type { Look } from './chartStyle'
// Типы повторяют atlas/contract.py. Интерфейс не знает о конкретных модулях.

export type DatasetKind = string

export interface Option { value: unknown; label: string }
export interface Param {
  name: string
  label: string
  kind: 'number' | 'integer' | 'boolean' | 'choice' | 'multi' | 'date' | 'text' | 'map' | 'file' | 'json'
  default: unknown
  help: string
  formula: string
  example: string
  options: Option[]
  source: { dataset: DatasetKind; column: string } | null
  minimum: number | null
  maximum: number | null
  step: number | null
  unit: string
  setting: string | null
  section: string
  dynamic: boolean
  depends: string[]
  auto: string
  prefix: string
  requires_dataset: string
  empty: string
  show_if: Record<string, unknown> | Record<string, unknown>[] | null
  chart_kind: boolean
  wells_picker: boolean
  extensions: string
}
export interface ModuleSpec {
  id: string
  title: string
  group: string
  description: string
  needs: DatasetKind[]
  optional: DatasetKind[]
  params: Param[]
  auto_run: boolean
  order: number
  panels: number
  save_label: string
}
export interface Project {
  id: string
  name: string
  /** Объект (ПХГ) проекта; если не задан — название проекта. */
  object: string
  object_set: boolean
  storage_engine?: 'parquet' | 'duckdb'
  demo: boolean
  updated: string
  revision: number
  tables: Record<string, number>
  settings: Record<string, unknown>
  excluded: number
}

export interface Column { key: string; label: string; unit: string; decimals: number | null; kind: 'text' | 'number' | 'date'; good?: number | null }
export type Cell = string | number | boolean | null
export interface TableAction {
  kind: 'exclude' | 'assign'; dataset: string | null; id_column: string; label: string; reason: string
  checked_column: string; reason_editable: boolean; ids: string[]; checked: boolean[] | null
  column?: string
  // assign: значения полей по строкам, какие из них правятся, что отправлять, запись журнала
  fields: string[]; editable: string[]; submit: 'changed' | 'all'; journal: string; values: Record<string, Cell[]>
  target: 'groups' | 'object-categories' | 'well-categories' | 'gis-comments' | 'wf-status'   // куда уходят назначения: группы скважин, категории объектов кроссплота или ручные категории скважин фонда
}
export type Assignments = Record<string, Record<string, string>>
export interface TableViewOptions { columns: string[]; decimals: number | null }
export interface Table {
  hasFormulas?: boolean
  id: string; title: string; columns: Column[]; rows: Cell[][]; count: number
  note: string; collapsed: boolean; action: TableAction | null
  header?: [string, number][][]   // объединённая шапка над подписями колонок: (подпись, пролёт)
  deferred?: boolean   // большая свёрнутая таблица: строки подгружаются при раскрытии (count — сколько их всего)
  styles?: TableStyle[]   // заливка и цвет шрифта строк или ячеек, как в XLSX
  merges?: TableMerge[]   // объединённые ячейки, как в XLSX (строки first..last, колонки подряд)
}
export interface TableStyle { rows: number[]; fill: string; font: string; columns: string[]; border: string }
export interface TableMerge { first: number; last: number; columns: string[] }
/** Ручное оформление оси; пусто — авто (atlas/chart_style.py). */
export type TickMark = 'out' | 'in' | 'cross' | 'none'
export interface AxisStyle {
  surface_pressure_tick_color?: string; surface_pressure_line_color?: string; surface_pressure_title?: string; surface_pressure_color?: string; surface_pressure_font?: string; surface_pressure_size?: number
  surface_pressure_rotation?: number; surface_pressure_visible?: boolean; surface_pressure_bold?: boolean; surface_pressure_italic?: boolean
  surface_level_tick_color?: string; surface_level_line_color?: string; surface_level_title?: string; surface_level_color?: string; surface_level_font?: string; surface_level_size?: number
  surface_level_rotation?: number; surface_level_visible?: boolean; surface_level_bold?: boolean; surface_level_italic?: boolean
  title_visible?: boolean; decimals?: number; date_format?: string; font?: string; tick_size?: number; title_size?: number
  title_bold?: boolean; title_italic?: boolean; tick_bold?: boolean; tick_italic?: boolean
  // модель v2 (atlas/chart_style.py): деления, линия оси, поворот подписей, единицы отображения, положение названия, доп. шаг, пересечение
  ticks?: TickMark; minor_ticks?: TickMark; line?: boolean; line_color?: string; line_width?: number; label_rotate?: number
  units?: 'auto' | 'thousands' | 'millions' | 'billions'; title_place?: 'end' | 'middle'; minor_step?: number; cross?: number
  calendar_step?: { unit: 'year' | 'month' | 'week' | 'day'; n: number }
  calendar_minor_step?: AxisStyle['calendar_step']
  category_names?: Record<string, string>; category_wrap?: number   // подписи категорий оси X: «было → стало» и перенос по ширине (atlas/category_labels.py)
  manual_title?: boolean                       // название оси задано вручную: главнее автоматических надписей (единиц)
  positive?: boolean                           // числа без минуса в подписях и подсказках
  fit?: 'auto' | 'zero' | 'data' | 'data-zero' | 'data-exact'               // подбор пределов: авто, авто от нуля, по данным (atlas/axis_fit.py)
  break_lo?: number; break_hi?: number         // разрыв оси: вырезаемый диапазон (мс у оси дат)
}
/** Ручное оформление графика: заголовок, шрифты, легенда, сетка, фон (atlas/chart_style.py). */
/** Аннотация графика (atlas/chart_style.py): линия уровня, полоса или подпись в координатах данных; числа и даты — текстом, как границы осей. */
export interface Annotation {
  kind: 'hline' | 'vline' | 'hband' | 'vband' | 'text'
  value?: string; to?: string; x?: string; y?: string; text?: string
  color?: string; width?: number; dash?: string; size?: number
  opacity?: number; text_color?: string; font?: string; bold?: boolean; italic?: boolean; rotation?: number
}
export interface ChartStyle {
  y_fit?: AxisStyle['fit']
  y_intervals?: number
  title_visible?: boolean; title_font?: string; title_size?: number; title_bold?: boolean; title_color?: string; title_align?: 'left' | 'center' | 'right'
  font?: string; text_color?: string; legend?: 'bottom' | 'top' | 'right' | 'left' | 'hide'; legend_font?: string; legend_size?: number
  grid?: 'both' | 'h' | 'v' | 'none'; grid_color?: string; background?: string; plot_background?: string
  grid_width?: number; minor_grid?: 'show' | 'hide'; minor_grid_color?: string; minor_grid_width?: number
  // модель v2: подзаголовок, легенда слева, колонки, рамка и фон легенды, штрих сетки, рамки рисунка и области построения
  subtitle?: string; subtitle_size?: number; legend_columns?: number; legend_border?: boolean; legend_background?: string
  grid_dash?: string; minor_grid_dash?: string; border_color?: string; border_width?: number; plot_border_color?: string; plot_border_width?: number
  fresh_colors?: string[]     // цвета кривых по свежести: самая свежая — первый, вторая — второй…; ручной цвет ряда главнее
  group_digits?: boolean      // false — в файлах числа без разрядов; по умолчанию разряды включены
  // тепловая карта (atlas/heat_scale.py)
  heat_scale?: 'orange' | 'blue' | 'green' | 'redgreen' | 'gray'; heat_reverse?: boolean; heat_min?: number; heat_max?: number
  heat_values?: boolean; heat_cell_size?: number; heat_missing?: string; heat_bar?: 'right' | 'bottom' | 'hide'
  heat_sort?: 'sum' | 'name'; heat_totals?: 'rows' | 'cols' | 'both'; heat_total?: 'sum' | 'mean'
  // столбцы со стопкой и числами в сегментах
  table_cells?: 'count' | 'wells'; segment_narrow?: number; segment_callouts?: 'box' | 'dot'; segment_text_size?: number
  // полосы «скважины × сезоны»
  strip_per_row?: number; strip_order?: 'rows' | 'count' | 'number'; strip_counts?: boolean; strip_legend?: boolean; strip_missing?: string; strip_empty_color?: string
  annotations?: Annotation[]
}
export interface Axis {
  surface?: boolean                    // шкала уровня и избыточного давления: два отдельных названия
  color?: string                       // цвет правой шкалы под один ряд; пусто — по умолчанию
  style?: AxisStyle                    // ручное оформление оси (конструктор): знаки, шрифт, размеры
  label: string; unit: string; scale: 'value' | 'log' | 'time' | 'category'; inverse: boolean; from_zero: boolean
  step: number | null; categories: string[] | null; minimum: number | null; maximum: number | null
  /** Что подобрал общий автоподбор шкал (atlas/axis_auto.py): значения, число делений общей сетки, код причины, размах данных. */
  auto?: {
    min?: number; max?: number; step?: number; requested_step?: number; data_hi?: number; n: number | null; zero: boolean; why: string; lo: number | null; hi: number | null; anchor: boolean
    /** Подсказки подбора: выброс, сжимающий остальные данные, с предлагаемыми пределами (решает инженер). */
    hints?: { kind: 'outlier'; count: number; values: number[]; share: number; min: number; max: number }[]
  } | null
}
export interface Series {
  name: string; kind: 'points' | 'line' | 'bar' | 'box'; group: string; dashed: boolean; dash: string; width: number
  legend: boolean; tooltip: string
  color: string; symbol: 'circle' | 'square' | 'diamond' | 'triangle'; hollow: boolean; opacity: number
  x: Cell[]; y: Cell[]; ids: string[] | null; labels: string[] | null; dataset: string | null
  markers: boolean; transition?: boolean; axis: 'y' | 'y2' | 'y3' | 'y4' | 'y5'; stack?: string
  fill?: boolean; step?: boolean            // линия с заливкой (область) и ступенчатая линия (конструктор графиков)
  suspect?: boolean                         // сомнительные точки выбросов: двойной щелчок снимает сомнение
  total: number      // точек в серии на самом деле; если больше x.length — линия прорежена (М4: пики и провалы сохранены)
  facets: Record<string, string> | null     // признаки для легенды рядами: {'Скважина': '№ 101', 'Период': '2024'}
  captions?: string[] | null                // текст над каждой точкой (подписи причин отсутствия замеров)
  values?: (number | null)[] | null         // третье значение точки: по нему красятся точки (шкала цвета справа)
  values_label?: string
  segments?: string[] | null                // подпись внутри каждого сегмента столбца стопки (число скважин)
  age?: number | null                       // свежесть кривой: 0 — самая свежая; по ней красит палитра «по свежести» (style.fresh_colors)
  format_label?: string
  look?: Look                              // личный вид ряда из окна «Настройка» (только на клиенте)
}
/** Точки серии в видимом окне оси X (ответ /window): `window` — сколько их в окне до прореживания. */
export type WindowSeries = Pick<Series, 'x' | 'y' | 'ids' | 'labels' | 'values' | 'total'> & { window: number }
export interface WindowReply { chart: string; revision: number; series: Record<string, WindowSeries> }
export interface ChartBand { first: number; last: number; label: string; shaded: boolean }
export interface ChartEvent { x: string | number; label: string; kind: 'gdi' | 'regime' | 'repair' | 'peak' | 'gis' | 'template' | 'other'; well: string; x_end?: string | number | null }
export interface ChartTable { rows: string[]; columns: string[]; cells: string[][]; colors: string[]; swatches: boolean; aligned?: boolean; wells?: string[][][] }
export interface HeatMap {
  rows: string[]; columns: string[]; values: (number | null)[][]; texts: string[][]
  unit: string; maximum: number | null; missing_text: string
}
export interface WellStrips {
  rows: string[]; groups: string[]; columns: string[]; cells: (number | null)[][]; counts: number[]
  layout: 'matrix' | 'panels'; missing_text: string; colors?: Record<string, string>
}
export type FigureData =
  | { kind: 'construction'; data: { well: string; scheme: unknown; gis: boolean } }
  | { kind: 'planshet'; data: {
      well: string; top: number; bottom: number; cutoff: number; show_gvk?: boolean; show_kg_labels?: boolean; alt: number | null; axis: 'md' | 'abs'; perf: { top: number; bottom: number }[]
      tracks: { title: string; date: string
        bars: { top: number; bottom: number; kg: number | null; pack: string; gas: boolean }[]
        notes?: { kind: string; pack: string; top: number | null; bottom: number | null }[]        // пометки отчётов ГИС на дату замера: с интервалом — рамка на треке, без — строка внизу
        packs: { pack: string; gvk: number | null; gvk_abs: number | null; h_eff: number | null; kg_avg: number | null }[] }[] } }
export interface Chart {
  id: string; title: string; x: Axis; y: Axis; y2: Axis | null; y3?: Axis | null; y4?: Axis | null; y5?: Axis | null; series: Series[]; crosshair: boolean
  events?: ChartEvent[]
  bands?: ChartBand[]                       // годы над категориями оси X: подпись и серая/белая подложка
  callouts?: 'box' | 'dot'                  // узкие сегменты с подписью: выноска в рамке или точка (числа — в table)
  table?: ChartTable | null                 // таблица под графиком
  figure?: FigureData | null                // схема скважины или планшет ГИС вместо рядов
  strips?: WellStrips | null                // скважины × сезоны (матрица или панели по ГСП)
  heat?: HeatMap | null                     // тепловая карта вместо рядов (ГСП × сезоны)
  style?: ChartStyle
}
export interface Stat { label: string; value: string; hint: string }
export interface Note { text: string; level: 'info' | 'warning' }
export interface Result { tables: Table[]; charts: Chart[]; notes: Note[]; elapsed_ms: number; revision: number; summary?: Stat[]; prepared?: boolean }
export interface SavedState { panel: Params | null; history: { date: string; params: Params }[] }
export interface ExclusionChange { added: number; removed: number; excluded: number }

export type Params = Record<string, unknown>

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message) }
}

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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json() as Promise<T>
}

const json = (method: string, body: unknown, signal?: AbortSignal): RequestInit =>
  ({ method, signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

/** Скачивает файл; возвращает заметку ядра из заголовка X-Atlas-Notes (например, какие скважины пропущены). */
async function downloadNotes(path: string, body: unknown): Promise<string> {
  const response = await send(path, json('POST', body))
  const header = response.headers.get('Content-Disposition') ?? ''
  const match = /filename\*=UTF-8''([^;]+)/.exec(header)
  const name = match ? decodeURIComponent(match[1]) : 'atlas'
  await saveBlobAs(await response.blob(), name)
  return decodeURIComponent(response.headers.get('X-Atlas-Notes') ?? '')
}

export async function download(path: string, body: unknown): Promise<void> {
  await downloadNotes(path, body)
}

/** Вид графика на экране для выгрузки: оформление рядов, границы осей, масштаб по времени, скрытые пункты легенды (atlas/chart_view.py). */
export interface ChartExportView {
  looks?: Record<string, unknown>
  ranges?: Partial<Record<'y' | 'y2' | 'y3' | 'y4' | 'y5', [number, number]>>
  x?: [number, number]
  hidden?: string[]
  facets?: string[]
}

/** PNG графика для буфера обмена: тот же рисунок, что и «Скачать» (цвета, легенда, подписи), без сохранения файла. */
export async function chartPng(path: string, body: unknown): Promise<Blob> {
  return (await send(path, json('POST', body))).blob()
}

export const LARGE_DEMO_HINT = 'Синтетика для проверки скорости: отбор и закачка 1 000 000 строк, ГДИ 300 000, '
  + 'реагирование 200 000, кроссплот 500 000 пар. Создание занимает 10–20 секунд.'

export interface ResearchReportReview {
  token: string; name: string; well: string; started: string; source: string; method: string
  fields: { section: string; label: string; row: string; unit: string; value: string }[]
  comparisons: { parameter: string; report: unknown; project: unknown; unit: string; source: string; status: string }[]
  issues: [string, string][]; pages: string[]; database_rows: number; duplicate: boolean; known: boolean
  counts?: { label: string; extracted: number; added: number }[]
  diameter_mm: number | null; formation_temperature: number | null
  pvt_input: { text: string; temperature: number; source: string } | null
}

export const api = {
  gaugeInputs: (project: string, well: string, record: string, report?: string) =>
    request<{
      well: string; date: string; report: string; roughness_url: string; notes: string[]
      reports: { id: string; date: string; name: string }[]
      values: { key: string; label: string; value: number | string; unit: string; source: string; check: boolean }[]
      rates: { name: string; value: number; in_calc: boolean }[]
    }>(`/api/projects/${encodeURIComponent(project)}/import/gauge-inputs`, json('POST', { well, record, report })),
  gasPassport: (project: string, file: File, password: string) =>
    request<{ density: number; gravity: number; composition: Record<string, number>; source: string }>(
      `/api/projects/${encodeURIComponent(project)}/import/gas-passport`,
      { method: 'POST', body: file, headers: { 'X-PKG-Password': encodeURIComponent(password) } }),
  inspectResearchReport: (project: string, file: File, ocr: boolean, kind: 'gdi' | 'gis' = 'gdi') =>
    request<ResearchReportReview>(`/api/projects/${encodeURIComponent(project)}/import/${kind}-report/inspect?`
      + new URLSearchParams({ name: file.name, ocr: String(ocr) }), { method: 'POST', body: file }),
  applyResearchReport: (project: string, token: string, append: boolean, kind: 'gdi' | 'gis' = 'gdi') =>
    request<{ project: Project; well: string; message: string }>(
      `/api/projects/${encodeURIComponent(project)}/import/${kind}-report/apply`, json('POST', { token, append })),

  importResearchFile: (project: string, file: File, fields: Record<string, string>) =>
    request<{ project: Project; message: string; record: string; location: string }>(
      '/api/projects/' + encodeURIComponent(project) + '/import/research-file?' + new URLSearchParams({ name: file.name, ...fields }),
      { method: 'POST', body: file }),

  balanceLoad: (password: string) => request<{ token: string; count: number }>('/api/balance/load', json('POST', { password })),
  modules: () => request<ModuleSpec[]>('/api/modules'),
  projects: () => request<Project[]>('/api/projects'),
  createDemo: (large = false) => request<{ id: string }>('/api/projects/demo', json('POST', { large })),
  options: (project: string, dataset: string, column: string, filter?: unknown) =>
    request<string[]>(`/api/projects/${project}/options?dataset=${encodeURIComponent(dataset)}&column=${encodeURIComponent(column)}`
      + (filter ? `&filter=${encodeURIComponent(JSON.stringify(filter))}` : '')),
  projectGroups: (project: string) => request<{ groups: string[] }>(`/api/projects/${project}/group-list`).then(r => r.groups),
  projectSeasons: (project: string) => request<{ seasons: { kind: string; label: string; start: string; end: string }[] }>(`/api/projects/${project}/seasons`).then(r => r.seasons),
  projectWells: (project: string) => request<{ wells: string[] }>(`/api/projects/${project}/wells`).then(r => r.wells),
  appLinks: () => request<{ maps_url: string }>('/api/app/links'),
  run: (module: string, project: string, params: Params, signal?: AbortSignal, thin = true) =>
    request<Result>(`/api/modules/${module}/run`, json('POST', { project, params, thin }, signal)),
  project: (id: string) => request<Project>(`/api/projects/${id}`),
  saveSettings: (id: string, values: Record<string, unknown>) =>
    request<Project>(`/api/projects/${id}/settings`, json('PATCH', { values })),
  exclude: (id: string, dataset: string, add: string[], remove: string[], reason: string) =>
    request<ExclusionChange>(`/api/projects/${id}/exclusions`, json('POST', { dataset, add, remove, reason })),
  assignGroups: (id: string, changes: Assignments, action: string) =>
    request<Project>(`/api/projects/${id}/groups`, json('POST', { changes, action })),
  assignCategories: (id: string, changes: Assignments) =>
    request<Project>(`/api/projects/${id}/object-categories`, json('POST', { changes })),
  assignWellCategories: (id: string, changes: Assignments) =>
    request<Project>(`/api/projects/${id}/well-categories`, json('POST', { changes })),
  assignWfStatus: (id: string, changes: Assignments) =>
    request<Project>(`/api/projects/${id}/wf-status`, json('POST', { changes })),
  assignGisComments: (id: string, changes: Assignments) =>
    request<Project>(`/api/projects/${id}/gis-comments`, json('POST', { changes })),
  undo: (id: string) => request<ExclusionChange>(`/api/projects/${id}/exclusions/undo`, json('POST', {})),
  savedState: (id: string, module: string, panel = 0) =>
    request<SavedState>(`/api/projects/${id}/state/${module}?panel=${panel}`),
  saveState: (id: string, module: string, params: Params, panel = 0) =>
    request<Project>(`/api/projects/${id}/state/${module}`, json('POST', { params, panel })),
  paramOptions: (module: string, project: string, param: string, params: Params, signal?: AbortSignal) =>
    request<string[]>(`/api/modules/${module}/options`, json('POST', { project, param, params }, signal)),
  catalog: <T,>(module: string, project: string) =>
    request<T>(`/api/modules/${module}/catalog`, json('POST', { project })),
  window: (module: string, project: string, params: Params, chart: string, x0: number, x1: number, raw: boolean, revision: number) =>
    request<WindowReply>(`/api/modules/${module}/window`, json('POST', { project, params, chart, x0, x1, raw, revision })),
  table: (module: string, project: string, params: Params, id: string) =>
    request<Table>(`/api/modules/${module}/table`, json('POST', { project, params, id })),
  exportChart: (module: string, project: string, params: Params, chart: string, format: string, dpi: number, view?: ChartExportView) =>
    download(`/api/modules/${module}/export`, { project, params, target: 'chart', id: chart, format, dpi, view }),
  chartPng: (module: string, project: string, params: Params, chart: string, view?: ChartExportView) =>
    chartPng(`/api/modules/${module}/export`, { project, params, target: 'chart', id: chart, format: 'png', dpi: 300, view }),
  exportCharts: (module: string, project: string, params: Params, layout: 'zip' | 'sheet', cols = 2) =>
    download(`/api/modules/${module}/export`, { project, params, target: 'charts', layout, cols }),
  withdrawalFile: (target: 'schedule' | 'schedule-template', project: string, params: Params, revision?: number) =>
    download('/api/modules/withdrawal-planning/export', { project, params, target, revision }),
  exportLab: (project: string, params: Params, revision: number) =>
    download('/api/modules/production_lab/export', { project, params, target: 'lab', revision }),
  exportTables: (module: string, project: string, params: Params, table?: string, format: 'xlsx' | 'csv' = 'xlsx', view?: TableViewOptions, revision?: number) =>
    download(`/api/modules/${module}/export`, { project, params, target: 'tables', id: table, format, view, revision }),
}

export function defaults(spec: ModuleSpec): Params {
  return Object.fromEntries(spec.params.map(p => [p.name, p.default]))
}

// ---- Конструктор графиков: библиотека макетов проекта и выгрузка (этап 5) ----
export interface LayoutItem { id: string; name: string; created: string; updated: string; series: number; title: string }
export interface OpenedLayout { id?: string; name?: string; layout: unknown; missing: string[] }
const lib = (project: string, tail = '') => `/api/projects/${project}/builder/layouts${tail}`
export interface SeriesWells {
  enabled: boolean; wells: string[]; with_data: string[]; groups: { name: string; wells: string[] }[]; limit: number; formats: Record<string, string>
}
export interface ModelItem { id: string; name: string; folder: string; selected: boolean; indicators: boolean }
export interface ModelList { available: boolean; error: string; folders: string[]; models: ModelItem[]; cubes: boolean; cubes_from: string; cubes_to: string; cells: CellsConfig }
export interface CellsConfig { dates: string[]; k_from: number; k_to: number; max_points: number }
export interface CriterionCfg { logic: string; value: number; fallback: number }
export interface CriterionPreset extends CriterionCfg { id: string; title: string; formula: string }
export interface CriterionView { criterion: CriterionCfg; formula: string; label: string; max_variants: number; presets: CriterionPreset[]; variants: CriterionCfg[] }
export const builderApi = {
  refreshCubes: (project: string) => request<ModelList>(`/api/projects/${project}/builder/models/refresh`, json('POST', {})),
  restarts: (project: string, model: string) =>
    request<{ dates: string[] }>(`/api/projects/${project}/builder/models/restarts?model=${encodeURIComponent(model)}`),
  models: (project: string) => request<ModelList>(`/api/projects/${project}/builder/models`),
  criterion: (project: string) => request<CriterionView>(`/api/projects/${project}/builder/criterion`),
  chooseModels: (project: string, selected: string[], extra: { cubes?: boolean; cubes_from?: string; cubes_to?: string; cells?: CellsConfig; criterion?: CriterionCfg; criterion_variants?: CriterionCfg[] } = {}) =>
    request<ModelList>(`/api/projects/${project}/builder/models`, json('POST', { selected, ...extra })),
  seriesWells: (project: string, layout: unknown) =>
    request<SeriesWells>(`/api/projects/${project}/builder/series/wells`, json('POST', { layout })),
  series: (project: string, body: { layout: unknown; wells: string[]; format: string; orientation: string; title: string; caption_mode: string }) =>
    downloadNotes(`/api/projects/${project}/builder/series`, body),
  list: (project: string) => request<{ items: LayoutItem[] }>(lib(project)).then(r => r.items),
  save: (project: string, name: string, layout: unknown) =>
    request<{ item: LayoutItem; items: LayoutItem[] }>(lib(project), json('POST', { name, layout })),
  open: (project: string, id: string) => request<Required<OpenedLayout>>(lib(project, '/' + id)),
  update: (project: string, id: string, patch: { name?: string; layout?: unknown }) =>
    request<{ item: LayoutItem; items: LayoutItem[] }>(lib(project, '/' + id), json('PATCH', patch)),
  duplicate: (project: string, id: string) => request<{ item: LayoutItem; items: LayoutItem[] }>(lib(project, `/${id}/duplicate`), json('POST', {})),
  remove: (project: string, id: string) => request<{ items: LayoutItem[] }>(lib(project, '/' + id), { method: 'DELETE' }),
  importFile: (project: string, content: string, fileName: string) =>
    request<{ item: LayoutItem; items: LayoutItem[]; layout: unknown; missing: string[] }>(lib(project, '/import'), json('POST', { content, file_name: fileName })),
  exportFile: (project: string, name: string, layout: unknown) => download(lib(project, '/file'), { name, layout }),
  word: (project: string, body: { layout: unknown; title: string; caption: string; orientation: string; caption_mode: string }) =>
    download(`/api/projects/${project}/builder/word`, body),
  data: (project: string, layout: unknown, format: 'xlsx' | 'csv') =>
    download('/api/modules/builder/export', { project, params: { layout }, target: 'chart', id: 'builder', format, dpi: 300 }),
}
