import { useMemo, useState, type PointerEvent } from 'react'
import { ChartView } from './ChartView'
import type { Params, Result } from './api'
import { applyDraft, iso, rateOK, readDraft, utcMs, valid, type Draft, type Span } from './traceIntervals'
import './traceEditor.css'

type Target = number | 'recovery' | 'fit'
type Tool = 'mode' | 'recovery' | 'fit' | 'zoom'
type Drag = { origin: number; now: number; edge?: 'start' | 'end'; original?: Span }
const clock = (v: number) => iso(v).slice(11, 19)
const stamp = (v: number) => iso(v).replace('T', ' ')
const duration = (s: Span) => ((s.end - s.start) / 60000).toLocaleString('ru', { maximumFractionDigits: 2 }) + ' мин'
const tools = { mode: '+ Режим', recovery: 'Выделить КВД', fit: 'Участок Хорнера', zoom: 'Приблизить' }
const label = (id: Target) => (typeof id === 'number' ? 'Р' + (id + 1) : id === 'fit' ? 'Подбор' : 'КВД')
const paint = (id: Target) =>
  typeof id === 'number' ? (id % 2 ? '#0daba0' : '#408aec') : id === 'fit' ? '#a674e8' : '#ec931a'
const contains = (s: Span, t: number) => s.start <= t && t <= s.end

