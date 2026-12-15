import { useState } from 'react'
import { pref, usePref } from './chartPrefs'
import type { ModuleSpec, Project } from './api'
import { ATLAS_DATA, MODULE_INPUTS } from './dataHelp'
import { areaTitle, labelOf, navigationGroups, taskSearch, type Section } from './navigation'
import { FileRequirements, sourceLink } from './SourceGuide'
import { taskLink, taskSources } from './taskSources'

const folded = pref('atlas.overview.folded', false)
const guides = new Map(ATLAS_DATA.map(item => [item.id, item]))
const title = (id: string) => guides.get(id)?.title ?? id
const rowCount = (n: number) => 'Строк · ' + n.toLocaleString('ru-RU')
const statuses = {
  present: 'Данные есть', missing: 'Нужна загрузка', files: 'Файлы в модуле', general: 'По выбору',
}
type Props = { project: Project; modules: ModuleSpec[]; sections: Section[] }

type Task = Pick<ModuleSpec, 'id' | 'title' | 'group' | 'description' | 'needs' | 'optional' | 'params'>
const pages = new Map([
  ['@passport', 'Просмотрите конструкцию, работу, исследования и ремонты скважины. Подготовьте паспорт в PDF.'],
  ['@funds', 'Проверьте состав фонда и распределение скважин по группам.'],
  ['@export', 'Выберите семейство графиков или соберите отдельный график. Проверьте оформление в предпросмотре перед сохранением.'],
])

function SourceRow({ id, count }: { id: string; count: number }) {
  const item = guides.get(id)
  return <div className="home-source">
    {item ? <details><summary>{item.title}</summary><FileRequirements item={item} /></details> : <span>{id}</span>}
    {count > 0 ? <span className="muted">{rowCount(count)}</span> :
      item?.href ? <a href={sourceLink(item)}>{item.href.startsWith('#/@import') ? 'Загрузить' : 'Перейти'}</a> : <span>Нет данных</span>}
  </div>
}

function TaskInfo({ spec, project }: { spec: Task; project: Project }) {
  const { tables } = project
  const { paths, files } = taskSources(spec, tables)
  const inputs = new Set(paths.flat())
  const extra = [...new Set([...spec.optional, ...(MODULE_INPUTS[spec.id] ?? [])])]
    .filter(id => !inputs.has(id) && (guides.has(id) || tables[id]))
  const row = (id: string) => <SourceRow key={id} id={id} count={tables[id]} />
  return <>
    <div className="home-heading"><h2>{labelOf(spec)}</h2>
      <a className="home-action" href={taskLink(spec, tables)}>Открыть модуль</a></div>
    <p>{spec.description}</p>
    {paths.length > 0 && <h3>{paths.length === 1 ? 'Основные данные' : 'Достаточно одного из вариантов'}</h3>}
    {paths.map((path, i) => <div key={path.join('/')}>
      {i > 0 && <div className="home-or">или</div>}
      {path.map(row)}
    </div>)}
    {spec.params.some(p => p.kind === 'file') && <><h3>{files ? 'Выберите файлы в самом модуле' : 'Можно добавить в модуле'}</h3>
      {spec.params.filter(p => p.kind === 'file').map(p => <p key={p.name}>{p.label} <span className="muted">{p.extensions}</span></p>)}</>}
    {!!extra.length && <details open={!paths.length && !files}><summary>
      {paths.length || files ? 'Другие источники' : 'Доступные источники'} · {extra.length}</summary>{extra.map(row)}</details>}
    {!files && !paths.length && !extra.length && <p className="muted">Откройте модуль, чтобы выбрать параметры работы.</p>}
  </>
}

