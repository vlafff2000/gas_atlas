import { saveBlobAs } from './desktopDownload'
// «Паспорт скважины»: atlas/api_passport.py.
import { ApiError, chartPng, download, type Chart, type ChartExportView, type Project, type Table } from './api'

export interface PassportInfo {
  wells: string[]
  shown: string[]                         // скважины после фильтра вкладки
  groups: Record<string, string>          // скважина → группа
  well: string | null
  sections: { value: string; label: string }[]
  periods: Record<string, { label: string; options: string[]; default: string[] }>
  comment: string
  revision: number
  note?: string
}

export interface Shape { t: 'rect' | 'line' | 'poly' | 'frame' | 'text'; x0: number; x1: number; y0: number; y1: number; pts?: [number, number][]; fill?: string; pattern?: string; stroke?: string; width?: number; name: string
  col?: 'collector' | 'kg' | 'bore'; date?: string; text?: string; span?: number }      // колонки ГИС: ``date`` — ISO, фигура видна на эту дату; без даты — всегда
export interface Tag { y: number; at: number; text: string; color: string }
export interface Schematic {
  construction_rows?: { element: string; top: number | null; bottom: number | null; od: number | null; id: number | null; column: boolean }[]
  items: { kind: string; label: string; top: number; bottom: number }[]
  notes: string[]; skipped: string[]; top: number; bottom: number; bottom_m: number | null
  shapes?: Shape[]; labels?: Tag[]; covered_m?: number
  gis?: { dates: string[]; shift: number; columns: { key: string; x0: number; x1: number; title: string; scale?: [number, number] }[] }     // колонки ГИС (коллектор, насыщение пласта и ствола): даты замеров скважины и сдвиг схемы
  ticks?: [number, number][] | null     // [позиция на схеме, реальная глубина] — при сжатых участках
  breaks?: { from: number; to: number }[]
  checks?: { code: string; level: 'warning' | 'info'; text: string; top: number | null; bottom: number | null }[]   // подсказки-проверки, без автоисправления
  detail?: 'full' | 'simple'     // какой состав показан сначала
  alt?: Schematic                // та же схема в другом составе («Подробная» / «Упрощённая»)
  set?: string                   // набор конструкции, показанный сначала
  sets?: { key: string; label: string; scheme: Schematic | null }[]     // наборы: по промысловым данным / по данным ГИС / комбинированный; scheme null — этот же (показанный)
}
export interface Kpi { label: string; value: number | null; text?: string; unit?: string; digits?: number; hint?: string; extra?: string }
export interface SeasonRow { kind: 'withdrawal' | 'injection'; period: string; volume: number | null; days: number; max_rate: number | null
  max_date: string; mean_rate: number | null; hours: number | null; water: number | null; coverage: number | null; end: string }
export interface GdiRow { date: string; method: string; a: number | null; b: number | null; r2: number | null; q_max: number | null
  q_free: number | null; reliable: boolean; note: string }
export interface GdiDiagram { date: string; method: string; a: number | null; b: number | null; r2: number | null; reliable: boolean; points: number[][] }
export interface DailySeries { date: string[]; volume: (number | null)[]; hours: (number | null)[]; period: string[] }
export interface KrsInfo { works: { year: number | null; type: string; detail: string }[]; loaded: boolean; note: string
  priority: { value: number | null; reason: string; sand: string } | null }
