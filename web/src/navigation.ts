export interface Section { id: string; title: string; group: string; hint?: string; missing?: boolean }

// Сервер объединяет замеры из БД давлений с таблицей реагирования при открытии проекта.
export function hasSource(tables: Record<string, number>, id: string) {
  return tables[id] > 0 || (id === 'response' && tables.pressure_survey > 0)
}

// Только порядок и названия в компактном меню. Состав и доступность определяет реестр проекта.
const areas = [
  ['Обзор объекта', 'overview'],
  ['Данные', '@import', 'quality', 'exclusions', 'filter_history', '@help'],
  ['Эксплуатация', 'production', 'wells', 'seasonal', 'seasonal_groups', 'gas_accounting', 'plan_fact', 'withdrawal-planning', 'histograms', 'water', 'elpro_compare'],
  ['Давления и уровни', 'response', 'injection-decline', 'pressure'],
  ['Исследования', 'research', 'gdi', 'gdi_trend', 'gdi_limits', 'gdi_summary', 'gdi_due', 'gis', 'ggh'],
  ['Фонд и состояние скважин', '@passport', '@funds', 'groups', 'fund', 'fund_hist', 'production_lab', 'well_integrity', 'krs_report', 'krs_status', 'repair_effect'],
  ['Моделирование', 'balance-model', 'balance-comparison'],
  ['Авторский надзор', 'an_report', 'an_revision', 'an_wf_table'],
  ['Графики и отчёты', 'builder', '@export'],
  ['Параметры', '@projects', '@settings'],
]
const areaOf = new Map(areas.flatMap(([label, ...ids]) => ids.map(id => [id, label] as const)))
const labels: Record<string, string> = {
  overview: 'Обзор объекта', '@help': 'Форматы данных', response: 'Реагирование скважин',
  'injection-decline': 'Спад в конце закачки', pressure: 'Кроссплот факта и ГДМ',
  production: 'Производительность', seasonal_groups: 'Показатели по группам', histograms: 'Гистограммы эксплуатации',
  gas_accounting: 'Суточный учёт газа и воды', elpro_compare: 'ЭЛПРО и расходы',
  research: 'ГИС и ГДИ · интерпретация', gdi: 'ГДИ · индикаторные диаграммы', gdi_limits: 'ГДИ · пределы режима',
  gdi_summary: 'ГДИ · итоги сезона и КРС', gdi_due: 'Продуктивность и план ГДИ',
  well_integrity: 'Дефекты и МКД/МКП', krs_report: 'КРС · проведённые ремонты', krs_status: 'КРС · приоритет ремонта',
  'balance-comparison': 'Факт и технологический режим', '@export': 'Экспорт графиков и таблиц',
  an_report: 'Итоги сезона', an_revision: 'Вынос песка по ревизии КРУ', an_wf_table: 'ВФ по скважинам · 1.6',
}
export const labelOf = (s: Section) => labels[s.id] ?? s.title
export const areaTitle = (s: Section) => areaOf.get(s.id) ?? s.group

export function navigationGroups(sections: Section[]) {
  const available = new Map(sections.map(s => [s.id, s]))
  const groups = new Map<string, Section[]>()
  for (const [label, ...ids] of areas) {
    groups.set(label, ids.flatMap(id => available.get(id) ?? []))
  }
  // Новый модуль автоматически попадает в родную группу.
  for (const s of sections) if (!areaOf.has(s.id)) {
    if (!groups.has(s.group)) groups.set(s.group, [])
    groups.get(s.group)!.push(s)
  }
  return [...groups].filter(([, items]) => items.length)
}

const terms: Record<string, string> = {
  гди: 'газодинамические исследования', гис: 'геофизические исследования', гвк: 'газоводяной контакт',
  квд: 'кривая восстановления давления', крс: 'капитальный ремонт скважин', гдм: 'гидродинамическая модель',
  мкд: 'межколонное давление', ризб: 'избыточное давление', руст: 'устьевое давление', ггх: 'газогидрохимия',
  вф: 'водный фактор', pdf: 'пдф', excel: 'эксель xlsx xls', импорт: 'загрузка загрузить подгрузить добавить файл', экспорт: 'выгрузить выгрузка сохранить скачать',
}
const synonyms: Record<string, string> = {
  '@import': 'таблица Excel xls xlsx эксель csv БД давлений ГДИ ГИС ГГХ расходы газа',
  '@import/research/guide/gdi_trace': 'манометр давление трубное затрубное',
  '@import/pressure/guide/pressure_match': 'кроссплот давления факт модель',
  '@help': 'требования шаблон пример как подготовить файл',
  '@export': 'график таблица отчет PDF пдф PNG Word ворд docx Excel эксель xlsx пакетная выгрузка',
  research: 'КВД манометр затрубное давление', response: 'ризб руст пластовое давление уровень жидкости',
  '@passport': 'конструкция скважины паспорт', builder: 'любой график',
}
const stop = new Set('и на по в о для с из к как где мне нужно найти посмотреть открыть построить'.split(' '))
const normalize = (s: string) => s.toLowerCase().replace(/ё/g, 'е')
const words = (s: string) => normalize(s).match(/[а-яa-z0-9]+/g) ?? []
const stem = (word: string) => word.length < 5 ? word : word.replace(/(иями|ами|ями|ого|ых|их|ому|ыми|ими|иям|иях|ием|ий|ие|ия|ию|ый|ая|ой|ую|ые|ов|ей|ом|ах|ам|ях|а|ы|я|и|е|у)$/, '')
function expand(text: string) {
  const tokens = words(text)
  return new Set(tokens.flatMap(t => [t, ...words(Object.hasOwn(terms, t) ? terms[t] : '')]).map(stem))
}

export function taskSearch(sections: Section[]) {
  const index = sections.map(section => {
    const title = normalize(section.title + ' ' + labelOf(section))
    const context = [section.group, areaTitle(section), section.hint, synonyms[section.id]].join(' ')
    return { section, title, direct: new Set(words(title).map(stem)), related: expand(title),
      context: expand(context), all: title + ' ' + normalize(context) }
  })
  return (query: string) => {
    const phrase = normalize(query.trim())
    if (!phrase) return sections.filter(s => !s.id.includes('/guide/'))
    const keys = words(phrase).filter(t => !stop.has(t))
    const importing = keys.some(k => /^(загруз|импорт|подгруз|добав|файл)/.test(k))
    const results: { section: Section; score: number }[] = []
    for (const item of index) {
      if (item.section.id.includes('/guide/') && (!importing || keys.length < 2)) continue
      let score = item.title.startsWith(phrase) ? 20 : 0
      for (const key of keys.length ? keys : [phrase]) {
        const term = stem(key)
        if (item.direct.has(term)) score += 12
        else if (item.related.has(term)) score += 10
        else if (item.title.includes(key)) score += 7
        else if (item.context.has(term)) score += 4
        else if (item.all.includes(key)) score += 1
        else { score = 0; break }
      }
      if (score) results.push({ section: item.section, score })
    }
    return results.sort((a,b) => b.score - a.score).map(r => r.section)
  }
}
