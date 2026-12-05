import type { Chart } from './api'
import type { ChartFormat } from './chartFormat'

/** Семейное требование нуля сильнее ручных пределов и логарифма Y2. */
export function responseZeroFormat(doc: ChartFormat, enabled: boolean, source?: Chart): ChartFormat {
  if (!enabled) return doc
  const axis = { ...doc.axes?.y2 }
  for (const key of ['min', 'max', 'step', 'log', 'break_from', 'break_to'] as const) delete axis[key]
  const ys = source?.series.filter(s => s.axis === 'y2').flatMap(s => s.y.filter((v): v is number => typeof v === 'number' && Number.isFinite(v))) ?? []
  const mixed = ys.some(v => v < 0) && ys.some(v => v > 0)
  const chart = doc.chart?.y_intervals === 1 && mixed ? { ...doc.chart, y_intervals: 2 } : doc.chart
  return { ...doc, chart, axes: { ...doc.axes, y2: { ...axis, fit: 'zero' } } }
}
