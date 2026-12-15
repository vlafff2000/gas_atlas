export function searchable(value: string) {
  return value.replace(/№/g, ' ').normalize('NFKC').toLocaleLowerCase('ru').replace(/ё/g, 'е').replace(/[^a-zа-я0-9]+/g, ' ').trim()
}

// Все слова в любом порядке. Номер 31 не должен совпадать со скважиной 131.
export function matchTerms(query: string) {
  const words = searchable(query).split(' ').filter(Boolean)
  return (value: string) => {
    if (!words.length) return true
    const text = searchable(value)
    return words.every(w => /^\d+$/.test(w) ? text.split(' ').includes(w) : text.includes(w))
  }
}

export function neighboring<T>(items: T[], index: number, step: number) {
  return index < 0 ? undefined : items[index + step]
}

export function pageOf(index: number, size: number) {
  return Math.floor(index / size) + 1
}

// В «Любом графике» идентификатор состоит из выбранного вида и исходного id.
export function transferredChart<T extends { id: string }>(charts: T[], id: string, params: Record<string, unknown>) {
  const candidates = charts.filter(c => c.id.slice(c.id.indexOf('::') + 2) === id && c.id.includes('::'))
  if (candidates.length === 1) return candidates[0]
  const matched = candidates.filter(c => {
    const key = c.id.split('::')[0]
    return key && key.split('&').every(pair => {
      const [name, value] = pair.split('=')
      return String(params[name]) === value
    })
  })
  return matched.sort((a,b) => b.id.split('&').length - a.id.split('&').length)[0] ?? candidates.find(c => c.id === '::' + id)
}
