"""Свои подписи осей, заголовка и легенды для выгружаемых графиков — отдельно для каждого типа (модуля).

Поля формы ``label_<модуль>_<поле>``: ``title``, ``x``, ``y``, ``y2`` — заменяют название графика и осей (пусто — как в графике);
``legend`` — строки «что=на что»: фрагмент имени в легенде заменяется (после «=» пусто и имя совпадает целиком — запись
убирается из легенды); ``template`` (только ГДИ) — шаблон записи легенды из полей {дата}, {метод}, {исследование}.
Подписи применяются к уже построенному графику, считать заново ничего не нужно.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

from . import chart_format
from .export_chart import fit_figure

FIELDS = ('title', 'x', 'y', 'y2', 'legend', 'template')
GDI_FIELDS = ('дата', 'метод', 'исследование')
GDI_DEFAULT = '{дата}'
GDI_FULL = '{дата} · {метод} · {исследование}'
CURVE_SUFFIXES = (' · расчет', ' · БД')
DATE = re.compile(r'^\d{2}\.\d{2}\.\d{4}$')


class LabelError(ValueError):
    pass


def parse_rules(text: str) -> List[Tuple[str, str]]:
    rules = []
    for line in str(text or '').splitlines():
        if '=' not in line:
            continue
        old, new = line.split('=', 1)
        if old.strip():
            rules.append((old.strip(), new.strip()))
    return rules


def check(template: str) -> None:
    import string
    try:
        fields = [f for _, f, s, c in string.Formatter().parse(template) if f is not None and (f not in GDI_FIELDS or s or c)]
    except ValueError:
        raise LabelError('Шаблон легенды ГДИ: незакрытая фигурная скобка') from None
    if fields:
        raise LabelError('Неизвестное поле легенды: %s. Допустимы: %s' % (fields[0], ', '.join('{' + f + '}' for f in GDI_FIELDS)))


def configs(form: Mapping[str, Any], modules=None) -> Dict[str, Dict[str, str]]:
    """Непустые настройки подписей по модулям; ошибки шаблона и слишком длинный текст — до построения графиков."""
    found: Dict[str, Dict[str, str]] = {}
    for key, value in form.items():
        if not key.startswith('label_') or not isinstance(value, str) or not value.strip():
            continue
        module, _, field = key[len('label_'):].rpartition('_')
        if field not in FIELDS or not module:
            continue
        if len(value) > (2000 if field == 'legend' else 300):
            raise LabelError('Подпись «%s» слишком длинная' % field)
        found.setdefault(module, {})[field] = value.strip() if field != 'legend' else value
    # ГДИ: по умолчанию в легенде только дата; пустое поле «Запись легенды» возвращает полную запись
    if 'template' not in found.get('gdi', {}):
        found.setdefault('gdi', {})['template'] = GDI_FULL if 'label_gdi_template' in form else GDI_DEFAULT
    for cfg in found.values():
        if 'template' in cfg:
            check(cfg['template'])
    return found


def gdi_label(old: str, template: str) -> str:
    """«10.12.2023 · Установившиеся отборы · 2» → по шаблону из даты, метода и исследования."""
    parts = old.split(' · ')
    if not parts or not DATE.match(parts[0]):
        return old
    date, rest = parts[0], parts[1:]
    method = rest[0] if rest else ''
    study = rest[1] if len(rest) > 1 else ''
    text = template.format_map({'дата': date, 'метод': method, 'исследование': study})
    return re.sub(r'(\s*[·,;]\s*){2,}', ' · ', text).strip(' ·,;-–')


def _rename(old: str, cfg: Mapping[str, str], rules) -> Optional[str]:
    """Новое имя; ``None`` — убрать запись из легенды."""
    suffix = next((s for s in CURVE_SUFFIXES if old.endswith(s)), '')
    base = old[:-len(suffix)] if suffix else old
    if cfg.get('template'):
        base = gdi_label(base, cfg['template'])
    for before, after in rules:
        if base == before and not after:
            return None
        base = base.replace(before, after)
    return base + suffix


def apply(figure, cfg: Mapping[str, str]):
    """Копия графика с подписями из ``cfg`` (см. описание модуля)."""
    fig = copy.deepcopy(figure)
    meta = fig.layout.meta or {}
    wells = ', '.join(map(str, meta.get('wells', [])))
    if cfg.get('title'):
        fig.layout.title.text = cfg['title'].replace('{скважина}', wells)
    if cfg.get('x'):
        fig.layout.xaxis.title.text = cfg['x']
    if cfg.get('y'):
        fig.layout.yaxis.title.text = cfg['y']
    if cfg.get('y2') and 'yaxis2' in fig.layout:
        fig.layout.yaxis2.title.text = cfg['y2']
    rules = parse_rules(cfg.get('legend', ''))
    if rules or cfg.get('template'):
        from .export_chart import format_series_label
        names: Dict[str, Optional[str]] = {}
        for trace in fig.data:
            meta = dict(trace.meta) if isinstance(trace.meta, dict) else {}
            trace.meta = {**meta, 'export_format_series': format_series_label(trace)}
            for attr in ('name', 'legendgroup'):
                old = getattr(trace, attr, None)
                if not old:
                    continue
                if old not in names:
                    names[old] = _rename(old, cfg, rules)
                new = names[old]
                if new is None:
                    if attr == 'name':
                        trace.showlegend = False
                else:
                    setattr(trace, attr, new)
    return fig


class LabelledJob:
    """Задание на график с подписями: всё остальное (имя, модуль) берётся у исходного."""

    def __init__(self, job, cfg: Mapping[str, str], format: Optional[Mapping[str, Any]] = None, branch: Optional[Mapping[str, Any]] = None,
                 response_zero_y2: bool = False):
        self._job, self._cfg, self._format, self._branch = job, cfg, format, branch
        self._response_zero_y2 = response_zero_y2

    def __getattr__(self, name):
        if name.startswith('_'):        # до разбора при передаче процессу ``_job`` ещё нет: без этой проверки — бесконечная рекурсия
            raise AttributeError(name)
        return getattr(self._job, name)

    def render(self, fit: bool = True):
        """``fit=False`` — без подбора шкал: интерактивному предпросмотру подбор делает ``axis_auto.auto_chart`` (с причиной для панели)."""
        figure = self._job.render()
        if self._format:
            figure = chart_format.apply(figure, self._format)
        figure = apply(figure, self._cfg) if self._cfg else figure
        if self._branch:
            from .export_chart import apply_branch_format
            figure = apply_branch_format(figure, self._branch)
        if self._response_zero_y2 and any(getattr(trace, 'yaxis', None) == 'y2' for trace in figure.data):
            # Семейная настройка сильнее ручных границ и шага Y2: иначе ноль может исчезнуть.
            meta = copy.deepcopy(figure.layout.meta) if isinstance(figure.layout.meta, dict) else {}
            axes = meta.setdefault('style', {}).setdefault('axes', {})
            axis = axes.setdefault('y2', {})
            for key in ('min', 'max', 'step', 'major', 'log', 'scale', 'break_lo', 'break_hi'):
                axis.pop(key, None)
            axis['fit'] = 'zero'
            legacy = meta.get('format', {}).get('axes', {}).get('y2', {})
            for key in ('min', 'max', 'step', 'major'):
                legacy.pop(key, None)
            chart = meta['style'].setdefault('chart', {})
            if chart.get('y_intervals') == 1:
                # Одним интервалом нельзя одновременно охватить оба знака и подписать ноль.
                from .engine.core.export import decode_arrays
                import math
                from numbers import Real
                values = [float(v) for trace in figure.data if getattr(trace, 'yaxis', None) == 'y2' and trace.visible not in (False, 'legendonly') and trace.y is not None
                          for v in decode_arrays(trace.y) if isinstance(v, Real) and math.isfinite(float(v))]
                if values and min(values) < 0 < max(values):
                    chart['y_intervals'] = 2
            figure.layout.meta = meta
            figure.layout.yaxis2.type = 'linear'
            figure.layout.yaxis2.rangemode = 'tozero'
        return fit_figure(figure) if fit else figure      # шкалы — после оформления: ручное сильнее подбора


def labelled(plan, form: Mapping[str, Any], prefix: str = ''):
    """План выгрузки, в котором графики модулей с настроенными подписями строятся уже с ними."""
    from dataclasses import replace
    cfgs, formats = configs(form), chart_format.configs(form)
    own = chart_format.parse_overrides(form.get('fmt_overrides'))
    from .chart_style import merge_formats

    documents, individual = chart_format.branch_formats(form), chart_format.chart_documents(form)
    jobs = []
    for job in plan.jobs:
        module = getattr(job, 'module', '') or ''
        look = chart_format.for_module(formats, module)
        if getattr(job, 'name', None) in own:
            look = chart_format.merge(look or chart_format.common(form), own[job.name])
        jobs.append(LabelledJob(job, cfgs.get(module, {}), look, merge_formats(documents.get(module), individual.get(prefix + job.name)),
                                response_zero_y2=module == 'response' and form.get('response_zero_y2', True) is True))
    return replace(plan, jobs=jobs)
