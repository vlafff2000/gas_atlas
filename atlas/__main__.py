"""Запуск: ``python -m atlas``.

Поднимает ядро на 127.0.0.1 и открывает окно приложения (pywebview). Если pywebview не
установлен или указан ``--browser`` — открывает обычный браузер. Ядро и интерфейс об оболочке
не знают.
"""
from __future__ import annotations

import argparse
import logging
import socket
import threading
import time
import webbrowser

import uvicorn

from . import VERSION
from . import second_window
from .api import create_app


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def wait_ready(port: int, timeout: float = 20) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog='atlas', description=f'Газовый атлас {VERSION}')
    parser.add_argument('--port', type=int, default=0, help='порт (по умолчанию свободный)')
    parser.add_argument('--browser', action='store_true', help='открыть в браузере, а не в окне')
    parser.add_argument('--server', action='store_true', help='только сервер, ничего не открывать')
    parser.add_argument('--gdi', action='store_true', help='отдельное приложение «Атлас ГДИ»')
    args = parser.parse_args(argv)
    title = 'Атлас ГДИ' if args.gdi else 'Газовый атлас'
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')

    from .api_projects import attach_log
    from .runlog import announce
    attach_log()
    announce()

    port = args.port or (8765 if args.server and not args.gdi else free_port())
    url = f'http://127.0.0.1:{port}/'
    server = uvicorn.Server(uvicorn.Config(create_app(gdi_only=args.gdi), host='127.0.0.1', port=port, log_level='warning'))

    if args.server:
        print(f'{title} {VERSION}: {url}')
        server.run()
        return

    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    if not wait_ready(port):
        raise SystemExit('Сервер не запустился, см. журнал выше')

    webview = None
    if not args.browser:
        try:
            import webview  # pywebview
        except Exception as error:  # нет пакета или не загрузился pythonnet/.NET
            print(f'Окно приложения недоступно ({error}) — открываю в браузере')
    if webview is not None:
        try:  # выгрузка графиков и таблиц из окна приложения (pywebview 5+)
            webview.settings['ALLOW_DOWNLOADS'] = True
        except (AttributeError, TypeError):
            pass
        try:
            webview.create_window(title, url, width=1440, height=900, min_size=(1024, 680))
            second_window.set_opener(lambda h: webview.create_window(f'{title} — окно 2', url + h, width=1440, height=900, min_size=(1024, 680)))
            webview.start()
            server.should_exit = True
            return
        except Exception as error:  # напр. нет WebView2 на Windows или GTK/Qt на Linux
            print(f'Окно приложения не открылось ({error}) — открываю в браузере')
    second_window.set_opener(lambda h: webbrowser.open(url + h))
    if not args.browser:  # РЕД ОС: окно приложения через Яндекс/Chromium/Chrome (--app), закрыли окно — сервер остановился
        from .app_window import open_app_window, wait_closed
        proc = open_app_window(url, title)
        if proc is not None:
            if wait_closed(proc):
                server.should_exit = True
                return
            print(f'{title} {VERSION}: {url}  (окно открыто в уже запущенном браузере, остановка — Ctrl+C)')
            try:
                thread.join()
            except KeyboardInterrupt:
                server.should_exit = True
            return
    webbrowser.open(url)
    print(f'{title} {VERSION}: {url}  (остановка — Ctrl+C)')
    try:
        thread.join()
    except KeyboardInterrupt:
        server.should_exit = True


if __name__ == '__main__':
    main()
