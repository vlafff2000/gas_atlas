import { gdiEdition } from './edition'
import { taskSources } from './taskSources'
import type { ModuleSpec, Project } from './api'
import { inMenu } from './api_projects'

export const studyGroup = 'Исследования скважин'
const spaces = [
  { title: 'Записи и интерпретация', tabs: [['research', 'Карточка ГДИ и манометры']] },
  { title: 'ГДИ и продуктивность', tabs: [
    ['gdi', 'Индикаторные диаграммы'], ['gdi_trend', 'Динамика A и B'], ['gdi_limits', 'Пределы режима'],
    ['gdi_summary', 'Сезон и КРС'], ['gdi_due', 'План исследований'],
  ] },
  { title: 'ГИС и состояние скважин', tabs: [
    ['gis', 'ГИС и ГВК'], ['well_integrity', 'Дефекты и МКД/МКП'], ['ggh', 'Газогидрохимия'],
  ] },
]

export function studySpaces(modules: ModuleSpec[], project: Project | null, active?: string) {
  // У старых проектов в составе меню 5.8 отсутствовали некоторые инструменты.
  // В LAB доступны все вкладки, пока пользователь сам не настроил меню.
  const items = modules.filter(m => m.group === studyGroup &&
    (gdiEdition || active === m.id || inMenu(m.id, project)))
  const available = (m: ModuleSpec) => !project || !taskSources(m, project.tables).missing
  const result = spaces.map(space => {
    const tabs = space.tabs.flatMap(([id, label]) => {
      const m = items.find(item => item.id === id)
      return m ? [{ id, label, title: m.title, ready: available(m) }] : []
    })
    return { title: space.title, tabs }
  })
  for (const m of items) {
    if (!result.some(s => s.tabs.some(t => t.id === m.id)))
      result.push({ title: m.title, tabs: [{ id: m.id, label: m.title, title: m.title, ready: available(m) }] })
  }
  return result.filter(s => s.tabs.length)
}
