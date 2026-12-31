#!/usr/bin/env python3
"""DM40 Studio — PC Upper-Computer Backend & Shared AI Hardware Hub.

Runs on http://127.0.0.1:8400 (Starlette + Uvicorn):
- Holds the single serialized USBTMC connection to Alientek DM40 (opendm40).
- Streams real-time 480x320 LCD screen mirror (MJPEG + PNG snapshot) with
  mouse click/drag touch control and physical side-key buttons.
- Provides fast DMM telemetry, live oscilloscope Canvas waveform + FFT,
  signal generator, power meter, protocol decoder, and SCPI console APIs.
- Transparently serves background AI MCP (`dm40_mcp.py`) and CLI (`dm40_cli.py`)
  calls concurrently with <10ms priority preemption and real-time AI Activity Logs!
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import anyio
import uvicorn
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from dm40_driver import DEFAULT_CAPTURE_DIR, DM40Error, LCD_H, LCD_W, get_client
import numpy as np

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
CAPTURE_DIR = DEFAULT_CAPTURE_DIR
CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
WEB_DIR.mkdir(parents=True, exist_ok=True)

HOST = os.environ.get("DM40_STUDIO_HOST", "127.0.0.1")
PORT = int(os.environ.get("DM40_STUDIO_PORT", "8400"))


class ActivityHub:
    """Thread-safe activity log ring buffer for AI-MCP / CLI / UI calls."""

    def __init__(self, maxlen: int = 250) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self.ai_call_count = 0
        self.last_ai_ts = 0.0

    def record(self, caller: str, action: str, summary: str, ok: bool = True) -> dict[str, Any]:
        with self._lock:
            self._seq += 1
            ev = {
                "id": self._seq,
                "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                "ts": time.time(),
                "caller": caller,
                "action": action,
                "summary": summary,
                "ok": ok,
            }
            self._events.append(ev)
            if caller.upper().startswith("AI"):
                self.ai_call_count += 1
                self.last_ai_ts = ev["ts"]
            return ev

    def list_since(self, since_id: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            return [e for e in self._events if e["id"] > since_id]

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


class LCDMirrorWorker:
    """2-pass progressive interlaced 480x320 LCD grabber (~3.4 FPS) that yields <10ms to UI/AI."""

    def __init__(self) -> None:
        self.enabled = False  # Off by default so native 40FPS scope & 20Hz DMM get 100% USB bandwidth!
        self._lock = threading.Lock()
        self._rgb_buf = np.zeros((LCD_H, LCD_W, 3), dtype=np.uint8)
        self._has_first_frame = False
        self._pass_idx = 0
        self._frame_jpeg: bytes | None = None
        self._frame_seq = 0
        self._frame_ts = 0.0
        self._fps = 0.0
        self._last_error = ""
        self._viewers = 0
        self._last_demand_ts = 0.0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._frame_cond = threading.Condition()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="dm40-lcd-mirror", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def touch_demand(self) -> None:
        self._last_demand_ts = time.monotonic()
        self._wake.set()

    def set_enabled(self, flag: bool) -> None:
        self.enabled = bool(flag)
        if self.enabled:
            self._wake.set()

    def add_viewer(self) -> None:
        with self._lock:
            self._viewers += 1
        self.touch_demand()

    def remove_viewer(self) -> None:
        with self._lock:
            self._viewers = max(0, self._viewers - 1)

    def trigger_refresh(self) -> None:
        self.touch_demand()

    def info(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "viewers": self._viewers,
                "frame_seq": self._frame_seq,
                "fps": round(self._fps, 2),
                "last_error": self._last_error,
                "has_frame": self._frame_jpeg is not None,
            }

    def get_latest(self) -> tuple[bytes | None, int]:
        with self._lock:
            return self._frame_jpeg, self._frame_seq

    def wait_next_frame(self, last_seq: int, timeout: float = 2.0) -> tuple[bytes | None, int]:
        with self._frame_cond:
            if self._frame_seq == last_seq:
                self._frame_cond.wait(timeout=timeout)
            return self._frame_jpeg, self._frame_seq

    def _run(self) -> None:
        cli = get_client()
        while not self._stop.is_set():
            has_demand = self._viewers > 0 or (time.monotonic() - self._last_demand_ts < 4.0)
            if not self.enabled or not has_demand:
                self._wake.wait(timeout=0.25)
                self._wake.clear()
                continue

            t0 = time.perf_counter()
            try:
                fill_gaps = not self._has_first_frame
                cli.capture_lcd_strip_pass(
                    self._rgb_buf,
                    pass_idx=self._pass_idx,
                    fill_gaps=fill_gaps,
                    yield_between_strips=True,
                )
                self._has_first_frame = True
                self._pass_idx = (self._pass_idx + 1) % 2
                jpg = cli.encode_rgb_bytes(self._rgb_buf, fmt="JPEG", quality=88)
                dt = max(0.01, time.perf_counter() - t0)
                with self._lock:
                    self._frame_jpeg = jpg
                    self._frame_seq += 1
                    self._frame_ts = time.time()
                    inst_fps = 1.0 / dt
                    self._fps = inst_fps if self._fps == 0 else (0.65 * self._fps + 0.35 * inst_fps)
                    self._last_error = ""
                with self._frame_cond:
                    self._frame_cond.notify_all()
                self._wake.wait(timeout=0.015)
                self._wake.clear()
            except Exception as e:
                with self._lock:
                    self._last_error = str(e)
                    self._fps = 0.0
                time.sleep(0.8)


hub = ActivityHub()
lcd_worker = LCDMirrorWorker()


def _caller(request: Request) -> str:
    return request.headers.get("X-DM40-Caller", "UI")


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {}


def _err(exc: Exception, status: int = 500) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=status)


# --- Endpoints ---

async def api_health(request: Request) -> JSONResponse:
    cli = get_client()
    return JSONResponse({
        "ok": True,
        "service": "dm40-studio",
        "port": PORT,
        "connected": cli.is_connected(),
        "transport": cli.active_transport,
        "transport_pref": cli.transport_pref,
        "lcd": lcd_worker.info(),
        "ai_calls": hub.ai_call_count,
        "last_ai_ts": hub.last_ai_ts,
        "mcp_config": {
            "alientek-dm40": {
                "command": sys.executable,
                "args": [str(BASE_DIR / "dm40_mcp.py")],
            }
        },
    })


async def api_connection(request: Request) -> JSONResponse:
    caller = _caller(request)
    if request.method == "GET":
        info = await anyio.to_thread.run_sync(get_client().connection_info)
        return JSONResponse(info)
    body = await _json_body(request)
    mode = str(body.get("mode", "auto"))
    bt_port = body.get("bt_port")
    try:
        # Pause LCD mirror if switching to Bluetooth
        if mode.lower() == "bt":
            lcd_worker.set_enabled(False)
        info = await anyio.to_thread.run_sync(lambda: get_client().set_transport(mode, bt_port=bt_port))
        hub.record(caller, "connection", f"切换连接方式 -> {info['preference']} (当前: {info['active_transport']} {info['resource']})")
        return JSONResponse(info)
    except Exception as e:
        hub.record(caller, "connection", str(e), ok=False)
        return _err(e, 503)


async def api_status(request: Request) -> JSONResponse:
    caller = _caller(request)
    try:
        data = await anyio.to_thread.run_sync(get_client().status)
        if caller != "UI":
            hub.record(caller, "dm40_status", f"{data.get('function')} = {data.get('formatted')}")
        data["lcd"] = lcd_worker.info()
        data["ai_calls"] = hub.ai_call_count
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dm40_status", str(e), ok=False)
        return _err(e, 503)


async def api_dmm_poll(request: Request) -> JSONResponse:
    try:
        data = await anyio.to_thread.run_sync(get_client().fast_dmm_poll)
        data["lcd"] = lcd_worker.info()
        data["ai_calls"] = hub.ai_call_count
        data["last_ai_ts"] = hub.last_ai_ts
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 503)


async def api_dmm_read(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    samples = int(body.get("samples", 1))
    interval_s = float(body.get("interval_s", 0.0))
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().read_current(samples=samples, interval_s=interval_s))
        latest = data.get("latest", {}).get("formatted", "")
        hub.record(caller, "dm40_read", f"{data.get('function')} x{samples} -> {latest}")
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dm40_read", str(e), ok=False)
        return _err(e, 500)


async def api_dmm_mode(request: Request) -> JSONResponse:
    """Instant non-blocking mode switch (~25ms) for UI buttons (no READ? settle stall)."""
    caller = _caller(request)
    body = await _json_body(request)
    mode = str(body.get("mode", "VDC"))
    range_val = body.get("range_val")
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().set_mode_fast(mode=mode, range_val=range_val))
        hub.record(caller, "dmm.mode", f"切档 -> {mode}")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dmm.mode", str(e), ok=False)
        return _err(e, 500)


async def api_dmm_measure(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    mode = str(body.get("mode", "VDC"))
    range_val = body.get("range_val")
    samples = int(body.get("samples", 1))
    interval_s = float(body.get("interval_s", 0.0))
    try:
        data = await anyio.to_thread.run_sync(
            lambda: get_client().measure(mode=mode, range_val=range_val, samples=samples, interval_s=interval_s)
        )
        latest = data.get("latest", {}).get("formatted", "") if "latest" in data else "POW"
        hub.record(caller, f"dm40_measure({mode})", f"结果: {latest}")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, f"dm40_measure({mode})", str(e), ok=False)
        return _err(e, 500)


async def api_dmm_rate(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    rate = str(body.get("rate", "MED")).upper()
    if rate not in ("SLOW", "MED", "MEDIUM", "FAST"):
        return JSONResponse({"error": "rate must be SLOW/MED/FAST"}, status_code=400)
    try:
        def _do():
            c = get_client()
            c.write(f"SENS:RATE {rate}")
            return {"rate": c.query("SENS:RATE?"), "errors": c.drain_errors()}
        data = await anyio.to_thread.run_sync(_do)
        hub.record(caller, "rate", f"万用表速率 -> {data['rate']}")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_dmm_range(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    rv = str(body.get("range", "AUTO"))
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().set_range(rv))
        hub.record(caller, "dmm.range", f"{data['function']} 量程 -> {rv}")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_dmm_control(request: Request) -> JSONResponse:
    caller = _caller(request)
    if request.method == "GET":
        try:
            data = await anyio.to_thread.run_sync(get_client().dmm_hw_state)
            return JSONResponse(data)
        except Exception as e:
            return _err(e, 503)
    body = await _json_body(request)
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().dmm_control(body))
        hub.record(caller, "dmm.control", ", ".join(f"{k}={v}" for k, v in body.items()))
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_page_switch(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    page = str(body.get("page", "dmm"))
    skip = bool(body.get("skip_if_already", True))
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().switch_page(page, skip_if_already=skip))
        if not data.get("skipped"):
            hub.record(caller, "page.switch", f"真机页面 -> {page} ({data.get('view', '')})")
            lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_power_read(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    coupling = body.get("coupling")
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().power_read_all(coupling=coupling))
        pw = data.get("power", {})
        hub.record(caller, "dm40_power_read", f"P={pw.get('P_W_fmt', '—')} V={pw.get('Vrms_V_fmt', '—')} I={pw.get('Irms_A_fmt', '—')}")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dm40_power_read", str(e), ok=False)
        return _err(e, 500)


async def api_scope_live(request: Request) -> JSONResponse:
    fft = request.query_params.get("fft", "1") != "0"
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().scope_live_frame(include_fft=fft))
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 503)


async def api_scope_configure(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    allowed = {
        "timebase_s_div", "v_div", "coupling", "offset_v",
        "trigger_level_v", "trigger_slope", "trigger_sweep",
        "trigger_source", "run_state",
    }
    kwargs = {k: v for k, v in body.items() if k in allowed and v is not None}
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().scope_configure(**kwargs))
        hub.record(
            caller,
            "dm40_scope_configure",
            f"{data['timebase_s_div']}s/div, {data['v_div']}V/div, {data['coupling']}, {data['trigger_status']}",
        )
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dm40_scope_configure", str(e), ok=False)
        return _err(e, 500)


async def api_scope_capture(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    kwargs = {
        "source_mode": body.get("source_mode", "record"),
        "max_points": int(body.get("max_points", 4000)),
        "resume_run": bool(body.get("resume_run", True)),
        "save_plot": bool(body.get("save_plot", True)),
        "save_csv": bool(body.get("save_csv", True)),
        "compute_fft": bool(body.get("compute_fft", True)),
    }
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().scope_capture(**kwargs))
        if data.get("plot_png"):
            data["plot_url"] = "/captures/" + Path(data["plot_png"]).name
        if data.get("waveform_csv"):
            data["csv_url"] = "/captures/" + Path(data["waveform_csv"]).name
        comp = data.get("computed", {})
        hub.record(
            caller,
            "dm40_scope_capture",
            f"{data['points']}pts | Vpp={comp.get('vpp_fmt')} Vrms={comp.get('vrms_fmt')} | {data.get('plot_url', '')}",
        )
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dm40_scope_capture", str(e), ok=False)
        return _err(e, 500)


async def api_generator_status(request: Request) -> JSONResponse:
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().generator_set())
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 503)


async def api_generator_set(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    kwargs = {
        k: body.get(k)
        for k in ("waveform", "freq_hz", "vpp", "offset_v", "duty_pct", "output_on")
        if body.get(k) is not None
    }
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().generator_set(**kwargs))
        state = "ON" if data.get("output_on") else "OFF"
        hub.record(
            caller,
            "dm40_generator_set",
            f"{data['waveform']} {data['freq_hz']:.0f}Hz {data['vpp']:.2f}Vpp [{state}]",
        )
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dm40_generator_set", str(e), ok=False)
        return _err(e, 500)


async def api_decode(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    kwargs = {
        k: body.get(k)
        for k in ("protocol", "baud", "fmt", "polarity", "threshold")
        if body.get(k) is not None
    }
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().decode_frames(**kwargs))
        hub.record(caller, "dm40_decode", f"{data['protocol']} ({len(data['frames'])} frames)")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "dm40_decode", str(e), ok=False)
        return _err(e, 500)


async def api_touch_tap(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    x = int(round(float(body.get("x", 0))))
    y = int(round(float(body.get("y", 0))))
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().tap(x, y))
        hub.record(caller, "touch.tap", f"点击屏幕 ({x}, {y})")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_touch_swipe(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    direction = str(body.get("direction", "L"))
    fingers = int(body.get("fingers", 1))
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().swipe(direction, fingers))
        hub.record(caller, "touch.swipe", f"滑动 {direction} ({fingers}指)")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_touch_drag(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    x0 = int(round(float(body.get("x0", 0))))
    y0 = int(round(float(body.get("y0", 0))))
    x1 = int(round(float(body.get("x1", 0))))
    y1 = int(round(float(body.get("y1", 0))))
    ms = int(body.get("ms", 180))
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().drag(x0, y0, x1, y1, ms))
        hub.record(caller, "touch.drag", f"拖拽 ({x0},{y0})→({x1},{y1})")
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_touch_key(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    key = body.get("key", "MENU")
    hold_ms = body.get("hold_ms")
    try:
        data = await anyio.to_thread.run_sync(lambda: get_client().press_key(key, hold_ms=hold_ms))
        hub.record(caller, "touch.key", f"实体侧键 {key}" + (f" (长按 {hold_ms}ms)" if hold_ms else ""))
        lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        return _err(e, 500)


async def api_scpi(request: Request) -> JSONResponse:
    caller = _caller(request)
    body = await _json_body(request)
    command = str(body.get("command", "")).strip()
    if not command:
        return JSONResponse({"error": "empty command"}, status_code=400)
    is_query = bool(body.get("is_query", command.endswith("?")))
    try:
        def _do():
            c = get_client()
            if is_query:
                reply = c.query(command)
                return {"command": command, "reply": reply, "errors": c.drain_errors()}
            c.write(command)
            return {"command": command, "ok": True, "errors": c.drain_errors()}

        data = await anyio.to_thread.run_sync(_do)
        summary = f"{command} => {data.get('reply', 'OK')}"
        hub.record(caller, "scpi", summary[:140])
        if not is_query:
            lcd_worker.trigger_refresh()
        return JSONResponse(data)
    except Exception as e:
        hub.record(caller, "scpi", f"{command} !! {e}", ok=False)
        return _err(e, 500)


async def api_lcd_control(request: Request) -> JSONResponse:
    if request.method == "POST":
        body = await _json_body(request)
        if "enabled" in body:
            lcd_worker.set_enabled(bool(body["enabled"]))
        if body.get("refresh"):
            lcd_worker.trigger_refresh()
    return JSONResponse(lcd_worker.info())


async def api_lcd_frame(request: Request) -> Response:
    lcd_worker.touch_demand()
    jpg, _ = lcd_worker.get_latest()
    if jpg is None:
        try:
            jpg = await anyio.to_thread.run_sync(lambda: get_client().capture_lcd_image_bytes(fmt="JPEG", quality=92))
        except Exception as e:
            return _err(e, 503)
    return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def api_lcd_snapshot(request: Request) -> JSONResponse:
    caller = _caller(request)
    try:
        png = await anyio.to_thread.run_sync(lambda: get_client().capture_lcd_image_bytes(fmt="PNG"))
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = CAPTURE_DIR / f"dm40_lcd_{stamp}.png"
        out.write_bytes(png)
        hub.record(caller, "lcd.snapshot", f"保存真机截屏 {out.name}")
        return JSONResponse({"ok": True, "path": str(out), "url": f"/captures/{out.name}"})
    except Exception as e:
        return _err(e, 500)


async def api_lcd_stream(request: Request) -> StreamingResponse:
    async def gen():
        lcd_worker.add_viewer()
        last_seq = -1
        try:
            while True:
                if await request.is_disconnected():
                    break
                jpg, seq = await anyio.to_thread.run_sync(lambda: lcd_worker.wait_next_frame(last_seq, timeout=2.0))
                if jpg is not None and seq != last_seq:
                    last_seq = seq
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii")
                        + jpg
                        + b"\r\n"
                    )
                else:
                    await asyncio.sleep(0.15)
        finally:
            lcd_worker.remove_viewer()

    return StreamingResponse(
        gen(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate", "X-Accel-Buffering": "no"},
    )


async def api_logs(request: Request) -> JSONResponse:
    since = int(request.query_params.get("since", "0"))
    return JSONResponse({
        "events": hub.list_since(since),
        "ai_calls": hub.ai_call_count,
        "last_ai_ts": hub.last_ai_ts,
    })


async def api_logs_clear(request: Request) -> JSONResponse:
    hub.clear()
    return JSONResponse({"ok": True})


async def index_page(request: Request) -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    hub.record("SYSTEM", "studio.start", f"DM40 Studio 启动于 http://{HOST}:{PORT}（AI MCP 共享代理就绪）")
    lcd_worker.start()
    try:
        yield
    finally:
        lcd_worker.stop()
        get_client().close()


routes = [
    Route("/", index_page),
    Route("/api/health", api_health),
    Route("/api/connection", api_connection, methods=["GET", "POST"]),
    Route("/api/status", api_status),
    Route("/api/dmm/poll", api_dmm_poll),
    Route("/api/dmm/read", api_dmm_read, methods=["POST"]),
    Route("/api/dmm/mode", api_dmm_mode, methods=["POST"]),
    Route("/api/dmm/measure", api_dmm_measure, methods=["POST"]),
    Route("/api/dmm/rate", api_dmm_rate, methods=["POST"]),
    Route("/api/dmm/range", api_dmm_range, methods=["POST"]),
    Route("/api/dmm/control", api_dmm_control, methods=["GET", "POST"]),
    Route("/api/page/switch", api_page_switch, methods=["POST"]),
    Route("/api/power/read", api_power_read, methods=["POST"]),
    Route("/api/scope/live", api_scope_live),
    Route("/api/scope/configure", api_scope_configure, methods=["POST"]),
    Route("/api/scope/capture", api_scope_capture, methods=["POST"]),
    Route("/api/generator/status", api_generator_status),
    Route("/api/generator/set", api_generator_set, methods=["POST"]),
    Route("/api/decode", api_decode, methods=["POST"]),
    Route("/api/touch/tap", api_touch_tap, methods=["POST"]),
    Route("/api/touch/swipe", api_touch_swipe, methods=["POST"]),
    Route("/api/touch/drag", api_touch_drag, methods=["POST"]),
    Route("/api/touch/key", api_touch_key, methods=["POST"]),
    Route("/api/scpi", api_scpi, methods=["POST"]),
    Route("/api/lcd/control", api_lcd_control, methods=["GET", "POST"]),
    Route("/api/lcd/frame.jpg", api_lcd_frame),
    Route("/api/lcd/snapshot.png", api_lcd_snapshot, methods=["POST"]),
    Route("/api/lcd/stream", api_lcd_stream),
    Route("/api/logs", api_logs),
    Route("/api/logs/clear", api_logs_clear, methods=["POST"]),
    Mount("/captures", app=StaticFiles(directory=str(CAPTURE_DIR)), name="captures"),
    Mount("/static", app=StaticFiles(directory=str(WEB_DIR)), name="static"),
]

app = Starlette(routes=routes, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


if __name__ == "__main__":
    print(f"[DM40 Studio] Starting on http://{HOST}:{PORT}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
