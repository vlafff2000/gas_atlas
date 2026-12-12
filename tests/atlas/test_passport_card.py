"""Карточка паспорта: конструкция у забоя, сезоны с максимальным расходом, ГДИ за всё время, КРС и PDF."""
import re

import pandas as pd
import pytest
from starlette.testclient import TestClient

from _wells_data import make_project
from atlas import passport_card as pc
from atlas.api import create_app
from atlas.projects import Projects

WELL = '31'


@pytest.fixture(scope='module')
def env(tmp_path_factory):
    projects = Projects(tmp_path_factory.mktemp('card'))
    return TestClient(create_app(projects)), make_project(projects), projects


@pytest.fixture()
def krs_loaded(env):
    from atlas.imports import Imports
    _, pid, projects = env
    Imports(projects).krs_load(pid, 'КРС_для_Атласа.xlsx', krs_book(), 'new')


def test_classify_keeps_only_bottomhole_elements():
    assert pc.classify('Эксплуатационная колонна') == 'casing'
    assert pc.classify('НКТ 73 мм') == 'tubing'
    assert pc.classify('Интервал расширки') == 'reaming'
    assert pc.classify('Фильтр') == 'filter' and pc.classify('Интервал перфорации') == 'perf'
    assert pc.classify('Кондуктор') is None and pc.classify('Потайная колонна') is None
    assert pc.classify('Потайная колонна-фильтр') == 'filter'


def frame(rows):
    return pd.DataFrame(rows, columns=['element', 'top_m', 'bottom_m', 'diameter_mm', 'inner_diameter_mm'])


def test_schematic_skips_conductor_and_reports_sand_plug():
    cons = frame([('Кондуктор', 0, 300, 245, 226), ('Эксплуатационная колонна', 0, 1010, 168, 150), ('НКТ', 0, 940, 73, 62),
                  ('Фильтр', 960, 1005, None, None), ('Расширка', 970, 1000, 300, None)])
    sch = pc.schematic(cons, 990.0)
    assert {i['kind'] for i in sch['items']} == {'casing', 'tubing', 'filter', 'reaming'}
    assert sch['skipped'] == ['Кондуктор']
    assert sch['covered_m'] == 15.0 and any('перекрыто' in n for n in sch['notes'])
    assert sch['top'] > 0 and sch['top'] < 940 < sch['bottom']             # окно у забоя, не вся скважина
    assert {s['name'] for s in sch['shapes']} >= {'casing', 'tubing', 'filter', 'reaming', 'fill', 'bottom'}
    assert_labels_apart(sch)


def assert_labels_apart(sch):
    """Подписи справа: расстояние между соседними не меньше шага и все внутри окна схемы (в координатах после сжатия разрывов)."""
    ats = sorted(l['at'] for l in sch['labels'])
    gap = (sch['bottom'] - sch['top']) * .045
    assert all(b - a >= gap - 1e-6 for a, b in zip(ats, ats[1:]))
    assert all(sch['top'] <= a <= sch['bottom'] for a in ats)


def test_labels_do_not_overlap_after_break_compression():
    # длинный пустой участок сжимается; раньше подписи разводили до сжатия, и после него они слипались
    cons = frame([('Эксплуатационная колонна', 0, 1510, 168, 150), ('НКТ', 0, 1500, 73, 62), ('Пакер', 1100, 1102, None, None),
                  ('Фильтр', 1490, 1508, None, None), ('Интервал перфорации', 1495, 1505, None, None)])
    sch = pc.schematic(cons, 1503.0)
    assert sch.get('breaks') and len(sch['labels']) >= 5
    assert_labels_apart(sch)


def test_overlapping_intervals_are_merged_for_drawing():
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Эксплуатационная колонна', 0, 1010, 168, 150),
                  ('Интервал перфорации', 960, 980, None, None), ('Интервал перфорации', 975, 1000, None, None),
                  ('Интервал перфорации', 1000.3, 1005, None, None)])
    sch = pc.schematic(cons, None)
    assert [i['kind'] for i in sch['items']].count('casing') == 1
    perf = [i for i in sch['items'] if i['kind'] == 'perf']
    assert len(perf) == 1 and (perf[0]['top'], perf[0]['bottom']) == (960, 1005)
    assert sum(1 for l in sch['labels'] if l['text'].startswith('Перфорация')) == 1
    assert any('слито строк — 3' in n for n in sch['notes'])


def test_gis_packs_are_drawn_separately_with_own_colour_and_label():
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Интервал перфорации', 960, 1000, None, None),
                  ('Пласт, пачка «верхняя»', 950, 980, None, None), ('Пласт, пачка «нижняя»', 975, 1005, None, None)])
    sch = pc.schematic(cons, None)
    pay = [i for i in sch['items'] if i['kind'] == 'pay']
    assert len(pay) == 2                                  # соседние пачки с наложением не слиты
    texts = [l['text'] for l in sch['labels'] if 'ачка' in l['text']]
    assert any(t.startswith('Пачка «верхняя»') for t in texts) and any(t.startswith('Пачка «нижняя»') for t in texts)
    fills = {s_['fill'] for s_ in sch['shapes'] if s_.get('name') == 'pay'}
    assert len(fills) == 2


