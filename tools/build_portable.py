"""Build a portable Gas Atlas folder: its own CPython 3.13 + all packages + the application.

    python tools/build_portable.py windows   ->  dist/Gas_Atlas_portable_windows_x64.zip
    python tools/build_portable.py linux     ->  dist/Gas_Atlas_portable_linux_x64.tar.gz

The target computer needs neither Python, nor pip, nor the internet: unpack and start the launcher.
The build machine needs the internet and pip (any OS, Python 3.12+); packages are taken from
requirements-lock-py313.txt as binary wheels for the target platform, nothing is compiled.

Runtimes (pinned by sha256):
- Windows: the official python.org CPython 3.13.16 x64 from nuget.org (PSF-signed, runs on Windows 10+).
- Linux: python-build-standalone CPython 3.13.16 x86_64 (needs glibc 2.17+, e.g. РЕД ОС 7.3+; checked: the highest GLIBC symbol is 2.17);
  wheels are limited to manylinux2014 (glibc 2.17) for the same reason.
"""
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / 'requirements-lock-py313.txt'
NAME = 'Gas_Atlas'

RUNTIMES = {
    'windows': dict(
        url='https://api.nuget.org/v3-flatcontainer/python/3.13.16/python.3.13.16.nupkg',
        sha256='95fad176338f1d6a799e45946488063f4aa61764e6cff2f132ddeffbf7a04c34',
        site='Lib/site-packages', platforms=['win_amd64'],
        marker_env={'sys_platform': 'win32', 'platform_system': 'Windows', 'os_name': 'nt'}),
    'linux': dict(
        url='https://github.com/astral-sh/python-build-standalone/releases/download/20261013/'
            'cpython-3.13.16%2B20261013-x86_64-unknown-linux-gnu-install_only.tar.gz',
        sha256='e588e50db882fa6a89f926d9a9ad64e445183af0eda5bda226a2c151b17db8a6',
        site='lib/python3.13/site-packages',
        platforms=['manylinux2014_x86_64'],
        marker_env={'sys_platform': 'linux', 'platform_system': 'Linux', 'os_name': 'posix'}),
}

# Tracked application files that go into the folder (tests, interface sources and dev scripts stay out).
INCLUDE = ['atlas', 'tools', 'examples', 'docs', 'README.md', 'CHANGES_v5.md', 'CHANGES_UI_update.md',
           'requirements-lock-py313.txt']
SDIST_ONLY = {'proxy-tools'}  # pywebview dependency, pure Python
SKIP_TOOLS = {'tools/build_portable.py', 'tools/install.py', 'tools/make_pressure_samples.py', 'tools/make_icons.py'}

WINDOWS_LAUNCHERS = {
    'GDI_Atlas.bat': '"%~dp0python\\python.exe" -s -X utf8 -m atlas --gdi %*',
    'Gas_Atlas_6.bat': 'rem Газовый атлас 6: окно приложения (или браузер, если окно недоступно).\r\n'
                       '"%~dp0python\\python.exe" -s -X utf8 -m atlas %*',
    'Proverka_dannyh.bat': 'rem Самопроверка на данных объекта: перетащите папку с файлами на этот файл.\r\n'
                           'if "%~1"=="" (echo Перетащите папку с файлами объекта на Proverka_dannyh.bat & pause & exit /b 1)\r\n'
                           '"%~dp0python\\python.exe" -s -X utf8 -m atlas.selfcheck %* --out "%~dp0selfcheck_result"\r\n'
                           'echo.\r\necho Отчёт: %~dp0selfcheck_result\\selfcheck_report.md\r\n'
                           'echo Файл selfcheck_report.json можно отправить на разбор.\r\n'
                           'if exist "%~dp0selfcheck_result\\selfcheck_report.md" start "" notepad "%~dp0selfcheck_result\\selfcheck_report.md"\r\n'
                           'pause >nul\r\nexit /b 0',
    'Sozdat_yarlyki.bat': 'rem Создаёт ярлыки со значками на рабочем столе (убрать: --remove).\r\n'
                          '"%~dp0python\\python.exe" -s -X utf8 tools\\desktop_shortcuts.py %*\r\n'
                          'echo.\r\necho Нажмите любую клавишу, чтобы закрыть окно.\r\npause >nul\r\nexit /b 0',
}
WINDOWS_PREFIX = ('@echo off\r\nchcp 65001 >nul\r\ncd /d "%~dp0"\r\n'
                  'set PYTHONHOME=\r\nset PYTHONPATH=\r\nset PYTHONNOUSERSITE=1\r\nset PYTHONUTF8=1\r\n')
