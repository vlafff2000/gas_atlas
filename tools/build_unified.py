"""Build ONE portable folder with all PXG apps: Gas Atlas + Работа с исходными данными + Карты + ГДМ + Поисковик, one Python 3.13, one launcher menu.

    python tools/build_unified.py windows --scripts ../all_scripts  ->  dist/PXG_Unified_portable_windows_x64.zip
    python tools/build_unified.py linux   --scripts ../all_scripts  ->  dist/PXG_Unified_portable_linux_x64.tar.gz
    python tools/build_unified.py linux   --scripts ../all_scripts --code-only --base-manifest dist/base_manifest.json
                                                                    ->  dist/PXG_Unified_code_update_linux_x64.tar.gz
    python tools/build_unified.py linux   --scripts ../all_scripts --code-only --no-libs --base-manifest dist/base_manifest.json
                                                                    ->  dist/PXG_Unified_update_min_linux_x64.tar.gz

Полная сборка пишет base_manifest.json (что уже лежит в архиве: Python и библиотеки с версиями).
--code-only собирает лёгкий архив обновления: программы и только НОВЫЕ библиотеки (их версии закреплены по манифесту).
Если поменялись Python или версия уже установленной библиотеки, лёгкий архив не собирается: нужен полный архив.
--code-only --no-libs собирает сверхлёгкий архив: только код программ, без библиотек и без документации/примеров. Если нужна хоть одна
библиотека, которой нет в полном архиве, он не собирается: «Нужен лёгкий или полный архив».

Runtime, wheels and the application files of Gas Atlas come from tools/build_portable.py (same pins, glibc 2.17 / Windows 10+);
the files and launchers of the other apps come from a checkout of the repository all_scripts. The separate archives of both
repositories are not touched.
"""
import csv
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bp = load(HERE / 'build_portable.py', 'atlas_build_portable')
NAME = 'PXG_Unified'
BASE_MANIFEST = 'base_manifest.json'
FULL_NEEDED = 'Нужен полный архив PXG_Unified_portable_*'
LIGHT_NEEDED = 'Нужен лёгкий архив PXG_Unified_code_update_* или полный PXG_Unified_portable_*'
# В сверхлёгкий архив не идут: документация, примеры, история изменений (программам не нужны).
MIN_SKIP = ('docs', 'examples', 'CHANGES_v5.md', 'CHANGES_UI_update.md')
SCRIPTS_INCLUDE = ['pxg_base', 'gsp_maps', 'pxg_finder', 'pxg_ocr', 'pxg_core', 'schedule_pxg', 'tnav_results', 'apps']
HUB_WINDOWS = {'PXG_Hub.bat': 'rem Все приложения ПХГ: меню (окно или браузер).\r\n"%~dp0python\\python.exe" -s -X utf8 -m pxg_hub %*'}
HUB_LINUX = {'pxg_hub.sh': '# Все приложения ПХГ: меню в браузере. На РЕД ОС: bash pxg_hub.sh в этой папке.\nexec "$PY" -s -X utf8 -m pxg_hub --browser "$@"'}
DIAG_LINUX = {'diagnostika_zapuska.sh': r"""# Диагностика запуска одним файлом: bash diagnostika_zapuska.sh (без аргументов). Результат: logs/diagnostika_zapuska.txt, пришлите этот файл.
OUT="$PWD/logs/diagnostika_zapuska.txt"
{
echo "== Система"; cat /etc/os-release 2>/dev/null | head -4; uname -srm; ldd --version 2>&1 | head -1; echo "оболочка: $BASH_VERSION"
echo; echo "== Папка и диск"; echo "$PWD"; ls -ld . python python/bin 2>&1; findmnt -T . -o TARGET,FSTYPE,OPTIONS 2>/dev/null || mount | grep " $(df . | tail -1 | awk '{print $NF}') "
echo "(если в OPTIONS есть noexec — программы с этого диска запускать нельзя: скопируйте папку в домашний каталог)"
echo; echo "== Встроенный Python"; ls -l python/bin/python3.13 python/bin/python3 2>&1; head -c 20 python/bin/python3.13 | od -c | head -2
ldd python/bin/python3.13 2>&1 | head -12
python/bin/python3.13 -c "import sys;print(sys.version);print(sys.prefix)" 2>&1
echo; echo "== Концы строк запускалок (число символов CR; должно быть 0)"
for f in *.sh; do printf '%s: %s\n' "$f" "$(tr -cd '\r' < "$f" | wc -c)"; done
echo; echo "== Права"; ls -l *.sh | head -20
echo; echo "== Библиотеки (импорт)"
for m in numpy pandas scipy pxg_hub atlas; do printf '%s: ' "$m"; python/bin/python3.13 -s -c "import $m;print('ok')" 2>&1 | tail -1; done
if [ -d ocr/python ]; then echo; echo "== OCR"; ocr/python/bin/python3.13 -s -c "import mineru, onnxruntime;print('ok', onnxruntime.__version__)" 2>&1 | tail -3; fi
echo; echo "== Пробный запуск меню (10 с)"
timeout 10 python/bin/python3.13 -s -X utf8 -m pxg_hub --help 2>&1 | head -15
echo; echo "== Журналы запусков"; ls -l logs 2>&1 | head; tail -n 15 logs/launch_*.log 2>/dev/null
} > "$OUT" 2>&1
echo "Готово. Пришлите файл: $OUT"
"""}
SHORTCUTS_WINDOWS = ('rem Ярлыки всех приложений на рабочем столе (убрать: --remove).\r\n'
                     '"%~dp0python\\python.exe" -s -X utf8 tools\\desktop_shortcuts.py %*\r\n'
                     '"%~dp0python\\python.exe" -s -X utf8 -m pxg_core.desktop_shortcuts %*\r\n'
                     'echo.\r\necho Нажмите любую клавишу, чтобы закрыть окно.\r\npause >nul\r\nexit /b 0')