def codes(sch):
    return {c['code'] for c in sch['checks']}


def test_artificial_bottom_conflicts_are_flagged_with_reason():
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Интервал перфорации', 960, 1000, None, None),
                  ('НКТ', 0, 990, 73, 62), ('Искусственный забой', 995, 995, None, None)])
    sch = pc.schematic(cons, 1003)
    assert {'below_artificial', 'current_vs_artificial'} <= codes(sch)
    deeper = [c for c in sch['checks'] if c['code'] == 'current_vs_artificial'][0]
    assert deeper['level'] == 'warning' and 'глубже искусственного' in deeper['text']
    ok = pc.schematic(frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Искусственный забой', 1005, 1005, None, None)]), 1005)
    assert 'current_vs_artificial' not in codes(ok)


def test_schematic_without_construction_is_a_note():
    sch = pc.schematic(frame([]), None)
    assert sch['items'] == [] and 'конструкции' in sch['notes'][0]


def krs_book():
    import io
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as xw:
        pd.DataFrame({'Скважина': [31, 31, 45], 'Год': [2019, 2023, 2022],
                      'Тип ремонта': ['Замена фильтра', 'Колтюбинг без СКО', 'Замена фильтра']}).to_excel(xw, sheet_name='Ремонты', index=False)
        pd.DataFrame({'Скважина': [31], 'Приоритет итог': [2], 'Причина': ['песок']}).to_excel(xw, sheet_name='Приоритет', index=False)
    return buf.getvalue()


def test_krs_book_is_recognized_and_imported_through_import(env):
    from atlas.engine.core import krs_import
    from atlas.imports import Imports, special_kind
    client, pid, projects = env
    parts, warn = krs_import.read('КРС_для_Атласа.xlsx', krs_book())
    assert parts['krs_works'].well.tolist() == ['31', '31', '45'] and parts['krs_priority'].priority.tolist() == [2.0] and not warn
    tables = {n: pd.read_excel(__import__('io').BytesIO(krs_book()), sheet_name=n, header=None) for n in ('Ремонты', 'Приоритет')}
    assert special_kind(tables, 'КРС_для_Атласа.xlsx')[0] == 'krs'
    done = Imports(projects).krs_load(pid, 'КРС_для_Атласа.xlsx', krs_book(), 'new')
    assert 'проведённые КР: строк 3' in done['message']
    again = Imports(projects).krs_load(pid, 'КРС_для_Атласа.xlsx', krs_book(), 'new')      # повтор заменяет, не дублирует
    assert projects.manifest(pid)['tables']['krs_works'] == 3 and 'строк 3' in again['message']


def test_checklist_lists_krs_kinds(env, krs_loaded):
    from atlas import import_checklist
    _, pid, projects = env
    items = {i['key']: i for i in import_checklist.build(projects.manifest(pid))}
    assert items['krs_works']['count'] == 3 and items['krs_priority']['count'] == 1
    assert 'Паспорт скважины' in items['krs_works']['used'] and items['krs_works']['columns'][0] == 'Скважина'


def test_card_endpoint_has_seasons_gdi_and_krs(env, krs_loaded):
    client, pid, _ = env
    r = client.get(f'/api/projects/{pid}/passport/card', params={'well': WELL})
    assert r.status_code == 200, r.text
    card = r.json()
    assert [w['year'] for w in card['krs']['works']] == [2019, 2023] and card['krs']['priority']['value'] == 2
    out = [s for s in card['seasons'] if s['kind'] == 'withdrawal']
    assert out and all(s['max_rate'] >= s['mean_rate'] > 0 and s['days'] > 0 for s in out)
    assert card['gdi'] and card['gdi'][0]['date'].count('.') == 2
    assert {k['label'] for k in card['kpi']} >= {'Максимальный суточный отбор', 'ГДИ за всё время', 'Проведено КР'}
    assert card['schematic']['items'] and card['schematic']['bottom_m'] == 985.0
    assert client.get(f'/api/projects/{pid}/passport/card', params={'well': 'нет'}).status_code == 400
    sections = client.get(f'/api/projects/{pid}/passport').json()['sections']
    assert not [x for x in sections if x['value'].startswith('krs')]


def test_card_without_krs_tells_where_to_import(tmp_path):
    projects = Projects(tmp_path)
    client, pid = TestClient(create_app(projects)), make_project(projects)
    card = client.get(f'/api/projects/{pid}/passport/card', params={'well': WELL}).json()
    assert card['krs']['works'] == [] and '«Импорт»' in card['krs']['note'] and not any('«Импорт»' in n or 'конструкции' in n for n in card['notes'])
    assert next(k for k in card['kpi'] if k['label'] == 'Проведено КР')['value'] is None


def test_pdf_starts_with_card_page(env):
    client, pid, _ = env
    with_card = client.post(f'/api/projects/{pid}/passport/pdf', json={'well': WELL, 'sections': ['gdi'], 'card': True})
    without = client.post(f'/api/projects/{pid}/passport/pdf', json={'well': WELL, 'sections': ['gdi']})
    assert with_card.status_code == 200 and without.status_code == 200, with_card.text
    pages = lambda b: len(re.findall(rb'/Type\s*/Page[^s]', b))
    assert pages(with_card.content) >= pages(without.content) + 2        # карточка, таблицы конструкции и графики
    only = client.post(f'/api/projects/{pid}/passport/pdf', json={'well': WELL, 'sections': [], 'card': True})
    assert only.status_code == 200 and pages(only.content) >= 1


def test_card_blocks_use_shared_contract_and_export(env):
    """Графики и таблицы паспорта — в общем контракте (рисует общее ядро) и выгружаются общим экспортом."""
    client, pid, _ = env
    card = client.get(f'/api/projects/{pid}/passport/card', params={'well': WELL}).json()
    assert {c['id'] for c in card['charts']} >= {'passport-seasons', 'passport-daily'}
    assert {t['id'] for t in card['tables']} >= {'passport-seasons', 'passport-gdi'}
    seasons = next(t for t in card['tables'] if t['id'] == 'passport-seasons')
    assert [c['key'] for c in seasons['columns']][:3] == ['kind', 'period', 'volume']
    png = client.post(f'/api/projects/{pid}/passport/export', json={'well': WELL, 'target': 'chart', 'id': 'passport-seasons', 'format': 'png'})
    assert png.status_code == 200 and png.content[:4] == b'\x89PNG'
    xlsx = client.post(f'/api/projects/{pid}/passport/export', json={'well': WELL, 'target': 'table', 'id': 'passport-gdi', 'format': 'xlsx'})
    assert xlsx.status_code == 200 and xlsx.content[:2] == b'PK'
    assert client.post(f'/api/projects/{pid}/passport/export', json={'well': WELL, 'target': 'chart', 'id': 'нет'}).status_code == 400


def test_perforation_is_sawtooth_and_bridge_is_recognized():
    assert pc.classify('Цементный мост') == 'bridge'
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Интервал перфорации', 960, 1000, None, None),
                  ('Цементный мост', 1000, 1008, None, None)])
    sch = pc.schematic(cons, None)
    saw = [s for s in sch['shapes'] if s['t'] == 'poly' and s['name'] == 'perf']
    assert len(saw) == 2 and all(len(s['pts']) >= 7 for s in saw)            # пила с каждой стороны колонны
    assert {p[0] for p in saw[1]['pts']} == {1.12, 1.6}
    assert any(s.get('pattern') == 'cement' for s in sch['shapes'])