export interface PassportCard {
  well: string; group: string; construction_date: string; kpi: Kpi[]; seasons: SeasonRow[]; season_options: string[]; gdi: GdiRow[]; gdi_diagrams: GdiDiagram[]; daily: Record<'withdrawal' | 'injection', DailySeries>; krs: KrsInfo
  schematic: Schematic; elpro_help?: string[]; elpro_p?: { help: string[] }; assess?: AssessRow[]; operations?: { rows: { mechanism: string; name: string; strong: string; weak: string }[]; edited: boolean }; depression?: DepressionInfo; notes: string[]; charts: Chart[]; tables: Table[]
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

const post = (body: unknown): RequestInit =>
  ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

export const passportApi = {
  /** Выгрузка графика или таблицы паспорта (общий экспорт ядра): файл через наш проводник, PNG — для буфера обмена. */
  exportFile: (project: string, well: string, seasons: string[], target: 'chart' | 'table', id: string, format: string, dpi = 300, view?: ChartExportView) =>
    download(`/api/projects/${project}/passport/export`, { well, seasons, target, id, format, dpi, view }),
  exportBlob: (project: string, well: string, seasons: string[], target: 'chart' | 'table', id: string, format: string, dpi = 300, view?: ChartExportView) =>
    chartPng(`/api/projects/${project}/passport/export`, { well, seasons, target, id, format, dpi, view }),
  info: async (project: string, well?: string, filter?: unknown, signal?: AbortSignal) =>
    (await send(`/api/projects/${project}/passport?well=${encodeURIComponent(well ?? '')}&filter=${encodeURIComponent(JSON.stringify(filter ?? null))}`, { signal }))
      .json() as Promise<PassportInfo>,
  card: async (project: string, well: string, seasons: string[], signal?: AbortSignal) =>
    (await send(`/api/projects/${project}/passport/card?well=${encodeURIComponent(well)}&seasons=${encodeURIComponent(JSON.stringify(seasons))}`, { signal }))
      .json() as Promise<PassportCard>,
  saveComment: async (project: string, well: string, comment: string, revision?: number) =>
    (await send(`/api/projects/${project}/passport/comment`, post({ well, comment, revision })))
      .json() as Promise<Project & { comment: string }>,
  /** Ручное решение инженера по механизму оценки (level = null снимает его). */
  saveAssess: async (project: string, well: string, mechanism: string, level: string | null, note: string, revision?: number) =>
    (await send(`/api/projects/${project}/passport/assess`, post({ well, mechanism, level, note, revision }))).json() as Promise<Project>,
  /** Пределы депрессии по типам забоя (types) или тип забоя скважины (well + type; null — авто). */
  saveDepression: async (project: string, body: { types?: DepressionType[]; well?: string; type?: string | null }, revision?: number) =>
    (await send(`/api/projects/${project}/passport/depression`, post({ ...body, revision }))).json() as Promise<Project>,
  /** Проверка критериев на истории: улики на 1 января каждого года против фактических КР года. */
  backtest: async (project: string, years: number[], horizon = 1) =>
    (await send(`/api/projects/${project}/passport/backtest`, post({ years, horizon }))).json() as Promise<{ years: unknown[]; mechanisms: unknown[]; tables: Table[]; notes: string[]; sweep?: Sweep }>,
  /** Автоперебор критериев вывода в КРС: запуск фонового задания, опрос прогресса, прерывание. */
  search: async (project: string, action: 'start' | 'status' | 'cancel', horizon = 1, lineSeries?: string, system = true) =>
    (await send(`/api/projects/${project}/passport/search`, post({ action, horizon, line_series: lineSeries, system }))).json() as Promise<SearchJob>,
  /** Ряды давления магистрали в «БД по учету газа» проекта (для поправки на систему сбора). */
  lineSeries: async (project: string) =>
    (await send(`/api/projects/${project}/passport/line_series`, post({}))).json() as Promise<{ options: { key: string; label: string }[]; default: string }>,
  /** Таблица «механизм → операция»: правки по уровням (strong/weak) или сброс к умолчаниям. */
  saveOperations: async (project: string, operations: Record<string, { strong?: string; weak?: string }> | null, revision?: number) =>
    (await send(`/api/projects/${project}/passport/operations`, post(operations ? { operations, revision } : { reset: true, revision }))).json() as Promise<Project>,
  /** Выгрузка таблиц сводки по фонду и проверки на истории (те же данные, что на экране): CSV или XLSX. */
  exportSummary: (project: string, kind: 'fund' | 'backtest' | 'search', data: unknown, id: string, format: string) =>
    download(`/api/projects/${project}/passport/summary_export`, { kind, data, id, format }),
  /** Применить пороги из перебора на истории (только по кнопке инженера) или сбросить к умолчаниям. */
  saveThresholds: async (project: string, body: { variant?: SearchVariant; depression?: { min_dates: number; factor: number }; elpro?: { high_share: number; drop: number }; reset?: boolean }, revision?: number) =>
    (await send(`/api/projects/${project}/passport/thresholds`, post({ ...body, revision }))).json() as Promise<Project>,
  /** Сводка по фонду «кандидаты в КРС» (считает все скважины проекта). */
  fund: async (project: string) => (await send(`/api/projects/${project}/passport/fund`, post({}))).json() as Promise<{ rows: unknown[]; tables: Table[] }>,
  /** Формирует PDF (сохраняется и в выгрузках проекта) и отдаёт его браузеру. */
  pdf: async (project: string, well: string, sections: string[], periods: Record<string, string[]>, comment: string, card = true, wells?: string[], seasons: string[] = []) => {
    const response = await send(`/api/projects/${project}/passport/pdf`, post({ well, wells, sections, periods, comment, card, seasons }))
    const match = /filename\*=UTF-8''([^;]+)/.exec(response.headers.get('Content-Disposition') ?? '')
    const name = match ? decodeURIComponent(match[1]) : (wells && wells.length > 1 ? `Паспорта_скважин_${wells.length}.zip` : `Паспорт_скважины_${well}.pdf`)
    await saveBlobAs(await response.blob(), name)
    return name
  },
}

export interface AssessRow { mechanism: string; name: string; auto_level: string; level: string; manual: boolean; note: string; reason: string; date: string; weight: number; recommendation: string }
export interface DepressionType { key: string; name: string; limit: number }
export interface DepressionInfo { types: DepressionType[]; type: string | null; type_auto: string | null; limit: number | null; rows: unknown[] }

export interface SweepRow { mechanism: string; label: string; params: Record<string, number>; current: boolean; n: number; share_all: number | null; lift: number | null; in_target: boolean; stability?: number | null; stable?: boolean }
export type Sweep = { depression?: SweepRow[]; throttle?: SweepRow[] }

export interface SearchVariant { dep_on: boolean; dep_min_dates: number; dep_factor: number; el_on: boolean; elpro_high_share: number; elpro_drop: number; weak: number; mults: Record<string, number> }
export interface SearchRow { variant: SearchVariant; text: string; current: boolean; fit_lift: number | null; test_lift: number | null; in_target: boolean; stability?: number | null; stable?: boolean }
export interface SearchJob { state: 'idle' | 'running' | 'done' | 'canceled' | 'error'; stage?: string; done?: number; total?: number; error?: string
  result?: { rows: SearchRow[]; tables: Table[]; fit_years: number[]; test_years: number[]; tried: number; canceled: boolean; notes: string[] } }
