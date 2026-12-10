// Раздел «Настройки» (5.8: страница «Настройки» в app/main.py и «Оформление графиков» боковой панели).
import { useCallback, useEffect, useState } from 'react'
import { pickLocalFiles } from './FilePicker'
import { api } from './api'
import { projectsApi, saveLink } from './api_projects'
import { smoothLines, theme, thinCharts, usePref, type Theme } from './chartPrefs'
import { RestoreBox, Toast, useDetails, type PageProps } from './ProjectPage'

const STYLE = [['points', 'Показывать точки'], ['legend', 'Легенда'], ['grid', 'Сетка']] as const

// Цвета таблицы 5.4 (ГИС) в XLSX: ключи — как в gis_an_tables (виды пачек и «низкий Кг»), значения по умолчанию — там же.
const AN_COLORS = [['покрышка', 'Покрышка'], ['перемычка', 'Перемычка'], ['нижняя пачка', 'Нижняя пачка'], ['низкий Кг', 'Интервал с Кг ≤ 25 %']] as const
const AN_DEFAULTS: Record<string, string> = { 'покрышка': 'FCD5B4', 'перемычка': 'F2E6C3', 'нижняя пачка': 'DDF0D5', 'низкий Кг': 'D3EBF7' }

const SCHEDULE_CODE: Record<string, string> = { injection: 'inj', withdrawal: 'prod', none: 'none' }
const dmy = (d: string) => `${d.slice(8)}.${d.slice(5, 7)}.${d.slice(0, 4)}`
const scheduleText = (value: unknown, peaks: unknown) =>
  [...(Array.isArray(value) ? (value as [string, string][]).map(([d, k]) => `${dmy(d)} ${SCHEDULE_CODE[k] ?? k}`) : []),
   ...(Array.isArray(peaks) ? (peaks as [string, string][]).map(([a, b]) => `${dmy(a)} ${dmy(b)} peak`) : [])].join('\n')

