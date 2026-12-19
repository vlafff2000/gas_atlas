import { gdiEdition, gdiSources } from './edition'
import { useState } from 'react'
import { taskSources } from './taskSources'
import type { ModuleSpec, Project } from './api'
import { importApi } from './api_import'
import { ATLAS_DATA, MODULE_INPUTS, type DataGuide } from './dataHelp'

export function sourceLink(item: DataGuide) {
  return item.href?.startsWith('#/@import') ? item.href + '/guide/' + item.id : item.href
}

export function FileRequirements({ item }: { item: DataGuide }) {
  const [failure, setFailure] = useState('')
  return <div className="file-requirements">
    <strong>{item.format}</strong>
    {item.details.map(line => <p key={line}>{line}</p>)}
    {item.templates?.map((name, i) => <button key={name} type="button" className="quiet small"
      onClick={() => { setFailure(''); importApi.template(name).catch(e => setFailure(e.message)) }}>
      {i ? 'Пример' : 'Скачать шаблон'} · {name}</button>)}
    {item.help && <a href={'#/@help/' + item.help}>Колонки и примеры</a>}
    {failure && <div role="alert" className="field-error">{failure}</div>}
  </div>
}

export function ModuleSources({ spec, project }: { spec: ModuleSpec; project: Project }) {
  const { missing, paths } = taskSources(spec, project.tables)
  const required = new Set(paths.flat())
  const ids = [...new Set([...required, ...spec.optional, ...(MODULE_INPUTS[spec.id] ?? [])])]
  const alternatives = paths.length > 1
  const entries = ids.flatMap(id => ATLAS_DATA.find(d => d.id === id) ?? [])
  if (!entries.length) return null
  return <details className="module-sources" open={missing}>
    <summary>{missing ? 'Какие данные нужно загрузить' : 'Данные и форматы файлов'}
      <span>{missing && alternatives ? 'На выбор' : 'Источники · ' + entries.length}</span></summary>
    {alternatives && <p className="muted">Для начала достаточно одного варианта.</p>}
    {missing && alternatives && <ul className="input-options">{paths.map(path =>
      <li key={path.join('-')}>{path.map(id => entries.find(e => e.id === id)?.title ?? id).join(' + ')}</li>)}</ul>}
    {entries.map(item => {
      const needed = missing && required.has(item.id) && !alternatives && !project.tables[item.id]
      const rows = project.tables[item.id]
      return <details key={item.id} open={needed}>
        <summary>{item.title}<span>{rows ? 'В проекте · ' + rows.toLocaleString('ru-RU') : needed ? 'Требуется' : required.has(item.id) ? 'Вариант загрузки' : 'Дополнительно'}</span></summary>
        <FileRequirements item={item} />
        {item.href && item.href !== '#/' + spec.id && <a href={sourceLink(item)}>{item.href.startsWith('#/@import') ? 'Перейти к загрузке' : item.where}</a>}
      </details>
    })}
  </details>
}

export function SourceGuide({ tab, guideId }: { tab: 'tables' | 'research' | 'pressure'; guideId?: string }) {
  const destination = tab === 'tables' ? '#/@import' : '#/@import/' + tab
  const files = ATLAS_DATA.filter(d => d.href === destination && (!gdiEdition || gdiSources.has(d.id)) && !['model', 'model_cells', 'model_object', 'folder_sources'].includes(d.id))
  const [selected, setSelected] = useState(guideId ?? '')
  const item = files.find(d => d.id === (tab === 'research' ? guideId : selected)) ?? (files.length === 1 ? files[0] : undefined)
  return <aside className="source-guide">
    <h2>Как подготовить файл</h2>
    {tab === 'research' && item && <strong>{item.title}</strong>}
    {tab === 'tables' && files.length > 1 && <label className="field">Показать требования для
      <select value={item?.id ?? ''} onChange={e => setSelected(e.target.value)}>
        <option value="">Выберите набор данных</option>
        {files.map(d => <option key={d.id} value={d.id}>{d.title}</option>)}
      </select>
    </label>}
    {item ? <FileRequirements key={item.id} item={item} /> : <p>
      {tab === 'tables' ? 'Перетащите файл в область загрузки. Атлас определит тип таблицы. Если он ошибся, уточните листы и столбцы в подробном режиме.' : 'Для записи манометра укажите скважину, канал и единицы давления. Для отчёта выберите вид исследования.'}
    </p>}
    {!gdiEdition && <a href="#/@help">Все форматы и источники</a>}
  </aside>
}
