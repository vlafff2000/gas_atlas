import test from 'node:test'
import assert from 'node:assert/strict'
import { applyDraft, readDraft, utcMs } from '../src/traceIntervals.ts'

const params = { view: 'trace', horner_confirm: true, trace_depth_recovery: true }
const start = utcMs('2026-03-01 10:00:00')
const modes = [{ name: 'Р1', start, end: start + 60000, q: '120,5' }]
const recovery = { start: start + 60000, end: start + 300000 }
const fit = { start: start + 70000, end: start + 210000 }

test('UTC, расходы и интервал подбора сохраняются при повторном открытии', () => {
  const saved = applyDraft(params, { modes, recovery, fit })
  assert.equal(saved.shut_in, '2026-03-01T10:01:00')
  assert.equal(saved.trace_rates, 'Р1;120.5')
  assert.equal(saved.horner_from_s, 10)
  assert.equal(saved.horner_to_s, 150)
  assert.equal(saved.horner_confirm, false)
  assert.equal(saved.trace_depth_recovery, false)
  const restored = readDraft(saved, { tables: [] }, recovery.end)
  assert.deepEqual(restored.fit, fit)
  assert.deepEqual(restored.recovery, recovery)
  assert.equal(restored.modes[0].q, '120.5')
})

test('пересечения, некорректный расход и подбор за границей КВД отклоняются', () => {
  assert.throws(() => applyDraft(params, { modes: [...modes, ...modes] }), /пересекаться/)
  assert.throws(() => applyDraft(params, { modes: [{ ...modes[0], q: '-2' }] }), /положительный/)
  assert.throws(() => applyDraft(params, { modes, recovery: { ...recovery, start } }), /пересекает КВД/)
  assert.throws(() => applyDraft(params, { modes, recovery, fit: { ...fit, start } }), /внутри КВД/)
})

test('разметка отдельной КВД не стирает расходы ГДИ', () => {
  const p = { ...params, view: 'buildup', trace_rates: 'Р1;123' }
  assert.equal(applyDraft(p, { modes: [], recovery }).trace_rates, p.trace_rates)
})
