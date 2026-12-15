import { useEffect, useRef, useState } from 'react'
import { pref, usePref } from './chartPrefs'
import { api } from './api'
import { Icon, type IconName } from './Icon'
import { areaTitle, labelOf, navigationGroups, type Section } from './navigation'

const icons: Record<string, IconName> = {
  'Обзор объекта': 'home', 'Данные': 'database', 'Эксплуатация': 'trend', 'Давления и уровни': 'pressure',
  'Исследования': 'study', 'Фонд и состояние скважин': 'wells', 'Моделирование': 'layers',
  'Авторский надзор': 'check', 'Графики и отчёты': 'report', 'Параметры': 'settings',
}
const readIds = (raw: string) => {
  const ids = JSON.parse(raw)
  return Array.isArray(ids) ? ids.filter(v => typeof v === 'string') : []
}
const pinned = pref<string[]>('atlas.navigation.pinned', [], readIds)
const recent = pref<string[]>('atlas.navigation.recent', [], readIds)

export function TaskMenu({ sections, current }: { sections: Section[]; current?: string }) {
  const groups = navigationGroups(sections)
  const favorites = usePref(pinned)
  const history = usePref(recent)
  const active = sections.find(s => s.id === current)
  const selected = active && areaTitle(active)
  const [expanded, setExpanded] = useState(selected)
  const [maps, setMaps] = useState('')
  useEffect(() => {
    api.appLinks().then(({ maps_url }) => { if (/^https?:\/\//i.test(maps_url)) setMaps(maps_url) }).catch(() => {})
  }, [])
  const root = useRef<HTMLElement>(null)
  useEffect(() => {
    setExpanded(selected)
    if (current && selected && recent.get()[0] !== current) {
      recent.set([current, ...recent.get().filter(id => id !== current)].slice(0, 8))
    }
  }, [selected, current])
  useEffect(() => {
    const nav = root.current
    const selectedLink = nav?.querySelector<HTMLElement>('a[aria-current]')
    if (!nav || !selectedLink) return
    const delta = selectedLink.getBoundingClientRect().top - nav.getBoundingClientRect().top
    if (delta < 0 || delta + selectedLink.offsetHeight > nav.clientHeight)
      nav.scrollTop += delta - nav.clientHeight / 2
  }, [expanded, current])

  const renderGroup = (name: string, items: Section[], shortcut = false) => {
    if (!items.length) return null
    const open = expanded === name
    if (name === 'Обзор объекта' && items.length === 1 && items[0].id === 'overview')
      return <a className="task-group" key={name} href="#/overview" aria-current={current === 'overview' ? 'page' : undefined}><Icon name="home" />{name}</a>
    return <section key={name}>
      <button type="button" className={'task-group' + (selected === name ? ' selected' : '')}
        aria-expanded={open} onClick={() => setExpanded(open ? undefined : name)}>
        <Icon name={shortcut ? 'star' : icons[name] ?? 'menu'} />
        <span>{name}</span><Icon name={open ? 'chevron-down' : 'chevron-right'} />
      </button>
      {open && <ul>{items.map(s => {
        const saved = favorites.includes(s.id)
        return <li key={s.id}>
          <a href={'#/' + s.id} aria-current={s.id === current ? 'page' : undefined}
            title={s.title + (s.missing ? ' · требуется загрузка данных' : '')}>
            {labelOf(s)}{s.missing && <small>Нужны данные</small>}
          </a>
          <button type="button" className="pin-task" aria-pressed={saved}
            title={(saved ? 'Убрать из избранного · ' : 'В избранное · ') + s.title}
            onClick={() => pinned.set(saved ? favorites.filter(id => id !== s.id) : [...favorites, s.id])}><Icon name="star" /></button>
        </li>
      })}</ul>}
    </section>
  }
  const shortcuts = [...new Set([...favorites, ...history.slice(0, 5)])].flatMap(id => sections.find(s => s.id === id) ?? [])
  return <nav ref={root} className="task-nav" aria-label="Разделы">
    {groups.map(([name, items]) => renderGroup(name, items))}
    {maps && <a className="task-group" href={maps} target="_blank" rel="noopener" title="Открыть Карты в отдельном окне">
      <Icon name="layers" />Карты ↗</a>}
    {renderGroup('Избранное и недавние', shortcuts, true)}
  </nav>
}
