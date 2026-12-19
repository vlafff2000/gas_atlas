"""Check the unpacked edition with only the runtime shipped in the archive."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def check(archive):
    with tempfile.TemporaryDirectory(prefix='gdi-smoke-') as tmp:
        shutil.unpack_archive(archive, tmp)
        root = Path(tmp) / 'GDI_Atlas'
        windows = os.name == 'nt'
        python = root / 'python' / ('python.exe' if windows else 'bin/python3.13')
        launcher = root / ('GDI_Atlas.bat' if windows else 'gdi_atlas.sh')
        assert launcher.is_file()
        assert not (root / 'storage').exists() and not (root / 'atlas/modules/research.py').exists()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
        external_store = Path(tmp) / 'external-storage'
        env.update(GAS_ATLAS_STORAGE=str(external_store), GAS_ATLAS_LOGS=str(external_store),
                   PXG_HOME=str(external_store), PYTHONNOUSERSITE='1')

        def request(path, data=None):
            content = json.dumps(data).encode() if isinstance(data, dict) else data
            with urlopen(Request(f'http://127.0.0.1:{port}{path}', data=content), timeout=40) as response:
                return response.read()

        with (Path(tmp) / 'server.log').open('w+', encoding='utf-8') as log:
            process = subprocess.Popen([str(python), '-s', '-X', 'utf8', '-m', 'atlas.gdi_standalone',
                                        '--server', '--port', str(port)], cwd=root, env=env, stdout=log,
                                       stderr=subprocess.STDOUT)
            try:
                for _ in range(100):
                    assert process.poll() is None, 'Не удалось запустить встроенный Python'
                    try:
                        modules = json.loads(request('/api/modules'))
                        break
                    except URLError:
                        time.sleep(.2)
                else:
                    raise RuntimeError('Сервер Атласа ГДИ не запустился')
                assert {m['id'] for m in modules} == {'gdi', 'gdi_trend', 'gdi_limits', 'gdi_summary', 'gdi_due'}
                assert b'data-edition="gdi"' in request('/')
                assert json.loads(request('/api/projects')) == []
                project = json.loads(request('/api/projects', {'name': 'Проверка ГДИ'}))['id']
                assert (root / 'storage').is_dir() and not external_store.exists()
                fixture = root / 'examples/06_GDI_5_columns.csv'
                query = urlencode({'name': fixture.name})
                upload = json.loads(request('/api/import/files?' + query, fixture.read_bytes()))
                base = f'/api/projects/{project}'
                proposal = json.loads(request(base + '/import/check', {
                    'files': [{'token': upload['token']}], 'mode': 'gdi',
                }))
                request(base + '/import/apply', {'pending': proposal['id'], 'accept': True})
                run = {'project': project, 'params': {'wells': ['31']}}
                assert json.loads(request('/api/modules/gdi/run', run))['charts']
                assert request('/api/modules/gdi/export', {**run, 'target': 'tables'}).startswith(b'PK')
                for target in ('archive', 'word'):
                    result = json.loads(request(base + f'/export/{target}', {
                        'form': {'modules': ['gdi'], 'gdi_wells': ['31'], 'gdi_n': 1},
                    }))
                    assert result['files']
            except Exception:
                log.seek(0)
                print(log.read())
                raise
            finally:
                process.terminate()
                process.wait(timeout=20)
        print('Автономный запуск, изоляция проектов, импорт и выгрузка XLSX, ZIP и Word проверены.')


if __name__ == '__main__':
    check(sys.argv[1])
