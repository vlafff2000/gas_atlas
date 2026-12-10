"""Загрузка заключений ГИС через разборщик «Базы ПХГ» и таблицы Атласа."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import io
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import pandas as pd

from .contract import ParamError, plain
from .engine.core import gis_import
from .projects import Conflict
from .research_import import MAX_BYTES
from .research_reports import MAX_PAGES, MAX_PREVIEWS, ocr_file


ADD_TABLES = {
    'Термобарика': 'gis_thermobaric',
    'Заполнение ствола': 'gis_filling',
    'Аннотации': 'gis_annotations',
}


def parse_report(name, content, force_ocr):
    try:
        from pxg_core import gis_report
    except ImportError as exc:
        raise ParamError('Для чтения отчётов ГИС нужна единая сборка ПХГ с модулем «База ПХГ».') from exc
    with TemporaryDirectory() as folder:
        path = Path(folder) / name
        path.write_bytes(content)
        pdf = path.suffix.lower() == '.pdf'
        if pdf:
            try:
                from pypdf import PdfReader
                reader = PdfReader(str(path))
                if reader.is_encrypted or not 1 <= len(reader.pages) <= MAX_PAGES:
                    raise ParamError(f'Нужен PDF без защиты, от 1 до {MAX_PAGES} страниц.')
            except ParamError:
                raise
            except Exception as exc:
                raise ParamError(f'Не удалось открыть PDF: {exc}') from exc
        report = gis_report.parse_file(str(path)) if not (pdf and force_ocr) else None
        scanned = report is not None and any(issue['Код'] == 'pdf_scan' for issue in report.issues)
        source = 'PDF' if pdf else 'Word'
        if pdf and (force_ocr or scanned):
            # Вызов OCR с уникальным именем, разбор с исходным именем, нужным для даты и номера.
            working = path.with_name(uuid4().hex + '.pdf')
            shutil.copyfile(path, working)
            try:
                result = ocr_file(working, force_ocr)
            except ParamError as exc:
                if force_ocr or report is None or report.error or not report.well or report.date is None:
                    raise
                report.issue('warn', 'ocr_unavailable', str(exc))
            else:
                stem = path.stem + '_content_list.json' if result.suffix.lower() == '.json' else path.stem + '.ocr.md'
                sidecar = path.with_name(stem)
                shutil.copyfile(result, sidecar)
                report = gis_report.parse_file(str(sidecar))
                for store in vars(report).values():
                    if isinstance(store, list):
                        for row in store:
                            if isinstance(row, dict) and 'Файл' in row:
                                row['Файл'] = name
                report.file = name
                source = 'OCR MinerU'
        if report.error:
            raise ParamError(f'Отчёт ГИС не прочитан: {report.error}')
        if not report.well or report.date is None:
            raise ParamError('В отчёте ГИС не распознаны номер скважины или дата. Сверьте шапку документа.')
        built, _ = gis_report.build([report])
        return report, built, source


def frames_for_atlas(built, name):
    from pxg_core import gis_export, gis_report
    # У отчёта только с термобарикой сборщик может вернуть пустой свод без шапки.
    packs, intervals = built['Свод'], built['Строки БД']
    frames = gis_export.atlas_tables({
        'Замеры': built['Замеры'],
        'Пачки': packs if not packs.empty else packs.reindex(columns=gis_export.PACKS),
        'Строки': intervals if not intervals.empty else intervals.reindex(columns=gis_export.INTERVALS),
    })
    frames['gis_observations'] = gis_report.with_methods(frames['gis_observations'], built['Комплекс ГИС'])
    for title, kind in ADD_TABLES.items():
        table = built[title]
        if not table.empty:
            frames[kind] = table.reindex(columns=list(gis_report.EN[kind])).rename(columns=gis_report.EN[kind])
    clean, warnings = {}, []
    for kind, table in frames.items():
        if table.empty:
            continue
        frame, notes = gis_import._clean(table, kind, name)
        if not frame.empty:
            clean[kind] = frame.assign(file=name)
        warnings.extend(notes)
    return clean, warnings


def review_fields(tables):
    """Строчная сводка для просмотра. Исходное заключение сохраняется рядом."""
    titles = ('Комплекс ГИС', 'Интервалы', 'ГВК', 'ГВК по датам', 'Термобарика', 'Заполнение ствола',
              'Пластовое давление', 'Доход шаблона', 'Техсостояние', 'Толщина стенок', 'Выводы (текст)',
              'Аннотации', 'Таблицы в отчётах')
    skip = {'Файл', 'Скважина', 'Уверенность', 'Источник', 'Основание', 'Вид'}
    for title in titles:
        for index, row in enumerate(tables[title].to_dict('records'), 1):
            values = [f'{label} — {plain(value)}' for label, value in row.items()
                      if label not in skip and not label.startswith('_') and (isinstance(value, (list, tuple, dict)) or not pd.isna(value)) and str(value) != '']
            yield dict(section=title, label=next((str(row[key]) for key in ('Вид', 'Пачка') if key in row and pd.notna(row[key]) and row[key]), title),
                       row=str(index), value=' · '.join(values), unit='', method=str(row.get('Источник') or ''))


@dataclass
class Review:
    pid: str
    revision: int
    name: str
    content: bytes
    sha: str
    metadata: dict
    tables: dict[str, pd.DataFrame]


class GisReports:
    def __init__(self, projects):
        self.projects = projects
        self.pending = OrderedDict()
        self.lock = Lock()

    def inspect(self, pid, filename, content, force_ocr=False):
        if not content or len(content) > MAX_BYTES:
            raise ParamError('Отчёт ГИС должен занимать от 1 байта до 16 МиБ.')
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', PureWindowsPath(filename).name).strip(' .')[:120] or 'Отчёт'
        if content.startswith(b'%PDF-'):
            if not name.lower().endswith('.pdf'):
                name += '.pdf'
        elif not name.lower().endswith(('.doc', '.docx')):
            raise ParamError('Для отчёта ГИС выберите PDF, DOC или DOCX.')
        if name.lower().endswith('.docx') or content.startswith(b'PK\x03\x04'):
            try:
                with ZipFile(io.BytesIO(content)) as archive:
                    if sum(item.file_size for item in archive.infolist()) > 128 * 1024**2:
                        raise ParamError('Распакованный DOCX превышает 128 МиБ.')
            except BadZipFile as exc:
                raise ParamError('Файл DOCX повреждён.') from exc
        manifest, frames = self.projects.store.load(pid)
        report, built, source = parse_report(name, content, force_ocr)
        tables, warnings = frames_for_atlas(built, name)
        rows = {kind: len(gis_import.merge(frames.get(kind), table, keep_old=True)) - len(frames.get(kind, ()))
                for kind, table in tables.items()}
        sha = hashlib.sha256(content).hexdigest()
        previous = frames.get('gis_report')
        known = previous is not None and bool(previous.sha256.eq(sha).any())
        metadata = dict(name=name, well=gis_import.clean_well(report.well), started=report.date.isoformat(),
                        source=source, method=report.kind or 'ГИС', fields=list(review_fields(built)),
                        comparisons=[], pages=[], issues=[[item['Код'], item['Сообщение']] for item in report.issues]
                        + [['Импорт', warning] for warning in warnings],
                        counts=[dict(label=gis_import.LABELS[kind], extracted=len(table), added=rows[kind])
                                for kind, table in tables.items()])
        token = uuid4().hex
        with self.lock:
            self.pending[token] = Review(pid, manifest['revision'], name, content, sha, metadata, tables)
            while len(self.pending) > MAX_PREVIEWS:
                self.pending.popitem(last=False)
        return {**metadata, 'token': token, 'database_rows': sum(rows.values()),
                'duplicate': bool(tables) and not sum(rows.values()), 'known': known}

    def apply(self, pid, token, append):
        if not isinstance(token, str):
            raise ParamError('Сначала проверьте отчёт.')
        with self.lock:
            review = self.pending.get(token)
        if review is None or review.pid != pid:
            raise ParamError('Предпросмотр устарел. Проверьте отчёт повторно.')
        manifest, frames = self.projects.store.load(pid)
        previous = frames.get('gis_report')
        known = previous is not None and bool(previous.sha256.eq(review.sha).any())
        well = review.metadata['well']
        updates = {}
        added = 0
        if append:
            for kind, table in review.tables.items():
                merged = gis_import.merge(frames.get(kind), table, keep_old=True)
                count = len(merged) - len(frames.get(kind, ()))
                if count:
                    updates[kind] = merged
                    added += count
        if known and not added:
            return dict(project=self.projects.summary(manifest), well=well, message='Этот отчёт ГИС уже сохранён.')
        if manifest['revision'] != review.revision:
            raise Conflict('Проект изменился. Проверьте отчёт повторно.')
        frames.update(updates)
        if not known:
            with TemporaryDirectory() as folder:
                path = Path(folder) / review.name
                path.write_bytes(review.content)
                original = self.projects.store.keep_original(pid, path)
            record = pd.DataFrame([dict(well=well, date=pd.Timestamp(review.metadata['started']), file=review.name,
                                        sha256=review.sha, original=original['file'],
                                        details=json.dumps(review.metadata, ensure_ascii=False))])
            frames['gis_report'] = pd.concat([previous, record], ignore_index=True)
        try:
            saved = self.projects.store.commit(pid, frames, expected=review.revision, action='Импорт отчёта ГИС',
                                                details=dict(well=well, file=review.name, gis_rows=added))
        except ValueError as exc:
            if 'изменен' in str(exc):
                raise Conflict('Проект изменился. Проверьте отчёт повторно.') from exc
            raise
        return dict(project=self.projects.summary(saved), well=well, message=f'Отчёт ГИС сохранён. Добавлено строк: {added}.')
