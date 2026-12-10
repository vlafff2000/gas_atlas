"""Atomic Parquet or DuckDB snapshots, SQLite audit log, guarded backup import."""
from __future__ import annotations
import contextlib
import datetime as dt
import hashlib
import io
import json
import logging
import os
import re
from pathlib import Path
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
import pyarrow.parquet as pq
import pandas as pd
import portalocker
from .config import DEFAULT_SETTINGS, STORAGE, VERSION
from . import snapshot_tables as tables
from .storage_path import project_folder

def _keep_snapshots():
    try: return max(2,int(os.environ.get('GAS_ATLAS_SNAPSHOTS','10')))
    except ValueError: return 10
PORTABLE_PROJECT_META = ('well_presets.json', 'folder_loads.json')
NO_DATA='none'   # «копия» до первого импорта: проект без данных
KEEP_SNAPSHOTS=_keep_snapshots()   # копий данных на проект: для отката импорта (было 2)

def atomic_json(path, value):
    path=Path(path); tmp=path.with_suffix('.tmp-'+uuid.uuid4().hex)
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf8')
    os.replace(tmp,path)

def clean_object(value):
    """Объект (ПХГ), к которому относится проект: произвольное название; пусто — не задан (показывается название проекта)."""
    return ' '.join(str(value or '').split())[:120]

def project_name(name):
    name = name.strip()[:120].rstrip()
    if not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith('.') or name in ('.', '..'):
        raise ValueError('Введите название, допустимое для папки проекта.')
    device = name.split('.', 1)[0].upper()
    if device in {'CON', 'PRN', 'AUX', 'NUL'} or re.fullmatch(r'(COM|LPT)[1-9¹²³]', device):
        raise ValueError('Это имя зарезервировано Windows. Выберите другое название проекта.')
    return name