def test_season_choice_limits_card_and_exports(env):
    client, pid, _ = env
    full = client.get(f'/api/projects/{pid}/passport/card', params={'well': WELL}).json()
    pick = full['season_options'][:2]
    import json
    part = client.get(f'/api/projects/{pid}/passport/card', params={'well': WELL, 'seasons': json.dumps(pick)}).json()
    assert part['season_options'] == full['season_options']                          # список вариантов не сужается
    assert [f"{'Отбор' if s['kind'] == 'withdrawal' else 'Закачка'} {s['period']}" for s in part['seasons']] == pick
    assert part['tables'][0]['count'] == 2
    assert part['kpi'][0]['value'] != full['kpi'][0]['value'] or len(full['seasons']) == 2
    pdf = client.post(f'/api/projects/{pid}/passport/pdf', json={'well': WELL, 'sections': [], 'card': True, 'seasons': pick})
    assert pdf.status_code == 200 and pdf.content[:4] == b'%PDF'


def _row(kind, period, start):
    return {'kind': kind, 'period': period, 'start': start}


def test_seasons_chart_groups_withdrawal_with_following_injection():
    """Пара — отбор и следующая за ним закачка (отбор 2025-2026 + закачка 2026): один столбцовый блок, а не две отдельные категории."""
    from atlas import passport_blocks as pb
    rows = pc.assign_pairs([
        {**_row('injection', '2025', '2025-05-10'), 'volume': 3.0, 'days': 100, 'max_rate': 30.0},
        {**_row('withdrawal', '2025-2026', '2025-11-20'), 'volume': 5.0, 'days': 150, 'max_rate': 50.0},
        {**_row('injection', '2026', '2026-05-12'), 'volume': 4.0, 'days': 90, 'max_rate': 40.0}])
    dated = [r | {'end': pd.Timestamp(r['start']).strftime('%d.%m.%Y')} for r in rows]
    chart = pb.seasons_chart(pc.chronological(dated))
    assert chart.x.categories == ['2024/2025', '2025/2026']                    # закачка 2025 одна в своём цикле; отбор 2025-2026 + закачка 2026
    by = {s.name: dict(zip(s.x, s.y)) for s in chart.series}
    assert by['Отбор'] == {'2025/2026': 5.0} and by['Закачка'] == {'2024/2025': 3.0, '2025/2026': 4.0}


def test_manual_pairs_override_auto(env):
    from atlas import passport_blocks as pb
    rows = pc.assign_pairs([{**_row('withdrawal', '2025-2026', '2025-11-20'), 'volume': 5.0},
                            {**_row('injection', '2026', '2026-05-12'), 'volume': 4.0}], {'Закачка 2026': 2030})
    assert [r['cycle'] for r in rows] == [2025, 2030]