export function ProjectHome({ project, modules, sections }: Props) {
  const [byData, setByData] = useState(false)
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('')
  const [selected, setSelected] = useState('')
  const { tables } = project
  const data = Object.keys(tables).filter(id => tables[id] > 0)
    .map(id => ({ id, title: title(id), group: '', hint: guides.get(id)?.format }))
    .sort((a, b) => a.title.localeCompare(b.title, 'ru'))
  const compact = usePref(folded) && data.length > 0
  const tasks = new Map<string, Task>()
  for (const m of modules) if (m.id !== 'overview') tasks.set(m.id, m)
  for (const s of sections) {
    const description = pages.get(s.id)
    if (description) tasks.set(s.id, { ...s, description, needs: [], optional: [], params: [] })
  }
  const sources = new Map([...tasks].map(([id, task]) => [id, taskSources(task, tables)]))
  const status = (id: string) => sources.get(id)!.status
  const catalogue = navigationGroups(sections).flatMap(([, items]) => items)
    .filter(s => sources.has(s.id) && (!filter || status(s.id) === filter))
    .sort((a, b) => Number(status(b.id) === 'present') - Number(status(a.id) === 'present'))
  const rows = taskSearch(byData ? data : catalogue)(query)
  const current = rows.find(s => s.id === selected) ?? rows[0]
  const spec = !byData && current && tasks.get(current.id)
  const item = byData && current && guides.get(current.id)
  const linked = byData && current ? sections.filter(s => {
    const m = tasks.get(s.id)
    return s.id !== '@import' && [...(sources.get(s.id)?.paths.flat() ?? []), ...(m?.optional ?? []),
      ...(MODULE_INPUTS[s.id] ?? [])].includes(current.id)
  }) : []
  const switchView = (value: boolean) => {
    setByData(value); setQuery(''); setSelected(''); setFilter('')
  }
  return <section className="project-home" aria-label="Обзор объекта">
    <div className="home-heading">
      <div><h1>{project.object || project.name}</h1>
        {project.demo && <strong>Демонстрационные данные · </strong>}
        {data.length ? <span className="muted">Таблиц · {data.length}　Исключено точек · {project.excluded}</span>
          : <span>Выберите задачу ниже, чтобы узнать, какие файлы подготовить.</span>}
      </div>
      <div className="toolbar">
        {!!data.length && <button type="button" className="quiet small" aria-expanded={!compact}
          onClick={() => folded.set(!compact)}>{compact ? 'Показать задачи' : 'Свернуть задачи'}</button>}
        {data.length > 0 && sources.has('quality') && <a href="#/quality">Проверить данные</a>}
        <a href="#/@help">Форматы файлов</a>
        <a className="home-action" href="#/@import">Загрузить данные</a>
      </div>
    </div>
    {!compact && <><div className="home-browser">
      <div className="home-menu">
        <div className="home-switch">
          <button type="button" aria-pressed={!byData} onClick={() => switchView(false)}>Задачи</button>
          <button type="button" aria-pressed={byData} onClick={() => switchView(true)}>Данные проекта · {data.length}</button>
        </div>
        <div className="home-search">
          <input type="search" aria-label={byData ? 'Найти таблицу' : 'Найти задачу'} placeholder={byData ? 'Название таблицы' : 'Например, ГДИ'}
            value={query} onChange={e => { setSelected(''); setQuery(e.target.value) }} />
          {!byData && <select aria-label="Наличие данных" value={filter} onChange={e => { setSelected(''); setFilter(e.target.value) }}>
            <option value="">Все задачи</option>
            {Object.entries(statuses).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </select>}
        </div>
        <div className="home-list" key={JSON.stringify([byData, filter, query])}>
          {rows.map(s => <button key={s.id} type="button" aria-pressed={current === s}
            onClick={() => setSelected(s.id)}>
            <span>{byData ? s.title : labelOf(s)}</span>
            <small>{byData ? rowCount(tables[s.id]) : areaTitle(s) + ' · ' + statuses[status(s.id)]}</small>
          </button>)}
        </div>
      </div>
      <div className="home-info" key={(byData ? 'data-' : 'task-') + current?.id}>
        {spec && <TaskInfo spec={spec} project={project} />}
        {byData && current && <>
          <div className="home-heading"><h2>{current.title}</h2><span>{rowCount(tables[current.id])}</span></div>
          <h3>Где использовать</h3>
          <nav>{linked.map(s => <a key={s.id} href={tasks.has(s.id) ? taskLink(tasks.get(s.id)!, tables, current.id) : '#/' + s.id}>{labelOf(s)}</a>)}</nav>
          {!linked.length && <p className="muted">В текущем меню нет прямых ссылок для этой таблицы.</p>}
          {item && <><h3>Подготовка файла</h3><FileRequirements item={item} />
            {item.href && <a href={sourceLink(item)}>{item.where}</a>}</>}
        </>}
        {!current && (byData && !data.length ? <p>Пока нет таблиц. <a href="#/@import">Загрузить первый файл</a></p> :
          <p>Совпадений нет. <button className="quiet small" onClick={() => switchView(byData)}>Сбросить поиск и фильтр</button></p>)}
      </div>
    </div>
    <small className="muted">Показаны задачи из вашего меню. Наличие данных определяется по заполненным таблицам. Состав и качество замеров проверьте перед расчётом.</small></>}
  </section>
}