export function SettingsPage({ project, onProject, onOpen }: PageProps) {
  const { details } = useDetails(project.id, project.revision)
  const s = project.settings
  const [start, setStart] = useState(String(s.season_start ?? 11))
  const [end, setEnd] = useState(String(s.season_end ?? 4))
  const [auto, setAuto] = useState(s.auto_seasons === true)
  const [neutral, setNeutral] = useState(s.show_neutral_periods === true)
  const [gap, setGap] = useState(String(s.season_gap_days ?? 3))
  const [share, setShare] = useState(String(s.season_rate_share ?? 10))
  const [peaks, setPeaks] = useState(s.auto_peaks === true)
  const [factor, setFactor] = useState(String(s.peak_factor ?? 2))
  const [schedule, setSchedule] = useState(scheduleText(s.season_schedule, s.peak_windows))
  const [threshold, setThreshold] = useState(String(s.r2_threshold ?? 0.95))
  const [manometers, setManometers] = useState(((s.manometer_wells as string[] | null) ?? []).join(', '))
  const [anColors, setAnColors] = useState<Record<string, string>>({ ...AN_DEFAULTS, ...((s.an_colors as Record<string, string> | null) ?? {}) })
  const [mapsUrl, setMapsUrl] = useState<string | null>(null)
  const [style, setStyle] = useState<Record<string, boolean>>({})
  const [originals, setOriginals] = useState(true)
  const currentTheme = usePref(theme)
  const thin = usePref(thinCharts)
  const smooth = usePref(smoothLines)
  const [toast, setToast] = useState<string | null>(null)
  const closeToast = useCallback(() => setToast(null), [])

  useEffect(() => {
    setStart(String(s.season_start ?? 11)); setEnd(String(s.season_end ?? 4)); setThreshold(String(s.r2_threshold ?? 0.95))
    setSchedule(scheduleText(s.season_schedule, s.peak_windows))
    setPeaks(s.auto_peaks === true); setFactor(String(s.peak_factor ?? 2))
    setAuto(s.auto_seasons === true); setNeutral(s.show_neutral_periods === true); setGap(String(s.season_gap_days ?? 3)); setShare(String(s.season_rate_share ?? 10))
    setManometers(((s.manometer_wells as string[] | null) ?? []).join(', '))
    const saved = (s.chart_style as Record<string, boolean> | null) ?? {}
    setStyle({ points: true, legend: true, grid: true, ...saved })
  }, [s.season_start, s.season_end, s.r2_threshold, s.auto_seasons, s.show_neutral_periods, s.season_gap_days, s.season_rate_share, s.season_schedule, s.peak_windows, s.auto_peaks, s.peak_factor, s.manometer_wells, s.chart_style])
  useEffect(() => { api.appLinks().then(r => setMapsUrl(r.maps_url)).catch(() => setMapsUrl('')) }, [])

  const save = async (values: Record<string, unknown>, done: string) => {
    try { onProject(await projectsApi.settings(project.id, values)); setToast(done) }
    catch (e) { setToast((e as Error).message) }
  }
  const month = (v: string) => Number.isInteger(Number(v)) && Number(v) >= 1 && Number(v) <= 12
  const r2 = Number(threshold)
  const gapDays = Number(gap), rate = Number(share)
  const peakFactor = Number(factor)
  const autoValid = Number.isInteger(gapDays) && gapDays >= 1 && gapDays <= 365 && rate > 0 && rate <= 50 && peakFactor > 1 && peakFactor <= 20
  const rulesValid = month(start) && month(end) && autoValid && threshold.trim() !== '' && r2 >= 0 && r2 <= 1

  return (
    <>
      <header className="module-title">
        <div>
          <h1>Настройки проекта</h1>
          <p className="lede">Правила периодов, разделы меню, резервные копии и восстановление.</p>
        </div>
      </header>

      <StorageSettings key={project.id} project={project} onProject={onProject} thin={thin} />

      <section className="form-block">
        <h2>Правила</h2>
        <div className="form-row">
          <label className={'field number' + (month(start) ? '' : ' invalid')}>
            <span className="field-label">Первый месяц сезона отбора</span>
            <input type="number" min={1} max={12} step={1} value={start} onChange={e => setStart(e.target.value)} />
          </label>
          <label className={'field number' + (month(end) ? '' : ' invalid')}>
            <span className="field-label">Последний месяц сезона отбора</span>
            <input type="number" min={1} max={12} step={1} value={end} onChange={e => setEnd(e.target.value)} />
          </label>
          <label className={'field number' + (r2 >= 0 && r2 <= 1 ? '' : ' invalid')}>
            <span className="field-label">Порог R²</span>
            <input type="number" min={0} max={1} step={0.01} value={threshold} onChange={e => setThreshold(e.target.value)} />
          </label>
        </div>
        <label className="check">
          <input type="checkbox" checked={auto} onChange={e => setAuto(e.target.checked)} />
          <span>Определять сезоны по накопленному расходу объекта (если в таблице нет «Сезона» или «Года»)</span>
        </label>
        {auto && (
          <div className="form-row">
            <label className={'field number' + (Number.isInteger(gapDays) && gapDays >= 1 && gapDays <= 365 ? '' : ' invalid')}>
              <span className="field-label">Минимальная пауза, сут (короче — не нейтральный период)</span>
              <input type="number" min={1} max={365} step={1} value={gap} onChange={e => setGap(e.target.value)} />
            </label>
            <label className={'field number' + (rate > 0 && rate <= 50 ? '' : ' invalid')}>
              <span className="field-label">Порог расхода, % от типичного</span>
              <input type="number" min={1} max={50} step={1} value={share} onChange={e => setShare(e.target.value)} />
            </label>
          </div>
        )}
        <label className="check">
          <input type="checkbox" checked={neutral} onChange={e => setNeutral(e.target.checked)} />
          <span>Показывать нейтральные периоды в списках «Сезон» («Нейтральный период …», «Вне сезона …»)</span>
        </label>
        <label className="check">
          <input type="checkbox" checked={peaks} onChange={e => setPeaks(e.target.checked)} />
          <span>Искать пиковые режимы по расходу (для нестабильных объектов): отметки «Пик» на графиках</span>
        </label>
        {peaks && (
          <div className="form-row">
            <label className={'field number' + (peakFactor > 1 && peakFactor <= 20 ? '' : ' invalid')}>
              <span className="field-label">Пик: во сколько раз выше медианы сезона</span>
              <input type="number" min={1.1} max={20} step={0.1} value={factor} onChange={e => setFactor(e.target.value)} />
            </label>
          </div>
        )}
        <label className="field wide">
          <span className="field-label">Скважины с глубинными манометрами (через запятую)</span>
          <input value={manometers} onChange={e => setManometers(e.target.value)} />
        </label>
        <p className="muted small-text">Явный сезон в исходной таблице имеет приоритет над правилом месяцев и над автоопределением. Закачка группируется по году.
          Автоопределение: сезон — отрезок, где накопленный объём растёт; пауза от порога (по умолчанию 3 сут), после которой тот же вид не возобновился устойчиво, — «Нейтральный период Весна/Осень ГГГГ».
          Изменение порога применяется к следующему расчету ГДИ.</p>
        <div className="form-row">
          <button type="button" className="primary" disabled={!rulesValid}
            onClick={() => save({ season_start: Number(start), season_end: Number(end), r2_threshold: r2, manometer_wells: manometers,
              auto_seasons: auto, show_neutral_periods: neutral, auto_peaks: peaks, ...(peaks ? { peak_factor: peakFactor } : {}), ...(auto ? { season_gap_days: gapDays, season_rate_share: rate } : {}) },
              'Правила сохранены. Расчеты обновятся с учетом новых правил.')}>Сохранить правила</button>
        </div>
      </section>

      <section className="form-block">
        <h2>Таблица 5.4 (ГИС) в XLSX</h2>
        <p className="muted small-text">Заливка строк по видам пачек и голубой фон интервалов с Кг ≤ 25 % (синий шрифт строки). Виды пачек берутся из данных:
          покрышка, перемычка, нижняя пачка; прочие пачки без цвета.</p>
        <div className="form-row">
          {AN_COLORS.map(([key, label]) => (
            <label key={key} className="field">
              <span className="field-label">{label}</span>
              <input type="color" value={'#' + anColors[key].toLowerCase()} aria-label={label}
                onChange={e => setAnColors({ ...anColors, [key]: e.target.value.slice(1).toUpperCase() })} />
            </label>
          ))}
        </div>
        <div className="form-row">
          <button type="button" className="primary" onClick={() => save({ an_colors: anColors }, 'Цвета таблицы 5.4 сохранены.')}>Сохранить цвета</button>
          <button type="button" onClick={() => { setAnColors({ ...AN_DEFAULTS }); save({ an_colors: {} }, 'Цвета таблицы 5.4 сброшены на значения по умолчанию.') }}>Сбросить</button>
        </div>
      </section>

      <section className="form-block">
        <h2>Вид названий сезонов</h2>
        <div className="form-row">
          <label className="field">
            <span className="field-label">Сезоны отбора на графиках, в таблицах и выгрузках</span>
            <select value={s.season_format === 'slash' ? 'slash' : 'dash'}
              onChange={e => save({ season_format: e.target.value }, 'Вид сезонов сохранён.')}>
              <option value="dash">Через тире: 2025-2026</option>
              <option value="slash">Через слэш: 2025/2026</option>
            </select>
          </label>
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">Порядок подписей в легенде</span>
            <select value={s.legend_order === 'module' ? 'module' : 'asc'}
              onChange={e => save({ legend_order: e.target.value }, 'Порядок легенды сохранён.')}>
              <option value="asc">По возрастанию: сезоны, годы, даты, скважины, группы</option>
              <option value="module">Как задал модуль</option>
            </select>
          </label>
        </div>
      </section>

      <section className="form-block">
        <h2>Расписание периодов</h2>
        <p className="muted small-text">Точные даты начала периодов, по одной строке: «28.06.2021 inj» — закачка, «25.10.2021 none» — нейтральный период,
          «01.11.2021 prod» — отбор, «10.01.2022 15.01.2022 peak» — пиковое окно внутри сезона (первый и последний день; периоды не разбивает). Период длится до дня перед следующей строкой, последний — до конца данных. Расписание главнее колонок
          «Сезон»/«Год» и автоопределения; даты до первой строки считаются по обычному правилу.</p>
        <label className="field wide">
          <span className="field-label">Текстовый файл (.txt) или текст</span>
          <button type="button" className="quiet" onClick={async () => { const f = (await pickLocalFiles(false, 'txt csv'))?.[0]; if (f) setSchedule(await f.text()) }}>Выбрать файл…</button>
        </label>
        <textarea className="wide" rows={8} value={schedule} placeholder={'28.06.2021 inj\n25.10.2021 none\n01.11.2021 prod'}
          onChange={e => setSchedule(e.target.value)} />
        <div className="form-row">
          <button type="button" className="primary" onClick={() => save({ season_schedule: schedule }, schedule.trim() ? 'Расписание сохранено. Периоды пересчитаны.' : 'Расписание снято.')}>
            {schedule.trim() ? 'Сохранить расписание' : 'Снять расписание'}</button>
        </div>
      </section>


      <section className="form-block">
        <h2>Тема интерфейса</h2>
        <div className="segmented" role="radiogroup" aria-label="Тема интерфейса">
          {([['light', 'Светлая'], ['dark', 'Тёмная'], ['system', 'Авто']] as [Theme, string][]).map(([t, label]) => (
            <button key={t} type="button" role="radio" aria-checked={currentTheme === t} onClick={() => theme.set(t)}>{label}</button>
          ))}
        </div>
        <p className="muted small-text">«Авто» следует теме системы. Выбор запоминается в этом браузере.</p>
      </section>

      <section className="form-block">
        <h2>Шрифт графиков</h2>
        <div className="segmented" role="radiogroup" aria-label="Шрифт графиков">
          {([['times', 'Times New Roman'], ['base', 'Базовый'], ['arial_narrow', 'Arial Narrow']] as [string, string][]).map(([v, label]) => (
            <button key={v} type="button" role="radio" aria-checked={((s.chart_font as string | undefined) ?? 'times') === v}
              onClick={() => save({ chart_font: v }, 'Шрифт графиков сохранён.')}>{label}</button>
          ))}
        </div>
        <p className="muted small-text">Действует на все графики проекта на экране и в файлах (PNG, PDF, SVG, XLSX). Свой шрифт, заданный в «Формат» графика, главнее. «Базовый» — шрифт программы без замены.</p>
      </section>

      <section className="form-block">
        <h2>Большие данные на графиках</h2>
        <label className="toggle">
          <input type="checkbox" checked={thin} onChange={e => thinCharts.set(e.target.checked)} />
          <span>Прореживать точки линий</span>
        </label>
        <p className="muted small-text">Включено (по умолчанию): на экран отдаются не все точки длинных рядов (пики и провалы сохраняются), остальные подгружаются при увеличении. Выключите, чтобы линии рисовались по всем точкам: графики цельнее, но на очень больших данных открываются дольше. Таблицы и выгрузки всегда содержат все данные.</p>
        <label className="toggle">
          <input type="checkbox" checked={smooth} onChange={e => smoothLines.set(e.target.checked)} />
          <span>Сплошная кривая для плотных рядов замеров</span>
        </label>
        <p className="muted small-text">Давление и уровень со множеством замеров рисуются гладкой линией (среднее по подряд идущим замерам); при увеличении и в подсказках остаются настоящие замеры. Выбор запоминается в этом браузере.</p>
      </section>

      <section className="form-block">
        <h2>Оформление графиков</h2>
        <div className="form-row">
          {STYLE.map(([field, label]) => (
            <label key={field} className="toggle">
              <input type="checkbox" checked={style[field] ?? true} onChange={e => setStyle({ ...style, [field]: e.target.checked })} />
              <span>{label}</span>
            </label>
          ))}
          <button type="button" className="quiet" onClick={() => save({ chart_style: style }, 'Оформление сохранено.')}>Сохранить оформление</button>
        </div>
        <p className="muted small-text">Действует на выгрузки раздела «Экспорт» и на графики версии 5.8.</p>
      </section>

      <section className="form-block">
        <h2>Карты ГСП</h2>
        {mapsUrl === null ? <p className="muted">Загрузка…</p> : mapsUrl ? (
          <p className="muted small-text">Адрес: <a href={mapsUrl} target="_blank" rel="noopener">{mapsUrl}</a>. В графиках по скважинам, которые есть в проекте, появляется кнопка «Показать на карте».</p>
        ) : (
          <p className="muted small-text">Адрес карты не задан. Запустите Атлас из меню pxg_hub: оно передаёт адрес переменной PXG_MAPS_URL. Тогда в графиках по скважинам появится кнопка «Показать на карте».</p>
        )}
      </section>

      <section className="form-block">
        <h2>Резервная копия проекта</h2>
        <div className="form-row">
          <label className="toggle">
            <input type="checkbox" checked={originals} onChange={e => setOriginals(e.target.checked)} />
            <span>Включить исходные файлы</span>
          </label>
          <button type="button" className="quiet" onClick={() => saveLink(projectsApi.backupUrl(project.id, originals))}>Скачать резервную копию</button>
        </div>
        <RestoreBox onOpen={onOpen} label="Восстановить копию или перенести старый .gas.json как отдельный проект" />
      </section>

      <div className="toolbar">
        <button type="button" className="quiet" disabled={!details?.log} title={details?.log ? '' : 'Журнал ошибок пока пуст'}
          onClick={() => saveLink(projectsApi.logUrl)}>Скачать журнал ошибок</button>
        <span className="muted">Проекты автоматически сохраняются после импорта и изменения настроек. Для переноса на другой компьютер используйте резервную копию.</span>
      </div>
      <Toast text={toast} onClose={closeToast} />
    </>
  )
}

