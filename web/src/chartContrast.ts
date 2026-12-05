/** Контраст цветов графика на экране. Цвета данных и настройки проекта не изменяются. */
type RGB = [number, number, number]
const NAMED: Record<string, string> = { black: '#000000', white: '#ffffff', red: '#ff0000', blue: '#0000ff', green: '#008000',
  navy: '#000080', purple: '#800080', orange: '#ffa500', yellow: '#ffff00', gray: '#808080', grey: '#808080',
  cyan: '#00ffff', magenta: '#ff00ff', lime: '#00ff00', teal: '#008080', maroon: '#800000', olive: '#808000' }

function rgb(value: string): RGB | null {
  const color = NAMED[value.trim().toLowerCase()] ?? value.trim()
  let m = /^#([\da-f]{3})$/i.exec(color)
  if (m) return [...m[1]].map(c => parseInt(c + c, 16)) as RGB
  m = /^#([\da-f]{6})$/i.exec(color)
  if (m) return [0, 2, 4].map(i => parseInt(m![1].slice(i, i + 2), 16)) as RGB
  const v = /^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$/i.exec(color)
  if (!v) return null
  const result = v.slice(1).map(Number)
  return result.every(n => n <= 255) ? result as RGB : null
}

function luminance(c: RGB): number {
  const linear = c.map(n => { const x = n / 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4 })
  return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2]
}

export function contrastRatio(a: string, b: string): number | null {
  const x = rgb(a), y = rgb(b)
  if (!x || !y) return null
  const l = [luminance(x), luminance(y)].sort((u, v) => u - v)
  return (l[1] + .05) / (l[0] + .05)
}

function toHsl([r0, g0, b0]: RGB): [number, number, number] {
  const r = r0 / 255, g = g0 / 255, b = b0 / 255
  const hi = Math.max(r, g, b), lo = Math.min(r, g, b), d = hi - lo, l = (hi + lo) / 2
  if (!d) return [0, 0, l]
  const s = d / (1 - Math.abs(2 * l - 1))
  const h = hi === r ? ((g - b) / d + 6) % 6 : hi === g ? (b - r) / d + 2 : (r - g) / d + 4
  return [h / 6, s, l]
}

function fromHsl(h: number, s: number, l: number): RGB {
  const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs((h * 6) % 2 - 1)), m = l - c / 2
  const n = Math.floor(h * 6) % 6
  const [r, g, b] = n === 0 ? [c, x, 0] : n === 1 ? [x, c, 0] : n === 2 ? [0, c, x] : n === 3 ? [0, x, c] : n === 4 ? [x, 0, c] : [c, 0, x]
  return [r, g, b].map(v => Math.round((v + m) * 255)) as RGB
}
const hex = (c: RGB) => '#' + c.map(v => v.toString(16).padStart(2, '0')).join('')
const cache = new Map<string, string>()

/** Минимально меняем светлоту, сохраняя тон и насыщенность; в светлой теме всегда возвращаем исходный цвет. */
export function readableChartColor(color: string, background: string, dark: boolean, minimum = 3.2): string {
  if (!dark) return color
  const key = `${color}\u0000${background}\u0000${minimum}`
  const cached = cache.get(key)
  if (cached !== undefined) return cached
  const fg = rgb(color), bg = rgb(background)
  if (!fg || !bg || (contrastRatio(color, background) ?? 0) >= minimum) return color
  const [h, s, light] = toHsl(fg)
  const lighter = (contrastRatio('#ffffff', background) ?? 0) >= (contrastRatio('#000000', background) ?? 0)
  let low = 0, high = 1
  for (let i = 0; i < 16; i++) {
    const t = (low + high) / 2, l = light + ((lighter ? 1 : 0) - light) * t
    if ((contrastRatio(hex(fromHsl(h, s, l)), background) ?? 0) >= minimum) high = t
    else low = t
  }
  const result = hex(fromHsl(h, s, light + ((lighter ? 1 : 0) - light) * high))
  if (cache.size >= 2048) cache.clear()
  cache.set(key, result)
  return result
}
