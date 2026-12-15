import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import * as echarts from 'echarts/core'
import { BarChart, BoxplotChart, CustomChart, LineChart, ScatterChart } from 'echarts/charts'
import { AxisPointerComponent, DataZoomComponent, GridComponent, LegendComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent, ToolboxComponent, TooltipComponent, VisualMapContinuousComponent } from 'echarts/components'
import { AxisBreak } from 'echarts/features'
import { CanvasRenderer, SVGRenderer } from 'echarts/renderers'
import type { ChartExportView, ChartStyle, Axis, Chart, ChartEvent, Series, WindowReply } from './api'
import { resolveUnits } from './unitScale'
import { axisTitle, escapeHtml, formatDate, formatNumber, formatNumberUpTo } from './format'
import { echartsRich, plainRich, richHtml } from './richText'
import { RichText } from './RichField'
import { alpha, chartTokens, FONT, SIZE, fontCss, PALETTE, palette, seriesColor, setDarkPalette, isDarkPalette, type ChartTokens } from './chartTheme'
import { readableChartColor } from './chartContrast'
import { clickAction } from './chartClick'
import { buildTracks, canExclude, decimalsFor, hover, placeTip, toNumber, type Hover, type HoverMode, type Track, type View } from './chartHover'
import { attachWheelHint } from './wheelHint'
import { positiveNumber, STEP_UNITS, MAX_TICKS, calendarTicks, parseStep, stepText, type AxisStep, type StepUnit, Y_BAND, Y_NAMES, axisAt, formatBound, parseBound, fitAxisName, rightAxes, rightOffset, shiftRange, wheelFactor, wheelZooms, yAxesOf, yIndex, zoomRange, type AxisName, type Range, type YName } from './chartAxes'
import { seriesLooks, projectFormats, chartFont, formatScope, hiddenEvents, smoothLines, thinCharts, pinSync, pinSyncKind, crosshairSync, tooltipsOn, savedRanges, savedSteps, setHoverMode, sharedRange, zoomSync, useAppliedTheme, useHoverMode, usePref } from './chartPrefs'
import { looksOf, markerSymbol, seriesLookKey, yearOfKey, type Look } from './chartStyle'
import { categoryLabel, tableCells } from './categoryLabel'
import { fitChart, unfitted } from './axisFit'
import { applyFormat, chartKey, mergeFormats, type ChartFormat } from './chartFormat'
import { FormatPane, type FormatElement } from './FormatPane'
import { compact as clean } from './FormatFields'
import { labelPicker, pointKey, pointKeys, togglePick } from './labelPick'
import { formatDoc, setFormatDoc, type FormatScope } from './projectLooks'
import { nextSyncId, pinShared, publish, publishZoom, sharedPins, sharedZoom, subscribe, subscribeZoom, synced, unpinShared } from './chartSync'
import { saveFileWithPicker } from './desktopDownload'
import './chart.css'

echarts.use([BarChart, BoxplotChart, CustomChart, LineChart, ScatterChart, GridComponent, LegendComponent, ToolboxComponent, TooltipComponent,
  DataZoomComponent, AxisPointerComponent, VisualMapContinuousComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent, AxisBreak, CanvasRenderer, SVGRenderer])

export { PALETTE }
const SURFACE_AXIS = 'Уровень жидкости (< 0), м\nРизб и Руст (≥ 0), кгс/см²'
const surfaceAxis = (axis: Axis) => axis.surface === true || axis.label === SURFACE_AXIS
const PRESSURE_INK = '#1684c2', LEVEL_INK = '#07977d'
const SYMBOL = { circle: 'circle', square: 'rect', diamond: 'diamond', triangle: 'triangle' } as const
const DASH: Record<string, string | number[]> = {
  solid: 'solid', dash: [6, 4], dot: [1.5, 3.5], dashdot: [8, 3, 2, 3], longdash: [12, 4],
}
/** Единицы отображения оси: подписи делятся на 1000ⁿ, а единица в названии меняется (тыс. м³ → млн м³), без «×10ⁿ» (unitScale.ts). */
const numeric = (a: Axis) => a.scale === 'value' || a.scale === 'log'
const unitScale = (a: Axis) => a.style?.units && a.scale === 'value'
  ? resolveUnits(a.unit, a.style.units, a.minimum ?? a.auto?.min ?? a.auto?.lo ?? 0, a.maximum ?? a.auto?.max ?? a.auto?.hi ?? 0, !!a.style?.manual_title)
  : { divisor: 1, text: a.unit }
const unitFactor = (a: Axis) => unitScale(a).divisor
const shownUnit = (a: Axis) => unitScale(a).text
/** Деления оси: наружу, внутрь, через ось (ECharts рисует наружу и длиннее), нет. */
const tickOpt = (mark: string | undefined, color: string, fallback: boolean, length: number) => mark
  ? { show: mark !== 'none', inside: mark === 'in', length: mark === 'cross' ? length * 1.6 : length, lineStyle: { color } }
  : { show: fallback }
const LARGE = 5000          // точек в серии: дальше облако рисуется пакетно, линия — с прореживанием LTTB
const DENSE = 400           // точек в серии: плотнее — белые обводки отметок закрывают линию, поэтому рисуется сплошная линия без отметок
const SMOOTH_BINS = 500     // точек сглаженной линии (среднее по подряд идущим замерам) в режиме «Сплошная кривая»
const BLUR_LIMIT = 200_000  // при наведении остальные кривые приглушаются, пока точек на графике не больше этого
const NAVIGATOR_SPAN = 14 * 86400e3    // ползунок времени под графиком, если ряды длиннее двух недель
const MAX_PINS = 3                     // закреплённых подсказок на графике
const EVENT_RADIUS = 6                 // пикселей: событие у курсора попадает в подсказку

export const EVENT_KINDS: { kind: ChartEvent['kind']; label: string }[] = [
  { kind: 'regime', label: 'Смена режима' }, { kind: 'gdi', label: 'ГДИ' },
  { kind: 'gis', label: 'ГИС' }, { kind: 'repair', label: 'КРС (ремонт)' }, { kind: 'template', label: 'Шаблонирование' }, { kind: 'peak', label: 'Пики' }, { kind: 'other', label: 'Прочее' },
]
const eventColor = (kind: ChartEvent['kind'], tk: ChartTokens) =>
  kind === 'regime' ? tk.muted : kind === 'gdi' ? tk.accent : kind === 'repair' ? '#d9480f' : kind === 'gis' ? '#0b7285' : kind === 'template' ? '#2f9e44' : kind === 'peak' ? '#7048e8' : tk.faint

interface Props {
  chart: Chart
  /** Оформление одного графика (страница выгрузки): вместо оформления проекта на график ложится этот документ, панель «Формат» правит его.
   *  Оформление проекта на графике уже есть (его наложил сервер). */
  format?: { open?: (element: FormatElement) => void; doc: ChartFormat; onDoc: (doc: ChartFormat) => void; label: string; seriesScopeHint?: string; labels?: React.ReactNode; allYFit?: boolean; additionalSeries?: readonly Series[] }
  /** Тип графика — id модуля: оформление проекта для этого типа (settings.chart_formats.types) ложится поверх темы. */
  module?: string
  /** Мини-вариант (подсказка на карте, карточка): без заголовка, кнопок, легенды и навигатора; высота — переменная --chart-h (104px по умолчанию). Подсказка, перекрестие и зум остаются теми же. */
  compact?: boolean
  excludeMode: boolean
  onExclude: (dataset: string, id: string) => void
  /** Двойной щелчок по сомнительной точке (режим поиска выбросов): точка перестаёт быть сомнительной и остаётся в расчётах. */
  onConfirm?: (dataset: string, id: string) => void
  /** Короткое пояснение инженеру (например, почему расчётную точку нельзя исключить щелчком). */
  onNote?: (text: string) => void
  onPointSelect?: (id: string) => void
  onTimePick?: (milliseconds: number) => void
  selectedPoint?: string | null
  /** Кроссплот давлений: щелчок по кнопке в закреплённой подсказке открывает динамику скважины. */
  onOpenWell?: (well: string, date: string) => void
  /** Адрес на Карты ГСП для скважины из подсказки; null — скважины нет в проекте, кнопки нет. */
  mapLink?: (well: string) => string | null
  /** Выгрузка файла; `view` — вид графика на экране (настройка рядов, границы осей, масштаб, легенда): файл должен совпасть с экраном. */
  onDownload?: (format: string, dpi: number, view: ChartExportView) => Promise<void>
  /** PNG графика для буфера обмена (как при выгрузке): кнопка «Копировать» для вставки в презентацию или письмо. */
  onCopy?: (view: ChartExportView) => Promise<Blob>
  /** Точки линий в окне оси X: при увеличении (и в режимах «Замеры» / «Исключать точки») прореженная линия заменяется точками окна. */
  fetchWindow?: (x0: number, x1: number, raw: boolean) => Promise<WindowReply>
}

/** Подгруженное окно: серии с точками в границах [from, to] поверх прореженного графика `base`. */
interface Patch { base: Chart; from: number; to: number; raw: boolean; series: WindowReply['series'] }
/** Оси после подгрузки окна остаются прежними: X — на весь график (сброс масштаба возвращает всё), Y — как её видел пользователь. */
type Manual = Record<YName, Range | null>      // границы шкал Y, заданные вручную
type AxisPin = { x: [number, number] | null } & Record<YName, [number, number] | null>

const NO_RANGES: Manual = { y: null, y2: null, y3: null, y4: null, y5: null }
type Steps = Partial<Record<AxisName, AxisStep>>      // основной интервал делений, заданный вручную
const NO_STEPS: Steps = {}
/** Шкалы Y, которые есть у графика, по порядку: левая, затем правые. */
const yCount = (chart: Chart) => yAxesOf(chart).length
const yAxisAt = (chart: Chart, index: number): Axis => yAxesOf(chart)[index] ?? chart.y
const yIndexOf = (chart: Chart, name: string | undefined): number => yIndex(name, yCount(chart))

const key = (s: Series) => s.group || s.name
/** Отметки замеров на линии: заданы модулем, нужны для исключения кликом или включён вид «Замеры».
 *  Расчётные линии (аппроксимация, модель) без ids — не замеры, их отметки не показываются. */
const hasMarkers = (s: Series, excludeMode: boolean, mode: HoverMode) =>
  s.look?.marker ?? (s.markers || (!!s.ids && (excludeMode || (mode === 'facts' && s.x.length <= LARGE))))
/** Плотный ряд: на экране отметки сливаются (их белая обводка стирает линию). */
const isDense = (s: Series, n: number) => !!s.markers && n > DENSE

/** Сплошная кривая: среднее по подряд идущим точкам (время и значение), пропуски остаются разрывами. Исходные точки и подсказка не меняются. */
function binned(rows: unknown[][], bins: number) {
  const size = Math.ceil(rows.length / bins), out: unknown[][] = []
  for (let i = 0; i < rows.length; i += size) {
    let sx = 0, sy = 0, n = 0
    for (const r of rows.slice(i, i + size)) {
      if (typeof r[0] === 'number' && typeof r[1] === 'number') { sx += r[0]; sy += r[1]; n++ }
    }
    out.push(n ? [sx / n, sy / n] : [rows[i][0], null])
  }
  return out
}
const dashOf = (s: Series) => DASH[s.look?.dash || s.dash || (s.dashed ? 'dash' : 'solid')]

export function colorOf(chart: Chart) {
  const groups = [...new Set(chart.series.map(key))]
  const p = palette()
  const background = plotBackground(chart)
  // год и сезон берут цвет по своему году: тот же год — тот же цвет на любом графике, даже когда набор рядов меняется
  return (s: Series) => s.look?.color ? readableChartColor(s.look.color, background, isDarkPalette()) : s.color ? seriesColor(s.color, background)
    : readableChartColor(p[(yearOfKey(key(s)) ?? groups.indexOf(key(s))) % p.length], background, isDarkPalette())
}

const plotBackground = (chart: Chart) => chart.style?.plot_background || chart.style?.background || (isDarkPalette() ? '#172025' : '#ffffff')
const displayInk = (color: string, chart: Chart) => readableChartColor(color, plotBackground(chart), isDarkPalette())


function surfaceAutoColor(chart: Chart, index: number, positive: boolean): string {
  const seriesColor = colorOf(chart)
  const axisName = Y_NAMES[index]
  const source = (positive: boolean) => {
    const candidates = chart.series.filter(s => s.axis === axisName && !s.transition)
    const names = positive ? ['Ризб', 'Руст'] : ['Уровень жидкости']
    for (const name of names) {
      const match = candidates.find(s => s.format_label === name || s.name === name)
      if (match) return match
    }
    return candidates.find(s => s.y.some(v => typeof v === 'number' && (positive ? v > 0 : v < 0)))
  }
  const s = source(positive)
  return s ? seriesColor(s) : displayInk(positive ? PRESSURE_INK : LEVEL_INK, chart)
}

/** Штриховка столбцов (decal ECharts): диагональ, обратная, сетки, точки, горизонталь, вертикаль. */
function decalOf(kind: NonNullable<Look['hatch']>, color = '#000000') {
  const line = (rotation: number) => ({ symbol: 'rect', dashArrayX: [1, 0], dashArrayY: [2, 3], rotation, color })
  if (kind === 'diag') return line(Math.PI / 4)
  if (kind === 'back') return line(-Math.PI / 4)
  if (kind === 'horizontal') return line(0)
  if (kind === 'vertical') return line(Math.PI / 2)
  if (kind === 'cross') return [line(Math.PI / 4), line(-Math.PI / 4)]
  if (kind === 'grid') return [line(0), line(Math.PI / 2)]
  return { symbol: 'circle', symbolSize: 0.6, dashArrayX: [3, 3], dashArrayY: [3, 3], color }
}

const NARROW = 5     // сегмент стопки уже 5 % высоты: число не помещается внутрь — выноска или точка
const narrowOf = (chart: Chart) => chart.style?.segment_narrow ?? NARROW      // порог из оформления (segment_narrow)
const calloutsOf = (chart: Chart) => chart.style?.segment_callouts ?? chart.callouts       // вид выноски из оформления (segment_callouts)

/** Высота самой высокой стопки с подписями сегментов: узкий сегмент — меньше NARROW % от неё. */
function segmentTop(chart: Chart): number {
  const sums = new Map<string, number>()
  chart.series.forEach(s => {
    if (!s.segments) return
    s.y.forEach((v, j) => { if (typeof v === 'number') sums.set(String(s.x[j]), (sums.get(String(s.x[j])) ?? 0) + v) })
  })
  return Math.max(1e-9, ...sums.values())
}

/** Сторона выноски у узкого сегмента: в каждом столбце по очереди вправо и влево, чтобы подписи не слипались. */
function calloutSides(chart: Chart): Map<string, 'left' | 'right'> {
  const out = new Map<string, 'left' | 'right'>(), used = new Map<string, number>(), top = segmentTop(chart)
  chart.series.forEach((s, i) => {
    if (!s.segments) return
    s.y.forEach((v, j) => {
      if (!s.segments?.[j] || typeof v !== 'number' || v / top >= narrowOf(chart) / 100) return
      const at = String(s.x[j]), n = used.get(at) ?? 0
      used.set(at, n + 1)
      out.set(`${i}:${j}`, n % 2 === 0 ? 'right' : 'left')
    })
  })
  return out
}

/** Тёмный или белый текст на цветном сегменте. */
function onColor(c: string, dark: string): string {
  const m = /^#?([0-9a-f]{6})$/i.exec(c.trim())
  if (!m) return dark
  const n = parseInt(m[1], 16)
  return (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) < 140 ? '#ffffff' : dark
}

/** Подпись значения оси: время — дата, остальное — число с точностью по размаху оси. */
function formatter(a: Axis, span: number) {
  const decimals = decimalsFor(span)
  return (v: number | string | null) => {
    if (v === null || v === '') return ''
    if (a.scale === 'time') {
      const ms = typeof v === 'number' ? v : toNumber(v, 'time')
      if (!Number.isFinite(ms)) return String(v)
      const iso = new Date(ms).toISOString()
      return formatDate(span < 3 * 86400e3 ? iso.slice(0, 16) : iso.slice(0, 10))
    }
    if (typeof v !== 'number') return String(v)
    v = positiveNumber(v, a.style?.positive)
    return formatNumber(v, Math.abs(v) >= 1e4 ? Math.min(decimals, 1) : decimals).replace(/(,\d*?)0+$/, '$1').replace(/,$/, '')
  }
}

const TICK_INTERVALS = 5      // делений по умолчанию, когда шкалу не подбирал общий автоподбор (atlas/axis_fit.py)

/** Наименьший «круглый» шаг (1, 2, 2.5, 5 × 10^k), не меньший raw. */
function niceStep(raw: number) {
  const power = 10 ** Math.floor(Math.log10(raw))
  for (const m of [1, 2, 2.5, 5, 10]) if (m * power >= raw * (1 - 1e-9)) return m * power
  return 10 * power
}

/** Нижняя граница и шаг оси ровно из n делений, накрывающей [lo, hi]; заданные границы сохраняются (зеркало aligned_range в render.py). */
function alignedRange(lo: number, hi: number, minimum?: number | null, maximum?: number | null, n = TICK_INTERVALS) {
  if (minimum != null && maximum != null) return { start: minimum, step: (maximum - minimum) / n }
  if (minimum != null) lo = minimum
  if (maximum != null) hi = maximum
  if (!(hi > lo)) hi = lo + 1
  let step = niceStep((hi - lo) / n)
  if (minimum != null) return { start: minimum, step }
  if (maximum != null) return { start: maximum - n * step, step }
  for (;;) {
    const start = Math.floor(lo / step + 1e-9) * step
    if (start + n * step >= hi - step * 1e-9) return { start, step }
    step = niceStep(step * 1.0001)
  }
}

/** На оси есть столбцы: их длина читается от нуля, шкала «не от нуля» вводила бы в заблуждение. */
/** Столбцы и области растут от нуля: шкала их оси включает 0. */
const hasBars = (chart: Chart, key: YName) => chart.series.some(s => (s.kind === 'bar' || (s.kind === 'line' && s.fill)) && (s.axis ?? 'y') === key)

function alignedYAxes(chart: Chart, base: Chart): Record<YName, { min: number; max: number; step: number }> | null {
  const names = Y_NAMES.slice(0, yCount(chart))
  if (!chart.y2 || names.some((_n, i) => yAxisAt(chart, i).scale !== 'value')) return null      // в конструкторе заданный вручную шаг важнее общей сетки
  const out = {} as Record<YName, { min: number; max: number; step: number }>
  const hasData = base.series.some(s => s.kind !== 'box' && s.y.some(v => typeof v === 'number' && Number.isFinite(v)))
  if (!hasData) return null
  const n = gridIntervals(chart)
  for (const key of names) {
    const spec = yAxisAt(chart, Y_NAMES.indexOf(key))
    const fit = fittedAxis(spec)
    if (fit) { out[key] = fit; continue }
    let lo = Infinity, hi = -Infinity
    const stacks = new Map<string, number[]>()      // стопка складывается по номеру точки: шкала по сумме, а не по одной серии
    for (const s of base.series) {
      if ((s.axis ?? 'y') !== key || s.kind === 'box') continue
      for (const v of s.y) if (typeof v === 'number' && Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v) }
      if (s.stack && s.kind !== 'points') {
        const sum = stacks.get(s.stack) ?? []
        s.y.forEach((v, i) => { if (typeof v === 'number' && Number.isFinite(v)) sum[i] = (sum[i] ?? 0) + v })
        stacks.set(s.stack, sum)
      }
    }
    for (const sum of stacks.values()) for (const v of sum) if (v !== undefined) { lo = Math.min(lo, v); hi = Math.max(hi, v) }
    if (lo > hi) { lo = 0; hi = 1 }      // у оси без данных всё равно те же деления
    if (spec.from_zero || hasBars(base, key)) { lo = Math.min(lo, 0); hi = Math.max(hi, 0) }
    const { start, step } = alignedRange(lo, hi, spec.minimum, spec.maximum, n)
    out[key] = { min: start, max: start + n * step, step }
  }
  return out
}

