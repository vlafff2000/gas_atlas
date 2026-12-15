import { test } from 'node:test'
import assert from 'node:assert/strict'
import { matchTerms, neighboring, pageOf, transferredChart } from '../src/workflow.ts'

test('Поиск по названию, сезону и номеру скважины без совпадений по части номера', () => {
  const match = matchTerms('31 обЪем 2026')
  assert.ok(match('Объём отбора · №31 · 2025–2026'))
  assert.ok(!match('Объём отбора · №131 · 2025–2026'))
  assert.ok(matchTerms('кгс/см2 давл')('Давление, кгс/см²'))
  assert.ok(matchTerms('  ')('Ряд 1'))
})
test('Следующий и предыдущий график, переход на другую страницу', () => {
  const items = ['А','Б','В']
  assert.equal(neighboring(items, -1, 1), undefined)
  assert.equal(neighboring(items, 0, -1), undefined)
  assert.equal(neighboring(items, 2, 1), undefined)
  assert.equal(neighboring(items, 1, -1), 'А')
  assert.equal(neighboring(items, 1, 1), 'В')
  assert.deepEqual([0,5,6,40].map(i => pageOf(i, 6)), [1,1,2,7])
})

test('Переход из модуля в экспорт выбирает вид и идентификатор графика', () => {
  const charts = [{ id: '::plot' }, { id: 'view=pressure::plot' }, { id: 'view=level::plot' }, {id: '::a::b'}]
  assert.equal(transferredChart(charts, 'plot', { view: 'level' }), charts[2])
  assert.equal(transferredChart(charts, 'plot', {}), charts[0])
  assert.equal(transferredChart(charts, 'a::b', {}), charts[3])
  assert.equal(transferredChart(charts, 'b', {}), undefined)
})
