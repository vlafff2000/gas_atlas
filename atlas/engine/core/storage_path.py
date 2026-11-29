"""Где лежат проекты Атласа. Только стандартная библиотека: модуль читают и Атлас (``config``), и меню ПХГ (``pxg_hub``).

Раньше Атлас брал папку ``storage`` рядом с программой, а меню ПХГ — ``Проект/Атлас`` (если ``storage`` не было). Любой запуск
Атласа в обход меню (``Gas_Atlas_6.bat``, ярлык) создавал пустую ``storage``, и меню переключалось на неё: прежний проект
«пропадал», настройки слетали. Теперь обе точки входа пользуются одним выбором:

1. ``GAS_ATLAS_STORAGE`` — явное указание, ничего не угадывается;
2. иначе из двух папок (``storage`` и ``Проект/Атлас``) берётся та, где есть проекты; если проекты в обеих — та, где
   последнее изменение новее, а недостающие проекты другой папки копируются (``adopt``): ничего не удаляется и не переносится;
3. проектов нет нигде: существующая папка, иначе ``Проект/Атлас`` при запуске из меню ПХГ и ``storage`` при прямом запуске.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path
from typing import Iterable, List, Optional

log = logging.getLogger(__name__)

ADOPTED = 'adopted_projects.json'      # в папке-источнике: какие проекты уже скопированы (удалённый в приложении не возвращается)


def project_dirs(path: Path) -> List[Path]:
    try:
        return sorted(p.parent for p in Path(path).glob('projects/*/manifest.json'))
    except OSError:
        return []


def project_id(folder: Path) -> str:
    try:
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        return str(manifest.get('id') or folder.name)
    except (OSError, ValueError, AttributeError):
        return folder.name


def project_folder(root: Path, pid: str) -> Path:
    direct = Path(root) / 'projects' / pid
    if (direct / 'manifest.json').is_file() and project_id(direct) == pid:
        return direct
    found = next((folder for folder in project_dirs(root) if project_id(folder) == pid), None)
    if found is not None:
        return found
    if (direct / 'manifest.json').exists():
        raise FileNotFoundError(pid)
    return direct


def has_projects(path: Path) -> bool:
    return bool(project_dirs(path))


def last_activity(path: Path) -> float:
    """Время последнего изменения проектов папки (по manifest.json: его пишет каждое изменение проекта)."""
    times = []
    for folder in project_dirs(path):
        try:
            times.append((folder / 'manifest.json').stat().st_mtime)
        except OSError:
            continue
    return max(times, default=0.0)


def candidates(root: Path, project: Optional[Path] = None) -> List[Path]:
    """Возможные папки проектов: общая папка единого архива и ``storage`` рядом с программой."""
    root = Path(root)
    if project is None:
        configured = os.environ.get('PXG_PROJECT')
        parents = [Path(configured)] if configured else [root / 'Project', root / 'Проект']
    else:
        parents = [Path(project)]
    shared = [folder / name for folder in parents for name in ('Atlas', 'Атлас')]
    return [*shared, root / 'storage']


def resolve(root: Path, project: Optional[Path] = None, unified: Optional[bool] = None) -> Path:
    """Выбирает хранилище по наличию проектов, включая старые папки."""
    explicit = os.environ.get('GAS_ATLAS_STORAGE', '').strip()
    if explicit:
        return Path(explicit)
    paths = candidates(root, project)
    filled = [p for p in paths if has_projects(p)]
    if filled:
        return max(filled, key=last_activity)
    for existing in paths:
        if existing.is_dir():
            return existing
    if unified is None:
        unified = project is not None or bool(os.environ.get('PXG_PROJECT'))
    return paths[0] if unified else paths[-1]


def others(chosen: Path, root: Path, project: Optional[Path] = None) -> List[Path]:
    """Другие папки с проектами (кроме выбранной): из них ``adopt`` докопирует недостающее."""
    chosen = Path(chosen).resolve()
    return [p for p in candidates(root, project) if p.resolve() != chosen and has_projects(p)]


def adopt(chosen: Path, sources: Iterable[Path]) -> List[str]:
    """Копирует в ``chosen`` проекты из ``sources``, которых там нет. Источник не меняется (кроме списка ``adopted_projects.json``).
    Возвращает идентификаторы скопированных проектов."""
    chosen = Path(chosen)
    copied: List[str] = []
    for source in sources:
        source = Path(source)
        marker = source / ADOPTED
        try:
            done = set(json.loads(marker.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError):
            done = set()
        for folder in project_dirs(source):
            pid = project_id(folder)
            if pid in done:
                continue
            try:
                if (project_folder(chosen, pid) / 'manifest.json').exists():
                    continue
            except FileNotFoundError:
                pass
            target = chosen / 'projects' / folder.name
            if target.exists():
                target = chosen / 'projects' / pid
            if target.exists():
                continue
            tmp = target.with_name(pid + '.adopting')
            try:
                shutil.rmtree(str(tmp), ignore_errors=True)
                tmp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(str(folder), str(tmp))
                os.replace(str(tmp), str(target))
            except OSError:
                log.warning('Проект %s из %s не скопирован', pid, source, exc_info=True)
                shutil.rmtree(str(tmp), ignore_errors=True)
                continue
            copied.append(pid)
            done.add(pid)
        if copied:
            try:
                marker.write_text(json.dumps(sorted(done)), encoding='utf-8')
            except OSError:
                log.warning('Не записан %s', marker, exc_info=True)
    if copied:
        log.warning('В %s добавлены проекты из других папок хранения: %s', chosen, ', '.join(copied))
    return copied
