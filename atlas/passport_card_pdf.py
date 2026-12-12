"""Страницы карточки паспорта для PDF: те же данные и те же фигуры схемы, что на экране (atlas/passport_card.py)."""
from __future__ import annotations

from typing import Any

from matplotlib import pyplot as plt
from matplotlib.patches import Rectangle

from .rich_text import mpl_text
from .passport_tiles import KRU_STATUS

INK, MUTED, LINE, PANEL = '#1f2937', '#6b7280', '#d1d5db', '#f3f4f6'


def _fmt(value, digits=1) -> str:
    if value is None:
        return '—'
    text = f'{value:,.{digits}f}'.replace(',', ' ').replace('.', ',')
    return text


def draw_schematic(ax, sch: dict[str, Any]) -> None:
    gis = sch.get('gis')
    day = gis['dates'][-1] if gis and gis['dates'] else None          # в PDF — самый свежий замер скважины
    edge = -3.2 - (gis['shift'] if gis else 0)
    ax.set_xlim(edge, 6.6)
    ax.set_ylim(sch['bottom'], sch['top'])
    ax.axis('off')
    if gis:                                    # заголовки и шкала колонок — из данных ядра, как на экране
        for c in gis.get('columns', []):
            ax.text((c['x0'] + c['x1']) / 2, sch['bottom'], c['title'] + (f'\n{day[8:10]}.{day[5:7]}.{day[:4]}' if day and c['key'] == 'kg' else ''),
                    fontsize=6, color=MUTED, ha='center', va='top', weight='bold')
            if c.get('scale'):
                ax.text(c['x0'], sch['top'], f"{c['scale'][0]}", fontsize=6, color=MUTED, ha='center', va='bottom')
                ax.text(c['x1'], sch['top'], f"{c['scale'][1]}", fontsize=6, color=MUTED, ha='center', va='bottom')
    for s in sch['shapes']:
        if s.get('date') and s['date'] != day:
            continue
        if s['t'] == 'frame':
            ax.add_patch(Rectangle((s['x0'], s['y0']), s['x1'] - s['x0'], s['y1'] - s['y0'], fill=False, edgecolor=s['stroke'], linewidth=s['width'] * .75))
        elif s['t'] == 'text':
            if s.get('span', 0) / max(sch['bottom'] - sch['top'], 1) >= .03:       # число Кг — только если интервал достаточно высокий
                ax.text(s['x0'], s['y0'], s['text'], fontsize=6, color=INK, ha='left', va='center')
        elif s['t'] == 'rect':
            hatch = {'slots': '////', 'sand': '....', 'cement': 'xxxx'}.get(s['pattern'])
            ax.add_patch(Rectangle((s['x0'], s['y0']), s['x1'] - s['x0'], s['y1'] - s['y0'], facecolor=s['fill'],
                                   edgecolor='#0f766e' if hatch == '////' else 'none', hatch=hatch, linewidth=0))
        elif s['t'] == 'poly':
            ax.plot([q[0] for q in s['pts']], [q[1] for q in s['pts']], color=s['stroke'], linewidth=s['width'] * .75, solid_joinstyle='miter')
        else:
            ax.plot([s['x0'], s['x1']], [s['y0'], s['y1']], color=s['stroke'], linewidth=s['width'] * .75, solid_capstyle='butt')
    for label in sch['labels']:
        ax.annotate(label['text'], xy=(1.0, label['y']), xytext=(3.2, label['at']), fontsize=8, color=label['color'], va='center',
                    arrowprops={'arrowstyle': '-', 'color': label['color'], 'linewidth': .6, 'shrinkA': 0, 'shrinkB': 0})
    if sch.get('ticks'):                       # сжатые участки: отметки в реальных глубинах на своих позициях
        for pos, real in sch['ticks']:
            ax.plot([edge + .2, edge + .4], [pos, pos], color=MUTED, linewidth=.6)
            ax.text(edge + .15, pos, f'{real:g}', fontsize=7, color=MUTED, ha='right', va='center')
    else:
        step = max(int((sch['bottom'] - sch['top']) / 5 / 10) * 10, 5)
        y = (int(sch['top']) // step + 1) * step
        while y < sch['bottom']:
            ax.plot([edge + .2, edge + .4], [y, y], color=MUTED, linewidth=.6)
            ax.text(edge + .15, y, f'{y:g}', fontsize=7, color=MUTED, ha='right', va='center')
            y += step
    ax.text(edge + .2, sch['top'], 'м', fontsize=7, color=MUTED, ha='left', va='bottom')


def _table(ax, header: list[str], rows: list[list[str]], widths: list[float], size=7.2) -> None:
    ax.axis('off')
    if not rows:
        ax.text(0, .5, 'нет данных', fontsize=8, color=MUTED, va='center')
        return
    table = ax.table(cellText=rows, colLabels=header, colWidths=widths, loc='upper left', cellLoc='center')
    table.auto_set_font_size(False)
    table.set_fontsize(size)
    table.scale(1, 1.35)
    for (r, _), cell in table.get_celld().items():
        cell.set_edgecolor(LINE)
        cell.set_linewidth(.5)
        if r == 0:
            cell.set_facecolor(PANEL)
            cell.set_text_props(weight='bold', color=INK)


def draw_charts_page(card: dict[str, Any], pdf) -> None:
    """Страница графиков: индикаторные диаграммы ГДИ и суточные расходы отбора и закачки."""
    import numpy as np
    daily = card.get('daily') or {}
    diagrams = card.get('gdi_diagrams') or []
    if not diagrams and not any(v.get('date') for v in daily.values()):
        return
    fig = plt.figure(figsize=(8.27, 11.69))
    try:
        fig.text(.06, .965, f"Графики скважины № {card['well']}", fontsize=15, weight='bold', va='top', color=INK)
        ax = fig.add_axes([.10, .60, .85, .30])
        ax.set_title('Индикаторные диаграммы ГДИ (до пяти свежих исследований)', fontsize=9.5, loc='left', color=INK)
        for n, g in enumerate(diagrams[:5]):
            color = plt.cm.tab10(n)
            q = [p[0] for p in g['points']] or [p[0] for o in diagrams[:5] for p in o['points']]
            by_coef = g.get('by_coef', False)
            if not by_coef:
                ax.scatter(q, [p[1] for p in g['points']], s=14, color=color, label=g['date'] + ('' if g['reliable'] else ' (ненадёжное)'))
            if g['a'] is not None and g['b'] is not None and q:
                xs = np.linspace(0, max(q) * 1.05, 41)
                ax.plot(xs, g['a'] * xs + g['b'] * xs ** 2, color=color, linewidth=1.1, linestyle='-.' if by_coef else '-' if g['reliable'] else '--',
                        label=g['date'] + ' (по коэффициентам, без замеров)' if by_coef else None)
        ax.set_xlabel('Дебит q, тыс. м³/сут', fontsize=8)
        ax.set_ylabel(mpl_text('Δp² = p<sub>пл</sub>² − p<sub>заб</sub>²'), fontsize=8)
        ax.tick_params(labelsize=7)
        ax.grid(alpha=.3)
        if diagrams:
            ax.legend(fontsize=7)
        else:
            ax.text(.5, .5, 'нет режимов ГДИ', transform=ax.transAxes, ha='center', color=MUTED)
        for n, (kind, title) in enumerate((('withdrawal', 'Суточный отбор'), ('injection', 'Суточная закачка'))):
            series = daily.get(kind) or {}
            ax = fig.add_axes([.10, .30 - n * .26, .85, .17])
            ax.set_title(title + ', тыс. м³/сут', fontsize=9.5, loc='left', color=INK)
            if series.get('date'):
                import pandas as pd
                ax.plot(pd.to_datetime(series['date']), [np.nan if v is None else v for v in series['volume']], linewidth=.8,
                        color='#0f766e' if kind == 'withdrawal' else '#4f63c9')
                ax.set_ylim(bottom=0)
                ax.grid(alpha=.3)
            else:
                ax.text(.5, .5, 'нет данных', transform=ax.transAxes, ha='center', color=MUTED)
            ax.tick_params(labelsize=7)
        pdf.savefig(fig)
    finally:
        plt.close(fig)


def draw_pages(card: dict[str, Any], project: str, pdf) -> None:
    """Страницы 1–2: карточка скважины и графики. ``pdf`` — PdfPages."""
    fig = plt.figure(figsize=(8.27, 11.69))
    try:
        fig.text(.06, .965, f"Паспорт скважины № {card['well']}", fontsize=19, weight='bold', va='top', color=INK)
        sub = ' · '.join(x for x in (project, card['group'], 'конструкция на ' + card['construction_date'] if card['construction_date'] else '') if x)
        fig.text(.06, .935, sub, fontsize=9, color=MUTED, va='top')
        # Карточки показателей: 4 в ряд
        for n, k in enumerate(card['kpi']):
            col, row = n % 4, n // 4
            x, y = .06 + col * .2325, .885 - row * .075
            fig.patches.append(Rectangle((x, y - .063), .219, .068, transform=fig.transFigure, facecolor=PANEL, edgecolor=LINE, linewidth=.6))
            fig.text(x + .008, y - .005, k['label'], fontsize=6.6, color=MUTED, va='top')
            value = k.get('text') or (_fmt(k['value'], k.get('digits', 1)))
            fig.text(x + .008, y - .022, value, fontsize=13, weight='bold', color=INK, va='top')
            small = ' '.join(x for x in (k.get('unit') if k.get('value') is not None else '', k.get('hint', ''), k.get('extra', '')) if x)
            fig.text(x + .008, y - .047, small, fontsize=6.4, color=MUTED, va='top')
        sch = card['schematic']
        fig.text(.06, .715, 'Забойная часть скважины', fontsize=10.5, weight='bold', color=INK, va='top')
        if sch['items']:
            draw_schematic(fig.add_axes([.06, .395, .46, .30]), sch)
            fig.text(.06, .385, 'Показаны только эксплуатационная колонна, НКТ, фильтр, перфорация, расширка, пакер и забой. '
                     'Ширина условная, диаметры — в подписях.', fontsize=6.4, color=MUTED, va='top', wrap=True)
        else:
            fig.text(.06, .69, sch['notes'][0], fontsize=8.5, color=MUTED, va='top')
        fig.text(.55, .715, 'Сезоны эксплуатации', fontsize=10.5, weight='bold', color=INK, va='top')
        rows = [[('О' if r['kind'] == 'withdrawal' else 'З') + ' ' + r['period'], _fmt(r['volume'], 2), str(r['days']),
                 _fmt(r['max_rate'], 1), _fmt(r['mean_rate'], 1)] for r in card['seasons']][:16]     # таблица идёт от свежего сезона
        _table(fig.add_axes([.55, .395, .40, .30]), ['Сезон (О/З)', 'Объём,\nмлн м³', 'Дни', 'Qmax,\nтыс. м³/сут', 'Qср,\nтыс. м³/сут'],
               rows, [.27, .16, .12, .23, .22])
        fig.text(.06, .345, 'ГДИ за всё время', fontsize=10.5, weight='bold', color=INK, va='top')
        gdi = [[g['date'], g['method'][:26], _fmt(g['a'], 3), _fmt(g['b'], 4), _fmt(g['r2'], 3), _fmt(g['q_max'], 0), _fmt(g['q_free'], 0),
                'да' if g['reliable'] else 'нет'] for g in card['gdi']][-12:]
        _table(fig.add_axes([.06, .17, .89, .16]), ['Дата', 'Метод', 'a', 'b', 'R²', 'Qmax', 'Qсв', 'Надёжно'], gdi,
               [.13, .29, .09, .11, .09, .09, .09, .11])
        pdf.savefig(fig)
    finally:
        plt.close(fig)
    draw_history_pages(card, pdf)
    entries = card['schematic'].get('construction_rows', [])
    for column, title in ((True, 'Колонны и НКТ'), (False, 'Остальные элементы конструкции')):
        selected = [r for r in entries if r['column'] == column]
        for start in range(0, len(selected), 28):
            fig = plt.figure(figsize=(8.27, 11.69))
            try:
                fig.text(.06, .96, f"Скважина № {card['well']} · {title}", fontsize=13, weight='bold', color=INK)
                rows = [[r['element'], *[_fmt(r[k], 1) for k in ('top', 'bottom', 'od', 'id')]]
                        for r in selected[start:start + 28]]
                _table(fig.add_axes([.06, .09, .88, .80]), ['Элемент', 'Начало, м', 'Подошва, м', 'D наруж., мм', 'D внутр., мм'],
                       rows, [.40, .15, .15, .15, .15])
                pdf.savefig(fig)
            finally:
                plt.close(fig)
    draw_charts_page(card, pdf)


def draw_history_pages(card: dict[str, Any], pdf) -> None:
    """История скважины с переносом длинных описаний и продолжением на новой странице."""
    from textwrap import wrap

    krs = card['krs']
    revision = (card.get('tiles') or {}).get('kru')
    if not krs['works'] and not revision and not krs['note']:
        return
    lines = [('Проведённые КРС', True)]
    for work in reversed(krs['works']):
        lines.append((f"{work['year'] or 'Год не указан'}   {work['type'] or 'Тип ремонта не указан'}", True))
        lines.append((work['detail'], False))
    if krs['note']:
        lines.append((krs['note'], False))
    priority = krs.get('priority')
    if priority and priority['value'] is not None:
        lines.append((f"Приоритет КР (подсказка) · {priority['value']:g} {priority['reason']}", False))
    lines.append(('Ревизия КРУ', True))
    if revision:
        lines.extend((f'{season}   {KRU_STATUS[state]}', False)
                     for season, state in zip(revision['columns'], revision['cells']))
        lines.append(('По данным книги КРС. Сведения о ревизии ГСП определяются по отметкам о песке в группе.', False))
    else:
        lines.append(('В загруженных данных нет сведений о ревизии КРУ для скважины.', False))

    wrapped = [(part, bold) for value, bold in lines for part in wrap(value, width=88)]
    for start in range(0, len(wrapped), 41):
        fig = plt.figure(figsize=(8.27, 11.69))
        try:
            fig.text(.06, .95, f"Скважина № {card['well']} · История КРС и ревизии КРУ",
                     fontsize=13, weight='bold', color=INK)
            for i, (line, bold) in enumerate(wrapped[start:start + 41]):
                fig.text(.06, .91 - .021 * i, line, fontsize=9, weight='bold' if bold else 'normal', color=INK)
            pdf.savefig(fig)
        finally:
            plt.close(fig)
