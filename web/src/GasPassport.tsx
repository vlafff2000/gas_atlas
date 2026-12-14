import { useState } from 'react'
import { api } from './api'

export function GasPassport({ project, apply }: { project: string; apply: (value: number) => void }) {
  const [file, setFile] = useState<File>()
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [review, setReview] = useState<Awaited<ReturnType<typeof api.gasPassport>>>()
  async function inspect() {
    if (!file || busy) return
    setBusy(true); setReview(undefined); setStatus('')
    try { setReview(await api.gasPassport(project, file, password)) }
    catch (e) { setStatus((e as Error).message) }
    finally { setPassword(''); setBusy(false) }
  }
  return <details className="study-import">
    <summary>Паспорт качества газа · PDF или ZIP</summary>
    <div className="toolbar">
      <input type="file" accept=".pdf,.zip" disabled={busy} onChange={e => {
        setFile(e.target.files?.[0]); setReview(undefined); setStatus(''); setPassword('')
      }}/>
      {file?.name.toLowerCase().endsWith('.zip') && <input type="password" autoComplete="off" disabled={busy}
        placeholder="Пароль ZIP" value={password} onChange={e => setPassword(e.target.value)}/>}
      <button type="button" disabled={!file || busy} onClick={inspect}>{busy ? 'Распознавание…' : 'Прочитать паспорт'}</button>
    </div>
    {review && <>
      <p>Проверьте результат OCR ({review.source}) · {review.density} кг/м³ при 20 °C и 101,325 кПа · по воздуху {review.gravity}</p>
      <p>{Object.entries(review.composition).map(([name, v]) => name + ' ' + v + ' %').join(' · ') ||
        'Состав не подтверждён. Сверьте плотность с оригиналом.'}</p>
      <button type="button" onClick={() => { apply(review.gravity); setStatus('Плотность применена. Укажите Z и температуру столба отдельно.') }}>Применить плотность</button>
    </>}
    {status && <p role="status">{status}</p>}
  </details>
}