WINDOWS_SUFFIX = '\r\nif errorlevel 1 pause\r\n'

LINUX_LAUNCHERS = {
    'gdi_atlas.sh': 'exec "$PY" -s -X utf8 -m atlas --gdi --browser "$@"',
    'gas_atlas_6.sh': '# Газовый атлас 6 в браузере.\nexec "$PY" -s -X utf8 -m atlas --browser "$@"',
    'proverka_dannyh.sh': '# Самопроверка на данных объекта: bash proverka_dannyh.sh /путь/к/папке/с/файлами\n'
                          'if [ "$#" -eq 0 ]; then echo "Укажите папку с файлами объекта: bash proverka_dannyh.sh /путь/к/папке"; exit 1; fi\n'
                          '"$PY" -s -X utf8 -m atlas.selfcheck "$@" --out selfcheck_result\n'
                          'echo; echo "Отчёт: $(pwd)/selfcheck_result/selfcheck_report.md"',
    'sozdat_yarlyki.sh': '# Ярлыки со значками на рабочем столе: bash sozdat_yarlyki.sh (убрать: bash sozdat_yarlyki.sh --remove).\n'
                         '"$PY" -s -X utf8 tools/desktop_shortcuts.py "$@"\n'
                         'echo; read -r -p "Нажмите Enter, чтобы закрыть окно..." _ || true',
}
LINUX_PREFIX = ('#!/usr/bin/env bash\nset -eu\ncd -- "$(dirname -- "$(readlink -f -- "$0")")"\n'
                'unset PYTHONHOME PYTHONPATH\nexport PYTHONNOUSERSITE=1 PYTHONUTF8=1 PYTHONUNBUFFERED=1\nPY=python/bin/python3.13\n'
                'mkdir -p logs; exec > >(tee -a "logs/launch_$(basename "$0").log") 2>&1   # вывод идёт и в терминал, и в файл рядом: тихого выхода нет\n'
                'echo "[$(date +%F\\ %T)] запуск $0 из $PWD"\n'
                '[ -x "$PY" ] || [ "$(basename "$0")" = diagnostika_zapuska.sh ] || { echo "ОШИБКА: нет $PWD/$PY: архив распакован не целиком или без прав на запуск (tar xzf, не распаковщик с потерей прав)"; exit 1; }\n')

README = '''Газовый атлас — переносная версия ({target})
=============================================

Ничего устанавливать не нужно: Python 3.13 и все библиотеки уже лежат в папке python.
Интернет не нужен.

1. Распакуйте архив в любую папку, куда у вас есть права на запись
   (например, {example}).
2. Запустите {six} — Газовый атлас 6.
3. {check} — самопроверка на ваших данных: укажите папку с файлами объекта (на Windows перетащите её на файл).
   Результат — папка selfcheck_result: selfcheck_report.md для чтения, selfcheck_report.json для разбора.
4. {shortcuts} — один раз создаёт на рабочем столе ярлыки со значками (Газовый атлас 6).
   Папку программы после этого не переносите; перенесли — запустите {shortcuts} ещё раз.
   Убрать ярлыки: {shortcuts} --remove.

Проекты, исключённые точки и настройки хранятся в папке storage рядом с программой.
При переходе на новую версию скопируйте папку storage в новую распакованную папку.
Другая папка данных: переменная окружения GAS_ATLAS_STORAGE.
{note}'''

WINDOWS_NOTE = '''
Если окно приложения не открылось (нет компонента Microsoft Edge WebView2),
атлас откроется в браузере по умолчанию — это нормально.
Если запуск заблокирован политикой безопасности, попросите ИТ разрешить
python\\python.exe в этой папке (файл подписан Python Software Foundation).
'''
LINUX_NOTE = '''
Атлас открывается в браузере по умолчанию. Если браузер не открылся,
откройте адрес, который программа напечатала в терминале.
Если файл не запускается двойным щелчком: chmod +x *.sh, затем ./gas_atlas_6.sh
'''


