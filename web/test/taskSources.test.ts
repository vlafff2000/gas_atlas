import { test } from 'node:test'
import assert from 'node:assert/strict'
import { taskLink, taskSources, usesImported } from '../src/taskSources.ts'

test('По умолчанию учитывается полный обязательный набор из реестра', () => {
  const spec = { id: 'plan_fact', needs: ['production','plan'] }
  assert.ok(taskSources(spec, { production: 2, plan: 0 }).missing)
  assert.ok(usesImported(spec, { production: 2, plan: 1 }, ['plan']))
  assert.ok(!usesImported(spec, { production: 2, plan: 1 }, ['gdi']))
  assert.equal(taskSources({id:'other',needs:[]},{}).status, 'general')
})
test('Отдельная БД давлений подходит для реагирования, но не для кроссплота', () => {
  const tables = { pressure_survey: 3 }
  assert.ok(usesImported({id:'response',needs:['response']}, tables, ['pressure_survey']))
  assert.ok(taskSources({id:'pressure',needs:['pressure_match']}, tables).missing)
})
test('Вынос воды требует полного варианта, а рекомендации связаны с текущим импортом', () => {
  const spec = { id: 'water', needs: [] }
  assert.ok(taskSources(spec, { water: 5 }).missing)
  assert.ok(taskSources(spec, { production: 3 }).missing)
  assert.ok(usesImported(spec, { production: 3, operations: 2 }, ['operations']))
  assert.ok(usesImported(spec, { water_factor: 8 }, ['water_factor']))
  assert.ok(!usesImported(spec, { water_factor: 8, production: 2 }, ['production']))
})
test('Альтернативные источники и книги, которые выбирают внутри модуля', () => {
  for (const [id, source] of [['gdi_due','production'],['well_integrity','annulus'],['well_integrity','gis_annotations'],
    ['krs_status','krs_works'],['research','gdi_trace']]) {
    const spec = { id, needs: [] }
    assert.ok(taskSources(spec, {}).missing)
    assert.equal(taskSources(spec, { [source]: 3 }).status, 'present')
  }
  const spec = {id: 'balance-comparison', needs:['gas_db']}
  assert.equal(taskSources(spec, {}).status, 'missing')
  assert.equal(taskSources(spec, {gas_db: 5}).status, 'files')
  assert.equal(taskSources({id:'an_revision',needs:[]},{}).status, 'files')
})

test('После загрузки манометра открывается запись, даже если в проекте уже есть база ГДИ', () => {
  const research = {id:'research', needs:[]}
  const tables = { gdi: 5, gdi_trace: 100 }
  assert.equal(taskLink(research, tables, 'gdi_trace'), '#/research?view=trace')
  assert.equal(taskLink(research, tables, 'gis_las'), '#/research?view=gdi')
  assert.equal(taskLink(research, {}), '#/research')
  assert.equal(taskLink({id:'gdi', needs:['gdi']}, tables), '#/gdi')
})