def test_construction_checks_are_hints_with_reason():
    cons = frame([('Эксплуатационная колонна', 0, 950, 168, 150), ('НКТ', 0, 990, 73, 62), ('Фильтр', 960, 1005, None, None),
                  ('Фильтр', 980, 1000, None, None)])
    sch = pc.schematic(cons, 900.0)
    codes = {c['code'] for c in sch['checks']}
    assert {'casing_above_work', 'tubing_below_casing', 'bottom_above_filter', 'overlap'} <= codes
    assert 'tubing_below_work' not in codes
    assert all(c['text'] and c['level'] in ('warning', 'info') for c in sch['checks'])
    assert len(sch['items']) == 3                                       # на схеме наложенные фильтры слиты в один, а проверка видит обе строки


def test_construction_checks_reaming_downgrades_and_inverted():
    ok = pc.schematic(frame([('Эксплуатационная колонна', 0, 950, 168, 150), ('Фильтр', 960, 1005, None, None),
                             ('Интервал расширки', 940, 1000, 300, None)]), None)
    assert [c['level'] for c in ok['checks'] if c['code'] == 'casing_above_work'] == ['info']
    bad = pc.schematic(frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('НКТ', 0, 1100, 73, 62), ('Фильтр', 1005, 960, None, None)]), None)
    assert 'inverted' in {c['code'] for c in bad['checks']} and 'tubing_below_casing' in {c['code'] for c in bad['checks']}
    clean = pc.schematic(frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('НКТ', 0, 940, 73, 62), ('Фильтр', 960, 1005, None, None)]), 1000.0)
    assert clean['checks'] == []


def gis_frames():
    iv = pd.DataFrame({'well': ['7'] * 5, 'date': pd.to_datetime(['2024-04-01', '2024-04-01', '2024-10-01', '2024-10-01', '2024-10-01']),
                       'pack': ['A'] * 5, 'from_m': [950, 960, 950, 960, 970], 'to_m': [960, 970, 960, 970, 980],
                       'kg': [.8, None, .4, None, None], 'note': ['', 'не ясно', '', 'заглинизирован', 'водонасыщен']})
    fl = pd.DataFrame({'well': ['7'], 'date': pd.to_datetime(['2024-10-01']), 'fill': ['вода'], 'from_m': [990.], 'to_m': [1005.]})
    return iv, fl


def test_gis_columns_collector_rule_and_dates():
    from atlas import gis_columns as gc
    iv, fl = gis_frames()
    gis = gc.prepare('7', iv, fl)
    assert gis['dates'] == ['2024-04-01', '2024-10-01']
    coll = {(s['y0'], s['y1']): s['fill'] for s in gis['shapes'] if s['col'] == 'collector'}
    assert coll[(960, 970)] == gc.COLORS['non_collector']        # «заглинизирован» — неколлектор, глина проверяется первой
    assert coll[(970, 980)] == gc.COLORS['collector']            # «водонасыщен» без Кг — коллектор
    assert gc.prepare('7', iv.iloc[:0], None) is None and gc.prepare('99', iv, fl) is None
    sat = [s for s in gis['shapes'] if s['col'] == 'kg' and s['date'] == '2024-10-01' and s['t'] == 'rect']
    assert {s_['fill'] for s_ in sat} == {gc.kg_color(.4), '#cfe3f4'}      # Кг 0,4 — градация, «водонасыщен» — полоса на всю шкалу; глина без столбца
    bar = next(s_ for s_ in sat if s_['fill'] == gc.kg_color(.4))
    assert round((bar['x1'] - bar['x0']) / (gc.X_KG[1] - gc.X_KG[0]), 2) == .4        # длина столбца — Кг на шкале 0–1
    bore = [s for s in gis['shapes'] if s['col'] == 'bore']
    assert {s['date'] for s in bore} == {'2024-10-01'} and len(bore) == 2     # на 01.04.2024 заполнения нет — колонка пустая


def test_schematic_carries_gis_columns_and_dates():
    iv, fl = gis_frames()
    from atlas import gis_columns as gc
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Интервал перфорации', 960, 1000, None, None)])
    sch = pc.schematic(cons, None, gis=gc.prepare('7', iv, fl))
    assert sch['gis']['dates'] == ['2024-04-01', '2024-10-01'] and sch['gis']['shift'] == gc.SHIFT
    assert {s.get('col') for s in sch['shapes']} >= {'collector', 'kg', 'bore'}
    assert all(sch['top'] <= s['y0'] <= s['y1'] <= sch['bottom'] for s in sch['shapes'] if s.get('col'))
    assert 'gis' not in pc.schematic(cons, None)


def test_passport_page_draws_gis_columns_for_latest_date():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from atlas import gis_columns as gc, passport_card_pdf as pdf
    iv, fl = gis_frames()
    iv['date'] = iv['date'].dt.strftime('%d.%m.%Y')        # сырые таблицы проекта хранят даты строками
    fl['date'] = fl['date'].dt.strftime('%d.%m.%Y')
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Интервал перфорации', 960, 1000, None, None)])
    sch = pc.schematic(cons, None, gis=gc.prepare('7', iv, fl))
    assert sch['gis']['dates'] == ['2024-04-01', '2024-10-01']
    fig, ax = plt.subplots()
    pdf.draw_schematic(ax, sch)
    assert ax.get_xlim()[0] == -3.2 - gc.SHIFT                   # место под колонки слева
    plt.close(fig)