class Store:
    def __init__(self, root=STORAGE):
        self.root=Path(root); self.root.mkdir(parents=True,exist_ok=True)
        self.projects=self.root/'projects'; self.projects.mkdir(exist_ok=True)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, project TEXT, timestamp TEXT, action TEXT, details TEXT)')

    @contextlib.contextmanager
    def db(self):
        connection=sqlite3.connect(str(self.root/'history.sqlite'),timeout=30)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def path(self,pid):
        if not isinstance(pid,str) or len(pid)!=32 or any(c not in '0123456789abcdef' for c in pid):
            raise ValueError('Некорректный идентификатор проекта')
        return project_folder(self.root, pid)

    def event(self,pid,action,details):
        with self.db() as db:
            db.execute('INSERT INTO events(project,timestamp,action,details) VALUES (?,?,?,?)',
                (pid,dt.datetime.now(dt.timezone.utc).isoformat(),action,json.dumps(details,ensure_ascii=False,default=str)))

    def history(self,pid):
        with self.db() as db:
            return pd.read_sql_query('SELECT timestamp AS Дата, action AS Действие, details AS Подробности FROM events WHERE project=? ORDER BY id DESC LIMIT 500',db,params=(pid,))

    def list(self):
        out=[]
        for path in self.projects.glob('*/manifest.json'):
            try: out.append(json.loads(path.read_text('utf8')))
            except (ValueError,OSError): continue
        return sorted(out,key=lambda x:x['updated'],reverse=True)

    def create(self, name, demo=False, obj='', engine=None):
        engine = engine or os.environ.get('GAS_ATLAS_STORAGE_ENGINE', '').strip().lower()
        if not engine:
            from importlib.util import find_spec
            engine = 'duckdb' if find_spec('duckdb') is not None else 'parquet'
        if engine not in ('parquet', 'duckdb'):
            raise ValueError('Формат хранения должен быть parquet или duckdb.')
        if engine == 'duckdb':
            tables.duckdb_module()
        name = project_name(name)
        pid = uuid.uuid4().hex
        with portalocker.Lock(str(self.root / '.project-names.lock'), timeout=30):
            base = name
            number = 2
            while any(folder.name.casefold() == name.casefold() for folder in self.projects.iterdir()):
                suffix = f' ({number})'
                name = base[:120-len(suffix)].rstrip() + suffix
                number += 1
            path = self.projects / name
            path.mkdir()
            (path / 'snapshots').mkdir()
            (path / 'originals').mkdir()
            manifest = {'id': pid, 'name': name, 'demo': demo, 'version': VERSION, 'revision': 0,
                        'updated': dt.datetime.now(dt.timezone.utc).isoformat(), 'tables': {}, 'snapshot': None,
                        'settings': dict(DEFAULT_SETTINGS), 'groups': {}, 'imports': [], 'object': clean_object(obj), 'storage_engine': engine}
            atomic_json(path / 'manifest.json', manifest)
        self.event(pid, 'Создание', {'name': name})
        return pid

    def manifest(self,pid):
        return json.loads((self.path(pid)/'manifest.json').read_text('utf8'))

    def load(self,pid):
        m = self.manifest(pid)
        folder = self.path(pid) / 'snapshots' / str(m['snapshot'])
        return m, tables.read_snapshot(folder, m['tables']) if m['snapshot'] else {}

    @contextlib.contextmanager
    def lock(self,pid):
        # Native file locks on Windows and POSIX; released on process exit.
        path = self.path(pid)
        if not path.is_dir():
            raise FileNotFoundError(pid)
        locks = self.root / 'project_locks'
        locks.mkdir(exist_ok=True)
        with portalocker.Lock(str(locks / (pid + '.lock')), mode='a', timeout=30):
            yield

    def commit(self,pid,frames=None,settings=None,groups=None,imports=None,expected=None,action='Сохранение',details=None):
        with self.lock(pid):
            m=self.manifest(pid)
            if expected is not None and m['revision']!=expected:
                raise ValueError('Проект изменен в другой вкладке. Обновите страницу и повторите действие.')
            before=m['snapshot']
            if frames is not None:
                snap=uuid.uuid4().hex; dest=self.path(pid)/'snapshots'/snap; dest.mkdir()
                try:
                    for name,frame in frames.items():
                        if name not in ('production','gdi','response','object_pressure','operations','water','bottom','construction','pressure_match','plan','ggh','water_factor','annulus','elpro','gas_db','well_geo','gis_packs','gis_observations','gis_intervals','gis_thermobaric','gis_filling','gis_annotations','krs_works','krs_priority','krs_plan','gdi_program','gdi_sand','pressure_survey','gdi_trace','gdi_report','gis_report','gis_las'): raise ValueError('Неизвестный модуль')
                    tables.write_snapshot(dest, frames, m.get('storage_engine', 'parquet'))
                except Exception:
                    shutil.rmtree(dest); raise
                m['snapshot']=snap; m['tables']={k:len(v) for k,v in frames.items()}
            if settings is not None: m['settings']=settings
            if groups is not None: m['groups']=groups
            if imports is not None: m['imports']=imports
            m['version']=VERSION
            m['revision']+=1; m['updated']=dt.datetime.now(dt.timezone.utc).isoformat()
            atomic_json(self.path(pid)/'manifest.json',m)
            # Новая копия данных — запись о том, какая была до неё: по ней откатывают импорт (``rollback``).
            kept={'snapshot':m['snapshot'],'previous_snapshot':before} if frames is not None else {}
            self.event(pid,action,{**(details or {}),**kept,'revision':m['revision'],'rows':m['tables']})
            # Keep the last KEEP_SNAPSHOTS data snapshots for recovery; never touch originals or the current one.
            snapshots=sorted((self.path(pid)/'snapshots').iterdir(),key=lambda p:p.stat().st_mtime,reverse=True)
            for stale in snapshots[KEEP_SNAPSHOTS:]:
                if stale.name in (m['snapshot'], m.get('storage_previous_snapshot')): continue
                try: shutil.rmtree(stale)
                except PermissionError:
                    # Windows can keep a reader's file open briefly. Retry next commit.
                    continue
            return m

    def migrate_to_duckdb(self, pid, expected=None):
        """Переключить активный снимок проекта после проверки таблиц. Прежняя копия помечается для хранения."""
        with self.lock(pid):
            m = self.manifest(pid)
            if m.get('storage_engine') == 'duckdb':
                return m
            if expected is not None and m['revision'] != expected:
                raise ValueError('Проект изменен в другой вкладке. Обновите страницу и повторите действие.')
            tables.duckdb_module()
            project = self.path(pid)
            previous = m['snapshot']
            snapshot = None
            if previous:
                snapshot = uuid.uuid4().hex
                dest = project / 'snapshots' / snapshot
                dest.mkdir()
                try:
                    tables.migrate_parquet(project / 'snapshots' / previous, dest, m['tables'])
                except Exception:
                    shutil.rmtree(dest)
                    raise
            m.update(storage_engine='duckdb', snapshot=snapshot, storage_previous_snapshot=previous,
                     version=VERSION, revision=m['revision'] + 1, updated=dt.datetime.now(dt.timezone.utc).isoformat())
            atomic_json(project / 'manifest.json', m)
            self.event(pid, 'Переход на DuckDB', {'snapshot': snapshot, 'previous_snapshot': previous,
                       'revision': m['revision'], 'rows': m['tables']})
            return m

    def versions(self,pid):
        """Копии данных, которые ещё можно вернуть: снимок, когда создан, действие, строк; новые сверху."""
        m=self.manifest(pid); root=self.path(pid)/'snapshots'; out=[]
        for _,row in self.history(pid).iterrows():
            try: d=json.loads(row['Подробности'])
            except ValueError: continue
            snap=d.get('snapshot') if isinstance(d,dict) else None
            if snap and (root/snap).is_dir():
                out.append({'snapshot':snap,'date':row['Дата'],'action':row['Действие'],'revision':d.get('revision'),
                            'rows':d.get('rows') or {},'current':snap==m['snapshot'],
                            'before':(d['previous_snapshot'] if (root/d['previous_snapshot']).is_dir() else None) if d.get('previous_snapshot') else NO_DATA})
        return out

    def rollback(self,pid,snapshot,expected=None):
        """Вернуть данные копии ``snapshot``: новой ревизией (история не стирается), настройки и группы не трогаются."""
        if snapshot==NO_DATA: return self.commit(pid,{},expected=expected,action='Откат данных',details={'restored_snapshot':NO_DATA})
        if not re.fullmatch(r'[0-9a-f]{32}',str(snapshot)): raise ValueError('Неверная копия данных')
        src=self.path(pid)/'snapshots'/snapshot
        if not src.is_dir(): raise ValueError('Эта копия данных уже удалена: хранятся последние %d.'%KEEP_SNAPSHOTS)
        frames=tables.read_snapshot(src)
        return self.commit(pid,frames,expected=expected,action='Откат данных',details={'restored_snapshot':snapshot})

    def keep_original(self,pid,path):
        path=Path(path); sha=hashlib.sha256()
        with path.open('rb') as f:
            for chunk in iter(lambda:f.read(1024**2),b''): sha.update(chunk)
        checksum=sha.hexdigest(); dest=self.path(pid)/'originals'/(checksum[:16]+'_'+path.name)
        if not dest.exists(): shutil.copy2(path,dest)
        return {'name':path.name,'sha256':checksum,'file':dest.name,'bytes':path.stat().st_size}

    def backup(self,pid,originals=True):
        with self.lock(pid):
            m=self.manifest(pid); buf=io.BytesIO()
            with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
                z.writestr('manifest.json',json.dumps(m,ensure_ascii=False))
                if m['snapshot']:
                    folder = self.path(pid) / 'snapshots' / m['snapshot']
                    if (folder / tables.DUCK_FILE).is_file():
                        with tables.connection(folder / tables.DUCK_FILE, read_only=True) as db:
                            for name in m['tables']:
                                table = tables.duck_arrow(db, name)
                                with z.open('data/' + name + '.parquet', 'w', force_zip64=True) as out:
                                    pq.write_table(table, out, compression='zstd')
                    else:
                        for name in m['tables']:
                            z.write(folder / (name + '.parquet'), 'data/' + name + '.parquet')
                if originals:
                    for p in (self.path(pid)/'originals').iterdir(): z.write(p,'originals/'+p.name)
                for p in (self.path(pid)/'exports').glob('*'):
                    if p.is_file():z.write(p,'exports/'+p.name)
                for name in PORTABLE_PROJECT_META:
                    path = self.path(pid) / name
                    if path.is_file():
                        z.write(path, 'project/' + name)
                z.writestr('history.csv',self.history(pid).to_csv(index=False))
            return buf.getvalue()

    def restore(self,content,engine=None):
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            if sum(i.file_size for i in z.infolist())>3*1024**3: raise ValueError('Архив больше 3 ГБ после распаковки')
            names=z.namelist()
            if len(names)!=len(set(names)): raise ValueError('Архив содержит повторяющиеся имена')
            for n in names:
                if n.startswith('/') or '..' in Path(n).parts or '\\' in n or ':' in n: raise ValueError('Некорректные пути в архиве')
            m=json.loads(z.read('manifest.json'))
            if not isinstance(m.get('settings'),dict) or not isinstance(m.get('groups'),dict): raise ValueError('Некорректный манифест')
            data={}
            for name in m.get('tables',{}):
                if name not in ('production','gdi','response','object_pressure','operations','water','bottom','construction','pressure_match','plan','ggh','water_factor','annulus','elpro','gas_db','well_geo','gis_packs','gis_observations','gis_intervals','gis_thermobaric','gis_filling','gis_annotations','krs_works','krs_priority','krs_plan','gdi_program','gdi_sand','pressure_survey','gdi_trace','gdi_report','gis_report','gis_las'): raise ValueError('Неизвестный модуль в архиве')
                df=pd.read_parquet(io.BytesIO(z.read('data/'+name+'.parquet')))
                req={'production':{'well','date','q','kind'},'gdi':{'well','date','q','dp2'},'response':{'well','date','horizon','level'},'object_pressure':{'date','pressure'},'operations':{'well','date','kind','work_hours'},'water':{'well','date','water_flag','water_rate'},'bottom':{'well','date','bottom_m'},'construction':{'well','date','element','top_m','bottom_m'},'pressure_match':{'well','date','fact','model','object','scenario','fond'},'plan':{'group','date','plan_volume','kind'},'ggh':{'well','date','horizon','hc','gas'},'water_factor':{'date','gas_in_place'},'elpro':{'well','date','q','kind'},'gas_db':{'date','kind','gas'},'well_geo':{'well'},'annulus':{'well','date','q','p'},'gis_packs':{'well','date','pack'},'gis_observations':{'well','date'},'gis_intervals':{'well','date','pack','from_m','to_m'},'gis_thermobaric':{'well','date','depth_m','pressure_kgs'},'gis_filling':{'well','date','fill'},'gis_annotations':{'well','date','kind','text'},'krs_works':{'well','year'},'krs_priority':{'well'},'krs_plan':{'well','year'},'gdi_program':{'well','season'},'gdi_sand':{'well','dp_annulus','q'},'pressure_survey':{'well','date'},
                     'gdi_trace': {'well','date','record','file','source_row','time_original','pressure_original','pressure_bar','location','reference','pressure_unit'},
                     'gdi_report': {'well','date','file','sha256','original','details'},
                     'gis_report': {'well','date','file','sha256','original','details'},
                     'gis_las': {'well','record','file','sample','curve','unit','depth_m','value'}}[name]
                if not req<=set(df): raise ValueError('Неполные данные в архиве')
                data[name]=df
            pid=self.create(m.get('name','Восстановленный проект')+' (копия)',m.get('demo',False),m.get('object',''),
                            engine=engine)
            for n in names:
                if n.startswith('originals/') and len(Path(n).parts)==2:
                    (self.path(pid)/n).write_bytes(z.read(n))
            self.commit(pid,data,settings={**DEFAULT_SETTINGS,**m['settings']},groups=m['groups'],imports=m.get('imports',[]),action='Восстановление из архива')
            for n in names:
                if n.startswith('exports/') and len(Path(n).parts)==2:
                    (self.path(pid)/'exports').mkdir(exist_ok=True);(self.path(pid)/n).write_bytes(z.read(n))
            for name in PORTABLE_PROJECT_META:
                archived = 'project/' + name
                if archived in names:
                    (self.path(pid) / name).write_bytes(z.read(archived))
            if 'history.csv' in names:
                history=pd.read_csv(io.BytesIO(z.read('history.csv'))).fillna('')
                if {'Дата','Действие','Подробности'}<=set(history):
                    with self.db() as db:
                        for row in history.iloc[::-1].itertuples(index=False,name=None):
                            stamp,action,details=row[:3]
                            json.loads(details)
                            db.execute('INSERT INTO events(project,timestamp,action,details) VALUES (?,?,?,?)',(pid,stamp,action,details))
            return pid

    def import_legacy(self,content):
        """Migrate v1 .gas.json into a new project; never overwrite an existing one."""
        from .loader import dates,numeric,well_ids,merge_frames
        obj=json.loads(content)
        if obj.get('version')!=1 or not isinstance(obj.get('records'),list) or len(obj['records'])>1_000_000:
            raise ValueError('Ожидается проект версии 1 в формате .gas.json (до 1 млн строк).')
        d=pd.DataFrame(obj['records'])
        if d.empty or not {'well','date','flow','kind'}<=set(d):
            raise ValueError('Нет корректной таблицы records.')
        d['well']=well_ids(d.well); d['date']=dates(d.date); d['q']=numeric(d.flow)
        if d.date.isna().any() or d.well.eq('').any() or d.q.isna().any() or d.q.lt(0).any() or not d.kind.isin(['withdrawal','injection']).all():
            raise ValueError('В старом проекте есть некорректные даты, расходы или типы данных. Перенос отменен.')
        for c in ('season','year'): d[c]=d[c].fillna('').astype(str) if c in d else ''
        d['group']=d.get('source',pd.Series('Без группы',index=d.index)).fillna('Без группы')
        d['subgroup']='';d['file']='Проект версии 1';d['sheet']='records';d['_row']=range(1,len(d)+1)
        d=d.drop(columns=[c for c in ('flow','meta','source') if c in d])
        d,_=merge_frames(None,d,'production')
        previous=obj.get('settings',{}); settings={**DEFAULT_SETTINGS}
        for old,new in [('start','season_start'),('end','season_end')]:
            value=previous.get(old,settings[new])
            if not isinstance(value,int) or not 1<=value<=12: raise ValueError('Некорректные месяцы сезона в старом проекте')
            settings[new]=value
        pid=self.create(str(obj.get('name') or 'Проект версии 1'),obj.get('demo',False))
        groups=obj.get('mapping',{})
        if not isinstance(groups,dict): groups={}
        groups={str(w):{k:str(v) for k,v in entry.items() if k in ('group','subgroup')} for w,entry in groups.items() if isinstance(entry,dict)}
        self.commit(pid,{'production':d},settings=settings,groups=groups,action='Перенос проекта версии 1')
        return pid

    def migrate_uuid_folders(self):
        """Move legacy project folders in place while keeping their public IDs."""
        for manifest_file in self.projects.glob('*/manifest.json'):
            pid = manifest_file.parent.name
            if not re.fullmatch(r'[0-9a-f]{32}', pid):
                continue
            try:
                manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
                name = manifest.get('name')
                if manifest.get('id') == pid and isinstance(name, str) and name != pid:
                    self.rename(pid, name, manifest['revision'])
            except (OSError, ValueError, KeyError, portalocker.exceptions.LockException) as exc:
                logging.getLogger(__name__).warning('Папка проекта %s оставлена на прежнем месте: %s', pid, exc)

    def rename(self, pid, name, expected=None):
        name = project_name(name)
        with self.lock(pid), portalocker.Lock(str(self.root / '.project-names.lock'), timeout=30):
            source = self.path(pid)
            manifest = self.manifest(pid)
            if expected is not None and manifest['revision'] != expected:
                raise ValueError('Проект изменен. Обновите страницу.')
            target = self.projects / name
            if any(folder.name.casefold() == name.casefold() and folder != source for folder in self.projects.iterdir()):
                raise ValueError('Папка проекта с таким именем уже существует.')
            old = manifest['name']
            manifest.update(name=name, revision=manifest['revision'] + 1, updated=dt.datetime.now(dt.timezone.utc).isoformat())
            moved = target.name != source.name
            if moved:
                if target == source:
                    temporary = self.projects / (pid + '.rename-' + uuid.uuid4().hex)
                    source.rename(temporary)
                    try:
                        temporary.rename(target)
                    except OSError:
                        temporary.rename(source)
                        raise
                else:
                    source.rename(target)
            try:
                atomic_json(target / 'manifest.json', manifest)
            except OSError:
                if moved:
                    target.rename(source)
                raise
            self.event(pid, 'Переименование', {'before': old, 'after': name})

    def set_object(self,pid,obj,expected=None):
        obj=clean_object(obj)
        with self.lock(pid):
            m=self.manifest(pid)
            if expected is not None and m['revision']!=expected:raise ValueError('Проект изменен. Обновите страницу.')
            old=m.get('object','');m['object']=obj;m['revision']+=1;m['updated']=dt.datetime.now(dt.timezone.utc).isoformat()
            atomic_json(self.path(pid)/'manifest.json',m)
            self.event(pid,'Объект проекта',{'before':old,'after':obj})

    def save_export(self,pid,filename,content,metadata=None):
        from .export import safe_name
        directory=self.path(pid)/'exports';directory.mkdir(exist_ok=True)
        filename=dt.datetime.now().strftime('%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:6]+'_'+safe_name(filename)
        path=directory/filename
        path.write_bytes(content)
        atomic_json(path.with_name(path.name+'.json'),metadata or {})
        self.event(pid,'Сохранение экспорта',{'file':filename,'bytes':len(content)})
        return path

    def exports(self,pid):
        directory=self.path(pid)/'exports'
        return sorted([p for p in directory.glob('*') if p.is_file() and p.suffix!='.json'],key=lambda p:p.stat().st_mtime,reverse=True)

    def save_export_file(self,pid,filename,source,metadata=None):
        """Commit an already closed report without duplicating its bytes in RAM."""
        from .export import safe_name
        directory=self.path(pid)/'exports';directory.mkdir(exist_ok=True)
        filename=dt.datetime.now().strftime('%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:6]+'_'+safe_name(filename)
        path=directory/filename;temporary=path.with_name(path.name+'.pending')
        try:
            with Path(source).open('rb') as src,temporary.open('wb') as dst:
                shutil.copyfileobj(src,dst,1024**2);dst.flush();os.fsync(dst.fileno())
            os.replace(temporary,path)
        finally:
            if temporary.exists():temporary.unlink()
        atomic_json(path.with_name(path.name+'.json'),metadata or {})
        self.event(pid,'Сохранение экспорта',{'file':filename,'bytes':path.stat().st_size})
        return path
