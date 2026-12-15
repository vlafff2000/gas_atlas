import test from 'node:test'
import assert from 'node:assert/strict'
import { hasSource, navigationGroups, taskSearch } from '../src/navigation.ts'

const sections = [
  { id: 'response', title: 'Графики реагирования', group: 'Контроль горизонтов' },
  { id: 'gdi', title: 'Газодинамические исследования', group: 'Исследования скважин' },
  { id: 'gis', title: 'ГИС и ГВК: динамика', group: 'Исследования скважин' },
  { id: 'research', title: 'Рабочее место ГИС и ГДИ', group: 'Исследования скважин' },
  { id: '@import', title: 'Импорт данных', group: 'Данные' },
  { id: '@import/research/guide/gdi_report', title: 'Загрузить · ГДИ: отчёт исследования', hint: 'PDF', group: 'Импорт данных' },
  { id: '@export', title: 'Экспорт', group: 'Документы и настройки' },
  { id: 'future', title: 'Будущий модуль', group: 'Новый раздел' },
  { id: 'extra', title: 'Ещё один модуль', group: 'Данные' },
]
test('Меню не теряет и не дублирует модули, включая новые и неполные группы', () => {
  for (const list of [sections, sections.slice(1,5), sections.slice(6), []]) {
    const ids = navigationGroups(list).flatMap(([,items]) => items.map(s => s.id))
    assert.deepEqual(ids.sort(), list.map(s => s.id).sort())
  }
})
test('Поиск по задаче, старым названиям и предметным терминам', () => {
  const search = taskSearch(sections)
  for (const [q, id] of [
    ['уровень жидкости', 'response'], ['контроль горизонтов', 'response'], ['реагир', 'response'],
    ['где избыточное давление', 'response'], ['ГВК', 'gis'], ['газоводяной контакт', 'gis'],
    ['кривая восстановления давления', 'research'], ['газодинамические исследования', 'gdi'],
    ['как загрузить БД давлений','@import'], ['загрузить отчет ГДИ PDF','@import/research/guide/gdi_report'],
    ['как выгрузить график в ворд', '@export'], ['Экспорт в эксель','@export'],
    ['БУДУЩИЙ МОДУЛЬ','future'], ['еще один', 'extra'],
  ]) assert.equal(search(q)[0]?.id, id, q)
  assert.deepEqual(search('  '), sections.filter(s => !s.id.includes('/guide/')))
  assert.deepEqual(taskSearch(sections.slice(1))('реагирование'), [])
})
test('Для реагирования достаточно таблицы замеров, кроссплот требует отдельного источника', () => {
  const tables = { pressure_survey: 12, response: 0 }
  assert.equal(hasSource(tables, 'response'), true)
  assert.equal(hasSource(tables, 'pressure_match'), false)
  assert.equal(hasSource({}, 'response'), false)
})