def log(message):
    print(message, flush=True)


def fetch(url, sha256, cache):
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / url.rsplit('/', 1)[-1].replace('%2B', '+')
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
        log('Скачиваю ' + url)
        with urllib.request.urlopen(url) as response, open(str(path) + '.part', 'wb') as out:
            shutil.copyfileobj(response, out)
        os.replace(str(path) + '.part', str(path))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != sha256:
        raise SystemExit('Контрольная сумма не совпала: {} ({})'.format(path.name, digest))
    return path


def unpack_runtime(target, archive, python_dir):
    if target == 'windows':  # nupkg = zip; the interpreter is in tools/
        with zipfile.ZipFile(str(archive)) as z:
            for item in z.infolist():
                if item.filename.startswith('tools/') and not item.is_dir():
                    dest = python_dir / item.filename[len('tools/'):]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(item) as src, open(str(dest), 'wb') as out:
                        shutil.copyfileobj(src, out)
    elif IS_WINDOWS:  # сборка Linux-архива на Windows: симлинки создать нельзя, запоминаем их и кладём в tar при упаковке
        links = {}
        with tarfile.open(str(archive)) as t:
            for member in t:
                if member.issym() or member.islnk():
                    links[member.name] = (member.linkname, member.issym())
                elif member.isfile() or member.isdir():
                    t.extract(member, str(python_dir.parent))
        (python_dir / SYMLINKS_NOTE).write_text(json.dumps(links), encoding='utf-8')
    else:  # install_only tarball: python/...
        with tarfile.open(str(archive)) as t:
            t.extractall(str(python_dir.parent))


IS_WINDOWS = os.name == 'nt'
SYMLINKS_NOTE = '.pxg_symlinks.json'  # {путь внутри tar от папки, где лежит python/: [куда ведёт, симлинк ли]}; нужен только при сборке Linux на Windows


def _tar_mode(path, is_dir):
    """Права файла в tar при сборке на Windows: там их нет, а на РЕД ОС запускалкам и бинарникам нужен бит исполнения."""
    if is_dir:
        return 0o755
    if path.suffix == '.sh':
        return 0o755
    with open(str(path), 'rb') as f:
        head = f.read(4)
    if head == b'\x7fELF' and '.so' not in path.name:
        return 0o755
    return 0o755 if head[:2] == b'#!' else 0o644


def add_tree(t, folder, arcname):
    """Кладёт папку в tar с правами 755/644 и вернувшимися симлинками (см. unpack_runtime); на Linux — обычный t.add."""
    if not IS_WINDOWS:
        t.add(str(folder), arcname=arcname)
        return
    def entry(path, arc, is_dir):
        info = t.gettarinfo(str(path), arcname=arc)
        info.mode = _tar_mode(path, is_dir)
        info.uid = info.gid = 0
        info.uname = info.gname = ''
        return info
    t.addfile(entry(folder, arcname, True))
    for root, dirs, files in os.walk(str(folder)):
        dirs.sort()
        for name in sorted(dirs):
            path = Path(root) / name
            t.addfile(entry(path, arcname + '/' + path.relative_to(folder).as_posix(), True))
        for name in sorted(files):
            path = Path(root) / name
            rel = path.relative_to(folder).as_posix()
            if name == SYMLINKS_NOTE:
                base = arcname + '/' + path.parent.parent.relative_to(folder).as_posix()
                base = base.rstrip('/.')
                for link, (target, symbolic) in json.loads(path.read_text(encoding='utf-8')).items():
                    info = tarfile.TarInfo(base + '/' + link)
                    info.mode, info.mtime = 0o777, int(path.stat().st_mtime)
                    if symbolic:
                        info.type, info.linkname = tarfile.SYMTYPE, target
                    else:
                        info.type, info.linkname = tarfile.LNKTYPE, base + '/' + target
                    t.addfile(info)
                continue
            with open(str(path), 'rb') as f:
                t.addfile(entry(path, arcname + '/' + rel, False), f)