/** Границы и шаг шкалы, подобранные общим автоподбором (atlas/axis_auto.py): деления на экране ровно те же, что в файле. */
function fittedAxis(a: Axis): { min: number; max: number; step: number } | null {
  return a.auto && a.scale === 'value' && a.minimum != null && a.maximum != null && a.step ? { min: a.minimum, max: a.maximum, step: a.step } : null
}

/** Число делений общей сетки шкал Y: выбрано автоподбором (от 4 до 8), без него — привычные пять. */
function gridIntervals(chart: Chart): number {
  for (let i = 0; i < yCount(chart); i++) { const n = yAxisAt(chart, i).auto?.n; if (n) return n }
  return TICK_INTERVALS
}

/** Размах оси времени в мс по всем сериям (для решения, нужен ли ползунок). */
function xSpan(chart: Chart) {
  if (chart.x.scale !== 'time' && chart.x.scale !== 'value') return 0
  let lo = Infinity, hi = -Infinity
  for (const s of chart.series) {
    for (const v of [s.x[0], s.x[s.x.length - 1]]) {
      const n = toNumber(v ?? null, chart.x.scale)
      if (Number.isFinite(n)) { lo = Math.min(lo, n); hi = Math.max(hi, n) }
    }
  }
  return hi > lo ? hi - lo : 0
}
/** Ползунок по оси X: по времени — когда ряды длиннее полугода; у числовой оси — когда точки разнесены по X. */
export const hasNavigator = (chart: Chart) => xSpan(chart) > (chart.x.scale === 'time' ? NAVIGATOR_SPAN : 0)

/** Холст рисуется минимум в двойном разрешении: на обычных мониторах (масштаб 100%) линии и подписи иначе выходят «мыльными». */
function pixelRatio() { return Math.max(2, window.devicePixelRatio || 1) }

function toOption(chart: Chart, excludeMode: boolean, tk: ChartTokens, custom: boolean, mode: HoverMode, pin: AxisPin | null, base: Chart, manual: Manual, steps: Steps, compact = false, selectedPoint?: string | null): echarts.EChartsCoreOption {
  const color = colorOf(chart)
  const tips = new Map<string, string[]>()
  for (const s of chart.series) {
    if (!s.tooltip) continue
    tips.set(key(s), [...(tips.get(key(s)) ?? []), s.kind === 'line' ? `${s.name}: ${s.tooltip}` : s.tooltip])
  }
  const legend = [...new Set(chart.series.map(key))].filter(g => chart.series.some(s => key(s) === g && s.legend))
  const total = chart.series.reduce((n, s) => n + s.x.length, 0)
  const time = chart.x.scale === 'time'
  const navigator = !compact && hasNavigator(base)      // по полному графику: подгрузка окна не должна убирать навигатор

  // две оси Y: одинаковое число делений строго друг напротив друга — одна основная сетка на обе
  const fitted = fitChart(Y_NAMES.slice(0, yCount(chart)).reduce((current, name) => {
    const limits = manual[name] ?? pin?.[name], step = steps[name]
    if (!limits && step?.unit !== 'num') return current
    const axis = unfitted(current[name] as Axis)
    return { ...current, [name]: { ...axis, ...(limits ? { minimum: limits[0], maximum: limits[1] } : {}),
      ...(step?.unit === 'num' ? { step: step.n } : {}), auto: axis.auto ? { ...axis.auto, min: undefined, max: undefined, step: undefined } : null } }
  }, chart))
  const dual = alignedYAxes(fitted, base)
  const twin = yCount(chart) > 1 && Y_NAMES.slice(0, yCount(chart)).every((_, i) => yAxisAt(chart, i).scale === 'value')      // ручные границы тоже делятся на 5
  const manyRight = rightAxes(chart).length > 1
  const rightNames = yAxesOf(chart).map(a => fitAxisName(plainRich(a.label), shownUnit(a), Y_BAND - 8, a.style?.title_size ?? SIZE.title))
  const nameLines = manyRight ? Math.max(...rightNames.slice(1).map(n => n.lines)) : 1
  const axis = (a: Axis, position: 'x' | YName) => {
    const plain = axisBase(a, position)
    const fixed = (position === 'x' ? null : manual[position]) ?? pin?.[position]
    const grid = position !== 'x' ? dual?.[position] : undefined
    if (grid) return { ...plain, min: grid.min, max: grid.max, interval: grid.step }
    const st = steps[position]
    const lo = fixed?.[0] ?? plain.min, hi = fixed?.[1] ?? plain.max
    const bounded = lo == null || hi == null || st?.unit !== 'num' || (hi - lo) / st.n <= MAX_TICKS
    const interval = bounded && st?.unit === 'num' && a.scale === 'value' ? st.n
      : position !== 'x' ? (fitted[position] as Axis).step ?? plain.interval : plain.interval
    return { ...plain, ...(fixed ? { min: fixed[0], max: fixed[1],
      interval: twin ? (fixed[1] - fixed[0]) / gridIntervals(fitted) : interval } : { interval }) }
  }
  const axisBase = (a: Axis, position: 'x' | YName) => {
    const y = position !== 'x'
    // при нескольких правых шкалах названия не помещаются в полосу: перенос по строкам, единицы — отдельной строкой
    const narrow = y && position !== 'y' && manyRight ? rightNames[Y_NAMES.indexOf(position)] : null
    const zero = a.from_zero || (y && hasBars(chart, position))
    const as = a.style ?? {}, cs = chart.style ?? {}
    const family = as.font || cs.font ? fontCss(as.font ?? cs.font) : undefined
    const ink = displayInk(a.color || cs.text_color || tk.muted, chart)
    const showGrid = !cs.grid || cs.grid === 'both' || cs.grid === (y ? 'h' : 'v')
    const dateFormat = as.date_format ? as.date_format.replace(/(dd|MM|yyyy)/g, '{$1}') : null
    const nameRich = echartsRich(axisTitle(a.label, shownUnit(a)), as.title_size ?? SIZE.title)
    const factor = unitFactor(a)
    const titleFont = { fontWeight: as.title_bold ? 700 : undefined, fontStyle: as.title_italic ? 'italic' : undefined }
    const along = as.title_place === 'middle'                // название вдоль оси: Y — повернуто, по середине; X — по середине
    const atEnd = !y && as.title_place === 'end'
    const lineColor = displayInk(as.line_color || a.color || tk.axis, chart)
    const minorBy = as.minor_step && a.step ? Math.min(600, Math.max(1, Math.round(a.step / as.minor_step))) : 5
    const minorGrid = cs.minor_grid === 'show' && (position === 'y' || position === 'x') && numeric(a)
    return {
      type: a.scale, inverse: a.inverse, scale: !zero,
      min: a.scale === 'category' ? undefined : a.minimum ?? (zero ? 0 : undefined),
      max: a.scale === 'category' ? undefined : a.maximum ?? undefined,
      // подобранный шаг оси X — не жёсткий interval: при увеличении делений стало бы 0–1. Число делений и предел шага дают
      // тот же шаг на полном виде (как в файле) и более мелкий при увеличении
      splitNumber: !y && a.auto?.step === a.step ? a.auto?.n ?? undefined : undefined,
      maxInterval: !y && a.auto?.step === a.step ? a.step ?? undefined : undefined,
      interval: a.step && a.scale === 'value' && (y || a.auto?.step !== a.step || as.minor_step) ? a.step : undefined,
      ...(as.break_lo !== undefined && as.break_hi !== undefined && (a.scale === 'value' || a.scale === 'time') ? { breaks: [{ start: as.break_lo, end: as.break_hi, gap: 8 }] } : {}),
      minInterval: (a.unit === 'скв.' || a.unit === 'ед.') && a.scale === 'value' ? 1 : undefined,      // скважин — целое число, делений по 0,5 не бывает
      data: a.scale === 'category' ? a.categories ?? [] : undefined,
      name: as.title_visible === false || surfaceAxis(a) ? '' : narrow ? narrow.text : nameRich.text,
      // подпись шкалы Y — горизонтально над осью, читается без наклона головы; «вдоль оси» — повернута, как в Excel
      nameLocation: y ? (along ? 'middle' : a.inverse ? 'start' : 'end') : atEnd ? 'end' : 'middle', nameGap: y ? (along ? 58 : 14) : atEnd ? 8 : 30,
      ...(y && along ? { nameRotate: position === 'y' ? 90 : -90 } : {}),
      ...(narrow?.cut ? { triggerEvent: true, tooltip: { show: true, formatter: () => richHtml(axisTitle(a.label, shownUnit(a))) } } : {}),
      nameTextStyle: y && !along
        ? { color: ink, fontSize: as.title_size ?? SIZE.title, fontFamily: family, ...titleFont, align: position === 'y' ? 'left' : 'right', ...(narrow ? { verticalAlign: 'bottom', lineHeight: 20 } : {}), padding: position === 'y' ? [0, 0, 0, -58] : [0, -8 - rightOffset(Y_NAMES.indexOf(position as YName)), 0, 0], rich: nameRich.rich }
        : { color: ink, fontSize: as.title_size ?? SIZE.title, fontFamily: family, ...titleFont, rich: nameRich.rich },
      axisLine: { onZero: false, show: surfaceAxis(a) ? false : as.line ?? true, lineStyle: { color: lineColor, width: as.line_width ?? 1 } },
      ...(y && rightOffset(Y_NAMES.indexOf(position as YName)) ? { offset: rightOffset(Y_NAMES.indexOf(position as YName)) } : {}),
      axisTick: { ...tickOpt(as.ticks ?? (y ? 'out' : undefined), lineColor, false, 5), },   // засечка категории — посередине столбца, как в файле
      ...(as.minor_ticks || minorGrid ? { minorTick: { ...tickOpt(as.minor_ticks ?? 'none', lineColor, false, 3), ...(minorBy ? { splitNumber: minorBy } : {}) } } : {}),
      ...(minorGrid ? { minorSplitLine: { show: true, lineStyle: { color: cs.minor_grid_color || tk.grid, width: cs.minor_grid_width ?? 0.5, type: DASH[cs.minor_grid_dash ?? 'dot'], opacity: 0.6 } } } : {}),
      axisLabel: {
        color: ink, fontSize: as.tick_size ?? SIZE.tick, fontFamily: family, hideOverlap: true, margin: 10,
        fontWeight: as.tick_bold ? 700 : undefined, fontStyle: as.tick_italic ? 'italic' : undefined,
        ...(as.label_rotate ? { rotate: as.label_rotate } : {}),
        ...(position === 'y' && a.scale === 'category' ? { width: gridLeft(chart) - 16, overflow: 'truncate' } : {}),
        ...(a.scale === 'time'
          ? dateFormat ? { formatter: dateFormat } : { formatter: { year: '{yyyy}', month: '{MM}.{yyyy}', day: '{dd}.{MM}', hour: '{HH}:{mm}', minute: '{HH}:{mm}', second: '{HH}:{mm}:{ss}', none: '{dd}.{MM}.{yyyy}' } }
          : a.scale === 'category' ? (as.category_names || as.category_wrap ? { formatter: (v: string) => categoryLabel(String(v), as), interval: 0 } : {}) : surfaceAxis(a) ? { rich: { pressure: { color: as.surface_pressure_tick_color || a.color || as.surface_pressure_line_color || as.line_color ? displayInk(as.surface_pressure_tick_color || a.color || as.surface_pressure_line_color || as.line_color!, chart) : surfaceAutoColor(chart, Y_NAMES.indexOf(position as YName), true) }, level: { color: as.surface_level_tick_color || a.color || as.surface_level_line_color || as.line_color ? displayInk(as.surface_level_tick_color || a.color || as.surface_level_line_color || as.line_color!, chart) : surfaceAutoColor(chart, Y_NAMES.indexOf(position as YName), false) }, zero: { color: ink } }, formatter: (v: number) => v > 0 ? `{pressure|+${formatNumber(v, as.decimals ?? null)}}` : v < 0 ? `{level|${formatNumber(v, as.decimals ?? null)}}` : '{zero|0}' } : { formatter: (v: number) => formatNumber(positiveNumber(v, as.positive) / factor, as.decimals ?? null) }),
      },
      splitLine: { show: showGrid && (position === 'y' || position === 'x') && (y || a.scale !== 'category'),
        lineStyle: { color: cs.grid_color || tk.grid, width: cs.grid_width ?? 1, ...(cs.grid_dash ? { type: DASH[cs.grid_dash] } : {}) } },
    }
  }

  const xMain = axis(chart.x, 'x')
  const xSpec = chart.x.style
  const timeStep = steps.x?.unit !== 'num' ? steps.x ?? xSpec?.calendar_step : xSpec?.calendar_step
  const timeMinor = xSpec?.calendar_minor_step
  const dateEnds = [Infinity, -Infinity]
  if (time && (timeStep || timeMinor)) {
    for (const s of base.series) for (const v of s.x) {
      const n = toNumber(v, 'time')
      if (Number.isFinite(n)) { dateEnds[0] = Math.min(dateEnds[0], n); dateEnds[1] = Math.max(dateEnds[1], n) }
    }
  }
  const dateLo = xMain.min ?? dateEnds[0], dateHi = xMain.max ?? dateEnds[1]
  const accepted = (points: number[]) => points.length && points.length <= MAX_TICKS ? points : undefined
  const majorDates = timeStep ? accepted(calendarTicks(dateLo, dateHi, timeStep)) : undefined
  const minorDates = timeMinor ? accepted(calendarTicks(dateLo, dateHi, timeMinor)) : undefined
  // Дополнительная ось без подписей использует тот же масштаб и окно. У ECharts для оси времени нет minorTick.
  const minorAxis = (primary: ReturnType<typeof axis>, positions: number[], spec: Axis['style'], main?: number[]) => {
    const ticks = positions.filter(v => !main?.includes(v))
    const cs = chart.style
    return { ...primary, name: '', axisLabel: { show: false }, axisLine: { ...primary.axisLine, show: false },
      axisTick: { ...tickOpt(spec?.minor_ticks ?? 'out', spec?.line_color || tk.axis, false, 3), customValues: ticks },
      minorTick: { show: false }, minorSplitLine: undefined, axisPointer: { show: false },
      splitLine: { show: cs?.minor_grid === 'show', customValues: ticks,
        lineStyle: { color: cs?.minor_grid_color || tk.grid, width: cs?.minor_grid_width ?? 0.5, type: DASH[cs?.minor_grid_dash ?? 'dot'] } } }
  }
  const numericMinor = (primary: ReturnType<typeof axis>, step: number | undefined) => {
    const { min, max } = primary
    if (primary.type !== 'value' || !step || min == null || max == null || (max - min) / step > 600) return undefined
    const start = primary.inverse ? max : min
    const sign = primary.inverse ? -1 : 1
    const major = primary.interval
    return Array.from({ length: Math.floor((max - min) / step + 1e-9) + 1 }, (_, i) => i)
      .filter(i => i !== 0 && (!major || Math.abs(i * step / major - Math.round(i * step / major)) > 1e-8))
      .map(i => start + sign * i * step)
  }
  const xMinor = minorDates ?? numericMinor(xMain, xSpec?.minor_step)
  const xConfigured = { ...xMain, ...(minorDates ? { min: dateLo, max: dateHi } : {}),
    ...(majorDates ? { axisLabel: { ...xMain.axisLabel, customValues: majorDates,
      formatter: xSpec?.date_format?.replace(/(dd|MM|yyyy)/g, '{$1}') ??
        (timeStep?.unit === 'year' ? '{yyyy}' : timeStep?.unit === 'month' ? '{MM}.{yyyy}' : '{dd}.{MM}.{yyyy}') }, axisTick: { ...xMain.axisTick, customValues: majorDates },
      splitLine: { ...xMain.splitLine, customValues: majorDates } } : {}),
    ...(xMinor ? { minorTick: { show: false }, minorSplitLine: undefined } : {}) }
  const yMain = yAxesOf(chart).map((a, i) => axis(a, Y_NAMES[i]))
  const yExtra = yMain.flatMap((a, i) => {
    const spec = yAxisAt(chart, i).style
    const ticks = numericMinor(a, spec?.minor_step)
    if (!ticks) return []
    yMain[i] = { ...a, minorTick: { show: false }, minorSplitLine: undefined }
    return [{ ...minorAxis(a, ticks, spec), position: i === 0 ? 'left' : 'right' }]
  })
  const yZoom = Array.from({ length: yMain.length + yExtra.length }, (_, i) => i)
  const xZoom = xMinor ? [0, 1] : 0
  const category = chart.x.scale === 'category'
  let lo = 0, hi = 0
  if (category) for (const s of chart.series) for (const v of s.y) if (typeof v === 'number') { lo = Math.min(lo, v); hi = Math.max(hi, v) }
  const barFmt = formatter(chart.y, hi - lo || 1)
  const hasBox = chart.series.some(s => s.kind === 'box')
  // точки, окрашенные третьим значением (конструктор): одна шкала цвета справа на все такие серии
  const colored = chart.series.map((s, i) => ({ s, i })).filter(({ s }) => s.kind === 'points' && s.values?.some(v => v != null))
  const shades = colored.flatMap(({ s }) => (s.values ?? []).filter((v): v is number => v != null && Number.isFinite(v)))
  const shadeLo = shades.length ? shades.reduce((a, b) => Math.min(a, b)) : 0, shadeHi = shades.length ? shades.reduce((a, b) => Math.max(a, b)) : 1
  const shadeFmt = (n: number) => formatNumberUpTo(n, 3)
  const shadeTitle = [...new Set(colored.map(({ s }) => s.values_label).filter(Boolean))].join(' / ')
  return {
    animation: false,
    useUTC: true,
    textStyle: { fontFamily: chart.style?.font ? fontCss(chart.style.font) : FONT, color: displayInk(chart.style?.text_color || tk.ink, chart) },
    ...(colored.length ? { visualMap: { type: 'continuous', min: shadeLo, max: shadeHi === shadeLo ? shadeLo + 1 : shadeHi, dimension: 4, seriesIndex: colored.map(c => c.i),
      right: 4, top: 'middle', itemHeight: 150, itemWidth: 12, calculable: false, text: [`${shadeTitle}\n${shadeFmt(shadeHi)}`, shadeFmt(shadeLo)],
      inRange: { color: ['#440154', '#3b528b', '#21908d', '#5dc863', '#fde725'] }, textStyle: { color: tk.ink, fontSize: SIZE.small } } } : {}),
    grid: { left: gridLeft(chart), right: gridRight(chart), top: Math.max(40, 24 + 20 * nameLines), bottom: navigator ? 90 : 54,
      // область построения: фон и рамка (модель оформления: plot_background, plot_border_*)
      ...(chart.style?.plot_background || chart.style?.plot_border_color || chart.style?.plot_border_width ? { show: true,
        backgroundColor: chart.style.plot_background || 'transparent', borderColor: chart.style.plot_border_color || tk.axis,
        borderWidth: chart.style.plot_border_color || chart.style.plot_border_width ? chart.style.plot_border_width ?? 1 : 0 } : {}) },
    xAxis: xMinor ? [xConfigured, { ...minorAxis(xConfigured, xMinor, xSpec, majorDates), position: 'bottom' }] : xConfigured,
    yAxis: [...yMain, ...yExtra],
    // легенда — своя, под графиком (ChartLegend); компонент ECharts скрыт и только хранит, какие серии видны
    legend: { show: false, data: legend },
    tooltip: custom || !tooltipsOn.get() ? { show: false } : {
      trigger: hasBox ? 'item' : 'axis', confine: true, className: 'atlas-tip', padding: 0, borderWidth: 0,
      backgroundColor: 'transparent', extraCssText: 'box-shadow:none;',
      axisPointer: { type: 'shadow', shadowStyle: { color: alpha(tk.ink, 0.05) } },
      formatter: (raw: unknown) => {
        const list = (Array.isArray(raw) ? raw : [raw]) as { seriesName: string; seriesIndex: number; seriesType: string; name: string; data: unknown; color: string }[]
        if (!list.length) return ''
        if (list[0].seriesType === 'boxplot') {
          const p = list[0], names = ['Верхний ус', 'Q3', 'Медиана', 'Q1', 'Нижний ус']
          const v = (p.data as number[]).slice(-5).reverse()
          return tipHtml(escapeHtml(p.name), [{ name: p.seriesName, color: p.color, dash: false, value: '' }],
            names.map((n, i) => `${n}: <b>${formatNumber(v[i])}</b>`))
        }
        const yAxis = (i: number) => yAxisAt(chart, yIndexOf(chart, chart.series[i]?.axis))
        return tipHtml(escapeHtml(list[0].name), list.filter(p => Array.isArray(p.data) && p.data[1] !== null).map(p => ({
          name: p.seriesName, color: p.color, dash: false,
          value: '<b>' + barFmt((p.data as number[])[1]) + '</b>' + (yAxis(p.seriesIndex).unit ? ' ' + yAxis(p.seriesIndex).unit : ''),
        })), [])
      },
    },
    dataZoom: category ? [
      // категории по X: масштаб только по шкалам Y (Ctrl + колесо), как у остальных графиков
      { type: 'inside', yAxisIndex: yZoom, filterMode: 'none', zoomOnMouseWheel: 'ctrl', moveOnMouseWheel: false, moveOnMouseMove: false, preventDefaultMouseMove: false },
    ] : [
      // Ctrl + колесо — масштаб; сдвиг полем (ЛКМ) — свой обработчик ниже, одинаковый по X и Y для любых графиков; страница при этом прокручивается колесом как обычно
      { type: 'inside', xAxisIndex: xZoom, filterMode: 'none', zoomOnMouseWheel: 'ctrl', moveOnMouseWheel: false, moveOnMouseMove: false, preventDefaultMouseMove: false },
      ...(time ? [] : [{ type: 'inside', yAxisIndex: yZoom, filterMode: 'none', zoomOnMouseWheel: 'ctrl', moveOnMouseWheel: false, moveOnMouseMove: false, preventDefaultMouseMove: false }]),
      // навигатор: весь период тенью и выбранное окно, его края и середину можно тянуть
      ...(navigator ? [{
        type: 'slider', xAxisIndex: xZoom, filterMode: 'none', height: 22, bottom: 8, left: 64, right: yCount(chart) > 1 ? Y_BAND * (yCount(chart) - 1) : 20,
        brushSelect: false, showDataShadow: true, showDetail: false, borderColor: tk.axis, backgroundColor: 'transparent', borderRadius: 4,
        fillerColor: alpha(tk.accent, 0.12),
        dataBackground: { lineStyle: { color: tk.faint, width: 1 }, areaStyle: { color: alpha(tk.faint, 0.18) } },
        selectedDataBackground: { lineStyle: { color: tk.accent, width: 1 }, areaStyle: { color: alpha(tk.accent, 0.18) } },
        handleSize: '110%', handleStyle: { color: tk.surface, borderColor: tk.accent, borderWidth: 1.5 },
        moveHandleSize: 5, moveHandleStyle: { color: alpha(tk.accent, 0.45) },
        emphasis: { handleStyle: { borderColor: tk.ink }, moveHandleStyle: { color: tk.accent } },
        textStyle: { color: tk.muted, fontSize: SIZE.small },
        labelFormatter: (v: number) => (time ? formatDate(new Date(v).toISOString().slice(0, 10)) : formatNumber(v)),
      }] : []),
    ],
    // кнопки масштаба — в заголовке графика (ChartView), панель ECharts скрыта и даёт только выделение области
    toolbox: {
      show: false,
      feature: {
        restore: { title: 'Сбросить масштаб' },
      },
    },
    series: withAnnotations(withBands(chart.series.map(s => {
      const L: Look = s.look ?? {}
      const c = color(s)
      const hollow = L.hollow ?? s.hollow
      // граница маркера и подписи данных из оформления (модель v2): не заданное — как задано модулем
      const edge = (fallback: string, width: number) => ({ borderColor: L.marker_border ? displayInk(L.marker_border, chart) : fallback, borderWidth: L.marker_border_width ?? width })
      // ручной выбор подписей (Look.label_pick): у остальных точек подпись не рисуется; ключ — исходное значение X
      const pick = L.label_pick ? new Set(L.label_pick) : null
      const rawKey = pick && time ? new Map(s.x.map(v => [toNumber(v, 'time'), pointKey(v)] as const)) : null
      const picked = (row: unknown) => !pick || pick.has(rawKey ? rawKey.get(Number(row)) ?? '' : pointKey(row))
      const dataLabel = (position: string, fallbackDecimals: number | null) => ({
        show: true, position: L.label_position ?? position, distance: 2, fontFamily: fontCss('times'), fontSize: L.label_size ?? SIZE.label, color: tk.ink, ...(L.label_angle !== undefined ? { rotate: L.label_angle } : {}),
        formatter: (p: { value: unknown; name?: string }) => { const v = Number(Array.isArray(p.value) ? p.value[1] : p.value)
          if (pick && !picked(Array.isArray(p.value) ? p.value[0] : p.name)) return ''
          return Number.isFinite(v) ? formatNumber(v, L.label_decimals ?? fallbackDecimals) : '' } })
      const blur = total <= BLUR_LIMIT
      const emphasis = { focus: blur ? 'series' : 'none', blurScope: 'coordinateSystem' }
      const blurred = { lineStyle: { opacity: 0.25 }, itemStyle: { opacity: 0.25 } }
      if (s.kind === 'box') {     // y — пять чисел на категорию оси X; пустая категория — без ящика
        const empty = ['-', '-', '-', '-', '-']
        return { name: key(s), type: 'boxplot', color: c, data: s.y.map(v => Array.isArray(v) ? v : empty),
          itemStyle: { color: alpha(c, 0.16), borderColor: c, borderWidth: 1.5 }, boxWidth: [6, 36],
          emphasis: { itemStyle: { color: alpha(c, 0.3), borderWidth: 2 } } }
      }
      const xs = time ? s.x.map(v => { const n = toNumber(v, 'time'); return Number.isFinite(n) ? n : null }) : s.x
      const rich = !!(s.ids || s.labels || s.values)
      const data = rich
        ? xs.map((x, j) => [x, s.y[j], s.ids?.[j] ?? '', s.labels?.[j] ?? '', s.values?.[j] ?? null])
        : xs.map((x, j) => [x, s.y[j]])
      let rows = s.kind === 'points' ? data.filter(([x, y]) => x !== null && y !== null) : data
      if (s.kind === 'line' && time && !excludeMode && isDense(s, rows.length) && smoothLines.get()) rows = binned(rows, SMOOTH_BINS) as typeof rows
      const common = { name: key(s), data: rows, color: c, yAxisIndex: yIndexOf(chart, s.axis),
        silent: custom, emphasis, blur: blurred, ...(s.stack ? { stack: s.stack } : {}) }
      if (s.kind === 'bar') {
        // столбцы под линиями и точками (z), у соседних рядов зазор, у стопки одна колонка
        const own = chart.id.startsWith('builder')
        const wide = chart.id.startsWith('gis-combo')   // редких замеров мало: столбцы широкие, полупрозрачные, кривая поверх
        const share = !!s.segments                       // стопка с числами внутри сегментов (классы производительности)
        if (share) {
          const sides = calloutSides(chart), fontFamily = fontCss('times'), stackTop = segmentTop(chart), segSize = chart.style?.segment_text_size ?? SIZE.callout
          const si = chart.series.indexOf(s)
          const items = rows.map((row, j) => {
            const text = s.segments?.[j] ?? '', v = Number(s.y[j])
            if (!text || !Number.isFinite(v)) return { value: row, label: { show: false } }
            if (v / stackTop >= narrowOf(chart) / 100) return { value: row, label: { show: true, position: 'inside', fontFamily, fontSize: segSize, color: onColor(c, tk.ink), formatter: text } }
            if (calloutsOf(chart) === 'dot') return { value: row, label: { show: true, position: 'inside', fontFamily, fontSize: SIZE.callDot, color: onColor(c, tk.ink), formatter: /^\d+$/.test(text) ? '●'.repeat(Number(text)) : '●' } }
            const side = sides.get(`${si}:${j}`) ?? 'right'
            const label = { show: true, position: side, distance: 1, fontFamily, fontSize: segSize,
              formatter: side === 'right' ? `{ln|─}{bx|${text}}` : `{bx|${text}}{ln|─}`,
              rich: { ln: { color: tk.faint, fontSize: segSize }, bx: { color: tk.ink, backgroundColor: tk.surface, borderColor: c, borderWidth: 1.5, borderRadius: 4, padding: [1, 4] } } }
            return { value: row, label }
          })
          return { ...common, data: items, type: 'bar', barMaxWidth: 64, barGap: '12%', barCategoryGap: '55%', itemStyle: { color: c, borderColor: tk.ink, borderWidth: 0.4 }, emphasis: { focus: 'none', itemStyle: { color: c } } }
        }
        return { ...common, type: 'bar', ...(own ? { z: 1.5, barMaxWidth: 48, barMinWidth: 1 } : wide ? { z: 1.5, barMaxWidth: 64, barMinWidth: 14 } : chart.x.scale === 'category' ? { barMaxWidth: 80, barCategoryGap: '25%' } : { barMaxWidth: 24 }), barGap: '12%',
          itemStyle: { color: c, borderRadius: own && s.stack ? 0 : [4, 4, 0, 0], ...(L.hatch ? { decal: decalOf(L.hatch, L.hatch_color) } : {}), ...(L.opacity !== undefined ? { opacity: L.opacity } : wide ? { opacity: 0.6 } : {}) },
          // подписи значений: целые, над столбиком; при тесноте ECharts прячет лишние, чтобы соседние не налезали
          ...(s.captions?.some(Boolean)
            ? { label: { show: true, position: 'top', distance: 3, fontSize: SIZE.small, color: tk.ink, lineHeight: 14, formatter: (p: { dataIndex: number }) => s.captions?.[p.dataIndex] ?? '' } }   // свой текст над столбцом: число и доля группы
            : L.valueLabels ? { label: dataLabel('top', 0), labelLayout: { hideOverlap: true } } : {}),
          emphasis: { focus: 'none', itemStyle: { color: c } } }
      }
      const width = L.width ?? (s.width || 2)
      if (s.kind === 'line') {
        // в режиме «Только замеры» на линиях видны сами замеры (перекрывающиеся ECharts скрывает)
        const markers = !s.transition && (L.marker ?? (hasMarkers(s, excludeMode, mode) && (excludeMode || !isDense(s, rows.length))))
        const mc = L.markerColor ? displayInk(L.markerColor, chart) : c
        const area = s.fill || !!s.stack
        return { ...common, type: 'line', z: s.fill ? 1 : s.markers ? 3 : 2, connectNulls: false, ...(s.step ? { step: 'end' } : {}),
          sampling: rows.length > LARGE && !markers && thinCharts.get() ? 'lttb' : undefined,
          showSymbol: markers, showAllSymbol: 'auto', symbol: markers ? markerSymbol(L.shape, SYMBOL[s.symbol]) : 'none', symbolSize: L.size ?? (rows.length > 150 ? 4 : s.markers ? 7 : 5),
          itemStyle: hollow ? { color: plotBackground(chart), ...edge(mc, 1.8) } : { color: mc, ...edge(plotBackground(chart), 1.5) },
          ...(L.valueLabels ? { label: dataLabel('top', null), labelLayout: { hideOverlap: true } } : {}),
          lineStyle: { color: c, width, type: L.dash ? DASH[L.dash] : dashOf(s), cap: 'round', join: 'round', opacity: L.line === false ? 0 : s.opacity < 1 && !s.fill ? s.opacity : 1 },
          ...(area ? { areaStyle: { color: c, opacity: s.fill ? L.opacity ?? 0.6 : 0.6 } } : {}),
          emphasis: { ...emphasis, lineStyle: { width: width + 1 } } }
      }
      const keepLabels = L.valueLabels && L.label_hide_overlap === false
      const big = rows.length > LARGE && !keepLabels
      // Подписи (например, причина отсутствия замера) — текст над точкой; индекс точки совпадает, т.к. пустых точек нет.
      const captions = s.captions ?? null
      const caption = captions ? {
        show: true, position: 'top' as const, distance: 6, fontSize: SIZE.small, color: tk.ink, padding: [2, 5], borderRadius: 4,
        backgroundColor: tk.surface, borderColor: c, borderWidth: 1,
        formatter: (p: { dataIndex: number }) => captions[p.dataIndex] ?? '',
      } : undefined
      // hideOverlap: соседние подписи не налезают друг на друга — скрытая подпись видна в подсказке точки
      const labels = caption ?? (L.valueLabels && !big ? dataLabel('top', null) : undefined)
      const focused = selectedPoint && rows.findIndex(row => row[2] === selectedPoint)
      const marked = typeof focused === 'number' && focused >= 0
      return { ...common, ...(marked ? { data: rows.map((row, i) => i === focused
          ? { value: row, symbolSize: (L.size ?? 9) + 7, itemStyle: { borderColor: tk.ink, borderWidth: 2 } } : row) } : {}),
        type: 'scatter', z: hollow ? 4 : 3, symbol: L.marker === false ? 'none' : markerSymbol(L.shape, SYMBOL[s.symbol]), symbolSize: L.size ?? (big ? 5 : hollow ? 10 : 9),
        large: big, largeThreshold: LARGE, progressive: 0, ...(labels ? { label: labels,
          labelLayout: keepLabels ? { hideOverlap: false, moveOverlap: 'shiftY' } : { hideOverlap: true } } : {}),
        itemStyle: {
          ...(hollow
            ? { color: 'rgba(255,255,255,0)', ...edge(L.markerColor ? displayInk(L.markerColor, chart) : c, 1.8) }
            : big ? { color: alpha(c, 0.55) } : { color: L.markerColor ? displayInk(L.markerColor, chart) : c, ...edge(plotBackground(chart), 1.5) }),
          ...(s.opacity < 1 ? { opacity: s.opacity } : {}) } }
    }), chart, tk), chart).concat(surfaceDecoration(chart, tk)),
  }
}

