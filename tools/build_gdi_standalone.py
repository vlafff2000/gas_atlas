"""Package the GDI edition with its own bundled Python and dependencies."""

import argparse
import shutil
import tempfile
from pathlib import Path

import build_portable as portable

NAME = 'GDI_Atlas'
EXAMPLES = {
    '01_long_format.xlsx', '02_matrix.xlsx', '03_single_sheet.xlsx',
    '04_groups.xlsx', '05_subgroups.xlsx', '06_GDI_5_columns.csv',
}


def copy_application(folder):
    for name in portable.tracked_files(portable.ROOT, ['atlas', 'examples', 'requirements-lock-py313.txt']):
        if name == 'atlas/modules/research.py':
            continue
        if name.startswith('examples/') and Path(name).name not in EXAMPLES:
            continue
        destination = folder / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(portable.ROOT / name, destination)
    if not (folder / 'atlas/web/dist/index.html').is_file():
        raise SystemExit('Сначала соберите интерфейс командой npm run build в папке web.')


def write_launch_files(folder, target):
    if target == 'windows':
        launch = 'GDI_Atlas.bat'
        command = '"%~dp0python\\python.exe" -s -X utf8 -m atlas.gdi_standalone %*'
        (folder / launch).write_bytes((portable.WINDOWS_PREFIX + command + portable.WINDOWS_SUFFIX).encode('utf-8'))
    else:
        launch = 'gdi_atlas.sh'
        command = 'exec "$PY" -s -X utf8 -m atlas.gdi_standalone --browser "$@"'
        script = folder / launch
        script.write_bytes((portable.LINUX_PREFIX + command + '\n').encode('utf-8'))
        script.chmod(0o755)
    (folder / 'ПРОЧТИТЕ.txt').write_text(
        'Атлас ГДИ\n\n'
        'Распакуйте архив целиком в новую папку с правом записи.\n'
        f'Для запуска используйте {launch}. Python и библиотеки уже в архиве.\n'
        'Проекты хранятся в папке storage этой сборки. При первом запуске она пуста.\n'
        'Для переноса существующего объекта создайте резервную копию в Газовом Атласе '
        'и откройте её через «Проекты» в Атласе ГДИ. Также можно загрузить готовые таблицы ГДИ.\n',
        encoding='utf-8-sig' if target == 'windows' else 'utf-8',
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=sorted(portable.RUNTIMES))
    parser.add_argument('--out', type=Path, default=portable.ROOT / 'dist')
    parser.add_argument('--cache', type=Path, default=portable.ROOT / 'build/cache')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    spec = portable.RUNTIMES[args.target]
    runtime = portable.fetch(spec['url'], spec['sha256'], args.cache)
    # Use a separate staging directory even when the regular Atlas is being built.
    with tempfile.TemporaryDirectory(prefix='gdi-build-', dir=args.out) as staging:
        folder = Path(staging) / NAME
        python_dir = folder / 'python'
        python_dir.mkdir(parents=True)
        portable.unpack_runtime(args.target, runtime, python_dir)
        portable.install_packages(args.target, python_dir / spec['site'], Path(staging))
        copy_application(folder)
        write_launch_files(folder, args.target)
        portable.check_no_user_data(folder)
        archive_format = 'zip' if args.target == 'windows' else 'gztar'
        result = shutil.make_archive(str(args.out.resolve() / f'{NAME}_portable_{args.target}_x64'),
                                     archive_format, root_dir=staging, base_dir=NAME)
        print(result)


if __name__ == '__main__':
    main()