def requirements_for(target):
    try:
        from packaging.requirements import Requirement
    except ImportError:
        from pip._vendor.packaging.requirements import Requirement
    env = dict(RUNTIMES[target]['marker_env'], python_version='3.13', python_full_version='3.13.16',
               implementation_name='cpython', platform_python_implementation='CPython', platform_machine='')
    chosen = []
    for line in LOCK.read_text(encoding='utf-8').splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        req = Requirement(line)
        if req.marker is None or req.marker.evaluate(env):
            chosen.append('{}{}'.format(req.name, req.specifier))
    return chosen


def install_packages(target, site, workdir):
    spec = RUNTIMES[target]
    reqs = workdir / 'requirements.txt'
    chosen = requirements_for(target)
    reqs.write_text('\n'.join(chosen) + '\n', encoding='utf-8')
    wheels = workdir / 'wheels'  # pure-Python packages published only as source: build a universal wheel here
    for line in chosen:
        if line.split('=')[0] in SDIST_ONLY:
            subprocess.check_call([sys.executable, '-m', 'pip', 'wheel', '--disable-pip-version-check', '--no-deps', '--use-pep517',
                                   '-w', str(wheels), line])
    command = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-compile',
               '--target', str(site), '--upgrade', '--no-deps', '--only-binary=:all:',
               '--python-version', '3.13', '--implementation', 'cp', '--abi', 'cp313', '--find-links', str(wheels),
               '-r', str(reqs)]
    for platform in spec['platforms']:
        command += ['--platform', platform]
    log('Ставлю пакеты для {} ({} шт.)'.format(target, len(reqs.read_text().split())))
    subprocess.check_call(command)
    shutil.rmtree(str(site / 'bin'), ignore_errors=True)  # host-style console scripts; the app runs with -m


def tracked_files(root, include):
    """Файлы git и собранный интерфейс web/dist: он в .gitignore, его кладёт в папку `npm run build`."""
    def ls(*args):
        out = subprocess.check_output(['git', 'ls-files', '-z'] + list(args) + ['--'] + list(include), cwd=str(root))
        return [n for n in out.decode('utf-8').split('\0') if n]
    built = [n for n in ls('--others', '--ignored', '--exclude-standard') if '/web/dist/' in n]
    return ls() + built


def copy_application(folder):
    tracked = tracked_files(ROOT, INCLUDE)
    count = 0
    for name in tracked:
        if name in SKIP_TOOLS:
            continue
        dest = folder / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(ROOT / name), str(dest))
        count += 1
    log('Файлов приложения: {}'.format(count))


def write_launchers(target, folder):
    if target == 'windows':
        for name, body in WINDOWS_LAUNCHERS.items():
            (folder / name).write_bytes((WINDOWS_PREFIX + body + WINDOWS_SUFFIX).encode('utf-8'))
        text = README.format(target='Windows', example='C:\\GasAtlas', six='Gas_Atlas_6.bat', shortcuts='Sozdat_yarlyki.bat', check='Proverka_dannyh.bat', note=WINDOWS_NOTE)
        (folder / 'ПРОЧТИТЕ.txt').write_bytes(text.replace('\n', '\r\n').encode('utf-8-sig'))
    else:
        for name, body in LINUX_LAUNCHERS.items():
            path = folder / name
            path.write_bytes((LINUX_PREFIX + body + '\n').encode('utf-8'))  # байтами: write_text на Windows дал бы CRLF, и bash не нашёл бы интерпретатор
            path.chmod(0o755)
        text = README.format(target='Linux x86_64, glibc 2.17+ (РЕД ОС 7.3 и новее)', example='~/GasAtlas',
                             six='gas_atlas_6.sh', shortcuts='sozdat_yarlyki.sh', check='proverka_dannyh.sh', note=LINUX_NOTE)
        (folder / 'ПРОЧТИТЕ.txt').write_text(text, encoding='utf-8')