def test_bottom_label_shows_date_or_year():
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Интервал перфорации', 960, 1000, None, None)])
    def label(**row):
        sch = pc.schematic(cons, 1005, bottom_date=pc.bottom_stamp(row))
        return next(l['text'] for l in sch['labels'] if l['text'].startswith('Забой'))
    assert label(date=pd.Timestamp('2025-03-12')) == 'Забой 1005 м (отбит 12.03.2025)'
    assert label(date=None, year=2019) == 'Забой 1005 м (отбит 2019 г.)'
    assert label(date=None) == 'Забой 1005 м (отбит)'


def test_gis_frames_and_scale_meta_for_screen_and_pdf():
    from atlas import gis_columns as gc
    iv, fl = gis_frames()
    cons = frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Интервал перфорации', 960, 1000, None, None)])
    sch = pc.schematic(cons, None, gis=gc.prepare('7', iv, fl))
    assert [c['key'] for c in sch['gis']['columns']] == ['tech', 'collector', 'kg'] and sch['gis']['columns'][2]['scale'] == [0, 1]
    frames = [s for s in sch['shapes'] if s['t'] == 'frame']
    assert len(frames) == 3 and all(f['y0'] == sch['top'] and f['y1'] == sch['bottom'] for f in frames)
    texts = [s for s in sch['shapes'] if s['t'] == 'text']
    assert {t['text'] for t in texts} == {'0,40', '0,80'} and all(sch['top'] <= t['y0'] <= sch['bottom'] for t in texts)      # числа Кг: по одному на интервал с Кг, на обе даты (фильтр даты — на экране)


WELL58 = [('Эксплуатационная колонна', 0, 768.4, 168, 152), ('Интервал расширки, м', 768.8, 782.3, None, None), ('НКТ', 0, 752.7, 89, 73),
          ('Перфорированный патрубок', 746.6, 751.8, None, None), ('Пакер', 751.8, 752.7, None, None), ('Лево-правый переводник', 748.91, 749.03, None, None),
          ('Надфильтровые трубы', 752.7, 770.4, None, None), ('Фильтр', 770.4, 780.2, None, None), ('Зумпфовая труба', 777.64, 778.75, None, None),
          ('Клапанная система с хвостовиком', 778.75, 779.22, None, None), ('Элемент конструкции ЭК (не отмечен в мерах)', 751.0, 755.7, None, None)]


def test_blank_pipes_and_perforated_nipple_are_not_filter_or_perforation():
    """Скв. 58 (отчёт ГИС 2026): «Надфильтровые трубы» 752,7–770,4 сливались с фильтром 770,4–780,2 — на схеме фильтр «с 752,7»."""
    assert pc.classify('Надфильтровые трубы') == 'blank' and pc.classify('Трубы затворные (2 штуки)') == 'blank'
    assert pc.classify('Перфорированный патрубок') == 'perf_nipple' and pc.classify('Перфопатрубок') == 'perf_nipple'
    assert pc.classify('Зумпфовая труба') == 'equipment' and pc.classify('Клапанная система с хвостовиком') == 'equipment'
    assert pc.classify('Фильтр ФСЩ-89 (3 секции)') == 'filter' and pc.classify('Потайная колонна-фильтр') == 'filter'
    sch = pc.schematic(frame(WELL58), 781.4)
    filters = [(i['top'], i['bottom']) for i in sch['items'] if i['kind'] == 'filter']
    assert filters == [(770.4, 780.2)]
    assert not [i for i in sch['items'] if i['kind'] == 'perf']
    texts = ' | '.join(lab['text'] for lab in sch['labels'])
    assert 'Фильтр 770.4–780.2 м' in texts and 'Надфильтровые трубы 752.7–770.4 м' in texts and 'Перфорированный патрубок 746.6–751.8 м' in texts
    assert 'Зумпфовая труба' in texts and 'Элемент ЭК, нет в мерах 751–755.7 м' in texts
    assert pc.classify('Скважинное оборудование, не указанное в мере') == 'casing_mark'
    assert {'blank', 'perf_nipple', 'equipment', 'casing_mark'} <= {s['name'] for s in sch['shapes']}
    assert not [c for c in sch['checks'] if c['code'] == 'overlap']