SHORTCUTS_LINUX = ('# Ярлыки всех приложений на рабочем столе: bash sozdat_yarlyki.sh (убрать: bash sozdat_yarlyki.sh --remove).\n'
                   'pxg_report "Ярлыки ПХГ" bash -c \'"$0" -s -X utf8 tools/desktop_shortcuts.py "$@"; "$0" -s -X utf8 -m pxg_core.desktop_shortcuts "$@"\' "$PY" "$@"')
README = '''ПХГ — все приложения в одной папке ({target})
=============================================

Python 3.13 и все библиотеки лежат в папке python. Устанавливать и подключаться к интернету не нужно.

1. Распакуйте архив в любую папку, куда у вас есть права на запись ({example}).
2. Запустите {hub} — откроется меню: «Газовый атлас», «Работа с исходными данными», «Карты», «ГДМ», «Поисковик».
   Кнопка «Открыть» запускает приложение и открывает его; «Закрыть все» останавливает всё.
3. Все приложения кладут данные в одну папку «Проект» рядом с программой (другое место: переменная PXG_PROJECT):
   Атлас — Project/Atlas, Работа с исходными данными — Project/pxg_runs, Карты — Project/Maps, ГДМ — Project/Schedule, журналы — Project/logs.
   Если рядом с программой уже есть папка storage (проекты Атласа), Атлас продолжает работать с ней.
4. Приложения знают адреса друг друга (переменные PXG_APP_URLS, PXG_MAPS_URL).
5. {shortcuts} — один раз создаёт ярлыки на рабочем столе. Папку после этого не переносите.
6. Отдельные запускалки приложений ({atlas} и др.) тоже работают.
{note}'''