export function TraceEditor({ result, params, save }: { result: Result; params: Params; save: (p: Params) => void }) {
  const series = result.charts[0].series[0]
  const times = useMemo(() => series.x.map(utcMs), [series])
  const first = times[0],
    last = times[times.length - 1]
  const initial = useMemo(() => readDraft(params, result, last), [params, result, last])
  const [changes, setDraft] = useState<Draft>()
  const draft = changes ?? initial
  const [selected, select] = useState<Target>(initial.recovery ? 'recovery' : 0)
  const [tool, choose] = useState<Tool>()
  const [drag, setDrag] = useState<Drag>()
  const [zoom, setZoom] = useState<Span>()
  const [error, warn] = useState('')
  const [hover, inspect] = useState<number>()
  const [reservoir, setReservoir] = useState<string>()
  const [atmosphere, setAtmosphere] = useState<string>()
  const gauge = result.charts[0].y.label.includes('изб.')
  const indicators = result.charts.filter((chart) => chart.id.startsWith('trace-indicator-'))
  const selectedMode = typeof selected === 'number' ? draft.modes[selected]?.name : undefined
  const reference = result.charts[0].series.find((series) => series.name.startsWith('Рпл · статическое'))
  const referencePressure = typeof reference?.y[0] === 'number' ? reference.y[0] : undefined
  const recordedMarks = useMemo(
    () =>
      result.charts[0].series
        .filter((series) => series.name.startsWith('Учтённые замеры · '))
        .map((series) => ({
          name: series.name.slice('Учтённые замеры · '.length),
          times: series.x.map(utcMs),
          values: series.y,
        })),
    [result],
  )
  const { modes, recovery, fit } = draft
  const trace = params.view === 'trace'
  const proposals = result.tables.find((t) => t.id === 'recovery-candidates')?.rows
  const active = typeof selected === 'number' ? modes[selected] : draft[selected]
  const range = zoom || { start: first, end: last }
  const x = (v: number) => 62 + (906 * (v - range.start)) / (range.end - range.start)
  const plot = useMemo(() => {
    const values = series.y
    let min = Infinity,
      max = -Infinity
    times.forEach((t, i) => {
      if (!contains(range, t) || values[i] == null) return
      min = Math.min(min, Number(values[i]))
      max = Math.max(max, Number(values[i]))
    })
    if (!isFinite(min)) return null
    if (referencePressure !== undefined) {
      min = Math.min(min, referencePressure)
      max = Math.max(max, referencePressure)
    }
    if (max === min) {
      max += 0.5
      min -= 0.5
    }
    let path = '',
      move = true
    times.forEach((t, i) => {
      if (!contains(range, t)) return
      if (values[i] == null) {
        move = true
        return
      }
      path += (move ? 'M' : 'L') + x(t).toFixed(2) + ' ' + (238 - (160 * (Number(values[i]) - min)) / (max - min)).toFixed(2)
      move = false
    })
    const referenceY = referencePressure === undefined ? undefined : 238 - (160 * (referencePressure - min)) / (max - min)
    return { path, min, max, referenceY }
  }, [series, times, zoom, referencePressure])
  if (!(last > first)) return null
  const edit = (patch: Partial<Draft>) => {
    warn('')
    setDraft({ ...draft, ...patch })
  }
  const update = (i: number, patch: { name?: string; q?: string } & Partial<Span>) =>
    edit({
      modes: modes.map((m, j) => (i === j ? { ...m, ...patch, measured: 'start' in patch ? undefined : m.measured } : m)),
    })
  const markRecovery = (s: Span) => {
    edit({ recovery: s, fit: undefined })
    select('recovery')
    choose(undefined)
  }
  const pointer = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const ratio = (((e.clientX - box.left) * 1000) / box.width - 62) / 906
    const t = range.start + Math.max(0, Math.min(1, ratio)) * (range.end - range.start)
    // Привязка только к близким отсчётам, без скачков через пробелы.
    let lo = 0,
      hi = times.length - 1
    while (lo < hi) {
      const mid = (lo + hi) >>> 1
      if (times[mid] < t) lo = mid + 1
      else hi = mid
    }
    const nearest = lo && t - times[lo - 1] < times[lo] - t ? times[lo - 1] : times[lo]
    return contains(range, nearest) && (Math.abs(x(nearest) - x(t)) * box.width) / 1000 <= 6 ? nearest : Math.round(t)
  }
  const preview = (d: Drag): Span =>
    d.edge && d.original
      ? { ...d.original, [d.edge]: d.now }
      : { start: Math.min(d.origin, d.now), end: Math.max(d.origin, d.now) }
  const finish = (e: PointerEvent<SVGSVGElement>) => {
    if (!drag) return
    setDrag(undefined)
    const s = preview({ ...drag, now: pointer(e) })
    if (!valid(s)) {
      warn('Протяните от начала до конца интервала.')
      return
    }
    if (drag.edge) {
      if (typeof selected === 'number') update(selected, { start: s.start, end: s.end })
      else if (selected === 'recovery') markRecovery(s)
      else edit({ fit: s })
    } else if (tool === 'zoom') {
      if (!times.some((t, i) => contains(s, t) && series.y[i] != null)) {
        warn('В этом участке нет точек.')
        return
      }
      setZoom(s)
    } else if (tool === 'recovery') markRecovery(s)
    else if (tool === 'fit') {
      if (!recovery || s.start <= recovery.start || s.end > recovery.end) {
        warn('Выделите участок внутри КВД после остановки.')
        return
      }
      edit({ fit: s })
      select('fit')
    } else if (tool === 'mode') {
      let n = 1
      while (modes.some((m) => m.name === 'Режим ' + n)) n++
      const row = { ...s, name: 'Режим ' + n, q: '' }
      const sorted = [...modes, row].sort((a, b) => a.start - b.start)
      edit({ modes: sorted })
      select(sorted.indexOf(row))
    }
    choose(undefined)
  }
  const band = (s: Span, id: Target) => {
    if (s.end < range.start || s.start > range.end) return null
    const a = x(Math.max(range.start, s.start)),
      b = x(Math.min(s.end, range.end))
    const y = typeof id === 'number' ? 8 : id === 'fit' ? 60 : 34
    const stopped = typeof id === 'number' && recovery && contains(recovery, s.start) && contains(recovery, s.end)
    return (
      <g
        key={id}
        onClick={() => {
          if (!tool) select(id)
        }}
        style={{ cursor: tool ? 'crosshair' : 'pointer' }}
      >
        <title>
          {label(id)} · {stamp(s.start)} — {stamp(s.end)}
        </title>
        <rect x={a} y={y} width={b - a} height={254 - y} fill={paint(id)} opacity={id === selected ? 0.18 : 0.08} />
        <rect x={a} y={y} width={b - a} height={23} fill={paint(id)} opacity={id === selected ? 0.54 : 0.27} />
        {b - a > 26 && (
          <text x={(a + b) / 2} y={y + 17} textAnchor="middle" fontWeight="bold">
            {stopped && b - a > 100 ? label(id) + ' · Остановка' : label(id)}
          </text>
        )}
      </g>
    )
  }
  const pending = !!changes || reservoir !== undefined || atmosphere !== undefined
  return (
    <section className="trace-edit" aria-label="Разметка записи давления">
      <div className="trace-row">
        <strong>{trace ? 'Режимы ГДИ и КВД' : 'Интервал КВД'}</strong>
        <span>
          {series.name} · {iso(first).slice(0, 10)} · UTC
        </span>
        {trace && (
          <span>
            {pending
              ? 'Есть правки'
              : params.regime_mode === 'manual'
                ? 'Вручную'
                : params.regime_mode === 'file'
                  ? 'Из файла'
                  : 'Предложено автоматически'}{' '}
            · {modes.length}
          </span>
        )}
      </div>
      <div className="trace-row">
        {(Object.keys(tools) as Tool[])
          .filter((t) => (t !== 'mode' || trace) && (t !== 'fit' || recovery))
          .map((t) => (
            <button
              key={t}
              className="quiet"
              aria-pressed={tool === t}
              onClick={() => {
                choose(tool === t ? undefined : t)
                warn('')
              }}
            >
              {tools[t]}
            </button>
          ))}
        {zoom && (
          <button className="quiet" onClick={() => setZoom(undefined)}>
            Вся запись
          </button>
        )}
        {trace && modes.length > 0 && (
          <button
            className="quiet"
            onClick={() => {
              edit({ modes: [] })
              choose('mode')
            }}
          >
            Разметить заново
          </button>
        )}
      </div>
      <div className="trace-row">
        <span>
          {tool ? 'Протяните мышью по записи · ' + tools[tool] : 'Выберите полосу или строку и перетащите её края.'}
        </span>
        <b>{hover != null ? stamp(hover) : ''}</b>
      </div>
      {gauge && <div className="trace-atmosphere">
        <label>Атмосферное давление, кгс/см²
          <input aria-label="Атмосферное давление, кгс/см²" inputMode="decimal"
            value={atmosphere ?? (Number(params.atmosphere) > 0
              ? String(Number((Number(params.atmosphere) / 0.980665).toFixed(6))) : '')}
            onChange={(event) => setAtmosphere(event.target.value)} />
        </label>
        <span>Абсолютное давление = показание манометра + атмосферное давление. Задайте его для пересчёта и нажмите «Применить и пересчитать».</span>
        {!params.atmosphere && atmosphere === undefined && <strong>Атмосферное давление не задано</strong>}
      </div>}
      <div className="trace-indicator-layout">
        <svg
          viewBox="0 0 1000 290"
          preserveAspectRatio="none"
          style={{ cursor: tool ? 'crosshair' : 'default' }}
          onPointerDown={(e) => {
            if (e.button !== 0) return
            const edge = (e.target as SVGElement).getAttribute('data-edge') as Drag['edge']
            if (!tool && !edge) return
            const t = pointer(e)
            e.currentTarget.setPointerCapture(e.pointerId)
            setDrag({ origin: t, now: t, edge, original: active })
          }}
          onPointerMove={(e) => {
            const t = pointer(e)
            inspect(t)
            if (drag) setDrag({ ...drag, now: t })
          }}
          onPointerLeave={() => inspect(undefined)}
          onPointerUp={finish}
          onPointerCancel={() => setDrag(undefined)}
        >
          <text x="54" y="52" textAnchor="end">
            бар
          </text>
          {plot &&
            [0, 1, 2, 3, 4].map((i) => (
              <g key={i}>
                <path d={'M62 ' + (78 + i * 40) + 'H968'} stroke="var(--line)" />
                <text x="56" y={83 + i * 40} textAnchor="end">
                  {+(plot.max - (i * (plot.max - plot.min)) / 4).toFixed(2)}
                </text>
              </g>
            ))}
          {[0, 1, 2, 3, 4, 5].map((i) => {
            const t = range.start + (i * (range.end - range.start)) / 5
            return (
              <text key={i} x={x(t)} y="278" textAnchor={i === 5 ? 'end' : i === 0 ? 'start' : 'middle'}>
                {range.end - range.start >= 86400000 ? iso(t).slice(5, 10) + ' ' : ''}
                {clock(t)}
              </text>
            )
          })}
          {modes.map(band)}
          {recovery && band(recovery, 'recovery')}
          {fit && band(fit, 'fit')}
          {!recovery &&
            proposals?.[0].map((t, i) => {
              const a = Math.max(62, x(utcMs(t))),
                b = Math.min(968, x(utcMs(proposals[1][i])))
              return (
                b > a && (
                  <g
                    key={i}
                    onClick={() => {
                      if (!tool) markRecovery({ start: utcMs(t), end: utcMs(proposals[1][i]) })
                    }}
                    style={{ cursor: 'pointer' }}
                  >
                    <rect
                      x={a}
                      width={b - a}
                      y="35"
                      height="25"
                      stroke="#dc9015"
                      strokeDasharray="5 3"
                      fill="#ec931a"
                      fillOpacity=".15"
                    />
                    {b - a > 48 && (
                      <text x={(a + b) / 2} y="53" textAnchor="middle">
                        КВД?
                      </text>
                    )}
                  </g>
                )
              )
            })}
          {plot?.referenceY !== undefined && reference && referencePressure !== undefined && (
            <g aria-label="Рпл · статическое давление" pointerEvents="none">
              <line
                x1="62"
                x2="968"
                y1={plot.referenceY}
                y2={plot.referenceY}
                stroke="var(--trace-reservoir)"
                strokeWidth="2"
                strokeDasharray="8 5"
              />
              <text x="962" y={plot.referenceY - 6} textAnchor="end" className="trace-reservoir-label">
                Рпл {referencePressure.toLocaleString('ru', { maximumFractionDigits: 3 })} бар
                {reference.name.endsWith('(изб.)') ? ' (изб.)' : ''}
              </text>
            </g>
          )}
          {plot && <path d={plot.path} stroke="var(--accent-strong)" fill="none" strokeWidth="2.4" pointerEvents="none" />}
          {plot &&
            !pending &&
            recordedMarks.map(({ name, times, values }) => (
              <g key={name}>
                {times.map((time, index) => {
                  const value = Number(values[index])
                  if (!contains(range, time) || values[index] == null) return null
                  return (
                    <circle
                      key={time}
                      cx={x(time)}
                      cy={238 - (160 * (value - plot.min)) / (plot.max - plot.min)}
                      r={name === selectedMode ? 5 : 3.5}
                      fill="#d97706"
                      stroke="var(--surface)"
                      strokeWidth="1"
                    >
                      <title>
                        {name} · {stamp(time)} · {value.toLocaleString('ru', { maximumFractionDigits: 3 })} бар
                      </title>
                    </circle>
                  )
                })}
              </g>
            ))}
          {active &&
            !tool &&
            (['start', 'end'] as const).map(
              (edge) =>
                contains(range, active[edge]) && (
                  <g key={edge} style={{ cursor: 'ew-resize' }} transform={'translate(' + x(active[edge]) + ',0)'}>
                    <path d="M0 5V254" stroke={paint(selected)} strokeWidth="2" />
                    <rect x="-6" y="134" width="12" height="33" rx="4" fill={paint(selected)} />
                    <rect data-edge={edge} x="-9" width="18" height="254" fill="transparent" />
                  </g>
                ),
            )}
          {drag && (
            <rect
              x={x(Math.min(drag.origin, drag.now))}
              y="5"
              width={Math.abs(x(drag.now) - x(drag.origin))}
              height="249"
              fill="var(--accent)"
              opacity=".24"
              pointerEvents="none"
            />
          )}
          {hover != null && (
            <path d={'M' + x(hover) + ' 6V254'} stroke="currentColor" strokeDasharray="3 4" pointerEvents="none" />
          )}
        </svg>
        {trace && (
          <div className="trace-indicator">
            <b>Индикаторные диаграммы</b>
            {pending ? (
              <p>Примените правки, чтобы обновить диаграммы и подсветку замеров.</p>
            ) : indicators.length ? (
              <>
                <div className="trace-mini-charts">
                  {indicators.map((diagram) => (
                    <div className="trace-mini-chart" key={diagram.id}>
                      <ChartView
                        chart={diagram}
                        compact
                        excludeMode={false}
                        onExclude={() => {}}
                        selectedPoint={selectedMode}
                        onPointSelect={(name) => {
                          const index = modes.findIndex((mode) => mode.name === name)
                          if (index >= 0) select(index)
                        }}
                      />
                    </div>
                  ))}
                </div>
                <p>Оранжевые точки на записи входят в медиану давления режима.</p>
              </>
            ) : (
              <p>Введите Q для рабочих режимов или возьмите его из записи и примените разметку.</p>
            )}
            <label className="trace-row">
              Рпл абсолютное, бар
              <input
                inputMode="decimal"
                value={reservoir ?? (params.trace_pr ? String(params.trace_pr) : '')}
                onChange={(event) => setReservoir(event.target.value)}
              />
            </label>
            <p>
              Для графиков депрессии нужны Рпл и забойные давления. До пересчёта устьевой записи показано измеренное давление
              от Q.
              {!!params.trace_pr &&
                !reference &&
                !result.charts[0].title.includes('забой') &&
                ' Линия Рпл появится на графике давления на глубине после пересчёта.'}
            </p>
          </div>
        )}
      </div>
      {active && (
        <div className="trace-row">
          <b>{label(selected)}</b>
          {stamp(active.start)} — {stamp(active.end)} · {duration(active)}
          <button className="quiet" onClick={() => setZoom(active)}>
            Увеличить участок
          </button>
          {selected === 'fit' && recovery && (
            <span>
              {(active.start - recovery.start) / 1000} – {(active.end - recovery.start) / 1000} с после остановки
            </span>
          )}
        </div>
      )}
      {!recovery &&
        (proposals ? (
          proposals[0].map((t, i) => (
            <div className="trace-row" key={i}>
              <button className="quiet" onClick={() => markRecovery({ start: utcMs(t), end: utcMs(proposals[1][i]) })}>
                Выбрать КВД · {clock(utcMs(t))} – {clock(utcMs(proposals[1][i]))}
              </button>
              {proposals[3][i]} · +{Number(proposals[2][i]).toFixed(2)} бар
            </div>
          ))
        ) : (
          <p>Остановку автоматически определить не удалось. Если она была, нажмите «Выделить КВД» и протяните по записи.</p>
        ))}
      {recovery && (
        <div className="trace-row">
          <button className="quiet" onClick={() => select('recovery')}>
            КВД · {clock(recovery.start)} – {clock(recovery.end)}
          </button>
          <button
            className="quiet"
            onClick={() => {
              edit({ recovery: undefined, fit: undefined })
              select(0)
              choose(undefined)
            }}
          >
            Убрать КВД
          </button>
          {fit && (
            <button className="quiet" onClick={() => select('fit')}>
              Участок подбора
            </button>
          )}
          <span>
            Проверьте остановку по журналу. После применения ниже появятся кривая и при достаточном числе точек производная
            Бурде.
          </span>
        </div>
      )}
      {trace && modes.length > 0 && (
        <>
          <div className="trace-row">
            <b>Расходы отбора · тыс. м³/сут</b>
            {modes.some((m) => !m.q && m.measured && rateOK(m.measured)) && (
              <button
                className="quiet"
                onClick={() =>
                  edit({
                    modes: modes.map((m) =>
                      !m.q &&
                      m.measured &&
                      rateOK(m.measured) &&
                      !(recovery && m.start < recovery.end && m.end > recovery.start)
                        ? { ...m, q: m.measured }
                        : m,
                    ),
                  })
                }
              >
                Заполнить пустые Q из записи
              </button>
            )}
            Введите Q или вставьте столбец из Excel. Для остановок оставьте поле пустым.
          </div>
          <div className="trace-scroll">
            <table>
              <thead>
                <tr>
                  <th>Режим</th>
                  <th>Начало UTC</th>
                  <th>Конец UTC</th>
                  <th>Длительность</th>
                  <th>Q для расчёта</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {modes.map((m, i) => (
                  <tr key={i} aria-selected={selected === i} onClick={() => select(i)}>
                    <td>
                      <button className="quiet" style={{ borderLeft: '4px solid ' + paint(i) }} onClick={() => select(i)}>
                        {label(i)}
                      </button>
                      <input
                        aria-label={'Название ' + label(i)}
                        value={m.name}
                        onChange={(e) => update(i, { name: e.target.value })}
                      />
                    </td>
                    <td title={stamp(m.start)}>{clock(m.start)}</td>
                    <td title={stamp(m.end)}>{clock(m.end)}</td>
                    <td>{duration(m)}</td>
                    <td>
                      <input
                        aria-label={'Q ' + label(i)}
                        inputMode="decimal"
                        placeholder="—"
                        value={m.q}
                        onFocus={() => select(i)}
                        aria-invalid={!!m.q && !rateOK(m.q)}
                        onChange={(e) => update(i, { q: e.target.value })}
                        onPaste={(e) => {
                          const cells = e.clipboardData
                            .getData('text')
                            .replace(/\r/g, '')
                            .replace(/\n$/, '')
                            .split(/[\n\t]/)
                            .map((s) => s.trim())
                          if (cells.length < 2) return
                          e.preventDefault()
                          if (i + cells.length > modes.length || cells.some((s) => s && !rateOK(s))) {
                            warn('Проверьте количество строк и значения Q. Вставка отменена.')
                            return
                          }
                          edit({ modes: modes.map((a, j) => (cells[j - i] === undefined ? a : { ...a, q: cells[j - i] })) })
                        }}
                      />
                      {m.measured && rateOK(m.measured) && (
                        <button
                          className="quiet"
                          title="Взять последний измеренный расход"
                          onClick={() => update(i, { q: m.measured! })}
                        >
                          Из записи · {m.measured}
                        </button>
                      )}
                    </td>
                    <td>
                      <button
                        className="quiet"
                        aria-label={'Удалить ' + label(i)}
                        onClick={(e) => {
                          e.stopPropagation()
                          edit({ modes: modes.filter((_, j) => j !== i) })
                          select(0)
                        }}
                      >
                        ×
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {recovery && (
        <p>
          Для подбора по Хорнеру выделите участок внутри КВД. Задайте PVT, историю расхода и подтвердите радиальный режим в
          разделе «Интерпретация КВД».
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="trace-row">
        <button
          className="primary"
          onClick={() => {
            try {
              const pr = reservoir === undefined ? Number(params.trace_pr || 0) : Number(reservoir.trim().replace(',', '.'))
              if (!Number.isFinite(pr) || pr < 0 || pr > 3000) throw Error('Укажите Рпл от 0 до 3000 бар.')
              const atmosphericPressure = atmosphere === undefined ? Number(params.atmosphere || 0)
                : Number(atmosphere.trim().replace(',', '.')) * 0.980665
              if (!Number.isFinite(atmosphericPressure) || atmosphericPressure < 0 || atmosphericPressure > 2)
                throw Error('Атмосферное давление должно быть от 0 до 2,039 кгс/см².')
              save(applyDraft({ ...params, trace_pr: pr, atmosphere: atmosphericPressure }, draft))
              setAtmosphere(undefined)
              setReservoir(undefined)
              setDraft(undefined)
            } catch (e) {
              warn((e as Error).message)
            }
          }}
        >
          Применить и пересчитать
        </button>
        {pending && (
          <button
            className="quiet"
            onClick={() => {
              setDraft(undefined)
              setReservoir(undefined)
              setAtmosphere(undefined)
              select(0)
              choose(undefined)
              warn('')
              setZoom(undefined)
            }}
          >
            Отменить правки
          </button>
        )}
        {trace && modes.some((m) => m.q) && !params.trace_convert && (
          <span>После применения включите «Пересчитать на глубину» и проверьте параметры скважины.</span>
        )}
      </div>
    </section>
  )
}
