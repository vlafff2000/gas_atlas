import io
import json
import zipfile
from pathlib import Path
import pandas as pd
import pytest
from atlas.engine.core.loader import load_file
from atlas.engine.core.demo import demo_frames
from atlas.engine.core.storage import Store

def put(tmp_path,text,name='data.csv',encoding='utf8'):
    p=tmp_path/name;p.write_text(text,encoding=encoding);return p

def test_gdi_five_columns(tmp_path):
    p=put(tmp_path,'Скважина;Дата;Q;Рпл;Рзаб\n31;10.12.2021;256,8;75,4;71,01\n')
    r=load_file(p); d=r.frames['gdi']
    assert r.rejected==0 and d.well.iloc[0]=='31'
    assert abs(d.dp2.iloc[0]-642.7399)<1e-7

def test_response_cp1251_and_bad_text(tmp_path):
    p=put(tmp_path,'Скважина;Дата;Горизонт;Уровень жидкости;Рпл привед\n132;11.01.04;Окский;29,4 м;71\n133;12.01.04;Окский;10-20 м;72\n',encoding='cp1251')
    r=load_file(p); assert len(r.frames['response'])==1 and r.rejected==1

def test_matrix_and_units(tmp_path):
    p=put(tmp_path,'\t540\t541\n01.11.2026\t48\t181,68\n02.11.2026\t0\t175\n',name='Отборы.txt')
    d=load_file(p,production_unit='тыс. м³/сут').frames['production']
    assert len(d)==4 and d.q.sum()==404680

def test_header_offset_and_bad_rows(tmp_path):
    p=put(tmp_path,'Название отчета;;\nСкважина;Дата;Расход\n73;01.11.2025;2000\n73;не дата;2000\n73;02.11.2025;-1\n')
    r=load_file(p); assert len(r.frames['production'])==1 and r.rejected==2
    assert r.issues[0]['Строка']==4

def test_legacy_gdi(tmp_path):
    p=put(tmp_path,'№ скважины;Дата ГДИ;Qгаза тыс.м3/сут;Рпл2-Рз2;a;b\n73;01.11.2025;100;300;1;0,02\n')
    r=load_file(p); assert r.frames['gdi'].a_db.iloc[0]==1

def test_explicit_pressure_conflict_report(tmp_path):
    p=put(tmp_path,'Скважина;Дата;Q;Рпл;Рзаб;dp2\n1;01.01.2025;10;75;70;1\n')
    r=load_file(p); assert r.warnings==1 and r.frames['gdi'].dp2.iloc[0]==725

def test_original_xlsx_formats():
    examples=Path(__file__).resolve().parents[1]/'examples'
    for n in ('01_long_format.xlsx','02_matrix.xlsx','03_single_sheet.xlsx'):
        r=load_file(examples/n); assert 'production' in r.frames and len(r.frames['production'])>0

def test_group_import_header(tmp_path):
    p=put(tmp_path,'Скважина;Группа;Подгруппа\n540;ГСП 9;1\n')
    r=load_file(p); assert r.frames['groups'].group.iloc[0]=='ГСП 9'

def test_storage_persistence_backup_and_conflict(tmp_path):
    store=Store(tmp_path/'store'); pid=store.create('Тест'); frames=demo_frames()
    store.commit(pid,frames,expected=0)
    manifest,loaded=Store(tmp_path/'store').load(pid)
    pd.testing.assert_frame_equal(frames['gdi'],loaded['gdi'])
    with pytest.raises(ValueError,match='другой вкладке'): store.commit(pid,settings={},expected=0)
    copy=store.restore(store.backup(pid)); m,d=store.load(copy)
    assert copy!=pid and m['name']=='Тест (копия)' and len(d['production'])==len(frames['production'])

def test_backup_traversal_rejected(tmp_path):
    s=Store(tmp_path); b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z: z.writestr('../escape','x')
    with pytest.raises(ValueError,match='пути'): s.restore(b.getvalue())