def scripts_requirements(scripts, lock_names):
    extra = []
    for line in (scripts / 'requirements.txt').read_text(encoding='utf-8').splitlines():
        line = line.split('#', 1)[0].strip()
        if line and ';' not in line and line.lower() not in lock_names:
            extra.append(line)
    # Пакеты ставятся без зависимостей, поэтому зависимости нужных пакетов перечислены здесь: odfpy тянет defusedxml, pdfplumber и «Распознавание» — pypdfium2,
    # pdfplumber — pdfminer.six (без него PDF с текстом не читаются: No module named 'pdfminer'), pdfminer.six — charset-normalizer и cryptography (она — cffi, pycparser).
    # У всех есть колёса manylinux2014 (glibc 2.17, РЕД ОС 7.3) под Python 3.13.
    more = ['defusedxml', 'pypdfium2', 'pdfminer.six==20260107', 'charset-normalizer', 'cryptography', 'cffi', 'pycparser']
    return extra + [r for r in more if r.split('=')[0].lower() not in lock_names and r.lower() not in (e.lower() for e in extra)]


def copy_scripts(scripts, folder):
    names = bp.tracked_files(scripts, SCRIPTS_INCLUDE)
    have = set(names)
    missing = sorted(n[:-len('package.json')] + 'dist' for n in names if n.endswith('/web/package.json') and n[:-len('package.json')] + 'dist/index.html' not in have)
    if missing:  # интерфейс приложения не собран: в архив ушёл бы только Python, окно осталось бы старым
        raise SystemExit('Не собран интерфейс (npm ci && npm run build): ' + ', '.join(missing))
    count = 0
    for name in names:
        dest = folder / name
        if dest.exists():
            raise SystemExit('Файл есть в обоих репозиториях: ' + name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(scripts / name), str(dest))
        count += 1
    icons = folder / 'icons'  # значки all_scripts лежат в icons/, значки Атласа в tools/icons
    icons.mkdir(exist_ok=True)
    for item in (scripts / 'tools' / 'icons').iterdir():
        shutil.copy2(str(item), str(icons / item.name))
    print('Файлов остальных приложений: %d' % count, flush=True)


def write_launchers(target, folder, sp):
    windows = target == 'windows'
    bp.write_launchers(target, folder)  # Атлас
    launchers = dict(sp.WINDOWS_LAUNCHERS if windows else sp.LINUX_LAUNCHERS)
    launchers.update(HUB_WINDOWS if windows else HUB_LINUX)
    if not windows:
        launchers.update(DIAG_LINUX)
    launchers['Sozdat_yarlyki.bat' if windows else 'sozdat_yarlyki.sh'] = SHORTCUTS_WINDOWS if windows else SHORTCUTS_LINUX
    for name, body in launchers.items():
        if windows:
            (folder / name).write_bytes((bp.WINDOWS_PREFIX + body + bp.WINDOWS_SUFFIX).encode('utf-8'))
        else:
            path = folder / name
            path.write_bytes((bp.LINUX_PREFIX + getattr(sp, 'REPORT_SH', '') + body + '\n').encode('utf-8'))  # байтами: на Windows write_text дал бы CRLF
            path.chmod(0o755)
    if not windows and hasattr(sp, 'write_twins'):
        sp.write_twins(folder)  # .desktop для двойного щелчка без терминала
    text = README.format(
        target='Windows' if windows else 'Linux x86_64, glibc 2.17+ (РЕД ОС 7.3 и новее)', example='C:\\PXG' if windows else '~/PXG',
        hub='PXG_Hub.bat' if windows else 'pxg_hub.sh', shortcuts='Sozdat_yarlyki.bat' if windows else 'sozdat_yarlyki.sh',
        atlas='Gas_Atlas_6.bat' if windows else 'gas_atlas_6.sh', note=bp.WINDOWS_NOTE if windows else bp.LINUX_NOTE)
    if windows:
        (folder / 'ПРОЧТИТЕ.txt').write_bytes(text.replace('\n', '\r\n').encode('utf-8-sig'))
    else:
        (folder / 'ПРОЧТИТЕ.txt').write_text(text, encoding='utf-8')