/** Подписи двух физических величин перемещаются вслед за масштабом оси. */
function surfaceDecoration(chart: Chart, tk: ChartTokens): Record<string, unknown>[] {
  const index = yAxesOf(chart).findIndex(surfaceAxis)
  if (index < 0) return []
  const a = yAxisAt(chart, index)
  const autoColor = (positive: boolean) => surfaceAutoColor(chart, index, positive)
  const first = chart.series.flatMap(s => s.x).find(x => x != null)
  if (first == null) return []
  const x = chart.x.scale === 'time' ? toNumber(first, 'time') : Number(first)
  if (!Number.isFinite(x)) return []
  return [{ type: 'custom', name: '__surface_axis', silent: true, tooltip: { show: false }, z: 1, clip: false,
    xAxisIndex: 0, yAxisIndex: index, encode: { x: -1, y: -1 }, data: [[x, 0]],
    renderItem: (params: { coordSys: { x: number; y: number; width: number; height: number } }, api: { coord: (v: number[]) => number[] }) => {
      const area = params.coordSys, p0 = api.coord([x, 0])[1]
      if (!Number.isFinite(p0)) return null
      const zero = Math.max(area.y, Math.min(area.y + area.height, p0))
      const right = index > 0, sideX = right ? area.x + area.width + 98 : area.x - 98
      const children: Record<string, unknown>[] = []
      if (p0 >= area.y && p0 <= area.y + area.height) children.push({ type: 'line', shape: { x1: area.x, y1: p0, x2: area.x + area.width, y2: p0 }, style: { stroke: tk.muted, lineWidth: 1, lineDash: [5, 4], opacity: .8 } })
      const topIsPositive = !a.inverse
      const linePart = (top: number, bottom: number, positive: boolean) => {
        if (bottom - top < 1 || a.style?.line === false) return
        const spec = a.style ?? {}, prefix = positive ? 'surface_pressure' : 'surface_level'
        const stroke = spec[`${prefix}_line_color`] || spec.line_color
        children.push({ type: 'line', shape: { x1: right ? area.x + area.width : area.x, y1: top, x2: right ? area.x + area.width : area.x, y2: bottom },
          style: { stroke: stroke ? displayInk(stroke, chart) : autoColor(positive), lineWidth: spec.line_width ?? 1 } })
      }
      linePart(area.y, zero, topIsPositive); linePart(zero, area.y + area.height, !topIsPositive)
      if (a.style?.title_visible !== false) {
        const topIsPositive = !a.inverse
        const part = (top: number, bottom: number, positive: boolean) => {
          if (bottom - top < 1) return
          const spec = a.style ?? {}
          const prefix = positive ? 'surface_pressure' : 'surface_level'
          if (spec[`${prefix}_visible`] === false) return
          const titleColor = spec[`${prefix}_color`] || a.color || spec[`${prefix}_line_color`] || spec.line_color
          const color = titleColor ? displayInk(titleColor, chart) : autoColor(positive)
          const shared = a.label !== SURFACE_AXIS ? a.label.split('\n').map(s => s.trim()).filter(Boolean) : []
          const sharedPart = positive ? shared[shared.length - 1] : shared.length > 1 ? shared[0] : undefined
          const custom = spec[`${prefix}_title`] || sharedPart
          const fullLabel = custom || (positive ? 'Давление Ризб / Руст, кгс/см²' : 'Уровень жидкости, м')
          const label = !custom && bottom - top < fullLabel.length * 10 * .55 + 8 ? (positive ? 'Ризб / Руст, кгс/см²' : 'Уровень, м') : fullLabel
          const explicitSize = spec[`${prefix}_size`] ?? spec.title_size
          const size = explicitSize ?? Math.min(SIZE.title, Math.max(8, (bottom - top - 8) / (label.length * .55)))
          const bold = spec[`${prefix}_bold`] ?? spec.title_bold
          const italic = spec[`${prefix}_italic`] ?? spec.title_italic
          const font = spec[`${prefix}_font`] || spec.font || chart.style?.font || 'times'
          const rotation = (spec[`${prefix}_rotation`] ?? 90) * Math.PI / 180
          const segmentColor = spec[`${prefix}_line_color`] || spec.line_color
          const stroke = segmentColor ? displayInk(segmentColor, chart) : autoColor(positive)
          children.push({ type: 'line', shape: { x1: sideX, y1: top + 3, x2: sideX, y2: bottom - 3 }, style: { stroke, lineWidth: 1 } })
          for (const y of [top + 3, bottom - 3]) children.push({ type: 'line', shape: { x1: sideX, y1: y, x2: sideX + (right ? -6 : 6), y2: y }, style: { stroke, lineWidth: 1 } })
          children.push({ type: 'text', x: sideX + (right ? 13 : -13), y: (top + bottom) / 2, rotation,
            style: { text: label, fill: color, font: `${italic ? 'italic ' : ''}${bold ? 'bold ' : ''}${size}px ${fontCss(font)}`, align: 'center', verticalAlign: 'middle' } })
        }
        part(area.y, zero, topIsPositive); part(zero, area.y + area.height, !topIsPositive)
      }
      return { type: 'group', children }
    } }]
}