def test_chunked_import(tmp_path):
    p=put(tmp_path,'Скважина;Дата;Q\n'+'\n'.join(f'{i};01.11.2025;10' for i in range(1003)))
    result=load_file(p,chunk_size=101); assert len(result.frames['production'])==1003

def test_legacy_project_migration(tmp_path):
    s=Store(tmp_path/'store')
    obj={'version':1,'name':'Старый объект','settings':{'start':10,'end':3},'mapping':{'73':{'group':'ГСП 9','subgroup':'1'}},
         'records':[{'well':'73','date':'2025-11-01','flow':40000,'kind':'withdrawal','season':'2025-2026','source':'ГСП 9'}]}
    pid=s.import_legacy(json.dumps(obj));m,d=s.load(pid)
    assert m['settings']['season_start']==10 and d['production'].q.iloc[0]==40000 and m['groups']['73']['subgroup']=='1'

def test_header_units_override_default(tmp_path):
    p=put(tmp_path,'Скважина;Дата;Q, м³/сут;Рпл;Рзаб;a;b\n31;01.01.2026;100000;75;70;0,001;0,00000002\n')
    d=load_file(p).frames['gdi']
    assert d.q.iloc[0]==100 and d.a_db.iloc[0]==1 and abs(d.b_db.iloc[0]-.02)<1e-12

def test_headerless_groups(tmp_path):
    p=put(tmp_path,'540\tГСП 9\t1\n541\tГСП 9\t2\n',name='groups.txt')
    r=load_file(p,module='groups');assert r.frames['groups'].well.tolist()==['540','541']
    p=put(tmp_path,'540\t2\n541\t3\n',name='subgroups.txt')
    r=load_file(p,module='subgroups');assert r.frames['groups'].subgroup.tolist()==['2','3']

def test_rejected_rows_can_be_kept_as_exclusions(tmp_path):
    from atlas.engine.core import import_rules as rules
    p=put(tmp_path,'Скважина;Дата;Расход\n73;01.11.2025;2000\n73;не дата;2000\n73;02.11.2025;-1\n')
    r=load_file(p)
    assert len(r.frames['production'])==1 and r.rejected==2
    bad=r.kept['production']; assert len(bad)==1 and bad._reject.iloc[0].startswith('Расход')   # без даты строку держать нечем
    frame=pd.concat([r.frames['production'].assign(_reject=''),bad],ignore_index=True)
    updated={'production':frame}
    cfg,count=rules.exclude_rejected(updated,{})
    assert count==1 and '_reject' not in updated['production'] and len(updated['production'])==2
    entry=next(iter(cfg['excluded_points'].values())); assert entry['reason'].startswith('Отклонено при импорте') and entry['q']==-1

def test_database_sheets_with_mixed_state_column_are_saved(tmp_path):
    """База «Шахматка»: «Состояние» на листе закачки — и числа, и слова. Раньше сохранение падало на ArrowTypeError."""
    import datetime as dt
    cols=['Скважина','Группа','Дата','Состояние','Qгаз.пром (пересчёт)']
    day=lambda n:dt.datetime(2024,4,n)
    withdrawal=pd.DataFrame([['101','ГСП-1',day(1),'работает',5.0],['101','ГСП-1',day(2),'работает',6.0]],columns=cols)
    injection=pd.DataFrame([['101','ГСП-1',day(1),'закачка',5.0],['101','ГСП-1',day(2),1,6.0],['101','ГСП-1',day(3),None,7.0]],columns=cols)
    book=tmp_path/'База.xlsx'
    with pd.ExcelWriter(book) as xl:
        withdrawal.to_excel(xl,sheet_name='Отбор_по_скважинам',index=False)
        injection.to_excel(xl,sheet_name='Закачка_по_скважинам',index=False)
    r=load_file(book)
    prod=r.frames['production']
    assert prod.groupby('kind').size().to_dict()=={'injection':3,'withdrawal':2}
    store=Store(tmp_path/'store'); pid=store.create('Тест')
    store.commit(pid,{'production':prod})
    saved=store.load(pid)[1]['production']
    assert len(saved)==5 and set(saved.status)-{''}=={'закачка','1','работает'}
    # и если смесь типов пришла не из загрузчика
    mixed=prod.copy();mixed['status']=[1,'x',None,2.5,'y']
    store.commit(pid,{'production':mixed})
    assert len(store.load(pid)[1]['production'])==5