UPDATE_NOTE = """Обновление программ ПХГ (без Python)
===================================

1. Закройте меню ПХГ и все окна приложений.
2. Распакуйте этот архив поверх папки PXG_Unified: программы заменятся.
3. Новые библиотеки, если они есть, уже внутри архива (список в LIBS_ADDED.txt): они добавятся в папку python.
   Отдельно их распаковывать не нужно.

Папки Project (либо прежняя папка Проект) и storage (проекты и настройки Атласа), а также остальной python не трогаются; в архиве их нет.
Атлас, запущенный и из меню, и напрямую, использует одну и ту же папку проектов. Файлы, удалённые из программ, остаются.
Если сборка сообщила «Нужен полный архив», скачайте PXG_Unified_portable_* и распакуйте его заново.
"""


def norm(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def write_fingerprint(folder, target, spec, libs):
    """Отпечаток Python и библиотек полного архива, для справки."""
    digest = hashlib.sha256('\n'.join([spec['sha256'], '3.13.16'] + sorted(libs)).encode('utf-8')).hexdigest()[:16]
    text = 'Отпечаток Python и библиотек полного архива: %s\n' % digest
    (folder / 'VERSION_LIBS.txt').write_text(text, encoding='utf-8')
    print('Отпечаток библиотек: ' + digest, flush=True)


UPDATE_NOTE_MIN = """Обновление программ ПХГ (сверхлёгкое: только код, без библиотек)
=================================================================

1. Закройте меню ПХГ и все окна приложений.
2. Распакуйте этот архив поверх папки PXG_Unified: программы заменятся.
3. Библиотек в архиве нет: используются те, что уже стоят в папке python.

Папки Project (либо прежняя папка Проект) и storage (проекты и настройки Атласа) и папка python не трогаются; в архиве их нет.
Документации и примеров в этом архиве нет (они остаются прежними). Файлы, удалённые из программ, остаются.
Если сборка сообщила «Нужен лёгкий архив» или «Нужен полный архив», этот архив недостаточен:
скачайте PXG_Unified_code_update_* (новые библиотеки внутри) или PXG_Unified_portable_* (всё заново).
"""


def write_update_note(folder, target, minimal=False):
    note = UPDATE_NOTE_MIN if minimal else UPDATE_NOTE
    if target == 'windows':
        (folder / 'ОБНОВЛЕНИЕ.txt').write_bytes(note.replace('\n', '\r\n').encode('utf-8-sig'))
    else:
        (folder / 'ОБНОВЛЕНИЕ.txt').write_text(note, encoding='utf-8')


def require_no_new_libs(libs, base):
    """Сверхлёгкий архив не везёт библиотек: все нужные (с теми же версиями) уже должны быть в полном архиве."""
    missing = sorted(line for line in libs if line not in set(base['requirements']))
    if missing:
        raise SystemExit(LIGHT_NEEDED + ': нужны библиотеки, которых нет в установленной базе: ' + ', '.join(missing[:10]))


def git_head(repo):
    """Коммит репозитория, из которого собран архив; «неизвестно», если это не git-репозиторий."""
    try:
        return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=str(repo), text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return 'неизвестно'


def write_build_info(folder, scripts):
    """ВЕРСИЯ_СБОРКИ.txt: коммиты обоих репозиториев и файл интерфейса Атласа, чтобы сверить архив с ветками."""
    index = (ROOT / 'atlas' / 'web' / 'dist' / 'index.html').read_bytes()
    bundles = sorted(set(re.findall(rb'assets/[^"\']+\.js', index)))
    text = ('Сборка архива ПХГ\n'
            'Газовый атлас (gas_atlas): %s\n'
            'Остальные приложения (all_scripts): %s\n'
            'Интерфейс Атласа, index.html (sha256): %s\n'
            'Файлы интерфейса: %s\n') % (
        git_head(ROOT), git_head(scripts), hashlib.sha256(index).hexdigest(),
        ', '.join(b.decode('ascii') for b in bundles))
    (folder / 'ВЕРСИЯ_СБОРКИ.txt').write_text(text, encoding='utf-8')


def installed_dists(site):
    """Пакеты в папке site: {имя в нижнем регистре: (имя из METADATA, версия, папка .dist-info)}."""
    found = {}
    for info in sorted(site.glob('*.dist-info')):
        name = version = None
        for line in (info / 'METADATA').read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('Name: ') and name is None:
                name = line[len('Name: '):].strip()
            elif line.startswith('Version: ') and version is None:
                version = line[len('Version: '):].strip()
            if name and version:
                break
        found[norm(name)] = (name, version, info)
    return found


def write_base_manifest(out, target, spec, libs, site):
    """Что уже лежит в полном архиве. По нему лёгкий архив решает, какие библиотеки добавить и когда нужен полный архив."""
    data = {'target': target, 'runtime_sha256': spec['sha256'], 'requirements': sorted(libs),
            'installed': {key: version for key, (name, version, info) in installed_dists(site).items()}}
    out.mkdir(parents=True, exist_ok=True)
    (out / BASE_MANIFEST).write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding='utf-8')
    print('Манифест библиотек: %d пакетов' % len(data['installed']), flush=True)


