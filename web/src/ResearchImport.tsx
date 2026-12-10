import { useState } from 'react'
import { api, type Project } from './api'

export function ResearchImport({ project, view, well, onProject }: {
  project: string; view: string; well: string; onProject: (p: Project, well: string, record: string) => void
}) {
  const las = view === 'las'
  const [file, setFile] = useState<File | null>(null)
  const [target, setTarget] = useState(well)
  const [location, setLocation] = useState('auto')
  const [unit, setUnit] = useState('bar')
  const [reference, setReference] = useState('')
  const [origin, setOrigin] = useState('')
  const [utcOffset, setUtcOffset] = useState('+00:00')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<{ ok: boolean; message: string } | null>(null)
  return <details className="params">
    <summary>{las ? 'Загрузить LAS в проект' : 'Загрузить исходную запись в проект'}</summary>
    <p className="muted">{las ? 'LAS 2.0, ASCII. Укажите скважину назначения. Глубина и единицы кривых берутся из файла.'
      : 'TXT приборов можно загрузить как есть. Единица давления берётся из файла. Для обычных CSV, TXT, TSV, XLS и XLSX нужны колонки pressure и time (с часовым поясом или UTC) либо pressure и elapsed_s с началом записи в UTC. Дополнительные колонки — temperature_c, q_thousand_m3_day, choke_pct и regime.'}</p>
    <form className="toolbar" onSubmit={async e => {
      e.preventDefault()
      if (!file || !target.trim() || (!las && !reference)) return
      setBusy(true); setStatus(null)
      try {
        const input: Record<string, string> = las ? { well: target.trim() } : { well: target.trim(), unit, location, reference, origin, utc_offset: utcOffset.trim() }
        const reply = await api.importResearchFile(project, file, input)
        onProject(reply.project, target.trim(), reply.record)
        setStatus({ ok: true, message: reply.message })
      } catch (error) {
        setStatus({ ok: false, message: (error as Error).message })
      } finally { setBusy(false) }
    }}>
      <label className="field">Скважина <input value={target} onChange={e => setTarget(e.target.value)} required maxLength={80} /></label>
      <label className="field">Файл <input type="file" accept={las ? '.las' : '.csv,.txt,.tsv,.xls,.xlsx'}
        onChange={e => setFile(e.target.files?.[0] ?? null)} required /></label>
      {!las && <>
        <label className="field">Место измерения <select value={location} onChange={e => setLocation(e.target.value)}>
          <option value="auto">По имени файла (уст, НКТ, затр)</option>
          <option value="annulus">Затрубье</option><option value="tubing">НКТ</option>
          <option value="downhole">Забой</option><option value="flowline">Шлейф</option>
        </select></label>
        <label className="field">Единица для обычной таблицы <select value={unit} onChange={e => setUnit(e.target.value)}>
          <option value="bar">бар</option><option value="MPa">МПа</option><option value="kgf/cm2">кгс/см²</option>
        </select></label>
        <label className="field">Отсчёт давления <select value={reference} onChange={e => setReference(e.target.value)} required>
          <option value="">Выберите</option><option value="absolute">Абсолютное</option><option value="gauge">Избыточное</option>
        </select></label>
        <label className="field">Смещение часов прибора от UTC <input value={utcOffset}
          onChange={e => setUtcOffset(e.target.value)} placeholder="+03:00" maxLength={6} /></label>
        <label className="field">Начало для elapsed_s, UTC <input type="datetime-local" value={origin}
          onChange={e => setOrigin(e.target.value)} step={1} /></label>
      </>}
      <button className="primary" type="submit" disabled={busy || !file || !target.trim() || (!las && !reference)}>
        {busy ? 'Загрузка…' : 'Добавить файл'}
      </button>
    </form>
    {status && <p className={'note ' + (status.ok ? 'info' : 'warning')} role="status">{status.message}</p>}
  </details>
}