/** Аннотации графика (style.annotations): линии уровня, полосы и подписи в координатах данных — markLine, markArea, markPoint на первом ряду основной оси. */
function withAnnotations(series: Record<string, unknown>[], chart: Chart): Record<string, unknown>[] {
  const list = chart.style?.annotations ?? []
  if (!list.length || !series.length) return series
  const timeX = chart.x.scale === 'time', numericX = chart.x.scale === 'value' || chart.x.scale === 'log' || timeX
  const num = (t: string | undefined, time: boolean) => parseBound(t ?? '', time)
  const lines: unknown[] = [], areas: unknown[] = [], points: unknown[] = []
  for (const a of list) {
    const color = displayInk(a.color ?? '#c0392b', chart), size = a.size ?? 12
    const dash = a.dash === 'dot' ? 'dotted' : a.dash === 'dashdot' ? [8, 3, 2, 3] : a.dash === 'longdash' ? [12, 4] : a.dash === 'dash' ? 'dashed' : 'solid'
    const lineStyle = { color, width: a.width ?? 1.5, type: dash }
    const textStyle = { color: a.text_color ? displayInk(a.text_color, chart) : color, fontSize: size, fontFamily: fontCss(a.font ?? chart.style?.font),
      fontWeight: a.bold ? 'bold' : 'normal', fontStyle: a.italic ? 'italic' : 'normal', rotate: a.rotation ?? 0 }
    const label = a.text ? { show: true, formatter: a.text, ...textStyle, position: 'insideEndTop' } : { show: false }
    if (a.kind === 'hline') { const v = num(a.value, false); if (v !== null) lines.push({ yAxis: v, lineStyle, label }) }
    else if (a.kind === 'vline') { const v = numericX ? num(a.value, timeX) : null; if (v !== null) lines.push({ xAxis: v, lineStyle, label }) }
    else if (a.kind === 'hband') {
      const lo = num(a.value, false), hi = num(a.to, false)
      if (lo !== null && hi !== null) areas.push([{ yAxis: Math.min(lo, hi), name: a.text, itemStyle: { color, opacity: a.opacity ?? 0.16 }, label: { ...label, position: 'insideTop' } }, { yAxis: Math.max(lo, hi) }])
    } else if (a.kind === 'vband') {
      const lo = numericX ? num(a.value, timeX) : null, hi = numericX ? num(a.to, timeX) : null
      if (lo !== null && hi !== null) areas.push([{ xAxis: Math.min(lo, hi), name: a.text, itemStyle: { color, opacity: a.opacity ?? 0.16 }, label: { ...label, position: 'insideTop' } }, { xAxis: Math.max(lo, hi) }])
    } else if (a.kind === 'text') {
      const x = numericX ? num(a.x, timeX) : null, y = num(a.y, false)
      if (x !== null && y !== null && a.text) points.push({ coord: [x, y], symbol: 'none', label: { show: true, formatter: a.text, ...textStyle } })
    }
  }
  if (!lines.length && !areas.length && !points.length) return series
  const at = Math.max(0, chart.series.findIndex(s => (s.axis ?? 'y') === 'y'))
  const head = series[at] ?? series[0]
  const prev = (head.markArea as { data?: unknown[] } | undefined)?.data ?? []
  const next = { ...head,
    ...(lines.length ? { markLine: { silent: true, symbol: 'none', animation: false, data: lines } } : {}),
    ...(areas.length || prev.length ? { markArea: { silent: true, z: 0, data: [...prev, ...areas] } } : {}),
    ...(points.length ? { markPoint: { silent: true, animation: false, data: points } } : {}) }
  return series.map(x => (x === head ? next : x))
}

/** Годы над столбцами: подложка и подпись полосой (markArea) на первом ряду. */
function withBands(series: Record<string, unknown>[], chart: Chart, tk: { ink: string }): Record<string, unknown>[] {
  const bands = chart.bands ?? []
  if (!bands.length || !series.length) return series
  const data = bands.map(b => [
    { xAxis: b.first - 0.5, name: b.label, itemStyle: { color: b.shaded ? 'rgba(128,128,128,0.16)' : 'rgba(0,0,0,0)' },
      label: { show: true, position: 'top', color: tk.ink, fontWeight: 'bold', fontSize: SIZE.small } },
    { xAxis: b.last + 0.5 }])
  const [head, ...rest] = series
  return [{ ...head, markArea: { silent: true, z: 0, data } }, ...rest]
}

interface TipRow { name: string; color: string; dash: boolean; value: string; strong?: boolean; symbol?: string }

function keyHtml(r: TipRow) {
  return r.symbol
    ? `<i class="tip-dot" style="background:${r.color}"></i>`
    : `<i class="tip-key${r.dash ? ' dashed' : ''}" style="--c:${r.color}"></i>`
}

/** Карточка подсказки: значение крупно, название серии тише (подписи из данных экранируются). */
function tipHtml(head: string, rows: TipRow[], extra: string[], foot = '') {
  return `<div class="tip-card">${head ? `<div class="tip-head">${head}</div>` : ''}`
    + rows.map(r => `<div class="tip-row${r.strong ? ' strong' : ''}">${keyHtml(r)}<span class="tip-name">${escapeHtml(r.name)}</span>`
      + `<span class="tip-value">${r.value}</span></div>`).join('')
    + (extra.length ? `<div class="tip-extra">${extra.join('<br>')}</div>` : '')
    + (foot ? `<div class="tip-foot">${foot}</div>` : '') + '</div>'
}

const MAX_ROWS = 10

/** Закреплённая подсказка; off — сдвиг карточки от её точки в пикселях, если карточку перетащили. */
interface Pin { x: number; y: number; axis: number; html: string; el: HTMLDivElement; off: [number, number] | null
  token: number; shared: boolean; own: boolean }   // token — запись в общем списке; own — закреплена на этом графике, а не пришла с другого

/** Ближайшая к точке (px, py) точка прямоугольника карточки — конец линии-выноски. */
const nearestOnBox = (px: number, py: number, l: number, t: number, w: number, h: number): [number, number] =>
  [Math.max(l, Math.min(l + w, px)), Math.max(t, Math.min(t + h, py))]
interface Plotted { x: number; x2?: number; label: string; kind: ChartEvent['kind'] }

/** Ключ общего перекрестия: все графики по времени — вместе, остальные — с той же подписью и единицей оси X. */
const syncKey = (chart: Chart) =>
  chart.x.scale === 'category' ? null : chart.x.scale === 'time' ? 'time' : `${chart.x.scale}|${chart.x.label}|${chart.x.unit}`

/** Сомнительная точка: второй щелчок по ней за паузу подтверждает, одиночный исключает (после паузы, чтобы успеть на второй). */
const SUSPECT_CLICK_MS = 350
function suspectClick(st: { pending: null | { id: string; dataset: string; timer: number }; onExclude: (d: string, i: string) => void; onConfirm?: (d: string, i: string) => void },
                      dataset: string, id: string) {
  const pend = st.pending
  st.pending = null
  if (pend) window.clearTimeout(pend.timer)
  if (pend && pend.id === id && st.onConfirm) { st.onConfirm(dataset, id); return }
  if (pend) st.onExclude(pend.dataset, pend.id)          // другая сомнительная точка: предыдущая исключается сразу
  const timer = window.setTimeout(() => { st.pending = null; st.onExclude(dataset, id) }, SUSPECT_CLICK_MS)
  st.pending = { id, dataset, timer }
}

