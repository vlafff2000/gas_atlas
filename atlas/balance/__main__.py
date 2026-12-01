import argparse
import csv
import json
from pathlib import Path
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException

from .service import create_app, parse_case, run_case
from .workbook import read_calibration, read_case, verify_workbook


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, default=str, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                    encoding='utf-8')


def _write_chart(path: Path, rows: list[dict]) -> None:
    from plotly.graph_objects import Figure, Scatter

    figure = Figure()
    dates = [row['date'] for row in rows]
    for key, label in [('inner_pressure', 'Эксплуатационная зона · расчёт'),
                       ('object_pressure', 'Весь объект · расчёт'),
                       ('inner_pressure_fact', 'Эксплуатационная зона · факт'),
                       ('object_pressure_fact', 'Весь объект · факт')]:
        values = [row[key] for row in rows]
        if any(value is not None for value in values):
            figure.add_trace(Scatter(x=dates, y=values, name=label,
                                     mode='markers' if key.endswith('_fact') else 'lines'))
    figure.update_layout(title='Пластовое давление', xaxis_title='Дата', yaxis_title='кгс/см²',
                         hovermode='x unified')
    figure.write_html(str(path))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='Двухзонная балансовая модель объекта')
    commands = parser.add_subparsers(dest='command', required=True)
    for name, description in [
        ('verify', 'Сверить расчёт с сохранёнными результатами Excel'),
        ('extract', 'Подготовить файл с исходным состоянием и сутками из книги'),
        ('run', 'Посчитать модель и сохранить результаты'),
        ('serve', 'Запустить локальный HTTP API'),
    ]:
        command = commands.add_parser(name, help=description)
        command.add_argument('workbook', type=Path, help='Исходная книга Excel с калибровкой')
        if name == 'extract':
            command.add_argument('output', type=Path)
        elif name == 'run':
            command.add_argument('output', type=Path, help='Результаты JSON')
            command.add_argument('--input', type=Path, help='Новые исходные данные JSON')
            command.add_argument('--csv', type=Path, help='Таблица результатов CSV')
            command.add_argument('--html', type=Path, help='График давления HTML')
        elif name == 'serve':
            command.add_argument('--port', type=int, default=8765)
    opts = parser.parse_args(argv)
    try:
        protected = [opts.workbook, getattr(opts, 'input', None)]
        outputs = [getattr(opts, key, None) for key in ('output', 'csv', 'html')]
        destinations = [path.resolve() for path in outputs if path is not None]
        if len(set(destinations)) != len(destinations) or set(destinations).intersection(
                path.resolve() for path in protected if path is not None):
            raise ValueError('Укажите отдельные файлы для входных данных и каждого результата')
        if opts.command == 'verify':
            print(json.dumps(verify_workbook(opts.workbook), ensure_ascii=False, indent=2))
        elif opts.command == 'serve':
            import uvicorn
            uvicorn.run(create_app(read_calibration(opts.workbook)), host='127.0.0.1', port=opts.port)
        elif opts.command == 'extract':
            from dataclasses import asdict
            _, initial, daily, _ = read_case(opts.workbook)
            _write_json(opts.output, {'initial': asdict(initial), 'daily': [asdict(row) for row in daily]})
        else:
            if opts.input:
                c = read_calibration(opts.workbook)
                initial, daily = parse_case(json.loads(opts.input.read_text(encoding='utf-8-sig')))
            else:
                c, initial, daily, _ = read_case(opts.workbook)
            report = run_case(c, initial, daily)
            _write_json(opts.output, report)
            rows = report['rows']
            if opts.csv:
                with opts.csv.open('w', newline='', encoding='utf-8-sig') as file:
                    writer = csv.DictWriter(file, fieldnames=list(rows[0]), delimiter=';')
                    writer.writeheader()
                    writer.writerows(rows)
            if opts.html:
                _write_chart(opts.html, rows)
    except (ValueError, OverflowError, OSError, BadZipFile, InvalidFileException) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