def test_tech_state_from_gis_report_annotations_on_scheme():
    """Скв. 58: техсостояние из отчёта ГИС — колонка «Газ, ТС» (интервалы «есть») и пояснение под схемой (всё, в том числе вне окна и «не выявлено»)."""
    from atlas import gis_columns
    from atlas.modules._events import annotation_events
    day = pd.Timestamp('2026-07-02')
    ann = pd.DataFrame([('58', day, 'Скопление газа: за колонной', 5.1, 7.7, 'газ (воздух) в пустотах цементного камня за ЭК'),
                        ('58', day, 'Скопление газа: глинистая покрышка', 760.0, 762.0, 'в проницаемом прослое глинистой покрышки'),
                        ('58', day, 'Заколонный переток — не выявлено', None, None, 'Движение флюида по заколонному пространству не выявлено.'),
                        ('58', day, 'Дефекты НКТ и ЭК — не выявлено', None, None, 'Нарушений … не установлено.'),
                        ('58', day, 'Толщина стенки ЭК (МИД): 7–8,6 мм', 0.0, 768.4, 'Измеренная толщина …'),
                        ('58', day, 'Насыщение пласта-коллектора', 765.5, 780.2, 'газонасыщена в интервале 765,5 – 780,2 м [газонасыщен (уплотненный осадок)]'),
                        ('99', day, 'Скопление газа: за колонной', 10.0, 12.0, 'другая скважина')],
                       columns=['well', 'date', 'kind', 'from_m', 'to_m', 'text'])
    cols = gis_columns.prepare('58', None, None, ann)
    tech = [s for s in cols['shapes'] if s.get('col') == 'tech']
    assert sorted((s['y0'], s['y1']) for s in tech) == [(5.1, 7.7), (760.0, 762.0)]
    assert any(s.get('col') == 'kg' and s['y0'] == 765.5 and 'газонасыщен' in s['name'] for s in cols['shapes'])     # Кг нет — полоса насыщения из текста
    note = cols['notes'][0]
    assert note.startswith('Техсостояние по ГИС 02.07.2026') and 'за колонной 5,1–7,7 м' in note and 'заколонный переток' in note and 'дефекты НКТ и ЭК' in note and 'Толщина стенки ЭК' in note
    sch = pc.schematic(frame([('Эксплуатационная колонна', 0, 768.4, 168, 152), ('НКТ', 0, 752.7, 89, 73), ('Фильтр', 770.4, 780.2, None, None)]), 781.4, gis=cols)
    assert note in sch['notes'] and any(s.get('col') == 'tech' and s['y0'] == 760.0 for s in sch['shapes'])
    assert 'tech' in [c['key'] for c in sch['gis']['columns']]
    kinds = [e.label for e in annotation_events(ann, ['58'])]
    assert any('за колонной' in k for k in kinds) and not any('не выявлено' in k or 'Толщина' in k for k in kinds)


def test_simple_scheme_keeps_casing_tubing_filter_perf_and_artificial_only():
    """Переключатель «Подробная / Упрощённая»: в упрощённой — ЭК, НКТ, фильтры, перфорация и ИЗ; второстепенное скрыто с пояснением."""
    rows = WELL58 + [('Интервал перфорации', 760.0, 765.0, None, None), ('Искусственный забой', 779.22, 779.22, None, None)]
    full = pc.schematic(frame(rows), 781.4)
    simple = pc.schematic(frame(rows), 781.4, detail='simple')
    assert {i['kind'] for i in full['items']} > {i['kind'] for i in simple['items']}
    assert {i['kind'] for i in simple['items']} == {'casing', 'tubing', 'filter', 'perf', 'artificial'}
    assert any(n.startswith('Упрощённая схема: скрыто элементов') and 'Пакер' in n for n in simple['notes'])
    assert [c['code'] for c in simple['checks']] == [c['code'] for c in full['checks']]       # проверки — по всем элементам


def test_scheme_uses_latest_construction_even_after_selected_season(tmp_path):
    """Скв. 58: снимок конструкции из отчёта ГИС (02.07.2026) позже конца последнего сезона отбора — паспорт отсекал его по дате сезона
    и писал «Нет конструкции на схему». Схема — последний снимок и последний отбитый забой, с датой; сезоны на неё не влияют."""
    from _wells_data import well_frames
    projects = Projects(tmp_path)
    pid = projects.create_demo()
    frames = well_frames()
    last = frames['production']['date'].max()
    frames['construction'] = frames['construction'].assign(date=last + pd.Timedelta(days=120))
    frames['bottom'] = pd.concat([frames['bottom'], pd.DataFrame({'well': ['31'], 'date': [last + pd.Timedelta(days=120)], 'bottom_m': [990.0]})],
                                 ignore_index=True)
    projects.store.commit(pid, frames=frames, action='Конструкция позже сезонов')
    client = TestClient(create_app(projects))
    card = client.get(f'/api/projects/{pid}/passport/card', params={'well': WELL}).json()
    assert card['schematic']['items'] and card['schematic']['bottom_m'] == 990.0
    assert card['construction_date'] == (last + pd.Timedelta(days=120)).strftime('%d.%m.%Y')


def test_scheme_carries_both_compositions_for_the_screen_switch():
    """Переключатель «Подробная / Упрощённая» на экране (паспорт, ГИС, развёрнутый вид) берёт обе схемы из одного ответа."""
    rows = WELL58 + [('Искусственный забой', 779.22, 779.22, None, None)]
    full = pc.schematic(frame(rows), 781.4)
    assert full['detail'] == 'full' and {i['kind'] for i in full['alt']['items']} == {'casing', 'tubing', 'filter', 'artificial'}
    simple = pc.schematic(frame(rows), 781.4, detail='simple')
    assert simple['detail'] == 'simple' and len(simple['alt']['items']) == len(full['items'])
    only = pc.schematic(frame([('Эксплуатационная колонна', 0, 1010, 168, 150), ('Фильтр', 960, 1005, None, None)]), None)
    assert 'alt' not in only          # нечего скрывать — переключателя нет