export function ChartView({ chart: given, module, format, compact, excludeMode, onExclude, onConfirm, onNote, onOpenWell, mapLink, onDownload, onCopy, fetchWindow, onPointSelect, onTimePick, selectedPoint }: Props) {
  const box = useRef<HTMLDivElement>(null)
  const overlay = useRef<HTMLCanvasElement>(null)
  const tip = useRef<HTMLDivElement>(null)
  const stage = useRef<HTMLDivElement>(null)
  const instance = useRef<echarts.ECharts | null>(null)
  const [patch, setPatch] = useState<Patch | null>(null)
  const windowed = useMemo<Chart>(() => {
    if (!patch || patch.base !== given) return given
    return { ...given, series: given.series.map((s, i) => { const w = patch.series[i]; return w ? { ...s, x: w.x, y: w.y, ids: w.ids, labels: w.labels, values: w.values, total: w.total } : s }) }
  }, [given, patch])
  const looksAll = usePref(seriesLooks)
  const looks = useMemo(() => looksOf(given, looksAll), [given, looksAll])
  const store = usePref(projectFormats)
  const baseFont = usePref(chartFont)
  const general = useMemo<ChartFormat | undefined>(() => baseFont === 'base' ? undefined : { chart: { font: baseFont } }, [baseFont])
  // оформление проекта: общий шрифт → тема (стиль, оси, вид рядов из «Настройки») → тип графика; на экране сразу, без пересчёта
  const chart = useMemo(() => format ? applyFormat(windowed, mergeFormats(general, format.doc)) : applyFormat(windowed, mergeFormats(general, { chart: store.theme?.chart, axes: store.theme?.axes, series: looks },
    module ? store.types?.[module] : undefined, module ? store.charts?.[chartKey(module, given.id)] : undefined)), [windowed, looks, store, module, format, general])
  const [settings, setSettings] = useState(false)
  const [element, setElement] = useState<FormatElement>('chart')
  const scope = usePref(formatScope)
  const setScope = (v: FormatScope) => formatScope.set(v)
  const over = useRef(false)                            // указатель над этим графиком: Ctrl+1 открывает формат именно его
  /** Формат выбранного элемента (двойной щелчок, правая кнопка, Ctrl+1): панель открывается на нём, график остаётся виден. */
  const openFormat = (el: FormatElement) => {
    if (format?.open) { format.open(el); return }
    setElement(el); setSettings(true)
  }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!over.current || !(e.ctrlKey || e.metaKey) || e.key !== '1' || compact) return
      e.preventDefault(); state.current.openFormat(element)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [compact, element])
  const thinned = given.series.map((s, i) => [s, i] as const).filter(([s]) => s.total > s.x.length)
  const state = useRef({
    ranges: NO_RANGES as Manual, steps: NO_STEPS as Steps, setSteps: (() => {}) as (s: Steps) => void, setRanges: (() => {}) as (r: Manual) => void, openEditor: (() => {}) as (a: AxisName) => void, openFormat: (() => {}) as (e: FormatElement) => void, fitY: (() => {}) as () => void, lastChart: null as Chart | null,
    chart: given, base: given, fetchWindow, patch: null as Patch | null, pin: null as AxisPin | null, ensure: (() => {}) as () => void,
    edges: (() => null) as () => [number, number] | null,
    applyZoom: (() => {}) as () => void,
    excludeMode, onExclude, onConfirm, onNote, onPointSelect, onTimePick, pickPoint: (_s: Series, _i: number) => {}, pending: null as null | { id: string; dataset: string; timer: number }, onOpenWell: onOpenWell as Props['onOpenWell'], mapLink, tracks: [] as Track[], selected: {} as Record<string, boolean>,
    current: null as Hover | null, focused: -1, mouse: null as [number, number] | null, down: null as [number, number] | null,
    mode: 'smooth' as HoverMode, map: { x: (v: number) => v, y: Y_NAMES.map(() => (v: number) => v) as ((v: number) => number)[] }, frame: 0, tokens: null as ChartTokens | null, spans: { x: 1, y: 1, y2: 1, y3: 1, y4: 1, y5: 1 }, blur: true, draw: (() => {}) as () => void,
    id: nextSyncId(), sync: syncKey(chart), events: [] as Plotted[], hiddenEvents: new Set<string>(), pins: [] as Pin[],
    renderPins: (() => {}) as () => void, reconcile: (() => {}) as () => void,
  })
  state.current.openFormat = openFormat
  const mode = useHoverMode()
  const smooth = usePref(smoothLines)
  const theme = useAppliedTheme()
  const offEvents = usePref(hiddenEvents)
  const [hidden, setHidden] = useState<Set<string>>(new Set())       // скрытые пункты легенды (ключи серий)
  const [facetOff, setFacetOff] = useState<Set<string>>(new Set())   // скрытые значения признаков: 'Период\u0001 2024'
  const syncZoom = usePref(zoomSync)
  const tipsEnabled = usePref(tooltipsOn)
  const crossEnabled = usePref(crosshairSync)
  const pinSyncAll = usePref(pinSync)
  const kind = pinSyncKind(chart), pinsOn = pinSyncAll[kind]
  const rangeKey = `${given.title}|${given.y.label}|${rightAxes(given).map(a => a.label).join('|')}`
  const yKey = `${given.y.label}|${given.y.unit}`
  const [ranges, setRangesState] = useState<Manual>(() => ({ ...NO_RANGES, ...savedRanges.get()[rangeKey] }))      // ручные границы Y: переживают обновление данных и перезапуск
  /** Вид рядов этого графика пишется по их ключам в общее хранилище: тот же ряд на другом графике получит тот же вид. */
  const setLooks = (next: Record<string, Look>) => {
    const own = new Set(given.series.map(seriesLookKey))
    const rest = Object.fromEntries(Object.entries(seriesLooks.get()).filter(([k]) => !own.has(k)))
    seriesLooks.set({ ...rest, ...next })
  }
  /** Щелчок по точке в режиме «Выбор подписей»: переключает подпись этой точки (хранится в виде ряда, как остальное оформление). */
  const pickPoint = (s: Series, i: number) => {
    const k = seriesLookKey(s)
    const next = togglePick(s.look, pointKeys(s), pointKey(s.x[i]))
    const put = (l: Look | undefined): Look => clean({ ...l, label_pick: next })
    if (format) format.onDoc({ ...format.doc, series: { ...format.doc.series, [k]: put(format.doc.series?.[k]) } })
    else setLooks({ ...looks, [k]: put(looks?.[k]) })
  }
  /** Что видит инженер: личный вид рядов, ручные границы Y, текущее окно по X, скрытые пункты легенды. */
  /** «Скачать как на экране»: поле графика рисует сам ECharts, легенду (она на странице — разметка) добавляем его же компонентом, чтобы она попала в файл. */
  const screenFile = async (kind: 'png' | 'svg', dpi: number): Promise<Blob> => {
    const ch = instance.current
    if (!ch) throw new Error('График ещё не нарисован')
    const shown = ch.getOption() as { dataZoom?: { type?: string }[]; grid?: { left?: number; right?: number; top?: number; bottom?: number }[] }
    const st = chart.style, pos = st?.legend ?? 'bottom'
    const items = legendModel(chart, excludeMode, mode).items
    let w = ch.getWidth(), h = ch.getHeight()
    let grid = shown.grid
    let legendOpt: Record<string, unknown> = { show: false }
    if (pos !== 'hide' && items.length) {
      const side = pos === 'left' || pos === 'right'
      const size = st?.legend_size ?? SIZE.legend
      // высота/ширина под легенду: число строк оцениваем по длине подписей (ECharts переносит пункты сам)
      const each = items.map(i => 36 + i.label.length * size * 0.5)
      const rows = side ? items.length : Math.max(1, Math.ceil(each.reduce((a, b) => a + b, 0) / Math.max(200, w - 20)))
      const room = side ? Math.round(Math.max(...each) + 20) : 14 + rows * (size + 7)
      if (side) w += room; else h += room
      grid = (shown.grid ?? []).map(g => ({ ...g,
        left: (g.left ?? 0) + (pos === 'left' ? room : 0), right: (g.right ?? 0) + (pos === 'right' ? room : 0),
        top: (g.top ?? 0) + (pos === 'top' ? room : 0), bottom: (g.bottom ?? 0) + (pos === 'bottom' ? room : 0) }))
      const label = new Map(items.map(i => [i.name, i.label]))
      legendOpt = { show: true, type: 'plain', data: items.map(i => i.name), orient: side ? 'vertical' : 'horizontal',
        [pos === 'left' ? 'left' : pos === 'right' ? 'right' : 'left']: pos === 'top' || pos === 'bottom' ? 'center' : 6,
        ...(pos === 'top' ? { top: 6 } : pos === 'bottom' ? { bottom: 6 } : { top: 'middle' }),
        selected: Object.fromEntries(items.map(i => [i.name, !hidden.has(i.name)])), selectedMode: false,
        formatter: (n: string) => echartsRich(label.get(n) ?? n, size).text, itemWidth: 22, itemHeight: 10,
        textStyle: { fontSize: size, color: st?.text_color ?? '#1f2933', rich: echartsRich('', size).rich, ...((st?.legend_font ?? st?.font) ? { fontFamily: fontCss(st?.legend_font ?? st?.font) } : {}) } }
    }
    const host = document.createElement('div')
    const ratio = kind === 'png' ? Math.max(1, dpi / 96) : 1
    const copy = echarts.init(host, undefined, { renderer: kind === 'png' ? 'canvas' : 'svg', ssr: kind === 'svg', width: w, height: h, devicePixelRatio: ratio })
    try {
      const option = { ...shown, animation: false, toolbox: undefined, grid, legend: legendOpt, dataZoom: (shown.dataZoom ?? []).filter(z => z.type !== 'slider'),
        backgroundColor: st?.background ?? '#ffffff' }
      copy.setOption(option as echarts.EChartsCoreOption, { notMerge: true })
      if (kind === 'svg') return new Blob([copy.renderToSVGString()], { type: 'image/svg+xml' })
      const url = copy.getDataURL({ type: 'png', pixelRatio: ratio, backgroundColor: st?.background ?? '#ffffff' })
      return (await fetch(url)).blob()
    } finally { copy.dispose() }
  }

  const screenView = (): ChartExportView => {
    const st = state.current, view: ChartExportView = {}
    if (looks && Object.keys(looks).length) view.looks = looks
    const picked = Object.fromEntries(Y_NAMES.filter(n => ranges[n]).map(n => [n, ranges[n]!])) as ChartExportView['ranges']
    if (picked && Object.keys(picked).length) view.ranges = picked
    const z = (instance.current?.getOption() as { dataZoom?: { start?: number; end?: number }[] } | undefined)?.dataZoom?.[0]
    const edges = st.edges()
    if (edges && z && ((z.start ?? 0) > 0 || (z.end ?? 100) < 100)) view.x = edges
    if (hidden.size) view.hidden = [...hidden]
    if (facetOff.size) view.facets = [...facetOff]
    return view
  }
  const [steps, setStepsState] = useState<Steps>(() => savedSteps.get()[rangeKey] ?? NO_STEPS)      // основной интервал делений: хранится вместе с границами
  type Editor = { axis: AxisName; lo: string; hi: string; lo0: string; hi0: string; step: string; unit: StepUnit; at: [number, number]; error: string }
  const [editor, setEditor] = useState<Editor | null>(null)
  state.current.ranges = ranges
  state.current.steps = steps
  state.current.setSteps = (n: Steps) => {
    setStepsState(n)
    const all = { ...savedSteps.get() }
    if (Object.keys(n).length) { delete all[rangeKey]; all[rangeKey] = n } else delete all[rangeKey]
    const keys = Object.keys(all)
    for (const k of keys.slice(0, Math.max(0, keys.length - 200))) delete all[k]
    savedSteps.set(all)
  }
  state.current.setRanges = (r: Manual) => {
    setRangesState(r)
    const all = { ...savedRanges.get() }
    if (Y_NAMES.some(n => r[n])) { delete all[rangeKey]; all[rangeKey] = r } else delete all[rangeKey]
    const keys = Object.keys(all)
    for (const k of keys.slice(0, Math.max(0, keys.length - 200))) delete all[k]
    savedRanges.set(all)
  }
  const firstKey = useRef(rangeKey)
  useEffect(() => {
    if (firstKey.current === rangeKey) return
    firstKey.current = rangeKey
    setRangesState({ ...NO_RANGES, ...savedRanges.get()[rangeKey] })
    setStepsState(savedSteps.get()[rangeKey] ?? NO_STEPS)
  }, [rangeKey])
  // «Те же границы на всех графиках раздела»: приём границ с графика, у которого такая же ось Y
  useEffect(() => sharedRange.subscribe(() => {
    const v = sharedRange.get(), cur = state.current.ranges.y
    if (v && v.key === yKey && !(cur && cur[0] === v.range[0] && cur[1] === v.range[1])) state.current.setRanges({ ...state.current.ranges, y: v.range })
  }), [yKey])
  const resetZoom = () => {
    setEditor(null)
    state.current.setRanges(NO_RANGES)
    instance.current?.dispatchAction({ type: 'dataZoom', start: 0, end: 100 })
  }
  const manual = Y_NAMES.some(n => ranges[n])
  const commitEditor = (autoAxis: boolean) => {
    if (!editor) return
    const a = editor.axis, ax = a === 'x' ? chart.x : yAxisAt(chart, Y_NAMES.indexOf(a))
    const { [a]: _drop, ...restSteps } = state.current.steps
    if (autoAxis) {
      if (a === 'x') instance.current?.dispatchAction({ type: 'dataZoom', start: 0, end: 100 })
      else state.current.setRanges({ ...state.current.ranges, [a]: null })
      state.current.setSteps(restSteps)
      setEditor(null)
      return
    }
    const time = ax.scale === 'time'
    const step = ax.scale === 'category' ? null : parseStep(editor.step, time ? editor.unit : 'num')
    if (step === 'bad') { setEditor({ ...editor, error: time ? 'Шаг — целое число больше нуля' : 'Шаг — число больше нуля' }); return }
    const rangeSame = editor.lo === editor.lo0 && editor.hi === editor.hi0      // границы не трогали: не фиксируем их заодно с шагом
    if (!rangeSame) {
      let lo = parseBound(editor.lo, time), hi = parseBound(editor.hi, time)
      if (lo === null || hi === null) { setEditor({ ...editor, error: time ? 'Дата вида 2024-05-17 или 17.05.2024' : 'Введите числа' }); return }
      if (lo > hi) [lo, hi] = [hi, lo]
      if (!(hi > lo)) { setEditor({ ...editor, error: 'Минимум должен быть меньше максимума' }); return }
      if (ax.scale === 'log' && lo <= 0) { setEditor({ ...editor, error: 'На логарифмической шкале значения больше нуля' }); return }
      if (a === 'x') instance.current?.dispatchAction({ type: 'dataZoom', dataZoomIndex: 0, startValue: lo, endValue: hi })
      else state.current.setRanges({ ...state.current.ranges, [a]: [lo, hi] })
    }
    state.current.setSteps(step ? { ...restSteps, [a]: step } : restSteps)
    setEditor(null)
  }
  state.current.excludeMode = excludeMode
  state.current.mode = mode
  state.current.onExclude = onExclude
  state.current.pickPoint = pickPoint
  state.current.onConfirm = onConfirm
  state.current.onNote = onNote
  state.current.onPointSelect = onPointSelect
  state.current.onTimePick = onTimePick
  state.current.onOpenWell = onOpenWell
  state.current.mapLink = mapLink
  state.current.base = given
  state.current.fetchWindow = fetchWindow
  state.current.hiddenEvents = new Set(offEvents)

  useEffect(() => {
    const el = box.current!
    const ch = echarts.init(el, undefined, { renderer: 'canvas', devicePixelRatio: pixelRatio() })
    instance.current = ch
    ;(el as unknown as { __echart?: echarts.ECharts }).__echart = ch     // для отладки и проверок в браузере
    const st = state.current
    const canvas = overlay.current!, card = tip.current!, host = stage.current!

    const gridRect = () => {
      const grid = (ch as unknown as { getModel(): { getComponent(t: string): { coordinateSystem?: { getRect(): { x: number; y: number; width: number; height: number } } } | undefined } })
        .getModel().getComponent('grid')?.coordinateSystem
      return grid?.getRect() ?? null
    }
    const view: View = {
      // перевод в пиксели — линейная формула, снятая с осей раз за кадр (calibrate): convertToPixel
      // на каждую из тысяч точек-кандидатов слишком медленный для миллиона точек
      toPixel: (x, y, a) => [st.map.x(x), st.map.y[a](y)],
      fromPixel: (px, py) => ch.convertFromPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [px, py]) as [number, number],
      visible: t => st.selected[key(t.series)] !== false,
    }

    /** Пиксель = a + b · значение (у логарифмической оси — от log10 значения), по двум краям сетки. */
    const calibrate = (rect: { x: number; y: number; width: number; height: number }) => {
      const chart = st.chart
      const line = (p0: number, p1: number, v0: number, v1: number, log: boolean) => {
        const f = log ? Math.log10 : (v: number) => v
        const b = (p1 - p0) / (f(v1) - f(v0)), a = p0 - b * f(v0)
        return (v: number) => a + b * f(v)
      }
      const corner = (a: number, px: number, py: number) =>
        ch.convertFromPixel({ xAxisIndex: 0, yAxisIndex: a }, [px, py]) as [number, number]
      const left = rect.x, right = rect.x + rect.width, top = rect.y, bottom = rect.y + rect.height
      const [x0, y0] = corner(0, left, bottom), [x1, y1] = corner(0, right, top)
      st.map.x = line(left, right, x0, x1, chart.x.scale === 'log')
      st.map.y[0] = line(bottom, top, y0, y1, chart.y.scale === 'log')
      for (let i = 1; i < Y_NAMES.length; i++) {
        if (i < yCount(chart)) {
          const [, u0] = corner(i, left, bottom), [, u1] = corner(i, right, top)
          st.map.y[i] = line(bottom, top, u0, u1, yAxisAt(chart, i).scale === 'log')
        } else st.map.y[i] = st.map.y[0]
      }
    }

    const fmtX = () => formatter(st.chart.x, st.spans.x)
    const fmtY = (a: number) => formatter(yAxisAt(st.chart, a), st.spans[Y_NAMES[a]])
    const unit = (a: number) => yAxisAt(st.chart, a).unit

    /** Закреплённые подсказки: номер, карточка, разница с первой, крестик. */
    const renderPins = () => {
      const first = st.pins[0]
      st.pins.forEach((p, i) => {
        let delta = ''
        if (i > 0 && first) {
          const dx = p.x - first.x
          const xs = st.chart.x.scale === 'time'
            ? `${dx >= 0 ? '+' : '−'}${formatNumber(Math.abs(dx) / 86400e3, 0)} сут`
            : `${dx >= 0 ? '+' : '−'}${fmtX()(Math.abs(dx))}`
          const ys = p.axis === first.axis
            ? `${p.y - first.y >= 0 ? '+' : '−'}${fmtY(p.axis)(Math.abs(p.y - first.y))}${unit(p.axis) ? ' ' + unit(p.axis) : ''}` : ''
          delta = `<div class="tip-delta"><span>к №1</span><b>${escapeHtml(xs)}</b>${ys ? `<b>${escapeHtml(ys)}</b>` : ''}</div>`
        }
        p.el.innerHTML = `<span class="pin-badge">${i + 1}</span>`
          + `<button type="button" class="pin-close" data-unpin="${i}" title="Открепить" aria-label="Открепить подсказку">×</button>`
          + p.html.replace(/<\/div>$/, delta + '</div>')
      })
    }
    st.renderPins = renderPins
    const addPin = (x: number, y: number, axis: number) => {
      if (card.hidden || !card.innerHTML) return
      const copy = document.createElement('div')
      copy.innerHTML = card.innerHTML
      copy.querySelectorAll('.tip-foot').forEach(n => n.remove())
      // кроссплот давлений: из подсказки точки («Скв. 74 · … · 01.02.2021 · …») — к динамике этой скважины
      const pt = st.current?.point
      const where = /^Скв\. (\S+) .*?(\d{2}\.\d{2}\.\d{4})/.exec(pt?.track.series.labels?.[pt.track.src[pt.k]] ?? '')
      if (st.onOpenWell && st.chart.id === 'pressure-cross' && where) {
        (copy.lastElementChild ?? copy).insertAdjacentHTML('beforeend',
          `<button type="button" class="tip-go" data-open-well="${escapeHtml(where[1])}|${where[2]}">Динамика скважины</button>`)
      }
      // скважина из подсказки есть в проекте — ссылка на Карты ГСП (открывается в новой вкладке)
      const mapWell = /^Скв\. (\S+)/.exec(pt?.track.series.labels?.[pt.track.src[pt.k]] ?? '')?.[1]
      const mapHref = st.mapLink && mapWell ? st.mapLink(mapWell) : null
      if (mapHref) {
        (copy.lastElementChild ?? copy).insertAdjacentHTML('beforeend',
          `<a class="tip-go" href="${escapeHtml(mapHref)}" target="_blank" rel="noopener">Показать на карте</a>`)
      }
      const el = document.createElement('div')
      el.className = 'atlas-tip pinned'
      host.appendChild(el)
      const share = pinsShared()
      const token = share ? pinShared(st.id, st.sync!, x, MAX_PINS) : nextSyncId()
      st.pins.push({ x, y, axis, html: copy.innerHTML, el, off: null, token, shared: share, own: true })
      while (st.pins.length > MAX_PINS) { const old = st.pins.shift()!; old.el.remove(); if (old.shared) unpinShared(old.token) }
      renderPins()
    }
    const onUnpin = (e: MouseEvent) => {
      const b = (e.target as HTMLElement).closest('[data-unpin]')
      if (!b) return
      const i = Number(b.getAttribute('data-unpin'))
      const gone = st.pins.splice(i, 1)[0]
      gone?.el.remove()
      if (gone?.shared) unpinShared(gone.token)
      renderPins(); schedule()
    }
    host.addEventListener('click', onUnpin)
    const onOpen = (e: MouseEvent) => {
      const b = (e.target as HTMLElement).closest('[data-open-well]')
      if (!b) return
      const [well, date] = (b.getAttribute('data-open-well') ?? '').split('|')
      st.onOpenWell?.(well, date)
    }
    host.addEventListener('click', onOpen)
    // перетаскивание карточки за номер или заголовок: точка остаётся на месте, к ней ведёт линия-выноска
    let drag: { pin: Pin; dx: number; dy: number; id: number } | null = null
    const onGrab = (e: PointerEvent) => {
      const t = e.target as HTMLElement
      if (e.button !== 0 || t.closest('.pin-close') || !t.closest('.pin-badge, .tip-head')) return
      const pin = st.pins.find(p => p.el.contains(t))
      if (!pin) return
      const b = pin.el.getBoundingClientRect()
      drag = { pin, dx: e.clientX - b.left, dy: e.clientY - b.top, id: e.pointerId }
      host.setPointerCapture(e.pointerId)
      pin.el.classList.add('dragging')
      e.preventDefault(); e.stopPropagation()
    }
    const onDrag = (e: PointerEvent) => {
      if (!drag || e.pointerId !== drag.id) return
      const { pin } = drag
      const r = host.getBoundingClientRect()
      const [px, py] = view.toPixel(pin.x, pin.y, pin.axis)
      const bw = pin.el.offsetWidth, bh = pin.el.offsetHeight
      const left = Math.max(4, Math.min(el.clientWidth - bw - 4, e.clientX - r.left - drag.dx))
      const top = Math.max(4, Math.min(el.clientHeight - bh - 4, e.clientY - r.top - drag.dy))
      pin.off = [left - px, top - py]
      schedule()
    }
    const onDrop = (e: PointerEvent) => {
      if (!drag || e.pointerId !== drag.id) return
      drag.pin.el.classList.remove('dragging')
      if (host.hasPointerCapture(e.pointerId)) host.releasePointerCapture(e.pointerId)
      drag = null
    }
    host.addEventListener('pointerdown', onGrab)
    host.addEventListener('pointermove', onDrag)
    host.addEventListener('pointerup', onDrop)
    host.addEventListener('pointercancel', onDrop)

    /** События у курсора по X: строки для подсказки. */
    const nearEvents = (px: number) => {
      const out: string[] = []
      let more = 0
      for (const e of st.events) {
        if (st.hiddenEvents.has(e.kind)) continue
        const from = st.map.x(e.x), to = e.x2 !== undefined ? st.map.x(e.x2) : from      // у ремонта «с даты по дату» подсказка по всей полосе
        if (px < Math.min(from, to) - EVENT_RADIUS || px > Math.max(from, to) + EVENT_RADIUS) continue
        if (out.length < 4) out.push(`<span class="tip-event" style="--c:${eventColor(e.kind, st.tokens!)}">${escapeHtml(e.label)}</span>`)
        else more++
      }
      if (more) out.push(`<span class="tip-sub">и ещё событий: ${more}</span>`)
      return out
    }

    /** Подсказка по кривым в положении h; py — вертикаль, к которой ближе всего выбираются строки. */
    const valuesTip = (h: Hover, py: number, events: string[], foot: string) => {
      const chart = st.chart, colors = colorOf(chart)
      const xTitle = richHtml(axisTitle(chart.x.label, chart.x.unit))
        const curves = h.values
        const focus = h.focus
        const others = curves.filter(v => v !== focus)
          .sort((a, b) => Math.abs(a.py - py) - Math.abs(b.py - py)).slice(0, focus ? MAX_ROWS - 1 : MAX_ROWS)
          .sort((a, b) => a.py - b.py)
        const row = (v: typeof curves[number], strong = false): TipRow => ({
          name: v.track.series.name, color: colors(v.track.series), dash: dashOf(v.track.series) !== 'solid', strong,
          value: `<b>${escapeHtml(fmtY(v.track.axis)(v.y))}</b>${unit(v.track.axis) ? ' <small>' + escapeHtml(unit(v.track.axis)) + '</small>' : ''}`,
        })
        const extra: string[] = []
        if (focus) {
          const s = focus.track.series, j = focus.track.src[focus.k]
          const near = focus.track.xs[focus.k]
          const exact = st.mode === 'facts' || near === focus.x
          if (!exact) extra.push('<span class="tip-sub">≈ между замерами (интерполяция)</span>')
          if (s.labels?.[j] || s.ids) {
            if (!exact) extra.push(`<span class="tip-sub">Ближайший замер · ${escapeHtml(fmtX()(near))}</span>`)
            if (s.labels?.[j]) extra.push(...s.labels[j].split(' · ').map(escapeHtml))
          }
          if (s.values?.[j] != null) extra.push(escapeHtml(`${s.values_label || 'Значение'}: ${formatNumberUpTo(Number(s.values[j]), 3)}`))
          extra.push(...tipsOf(chart, s).map(escapeHtml))
        }
        extra.push(...events)
        const hidden = curves.length - others.length - (focus ? 1 : 0)
        const rows = [...(focus ? [row(focus, true)] : []), ...others.map(v => row(v))]
        return tipHtml(`<span>${xTitle}</span><b>${escapeHtml(fmtX()(h.focus?.x ?? h.x))}</b>`, rows,
          extra, hidden > 0 ? `ещё ${hidden} — ближе к курсору, чтобы увидеть` : foot)
    }

    const draw = () => {
      st.frame = 0
      const tk = st.tokens!, chart = st.chart
      const m = st.mouse, rect = gridRect()
      const dpr = pixelRatio()
      const w = el.clientWidth, hh = el.clientHeight
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(hh * dpr)) {
        canvas.width = Math.round(w * dpr); canvas.height = Math.round(hh * dpr)
        canvas.style.width = w + 'px'; canvas.style.height = hh + 'px'
      }
      const g = canvas.getContext('2d')!
      g.setTransform(dpr, 0, 0, dpr, 0, 0)
      g.clearRect(0, 0, w, hh)
      if (!rect || !tk) { card.hidden = true; return }
      const ready = st.tracks.length > 0 || st.events.length > 0
      if (ready) calibrate(rect)
      const inside = (px: number, py: number) => px >= rect.x && px <= rect.x + rect.width && py >= rect.y && py <= rect.y + rect.height
      const colors = colorOf(chart)

      // события: пунктир смены режима через весь график, у остальных — флажок сверху и тонкая линия
      if (st.events.length) {
        let last = -Infinity, lastKind = ''
        // много событий — линии через весь график не нужны, остаются флажки сверху
        const crowded = st.events.filter(e => e.kind !== 'regime' && !st.hiddenEvents.has(e.kind)).length > 14
        for (const e of st.events) {
          if (st.hiddenEvents.has(e.kind)) continue
          const px = Math.round(st.map.x(e.x)) + 0.5
          if (e.x2 !== undefined && Number.isFinite(e.x2)) {      // ремонт «с даты по дату»: полоса от начала до конца
            const px2 = Math.round(st.map.x(e.x2)) + 0.5
            const a = Math.max(rect.x, Math.min(px, px2)), b = Math.min(rect.x + rect.width, Math.max(px, px2))
            if (b > a) { g.save(); g.fillStyle = alpha(eventColor(e.kind, tk), 0.14); g.fillRect(a, rect.y, b - a, rect.height); g.restore() }
          }
          if (px < rect.x || px > rect.x + rect.width) continue
          if (Math.abs(px - last) < 2 && lastKind === e.kind) continue
          last = px; lastKind = e.kind
          const c = eventColor(e.kind, tk)
          g.save()
          g.strokeStyle = alpha(c, e.kind === 'regime' ? 0.55 : 0.3); g.lineWidth = 1
          g.setLineDash(e.kind === 'regime' ? [5, 4] : [2, 3])
          if (e.kind === 'regime' || !crowded) { g.beginPath(); g.moveTo(px, rect.y); g.lineTo(px, rect.y + rect.height); g.stroke() }
          g.setLineDash([])
          g.fillStyle = c
          g.beginPath(); g.moveTo(px - 4, rect.y - 7); g.lineTo(px + 4, rect.y - 7); g.lineTo(px, rect.y - 1); g.closePath(); g.fill()
          g.restore()
        }
      }

      // закреплённые подсказки: отметка с номером и карточка рядом, следуют за масштабом
      st.pins.forEach((p, i) => {
        if (!Number.isFinite(p.y)) { p.el.hidden = true; return }
        const [px, py] = view.toPixel(p.x, p.y, p.axis)
        if (!inside(px, py)) { p.el.hidden = true; return }
        p.el.hidden = false
        const bw = p.el.offsetWidth, bh = p.el.offsetHeight
        let left: number, top: number
        if (p.off) {
          left = px + p.off[0]; top = py + p.off[1]
        } else {
          left = px + 14; top = py - 14 - bh
          if (left + bw > w - 4) left = px - 14 - bw
          if (top < 4) top = py + 14
        }
        left = Math.round(Math.max(4, Math.min(w - bw - 4, left)))
        top = Math.round(Math.max(4, Math.min(hh - bh - 4, top)))
        p.el.style.transform = `translate(${left}px, ${top}px)`
        // перенесённая карточка: тонкая линия от отметки до ближайшего края карточки
        if (p.off) {
          const [ex, ey] = nearestOnBox(px, py, left, top, bw, bh)
          if (Math.hypot(ex - px, ey - py) > 10) {
            g.save(); g.strokeStyle = alpha(tk.ink, 0.55); g.lineWidth = 1
            g.beginPath(); g.moveTo(px, py); g.lineTo(ex, ey); g.stroke(); g.restore()
          }
        }
        g.fillStyle = tk.ink; g.strokeStyle = tk.surface; g.lineWidth = 2
        g.beginPath(); g.arc(px, py, 8, 0, Math.PI * 2); g.fill(); g.stroke()
        g.fillStyle = tk.surface; g.font = `700 10px ${FONT}`; g.textAlign = 'center'; g.textBaseline = 'middle'
        g.fillText(String(i + 1), px, py + 0.5)
      })

      const own = !!(m && !st.down && ready && inside(m[0], m[1]))
      if (!own) {
        card.hidden = true
        el.style.cursor = ''
        if (st.focused >= 0) { ch.dispatchAction({ type: 'downplay' }); st.focused = -1 }
        st.current = null
        publish(st.id, null, null)
        // общее перекрестие: курсор на другом графике с той же осью X
        const s = synced()
        if (s && crosshairSync.get() && s.source !== st.id && s.key === st.sync && st.tracks.length) {
          const px = st.map.x(s.x)
          if (px >= rect.x && px <= rect.x + rect.width) {
            g.save()
            g.strokeStyle = alpha(tk.accent, 0.7); g.lineWidth = 1; g.setLineDash([4, 3])
            g.beginPath(); g.moveTo(Math.round(px) + 0.5, rect.y); g.lineTo(Math.round(px) + 0.5, rect.y + rect.height); g.stroke()
            g.restore()
            const h = hover(st.tracks, view, px, rect.y + rect.height / 2, chart.x.scale, a => yAxisAt(chart, a).scale, st.mode)
            for (const v of h.values) {
              if (!v.track.curve || !inside(v.px, v.py)) continue
              g.fillStyle = colors(v.track.series); g.strokeStyle = tk.surface; g.lineWidth = 2
              g.beginPath(); g.arc(v.px, v.py, 3.5, 0, Math.PI * 2); g.fill(); g.stroke()
            }
            pill(g, fmtX()(s.x), px, rect.y + rect.height + 4, 'top', tk)
          }
        }
        return
      }
      const h = hover(st.tracks, view, m![0], m![1], chart.x.scale, a => yAxisAt(chart, a).scale, st.mode, st.excludeMode)
      st.current = h
      publish(st.id, st.sync, h.point?.x ?? (st.mode === 'facts' && h.focus ? h.focus.x : h.x))

      // перекрестие: вертикаль у кривых, полное — где раздел его включает
      const cx = h.point ? h.point.px : st.mode === 'facts' && h.focus ? h.focus.px : m![0]
      const vertical = chart.crosshair || h.values.some(v => v.track.curve)
      g.lineWidth = 1
      g.strokeStyle = alpha(tk.ink, 0.28)
      if (vertical) { g.beginPath(); g.moveTo(Math.round(cx) + 0.5, rect.y); g.lineTo(Math.round(cx) + 0.5, rect.y + rect.height); g.stroke() }
      if (chart.crosshair) {
        const cy = h.point ? h.point.py : m![1]
        g.beginPath(); g.moveTo(rect.x, Math.round(cy) + 0.5); g.lineTo(rect.x + rect.width, Math.round(cy) + 0.5); g.stroke()
        const [, yv] = view.fromPixel(cx, cy)
        pill(g, fmtY(0)(yv), rect.x - 4, cy, 'right', tk)
        pill(g, fmtX()(view.fromPixel(cx, cy)[0]), cx, rect.y + rect.height + 4, 'top', tk)
      }
      // отметки на кривых в позиции курсора
      for (const v of h.values) {
        const c = colors(v.track.series), focus = v === h.focus && !h.point
        if (focus) { g.fillStyle = alpha(c, 0.18); g.beginPath(); g.arc(v.px, v.py, 10, 0, Math.PI * 2); g.fill() }
        g.fillStyle = c; g.strokeStyle = tk.surface; g.lineWidth = 2
        g.beginPath(); g.arc(v.px, v.py, focus ? 5 : 3.5, 0, Math.PI * 2); g.fill(); g.stroke()
      }
      if (h.point) {
        const c = colors(h.point.track.series)
        g.fillStyle = alpha(c, 0.2); g.beginPath(); g.arc(h.point.px, h.point.py, 12, 0, Math.PI * 2); g.fill()
        g.strokeStyle = c; g.lineWidth = 2; g.beginPath(); g.arc(h.point.px, h.point.py, 7, 0, Math.PI * 2); g.stroke()
      }

      // какая серия выделена
      const focusTrack = h.point?.track ?? h.focus?.track ?? null
      const fi = focusTrack ? focusTrack.index : -1
      if (st.blur && fi !== st.focused) {
        if (st.focused >= 0) ch.dispatchAction({ type: 'downplay' })
        if (fi >= 0) ch.dispatchAction({ type: 'highlight', seriesIndex: fi })
        st.focused = fi
      }
      const selectable = !!(h.point && st.excludeMode && canExclude(h.point.track))
      el.style.cursor = selectable ? 'pointer' : ''

      // подсказка
      const xTitle = richHtml(axisTitle(chart.x.label, chart.x.unit))
      const events = nearEvents(cx)
      const foot = selectable ? 'Щелчок исключит точку' : st.excludeMode ? '' : 'Щелчок закрепит подсказку'
      let html = ''
      if (h.point) {
        const p = h.point, s = p.track.series, j = p.track.src[p.k]
        const label = s.labels?.[j] ?? ''
        const yTitle = axisTitle(yAxisAt(chart, p.track.axis).label, '')
        html = tipHtml(`<span>${xTitle}</span><b>${escapeHtml(fmtX()(p.x))}</b>`,
          [{ name: s.name, color: colors(s), dash: false, symbol: s.symbol, value: '', strong: true },
            { name: plainRich(yTitle), color: 'transparent', dash: false, value: `<b>${escapeHtml(fmtY(p.track.axis)(p.y))}</b> ${escapeHtml(unit(p.track.axis))}` }],
          [...(label ? label.split(' · ').map(escapeHtml) : []), ...(tipsOf(chart, s)).map(escapeHtml), ...events], foot)
      } else if (h.values.length) {
        html = valuesTip(h, m![1], events, foot)
      } else if (events.length) {
        html = tipHtml(`<span>${xTitle}</span><b>${escapeHtml(fmtX()(h.x))}</b>`, [], events)
      }
      if (!html || !tooltipsOn.get()) { card.hidden = true; return }
      card.innerHTML = html
      card.hidden = false
      const bw = card.offsetWidth, bh = card.offsetHeight
      const ax = h.point?.px ?? h.focus?.px ?? m![0], ay = h.point?.py ?? h.focus?.py ?? m![1]
      const tipRect = gridRect()
      const [left, top] = placeTip(st.tracks, view, [ax, ay], [bw, bh],
        tipRect ? { x: tipRect.x, y: tipRect.y, w: tipRect.width, h: tipRect.height } : { x: 0, y: 0, w, h: hh })
      card.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`
    }
    /** Карточка, закреплённая на другом графике с той же осью X: значения наших кривых в этой точке. */
    const addRemote = (x: number, token: number) => {
      const rect = gridRect()
      if (!rect || !st.tracks.length) return
      calibrate(rect)
      const py = rect.y + rect.height / 2
      const h = hover(st.tracks, view, st.map.x(x), py, st.chart.x.scale, a => yAxisAt(st.chart, a).scale, st.mode)
      const v = h.focus ?? h.values[0]
      if (!v) return
      const el = document.createElement('div')
      el.className = 'atlas-tip pinned'
      host.appendChild(el)
      st.pins.push({ x, y: v.y, axis: v.track.axis, html: valuesTip(h, py, [], ''), el, off: null, token, shared: true, own: false })
    }
    /** Делятся ли закрепления с другими графиками: свой переключатель, не зависит от общего перекрестия. */
    const pinsShared = () => !!st.sync && pinSync.get()[pinSyncKind(st.chart)]
    /** Сверка с общим списком: чужие закрепления появляются, снятые — исчезают. */
    st.reconcile = () => {
      if (!st.sync) return
      const list = pinsShared() ? sharedPins(st.sync) : []
      const live = new Set(list.map(e => e.token))
      let changed = false
      st.pins = st.pins.filter(p => {
        if (!p.shared || p.own || live.has(p.token)) return true
        p.el.remove(); changed = true; return false
      })
      for (const e of list) {
        if (e.source === st.id || st.pins.some(p => p.token === e.token)) continue
        const n = st.pins.length
        addRemote(e.x, e.token)
        if (st.pins.length > n) changed = true
      }
      if (changed) {
        const order = new Map(list.map((e, i) => [e.token, i]))
        st.pins.sort((a, b) => (order.get(a.token) ?? 0) - (order.get(b.token) ?? 0))
        renderPins()
      }
    }
    st.draw = draw
    const schedule = () => { if (!st.frame) st.frame = requestAnimationFrame(draw) }
    const unsync = subscribe(() => { st.reconcile(); if (!st.mouse) schedule() })
    const unpinPref = pinSync.subscribe(() => { st.reconcile(); schedule() })

    const zr = ch.getZr()
    zr.on('mousemove', (e: { offsetX: number; offsetY: number }) => { st.mouse = [e.offsetX, e.offsetY]; schedule() })
    zr.on('globalout', () => { st.mouse = null; schedule() })
    zr.on('mousedown', (e: { offsetX: number; offsetY: number }) => { st.down = [e.offsetX, e.offsetY] })
    zr.on('mouseup', (e: { offsetX: number; offsetY: number }) => {
      const d = st.down
      st.down = null
      const moved = !d || Math.hypot(e.offsetX - d[0], e.offsetY - d[1]) > 4
      if (!moved && st.onTimePick && st.chart.x.scale === 'time'
          && ch.containPixel({ gridIndex: 0 }, [e.offsetX, e.offsetY])) {
        const [time] = view.fromPixel(e.offsetX, e.offsetY)
        if (Number.isFinite(time)) st.onTimePick(time)
        return
      }
      const h = st.current, p = h?.point
      const action = clickAction({ moved, hover: !!h, labelPicker: labelPicker.get(), excludeMode: st.excludeMode,
        point: p ? { excludable: canExclude(p.track), suspect: !!p.track.series.suspect, valueLabels: !!p.track.series.look?.valueLabels } : null })
      if (action === 'label' && p) {
        st.pickPoint(p.track.series, p.track.src[p.k])
      } else if ((action === 'exclude' || action === 'suspect') && p) {
        const id = p.track.series.ids![p.track.src[p.k]]
        if (id && action === 'suspect') suspectClick(st, p.track.series.dataset!, id)
        else if (id) st.onExclude(p.track.series.dataset!, id)
      } else if (action === 'not-excludable') {
        st.onNote?.('Эта точка расчётная (например, среднее по скважинам): исключать можно только замеры отдельных скважин и сами замеры в таблице «Ручной фильтр точек».')
      } else if (action === 'pin' && p && st.onPointSelect && p.track.series.ids?.[p.track.src[p.k]]) {
        st.onPointSelect(p.track.series.ids[p.track.src[p.k]])
      } else if (action === 'pin' && h) {
        // щелчок закрепляет подсказку там, где она сейчас: у точки, у выделенной кривой или у курсора
        if (p) addPin(p.x, p.y, p.track.axis)
        else if (h.focus) addPin(h.focus.x, h.focus.y, h.focus.track.axis)
        else if (h.values.length) addPin(h.x, view.fromPixel(e.offsetX, e.offsetY)[1], 0)
      }
      schedule()
    })
    // ---- ручная правка осей: двойной щелчок — окно с границами, колесо над осью — масштаб только её, перетаскивание — сдвиг ----
    const zone = (px: number, py: number): AxisName | null => {
      const r = gridRect()
      return r ? axisAt(px, py, r, el.clientWidth, yCount(st.chart), st.chart.x.scale !== 'category') : null
    }
    const axisOf = (a: AxisName) => (a === 'x' ? st.chart.x : yAxisAt(st.chart, Y_NAMES.indexOf(a)))
    const rangeOf = (a: AxisName): Range | null => {
      if (a === 'x') return st.edges()
      return st.ranges[a] ?? axisExtent(Y_NAMES.indexOf(a))
    }
    const apply = (a: AxisName, next: Range) => {
      if (a === 'x') ch.dispatchAction({ type: 'dataZoom', dataZoomIndex: 0, startValue: next[0], endValue: next[1] })
      else st.setRanges({ ...st.ranges, [a]: next })
    }
    /** Ряд под указателем: отметка точки или кривая не дальше 10 px. */
    const seriesUnder = (): number | null => {
      const h = st.current
      const t = h?.point?.track ?? (h?.focus && h.focus.distance < 10 ? h.focus.track : null)
      return t ? t.index : null
    }
    zr.on('dblclick', (e: { offsetX: number; offsetY: number }) => {
      if (zone(e.offsetX, e.offsetY)) return
      if (!st.chart.id.startsWith('builder')) {      // как в Excel: ряд — формат ряда, пустое поле — формат области построения; масштаб сбрасывает кнопка ↺
        const under = seriesUnder()
        st.openFormat(under !== null ? 'series:' + under : 'chart')
        return
      }
      st.setRanges(NO_RANGES)
      ch.dispatchAction({ type: 'dataZoom', start: 0, end: 100 })
    })
    st.openEditor = (a: AxisName) => {
      const r = rangeOf(a), ax = axisOf(a)
      if (!r) return
      const time = ax.scale === 'time', span = r[1] - r[0]
      const rect = gridRect()
      const at: [number, number] = a === 'x' ? [Math.max(4, (rect?.x ?? 0) + (rect?.width ?? 0) / 2 - 110), (rect?.y ?? 0) + (rect?.height ?? 0) - 120]
        : a === 'y' ? [(rect?.x ?? 0) + 8, (rect?.y ?? 0) + 8] : [Math.max(4, (rect?.x ?? 0) + (rect?.width ?? 0) - 228), (rect?.y ?? 0) + 8]
      const lo = formatBound(r[0], time, span), hi = formatBound(r[1], time, span), cur = st.steps[a]
      setEditor({ axis: a, lo, hi, lo0: lo, hi0: hi, step: stepText(cur), unit: time ? (cur?.unit && cur.unit !== 'num' ? cur.unit : 'month') : 'num', at, error: '' })
    }
    const onAxisDblclick = (e: MouseEvent) => {
      const box = host.getBoundingClientRect()
      const a = zone(e.clientX - box.left, e.clientY - box.top)
      if (a) { e.preventDefault(); st.openEditor(a) }
    }
    const onAxisWheel = (e: WheelEvent) => {
      const box = host.getBoundingClientRect()
      const px = e.clientX - box.left, py = e.clientY - box.top
      const a = zone(px, py)
      if (!a || !wheelZooms(e)) return
      e.preventDefault(); e.stopPropagation()
      const r = rangeOf(a), ax = axisOf(a)
      if (!r) return
      const [vx, vy] = ch.convertFromPixel({ xAxisIndex: 0, yAxisIndex: Math.max(0, Y_NAMES.indexOf(a as YName)) }, [px, py]) as [number, number]
      const next = zoomRange(r, a === 'x' ? vx : vy, wheelFactor(e.deltaY), ax.scale === 'log')
      if (next) apply(a, next)
    }
    type Pan = { axis: AxisName | null; starts: { axis: AxisName; start: Range }[]; from: number; fromY: number; id: number; moved: boolean }
    let pan: Pan | null = null
    const onAxisDown = (e: PointerEvent) => {
      if (e.button !== 0) return
      const box = host.getBoundingClientRect()
      const px = e.clientX - box.left, py = e.clientY - box.top
      const a = zone(px, py)
      if (a) {
        const r = rangeOf(a)
        if (r) pan = { axis: a, starts: [{ axis: a, start: r }], from: a === 'x' ? px : py, fromY: py, id: e.pointerId, moved: false }
        return
      }
      // поле графика: левая кнопка тянет окно сразу по X и по всем шкалам Y
      const g = gridRect()
      if (!g || px < g.x || px > g.x + g.width || py < g.y || py > g.y + g.height) return
      const names: AxisName[] = [...(st.chart.x.scale === 'category' ? [] : ['x' as AxisName]), ...Y_NAMES.slice(0, yCount(st.chart))]
      const starts = names.flatMap(n => { const r = rangeOf(n); return r ? [{ axis: n, start: r }] : [] })
      if (starts.length) pan = { axis: null, starts, from: px, fromY: py, id: e.pointerId, moved: false }
    }
    const onAxisMove = (e: PointerEvent) => {
      const box = host.getBoundingClientRect()
      const px = e.clientX - box.left, py = e.clientY - box.top
      if (!pan) {
        const a = e.buttons ? null : zone(px, py)
        host.style.cursor = a === 'x' ? 'ew-resize' : a ? 'ns-resize' : ''
        return
      }
      if (e.pointerId !== pan.id) return
      const r = gridRect()
      if (!r) return
      const dx = px - pan.from, dy = py - pan.fromY
      const d = pan.axis ? (pan.axis === 'x' ? dx : dy) : Math.hypot(dx, dy)
      if (!pan.moved && Math.abs(d) < 4) return
      if (!pan.moved) host.setPointerCapture(e.pointerId)
      pan.moved = true
      if (!pan.axis) host.style.cursor = 'grabbing'
      // подписи тянем за мышью: вправо — окно X уходит влево, вниз — окно Y уходит вверх по значениям
      const ranges = { ...st.ranges }
      let ys = false
      for (const { axis, start } of pan.starts) {
        const ax = axisOf(axis)
        const frac = (axis === 'x' ? -dx / r.width : dy / r.height) * (ax.inverse ? -1 : 1)
        const next = shiftRange(start, frac, ax.scale === 'log')
        if (!next) continue
        if (axis === 'x') apply('x', next)
        else { ranges[axis] = next; ys = true }
      }
      if (ys) st.setRanges(ranges)
    }
    const onAxisUp = (e: PointerEvent) => {
      if (!pan || e.pointerId !== pan.id) return
      if (pan.moved && host.hasPointerCapture(e.pointerId)) host.releasePointerCapture(e.pointerId)
      if (!pan.axis) host.style.cursor = ''
      pan = null
    }
    host.addEventListener('wheel', onAxisWheel, { passive: false, capture: true })
    const detachWheelHint = attachWheelHint(host)
    host.addEventListener('dblclick', onAxisDblclick)
    // правая кнопка: формат элемента под указателем — ось, ряд или график (вместо меню браузера)
    const onContext = (e: MouseEvent) => {
      if (st.chart.id.startsWith('builder')) return
      const box = host.getBoundingClientRect()
      const a = zone(e.clientX - box.left, e.clientY - box.top)
      e.preventDefault()
      const under = a ? null : seriesUnder()
      st.openFormat(a ? 'axis:' + a : under !== null ? 'series:' + under : 'chart')
    }
    host.addEventListener('contextmenu', onContext)
    host.addEventListener('pointerdown', onAxisDown)
    host.addEventListener('pointermove', onAxisMove)
    host.addEventListener('pointerup', onAxisUp)
    host.addEventListener('pointercancel', onAxisUp)
    // Y по точкам в видимом окне X (с запасом 5%)
    st.fitY = () => {
      const win = st.edges()
      const next: Manual = { ...NO_RANGES }
      for (const name of Y_NAMES) {
        const axis = Y_NAMES.indexOf(name), ax = axisOf(name), log = ax.scale === 'log'
        if (axis >= yCount(st.chart)) continue
        let lo = Infinity, hi = -Infinity
        for (const t of st.tracks) {
          if (t.axis !== axis || st.selected[key(t.series)] === false) continue
          for (let i = 0; i < t.ys.length; i++) {
            const v = t.ys[i]
            if (!(v === v) || (log && v <= 0) || (win && (t.xs[i] < win[0] || t.xs[i] > win[1]))) continue
            if (v < lo) lo = v
            if (v > hi) hi = v
          }
        }
        if (!(hi >= lo)) continue
        const f = (v: number) => (log ? Math.log10(v) : v), g = (v: number) => (log ? Math.pow(10, v) : v)
        const pad = (f(hi) - f(lo)) * 0.05 || Math.abs(f(hi)) * 0.05 || 1
        next[name] = [g(f(lo) - pad), g(f(hi) + pad)]
      }
      st.setRanges(next)
    }
    // Окно оси X → точки окна: при увеличении, а также в режимах «Замеры» и «Исключать точки» (там нужны все замеры)
    let timer = 0, seq = 0
    const edges = (): [number, number] | null => {
      const r = gridRect()
      if (!r) return null
      const a = ch.convertFromPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [r.x, r.y + r.height]) as [number, number]
      const b = ch.convertFromPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [r.x + r.width, r.y]) as [number, number]
      return Number.isFinite(a[0]) && Number.isFinite(b[0]) ? [Math.min(a[0], b[0]), Math.max(a[0], b[0])] : null
    }
    const axisExtent = (index: number): [number, number] | null => {
      try {
        const axis = (ch as unknown as { getModel(): { getComponent(n: string, i: number): { axis?: { scale: { getExtent(): number[] } } } | undefined } })
          .getModel().getComponent('yAxis', index)?.axis
        const e = axis?.scale.getExtent()
        return e && Number.isFinite(e[0]) && Number.isFinite(e[1]) ? [e[0], e[1]] : null
      } catch { return null }
    }
    const dataExtent = (c: Chart): [number, number] => {
      let lo = Infinity, hi = -Infinity
      for (const s of c.series) {
        if (s.kind !== 'line') continue
        for (const v of [s.x[0], s.x[s.x.length - 1]]) {
          const n = toNumber(v, c.x.scale)
          if (Number.isFinite(n)) { lo = Math.min(lo, n); hi = Math.max(hi, n) }
        }
      }
      return [lo, hi]
    }
    st.edges = edges
    st.ensure = () => {
      const base = st.base, load = st.fetchWindow
      if (!load || !base.series.some(s => s.total > s.x.length) || base.x.scale === 'category') return
      const view = edges()
      if (!view) return
      const [lo, hi] = dataExtent(base), span = hi - lo
      if (!(span > 0)) return
      const raw = st.mode === 'facts' || st.excludeMode
      const whole = view[0] <= lo + span * 0.01 && view[1] >= hi - span * 0.01
      const have = st.patch
      if (whole && !raw) {
        if (have) { st.patch = null; st.pin = null; ++seq; setPatch(null) }
        return
      }
      const width = view[1] - view[0]
      if (have && have.base === base && have.raw === raw && view[0] >= have.from && view[1] <= have.to
        && (whole || width >= (have.to - have.from) * 0.2)) return
      const from = whole ? lo : view[0] - width * 0.25, to = whole ? hi : view[1] + width * 0.25
      const id = ++seq
      load(from, to, raw).then(reply => {
        if (id !== seq || st.base !== base) return
        st.pin = { x: [lo, hi], ...Object.fromEntries(Y_NAMES.map((n, i) => [n, i < yCount(base) ? axisExtent(i) : null])) } as AxisPin
        const next: Patch = { base, from, to, raw, series: reply.series }
        st.patch = next
        setPatch(next)
      }).catch(() => { /* остаётся прореженный график; пометка «показана часть точек» это говорит */ })
    }
    // Общий масштаб по времени: своё окно — другим графикам, чужое — себе (повтор того же окна ничего не делает)
    const sameWindow = (a: [number, number], from: number, to: number) => Math.abs(a[0] - from) <= (to - from) * 1e-3 && Math.abs(a[1] - to) <= (to - from) * 1e-3
    let applying = false      // окно пришло от другого графика: не рассылать его обратно (иначе график с узким периодом данных схлопывает общее окно)
    const shareZoom = () => {
      if (applying || !zoomSync.get() || st.chart.x.scale !== 'time') return
      const z = (ch.getOption() as { dataZoom?: { start?: number; end?: number }[] }).dataZoom?.[0]
      const e = st.edges()
      if (!z || !e) return
      if ((z.start ?? 0) <= 0 && (z.end ?? 100) >= 100) publishZoom(st.id, null, null)
      else publishZoom(st.id, e[0], e[1])
    }
    st.applyZoom = () => {
      if (!zoomSync.get() || st.chart.x.scale !== 'time') return
      const z = sharedZoom()
      if (z?.source === st.id) return
      if (!z) {
        const o = (ch.getOption() as { dataZoom?: { start?: number; end?: number }[] }).dataZoom?.[0]
        if (o && ((o.start ?? 0) > 0 || (o.end ?? 100) < 100)) ch.dispatchAction({ type: 'dataZoom', start: 0, end: 100 })
        return
      }
      const e = st.edges()
      if (e && sameWindow(e, z.from, z.to)) return
      applying = true
      try { ch.dispatchAction({ type: 'dataZoom', dataZoomIndex: 0, startValue: z.from, endValue: z.to }) } finally { applying = false }
    }
    const unzoom = subscribeZoom(() => st.applyZoom())
    const unpref = zoomSync.subscribe(() => st.applyZoom())
    ch.on('datazoom', () => { schedule(); shareZoom(); window.clearTimeout(timer); timer = window.setTimeout(st.ensure, 250) })
    // столбцы и ящики (ось категорий): щелчок по точке-выбросу тоже исключает её
    ch.on('click', (p: { seriesIndex?: number; data?: unknown }) => {
      if (st.tracks.length) return
      const series = p.seriesIndex === undefined ? undefined : st.chart.series[p.seriesIndex]
      const id = Array.isArray(p.data) ? (p.data[2] as string | undefined) : undefined
      if (st.excludeMode && series?.dataset && id) st.onExclude(series.dataset, id)
    })
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || !st.pins.length) return
      st.pins.forEach(p => { p.el.remove(); if (p.shared) unpinShared(p.token) }); st.pins = []; schedule()
    }
    window.addEventListener('keydown', onKey)
    const observer = new ResizeObserver(() => { ch.resize(); schedule() })
    observer.observe(el)
    return () => {
      window.clearTimeout(timer); ++seq
      observer.disconnect(); unsync(); unpinPref(); unzoom(); unpref(); publish(st.id, null, null)
      st.pins.forEach(p => { p.el.remove(); if (p.own && p.shared) unpinShared(p.token) })
      window.removeEventListener('keydown', onKey); host.removeEventListener('click', onUnpin); host.removeEventListener('click', onOpen)
      host.removeEventListener('pointerdown', onGrab); host.removeEventListener('pointermove', onDrag)
      host.removeEventListener('pointerup', onDrop); host.removeEventListener('pointercancel', onDrop)
      detachWheelHint()
      host.removeEventListener('wheel', onAxisWheel, { capture: true }); host.removeEventListener('dblclick', onAxisDblclick); host.removeEventListener('contextmenu', onContext)
      host.removeEventListener('pointerdown', onAxisDown); host.removeEventListener('pointermove', onAxisMove)
      host.removeEventListener('pointerup', onAxisUp); host.removeEventListener('pointercancel', onAxisUp)
      if (st.frame) cancelAnimationFrame(st.frame)
      ch.dispose(); instance.current = null
    }
  }, [])

  useEffect(() => {
    const st = state.current, el = box.current!
    setDarkPalette(theme === 'dark')
    st.chart = chart
    st.sync = syncKey(chart)
    st.tokens = chartTokens(el)
    st.tracks = buildTracks(chart.series, chart.x, yCount(chart), s => hasMarkers(s, excludeMode, mode))
    st.events = (chart.events ?? []).map(e => ({ x: toNumber(e.x, chart.x.scale), label: e.label, kind: e.kind, ...(e.x_end != null ? { x2: toNumber(e.x_end, chart.x.scale) } : {}) }))
      .filter(e => Number.isFinite(e.x)).sort((a, b) => a.x - b.x)
    const span = (t: Track[], f: (t: Track) => Float64Array) => {
      let lo = Infinity, hi = -Infinity
      for (const tr of t) for (const v of f(tr)) if (Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v }
      return hi - lo
    }
    st.spans = { x: span(st.tracks, t => t.xs), ...Object.fromEntries(Y_NAMES.map((n, i) => [n, span(st.tracks.filter(t => t.axis === i), t => t.ys)])) } as Record<'x' | YName, number>
    st.blur = chart.series.reduce((n, s) => n + s.x.length, 0) <= BLUR_LIMIT
    st.focused = -1
    const view = (st.patch && st.patch.base === given) || st.lastChart === chart ? st.edges() : null      // масштаб сохраняется при подмене точек окна и смене границ осей
    st.lastChart = chart
    instance.current?.setOption(toOption(chart, excludeMode, st.tokens, st.tracks.length > 0, mode, st.patch ? st.pin : null, given, st.ranges, st.steps, !!compact, selectedPoint), { notMerge: true })
    if (view) instance.current?.dispatchAction({ type: 'dataZoom', dataZoomIndex: 0, startValue: view[0], endValue: view[1] })
    st.applyZoom()
    st.selected = {}
    applyLegend()
    st.reconcile()
    st.draw()
    const later = window.setTimeout(st.ensure, 0)
    return () => window.clearTimeout(later)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chart, excludeMode, mode, theme, ranges, steps, smooth, compact, tipsEnabled, selectedPoint])

  // новый расчёт (другие параметры, исключение точки) — подгруженное окно относится к прежнему графику
  useEffect(() => { state.current.patch = null; state.current.pin = null; setPatch(null) }, [given])

  // новый расчёт — прежние закреплённые подсказки относятся к другим данным
  const lastGiven = useRef(given)
  useEffect(() => {
    if (lastGiven.current === given) return        // первое построение: закрепления с других графиков остаются
    lastGiven.current = given
    const st = state.current
    st.pins.forEach(p => { p.el.remove(); if (p.shared) unpinShared(p.token) }); st.pins = []
  }, [given])
  // разница с первой подсказкой — в единицах новой темы и вида не меняется, но номера и отметки перерисовать
  useEffect(() => { state.current.draw() }, [offEvents])

  // легенда: видимость серий = не скрыт пункт и не скрыто ни одно значение её признаков
  setDarkPalette(theme === 'dark')
  const legend = useMemo(() => legendModel(chart, excludeMode, mode), [chart, excludeMode, mode, theme])
  const applyLegend = () => {
    const ch = instance.current, st = state.current
    if (!ch) return
    for (const item of legend.items) {
      const on = !hidden.has(item.name) && !item.facets.every(f => [...f.entries()].some(([k, v]) => facetOff.has(k + '\u0001' + v)))
      if ((st.selected[item.name] !== false) === on) continue
      ch.dispatchAction({ type: on ? 'legendSelect' : 'legendUnSelect', name: item.name })
      st.selected[item.name] = on
    }
  }
  useEffect(() => { applyLegend(); state.current.draw() })    // после каждого изменения легенды или графика

  const highlight = (name: string | null) => {
    const ch = instance.current
    if (!ch || !state.current.blur) return
    ch.dispatchAction({ type: 'downplay' })
    if (name) ch.dispatchAction({ type: 'highlight', seriesName: name })
  }

  const legendEl = chart.style?.legend === 'hide' || compact ? null : (
    <ChartLegend model={legend} position={chart.style?.legend} fmt={chart.style} hidden={hidden} facetOff={facetOff} events={chart.events ?? []}
        offEvents={offEvents} onHighlight={highlight} showSingle={IND_DIAGRAM.test(chart.id)}
        onFormat={chart.id.startsWith('builder') ? undefined : hit => {
          const i = !hit ? -1 : hit.facet ? chart.series.findIndex(s => s.facets?.[hit.facet!] === hit.value) : chart.series.findIndex(s => key(s) === hit.name)
          openFormat(i >= 0 ? 'series:' + i : 'chart')
        }}
        onToggle={(name, only) => setHidden(h => {
          if (only) {
            const others = legend.items.map(i => i.name).filter(n => n !== name)
            const isolated = !h.has(name) && others.every(n => h.has(n))
            return isolated ? new Set() : new Set(others)
          }
          const n = new Set(h); if (n.has(name)) n.delete(name); else n.add(name); return n
        })}
        onFacet={(facet, value, only) => setFacetOff(off => {
          const values = legend.facets.find(f => f.name === facet)?.values.map(v => v.value) ?? []
          const id = (v: string) => facet + '\u0001' + v
          const n = new Set(off)
          if (only) {
            const isolated = !off.has(id(value)) && values.filter(v => v !== value).every(v => off.has(id(v)))
            for (const v of values) { if (isolated || v === value) n.delete(id(v)); else n.add(id(v)) }
            return n
          }
          if (n.has(id(value))) n.delete(id(value)); else n.add(id(value))
          return n
        })}
        onEvent={kind => hiddenEvents.set(offEvents.includes(kind) ? offEvents.filter(k => k !== kind) : [...offEvents, kind])} />
  )

  return (
    <figure className={'chart' + (excludeMode ? ' exclude-mode' : '') + (compact ? ' compact' : '')} style={frameStyle(chart.style)}
      onMouseEnter={() => { over.current = true }} onMouseLeave={() => { over.current = false }}>
      <figcaption>
        <span onDoubleClick={() => !compact && !chart.id.startsWith('builder') && openFormat('chart')} title="Двойной щелчок — формат заголовка">
          {chart.style?.title_visible !== false && <RichText value={chart.title} style={titleStyle(chart.style)} />}
        </span>
        <span className="chart-actions">
          {<>
            <span className="chart-tools">
              <button type="button" className={'icon' + (tipsEnabled ? ' on' : '')} aria-pressed={tipsEnabled} onClick={() => tooltipsOn.set(!tipsEnabled)}
                title="Всплывающие подсказки при наведении: вкл/выкл на всех графиках. Закрепление щелчком работает и без них">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 3.5h11v6h-5l-3 3v-3h-3z" /><path d="M5 6.5h6" /></svg>
              </button>
              {chart.x.scale !== 'category' && <button type="button" className={'icon' + (crossEnabled ? ' on' : '')} aria-pressed={crossEnabled} onClick={() => crosshairSync.set(!crossEnabled)}
                title="Общее перекрестие: линия курсора и значения повторяются на всех графиках с такой же осью X">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.5v13M1.5 8h13" /><circle cx="8" cy="8" r="2.2" /></svg>
              </button>}
              {chart.x.scale === 'time' && <button type="button" className={'icon' + (syncZoom ? ' on' : '')} aria-pressed={syncZoom}
                onClick={() => zoomSync.set(!syncZoom)}
                title="Синхронизировать масштаб: окно по времени одинаково на всех графиках по времени, в том числе после перехода в другой раздел">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6.5 9.5l3-3" /><path d="M7 4.5l1-1a2.5 2.5 0 0 1 3.5 3.5l-1 1" /><path d="M9 11.5l-1 1A2.5 2.5 0 0 1 4.5 9l1-1" /></svg>
              </button>}
              {state.current.sync && chart.x.scale !== 'category' && <button type="button" className={'icon' + (pinsOn ? ' on' : '')} aria-pressed={pinsOn}
                onClick={() => pinSync.set({ ...pinSyncAll, [kind]: !pinsOn })}
                title={`Синхронизировать закреплённые точки: закреплённая подсказка появляется на всех графиках с такой же осью X. Отдельно от общего перекрестия; ${kind === 'time' ? 'для графиков по времени' : 'для остальных графиков'}`}>
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.5v6" /><path d="M5.5 8.5h5" /><path d="M6.5 8.5l-1 5M9.5 8.5l1 5" /><circle cx="8" cy="3.5" r="1.5" /></svg>
              </button>}
              {chart.x.scale !== 'category' && <button type="button" className="icon" onClick={() => state.current.fitY()}
                title="Подогнать шкалу Y под точки в видимом окне по X">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 2.5h10M3 13.5h10" /><path d="M8 4.5v7M6 6.5l2-2 2 2M6 9.5l2 2 2-2" /></svg>
              </button>}
              {ranges.y && <button type="button" className="icon" onClick={() => sharedRange.set({ key: yKey, range: ranges.y!, n: Date.now() })}
                title="Те же границы оси Y — на все графики раздела с такой же осью">
                <svg viewBox="0 0 16 16" aria-hidden="true"><rect x="2.5" y="2.5" width="4.5" height="4.5" rx="1" /><rect x="9" y="2.5" width="4.5" height="4.5" rx="1" /><rect x="2.5" y="9" width="4.5" height="4.5" rx="1" /><rect x="9" y="9" width="4.5" height="4.5" rx="1" /></svg>
              </button>}
              <button type="button" className="icon" onClick={resetZoom} title="Сбросить масштаб и границы осей. Двойной щелчок по оси — ввести границы, колесо над осью — масштаб оси, перетаскивание оси — сдвиг">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8a5 5 0 1 0 1.6-3.7" /><path d="M3 2.5v3h3" /></svg>
              </button>
            </span>
            {chart.x.scale !== 'category' && <span className="segmented" role="radiogroup" aria-label="Подсказка на кривых">
              <button type="button" role="radio" aria-checked={mode === 'smooth'} onClick={() => setHoverMode('smooth')}
                title="Значения между замерами — по линии (интерполяция)">Плавно</button>
              <button type="button" role="radio" aria-checked={mode === 'facts'} onClick={() => setHoverMode('facts')}
                title="Только фактические замеры, точки видны на линиях">Замеры</button>
            </span>}
          </>}
          {!chart.id.startsWith('builder') && <span className="chart-tools">
            <button type="button" className={'icon format-chart' + (settings ? ' on' : '')} aria-pressed={settings} onClick={() => settings ? setSettings(false) : openFormat(element)}
              title="Формат графика: заголовок, легенда, сетка, оси, цвет и маркеры рядов — как в Excel">
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1 5h4m3 0h7M1 11h8m3 0h3M5 3.5h3v3H5ZM9 9.5h3v3H9Z" /></svg>
              Формат
            </button>
          </span>}
          {onCopy && <CopyButton onCopy={() => onCopy(screenView())} />}
          <DownloadMenu screenOnly={!onDownload} onDownload={onDownload && ((format, dpi) => onDownload(format, dpi, screenView()))} screen={{ name: chart.title, file: screenFile }} />
        </span>
      </figcaption>
      {settings && createPortal(format ? (
        <FormatPane chart={chart} element={element} onElement={setElement} scope="project" onScope={() => {}} scopeLabel={format.label} seriesScopeHint={format.seriesScopeHint} labels={format.labels} allYFit={format.allYFit} additionalSeries={format.additionalSeries}
          doc={format.doc} onDoc={format.onDoc} colorOf={colorOf(chart)} looks={format.doc.series ?? {}}
          onLooks={series => format.onDoc({ ...format.doc, series: Object.keys(series).length ? series : undefined })}
          onReplace={d => format.onDoc({ ...d, elements: format.doc.elements, checks: format.doc.checks })} onClose={() => setSettings(false)} />
      ) : (
        <FormatPane chart={chart} element={element} onElement={setElement} scope={module ? scope : 'project'}
          onScope={module ? setScope : () => {}} doc={formatDoc(store, module ? scope : 'project', module ?? '', given.id)}
          onDoc={doc => setFormatDoc(module ? scope : 'project', module ?? '', doc, given.id)} colorOf={colorOf(chart)} looks={looks ?? {}}
          onLooks={setLooks} onReplace={d => { setFormatDoc(module ? scope : 'project', module ?? '', d, given.id); setLooks(d.series ?? {}) }}
          onClose={() => setSettings(false)} />), document.body)}
      {thinned.length > 0 && <ThinNote chart={chart} thinned={thinned.map(([, i]) => i)} windowed={!!patch && patch.base === given} patch={patch} />}
      {chart.style?.subtitle && <p className="chart-subtitle" style={chart.style.subtitle_size ? { fontSize: chart.style.subtitle_size } : undefined}><RichText value={chart.style.subtitle} /></p>}
      {legendEl && chart.style?.legend === 'top' && legendEl}
      <div className={(chart.style?.legend === 'right' || chart.style?.legend === 'left') && legendEl ? 'chart-body legend-right' : 'chart-body'}>
      {legendEl && chart.style?.legend === 'left' && legendEl}
      <div className="chart-col">
      <div className="chart-stage" ref={stage} style={chart.style?.background ? { background: chart.style.background } : undefined}>
        <div ref={box} className="chart-canvas" role="img" aria-label={chart.title} />
        <canvas ref={overlay} className="chart-overlay" aria-hidden="true" />
        <div ref={tip} className="atlas-tip floating" hidden />
        {manual && <button type="button" className="axes-chip" onClick={() => state.current.setRanges(NO_RANGES)}
          title="Вернуть автоматические границы осей Y">Оси Y вручную ✕</button>}
        {editor && <form className="axis-editor" style={{ left: editor.at[0], top: editor.at[1] }}
          onSubmit={e => { e.preventDefault(); commitEditor(false) }}
          onKeyDown={e => { if (e.key === 'Escape') { e.stopPropagation(); setEditor(null) } }}>
          <b>{editor.axis === 'x' ? 'Ось X' : editor.axis === 'y' ? 'Ось Y' : Y_NAMES.indexOf(editor.axis as YName) === 1 ? 'Ось Y справа' : `Ось Y справа (${['', '', 'третья', 'четвёртая', 'пятая'][Y_NAMES.indexOf(editor.axis as YName)]})`}</b>
          <label>Минимум<input autoFocus value={editor.lo} onFocus={e => e.target.select()} onChange={e => setEditor({ ...editor, lo: e.target.value, error: '' })} /></label>
          <label>Максимум<input value={editor.hi} onFocus={e => e.target.select()} onChange={e => setEditor({ ...editor, hi: e.target.value, error: '' })} /></label>
          {(editor.axis === 'x' ? chart.x : yAxisAt(chart, Y_NAMES.indexOf(editor.axis as YName))).scale !== 'category' && (
            <label className="axis-step">Шаг делений
              <span>
                <input value={editor.step} placeholder="авто" onFocus={e => e.target.select()} onChange={e => setEditor({ ...editor, step: e.target.value, error: '' })} />
                {(editor.axis === 'x' ? chart.x : yAxisAt(chart, Y_NAMES.indexOf(editor.axis as YName))).scale === 'time' && (
                  <select value={editor.unit} onChange={e => setEditor({ ...editor, unit: e.target.value as StepUnit })}>
                    {STEP_UNITS.map(u => <option key={u.unit} value={u.unit}>{u.label}</option>)}
                  </select>)}
              </span>
            </label>)}
          {editor.error && <span className="axis-error">{editor.error}</span>}
          <span className="axis-buttons">
            <button type="submit" className="primary">Применить</button>
            <button type="button" onClick={() => commitEditor(true)}>Авто</button>
            {!chart.id.startsWith('builder') && <button type="button" onClick={() => { openFormat('axis:' + editor.axis); setEditor(null) }}>Формат оси…</button>}
            <button type="button" onClick={() => setEditor(null)}>Закрыть</button>
          </span>
        </form>}
      </div>
      {chart.table && <ChartTableView table={chart.table} colors={chart.series.map(colorOf(chart))} mode={chart.style?.table_cells} left={gridLeft(chart)} right={gridRight(chart)} />}
      </div>
      {legendEl && chart.style?.legend === 'right' && legendEl}
      </div>
      {legendEl && (!chart.style?.legend || chart.style.legend === 'bottom') && legendEl}
    </figure>
  )
}

/** Поля поля графика слева и справа: таблица под графиком берёт те же числа, и ячейка каждой категории стоит ровно под её столбцом. */
const TABLE_LABEL = 150      // ширина подписей строк таблицы под графиком (названия наборов данных переносятся)
const gridLeft = (chart: Chart) => {
  if (chart.table) return chart.table.aligned ? ALIGN_LABEL + ALIGN_FUND : TABLE_LABEL
  if (surfaceAxis(chart.y)) return 148
  if (chart.y.scale === 'category') {
    const chars = Math.max(0, ...(chart.y.categories ?? []).map(label => label.length))
    return Math.max(78, Math.min(205, 18 + chars * (chart.y.style?.tick_size ?? SIZE.tick) * .55))
  }
  return 78
}
const gridRight = (chart: Chart) =>
  (yCount(chart) > 1 ? Y_BAND * (yCount(chart) - 1) + (chart.y2 && surfaceAxis(chart.y2) ? 70 : 0) : calloutsOf(chart) === 'box' && chart.series.some(x => x.segments) ? 44 : 20)
  + (chart.series.some(x => x.kind === 'points' && x.values?.some(v => v != null)) ? 110 : 0)

const ALIGN_LABEL = 96, ALIGN_FUND = 56   // выровненная таблица: ширина подписей строк и столбца «Фонд» слева от поля графика

/** Таблица под графиком: строка на ряд (цветной маркер), столбец на категорию оси X. */
function ChartTableView({ table, colors, mode, left, right }: { table: NonNullable<Chart['table']>; colors: string[]; mode?: string; left: number; right: number }) {
  const cells = tableCells(table, mode)
  return (
    <div className={'chart-table-wrap aligned'} style={{ paddingRight: right }}>
      <table className={'chart-table aligned' + (table.aligned ? ' with-fund' : '')}>
        <colgroup>{table.aligned
          ? <><col style={{ width: ALIGN_LABEL }} /><col style={{ width: ALIGN_FUND }} /><col span={table.columns.length - 1} /></>
          : <><col style={{ width: left }} /><col span={table.columns.length} /></>}</colgroup>
        <thead><tr><th />{table.columns.map(c => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>
          {table.rows.map((r, i) => (
            <tr key={r}><th scope="row">{table.swatches && <i style={{ background: table.colors[i] || colors[i] }} />}{r}</th>
              {cells[i].map((v, j) => <td key={j}>{v}</td>)}</tr>))}
        </tbody>
      </table>
    </div>
  )
}

// ---------- ручное оформление (конструктор) ----------

/** Стиль заголовка графика из настроек: шрифт, размер, жирность, цвет, выравнивание. Пусто — как задано стилями страницы. */
export function titleStyle(st: ChartStyle | undefined): CSSProperties | undefined {
  if (!st) return undefined
  const out: CSSProperties = {}
  if (st.title_font || st.font) out.fontFamily = fontCss(st.title_font ?? st.font)
  if (st.title_size) out.fontSize = st.title_size
  if (st.title_bold !== undefined) out.fontWeight = st.title_bold ? 700 : 400
  if (st.title_color || st.text_color) out.color = st.title_color ?? st.text_color
  if (st.title_align) out.textAlign = st.title_align
  return Object.keys(out).length ? out : undefined
}

/** Рамка и фон всего рисунка (модель оформления: border_color, border_width, background). */
export function frameStyle(st: ChartStyle | undefined): CSSProperties | undefined {
  if (!st?.border_color && !st?.border_width) return undefined
  return { borderColor: st.border_color, borderWidth: st.border_width ?? 1, borderStyle: 'solid' }
}

/** Шрифт и размер легенды: размер — переменная CSS, её читают пункты легенды. */
function legendStyle(st: ChartStyle | undefined): CSSProperties | undefined {
  if (!st) return undefined
  const out: Record<string, string | number> = {}
  if (st.legend_font || st.font) out.fontFamily = fontCss(st.legend_font ?? st.font)
  if (st.legend_size) out['--legend-size'] = st.legend_size + 'px'
  if (st.legend_columns) out['--legend-cols'] = st.legend_columns
  if (st.legend_background) out['--legend-bg'] = st.legend_background
  if (st.text_color) out.color = st.text_color
  return Object.keys(out).length ? out as CSSProperties : undefined
}

// ---------- легенда ----------

interface LegendItem {
  name: string; color: string; dash: string | number[]; line: boolean; symbol: string | null; hollow: boolean
  label: string          // подпись в легенде: имя ряда или «имя в легенде» из оформления
  facets: Map<string, string>[]      // признаки серий этого пункта (у пункта может быть несколько серий)
}
interface FacetValue { value: string; color: string | null; dash: string | number[] | null }
interface LegendModel { items: LegendItem[]; facets: { name: string; values: FacetValue[] }[]; plain: LegendItem[] }

/** Пункты легенды и ряды признаков. Ряд — признак, у которого больше одного значения; значение рисуется
 *  цветом, если он у всех его серий общий, иначе стилем линии, если общий он. */
function legendModel(chart: Chart, excludeMode: boolean, mode: HoverMode): LegendModel {
  const color = colorOf(chart)
  const items: LegendItem[] = []
  const byName = new Map<string, LegendItem>()
  for (const s of chart.series) {
    const name = key(s)
    let item = byName.get(name)
    if (!item) {
      if (!chart.series.some(o => key(o) === name && o.legend)) continue
      const first = chart.series.find(o => key(o) === name && o.legend)!
      item = {
        name, label: first.look?.legend_name || name, color: color(first), dash: dashOf(first), line: first.kind === 'line' && first.look?.line !== false,
        hollow: first.look?.hollow ?? first.hollow,
        symbol: first.kind === 'points' || (first.kind === 'line' && hasMarkers(first, excludeMode, mode)) ? first.symbol : null,
        facets: [],
      }
      byName.set(name, item); items.push(item)
    }
    item.facets.push(new Map(Object.entries(s.facets ?? {})))
  }
  const names: string[] = []
  for (const s of chart.series) for (const f of Object.keys(s.facets ?? {})) if (!names.includes(f)) names.push(f)
  const facets = names.map(name => {
    const values: FacetValue[] = []
    for (const s of chart.series) {
      const v = s.facets?.[name]
      if (v === undefined || values.some(o => o.value === v)) continue
      const all = chart.series.filter(o => o.facets?.[name] === v)
      const c = color(all[0]), d = dashOf(all[0])
      values.push({
        value: v, color: all.every(o => color(o) === c) ? c : null,
        dash: all.every(o => JSON.stringify(dashOf(o)) === JSON.stringify(d)) ? d : null,
      })
    }
    return { name, values }
  }).filter(f => f.values.length > 1)
  // серии без признаков (или с одним значением) остаются обычными пунктами
  const plain = facets.length ? items.filter(i => i.facets.every(f => f.size === 0)) : items
  return { items, facets, plain }
}

function Swatch({ color, dash, line, symbol, hollow }: { color: string; dash: string | number[] | null; line: boolean; symbol?: string | null; hollow?: boolean }) {
  const pattern = Array.isArray(dash) ? dash.join(' ') : undefined
  const mark = { fill: hollow ? 'var(--chart-surface)' : color, stroke: color }    // var() — только через style, не атрибут
  return (
    <svg className="legend-key" viewBox="0 0 22 12" aria-hidden="true">
      {line && <line x1="1" y1="6" x2="21" y2="6" style={{ stroke: color }} strokeWidth={2.2} strokeDasharray={pattern} strokeLinecap="round" />}
      {symbol && (symbol === 'square' ? <rect x="7.5" y="2.5" width="7" height="7" style={mark} strokeWidth={1.4} />
        : symbol === 'diamond' ? <path d="M11 1.8 15.2 6 11 10.2 6.8 6Z" style={mark} strokeWidth={1.4} />
        : symbol === 'triangle' ? <path d="M11 2 15 10H7Z" style={mark} strokeWidth={1.4} />
        : <circle cx="11" cy="6" r="3.6" style={mark} strokeWidth={1.4} />)}
      {!line && !symbol && <rect x="5" y="2" width="12" height="8" rx="2" style={{ fill: color }} />}
    </svg>
  )
}

interface LegendProps {
  model: LegendModel; hidden: Set<string>; facetOff: Set<string>; events: ChartEvent[]; offEvents: string[]
  onToggle: (name: string, only: boolean) => void; onFacet: (facet: string, value: string, only: boolean) => void
  onEvent: (kind: string) => void; onHighlight: (name: string | null) => void
  onFormat?: (hit: DOMStringMap | null) => void      // правая кнопка: формат ряда под указателем или графика
  position?: ChartStyle['legend']; fmt?: ChartStyle      // ручное оформление: положение, шрифт, размер
  showSingle?: boolean      // одно исследование ГДИ: подпись с датой нужна и при единственной записи
}

/** Индикаторные диаграммы ГДИ (раздел, справка до/после КРС, паспорт, карточка скважины): подпись с датой нужна и при одном исследовании. */
const IND_DIAGRAM = /^gdi-\d|^gdi-summary-id-|-gdi$|^passport-gdi$/

function ChartLegend({ model, hidden, facetOff, events, offEvents, onToggle, onFacet, onEvent, onHighlight, onFormat, position, fmt, showSingle }: LegendProps) {
  const [open, setOpen] = useState(false)
  const [overflow, setOverflow] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const el = root.current
    if (el) setOverflow(el.scrollHeight > el.clientHeight + 2)
  })
  const kinds = EVENT_KINDS.filter(k => events.some(e => e.kind === k.kind))
  const tk = { muted: 'var(--chart-muted)', accent: 'var(--chart-accent)', faint: 'var(--chart-faint)' } as ChartTokens
  if (model.items.length < (showSingle ? 1 : 2) && !kinds.length) return null
  const hint = 'Щелчок — скрыть или показать, двойной щелчок — только этот'
  return (
    <div className={'chart-legend-wrap' + (position === 'right' || position === 'left' ? ' side' : '')} style={legendStyle(fmt)}
      onContextMenu={onFormat ? e => { e.preventDefault(); onFormat((e.target as HTMLElement).closest<HTMLElement>('.legend-item')?.dataset ?? null) } : undefined}>
      <div ref={root} className={'chart-legend' + (open ? ' open' : '') + (fmt?.legend_columns ? ' cols' : '') + (fmt?.legend_border ? ' boxed' : '')}>
        {model.facets.map(f => (
          <div key={f.name} className="legend-row">
            <span className="legend-title">{f.name}</span>
            {f.values.map(v => (
              <button key={v.value} type="button" className="legend-item" data-facet={f.name} data-value={v.value} aria-pressed={!facetOff.has(f.name + '\u0001' + v.value)} title={hint}
                onClick={e => onFacet(f.name, v.value, e.detail > 1)}>
                {(v.color || v.dash) && <Swatch color={v.color ?? 'var(--chart-ink)'} dash={v.dash} line />}
                <span>{v.value}</span>
              </button>
            ))}
          </div>
        ))}
        {model.plain.length > (model.facets.length || showSingle ? 0 : 1) && (
          <div className="legend-row">
            {model.facets.length > 0 && <span className="legend-title">Кривые</span>}
            {model.plain.map(i => (
              <button key={i.name} type="button" className="legend-item" data-name={i.name} aria-pressed={!hidden.has(i.name)} title={hint}
                onClick={e => onToggle(i.name, e.detail > 1)}
                onMouseEnter={() => onHighlight(i.name)} onMouseLeave={() => onHighlight(null)}>
                <Swatch color={i.color} dash={i.dash} line={i.line} symbol={i.symbol} hollow={i.hollow} />
                <span><RichText value={i.label} /></span>
              </button>
            ))}
          </div>
        )}
        {kinds.length > 0 && (
          <div className="legend-row">
            <span className="legend-title">События</span>
            {kinds.map(k => (
              <button key={k.kind} type="button" className="legend-item" aria-pressed={!offEvents.includes(k.kind)}
                title="Показать или скрыть отметки на всех графиках" onClick={() => onEvent(k.kind)}>
                <svg className="legend-key" viewBox="0 0 22 12" aria-hidden="true">
                  <path d="M7 1h8l-4 6Z" style={{ fill: eventColor(k.kind, tk) }} />
                  <line x1="11" y1="7" x2="11" y2="12" style={{ stroke: eventColor(k.kind, tk) }} strokeDasharray="2 1.5" />
                </svg>
                <span>{k.label}</span>
              </button>
            ))}
          </div>
        )}
      </div>
      {(overflow || open) && (
        <button type="button" className="legend-more" onClick={() => setOpen(o => !o)}>
          {open ? 'Свернуть легенду' : `Вся легенда (${model.items.length})`}
        </button>
      )}
    </div>
  )
}

const count = (n: number) => formatNumberUpTo(n, 0)

/** Пометка «показана часть точек»: линии прорежены методом М4 (пики и провалы сохранены), все точки — при увеличении. */
function ThinNote({ chart, thinned, windowed, patch }: { chart: Chart; thinned: number[]; windowed: boolean; patch: Patch | null }) {
  let shown = 0, total = 0
  for (const i of thinned) {
    const s = chart.series[i]
    shown += s.x.length
    total += windowed && patch?.series[i] ? patch.series[i].window : s.total
  }
  const part = shown < total
  const where = windowed ? ' в видимой области' : ''
  return (
    <span className={'chart-thin' + (part ? ' part' : '')}
      title={'Линии прорежены методом М4: на каждый участок оставлены первая, последняя, наибольшая и наименьшая точки и разрывы, пики и провалы не теряются. '
        + 'Увеличьте масштаб или включите «Замеры» — подгрузятся все точки видимой области. Таблицы и выгрузки графиков (PNG, SVG, PDF, CSV, XLSX) всегда содержат все данные.'}>
      {part ? `Показано ${count(shown)} из ${count(total)} точек${where} · увеличьте масштаб для всех` : `Все точки${where}: ${count(total)}`}
    </span>
  )
}

function tipsOf(chart: Chart, s: Series) {
  return chart.series.filter(o => key(o) === key(s) && o.tooltip).map(o => o.kind === 'line' ? `${o.name}: ${o.tooltip}` : o.tooltip)
}

/** Подпись значения на оси у перекрестия. */
function pill(g: CanvasRenderingContext2D, text: string, x: number, y: number, side: 'right' | 'top', tk: ChartTokens) {
  g.font = `600 11px ${FONT}`
  const w = g.measureText(text).width + 12, h = 20
  const left = side === 'right' ? x - w : x - w / 2, top = side === 'right' ? y - h / 2 : y
  g.fillStyle = tk.ink
  g.beginPath(); g.roundRect(left, top, w, h, 4); g.fill()
  g.fillStyle = tk.surface; g.textBaseline = 'middle'; g.textAlign = 'center'
  g.fillText(text, left + w / 2, top + h / 2 + 0.5)
}

/** «Копировать»: картинка графика в буфер обмена. Если окно не даёт доступа к буферу — сообщение и совет скачать PNG. */
export function CopyButton({ onCopy }: { onCopy: () => Promise<Blob> }) {
  const [state, setState] = useState<'idle' | 'busy' | 'done' | 'failed'>('idle')
  const [why, setWhy] = useState('')
  const go = async () => {
    setState('busy'); setWhy('')
    try {
      const write = navigator.clipboard?.write
      if (!write || typeof ClipboardItem === 'undefined') throw new Error('Буфер обмена недоступен в этом окне. Скачайте PNG.')
      // Promise внутри ClipboardItem: щелчок пользователя «живёт», пока рисуется картинка.
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': onCopy() })])
      setState('done')
      setTimeout(() => setState('idle'), 2500)
    } catch (e) {
      setWhy((e as Error).name === 'NotAllowedError' ? 'Окно не разрешило запись в буфер обмена. Скачайте PNG.' : (e as Error).message)
      setState('failed')
      setTimeout(() => setState('idle'), 6000)
    }
  }
  return (
    <span className="copy-chart">
      <button type="button" className="quiet small" disabled={state === 'busy'} onClick={go}
        title="Скопировать график как картинку: вставьте её в презентацию или письмо (Ctrl+V)">
        {state === 'busy' ? 'Копирую…' : state === 'done' ? 'Скопировано ✓' : 'Копировать'}
      </button>
      {state === 'failed' && <span className="field-error" role="alert">{why}</span>}
    </span>
  )
}

export function DownloadMenu({ onDownload, screen, screenOnly }: {
  onDownload?: (format: string, dpi: number) => Promise<void>
  /** Пилот: файл, который рисует сам экранный график (ECharts), без Matplotlib. */
  screen?: { name: string; file: (kind: 'png' | 'svg', dpi: number) => Promise<Blob> }
  /** Только файлы, которые рисует экран (схема скважины, планшет): серверных форматов у такого рисунка нет. */
  screenOnly?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [format, setFormat] = useState(screenOnly ? 'screen-png' : 'svg')
  const [dpi, setDpi] = useState(300)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])
  const go = async () => {
    setBusy(true); setFailure('')
    try {
      if (format.startsWith('screen-')) {
        const kind = format === 'screen-svg' ? 'svg' : 'png'
        await saveFileWithPicker(screen!.file(kind, dpi), `${screen!.name.replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'график'}.${kind}`)
      } else if (onDownload) await onDownload(format, dpi)
      setOpen(false)
    } catch (e) { setFailure((e as Error).message) } finally { setBusy(false) }
  }
  return (
    <div className="download" ref={root}>
      <button type="button" className="quiet small" aria-expanded={open} onClick={() => setOpen(o => !o)}>{screenOnly ? 'Снимок' : 'Скачать'}</button>
      {open && (
        <div className="popover right">
          <label className="inline-field">Формат
            <select value={format} onChange={e => setFormat(e.target.value)}>
              {!screenOnly && <><option value="svg">SVG</option><option value="pdf">PDF</option><option value="png">PNG</option><option value="xlsx">XLSX (график и данные)</option></>}
              {screen && screenOnly && <><option value="screen-png">PNG</option><option value="screen-svg">SVG</option></>}
              {screen && !screenOnly && <optgroup label="Как на экране (ECharts)"><option value="screen-svg">SVG как на экране</option><option value="screen-png">PNG как на экране</option></optgroup>}
            </select>
          </label>
          <p className="download-hint">{format.startsWith('screen-') ? 'Вид с экрана с текущим масштабом.' :
            format === 'xlsx' ? 'Диаграмма Excel и таблица значений.' : format === 'svg' ? 'Векторный рисунок для отчёта. Увеличивается без потери резкости.' :
            format === 'pdf' ? 'Отдельный документ для печати.' : 'Растровое изображение для презентации.'}</p>
          {format !== 'xlsx' && format !== 'screen-svg' && <label className="inline-field">DPI
            <select value={dpi} onChange={e => setDpi(Number(e.target.value))}>
              {[300, 600, 1200].map(d => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>}
          <button type="button" className="primary" disabled={busy} onClick={go}>{busy ? 'Готовлю файл…' : `Скачать ${format.replace('screen-', '').toUpperCase()}`}</button>
          {failure && <p className="field-error">{failure}</p>}
        </div>
      )}
    </div>
  )
}
