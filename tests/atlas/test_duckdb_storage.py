from io import BytesIO
from zipfile import ZipFile

import pandas as pd
import pytest
from starlette.testclient import TestClient

from atlas.api import create_app
from atlas.domain import DatasetKind, REQUIRED_COLUMNS
from atlas.engine.core.import_rules import merge_import
from atlas.engine.core import snapshot_tables as tables
from atlas.engine.core.storage import Store
from atlas.projects import Projects

pytest.importorskip('duckdb')


def test_roundtrip_all_writable_datasets_and_arrow_types(tmp_path):
    store = Store(tmp_path)
    pid = store.create('Копия', engine='duckdb')
    writable = set(DatasetKind) - {DatasetKind.MODEL, DatasetKind.MODEL_OBJECT, DatasetKind.MODEL_CELLS}
    data = {}
    for kind in writable:
        fields = {key: ['17', None] for key in REQUIRED_COLUMNS[kind]}
        fields.update({'nullable': pd.array([4, None], dtype='Int64'), 'blank': [None, None],
                       'group': pd.Categorical(['Группа', None]),
                       'time': pd.date_range('2026', periods=2, freq='ns', tz='Europe/Moscow')})
        if 'date' in fields:
            fields['date'] = pd.date_range('2024', periods=2, freq='ns')
        data[kind.value] = pd.DataFrame(fields)
    revision = store.commit(pid, data)
    snapshot = store.path(pid) / 'snapshots' / revision['snapshot']
    assert [item.name for item in snapshot.iterdir()] == [tables.DUCK_FILE]
    _, loaded = store.load(pid)
    for name in data:
        pd.testing.assert_frame_equal(data[name], loaded[name])
    assert tables.read_frame(snapshot, 'gdi', ['well', 'date']).columns.tolist() == ['well', 'date']
    assert tables.read_graph_inputs(snapshot, 'gdi') == tables.legacy_graph_inputs(snapshot, 'gdi')


def test_duckdb_copy_import_rollback_archive_and_project_results(tmp_path):
    projects = Projects(tmp_path)
    store = projects.store
    pid = projects.create_demo()
    old_manifest, old_frames = store.load(pid)
    (store.path(pid) / 'well_presets.json').write_text('{}', encoding='utf8')
    source = tmp_path / 'Исходник.csv'
    source.write_text('a;b\n1;2\n', encoding='utf8')
    original = store.keep_original(pid, source)
    with TestClient(create_app(projects)) as client:
        copied = client.post(f'/api/projects/{pid}/copy', json={'engine': 'duckdb'})
        assert copied.status_code == 201, copied.text
        new = copied.json()['id']
        assert copied.json()['storage_engine'] == 'duckdb'
        assert (store.path(new) / 'well_presets.json').exists()
        assert (store.path(new) / 'originals' / original['file']).read_bytes() == source.read_bytes()
        new_manifest, new_frames = store.load(new)
        for name in old_frames:
            pd.testing.assert_frame_equal(old_frames[name], new_frames[name])
        for module in ('production', 'gdi', 'response', 'research'):
            result = []
            for key in (pid, new):
                response = client.post(f'/api/modules/{module}/run', json={'project': key, 'params': {}})
                assert response.status_code == 200, response.text
                result.append(response.json())
            assert result[0]['charts'] == result[1]['charts']
            assert result[0]['tables'] == result[1]['tables']
        file = client.post(f'/api/projects/{new}/import/research-file',
            content=b'elapsed_s;pressure\n0;42\n1;43\n', params={
                'name': 'mtu.csv', 'well': '17', 'origin': '2025-01-01', 'unit': 'bar',
                'location': 'annulus', 'reference': 'absolute'})
        assert file.status_code == 200, file.text
        assert 'gdi_trace' in store.load(new)[1]
        assert old_manifest == store.manifest(pid)
        old = store.rollback(new, new_manifest['snapshot'])
        assert 'gdi_trace' not in old['tables']
        archive = store.backup(new)
        with ZipFile(BytesIO(archive)) as zipped:
            assert 'data/gdi.parquet' in zipped.namelist()
            assert not any(name.endswith('.duckdb') for name in zipped.namelist())
        again = store.restore(archive)
        assert store.manifest(again)['storage_engine'] == 'duckdb'
        pd.testing.assert_frame_equal(store.load(again)[1]['gdi'], old_frames['gdi'])
        legacy = store.restore(archive, engine='parquet')
        assert store.manifest(legacy)['storage_engine'] == 'parquet'
        pd.testing.assert_frame_equal(store.load(legacy)[1]['gdi'], old_frames['gdi'])


def test_migration_in_place_checks_rows_and_retains_previous_snapshot(tmp_path, monkeypatch):
    projects = Projects(tmp_path)
    store = projects.store
    pid = store.create('Прежний проект', engine='parquet')
    original = tmp_path / 'gdi.pdf'
    original.write_bytes(b'%PDF-fixture')
    kept = store.keep_original(pid, original)
    data = {'well_geo': pd.DataFrame({'well': ['17', '19', None], 'group': pd.Categorical(['Группа', None, 'Отбор']),
                                    'start': pd.date_range('2026', periods=3, freq='ns', tz='Europe/Moscow')}),
            'response': pd.DataFrame({'well': pd.Series(dtype=str), 'date': pd.Series(dtype='datetime64[ns]')})}
    old = store.commit(pid, data, groups={'17': {'group': 'ГСП 1'}}, imports=[kept])
    dest = store.path(pid)
    with TestClient(create_app(projects)) as client:
        path = f'/api/projects/{pid}/storage/duckdb'
        assert client.post(path, json={'revision': old['revision'] - 1}).status_code == 409
        with monkeypatch.context() as context:
            def failed(*args):
                raise ValueError('Контрольная ошибка проверки')
            context.setattr(tables, 'validate_copy', failed)
            assert client.post(path, json={'revision': old['revision']}).status_code == 400
            assert store.manifest(pid) == old
            assert len(list((dest/'snapshots').iterdir())) == 1
        migrated = client.post(path, json={'revision': old['revision']})
        assert migrated.is_success, migrated.text
        assert migrated.json()['id'] == pid and migrated.json()['storage_engine'] == 'duckdb'
        after, loaded = store.load(pid)
        assert after['groups'] == old['groups'] and after['imports'] == old['imports']
        assert after['settings'] == old['settings']
        for name in data:
            pd.testing.assert_frame_equal(data[name], loaded[name])
        assert (dest/'originals'/kept['file']).read_bytes() == original.read_bytes()
        assert (dest/'snapshots'/old['snapshot']/'well_geo.parquet').exists()
        assert client.post(path, json={'revision': old['revision']}).json()['revision'] == after['revision']
    assert store.manifest(store.create('Новый проект', engine='duckdb'))['storage_engine'] == 'duckdb'