def load_base(path, target, spec, libs):
    """Манифест последнего полного архива. Если поменялись Python или версии библиотек, лёгкий архив не собирается."""
    if not path.is_file():
        raise SystemExit(FULL_NEEDED + ': нет манифеста полного архива (запустите «Единый архив ПХГ» вручную)')
    base = json.loads(path.read_text(encoding='utf-8'))
    if base['target'] != target or base['runtime_sha256'] != spec['sha256']:
        raise SystemExit(FULL_NEEDED + ': изменился Python')
    changed = sorted(set(base['requirements']) - set(libs))
    if changed:
        raise SystemExit(FULL_NEEDED + ': изменились библиотеки: ' + ', '.join(changed[:10]))
    return base


# Библиотеки, которые лёгкий архив везёт всегда, даже если они уже есть в манифесте полного архива: лёгкий ставится самодостаточно
# (OCR и разбор отчётов работают, даже если база у пользователя старее). Версии при этом берутся из манифеста.
ALWAYS_IN_UPDATE = {'pillow', 'pypdfium2', 'cryptography', 'cffi', 'pycparser', 'pdfminer-six', 'pdfplumber', 'charset-normalizer', 'defusedxml', 'odfpy'}


def add_new_libraries(spec, libs, base, site, workdir, always=ALWAYS_IN_UPDATE):
    """Ставит только новые библиотеки. Уже установленные закреплены на своих версиях (constraints), поэтому
    новая библиотека не может молча заменить старую. Возвращает список добавленных пакетов и кладёт их файлы в site."""
    known = set(base['requirements'])
    forced = {norm(name) for name in always}
    new = [line for line in libs if line not in known]
    # уже стоящие в полном архиве библиотеки из ALWAYS_IN_UPDATE: ставятся на тех же версиях и БЕЗ зависимостей (как в полном архиве;
    # иначе pip спорит с закреплёнными версиями: cryptography требует cffi>=2, а в Windows-базе закреплён cffi 1.17.1)
    again = [line for line in libs if line in known and norm(re.match(r'[A-Za-z0-9._-]+', line).group(0)) in forced]
    if not new and not again:
        return []
    constraints = workdir / 'constraints.txt'
    constraints.write_text(''.join('%s==%s\n' % (key, version) for key, version in sorted(base['installed'].items())), encoding='utf-8')
    reqs = workdir / 'new.txt'
    reqs.write_text('\n'.join(new) + '\n', encoding='utf-8')
    reqs_again = workdir / 'again.txt'
    reqs_again.write_text('\n'.join(again) + '\n', encoding='utf-8')
    wheels = workdir / 'wheels'
    wheels.mkdir()
    for line in new + again:
        if norm(re.match(r'[A-Za-z0-9._-]+', line).group(0)) in bp.SDIST_ONLY:
            subprocess.check_call([sys.executable, '-m', 'pip', 'wheel', '--disable-pip-version-check', '--no-deps', '--use-pep517',
                                   '-w', str(wheels), line])
    tmp_site = workdir / 'site'
    for requirements, extra_args in ((reqs, []), (reqs_again, ['--no-deps'])):
        if requirements is reqs and not new or requirements is reqs_again and not again:
            continue
        command = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-compile', '--target', str(tmp_site),
                   '--only-binary=:all:', '--python-version', '3.13', '--implementation', 'cp', '--abi', 'cp313',
                   '--find-links', str(wheels), '-c', str(constraints), '-r', str(requirements)] + extra_args
        for platform in spec['platforms']:
            command += ['--platform', platform]
        if subprocess.call(command) == 0:
            continue
        raise SystemExit('Новые библиотеки не ставятся поверх установленных версий (см. вывод pip). '
                         'Если причина в версиях, нужен полный архив PXG_Unified_portable_*.')
    added = []
    for key, (name, version, info) in sorted(installed_dists(tmp_site).items()):
        if key in base['installed']:
            if base['installed'][key] != version:
                raise SystemExit(FULL_NEEDED + ': изменилась версия ' + name)
            if key not in forced:
                continue
        added.append('%s==%s' % (name, version))
        for row in csv.reader((info / 'RECORD').read_text(encoding='utf-8').splitlines()):
            rel = row[0] if row else ''
            if not rel or rel.startswith(('/', 'bin/')) or '..' in Path(rel).parts:
                continue  # скрипты запуска и пути вне папки site в архив не идут
            if (tmp_site / rel).is_file():
                (site / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(tmp_site / rel), str(site / rel))
    return added


