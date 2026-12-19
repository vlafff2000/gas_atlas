"""HTTP раздела «Импорт данных». Логика — ``atlas/imports.py``.

| Запрос | Что делает |
|---|---|
| `POST /api/import/files?name=файл.xlsx` (тело — байты файла) | принять файл, ответ: `token`, листы |
| `GET /api/import/files/{token}` | текущее содержимое загруженного файла (после правки строк) |
| `POST /api/import/rows` `{token, sheet, row, encoding, delimiter}` | окно строк листа вокруг строки из журнала |
| `POST /api/projects/{pid}/import/fix` `{token, sheet, edits, confirm}` | записать правки в файл (копия оригинала — в проекте) |
| `GET /api/import/options` | типы таблиц, поля сопоставления, роли листов давлений |
| `POST /api/import/inspect` `{view, mode, files}` | простой режим: таблица всех листов; подробный — листы файлов |
| `POST /api/import/sheet` `{token, sheet, encoding, delimiter, mode, header, module, pressure, fonds}` | редактор листа |
| `POST /api/import/profile` `{…, spec, remember}` | «Запомнить для файлов с такой же шапкой» |
| `GET /api/import/templates`, `GET /api/import/templates/{name}` | шаблоны и примеры |
| `POST /api/projects/{pid}/import/check` | «Проверить файлы» |
| `POST /api/projects/{pid}/import/apply` `{pending, policy, accept}` | «Применить загрузку» |
| `POST /api/projects/{pid}/import/table` `{pending, table, format}` | журнал проверки / таблица CSV, XLSX |
| `POST /api/projects/{pid}/import/pressure` `{files, choices, overrides, duplicate}` | данные давлений: роли листов и сопоставление |
| `POST /api/projects/{pid}/import/pressure/apply` `{pending, mode}` | сохранить данные давлений |
| `GET /api/projects/{pid}/import/base-model` · `POST …` `{model}` · `POST …/apply` `{fields, mode}` | базовая модель проекта: выбор, сверка с `well_geo`, перенос X, Y, альтитуды, перфорации (`atlas/base_model.py`) |
| `POST /api/projects/{pid}/import/ggh` `{token, sheet}` · `…/ggh/apply` `{pending, mode}` | данные ГГХ: проверка листа и сохранение (`atlas/engine/core/ggh_import.py`) |
| `GET /api/projects/{pid}/import/checklist` | чек-лист видов данных: сколько строк уже в проекте и в каком виде нужен файл |
| `GET /api/import/pressure-demo`, `GET /api/import/pressure-demo/{variant}/{name}` | демонстрационные варианты кроссплота и их книги |
| `POST /api/projects/{pid}/import/pressure-demo` `{variant}` | вариант сразу в демонстрационный проект |
"""
from __future__ import annotations

import json
import logging
from urllib.parse import quote

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import gas_passport, gauge_inputs
from . import gis_reports, import_checklist, render, research_import, research_reports
from .api import Failure, error
from .contract import MissingData, ParamError
from .imports import GDI_TABLES, Imports
from .api_projects import internal_error_text
from .projects import Conflict

log = logging.getLogger(__name__)
MAX_UPLOAD = 512 * 1024 ** 2


def _wrap(work, raw_body=False):
    async def handler(request: Request):
        try:
            raw = await request.body() if request.method == 'POST' else b''
            if raw_body:
                body = raw
            else:
                body = json.loads(raw) if raw.strip() else {}
                if not isinstance(body, dict):
                    return error(400, 'Тело запроса должно быть объектом JSON')
        except ValueError:
            return error(400, 'Тело запроса должно быть JSON')
        try:
            out = await run_in_threadpool(work, request, body)
        except Failure as e:
            return error(e.status, str(e))
        except ParamError as e:
            return error(400, str(e))
        except (MissingData, Conflict) as e:
            return error(409, str(e))
        except KeyError as e:
            return error(404, str(e.args[0]) if e.args else 'Не найдено')
        except Exception:
            log.exception('Сбой запроса %s', request.url.path)
            return error(500, internal_error_text())
        return out if isinstance(out, Response) else JSONResponse(out)
    return handler


def attachment(content: bytes, name: str, mime: str) -> Response:
    return Response(content, media_type=mime, headers={'Content-Disposition': f"attachment; filename*=UTF-8''{quote(name)}"})