def test_precomputed_graphs_survive_restart_and_follow_project_revision(tmp_path, monkeypatch):
    monkeypatch.setenv('GAS_ATLAS_STORAGE_ENGINE', 'duckdb')
    projects = Projects(tmp_path)
    pid = projects.create_demo()
    assert projects.manifest(pid)['storage_engine'] == 'duckdb'
    params = {'wells': ['31'], 'view': 'combined', 'split': 'well'}
    current = {'project': pid, 'params': params}
    with TestClient(create_app(projects)) as client:
        warm = client.post(f'/api/projects/{pid}/graph-cache', json={'views': [{'module': 'response', 'params': params}]})
        assert warm.is_success, warm.text
        assert warm.json()['views'][0]['stored'] and warm.json()['views'][0]['charts']
        initial = client.post('/api/modules/response/run', json=current).json()
        assert initial['prepared']
    with TestClient(create_app(Projects(tmp_path))) as client:
        repeated = client.post('/api/modules/response/run', json=current).json()
        assert repeated['prepared']
        assert initial['charts'] == repeated['charts']
        assert initial['tables'] == repeated['tables']
        projects.update_settings(pid, {'response_auto_outliers': False})
        revised = client.post('/api/modules/response/run', json=current).json()
        assert not revised.get('prepared') and revised['revision'] > initial['revision']
        assert client.post('/api/modules/response/run', json=current).json()['prepared']
        assert not client.post('/api/modules/response/run', json={**current, 'thin': False}).json().get('prepared')


def test_graph_cache_checks_changed_input_instead_of_entire_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv('GAS_ATLAS_STORAGE_ENGINE', 'duckdb')
    projects = Projects(tmp_path)
    store = projects.store
    pid = projects.create_demo()
    manifest, frames = store.load(pid)

    with TestClient(create_app(projects)) as client:
        def chart(module, wells=None, **options):
            params = {'wells': wells} if wells is not None else {}
            params.update(options)
            response = client.post(f'/api/modules/{module}/run', json={'project': pid, 'params': params})
            assert response.is_success, response.text
            data = response.json()
            assert data['charts']
            return data

        unchanged = chart('gdi', ['31'])
        chart('gdi', ['45'])
        archived = chart('gdi', ['45'], date_to='2025-12-31')
        chart('gdi')
        response_graph = chart('response', ['31'])

        added = frames['gdi'][frames['gdi'].well == '45'].iloc[-3:].assign(date=pd.Timestamp('2026-12-01'))
        frames, _, _ = merge_import(projects._raw_frames(pid, manifest), manifest['groups'], {'gdi': added}, 'new')
        revision = store.commit(pid, frames)['revision']
        repeated = chart('gdi', ['31'])
        assert repeated['prepared'] and repeated['revision'] == revision
        assert repeated['charts'] == unchanged['charts'] and repeated['tables'] == unchanged['tables']
        assert not chart('gdi', ['45']).get('prepared')
        archived_after_import = chart('gdi', ['45'], date_to='2025-12-31')
        assert archived_after_import['prepared'] and archived_after_import['charts'] == archived['charts']
        assert not chart('gdi').get('prepared')
        reused_response = chart('response', ['31'])
        assert reused_response['prepared'] and reused_response['charts'] == response_graph['charts']
        warm = client.post(f'/api/projects/{pid}/graph-cache', json={
            'views': [{'module': 'response', 'params': {'wells': ['31']}}]})
        assert warm.is_success, warm.text
        assert warm.json()['views'][0]['message'] == 'Уже готово'

        # Исправление старого замера проверяется по значению, а не только по дате и числу строк.
        index = frames['gdi'][frames['gdi'].well == '31'].index[-1]
        frames['gdi'].loc[index, 'dp2'] *= 1.5
        store.commit(pid, frames)
        corrected = chart('gdi', ['31'])
        assert not corrected.get('prepared') and corrected['charts'] != unchanged['charts']
        assert chart('gdi', ['45'])['prepared']

        frames['gdi'] = frames['gdi'].drop(index)
        store.commit(pid, frames)
        deleted = chart('gdi', ['31'])
        assert not deleted.get('prepared') and deleted['charts'] != corrected['charts']
        assert chart('gdi', ['45'])['prepared']

        index = frames['response'][(frames['response'].well == '31') & frames['response'].pressure.notna()].index[0]
        frames['response'].loc[index, 'pressure'] += 2
        store.commit(pid, frames)
        corrected_response = chart('response', ['31'])
        assert not corrected_response.get('prepared') and corrected_response['charts'] != response_graph['charts']
        assert chart('gdi', ['31'])['prepared']