def write_added_note(folder, added):
    text = ('Новые библиотеки, уже добавленные в папку python:\n' + '\n'.join(added) + '\n') if added else 'Новых библиотек нет.\n'
    (folder / 'LIBS_ADDED.txt').write_text(text, encoding='utf-8')


def compile_check(folder):
    import compileall
    if not compileall.compile_dir(str(folder), quiet=1, force=True):
        raise SystemExit('В программах есть ошибки синтаксиса: архив не собран')
    print('Синтаксис программ проверен', flush=True)


# Стандартная библиотека, без которой меню и приложения не запускаются (проверяется до упаковки архива).
STDLIB_CHECK = ['urllib/parse.py', 'urllib/request.py', 'http/server.py', 'email/utils.py', 'json/__init__.py',
                'logging/__init__.py', 'xml/etree/ElementTree.py', 'zipfile/__init__.py', 'encodings/utf_8.py']


def check_runtime(folder, target):
    lib = folder / 'python' / ('Lib' if target == 'windows' else 'lib/python3.13')
    missing = [name for name in STDLIB_CHECK if not (lib / name).is_file()]
    if target == 'windows':  # pywin32.pth: каждая строка-путь должна существовать, иначе Python пишет ошибку при каждом запуске
        site = lib / 'site-packages'
        for line in (site / 'pywin32.pth').read_text(encoding='utf-8').splitlines():
            line = line.strip().replace('\\', '/')
            if line and not line.startswith(('#', 'import ')) and not (site / line).is_dir():
                missing.append('pywin32.pth: ' + line)
        if not (site / 'win32' / 'lib' / 'pywin32_bootstrap.py').is_file():
            missing.append('win32/lib/pywin32_bootstrap.py')
    if missing:
        raise SystemExit('В сборке не хватает файлов Python: ' + ', '.join(missing))
    print('Стандартная библиотека и pywin32 на месте', flush=True)


