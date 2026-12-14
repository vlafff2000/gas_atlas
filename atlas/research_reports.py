"""Предпросмотр отчёта ГДИ, сверка с проектом и дозапись подтверждённого исследования."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import re
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic, sleep
from uuid import uuid4

import numpy as np
import pandas as pd

from . import base_model
from .contract import ParamError, plain
from .projects import Conflict
from .research_import import MAX_BYTES

MAX_PAGES = 80
MAX_PREVIEWS = 8


def report_pages(path, force_ocr):
    try:
        from pxg_core import гдис_pdf as reader, ocr_mineru
        from pypdf import PdfReader
    except ImportError as exc:
        raise ParamError('Для PDF нужна сборка с модулем «База ПХГ» и библиотекой pypdf.') from exc
    try:
        document = PdfReader(str(path))
        if document.is_encrypted:
            raise ParamError('Снимите защиту PDF перед загрузкой.')
        if not 1 <= len(document.pages) <= MAX_PAGES:
            raise ParamError(f'Отчёт должен содержать от 1 до {MAX_PAGES} страниц.')
        pages = reader.layout_pages(str(path))
    except ParamError:
        raise
    except Exception as exc:
        raise ParamError(f'Не удалось прочитать PDF: {exc}') from exc
    scan = reader.scan_pages(pages, path.name)
    has_title = any('гидродинамическом' in line.lower() for page in pages for line in page)
    scanned_page = any(len(re.findall(r'\w', ' '.join(page))) < 60 for page in pages)
    if not force_ocr and has_title and scan.items and not scanned_page:
        return scan, pages, 'Текстовый слой PDF'

    pages = ocr_mineru.read_ocr_pages(str(ocr_file(path, force_ocr)))
    return reader.scan_pages(pages, path.name), pages, 'OCR MinerU'


def ocr_file(path, force_ocr):
    """Путь к локальному структурированному результату OCR."""
    try:
        from pxg_ocr import engine
        job = engine.start(str(path), ocr_mode='ocr' if force_ocr else 'auto')
    except (ImportError, ValueError, OSError) as exc:
        raise ParamError(f'Потребовалось OCR. Нужен локальный комплект «Распознавание» (MinerU). {exc}') from exc
    deadline = monotonic() + 600
    while job.state in ('queued', 'running'):
        if monotonic() >= deadline:
            engine.cancel(job.id)
            raise ParamError('Не удалось завершить OCR за 10 минут.')
        sleep(.25)
    if job.state != 'done':
        raise ParamError(job.error or 'Распознавание PDF остановлено.')
    files = engine.collect(job.dir)
    extracted = next((name for name in files['files'] if name.endswith('_content_list.json')), '') or files['md']
    if not extracted:
        raise ParamError('OCR завершилось без таблиц или текста.')
    return job.dir / extracted


def report_values(scan):
    rows = []
    for item in scan.items:
        for index, value in item.values.items():
            if value not in ('', None):
                rows.append(dict(section=item.heading, label=item.label, unit=item.unit, row=index, value=value,
                                 method=item.method))
    return rows


def scalar(scan, label, unit):
    for item in scan.items:
        if item.label.casefold() == label.casefold() and item.unit.strip() == unit:
            text = item.values.get('', '').replace(',', '.')
            if re.fullmatch(r'[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?', text):
                return float(text)
    return None


def study_rows(study, name, sha):
    # Коэффициенты другого метода нельзя подставлять в ΔP² = aQ + bQ².
    a, b = study.a, study.b
    coefficients = (study.method_title == '4' and a is not None and b is not None
                    and math.isfinite(a + b) and min(a, b) >= 0 and a + b > 0)
    common = dict(well=study.well, date=pd.Timestamp(study.started).normalize(), method=study.method_raw,
                  study=study.started.strftime('%H:%M:%S') if study.started.time().isoformat() != '00:00:00' else '',
                  report_started=pd.Timestamp(study.started), a_db=a if coefficients else None, b_db=b if coefficients else None,
                  p_res=study.p_res, file=name, report_sha256=sha)
    rows = []
    for mode in study.modes:
        if not mode.in_calc or mode.q is None or not math.isfinite(mode.q) or mode.q <= 0:
            continue
        p_res, p_bh = study.p_res, mode.p_ip
        if p_bh is None or p_res is None or not math.isfinite(p_res + p_bh) or not 0 < p_bh < p_res:
            continue
        rows.append(dict(common, q=mode.q, p_bh=p_bh, dp2=p_res**2 - p_bh**2, _row=mode.n,
                         report_mode=mode.n))
    if not rows and coefficients:
        rows.append(dict(common, q=None, p_bh=None, dp2=None, _row=0, report_mode=0))
    columns = ('q', 'p_bh', 'p_res', 'dp2', 'a_db', 'b_db')
    frame = pd.DataFrame(rows)
    for key in columns:
        if key in frame:
            frame[key] = pd.to_numeric(frame[key], errors='coerce').astype(float)
    return frame


def matching_studies(frame, well, started):
    if frame is None or frame.empty:
        return False
    same_day = frame.loc[frame.well.astype(str).eq(well) & pd.to_datetime(frame.date).dt.normalize().eq(started.normalize())]
    if same_day.empty:
        return False
    if 'report_started' not in same_day or started == started.normalize():
        return True
    timestamps = pd.to_datetime(same_day.report_started, errors='coerce')
    return bool((timestamps.isna() | timestamps.eq(started) | timestamps.eq(started.normalize())).any())


def well_rows(frames, dataset, well):
    frame = frames.get(dataset)
    return frame.loc[frame.well.astype(str).eq(well)].copy() if frame is not None else pd.DataFrame()


def construction_at(frames, well, started):
    construction = well_rows(frames, 'construction', well)
    if 'date' in construction:
        dates = pd.to_datetime(construction.date, errors='coerce')
        eligible = dates.notna() & dates.dt.normalize().le(started.normalize())
        if eligible.any():
            return construction.loc[dates.eq(dates[eligible].max()) | dates.isna()]
        return construction.loc[dates.isna()]
    return construction


def comparisons(frames, study, scan, diameter, tubing_depth):
    from .passport_card import classify

    started = pd.Timestamp(study.started)
    construction = construction_at(frames, study.well, started)
    tubing = pd.DataFrame()
    perf = []
    if not construction.empty:
        types = construction.element.astype(str).map(classify)
        tubing = construction.loc[types.eq('tubing')].sort_values('bottom_m')
        intervals = construction.loc[types.eq('perf'), ['top_m', 'bottom_m']].dropna()
        perf = sorted({tuple(row) for row in intervals.itertuples(index=False, name=None)})
    bottom = well_rows(frames, 'bottom', study.well)
    if not bottom.empty:
        bottom = bottom.dropna(subset=['date', 'bottom_m']).sort_values('date')
    as_of = bottom.loc[pd.to_datetime(bottom.date).le(started)] if not bottom.empty else bottom
    rows = []

    def add(label, report, project, unit, source, tolerance=.1):
        report, project = (None if pd.isna(value) else plain(value) for value in (report, project))
        if report is None or project is None:
            status = 'Нет значения для сравнения'
        else:
            status = 'Совпадает' if abs(report - project) <= tolerance else 'Расхождение'
        rows.append(dict(parameter=label, report=report, project=project, unit=unit, source=source, status=status))

    add('Внутренний диаметр НКТ', diameter, tubing.iloc[-1].get('inner_diameter_mm') if not tubing.empty else None,
        'мм', 'Конструкция скважины')
    add('Глубина спуска НКТ', tubing_depth, tubing.iloc[-1].bottom_m if not tubing.empty else None,
        'м', 'Конструкция скважины')
    report_bottom = scalar(scan, 'Фактический забой', 'м') or scalar(scan, 'Текущий забой', 'м')
    if report_bottom is not None:
        add('Фактический забой', report_bottom, as_of.iloc[-1].bottom_m if not as_of.empty else None, 'м',
            'Замеры забоя на дату исследования')
    for label, latest in [('Забой на дату исследования', as_of), ('Последний замер забоя', bottom)]:
        row = latest.iloc[-1] if not latest.empty else None
        report_end = max((end for _, end in study.perforations), default=None)
        value = plain(row.bottom_m) if row is not None else None
        status = ('Часть интервала может быть перекрыта' if value < report_end else 'Забой на уровне или ниже низа интервалов') if value is not None and report_end is not None else 'Недостаточно данных'
        rows.append(dict(parameter=label, report=report_end, project=value, unit='м', status=status,
                         source=f'Низ перфорации в отчёте и замер {pd.Timestamp(row.date).date():%d.%m.%Y}' if row is not None else 'Замеры забоя'))
    report_perf = sorted(tuple(interval) for interval in study.perforations)
    rows.append(dict(parameter='Интервалы перфорации', report=report_perf, project=perf, unit='м',
                     source='Конструкция скважины', status=('Совпадает' if len(report_perf) == len(perf) and all(
                         abs(a - c) <= .1 and abs(b - d) <= .1 for (a, b), (c, d) in zip(report_perf, perf)) else 'Расхождение')
                     if report_perf and perf else 'Недостаточно данных'))
    return rows


def pvt_comparison(settings, study, scan):
    source = base_model.data_dir(settings) or base_model.selected(settings)
    row = dict(parameter='PVT сухого газа', report=None, project=None, unit='', source='Базовая модель ГДМ')
    if not source:
        return [dict(row, status='Базовая модель не выбрана')], None
    try:
        from schedule_pxg.gdi_adapt.model_phases import deck_path, model_pvt
        deck = deck_path(source)
        if not deck:
            raise ValueError('Не найден входной файл .data')
        pvt = model_pvt(deck, warn=lambda _: None)
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        return [dict(row, status=str(exc))], None
    if hasattr(pvt, 'tables'):
        return [dict(row, project=f'{len(pvt.tables)} регионов', status='Для сравнения нужен PVTNUM интервалов скважины')], None
    absolute = scalar(scan, 'Абсолютное пластовое давление', 'бар')
    pressure = absolute if absolute is not None else study.p_res * .980665 if study.p_res is not None else None
    viscosity = scalar(scan, 'Динамическая вязкость газа в пластовых условиях', 'мПа·с')
    temperature = scalar(scan, 'Пластовая температура', '°C')
    z = scalar(scan, 'Коэффициент сверхсжимаемости газа в пластовых условиях', 'б. р.')
    table = getattr(pvt, 'pvzg', None)
    model_temp = getattr(pvt, 'pvzg_temperature_c', None)
    status = 'Сверка диапазона'
    if pressure is not None and not pvt.p_min <= pressure <= pvt.p_max:
        status = 'Давление отчёта после пересчёта единиц вне диапазона PVT'
    if pressure is not None and absolute is None:
        status += '. Отсчёт давления в отчёте не подтверждён'
    rows = [dict(row, report=pressure, project=f'{pvt.p_min:g}–{pvt.p_max:g}', unit='бар',
                 source=Path(deck).name, status=status)]
    if not table:
        rows[0]['status'] += '. Для КВД нужна колонка Z из PVZG или лабораторного PVT'
        return rows, None
    same_temp = temperature is not None and math.isclose(temperature, model_temp, abs_tol=.1)
    temp_status = ('Температура совпадает' if same_temp else 'Температура различается'
                   if temperature is not None else 'Температура в отчёте не указана')
    rows.append(dict(row, parameter='Температура газовой таблицы PVZG', report=temperature,
                     project=model_temp, unit='°C', source=Path(deck).name, status=temp_status))
    if absolute is not None and pvt.p_min <= absolute <= pvt.p_max:
        model_pressure, model_z, model_mu = zip(*table)
        for label, measured, values, unit in [('Динамическая вязкость газа', viscosity, model_mu, 'мПа·с'),
                                               ('Коэффициент сверхсжимаемости газа', z, model_z, '')]:
            if measured is None:
                continue
            value = float(np.interp(absolute, model_pressure, values))
            check = ('Совпадает' if math.isclose(measured, value, rel_tol=.01) else 'Расхождение') if same_temp else temp_status
            rows.append(dict(row, parameter=f'{label} при {absolute:g} бар абс.', report=measured,
                             project=round(value, 6), unit=unit, source=Path(deck).name, status=check))
    text = '\n'.join(f'{p:.15g}; {mu:.15g}; {z_value:.15g}' for p, z_value, mu in table)
    if len(text) > 5000 or (temperature is not None and not same_temp):
        return rows, None
    return rows, dict(text=text, temperature=model_temp, source=Path(deck).name)


@dataclass
class Review:
    project: str
    revision: int
    name: str
    content: bytes
    sha: str
    metadata: dict
    rows: pd.DataFrame


class Reports:
    def __init__(self, projects):
        self.projects = projects
        self.pending = OrderedDict()
        self.lock = Lock()

    def inspect(self, pid, filename, content, force_ocr=False):
        if not content.startswith(b'%PDF-') or len(content) > MAX_BYTES:
            raise ParamError('Выберите PDF-отчёт ГДИ размером до 16 МиБ. Расширение файла необязательно.')
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', PureWindowsPath(filename).name).strip(' .')[:120] or 'Отчёт'
        filename = filename if filename.lower().endswith('.pdf') else filename + '.pdf'
        manifest, frames = self.projects.store.load(pid)
        with TemporaryDirectory() as folder:
            path = Path(folder) / ('gdi-' + uuid4().hex + '.pdf')
            path.write_bytes(content)
            scan, pages, source = report_pages(path, force_ocr)
        if not any('гидродинамическ' in line.lower() for page in pages for line in page):
            raise ParamError('Не найден заголовок отчёта о гидродинамическом исследовании.')
        from pxg_core import гдис_карта as mapping
        scan.file = filename
        study = mapping.build_study(scan, mapping.effective(scan, mapping.load_saved(scan.fingerprint))[0])
        if not study.well or study.started is None:
            raise ParamError('Не удалось однозначно определить скважину и дату исследования. Проверьте PDF или включите OCR.')
        sha = hashlib.sha256(content).hexdigest()
        rows = study_rows(study, filename, sha)
        diameter = scalar(scan, 'Внутренний диаметр НКТ', 'мм')
        tubing_depth = scalar(scan, 'Глубина спуска НКТ', 'м')
        formation_temp = scalar(scan, 'Пластовая температура', '°C')
        pvt_rows, pvt_input = pvt_comparison(manifest['settings'], study, scan)
        metadata = dict(name=filename, well=study.well, started=study.started.isoformat(), source=source,
                        method=study.method_raw, reservoir_kgf_cm2=study.p_res, perforations=study.perforations, fields=report_values(scan), pages=['\n'.join(page) for page in pages],
                        comparisons=[*comparisons(frames, study, scan, diameter, tubing_depth), *pvt_rows],
                        pvt_input=pvt_input,
                        issues=[list(issue) for issue in study.issues], diameter_mm=diameter, tubing_depth=tubing_depth, formation_temperature=formation_temp,
                        regimes=[asdict(regime) for regime in study.regimes])
        if study.method_title != '4' and study.a is not None:
            metadata['issues'].append(['Коэффициенты', 'Для ΔP² = aQ + bQ² используются коэффициенты метода 4'])
        duplicate = matching_studies(frames.get('gdi'), study.well, pd.Timestamp(study.started))
        reports = frames.get('gdi_report')
        known = reports is not None and bool(reports.sha256.eq(sha).any())
        token = uuid4().hex
        with self.lock:
            self.pending[token] = Review(pid, manifest['revision'], filename, content, sha, metadata, rows)
            while len(self.pending) > MAX_PREVIEWS:
                self.pending.popitem(last=False)
        return {**metadata, 'token': token, 'database_rows': len(rows.index), 'duplicate': duplicate,
                'known': known}

    def apply(self, pid, token, append):
        if not isinstance(token, str):
            raise ParamError('Сначала проверьте отчёт.')
        with self.lock:
            review = self.pending.get(token)
        if review is None or review.project != pid:
            raise ParamError('Предпросмотр устарел. Проверьте отчёт повторно.')
        manifest, frames = self.projects.store.load(pid)
        reports = frames.get('gdi_report')
        well = review.metadata['well']
        if reports is not None and reports.sha256.eq(review.sha).any():
            if not append or review.rows.empty or matching_studies(frames.get('gdi'), well, pd.Timestamp(review.metadata['started'])):
                return dict(project=self.projects.summary(manifest), well=well, message='Этот отчёт уже сохранён.')
        if manifest['revision'] != review.revision:
            raise Conflict('Проект изменился. Проверьте отчёт повторно.')
        started = pd.Timestamp(review.metadata['started'])
        existing = frames.get('gdi')
        new_rows = 0
        if append and not review.rows.empty and not matching_studies(existing, well, started):
            frames['gdi'] = pd.concat([existing, review.rows], ignore_index=True)
            new_rows = len(review.rows)
        with TemporaryDirectory() as folder:
            path = Path(folder) / review.name
            path.write_bytes(review.content)
            original = self.projects.store.keep_original(pid, path)
        if reports is None or not reports.sha256.eq(review.sha).any():
            document = pd.DataFrame([dict(well=well, date=started.normalize(), file=review.name, sha256=review.sha,
                                          original=original['file'], details=json.dumps(review.metadata, ensure_ascii=False))])
            frames['gdi_report'] = pd.concat([reports, document], ignore_index=True)
        try:
            saved = self.projects.store.commit(pid, frames, expected=review.revision, action='Импорт PDF-отчёта ГДИ',
                                                details=dict(well=well, original=original, gdi_rows=new_rows))
        except ValueError as exc:
            if 'изменен' in str(exc):
                raise Conflict('Проект изменился. Проверьте отчёт повторно.') from exc
            raise
        return dict(project=self.projects.summary(saved), well=well,
                    message=f'Отчёт сохранён. Добавлено строк ГДИ: {new_rows}.')