def test_w32_perforated_pipe_and_reaming_perforation_rule():
    """Скв. 32: «Перфорированный труба» — элемент НКТ, не перфорация; расширка и перфорация вместе — подсказка с причиной."""
    assert pc.classify('Перфорированный труба') == 'perf_nipple' and pc.classify('Перфорированная труба НКТ') == 'perf_nipple'
    ok = pc.schematic(frame([('Эксплуатационная колонна', 0, 757.8, 168, 150), ('Перфорированный труба', 729.3, 736.8, None, None),
                             ('Фильтр', 757.9, 767.6, None, None), ('Расширка открытого ствола', 758.7, 768.8, None, None)]), 771.0)
    assert not [c for c in ok['checks'] if c['code'] == 'reaming_and_perf']
    bad = pc.schematic(frame([('Эксплуатационная колонна', 0, 757.8, 168, 150), ('Интервал перфорации', 750.0, 760.0, None, None),
                              ('Расширка открытого ствола', 758.7, 768.8, None, None)]), 771.0)
    hint = [c for c in bad['checks'] if c['code'] == 'reaming_and_perf']
    assert hint and hint[0]['level'] == 'warning' and 'вместе они не бывают' in hint[0]['text'] and any(i['kind'] == 'perf' for i in bad['items'])     # не удаляется


def test_program_notes_show_gdi_program_and_krs_in_injection():
    import pandas as pd
    from atlas.passport_card import program_notes
    prog = pd.DataFrame({'well': ['31', '32'], 'season': ['2025-2026'] * 2, 'stage': ['I этап', 'II этап'],
                         'reason': ['план капремонта', 'давно не проводились'], 'krs_injection': [True, False]})
    assert program_notes(prog, '31') == ['Программа ГДИ 2025-2026: I этап, план капремонта (КР в сезоне закачки: ГДИ после ремонта).']
    assert program_notes(prog, '99') == [] and program_notes(None, '31') == []


def test_perforated_liner_is_its_own_kind_not_perforation():
    """«Перфорированный хвостовик» (скв. 410) — отдельный элемент: не перфорация, не скрывается как хвостовик, рисуется похоже, но отличимо."""
    assert pc.classify('Перфорированный хвостовик') == 'perf_liner' and pc.classify('Хвостовик перфорированный') == 'perf_liner' and pc.classify('Перф. хвостовик') == 'perf_liner'
    assert pc.classify('Интервал перфорации') == 'perf' and pc.classify('Хвостовик') is None and pc.classify('Потайная колонна-фильтр') == 'filter'
    cons = frame([('Эксплуатационная колонна', 0, 793.9, 168, 150), ('Фильтр', 759.45, 772.45, None, None), ('Хвостовик перфорированный', 773.0, 782.0, None, None),
                  ('Интервал перфорации', 761.0, 771.0, None, None)])
    sch = pc.schematic(cons, 782.0)
    assert {i['kind'] for i in sch['items']} >= {'perf', 'perf_liner', 'filter'}
    names = {s['name'] for s in sch['shapes']}
    assert 'perf_liner' in names and 'perf' in names
    assert any(l['text'].startswith('Хвостовик перфорированный 773') for l in sch['labels']) and any(l['text'].startswith('Перфорация 761') for l in sch['labels'])
    assert not [c for c in sch['checks'] if c['code'] == 'reaming_and_perf']




def test_import_autodetects_script_built_databases(tmp_path):
    """БД из скриптов подхватываются импортом сами: «Конструкция_для_Атласа» (с столбцом «Набор») — как конструкция, лист «Замеры забоя» книги шаблонирования — как забой;
    справочные листы книги (БД шаблонирования с английскими/техническими полями) — «не распознана», без ошибок и без ложного забоя."""
    from atlas.imports import Imports
    cons = tmp_path / 'Конструкция_v14_для_Атласа.xlsx'
    pd.DataFrame([['410', '2026-08-20', 'Фильтр', 758.2, 772.45, None, None, 'комбинированный (подсказки)', 'источник: ГИС']],
                 columns=['Скважина', 'Дата конструкции', 'Элемент', 'Верх интервала, м', 'Низ интервала, м', 'Наружный диаметр, мм', 'Внутренний диаметр, мм', 'Набор', 'Комментарий']
                 ).to_excel(cons, sheet_name='Конструкция', index=False)
    tem = tmp_path / 'БД_шаблонирования_v5.xlsx'
    with pd.ExcelWriter(tem) as xw:
        pd.DataFrame([['410', '2026-08-20', 'доход шаблона', 763.4, 'БД ГИС из отчётов', 'Да']], columns=['Скважина', 'Дата', 'Вид', 'Глубина, м', 'Источник данных', 'Принято']).to_excel(xw, sheet_name='БД шаблонирования', index=False)
        pd.DataFrame([['410', '2026-08-20', 763.4, None, 'остановка прибора', 'доход шаблона; БД ГИС из отчётов']],
                     columns=['Скважина', 'Дата', 'Текущий забой, м', 'Диаметр шаблона, мм', 'Метод замера', 'Комментарий']).to_excel(xw, sheet_name='Замеры забоя', index=False)
    imports = Imports(Projects(tmp_path / 'storage'))
    for path, want in ((cons, {'Конструкция': 'construction'}), (tem, {'БД шаблонирования': 'unknown', 'Замеры забоя': 'bottom'})):
        token = imports.upload(path.name, path.read_bytes())['token']
        rows, problems, _options, errors = imports.simple([{'token': token}], 'auto')
        assert not errors and {r['sheet']: r['module'] for r in rows} == want, (path.name, [(r['sheet'], r['module']) for r in rows])
        assert {r['sheet'] for r in rows if r.get('use')} == {k for k, v in want.items() if v != 'unknown'}