# Данные пользователя в архив не попадают: распаковка поверх папки не должна ничего перезаписать.
USER_DATA_TOP = ('storage', 'Проект', 'logs', '.pxg')
USER_DATA_FILES = ('history.sqlite', 'import_profiles.json', 'well_presets.json', 'ui.json', 'adopted_projects.json')


def user_data_in(names):
    """Записи архива (пути относительно корня программы), похожие на данные пользователя: проекты, настройки, журналы."""
    bad = []
    for name in names:
        parts = [x for x in str(name).replace('\\', '/').split('/') if x and x != '.']
        if parts and (parts[0] in USER_DATA_TOP or parts[-1] in USER_DATA_FILES or ('projects' in parts and parts[-1] == 'manifest.json')):
            bad.append(str(name))
    return bad


def check_no_user_data(folder):
    folder = Path(folder)
    bad = user_data_in(str(p.relative_to(folder)) for p in folder.rglob('*') if 'site-packages' not in p.parts)
    if bad:
        raise SystemExit('В сборке есть данные пользователя (проекты, настройки, журналы), архив не собран: ' + ', '.join(bad[:10]))


def archive(target, folder, out):
    check_no_user_data(folder)
    out.mkdir(parents=True, exist_ok=True)
    if target == 'windows':
        path = out / 'Gas_Atlas_portable_windows_x64.zip'
        with zipfile.ZipFile(str(path), 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for item in sorted(folder.rglob('*')):
                if item.is_file():
                    z.write(str(item), str(Path(NAME) / item.relative_to(folder)))
    else:
        path = out / 'Gas_Atlas_portable_linux_x64.tar.gz'
        with tarfile.open(str(path), 'w:gz') as t:
            t.add(str(folder), arcname=NAME)
    log('Готово: {} ({:.0f} МБ)'.format(path, path.stat().st_size / 2**20))
    return path


def smoke_test(folder):
    """Import both apps with the bundled interpreter, isolated from the host (only when building on the target OS)."""
    python = folder / 'python' / ('python.exe' if os.name == 'nt' else 'bin/python3.13')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(PYTHONNOUSERSITE='1', MPLBACKEND='Agg')
    env['GAS_ATLAS_STORAGE'] = tempfile.mkdtemp()
    code = ('import sys, atlas.api, atlas.engine.modules.gdi, pandas, scipy, pyarrow, matplotlib, python_calamine;'
            + ('import webview, win32api, win32com.shell.shell;' if os.name == 'nt' else '') +
            'atlas.api.create_app();'
            'assert sys.prefix.startswith({!r}), sys.prefix;print("ok", sys.version.split()[0])').format(str(folder))
    try:
        subprocess.check_call([str(python), '-s', '-c', code], cwd=str(folder), env=env)
    finally:
        shutil.rmtree(env['GAS_ATLAS_STORAGE'], ignore_errors=True)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Russian messages on a cp1252 Windows console
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('target', choices=sorted(RUNTIMES))
    parser.add_argument('--out', default=str(ROOT / 'dist'), help='куда положить архив (dist/)')
    parser.add_argument('--cache', default=str(ROOT / 'build' / 'cache'), help='кэш скачанного Python')
    parser.add_argument('--keep', action='store_true', help='оставить распакованную папку в build/')
    args = parser.parse_args(argv)

    spec = RUNTIMES[args.target]
    runtime = fetch(spec['url'], spec['sha256'], Path(args.cache))
    build = ROOT / 'build' / ('portable_' + args.target)
    shutil.rmtree(str(build), ignore_errors=True)
    folder = build / NAME
    python_dir = folder / 'python'
    python_dir.mkdir(parents=True)
    unpack_runtime(args.target, runtime, python_dir)
    with tempfile.TemporaryDirectory() as tmp:
        install_packages(args.target, python_dir / spec['site'], Path(tmp))
    copy_application(folder)
    write_launchers(args.target, folder)
    if (args.target == 'windows') == (os.name == 'nt'):
        smoke_test(folder)
        shutil.rmtree(str(folder / 'logs'), ignore_errors=True)
    for cache in folder.rglob('__pycache__'):
        shutil.rmtree(str(cache), ignore_errors=True)
    archive(args.target, folder, Path(args.out))
    if not args.keep:
        shutil.rmtree(str(build), ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
