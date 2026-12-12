"""Книга диагностики с обычными диаграммами Excel без макросов."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.formatting.rule import ColorScaleRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink

from . import render
from .engine.core.export_style import group_digits_on, grouping


def report(result, params, revision):
    wb = Workbook()
    cover = wb.active
    cover.title = 'Обзор'
    cover.sheet_view.showGridLines = False
    cover.column_dimensions['A'].width = 38
    cover.column_dimensions['B'].width = 78
    mode = 'Отбор' if params['kind'] == 'withdrawal' else 'Закачка'
    cover.append(['Диагностика фонда', mode])
    cover.append(['Версия данных проекта', revision])
    cover.append(['Сезоны', ', '.join(params['periods'])])
    cover.append(['Порог полноты за сутки, %', params['coverage']])
    cover.append(['Минимум пар суток, %', params['pairs']])
    for stat in result.summary:
        cover.append([stat.label, stat.value])
    for note in result.notes:
        cover.append([note.text])
        cover.merge_cells(start_row=cover.max_row, end_row=cover.max_row, start_column=1, end_column=2)
        cover.cell(cover.max_row, 1).alignment = Alignment(wrap_text=True, vertical="center")
        cover.row_dimensions[cover.max_row].height = 56
    for table in result.tables:
        sheet = wb.create_sheet(table.title[:31])
        render.plain_sheet(sheet, table)
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(table.columns))}{len(table.frame) + 1}"
    for i, chart in enumerate(result.charts, 1):
        if chart.heat:
            heat = chart.heat
            sheet = wb.create_sheet('Тепловая карта')
            sheet.append([f'Скважина · {heat.unit}', *heat.columns])
            for label, row in zip(heat.rows, heat.values):
                sheet.append([label, *row])
            sheet.freeze_panes = 'B2'
            for col in sheet.columns:
                sheet.column_dimensions[col[0].column_letter].width = 24
                for cell in col[1:]:
                    if cell.column > 1:
                        cell.number_format = '0.000'
                        if cell.value is None:
                            cell.fill = PatternFill('solid', fgColor='DBE1E5')
            sheet.conditional_formatting.add(f'B2:{get_column_letter(sheet.max_column)}{sheet.max_row}',
                ColorScaleRule(start_type='num', start_value=0, start_color='F1F8F9',
                               end_type='num' if heat.maximum else 'max', end_value=heat.maximum, end_color='3FB8AB'))
            cover.append([sheet.title, chart.title])
        else:
            title = f'График {i}'
            with grouping(group_digits_on(chart.style)):
                render.add_chart_sheets(wb, chart, f'Ряды {i}', title)
            cover.append([title, chart.title])
        link = cover.cell(cover.max_row, 1)
        link.hyperlink = Hyperlink(ref=link.coordinate, location=f"'{link.value}'!A1", display=link.value)
        link.style = 'Hyperlink'
    for sheet in wb:
        if sheet.title.startswith('График '):
            continue
        for cell in sheet[1]:
            cell.fill = PatternFill('solid', fgColor='135C65')
            cell.font = Font(bold=True, color='FFFFFF')
        for row in sheet:
            for cell in row:
                if cell.data_type == 'f':
                    cell.data_type = 's'  # исходные подписи скважин не исполняются как формулы
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue(), f'Диагностика фонда — {mode}.xlsx', render.XLSX