def test_scheme_carries_three_construction_sets_without_crossing():
    """Наборы конструкции (столбец «Набор»): по промысловым данным / по данным ГИС / комбинированный. Схема отдаёт все три в одном ответе; общие строки (пачки ГИС) — во всех."""
    rows = pd.DataFrame([
        ('комбинированный (подсказки)', 'Эксплуатационная колонна', 0, 793.9), ('комбинированный (подсказки)', 'Фильтр', 758.2, 772.45),
        ('по промысловым данным', 'Эксплуатационная колонна', 0, 793.9), ('по промысловым данным', 'Фильтр', 759.45, 772.45), ('по промысловым данным', 'Искусственный забой', 782.0, 782.0),
        ('по данным ГИС', 'Фильтр', 758.2, 763.2), (None, 'Пласт, пачка «Верхняя»', 761.0, 785.0)], columns=['data_set', 'element', 'top_m', 'bottom_m'])
    sch = pc.with_sets(rows, lambda r: pc.schematic(r, 763.4))
    assert sch['set'] == 'комбинированный (подсказки)' and [x['key'] for x in sch['sets']] == ['комбинированный (подсказки)', 'по промысловым данным', 'по данным ГИС']
    by = {x['key']: x['scheme'] for x in sch['sets']}
    flt = lambda s: [(i['top'], i['bottom']) for i in s['items'] if i['kind'] == 'filter']
    assert flt(sch) == [(758.2, 772.45)] and flt(by['по промысловым данным']) == [(759.45, 772.45)] and flt(by['по данным ГИС']) == [(758.2, 763.2)]
    assert all(any(i['kind'] == 'pay' for i in s['items']) for s in (sch, by['по промысловым данным'], by['по данным ГИС']))          # общая строка — во всех наборах
    assert not [i for i in by['по данным ГИС']['items'] if i['kind'] in ('casing', 'artificial')]                                    # ГИС их не определил — в наборе ГИС их нет
    assert 'sets' not in pc.with_sets(rows[rows.data_set == 'по данным ГИС'], lambda r: pc.schematic(r, 763.4))


def test_import_keeps_same_element_in_different_construction_sets(tmp_path):
    """Столбец «Набор» входит в ключ дублей: одинаковый элемент в наборах «по промысловым данным» и «по данным ГИС» — две строки, не дубль."""
    from atlas.imports import Imports
    path = tmp_path / 'Конструкция_наборы.xlsx'
    pd.DataFrame([['410', '2026-08-20', 'Эксплуатационная колонна', 0, 793.9, 168, 150, 'по промысловым данным'],
                  ['410', '2026-08-20', 'Эксплуатационная колонна', 0, 793.9, 168, 150, 'комбинированный (подсказки)'],
                  ['410', '2026-08-20', 'Фильтр', 758.2, 763.2, None, None, 'по данным ГИС']],
                 columns=['Скважина', 'Дата конструкции', 'Элемент', 'Верх интервала, м', 'Низ интервала, м', 'Наружный диаметр, мм', 'Внутренний диаметр, мм', 'Набор']
                 ).to_excel(path, sheet_name='Конструкция', index=False)
    imports = Imports(Projects(tmp_path / 'storage'))
    token = imports.upload(path.name, path.read_bytes())['token']
    pid = imports.projects.create_demo()
    pending = imports.check(pid, {'files': [{'token': token}], 'mode': 'auto', 'view': 'simple'})
    imports.apply(pid, {'pending': pending['id'], 'accept': True})
    c = imports.projects.data(pid)['construction']
    c = c[c.well.astype(str) == '410']
    assert sorted(c.data_set) == ['комбинированный (подсказки)', 'по данным ГИС', 'по промысловым данным']


def test_card_has_year_tiles_and_they_export(env, krs_loaded):
    client, pid, _ = env
    card = client.get(f'/api/projects/{pid}/passport/card', params={'well': WELL}).json()
    ids = {c['id'] for c in card['charts'] if c.get('heat')}
    assert 'passport-krs-tiles' in ids                      # КРС скважины 31 загружены в фикстуре, плитка идёт общей тепловой картой
    r = client.post(f'/api/projects/{pid}/passport/export', json={'well': WELL, 'seasons': [], 'target': 'chart', 'id': 'passport-krs-tiles', 'format': 'png', 'dpi': 100})
    assert r.status_code == 200 and r.content[:4] == b'\x89PNG'
