export const gdiEdition = typeof document !== 'undefined' && document.documentElement.dataset.edition === 'gdi'
export const editionTitle = gdiEdition ? 'Атлас ГДИ' : 'Газовый атлас'
export const gdiPages = new Set(['@import', '@projects', '@export'])
export const gdiSources = new Set([
  'gdi', 'gdi_program', 'gdi_sand', 'production', 'construction', 'groups', 'subgroups',
  'elpro', 'krs_works', 'krs_priority', 'krs_plan',
])