def test_gdi_coefficients_only_study_is_kept(tmp_path):
    """ГДИ без замеров давлений: есть только a и b интерпретатора — строка принимается, ΔP² пустой."""
    p=put(tmp_path,'Скважина;Дата;Q;ΔP2;a;b\n31;10.12.2021;;;0,7;0,012\n32;10.12.2021;;;;\n')
    r=load_file(p); d=r.frames['gdi']
    assert r.rejected==1 and len(d)==1 and d.well.iloc[0]=='31'
    assert d.dp2.isna().all() and d.a_db.iloc[0]==0.7 and d.b_db.iloc[0]==0.012

def test_gdi_coefficients_with_negative_b_rejected(tmp_path):
    p=put(tmp_path,'Скважина;Дата;Q;ΔP2;a;b\n31;10.12.2021;;;0,7;-0,012\n')
    assert load_file(p).rejected==1

def test_gdi_file_with_only_a_and_b_columns(tmp_path):
    """Файл ГДИ только с коэффициентами: нет ни Q, ни давлений, ни ΔP² — исследование принимается как «по коэффициентам»."""
    p=put(tmp_path,'Скважина;Дата;a;b\n31;10.12.2021;0,7;0,012\n31;10.12.2022;0,8;0,012\n')
    r=load_file(p); d=r.frames['gdi']
    assert r.rejected==0 and len(d)==2 and d.q.isna().all() and d.dp2.isna().all() and list(d.a_db)==[0.7,0.8]


def test_named_atlas_folder_keeps_project_id_on_rename(tmp_path):
    from atlas.engine.core.performance import Project

    store = Store(tmp_path / 'store')
    pid = store.create('Касимовское ПХГ')
    folder = store.path(pid)
    assert folder.name == 'Касимовское ПХГ'
    store.commit(pid, {'production': demo_frames()['production']})
    manifest = store.manifest(pid)
    data = Project(store.root, pid, manifest['snapshot'], manifest['tables'])
    legacy = folder.with_name(pid)
    folder.rename(legacy)
    assert store.path(pid) == legacy
    store.migrate_uuid_folders()
    assert store.path(pid) == folder and not legacy.exists()
    store.rename(pid, 'Проект 2026')
    assert store.manifest(pid)['id'] == pid
    assert store.path(pid).name == 'Проект 2026'
    assert not data.raw('production').empty


def test_response_import_preserves_excess_as_independent_pressure(tmp_path):
    p = put(tmp_path, 'Скважина;Дата;Горизонт;Уровень жидкости;Избыточное устьевое давление, МПа;Рпл привед\n'
                      '132;11.01.2025;Окский;-30;0;\n'
                      '132;12.01.2025;Окский;;0,5;\n'
                      '132;13.01.2025;Окский;;;75\n')
    d = load_file(p).frames['response']
    assert d.level.iloc[0] == -30 and d.p_excess.iloc[0] == 0
    assert d.p_excess.iloc[1] == pytest.approx(5.098581, rel=1e-5)
    assert d.pressure.iloc[2] == 75 and pd.isna(d.p_excess.iloc[2])
    assert pd.isna(d.pressure.iloc[1])


def test_response_import_preserves_wellhead_pressure(tmp_path):
    p = put(tmp_path, 'Скважина;Дата;Горизонт;Руст;Рпл привед\n'
                      '447;11.01.2025;Окский;4,5;80\n'
                      '447;12.01.2025;Окский;0;\n')
    d = load_file(p).frames['response']
    assert d.p_wellhead.tolist() == [4.5, 0]
    assert d.pressure.iloc[0] == 80 and pd.isna(d.pressure.iloc[1])