function StorageSettings({ project, onProject, thin }: Pick<PageProps, 'project' | 'onProject'> & { thin: boolean }) {
  const duckdb = project.storage_engine === 'duckdb'
  const [busy, setBusy] = useState('')
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null)
  const [options, setOptions] = useState<{ id: string; title: string }[]>([])
  const [disabled, setDisabled] = useState<string[]>([])
  const [summaries, setSummaries] = useState<Awaited<ReturnType<typeof projectsApi.prepareGraphs>>['views']>([])
  useEffect(() => {
    let active = true
    if (duckdb) projectsApi.graphCacheOptions(project.id)
      .then(items => { if (active) setOptions(items) })
      .catch(e => { if (active) setStatus({ ok: false, text: (e as Error).message }) })
    return () => { active = false }
  }, [duckdb, project.id, project.revision])

  const migrate = async () => {
    setBusy('migrate'); setStatus(null)
    try {
      onProject(await projectsApi.migrateDuckDB(project.id, project.revision))
      setStatus({ ok: true, text: 'Таблицы проверены. Проект переключён на DuckDB.' })
    } catch (error) {
      setStatus({ ok: false, text: (error as Error).message })
    } finally { setBusy('') }
  }

  const prepare = async () => {
    setBusy('prepare'); setStatus(null); setSummaries([])
    try {
      const specs = await api.modules()
      const chosen = options.filter(o => !disabled.includes(o.id))
      for (const [index, item] of chosen.entries()) {
        const spec = specs.find(s => s.id === item.id)
        if (!spec) continue
        setStatus({ ok: true, text: `${index + 1} из ${chosen.length} · ${item.title}` })
        const saved = await api.savedState(project.id, item.id)
        let local: Record<string, unknown> = {}
        try { local = JSON.parse(localStorage.getItem(`atlas:params:${project.id}:${item.id}`) ?? '{}') || {} } catch { /* сохранённый вид проекта */ }
        const source = { ...saved.panel, ...local }
        const params: Record<string, unknown> = {}
        for (const p of spec.params) {
          if (p.setting && project.settings[p.setting] != null) params[p.name] = project.settings[p.setting]
          else if (p.name in source) params[p.name] = source[p.name]
        }
        if ('well_filter' in source || project.settings.well_filter) params.well_filter = source.well_filter ?? project.settings.well_filter
        const result = await projectsApi.prepareGraphs(project.id, [{ module: item.id, params }], thin)
        setSummaries(old => [...old, ...result.views])
      }
      setStatus(null)
    } catch (error) {
      setStatus({ ok: false, text: (error as Error).message })
    } finally { setBusy('') }
  }

  return <section className="form-block">
    <h2>Хранение данных и графики</h2>
    <p>Таблицы проекта хранятся в {duckdb ? 'DuckDB' : 'Parquet'}.</p>
    {!duckdb && <>
      <p className="muted">Атлас сверит все строки и переключит этот проект. Снимок до перехода останется в копиях данных.</p>
      <button type="button" className="primary" disabled={!!busy} onClick={() => void migrate()}>
        {busy === 'migrate' ? 'Перенос и проверка таблиц…' : 'Перейти на DuckDB'}
      </button>
    </>}
    {duckdb && options.length > 0 && <>
      <p className="muted">Атлас сохраняет готовые графики по данным проекта. Можно заранее рассчитать виды с последними параметрами этого окна или с сохранёнными настройками проекта.</p>
      <details>
        <summary>Разделы для подготовки</summary>
        <div className="toolbar">{options.map(item => <label key={item.id}>
          <input type="checkbox" checked={!disabled.includes(item.id)} disabled={!!busy} onChange={e => setDisabled(
            old => e.target.checked ? old.filter(id => id !== item.id) : [...old, item.id]
          )} /> {item.title}
        </label>)}</div>
      </details>
      <button type="button" className="quiet" disabled={!!busy || options.every(o => disabled.includes(o.id))} onClick={() => void prepare()}>
        {busy === 'prepare' ? 'Подготовка графиков…' : 'Подготовить графики'}
      </button>
      {summaries.length > 0 && <ul>{summaries.map(row => <li key={row.module}>{row.title} — {row.message}{row.stored ? `, графиков ${row.charts}` : ''}</li>)}</ul>}
    </>}
    {status && <p className={'note ' + (status.ok ? 'info' : 'warning')} role="status">{status.text}</p>}
  </section>
}
