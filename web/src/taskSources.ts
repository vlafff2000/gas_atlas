/** В реестре needs задаёт обязательные таблицы. Некоторые модули читают один из
 * нескольких вариантов из optional или отдельные файлы в собственной форме.
 * Это подсказки для выбора данных. Они не запрещают открыть или запустить модуль. */
interface Definition {
  id: string
  needs: string[]
}
const alternatives: Record<string, string[][]> = {
  response: [['response'], ['pressure_survey']],
  gdi_due: [['gdi'], ['production']],
  well_integrity: [['gis_annotations'], ['annulus']],
  krs_status: [['krs_priority'], ['krs_works']],
  water: [['water_factor'], ['production', 'water'], ['production', 'operations']],
  research: [['gdi'], ['gdi_trace'], ['gdi_report'], ['gis_report'], ['gis_las'], ['gis_packs']],
}
const filesInForm = new Set(['balance-model', 'balance-comparison', 'withdrawal-planning', 'an_revision'])

export function taskSources(spec: Definition, tables: Record<string, number>) {
  const paths = alternatives[spec.id] ?? (spec.needs.length ? [spec.needs] : [])
  const complete = paths.filter(path => path.every(id => tables[id] > 0))
  const missing = paths.length > 0 && !complete.length
  const files = filesInForm.has(spec.id)
  const status: 'missing' | 'files' | 'present' | 'general' = missing ? 'missing' : files ? 'files' : complete.length ? 'present' : 'general'
  return { paths, complete, missing, files, status }
}

export function usesImported(spec: Definition, tables: Record<string, number>, imported: string[]) {
  return taskSources(spec, tables).complete.some(path => path.some(id => imported.includes(id)))
}

const views: Record<string, string> = {
  gdi: 'gdi', gdi_trace: 'trace', gdi_report: 'reports', gis_report: 'reports', gis_las: 'las', gis_packs: 'gis',
}
export function taskLink(spec: Definition, tables: Record<string, number>, preferred?: string) {
  const link = '#/' + spec.id
  if (spec.id !== 'research') return link
  const source = preferred && tables[preferred] && views[preferred] ? preferred : taskSources(spec, tables).complete[0]?.[0]
  return source && views[source] ? link + '?view=' + views[source] : link
}