def routes(projects, *, gdi_only=False) -> list[Route]:
    imports = Imports(projects, gdi_only=gdi_only)
    reports = research_reports.Reports(projects)
    gis_documents = gis_reports.GisReports(projects)

    def upload(request, body: bytes):
        if len(body) > MAX_UPLOAD:
            raise Failure(413, 'Размер файла превышает 512 МБ.')
        return imports.upload(request.query_params.get('name', 'Файл'), body)

    gdi_templates = {'Шаблон_ГДИ.xlsx', 'Шаблон_динамики.xlsx', 'Шаблон_групп.xlsx',
                     'Шаблон_конструкции.xlsx', '06_GDI_5_columns.csv'}

    def templates(request, body):
        return [item for item in imports.templates() if not gdi_only or item['name'] in gdi_templates]

    def template(request, body):
        name = request.path_params['name']
        if gdi_only and name not in gdi_templates:
            raise Failure(404, 'Шаблон недоступен в Атласе ГДИ.')
        content = imports.template(name)
        mime = 'text/csv' if name.endswith('.csv') else 'text/plain' if name.endswith('.txt') else \
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        return attachment(content, name, mime)

    def table(request, body):
        t = imports.pending_table(request.path_params['pid'], body.get('pending'), body.get('table'))
        if body.get('format') == 'csv':
            content, name, mime = render.table_csv(t)
        else:
            content, name, mime = render.tables_file([t], t.title)
        return attachment(content, name, mime)

    def demo_book(request, body):
        name = request.path_params['name']
        return attachment(imports.pressure_demo_book(request.path_params['variant'], name), name,
                          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    def plan_xlsx(request, body):
        content, name = imports.plan_xlsx(request.path_params['token'])
        return attachment(content, name, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    def file_bytes(request, body):
        name, content = imports.content(request.path_params['token'])
        return attachment(content, name, 'application/octet-stream')

    pid = lambda request: request.path_params['pid']   # noqa: E731
    def options(request, body):
        result = imports.options()
        if gdi_only:
            for field in ('types', 'sheet_types'):
                result[field] = [item for item in result[field] if item['value'] in GDI_TABLES or item['value'] == 'auto']
        return result

    routes = [
        Route("/api/projects/{pid}/import/gauge-inputs",
              _wrap(lambda r, b: gauge_inputs.preview(projects, pid(r), b)), methods=["POST"]),
        Route('/api/projects/{pid}/import/gas-passport',
              _wrap(lambda r, b: gas_passport.inspect(b, r.headers.get('x-pkg-password', '')), raw_body=True),
              methods=['POST']),
        Route('/api/projects/{pid}/import/research-file',
              _wrap(lambda r, b: research_import.import_file(projects, pid(r), r.query_params, b), raw_body=True),
              methods=['POST']),
        Route('/api/projects/{pid}/import/gdi-report/inspect',
              _wrap(lambda r, b: reports.inspect(pid(r), r.query_params.get('name', ''),
                                                  b, r.query_params.get('ocr') == 'true'), raw_body=True), methods=['POST']),
        Route('/api/projects/{pid}/import/gdi-report/apply',
              _wrap(lambda r, b: reports.apply(pid(r), b.get('token'), b.get('append') is True)), methods=['POST']),
        Route('/api/projects/{pid}/import/gis-report/inspect',
              _wrap(lambda r, b: gis_documents.inspect(pid(r), r.query_params.get('name', ''),
                                                        b, r.query_params.get('ocr') == 'true'), raw_body=True), methods=['POST']),
        Route('/api/projects/{pid}/import/gis-report/apply',
              _wrap(lambda r, b: gis_documents.apply(pid(r), b.get('token'), b.get('append') is True)), methods=['POST']),
        Route('/api/import/files', _wrap(upload, raw_body=True), methods=['POST']),
        Route('/api/import/files/{token}', _wrap(file_bytes)),
        Route('/api/import/files/{token}/plan.xlsx', _wrap(plan_xlsx)),
        Route('/api/import/rows', _wrap(lambda r, b: imports.rows(b)), methods=['POST']),
        Route('/api/import/options', _wrap(options)),
        Route('/api/import/inspect', _wrap(lambda r, b: imports.inspect(b)), methods=['POST']),
        Route('/api/import/sheet', _wrap(lambda r, b: imports.sheet(b)), methods=['POST']),
        Route('/api/import/profile', _wrap(lambda r, b: imports.profile(b)), methods=['POST']),
        Route('/api/import/templates', _wrap(templates)),
        Route('/api/import/templates/{name}', _wrap(template)),
        Route('/api/import/pressure-demo', _wrap(lambda r, b: imports.pressure_demo_variants())),
        Route('/api/import/pressure-demo/{variant}/{name}', _wrap(demo_book)),
        Route('/api/projects/{pid}/import/checklist', _wrap(lambda r, b: {'items': imports.checklist(pid(r))})),
        Route('/api/projects/{pid}/import/check', _wrap(lambda r, b: imports.check(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/apply', _wrap(lambda r, b: imports.apply(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/fix', _wrap(lambda r, b: imports.fix(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/table', _wrap(table), methods=['POST']),
        Route('/api/projects/{pid}/import/pressure', _wrap(lambda r, b: imports.pressure_inspect(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/pressure/apply', _wrap(lambda r, b: imports.pressure_apply(pid(r), b)),
              methods=['POST']),
        Route('/api/projects/{pid}/import/base-model', _wrap(lambda r, b: imports.base_model_state(pid(r)))),
        Route('/api/projects/{pid}/import/base-model', _wrap(lambda r, b: imports.base_model_choose(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/base-model/inventory', _wrap(lambda r, b: imports.base_model_inventory(pid(r)))),
        Route('/api/import/base-model/folder', _wrap(lambda r, b: imports.base_model_add_folder(b)), methods=['POST']),
        Route('/api/projects/{pid}/import/base-model/apply', _wrap(lambda r, b: imports.base_model_apply(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/ggh', _wrap(lambda r, b: imports.ggh_inspect(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/ggh/apply', _wrap(lambda r, b: imports.ggh_apply(pid(r), b)), methods=['POST']),
        Route('/api/projects/{pid}/import/pressure-demo', _wrap(lambda r, b: imports.pressure_demo_apply(pid(r), b)),
              methods=['POST']),
    ]
    if gdi_only:
        allowed = {'files', '{token}', 'rows', 'options', 'inspect', 'sheet', 'profile',
                   'check', 'apply', 'fix', 'table', 'templates', '{name}'}
        routes = [route for route in routes if route.path.rsplit('/', 1)[-1] in allowed
                  and not any(part in route.path for part in ('pressure', 'base-model', '/ggh/', '-report/'))]
    return routes
