from concurrent.futures import ThreadPoolExecutor
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import threading
import time
from unittest.mock import Mock
from urllib.request import urlopen

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import factor_service


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_start_and_reuse_real_factor_dashboard(tmp_path, monkeypatch):
    monkeypatch.setattr(factor_service.tempfile, "gettempdir", lambda: str(tmp_path))
    port = _free_port()
    process = None
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(
                lambda _: factor_service.ensure_factor_service(
                    port, log_path=tmp_path / "factor.log", startup_timeout=30,
                ),
                range(2),
            ))
        started = [result for result in results if result is not None]
        assert len(started) == 1
        process = started[0]
        assert process.poll() is None
        with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as response:
            assert json.load(response)["service"] == "factor-model"
        with urlopen(f"http://127.0.0.1:{port}/dashboard?target=sh603019", timeout=5) as response:
            assert response.status == 200
        assert factor_service.ensure_factor_service(port, log_path=tmp_path / "factor.log") is None
        assert process.poll() is None
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


def test_occupied_port_does_not_stop_or_replace_other_service(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(factor_service.tempfile, "gettempdir", lambda: str(tmp_path))

    class OtherService(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"service":"other"}')

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), OtherService)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_port
        assert factor_service.ensure_factor_service(port, log_path=tmp_path / "factor.log") is None
        assert "occupied" in caplog.text
        with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as response:
            assert json.load(response)["service"] == "other"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_api_lifespan_starts_factor_dashboard_in_background(tmp_path, monkeypatch):
    from api import main
    from tradingagents import limit_up_indicators
    from tradingagents.dataflows import trade_calendar

    monkeypatch.setattr(factor_service.tempfile, "gettempdir", lambda: str(tmp_path))
    port = _free_port()
    started = []

    def start():
        process = factor_service.ensure_factor_service(
            port, log_path=tmp_path / "factor.log", startup_timeout=30,
        )
        if process:
            started.append(process)

    async def idle():
        await asyncio.sleep(60)

    monkeypatch.setattr(main, "ensure_factor_service", start)
    monkeypatch.setattr(main, "init_db", lambda: None)
    monkeypatch.setattr(main, "get_job_store", lambda: Mock())
    monkeypatch.setattr(main, "_report_version_stats", lambda: None)
    monkeypatch.setattr(main, "_load_cn_stock_map", lambda: None)
    monkeypatch.setattr(main, "_executor", Mock())
    monkeypatch.setattr(main, "_xu_volume_pool_loop", idle)
    monkeypatch.setattr(main, "_xu_page_refresh_loop", idle)
    monkeypatch.setattr(main, "_limit_up_daily_loop", idle)
    monkeypatch.setattr(trade_calendar, "_load_cn_trade_dates", lambda: None)
    monkeypatch.setattr(limit_up_indicators, "warm_cache", lambda: None)
    try:
        with TestClient(FastAPI(lifespan=main.lifespan)):
            deadline = time.monotonic() + 30
            while not started and time.monotonic() < deadline:
                time.sleep(0.1)
            assert started and factor_service._is_factor_service(port)
        assert started[0].poll() is None
    finally:
        for process in started:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
