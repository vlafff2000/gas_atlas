// Справка «Форматы данных»: вкладки по модулям, тексты — в helpTexts.ts.
import { useEffect, useState } from 'react'
import { api, type ModuleSpec } from './api'
import { importApi } from './api_import'
import { ATLAS_DATA, COMPANION_DATA, MODULE_INPUTS, type DataGuide } from './dataHelp'
import { HELP_TABS, type HelpBlock } from './helpTexts'
import './help.css'
import { sourceLink } from './SourceGuide'

function Block({ b }: { b: HelpBlock }) {
  return (
    <section className="help-block">
      {b.h && <h3>{b.h}</h3>}
      {b.p && <p>{b.p}</p>}
      {b.list && <ul>{b.list.map((t, i) => <li key={i}>{t}</li>)}</ul>}
      {b.table && (
        <div className="help-table">
          <table>
            <thead><tr>{b.table.head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
            <tbody>{b.table.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
      {b.example && (
        <div className="help-table example">
          <table>
            <thead><tr>{b.example.head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
            <tbody>{b.example.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
          </table>
          {b.example.note && <p className="help-note">{b.example.note}</p>}
        </div>
      )}
      {b.warn && <div className="note warning">{b.warn}</div>}
    </section>
  )
}

const CATALOG = [...ATLAS_DATA, ...COMPANION_DATA]
const APPS = [...new Set(CATALOG.map(d => d.app))]
const ATLAS = APPS[0]
const DETAILS = HELP_TABS.filter(t => t.id !== 'other')
const normalize = (s: string) => s.toLocaleLowerCase('ru').replace(/ё/g, 'е').replace(/[^\p{L}\p{N}]+/gu, ' ').trim()

type GuideModule = Pick<ModuleSpec, 'id' | 'title'> & Partial<Pick<ModuleSpec, 'needs' | 'optional' | 'params' | 'description'>>

const EXTRA_MODULES: GuideModule[] = [
  { id: '@passport', title: 'Паспорт скважины' },
  { id: '@import', title: 'Импорт данных и источники' },
  { id: '@export', title: 'Экспорт графиков, семейств и Word' },
  { id: '@settings', title: 'Настройки объекта' },
  { id: '@projects', title: 'Проекты и резервные копии' },
  { id: '@funds', title: 'Фонды скважин' },
]

function Guide({ item, expanded, onError }: { item: DataGuide; expanded: boolean; onError: (message: string) => void }) {
  return <details className="help-entry" open={expanded || undefined}>
    <summary><strong>{item.title}</strong><span>{item.format}</span></summary>
    <div className="help-entry-body">
      <dl><dt>Где загрузить</dt><dd>{item.where}</dd></dl>
      <ul>{item.details.map((text, i) => <li key={i}>{text}</li>)}</ul>
      <div className="help-actions">
        {item.href && <a href={sourceLink(item)}>Перейти к загрузке</a>}
        {item.help && <a href={'#/@help/' + item.help}>Колонки и примеры</a>}
        {item.templates?.map(name => <button key={name} type="button" className="quiet"
          onClick={() => importApi.template(name).catch(e => onError((e as Error).message))}>{name}</button>)}
      </div>
    </div>
  </details>
}

export function HelpPage({ tab }: { tab: string }) {
  const selectedData = CATALOG.find(item => tab === 'data-' + item.id)
  const manual = DETAILS.find(t => t.id === (tab === 'other' ? 'general' : tab))
  const [app, setApp] = useState(selectedData?.app ?? '')
  const [query, setQuery] = useState(selectedData?.title ?? '')
  const [byModule, setByModule] = useState(false)
  const [modules, setModules] = useState<ModuleSpec[]>([])
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    api.modules().then(items => { if (active) setModules(items) })
      .catch(() => { if (active) setError('Не удалось получить список модулей. Справочник по данным доступен.') })
    return () => { active = false }
  }, [])

  const moduleEntries = [...modules, ...EXTRA_MODULES].map(module => {
    const required = module.needs ?? []
    const optional = module.optional ?? []
    const ids = new Set([...required, ...optional, ...(MODULE_INPUTS[module.id] ?? [])])
    return { module, required, items: ATLAS_DATA.filter(d => ids.has(d.id)) }
  })
  const words = normalize(query).split(' ').filter(Boolean)
  const matches = (s: string) => {
    const haystack = normalize(s)
    return words.every(w => haystack.includes(w))
  }
  const visible = CATALOG.filter(item => (!app || item.app === app) && matches([
    item.title, item.app, item.format, item.where, ...item.details,
    ...moduleEntries.filter(m => m.items.includes(item)).map(m => m.module.title),
  ].join(' ')))
  const matchingModules = moduleEntries.filter(({ module, items }) => matches([
    module.title, module.description ?? '', ...items.map(d => d.title),
  ].join(' ')))

  return <div className="help">
    <header className="module-title"><div>
      <h1>Справка: форматы данных</h1>
      <p className="lede">Найдите нужные данные или модуль. В карточке указаны подходящие файлы, место загрузки и шаблоны.</p>
    </div></header>
    <nav className="help-actions" aria-label="Справочные разделы">
      <a href="#/@help">Справочник</a>
      <a href="#/@help/general">Общие правила импорта</a>
      <a href="#/@help/projects">Перенос проекта</a>
    </nav>
    {error && <div role="alert" className="note warning">{error}</div>}
    {manual ? <>
      <label className="field help-manual-select">Форматы и примеры таблиц
        <select aria-label="Форматы и примеры таблиц" value={manual.id} onChange={e => { location.hash = '#/@help/' + e.target.value }}>
          {DETAILS.map(t => <option key={t.id} value={t.id}>{t.title}</option>)}
        </select>
      </label>
      <div className="help-body"><p className="lede">{manual.lede}</p>
        {manual.blocks.map((b, i) => <Block key={i} b={b} />)}
      </div>
    </> : <>
      <div className="help-controls panel">
        <label className="field">Поиск
          <input type="search" value={query} onChange={e => setQuery(e.target.value)}
            placeholder="Например, паспорт, LAS, техкарта" />
        </label>
        <label className="field">Программа
          <select aria-label="Программа" value={app} onChange={e => { setApp(e.target.value); setByModule(false) }}>
            <option value="">Все программы</option>
            {APPS.map(name => <option key={name}>{name}</option>)}
          </select>
        </label>
        <label className="field">Показать
          <select aria-label="Показать" value={byModule ? 'modules' : 'data'} onChange={e => {
            const showModules = e.target.value === 'modules'
            setByModule(showModules)
            if (showModules) setApp(ATLAS)
          }}>
            <option value="data">Данные и форматы</option>
            <option value="modules">По модулям Атласа</option>
          </select>
        </label>
      </div>
      <p className="muted" aria-live="polite">Найдено {byModule ? matchingModules.length : visible.length}</p>
      {byModule ? matchingModules.map(({ module, items, required }) =>
        <details className="help-entry" key={module.id}>
          <summary><strong>{module.title}</strong><span>{items.length ? `Наборов: ${items.length}` : 'Данные проекта'}</span></summary>
          <div className="help-entry-body">
            {items.length > 0 ? <ul>{items.map(item => <li key={item.id}>
              <a href={'#/@help/data-' + item.id}>{item.title}</a>
              {required.includes(item.id) && ' · основной источник'}
            </li>)}</ul> : <p>Раздел использует данные открытого проекта или настройки пользователя.</p>}
            {module.params?.filter(p => p.kind === 'file').map(p =>
              <p key={p.name}><strong>{p.label}</strong> · {p.extensions || 'по формату, указанному в модуле'}. {p.help}</p>)}
            <a href={'#/' + module.id}>Открыть модуль</a>
          </div>
        </details>) : APPS.map(name => {
          const items = visible.filter(item => item.app === name)
          if (!items.length) return null
          return <section className="help-program" key={name}>
            <h2>{name}</h2>
            {items.map(item => <Guide key={item.id} item={item} expanded={selectedData?.id === item.id} onError={setError} />)}
          </section>
        })}
      {(byModule ? matchingModules.length : visible.length) === 0 &&
        <p>Совпадений нет. Измените запрос или выберите другую программу.</p>}
    </>}
  </div>
}
