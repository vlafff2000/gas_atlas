import test from 'node:test'
import assert from 'node:assert/strict'
import { contrastRatio, readableChartColor } from '../src/chartContrast.ts'

const dark = '#172025'

test('тёмные и вручную заданные цвета видны на тёмном фоне', () => {
  for (const original of ['#000000', '#0000ff', '#101080', '#4a3aa7', '#006000', '#8a001a', '#123', 'navy', 'rgb(0, 0, 120)']) {
    const shown = readableChartColor(original, dark, true)
    assert.ok((contrastRatio(shown, dark) ?? 0) >= 3.2, `${original} → ${shown}`)
  }
})

test('контрастные цвета и все цвета светлой темы остаются без изменений', () => {
  assert.equal(readableChartColor('#f2b733', dark, true), '#f2b733')
  for (const color of ['#0000ff', '#000000', '#123456', 'red']) {
    assert.equal(readableChartColor(color, '#ffffff', false), color)
    assert.equal(readableChartColor(color, dark, false), color)
  }
})

test('учитывается вручную заданный фон области построения', () => {
  assert.ok((contrastRatio(readableChartColor('#ffffff', '#ffffff', true), '#ffffff') ?? 0) >= 3.2)
  assert.ok((contrastRatio(readableChartColor('#081018', '#081018', true), '#081018') ?? 0) >= 3.2)
})

test('разные оттенки не становятся одинаковым серым цветом', () => {
  const colors = ['#000080', '#800000', '#006000'].map(c => readableChartColor(c, dark, true))
  assert.equal(new Set(colors).size, 3)
})