def archive(target, folder, out, code_only=False, minimal=False):
    bp.check_no_user_data(folder)
    out.mkdir(parents=True, exist_ok=True)
    # Архив обновления кладёт файлы в корень: распаковывается поверх папки PXG_Unified, а не рядом с ней.
    top = Path() if code_only else Path(NAME)
    prefix = ('PXG_Unified_update_min' if minimal else 'PXG_Unified_code_update') if code_only else 'PXG_Unified_portable'
    if target == 'windows':
        path = out / (prefix + '_windows_x64.zip')
        with zipfile.ZipFile(str(path), 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for item in sorted(folder.rglob('*')):
                if item.is_file():
                    z.write(str(item), str(top / item.relative_to(folder)))
    else:
        path = out / (prefix + '_linux_x64.tar.gz')
        with tarfile.open(str(path), 'w:gz') as t:
            if code_only:
                for item in sorted(folder.rglob('*')):
                    t.add(str(item), arcname=str(item.relative_to(folder)), recursive=False)
            else:
                bp.add_tree(t, folder, NAME)
    print('Готово: %s (%.0f МБ)' % (path, path.stat().st_size / 2**20), flush=True)


def smoke_test(folder):
    import os
    python = folder / 'python' / ('python.exe' if os.name == 'nt' else 'bin/python3.13')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(PYTHONNOUSERSITE='1', MPLBACKEND='Agg', GAS_ATLAS_STORAGE=tempfile.mkdtemp())
    code = ('import sys, atlas.api, pxg_hub, pandas, scipy, pyarrow, matplotlib, python_calamine, xlsxwriter, odf, pxg_core.расходы_файлы;'
            + ('import webview, win32api, win32com.shell.shell;' if os.name == 'nt' else '') +
            'atlas.api.create_app();import pxg_base.api as a;a.build_app();import gsp_maps.api as m;m.build_app();'
            'import schedule_pxg.api as s;s.build_app();import pxg_finder.api as f;f.build_app();assert sys.prefix.startswith({!r}), sys.prefix;print("ok", sys.version.split()[0])').format(str(folder))
    try:
        subprocess.check_call([str(python), '-s', '-c', code], cwd=str(folder), env=env)
    finally:
        shutil.rmtree(env['GAS_ATLAS_STORAGE'], ignore_errors=True)


def main(argv=None):
    import argparse
    import os
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('target', choices=sorted(bp.RUNTIMES))
    parser.add_argument('--scripts', default=str(ROOT.parent / 'all_scripts'), help='папка с репозиторием all_scripts')
    parser.add_argument('--out', default=str(ROOT / 'dist'))
    parser.add_argument('--cache', default=str(ROOT / 'build' / 'cache'))
    parser.add_argument('--code-only', action='store_true', help='лёгкий архив обновления: программы и новые библиотеки')
    parser.add_argument('--no-libs', action='store_true', help='сверхлёгкий архив (с --code-only): только код, без библиотек, документации и примеров')
    parser.add_argument('--with-ocr', help='папка ocr (tools/build_ocr_layer.py): кладётся в тот же единый архив (только полная сборка; для linux — папка от build_ocr_layer.py --target linux)')
    parser.add_argument('--base-manifest', help='base_manifest.json последнего полного архива (нужен для --code-only)')
    args = parser.parse_args(argv)
    if args.code_only and not args.base_manifest:
        parser.error('для --code-only нужен --base-manifest')
    if args.no_libs and not args.code_only:
        parser.error('--no-libs только вместе с --code-only')
    ocr_python = Path(args.with_ocr or '.') / 'python' / ('python.exe' if args.target == 'windows' else 'bin/python3.13')
    if args.with_ocr and (args.code_only or not ocr_python.is_file()):
        parser.error('--with-ocr: только полная сборка и готовая папка ocr своей ОС (tools/build_ocr_layer.py, для linux --target linux): нет %s' % ocr_python)
    scripts = Path(args.scripts).resolve()
    sp = load(scripts / 'tools' / 'build_portable.py', 'scripts_build_portable')

    if not (ROOT / 'atlas' / 'web' / 'dist' / 'index.html').exists():
        sys.exit('Нет собранного интерфейса atlas/web/dist: выполните cd web && npm ci && npm run build.')
    spec = bp.RUNTIMES[args.target]
    build = ROOT / 'build' / ('unified_' + args.target)
    shutil.rmtree(str(build), ignore_errors=True)
    folder = build / NAME
    folder.mkdir(parents=True)

    lock_requirements = bp.requirements_for
    lock_names = {r.split('=')[0].lower() for r in lock_requirements(args.target)}
    extra = scripts_requirements(scripts, lock_names)
    full_libs = lock_requirements(args.target) + extra
    bp.SKIP_TOOLS.add('tools/build_unified.py')
    bp.INCLUDE.append('pxg_hub')
    bp.SDIST_ONLY.add('odfpy')

    if args.code_only:
        base = load_base(Path(args.base_manifest), args.target, spec, full_libs)
        python_dir = folder / 'python'
        if args.no_libs:
            require_no_new_libs(full_libs, base)
            bp.INCLUDE[:] = [name for name in bp.INCLUDE if name not in MIN_SKIP]
        else:
            with tempfile.TemporaryDirectory() as tmp:
                added = add_new_libraries(spec, full_libs, base, python_dir / spec['site'], Path(tmp))
            if not added:
                shutil.rmtree(str(python_dir), ignore_errors=True)
            write_added_note(folder, added)
        bp.copy_application(folder)
        copy_scripts(scripts, folder)
        write_launchers(args.target, folder, sp)
        write_update_note(folder, args.target, args.no_libs)
        write_build_info(folder, scripts)
        compile_check(folder)
        for cache in folder.rglob('__pycache__'):
            shutil.rmtree(str(cache), ignore_errors=True)
        archive(args.target, folder, Path(args.out), code_only=True, minimal=args.no_libs)
        shutil.rmtree(str(build), ignore_errors=True)
        return 0

    write_fingerprint(folder, args.target, spec, full_libs)
    runtime = bp.fetch(spec['url'], spec['sha256'], Path(args.cache))
    python_dir = folder / 'python'
    python_dir.mkdir(parents=True)
    bp.unpack_runtime(args.target, runtime, python_dir)
    shutil.copy2(str(folder / 'VERSION_LIBS.txt'), str(python_dir / 'VERSION_LIBS.txt'))  # в python/ код-архив не заходит

    bp.requirements_for = lambda target: full_libs
    with tempfile.TemporaryDirectory() as tmp:
        bp.install_packages(args.target, python_dir / spec['site'], Path(tmp))
    for stray in (python_dir / spec['site']).glob('*.whl'):  # копии колёс в site-packages ничего не импортируют
        stray.unlink()
    write_base_manifest(Path(args.out), args.target, spec, full_libs, python_dir / spec['site'])
    bp.copy_application(folder)
    copy_scripts(scripts, folder)
    if args.with_ocr:
        shutil.copytree(args.with_ocr, str(folder / 'ocr'))  # движок распознавания лежит в том же архиве: pxg_ocr находит папку ocr рядом с программой
    write_launchers(args.target, folder, sp)
    check_runtime(folder, args.target)
    write_build_info(folder, scripts)
    if (args.target == 'windows') == (os.name == 'nt'):
        smoke_test(folder)
        shutil.rmtree(str(folder / 'logs'), ignore_errors=True)
    for cache in folder.rglob('__pycache__'):
        shutil.rmtree(str(cache), ignore_errors=True)
    archive(args.target, folder, Path(args.out))
    shutil.rmtree(str(build), ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
