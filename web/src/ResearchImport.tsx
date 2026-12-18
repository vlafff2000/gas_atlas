import { useState } from 'react'
import { api, type Project, type ResearchReportReview } from './api'

type Kind = 'trace' | 'report' | 'gis-report' | 'las'

export const researchGuides: Record<Kind, string> = {
  trace: 'gdi_trace', report: 'gdi_report', 'gis-report': 'gis_report', las: 'gis_las',
}

const valueText = (value: unknown) => Array.isArray(value)
  ? value.map(row => Array.isArray(row) ? row.join('–') : String(row)).join(', ') || '—'
  : value == null ? '—' : String(value)

export function ResearchImport({ project, view, well, onProject, guideId, onGuide }: {
  guideId?: string; onGuide?: (id: string) => void
  project: string; view: string; well: string
  onProject: (p: Project, well: string, record: string, target: string, inputs?: Record<string, string | number>) => void
}) {
  const [kind, setKind] = useState<Kind>(() => (Object.keys(researchGuides) as Kind[]).find(k => researchGuides[k] === guideId)
    ?? (view === 'las' ? 'las' : view === 'gis' ? 'gis-report' : view === 'reports' ? 'report' : 'trace'))
  const [files, setFiles] = useState<File[]>([])
  const [target, setTarget] = useState('')
  const [location, setLocation] = useState('auto')
  const [unit, setUnit] = useState('kgf/cm2')
  const [reference, setReference] = useState('')
  const [origin, setOrigin] = useState('')
  const [utcOffset, setUtcOffset] = useState('+00:00')
  const [ocr, setOcr] = useState(false)
  const [useReportParams, setUseReportParams] = useState(false)
  const [useModelPvt, setUseModelPvt] = useState(false)
  const [busy, setBusy] = useState(false)
  const [review, setReview] = useState<ResearchReportReview | null>(null)
  const [status, setStatus] = useState<{ ok: boolean; message: string } | null>(null)
  const destination = target || well
  const isGis = kind === 'gis-report'
  const isReport = kind === 'report' || isGis
  const reportKind = isGis ? 'gis' : 'gdi'
  const canOcr = isReport && !(isGis && /\.docx?$/i.test(files[0]?.name ?? ''))

  const submit = async () => {
    if (!files.length || (!isReport && !destination.trim()) || (kind === 'trace' && !reference)) return
    setBusy(true); setStatus(null); setReview(null)
    try {
      if (isReport) {
        setUseReportParams(false); setUseModelPvt(false)
        setReview(await api.inspectResearchReport(project, files[0], canOcr && ocr, reportKind))
        return
      }
      const input: Record<string, string> = kind === 'las' ? { well: destination.trim() }
        : { well: destination.trim(), unit, location, reference, origin, utc_offset: utcOffset.trim() }
      const messages: string[] = []
      let primary: Awaited<ReturnType<typeof api.importResearchFile>> | null = null
      for (const file of files) {
        const reply = await api.importResearchFile(project, file, input)
        if (!primary || (reply.location === 'tubing' && primary.location !== 'tubing')) primary = reply
        onProject(reply.project, destination.trim(), primary.record, kind)
        messages.push(files.length === 1 ? reply.message : `${file.name} — ${reply.message}`)
        setStatus({ ok: true, message: messages.join(' ') })
      }
    } catch (error) {
      setStatus({ ok: false, message: (error as Error).message })
    } finally { setBusy(false) }
  }

  const save = async (append: boolean) => {
    if (!review) return
    setBusy(true); setStatus(null)
    try {
      const result = await api.applyResearchReport(project, review.token, append, reportKind)
      const inputs: Record<string, string | number> = {}
      if (useReportParams && review.diameter_mm && review.diameter_mm <= 2000) inputs.diameter_mm = review.diameter_mm
      if (useReportParams && review.formation_temperature != null && review.formation_temperature >= -80 && review.formation_temperature <= 300) {
        inputs.horner_temperature = review.formation_temperature
      }
      if (useModelPvt && review.pvt_input) inputs.horner_pvt = review.pvt_input.text
      onProject(result.project, result.well, '', append && !isGis ? 'gdi' : 'reports', inputs)
      setStatus({ ok: true, message: result.message })
      setReview(null)
    } catch (error) {
      setStatus({ ok: false, message: (error as Error).message })
    } finally { setBusy(false) }
  }

  return <section className="params" aria-label="Загрузка файлов исследований">
    <strong>Загрузить файлы исследования</strong>
    <div className="toolbar">
      <label className="field">Тип файла <select value={kind} disabled={busy} onChange={e => {
        const next = e.target.value as Kind
        setKind(next); onGuide?.(researchGuides[next]); setFiles([]); setReview(null); setStatus(null)
      }}>
        <option value="trace">Записи давления</option><option value="report">PDF-отчёт ГДИ</option><option value="gis-report">Отчёт ГИС (PDF или Word)</option><option value="las">Кривые LAS</option>
      </select></label>
      <label className="field">{kind === 'trace' ? 'Файлы записей' : 'Файл'} <input key={kind} type="file"
        accept={kind === 'trace' ? '.txt,.csv,.tsv,.xls,.xlsx' : kind === 'las' ? '.las' : undefined}
        multiple={kind === 'trace'} disabled={busy} onChange={e => {
          setFiles(Array.from(e.target.files ?? [])); setReview(null); setStatus(null)
        }} /></label>
    </div>
    <details>
      <summary>Форматы файлов и примеры</summary>
      <ul>
        <li><b>Давление НКТ.</b> TXT прибора с табуляцией, например <code>313уст.txt</code>. Колонки <code>ДатаВремя, Давление, Температура</code>, далее строки с обозначениями, единицами и данными прибора. Пример времени <code>09.12.2026 08:39:27</code>.</li>
        <li><b>Затрубное давление.</b> TXT с табуляцией, например <code>313затр.txt</code>. Колонки <code>D:Дата, M:Время, P:Давление, кгс/см2</code>. Примеры <code>09.12.26</code>, <code>09:42:50:000</code>, <code>0,073</code>. Для обоих TXT подходят Windows-1251 и UTF-8.</li>
        <li><b>Универсальная запись.</b> CSV, TXT, TSV, XLS, XLSX с <code>pressure</code> и <code>time</code> (UTC или с поясом) либо <code>elapsed_s</code> с заданным началом UTC. Дополнительно <code>temperature_c</code>, <code>q_thousand_m3_day</code>, <code>choke_pct</code>, <code>regime</code>.</li>
        <li><b>Отчёт ГДИ.</b> PDF, в том числе без расширения. Скан обрабатывает локальный комплект «Распознавание». Файлы из архива сначала распакуйте.</li>
        <li><b>Отчёт ГИС.</b> PDF, DOC или DOCX с номером скважины и датой исследования. Сканы PDF читаются через локальное OCR.</li>
        <li><b>Кривые ГИС.</b> LAS 2.0 ASCII с глубиной в метрах или футах.</li>
      </ul>
    </details>
    <form className="toolbar" onSubmit={e => { e.preventDefault(); void submit() }}>
      {!isReport && <label className="field">Скважина <input value={destination}
        onChange={e => setTarget(e.target.value)} required maxLength={80} /></label>}
      {kind === 'trace' && <>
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
      {canOcr && <label><input type="checkbox" checked={ocr} onChange={e => {
        setOcr(e.target.checked); setReview(null)
      }} /> Распознать весь PDF с помощью OCR</label>}
      <button className="primary" type="submit"
        disabled={busy || !files.length || (!isReport && !destination.trim()) || (kind === 'trace' && !reference)}>
        {busy ? 'Обработка…' : isReport ? 'Проверить отчёт' : 'Загрузить записи в проект'}
      </button>
    </form>
    {status && <p className={'note ' + (status.ok ? 'info' : 'warning')} role="status">{status.message}</p>}
    {review && <section>
      <h3>{review.name} · скв. {review.well} · {review.started.replace('T', ' ')}</h3>
      <p>{review.source} · {review.method || 'метод не указан'} · строк для БД: {review.database_rows}.</p>
      {review.known && <p>Этот файл уже прикреплён к проекту.</p>}
      {review.duplicate && <p>{isGis ? 'Данные за эти даты уже есть в соответствующих таблицах ГИС. Можно сохранить сам отчёт.'
        : 'В БД уже есть это исследование или запись за эту дату без времени начала. Можно сохранить сам отчёт.'}</p>}
      {review.counts && review.counts.length > 0 && <table>
        <thead><tr><th>Таблица ГИС</th><th>Распознано строк</th><th>Будет добавлено</th></tr></thead>
        <tbody>{review.counts.map(row => <tr key={row.label}><td>{row.label}</td><td>{row.extracted}</td><td>{row.added}</td></tr>)}</tbody>
      </table>}
      {review.issues.length > 0 && <details open>
        <summary>Замечания к распознанным данным</summary>
        <ul>{review.issues.map(([field, issue], i) => <li key={i}>{field} — {issue}</li>)}</ul>
      </details>}
      {review.comparisons.length > 0 && <details open><summary>Сверка с данными Газового Атласа</summary>
        <table><thead><tr>{['Параметр', 'Отчёт', 'Проект', 'Единица', 'Источник', 'Результат'].map(c => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>{review.comparisons.map((row, i) => <tr key={i}>
            {[row.parameter, row.report, row.project, row.unit, row.source, row.status].map((cell, j) => <td key={j}>{valueText(cell)}</td>)}
          </tr>)}</tbody></table>
      </details>}
      <details><summary>Распознанные таблицы и текст</summary>
        <table><thead><tr>{['Раздел', 'Параметр', 'Строка или режим', 'Единица', 'Значение'].map(c => <th key={c}>{c}</th>)}</tr></thead>
          <tbody>{review.fields.map((row, i) => <tr key={i}>
            <td>{row.section}</td><td>{row.label}</td><td>{row.row}</td><td>{row.unit}</td><td>{row.value}</td>
          </tr>)}</tbody></table>
        {review.pages.map((page, i) => <details key={i}><summary>Страница {i + 1}</summary><pre>{page}</pre></details>)}
      </details>
      {view !== 'import' && (review.diameter_mm != null || review.formation_temperature != null) &&
        <label><input type="checkbox" checked={useReportParams} disabled={busy} onChange={e => setUseReportParams(e.target.checked)} />
          {' '}Подставить распознанный диаметр НКТ в пересчёт давления и пластовую температуру в КВД, где они указаны</label>}
      {view !== 'import' && review.pvt_input &&
        <label><input type="checkbox" checked={useModelPvt} disabled={busy} onChange={e => setUseModelPvt(e.target.checked)} />
          {' '}Подставить таблицу PVZG из {review.pvt_input.source} в КВД ({review.pvt_input.temperature} °C)</label>}
      <div className="toolbar">
        <button type="button" onClick={() => void save(false)} disabled={busy || review.known}>Сохранить отчёт</button>
        {!review.duplicate && review.database_rows > 0 && <button className="primary" type="button" disabled={busy}
          onClick={() => void save(true)}>{isGis ? 'Сохранить отчёт и добавить данные ГИС' : 'Сохранить отчёт и добавить исследование в БД'}</button>}
      </div>
    </section>}
  </section>
}
