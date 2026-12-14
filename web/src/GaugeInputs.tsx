import { useState } from 'react'
import { api } from './api'

type Values = Record<string, unknown>
type Preview = Awaited<ReturnType<typeof api.gaugeInputs>>

export function GaugeInputs({ project, params, apply }: {
  project: string; params: Values; apply: (inputs: Values) => void
}) {
  const [preview, setPreview] = useState<Preview>()
  const [checked, setChecked] = useState<string[]>([])
  const [useRates, setUseRates] = useState(false)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)

  async function load(report?: string) {
    setBusy(true)
    setStatus('')
    try {
      const result = await api.gaugeInputs(project, String(params.well || ''), String(params.record || ''), report)
      setPreview(result)
      setChecked(result.values.filter(row => !row.check && (!params[row.key] || (row.key === 'pressure_method' && params[row.key] === 'static'))).map(row => row.key))
      setUseRates(false)
    } catch (e) {
      setPreview(undefined)
      setStatus((e as Error).message)
    } finally { setBusy(false) }
  }

  const labels = new Set(String(params.regime_windows || '').split('\n').map(line => line.split(';')[0].trim()))
  const matchingRates = params.regime_mode === 'manual'
    ? preview?.rates.filter(row => row.in_calc && labels.has(row.name)) ?? [] : []

  function applyChecked() {
    if (!preview) return
    const selected: Values = Object.fromEntries(preview.values.filter(row => checked.includes(row.key)).map(row => [row.key, row.value]))
    if (useRates && matchingRates.length) {
      const replaced = new Set(matchingRates.map(row => row.name))
      const existing = String(params.trace_rates || '').split('\n').filter(line => line.trim() && !replaced.has(line.split(';')[0].trim()))
      selected.trace_rates = [...existing, ...matchingRates.map(row => row.name + '; ' + row.value)].join('\n')
    }
    apply(selected)
    setStatus('Параметры применены. Их можно изменить в полях расчёта.')
  }

  return <details className="study-import">
    <summary>Параметры из конструкции и отчёта ГДИ</summary>
    <div className="toolbar">
      <button type="button" disabled={busy} onClick={() => void load()}>Загрузить параметры для выбранной записи</button>
      {preview && <label>Отчёт ГДИ <select value={preview.report} disabled={busy} onChange={e => void load(e.target.value)}>
        <option value="">Только конструкция</option>
        {preview.reports.map(r => <option key={r.id} value={r.id}>{r.date} · {r.name}</option>)}
      </select></label>}
    </div>
    {preview && <>
      <p>Скважина № {preview.well} · начало записи {preview.date} · UTC</p>
      {!preview.reports.length && <p>Для этой скважины можно добавить PDF в блоке загрузки отчётов выше.</p>}
      {preview.notes.map(note => <p key={note}>{note}</p>)}
      <table>
        <thead><tr><th>Применить</th><th>Параметр</th><th>Значение</th><th>Источник</th></tr></thead>
        <tbody>{preview.values.map(row => <tr key={row.key}>
          <td><input aria-label={row.label} type="checkbox" checked={checked.includes(row.key)} disabled={busy}
            onChange={e => setChecked(e.target.checked ? [...checked, row.key] : checked.filter(key => key !== row.key))} /></td>
          <td>{row.label}</td>
          <td>{row.key === 'horner_pvt' ? String(row.value).split('\n').length + ' строк' : row.key === 'pressure_method' ? 'Поток в НКТ' : [row.value, row.unit].filter(Boolean).join(' ')}</td>
          <td>{row.key === 'roughness_mm' ? <a href={preview.roughness_url} target="_blank" rel="noreferrer">{row.source}</a> : row.source}</td>
        </tr>)}</tbody>
      </table>
      {preview.rates.length > 0 && <>
        <p>Дебиты из отчёта, тыс. м³/сут · {preview.rates.map(row =>
          row.name + ' ' + row.value + (row.in_calc ? '' : ' (вне расчёта)')).join(' · ')}</p>
        <label><input type="checkbox" checked={useRates} disabled={busy || !matchingRates.length}
          onChange={e => setUseRates(e.target.checked)} /> Применить дебиты принятых в отчёте режимов с совпадающими названиями ({matchingRates.length})</label>
        {!matchingRates.length && <p>Разметьте рабочие интервалы вручную и назовите их как в отчёте, например «Режим 1».</p>}
      </>}
      <div className="toolbar"><button type="button" disabled={busy || (!checked.length && !useRates)} onClick={applyChecked}>Применить выбранное</button></div>
    </>}
    {status && <p role="status">{status}</p>}
  </details>
}
