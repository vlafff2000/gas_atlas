import type { Params, Result } from './api'

export type Span = { start: number; end: number }
export type Stage = Span & { name: string; q: string; measured?: string }
export type Draft = { modes: Stage[]; recovery?: Span; fit?: Span }

export function utcMs(value: unknown) {
  const s = String(value).trim().replace(' ', 'T')
  return Date.parse(s.length === 10 || /Z$|[+-]\d\d:\d\d$/.test(s) ? s : s + 'Z')
}
export const iso = (ms: number) => new Date(ms).toISOString().replace(/(\.000)?Z$/, '')
const lines = (v: unknown) =>
  String(v || '')
    .split('\n')
    .filter((l) => l.trim())
    .map((l) => l.split(';').map((s) => s.trim()))
export const valid = (s: Span) => Number.isFinite(s.start) && Number.isFinite(s.end) && s.start < s.end
const rate = (text: string) => Number(text.trim().replace(',', '.'))
export const rateOK = (text: string) => rate(text) > 0 && rate(text) <= 10000

export function readDraft(params: Params, result: Pick<Result, 'tables'>, last: number): Draft {
  const draft: Draft = { modes: [] }
  if (params.view === 'trace') {
    if (params.regime_mode === 'manual') {
      const rates = new Map(lines(params.trace_rates).map(([name, q]) => [name, q]))
      draft.modes = lines(params.regime_windows).map(([name, a, b]) => ({
        name,
        start: utcMs(a),
        end: utcMs(b),
        q: rates.get(name) || '',
      }))
    } else {
      const t = result.tables.find((t) => ['trace-regime-analysis', 'trace-regimes'].includes(t.id))
      if (t) {
        const qs = t.rows[t.columns.findIndex((c) => c.key === 'q')]
        draft.modes = t.rows[0].map((name, i) => ({
          name: params.regime_mode === 'file' ? String(name) : 'Режим ' + (i + 1),
          start: utcMs(t.rows[1][i]),
          end: utcMs(t.rows[2][i]),
          q: '',
          measured: qs?.[i] != null ? String(qs[i]) : undefined,
        }))
      }
    }
    draft.modes = draft.modes.filter(valid).sort((a, b) => a.start - b.start)
  }
  if (params.shut_in && (params.view === 'buildup' || params.trace_recovery)) {
    const start = utcMs(params.shut_in)
    const recovery = { start, end: params.shut_end ? utcMs(params.shut_end) : last }
    if (valid(recovery)) {
      draft.recovery = recovery
      const fit = { start: start + Number(params.horner_from_s) * 1000, end: start + Number(params.horner_to_s) * 1000 }
      if (params.use_horner && valid(fit) && fit.start > start && fit.end <= recovery.end) draft.fit = fit
    }
  }
  return draft
}

export function applyDraft(params: Params, draft: Draft): Params {
  const { modes, recovery, fit } = draft
  const next = { ...params }
  if (params.view === 'trace') {
    const ordered = [...modes].sort((a, b) => a.start - b.start)
    if (ordered.some((m, i) => !valid(m) || (i && ordered[i - 1].end > m.start)))
      throw Error('Разведите границы соседних режимов. Режимы не должны пересекаться.')
    if (
      ordered.some((m) => !m.name.trim() || m.name.includes(';')) ||
      new Set(ordered.map((m) => m.name.trim())).size !== ordered.length
    )
      throw Error('Задайте каждому режиму уникальное название без точки с запятой.')
    const work = ordered.filter((m) => m.q.trim())
    if (work.some((m) => !rateOK(m.q))) throw Error('Укажите положительный Q до 10 000 или оставьте поле пустым.')
    if (recovery && work.some((m) => m.start < recovery.end && m.end > recovery.start))
      throw Error('Рабочий режим с расходом пересекает КВД. Исправьте границы или очистите Q.')
    const windows = ordered.map((m) => [m.name.trim(), iso(m.start), iso(m.end)].join(';')).join('\n')
    const rates = work.map((m) => m.name.trim() + ';' + rate(m.q)).join('\n')
    if (Math.max(windows.length, rates.length) > 5000)
      throw Error('Разметка превышает 5000 символов. Сократите число интервалов.')
    Object.assign(next, { regime_mode: 'manual', regime_windows: windows, trace_rates: rates })
  }
  const changed = recovery
    ? recovery.start !== utcMs(params.shut_in) || recovery.end !== utcMs(params.shut_end)
    : !!params.shut_in
  if (changed) Object.assign(next, { trace_depth_recovery: false, horner_confirm: false, horner_from_s: 0, horner_to_s: 0 })
  if (fit && recovery) {
    if (!valid(fit) || fit.start <= recovery.start || fit.end > recovery.end)
      throw Error('Участок подбора должен быть внутри КВД после остановки.')
    const lo = (fit.start - recovery.start) / 1000,
      hi = (fit.end - recovery.start) / 1000
    if (lo !== params.horner_from_s || hi !== params.horner_to_s) next.horner_confirm = false
    Object.assign(next, { use_horner: true, horner_from_s: lo, horner_to_s: hi })
  }
  return {
    ...next,
    trace_recovery: !!recovery,
    shut_in: recovery ? iso(recovery.start) : '',
    shut_end: recovery ? iso(recovery.end) : '',
  }
}
