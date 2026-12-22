"""PyCharm owns the foreground server; users click its URL to open the website."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import threading
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent


def health(url):
    try:
        with urllib.request.urlopen(url + '/api/health', timeout=1) as response:
            return json.load(response)
    except (OSError, ValueError, urllib.error.URLError):
        return None


def main(argv=None):
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description='岩心报告智能解析系统')
    browser_options = parser.add_mutually_exclusive_group()
    browser_options.add_argument('--open-browser', action='store_true', help='显式自动打开专用Edge窗口；默认仅显示网址供手动点击')
    browser_options.add_argument('--no-browser', action='store_true', help='兼容参数：仅显示网址并持续运行（默认行为），Ctrl+C或PyCharm停止')
    parser.add_argument('--exit-on-close', action='store_true', help='显式启用旧模式：关闭最后一个项目页面后退出')
    parser.add_argument('--port', type=int, help='本次运行使用的端口，不修改本机配置')
    parser.add_argument('--headless-browser', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.no_browser and args.exit_on_close:
        parser.error('--no-browser与--exit-on-close不能同时使用')
    try:
        import uvicorn
        from app.config import DATA_DIR, get_settings
        from app.db import check_database
        from app.desktop_browser import DesktopBrowser, find_edge
        from app.runtime_lifecycle import runtime
    except ImportError:
        print('依赖缺失，请在项目解释器中安装 requirements.lock.txt 中的依赖。', flush=True)
        return 1
    settings = get_settings()
    server_settings = settings.get('server', {})
    host = server_settings.get('host', '127.0.0.1')
    try:
        port = args.port if args.port is not None else int(server_settings.get('port', 8000))
    except (ValueError, TypeError):
        print('网站端口配置无效。', flush=True)
        return 1
    if host not in ('127.0.0.1', 'localhost') or not 1 <= port <= 65535:
        print('网站仅允许本机地址及1–65535的有效端口。', flush=True)
        return 1
    url = f'http://{host}:{port}'
    existing = health(url)
    if isinstance(existing, dict) and existing.get('app') == 'rock_report_app':
        print(f'本项目已有服务运行：{url}\n本次运行未接管原进程。请先停止原来的运行窗口，再重新启动。', flush=True)
        return 1
    with socket.socket() as probe:
        try:
            probe.bind((host, port))
        except OSError:
            print(f'端口 {port} 已被占用，网站未启动。请先确认原进程或选择其他端口。', flush=True)
            return 1
    database = check_database()
    if not database['connected']:
        print('网站未启动：' + database['message'], flush=True)
        print('请确认MySQL已由你手动启动，且本项目数据库配置正确，再运行run.py。', flush=True)
        return 1
    auto_open = (args.open_browser or args.headless_browser) and not args.no_browser
    edge = find_edge() if auto_open else None
    if auto_open and edge is None:
        print('未找到Microsoft Edge。请安装Edge，或用 --no-browser 以前台服务方式运行。', flush=True)
        return 1
    runtime.disable()
    if args.exit_on_close:
        runtime.configure(url)
    from app.api import app, begin_runtime_shutdown
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, reload=False, workers=1,
                                          loop='asyncio', http='h11', ws='none', log_level='info'))
    done = threading.Event()
    browser = None if not auto_open else DesktopBrowser(edge, url, runtime.session_id, DATA_DIR,
                                                        headless=args.headless_browser)
    launch_failed = []

    def watch_window():
        deadline = time.monotonic() + 60
        while not done.wait(0.1):
            if server.should_exit:
                return
            if server.started:
                break
            if time.monotonic() >= deadline:
                print('网站启动超时，请查看运行窗口中的错误。', flush=True)
                launch_failed.append(True)
                server.should_exit = True
                return
        if done.is_set():
            return
        if browser is not None:
            try:
                browser.start()
                print('网站窗口已打开。', flush=True)
            except OSError:
                print('专用网站窗口启动失败，正在停止本次服务。', flush=True)
                launch_failed.append(True)
                runtime.begin_shutdown()
                begin_runtime_shutdown()
                server.should_exit = True
                return
        else:
            print(f'服务已就绪，请点击网址手动打开网站：{url}', flush=True)
        if not args.exit_on_close:
            return
        print('已显式启用关页退出：关闭最后一个项目页面约12秒后退出。', flush=True)
        while not done.wait(0.5):
            if runtime.should_close(browser_exited=browser.exited() if browser is not None else None):
                runtime.begin_shutdown()
                if not runtime.has_page_activity:
                    launch_failed.append(True)
                    print('浏览器未能建立网站会话，正在停止本次服务。请检查Edge后重试。', flush=True)
                else:
                    print('网站窗口已关闭，正在保存处理进度并退出；MySQL仍由你自行管理。', flush=True)
                begin_runtime_shutdown()
                server.should_exit = True
                return

    watcher = None
    if args.exit_on_close or auto_open:
        watcher = threading.Thread(target=watch_window, name='website-window', daemon=True)
        watcher.start()
    print(f'MySQL连接正常。网站由本次运行持有：{url}', flush=True)
    if not args.exit_on_close:
        print('服务会持续运行，关闭网页后可再次点击网址；按Ctrl+C或PyCharm停止按钮退出。', flush=True)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        done.set()
        if watcher is not None:
            watcher.join(timeout=5)
        if browser is not None:
            browser.close()
        runtime.disable()
    if not server.started:
        print('网站未能完成启动，请查看上方错误。', flush=True)
        return 1
    print('网站程序已退出。', flush=True)
    return 1 if launch_failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
