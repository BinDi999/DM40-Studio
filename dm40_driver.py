#!/usr/bin/env python3
"""Alientek DM40 (opendm40) Dual-Transport (USB USBTMC + Bluetooth SPP) SCPI Driver.

Features:
- Dual-Transport with seamless switching & auto-fallback:
  * USBTMC (USB cable): 50-70 FPS oscilloscope, 65 Hz DMM, live LCD mirror, touch/page sync.
  * Bluetooth SPP (wireless, C-1-ATK-DM40-CALI, 115200 baud): ~22 Hz DMM, ~10 FPS oscilloscope,
    signal generator, power meter, protocol decoder, and full AI MCP wireless support —
    with natural electrical isolation!
- Thread-safe, priority-aware locking (interactive / AI commands cut in <10ms between LCD strips).
- Automatic Bluetooth-safe SCPI subset (never sends USB-only `DBG:*` over Bluetooth; caps
  Bluetooth waveform blocks under the 6144-byte firmware limit).
- Transparent Studio Hub proxy (`get_smart_client()`): MCP & CLI automatically share the
  running DM40 Studio backend (zero port conflict over USB or Bluetooth!).
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request
import warnings
from datetime import datetime
from pathlib import Path
from typing import Any

if os.name == "nt":
    import winreg
else:
    winreg = None

import numpy as np
import pyvisa
from PIL import Image

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

warnings.filterwarnings("ignore", message=".*zeroconf.*")

DM40_VID_DEC = "4617"   # 0x1209
DM40_PID_DEC = "53312"  # 0xD040
SCPI_OVERLOAD = 9.89e37
SCPI_NAN = 9.905e37

LCD_W = 480
LCD_H = 320
LCD_STRIP_ROWS = 4

DEFAULT_CAPTURE_DIR = Path(__file__).resolve().parent / "captures"
STUDIO_URL = os.environ.get("DM40_STUDIO_URL", "http://127.0.0.1:8400").rstrip("/")

MODE_MAP: dict[str, tuple[str, str]] = {
    "VDC": ("VOLT:DC", "V"),
    "DCV": ("VOLT:DC", "V"),
    "VAC": ("VOLT:AC", "V"),
    "ACV": ("VOLT:AC", "V"),
    "VACDC": ("VOLT:ACDC", "V"),
    "VAUTO": ("VOLT:AUTO", "V"),
    "IDC": ("CURR:DC", "A"),
    "DCI": ("CURR:DC", "A"),
    "IAC": ("CURR:AC", "A"),
    "ACI": ("CURR:AC", "A"),
    "IACDC": ("CURR:ACDC", "A"),
    "IAUTO": ("CURR:AUTO", "A"),
    "RES": ("RES", "Ω"),
    "OHM": ("RES", "Ω"),
    "CONT": ("CONT", "Ω"),
    "DIOD": ("DIOD", "V"),
    "DIODE": ("DIOD", "V"),
    "CAP": ("CAP", "F"),
    "FREQ": ("FREQ", "Hz"),
    "TEMP": ("TEMP", "°C"),
    "POW": ("POW", "W"),
    "POWER": ("POW", "W"),
}

FUNC_TO_UNIT: dict[str, str] = {
    "VOLT": "V",
    "VOLT:AC": "V",
    "VOLT:ACDC": "V",
    "VOLT:AUTO": "V",
    "CURR": "A",
    "CURR:AC": "A",
    "CURR:ACDC": "A",
    "CURR:AUTO": "A",
    "RES": "Ω",
    "CONT": "Ω",
    "DIOD": "V",
    "CAP": "F",
    "FREQ": "Hz",
    "TEMP": "°C",
    "POW": "W",
}

KEY_MAP: dict[str, int] = {
    "MENU": 0,
    "RUN": 1,
    "AUTO": 2,
    "MF": 3,
}


def format_si(value: float | None, unit: str) -> str:
    if value is None:
        return "N/A"
    if value >= SCPI_NAN:
        return "NaN (无有效读数)"
    if value >= SCPI_OVERLOAD:
        return "OL (超量程)"
    if unit == "°C":
        return f"{value:.2f} °C"
    if value == 0:
        return f"0.0000 {unit}"

    av = abs(value)
    prefixes = [
        (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""),
        (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"),
    ]
    for scale, prefix in prefixes:
        if av >= scale:
            return f"{value / scale:.5g} {prefix}{unit}"
    return f"{value:.4e} {unit}"


def parse_scpi_float(raw: str) -> tuple[float | None, str]:
    text = raw.strip()
    if not text:
        return None, "invalid"
    try:
        val = float(text)
    except ValueError:
        return None, "invalid"
    if val >= SCPI_NAN:
        return None, "nan"
    if val >= SCPI_OVERLOAD:
        return None, "overload"
    return val, "ok"


def _parse_ieee_block(raw: bytes) -> bytes:
    if not raw.startswith(b"#"):
        return raw
    nd = int(raw[1:2])
    n = int(raw[2 : 2 + nd])
    return raw[2 + nd : 2 + nd + n]


_BT_PORTS_CACHE: tuple[float, list[dict[str, Any]]] = (0.0, [])


def discover_bluetooth_ports(force_refresh: bool = False) -> list[dict[str, Any]]:
    """Fast (<3ms) Windows Bluetooth SPP COM port discovery via winreg (no powershell spawn)."""
    global _BT_PORTS_CACHE
    now = time.monotonic()
    if not force_refresh and (now - _BT_PORTS_CACHE[0] < 30.0) and _BT_PORTS_CACHE[1]:
        return _BT_PORTS_CACHE[1]

    results: list[dict[str, Any]] = []
    dm40_macs: set[str] = set()

    # Pure-Python winreg scan of HKLM\SYSTEM\CurrentControlSet\Enum\BTHENUM (<2ms!)
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\BTHENUM") as root:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(root, i)
                        i += 1
                    except OSError:
                        break
                    if not sub.upper().startswith("DEV_"):
                        continue
                    mac = sub[4:16].upper()
                    try:
                        with winreg.OpenKey(root, sub) as devk:
                            j = 0
                            while True:
                                try:
                                    inst = winreg.EnumKey(devk, j)
                                    j += 1
                                except OSError:
                                    break
                                with winreg.OpenKey(devk, inst) as ik:
                                    try:
                                        fname, _ = winreg.QueryValueEx(ik, "FriendlyName")
                                        if "DM40" in str(fname).upper():
                                            dm40_macs.add(mac)
                                    except OSError:
                                        pass
                    except OSError:
                        pass
        except OSError:
            pass

    if list_ports is not None:
        for p in list_ports.comports():
            hwid = (p.hwid or "").upper()
            desc = p.description or ""
            is_bt = ("BTHENUM" in hwid) or ("BLUETOOTH" in desc.upper())
            if not is_bt or "000000000000" in hwid:
                continue
            matched_dm40 = any(mac in hwid for mac in dm40_macs)
            mac_m = re.search(r"&([0-9A-F]{12})_", hwid)
            mac = mac_m.group(1) if mac_m else ""
            results.append({
                "port": p.device,
                "description": desc,
                "mac": mac,
                "is_dm40": matched_dm40,
                "label": f"{p.device} (DM40 蓝牙无线)" if matched_dm40 else f"{p.device} ({desc})",
            })

    results.sort(key=lambda x: (not x["is_dm40"], x["port"]))
    _BT_PORTS_CACHE = (now, results)
    return results


class DM40Error(RuntimeError):
    """Error raised when communicating with DM40."""


class DM40Client:
    """Thread-safe, priority-aware Dual-Transport (USB USBTMC + Bluetooth SPP) DM40 Client."""

    def __init__(self, timeout_ms: int = 10000, transport_pref: str = "auto", bt_port: str | None = None) -> None:
        self.timeout_ms = timeout_ms
        self.transport_pref = transport_pref.lower()  # "auto" | "usb" | "bt"
        self.bt_port_pref = bt_port                   # e.g. "COM15" or None (auto-discover)
        self._lock = threading.RLock()
        self._priority_waiters = 0
        self._priority_cond = threading.Condition()

        self._rm: pyvisa.ResourceManager | None = None
        self._usb_inst: Any = None
        self._bt_ser: Any = None
        self._active_transport: str | None = None     # "usb" | "bt" | None
        self._resource_name: str | None = None

        # Low-latency caches for slow-changing DMM/Scope metadata (huge speedup on Bluetooth!)
        self._dmm_meta_ts = 0.0
        self._dmm_meta: dict[str, Any] = {
            "rate": "MED", "mcu_temp_c": None, "config": "",
            "hw_stats": {"min": None, "max": None, "avg": None, "min_fmt": "—", "max_fmt": "—", "avg_fmt": "—"},
        }
        self._scope_live_ready = False
        self._scope_meta_ts = 0.0
        self._scope_pre: tuple[float, ...] | None = None
        self._scope_meta: dict[str, Any] = {}

    @property
    def active_transport(self) -> str | None:
        return self._active_transport

    def _find_usb_resource(self) -> str | None:
        try:
            if self._rm is None:
                self._rm = pyvisa.ResourceManager("@py")
            for r in self._rm.list_resources():
                ru = r.upper()
                if (f"::{DM40_VID_DEC}::{DM40_PID_DEC}::" in r) or ("::0X1209::0XD040::" in ru):
                    return r
        except Exception:
            pass
        return None

    def _connect_usb(self) -> bool:
        res = self._find_usb_resource()
        if not res:
            return False
        inst = self._rm.open_resource(
            res,
            read_termination="\n",
            write_termination="\n",
            timeout=self.timeout_ms,
            encoding="utf-8",
        )
        self._usb_inst = inst
        self._active_transport = "usb"
        self._resource_name = res
        return True

    def _connect_bt(self) -> bool:
        if serial is None:
            raise DM40Error("未安装 pyserial，无法使用蓝牙串口连接。")
        bt_list = discover_bluetooth_ports()
        dm40_ports = [p["port"] for p in bt_list if p.get("is_dm40")]
        candidates: list[str] = []
        if self.bt_port_pref:
            candidates.append(self.bt_port_pref)
        # Prefer known DM40 ports; only fall back to unknown Bluetooth ports if no DM40 port was matched
        target_pool = dm40_ports if dm40_ports else [p["port"] for p in bt_list]
        for port in target_pool:
            if port not in candidates:
                candidates.append(port)

        last_err = ""
        for port in candidates:
            for retry in range(2):
                try:
                    ser = serial.Serial(
                        port,
                        baudrate=115200,
                        timeout=max(2.5, self.timeout_ms / 1000.0),
                        write_timeout=4.0,
                    )
                    ser.reset_input_buffer()
                    ser.write(b"*IDN?\n")
                    idn = ser.readline().decode("utf-8", errors="replace").strip()
                    if "DM40" in idn.upper() or "ALIENTEK" in idn.upper() or "OPENDM40" in idn.upper():
                        self._bt_ser = ser
                        self._active_transport = "bt"
                        self._resource_name = f"BT::{port}"
                        self.bt_port_pref = port
                        return True
                    ser.close()
                    break
                except Exception as e:
                    last_err = f"{port}: {e}"
                    if retry == 0:
                        time.sleep(0.8)  # Allow Windows RFCOMM channel to finish closing before retry
                    continue
        if self.transport_pref == "bt":
            raise DM40Error(
                f"蓝牙连接失败（{last_err or '未找到已配对的 DM40 蓝牙串口'}）。请确认：\n"
                "1) DM40A 已开机且「设置 → 其他 → 蓝牙」已打开；\n"
                "2) Windows 蓝牙已配对 C-1-ATK-DM40-CALI。"
            )
        return False

    def connect(self) -> None:
        with self._lock:
            if self._active_transport is not None:
                return
            pref = self.transport_pref
            if pref == "usb":
                if not self._connect_usb():
                    raise DM40Error("未检测到 DM40 USBTMC 设备，请插好数据线或切换到「自动/蓝牙」模式。")
            elif pref == "bt":
                self._connect_bt()
            else:  # auto: USB first, seamless fallback to Bluetooth!
                if self._connect_usb():
                    return
                if self._connect_bt():
                    return
                raise DM40Error(
                    "未检测到 DM40（USB 有线与蓝牙无线均未连上）。请确认：\n"
                    "1) 有线：插好 USB-C 数据线且已装 WinUSB；\n"
                    "2) 无线：DM40A 已开机并打开蓝牙（已配对 C-1-ATK-DM40-CALI）。"
                )

    def close(self) -> None:
        with self._lock:
            if self._usb_inst is not None:
                try:
                    self._usb_inst.close()
                except Exception:
                    pass
                self._usb_inst = None
            if self._bt_ser is not None:
                try:
                    self._bt_ser.close()
                except Exception:
                    pass
                self._bt_ser = None
            self._active_transport = None
            self._resource_name = None
            self._scope_live_ready = False
            self._dmm_meta_ts = 0.0
            self._scope_meta_ts = 0.0

    def set_transport(self, mode: str, bt_port: str | None = None) -> dict[str, Any]:
        """Switch connection mode live ('auto' | 'usb' | 'bt') and reconnect cleanly."""
        m = mode.strip().lower()
        if m not in ("auto", "usb", "bt"):
            raise DM40Error("连接模式必须为 auto / usb / bt")
        self._acquire_priority()
        try:
            with self._lock:
                # No-op if already connected on the exact requested transport
                if m == "bt" and self._active_transport == "bt" and (not bt_port or bt_port == self.bt_port_pref):
                    self.transport_pref = "bt"
                    return self.connection_info()
                if m == "usb" and self._active_transport == "usb":
                    self.transport_pref = "usb"
                    return self.connection_info()

                was_bt = self._active_transport == "bt"
                self.close()
                if was_bt and m == "bt":
                    time.sleep(0.7)
                self.transport_pref = m
                if bt_port is not None:
                    self.bt_port_pref = bt_port or None
                self.connect()
                return self.connection_info()
        finally:
            self._release_priority()

    def is_connected(self) -> bool:
        return self._active_transport is not None

    def connection_info(self) -> dict[str, Any]:
        usb_res = self._resource_name if self._active_transport == "usb" else self._find_usb_resource()
        bt_ports = discover_bluetooth_ports()
        return {
            "preference": self.transport_pref,
            "active_transport": self._active_transport,
            "resource": self._resource_name,
            "connected": self._active_transport is not None,
            "usb_available": usb_res is not None,
            "usb_resource": usb_res,
            "bt_port_pref": self.bt_port_pref,
            "bt_ports": bt_ports,
        }

    def _acquire_priority(self) -> None:
        with self._priority_cond:
            self._priority_waiters += 1

    def _release_priority(self) -> None:
        with self._priority_cond:
            self._priority_waiters = max(0, self._priority_waiters - 1)
            if self._priority_waiters == 0:
                self._priority_cond.notify_all()

    def _yield_if_priority(self) -> None:
        with self._priority_cond:
            while self._priority_waiters > 0:
                self._priority_cond.wait(timeout=0.05)

    def _bt_read_ieee_block(self, ser: Any) -> bytes:
        b0 = ser.read(1)
        if not b0:
            raise TimeoutError("蓝牙读取二进制块超时")
        if b0 != b"#":
            return (b0 + ser.readline()).strip()
        nd_b = ser.read(1)
        if not nd_b:
            raise TimeoutError("蓝牙块头长度读取超时")
        nd = int(nd_b.decode("ascii"))
        n_bytes = int(ser.read(nd).decode("ascii"))
        buf = bytearray()
        while len(buf) < n_bytes:
            chunk = ser.read(n_bytes - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        # Consume trailing '\n'
        ser.read(1)
        return bytes(buf)

    def _exec(self, op: str, cmd: str, timeout_ms: int | None = None, datatype: str = "H", high_priority: bool = True) -> Any:
        if high_priority:
            self._acquire_priority()
        else:
            self._yield_if_priority()
        try:
            with self._lock:
                for attempt in range(2):
                    try:
                        if self._active_transport is None:
                            self.connect()
                        if self._active_transport == "usb":
                            inst = self._usb_inst
                            old_t = inst.timeout
                            if timeout_ms is not None:
                                inst.timeout = timeout_ms
                            try:
                                if op == "write":
                                    inst.write(cmd)
                                    return None
                                if op == "query":
                                    return inst.query(cmd).strip()
                                if op == "raw_block":
                                    inst.write(cmd)
                                    return _parse_ieee_block(inst.read_raw())
                                if op == "binary":
                                    return inst.query_binary_values(
                                        cmd, datatype=datatype, is_big_endian=False, container=list
                                    )
                            finally:
                                inst.timeout = old_t
                        elif self._active_transport == "bt":
                            ser = self._bt_ser
                            old_t = ser.timeout
                            if timeout_ms is not None:
                                ser.timeout = max(1.0, timeout_ms / 1000.0)
                            try:
                                # Only drain stray RX bytes if present; skip slow Win32 PurgeComm/FlushFileBuffers!
                                if ser.in_waiting:
                                    ser.read(ser.in_waiting)
                                ser.write((cmd + "\n").encode("utf-8"))
                                if op == "write":
                                    return None
                                if op == "query":
                                    line = ser.readline()
                                    if not line:
                                        raise TimeoutError(f"蓝牙查询超时: {cmd}")
                                    return line.decode("utf-8", errors="replace").strip()
                                if op == "raw_block":
                                    return self._bt_read_ieee_block(ser)
                                if op == "binary":
                                    payload = self._bt_read_ieee_block(ser)
                                    if not payload:
                                        return []
                                    if datatype == "B":
                                        return list(payload)
                                    if datatype == "H":
                                        cnt = len(payload) // 2
                                        return list(struct.unpack(f"<{cnt}H", payload[: cnt * 2]))
                                    raise ValueError(f"Unsupported binary datatype: {datatype}")
                            finally:
                                ser.timeout = old_t
                    except DM40Error:
                        raise
                    except Exception as err:
                        self.close()
                        if attempt == 1:
                            raise DM40Error(f"DM40 通信失败 ({self.transport_pref}): {err}") from err
        finally:
            if high_priority:
                self._release_priority()

    def write(self, cmd: str, high_priority: bool = True) -> None:
        self._exec("write", cmd, high_priority=high_priority)

    def query(self, cmd: str, timeout_ms: int | None = None, high_priority: bool = True) -> str:
        return str(self._exec("query", cmd, timeout_ms=timeout_ms, high_priority=high_priority))

    def query_raw_block(self, cmd: str, timeout_ms: int = 15000, high_priority: bool = True) -> bytes:
        return bytes(self._exec("raw_block", cmd, timeout_ms=timeout_ms, high_priority=high_priority))

    def query_binary(self, cmd: str, datatype: str = "H", timeout_ms: int = 20000, high_priority: bool = True) -> list[int]:
        return list(self._exec("binary", cmd, timeout_ms=timeout_ms, datatype=datatype, high_priority=high_priority))

    def _require_usb(self, feature: str) -> None:
        if self._active_transport is None:
            self.connect()
        if self._active_transport != "usb":
            raise DM40Error(f"当前为蓝牙无线连接，「{feature}」仅支持 USB 有线；万用表/示波器/信号源/功率计/AI 均可在蓝牙下正常使用。")

    def drain_errors(self) -> list[str]:
        errs: list[str] = []
        for _ in range(8):
            e = self.query("SYST:ERR?")
            if e.startswith("0,") or not e:
                break
            errs.append(e)
        return errs

    # --- USB-only LCD Framebuffer & Touch / Key / Page Control ---

    def capture_lcd_strip_pass(
        self,
        buf: np.ndarray,
        pass_idx: int = 0,
        fill_gaps: bool = False,
        yield_between_strips: bool = True,
    ) -> np.ndarray:
        self._require_usb("真机 LCD 投屏")
        rows = LCD_STRIP_ROWS
        start_y = 0 if (pass_idx % 2 == 0) else rows
        step = rows * 2
        for y in range(start_y, LCD_H, step):
            r = min(rows, LCD_H - y)
            nwords = int(LCD_W * r * 1.5 + 0.5)
            raw = self.query_raw_block(
                f"DBG:LCD? 0,{y},{LCD_W},{r},{1 + nwords}",
                timeout_ms=10000,
                high_priority=not yield_between_strips,
            )
            words = np.frombuffer(raw, dtype="<u2")[1:]
            b = words.byteswap().tobytes()
            expected = LCD_W * r * 3
            if len(b) >= expected:
                strip = np.frombuffer(b[:expected], dtype=np.uint8).reshape(r, LCD_W, 3) & 0xFC
                buf[y : y + r] = strip
                if fill_gaps and y + r < LCD_H:
                    nr = min(r, LCD_H - (y + r))
                    buf[y + r : y + r + nr] = strip[:nr]
        return buf

    def capture_lcd_rgb(self, yield_between_strips: bool = True) -> np.ndarray:
        buf = np.zeros((LCD_H, LCD_W, 3), dtype=np.uint8)
        self.capture_lcd_strip_pass(buf, pass_idx=0, fill_gaps=False, yield_between_strips=yield_between_strips)
        self.capture_lcd_strip_pass(buf, pass_idx=1, fill_gaps=False, yield_between_strips=yield_between_strips)
        return buf

    @staticmethod
    def encode_rgb_bytes(arr: np.ndarray, fmt: str = "JPEG", quality: int = 88) -> bytes:
        img = Image.fromarray(arr, "RGB")
        bio = io.BytesIO()
        if fmt.upper() == "PNG":
            img.save(bio, format="PNG")
        else:
            img.save(bio, format="JPEG", quality=quality, subsampling=0)
        return bio.getvalue()

    def capture_lcd_image_bytes(self, fmt: str = "JPEG", quality: int = 90, yield_between_strips: bool = True) -> bytes:
        arr = self.capture_lcd_rgb(yield_between_strips=yield_between_strips)
        return self.encode_rgb_bytes(arr, fmt=fmt, quality=quality)

    def tap(self, x: int, y: int) -> dict[str, Any]:
        self._require_usb("远程触控")
        cx = max(0, min(LCD_W - 1, int(round(x))))
        cy = max(0, min(LCD_H - 1, int(round(y))))
        self.write(f"DBG:TAP {cx},{cy}")
        return {"ok": True, "action": "tap", "x": cx, "y": cy}

    def swipe(self, direction: str, fingers: int = 1) -> dict[str, Any]:
        self._require_usb("远程滑动")
        d = direction.strip().upper()
        if d in ("L", "LEFT"):
            self.write("DBG:SWIPE L")
        elif d in ("R", "RIGHT"):
            self.write("DBG:SWIPE R")
        elif d in ("D", "DOWN"):
            self.write(f"DBG:SWIPE D,{max(1, min(3, int(fingers)))}")
        else:
            raise DM40Error(f"不支持的滑动方向: {direction}")
        return {"ok": True, "action": "swipe", "direction": d, "fingers": fingers}

    def drag(self, x0: int, y0: int, x1: int, y1: int, duration_ms: int = 180) -> dict[str, Any]:
        self._require_usb("远程拖拽")
        x0 = max(0, min(LCD_W - 1, int(round(x0))))
        y0 = max(0, min(LCD_H - 1, int(round(y0))))
        x1 = max(0, min(LCD_W - 1, int(round(x1))))
        y1 = max(0, min(LCD_H - 1, int(round(y1))))
        ms = max(40, min(2000, int(duration_ms)))
        self.write(f"DBG:DRAG {x0},{y0},{x1},{y1},{ms}")
        return {"ok": True, "action": "drag", "from": [x0, y0], "to": [x1, y1], "ms": ms}

    def press_key(self, key: str | int, hold_ms: int | None = None) -> dict[str, Any]:
        self._require_usb("模拟实体侧键")
        if isinstance(key, str):
            k_up = key.strip().upper()
            if k_up.isdigit():
                code = int(k_up)
            elif k_up in KEY_MAP:
                code = KEY_MAP[k_up]
            else:
                raise DM40Error(f"不支持的按键: {key}")
        else:
            code = int(key)
        if code not in (0, 1, 2, 3):
            raise DM40Error(f"按键编号超出范围 0..3: {code}")
        self.write(f"DBG:KEY {code},{int(hold_ms)}" if (hold_ms and hold_ms > 0) else f"DBG:KEY {code}")
        return {"ok": True, "action": "key", "key": code, "hold_ms": hold_ms}

    def switch_page(self, page: str, skip_if_already: bool = True) -> dict[str, Any]:
        self._require_usb("真机页面联动")
        p = page.strip().lower()
        tile_coords = {
            "dmm": (141, 105), "multimeter": (141, 105),
            "scope": (339, 105), "oscilloscope": (339, 105),
            "gen": (141, 219), "generator": (141, 219),
            "settings": (339, 219),
            "combined": (240, 297), "combo": (240, 297),
            "gallery": (240, 27),
        }
        already_names = {
            "dmm": {"万用表", "Multimeter", "DMM"},
            "multimeter": {"万用表", "Multimeter", "DMM"},
            "scope": {"示波器", "Scope", "Oscilloscope"},
            "oscilloscope": {"示波器", "Scope", "Oscilloscope"},
            "gen": {"信号", "信号源", "Signal", "Generator"},
            "generator": {"信号", "信号源", "Signal", "Generator"},
            "settings": {"设置", "Settings"},
            "combined": {"万用表+示波器", "组合视图", "Combined"},
            "combo": {"万用表+示波器", "组合视图", "Combined"},
            "gallery": {"图库", "Gallery"},
            "menu": {"主菜单", "菜单", "Menu"},
        }
        cur_raw = self.query("DBG:VIEW?")
        cur_name = cur_raw.split(",")[0].strip() if cur_raw else ""

        if skip_if_already and p in already_names and cur_name in already_names[p]:
            return {"ok": True, "page": p, "skipped": True, "view": cur_raw}

        if p == "menu":
            self.press_key("MENU")
            time.sleep(0.08)
            return {"ok": True, "page": "menu", "view": self.query("DBG:VIEW?")}
        if p not in tile_coords:
            raise DM40Error(f"不支持的页面 '{page}'")

        for _ in range(2):
            v = self.query("DBG:VIEW?")
            vn = v.split(",")[0].strip() if v else ""
            if vn in already_names["menu"]:
                break
            self.press_key("MENU")
            time.sleep(0.10)
        x, y = tile_coords[p]
        self.tap(x, y)
        time.sleep(0.12)
        return {"ok": True, "page": p, "skipped": False, "tapped": [x, y], "view": self.query("DBG:VIEW?")}

    # --- Universal Dual-Transport (USB + Bluetooth) Instrument APIs ---

    def set_mode_fast(self, mode: str, range_val: str | None = None) -> dict[str, Any]:
        """Instant non-blocking DMM mode switch (~25ms over BT/USB) for snappy UI clicks."""
        key = mode.strip().upper()
        if key not in MODE_MAP:
            raise DM40Error(f"不支持的测量模式 '{mode}'")
        scpi_func, unit = MODE_MAP[key]
        if range_val and scpi_func not in ("CONT", "DIOD", "FREQ", "TEMP", "POW"):
            self.write(f"CONF:{scpi_func} {range_val}")
        else:
            self.write(f"CONF:{scpi_func}")
        self._dmm_meta_ts = 0.0  # Force metadata refresh on next poll
        return {"ok": True, "mode": key, "scpi_function": scpi_func, "unit": unit}

    def set_range(self, range_val: str) -> dict[str, Any]:
        func = self.query("FUNC?").strip('"')
        prefix_map = {
            "VOLT": "VOLT", "VOLT:AC": "VOLT:AC", "VOLT:ACDC": "VOLT:ACDC", "VOLT:AUTO": "VOLT:AUTO",
            "CURR": "CURR", "CURR:AC": "CURR:AC", "CURR:ACDC": "CURR:ACDC", "CURR:AUTO": "CURR:AUTO",
            "RES": "RES", "CAP": "CAP", "FREQ": "FREQ",
        }
        if func not in prefix_map:
            raise DM40Error(f"当前档位 {func} 不支持手动切换量程")
        p = prefix_map[func]
        rv = str(range_val).strip().upper()
        if rv == "AUTO":
            self.write(f"{p}:RANG:AUTO ON")
        elif rv == "HOLD_RANGE":
            self.write(f"{p}:RANG:AUTO OFF")
        else:
            self.write(f"{p}:RANG {rv}")
        self._dmm_meta_ts = 0.0
        return {
            "function": func,
            "config": self.query("CONF?"),
            "auto": self.query(f"{p}:RANG:AUTO?") == "1",
            "range": self.query(f"{p}:RANG?"),
        }

    def dmm_control(self, params: dict[str, Any]) -> dict[str, Any]:
        if params.get("hold_toggle"):
            self.press_key("RUN")
        if "autohold" in params and params["autohold"] is not None:
            self.write("CALC:AHOL ON" if params["autohold"] else "CALC:AHOL OFF")
        if "smooth" in params and params["smooth"] is not None:
            self.write("CALC:SMO ON" if params["smooth"] else "CALC:SMO OFF")
        if params.get("smooth_response"):
            self.write(f"CALC:SMO:RESP {str(params['smooth_response']).upper()}")
        if "stats_state" in params and params["stats_state"] is not None:
            self.write("CALC:AVER:STAT ON" if params["stats_state"] else "CALC:AVER:STAT OFF")
        if params.get("stats_clear"):
            self.write("CALC:AVER:CLE")
        if params.get("limit_clear"):
            self.write("CALC:LIM:CLE")
        else:
            if params.get("limit_lower") is not None and str(params["limit_lower"]).strip() != "":
                self.write(f"CALC:LIM:LOW {params['limit_lower']}")
            if params.get("limit_upper") is not None and str(params["limit_upper"]).strip() != "":
                self.write(f"CALC:LIM:UPP {params['limit_upper']}")
            if "limit_state" in params and params["limit_state"] is not None:
                self.write("CALC:LIM:STAT ON" if params["limit_state"] else "CALC:LIM:STAT OFF")
        if params.get("beep_volume") is not None:
            vol = max(0, min(100, int(params["beep_volume"])))
            self.write(f"SYST:BEEP:VOL {vol}")
        if params.get("rail"):
            r = str(params["rail"]).upper()
            if r in ("AUTO", "BOTH"):
                self.write(f"SYST:RAIL {r}")
        if params.get("fuse_test"):
            self.write("SYST:FUSE:TEST")
        return self.dmm_hw_state()

    def dmm_hw_state(self) -> dict[str, Any]:
        if self._active_transport is None:
            self.connect()
        cmd = "CALC:AHOL?;CALC:SMO?;CALC:AVER:STAT?;CALC:LIM:STAT?;CALC:LIM:FAIL?;SYST:BEEP:VOL?;SYST:RAIL?;SYST:FUSE?"
        if self._active_transport == "usb":
            cmd += ";DBG:VIEW?"
        reply = self.query(cmd, high_priority=True)
        p = [x.strip() for x in reply.split(";")]
        return {
            "transport": self._active_transport,
            "resource": self._resource_name,
            "autohold": (p[0] == "1") if len(p) > 0 else False,
            "smooth": (p[1] == "1") if len(p) > 1 else False,
            "stats_state": (p[2] == "1") if len(p) > 2 else False,
            "limit_state": (p[3] == "1") if len(p) > 3 else False,
            "limit_fail": (p[4] == "1") if len(p) > 4 else False,
            "beep_volume": int(p[5]) if len(p) > 5 and p[5].isdigit() else 100,
            "rail": p[6] if len(p) > 6 else "AUTO",
            "fuse": p[7] if len(p) > 7 else "IDLE",
            "view": p[8] if len(p) > 8 else "",
        }

    def status(self) -> dict[str, Any]:
        idn = self.query("*IDN?")
        model = self.query("SYST:MOD?")
        func = self.query("FUNC?").strip('"')
        conf = self.query("CONF?")
        raw_val = self.query("FETCh?")
        val, val_status = parse_scpi_float(raw_val)
        unit = FUNC_TO_UNIT.get(func, "")
        temp_val, _ = parse_scpi_float(self.query("SYST:TEMP?"))
        alert = self.query("SYST:ALERt?")
        rail = self.query("SYST:RAIL:STATe?")
        rate = self.query("SENS:RATE?")
        view = self.query("DBG:VIEW?") if self._active_transport == "usb" else ""
        return {
            "transport": self._active_transport,
            "resource": self._resource_name,
            "idn": idn,
            "model": model,
            "function": func,
            "config": conf,
            "reading": val,
            "reading_status": val_status,
            "unit": unit,
            "formatted": format_si(val, unit) if val_status == "ok" else val_status,
            "mcu_temp_c": round(temp_val, 2) if temp_val is not None else None,
            "alert": alert,
            "rail_state": rail,
            "rate": rate,
            "view": view,
            "errors": self.drain_errors(),
        }

    def fast_dmm_poll(self) -> dict[str, Any]:
        """Ultra-low-latency dual-transport poll (~10ms USB / ~28ms Bluetooth, zero Data stale!)."""
        if self._active_transport is None:
            self.connect()
        is_usb = self._active_transport == "usb"
        # Fast path: only 3 essential queries on Bluetooth (~28ms -> 35 Hz!)
        fast_cmd = "FUNC?;FETCh?;SYST:ALERt?;DBG:READout?" if is_usb else "FUNC?;FETCh?;SYST:ALERt?"
        reply = self.query(fast_cmd, high_priority=True)
        parts = reply.split(";")
        func = parts[0].strip().strip('"') if len(parts) > 0 else ""
        val, st = parse_scpi_float(parts[1]) if len(parts) > 1 else (None, "invalid")
        alert = parts[2].strip() if len(parts) > 2 else "NONE"
        readout = parts[3].strip() if (is_usb and len(parts) > 3) else ""
        unit = FUNC_TO_UNIT.get(func, "")

        # Refresh slow metadata (rate, temp, conf, and hw_stats ONLY when count > 0) every 1.5s
        now_m = time.monotonic()
        meta_interval = 0.8 if is_usb else 1.8
        if (now_m - self._dmm_meta_ts >= meta_interval) or (self._dmm_meta.get("func") != func):
            mrep = self.query("SENS:RATE?;SYST:TEMP?;CONF?;CALC:AVER:COUN?", high_priority=True)
            mp = [x.strip() for x in mrep.split(";")]
            rate = mp[0] if len(mp) > 0 else ""
            temp_v, _ = parse_scpi_float(mp[1]) if len(mp) > 1 else (None, "invalid")
            conf = mp[2] if len(mp) > 2 else ""
            try:
                avg_cnt = int(float(mp[3])) if len(mp) > 3 else 0
            except ValueError:
                avg_cnt = 0

            hw_stats = {"min": None, "max": None, "avg": None, "min_fmt": "—", "max_fmt": "—", "avg_fmt": "—"}
            if avg_cnt > 0:
                srep = self.query("CALC:AVER:MIN?;CALC:AVER:MAX?;CALC:AVER:AVER?", high_priority=True)
                sp = [x.strip() for x in srep.split(";")]
                hw_min, st_min = parse_scpi_float(sp[0]) if len(sp) > 0 else (None, "nan")
                hw_max, st_max = parse_scpi_float(sp[1]) if len(sp) > 1 else (None, "nan")
                hw_avg, st_avg = parse_scpi_float(sp[2]) if len(sp) > 2 else (None, "nan")
                hw_stats = {
                    "min": hw_min if st_min == "ok" else None,
                    "max": hw_max if st_max == "ok" else None,
                    "avg": hw_avg if st_avg == "ok" else None,
                    "min_fmt": format_si(hw_min, unit) if st_min == "ok" else "—",
                    "max_fmt": format_si(hw_max, unit) if st_max == "ok" else "—",
                    "avg_fmt": format_si(hw_avg, unit) if st_avg == "ok" else "—",
                }
            self._dmm_meta = {
                "func": func,
                "rate": rate,
                "mcu_temp_c": round(temp_v, 1) if temp_v is not None else None,
                "config": conf,
                "hw_stats": hw_stats,
            }
            self._dmm_meta_ts = now_m

        ro = [x.strip() for x in readout.split(",")] if readout else []
        hold_flag = (ro[3] == "1") if len(ro) > 3 else False
        range_mode = ro[4] if len(ro) > 4 else ("BT" if not is_usb else "")

        return {
            "ts": time.time(),
            "transport": self._active_transport,
            "resource": self._resource_name,
            "function": func,
            "config": self._dmm_meta["config"],
            "unit": unit,
            "reading": val,
            "reading_status": st,
            "formatted": format_si(val, unit) if st == "ok" else st,
            "alert": alert,
            "rate": self._dmm_meta["rate"],
            "mcu_temp_c": self._dmm_meta["mcu_temp_c"],
            "hold": hold_flag,
            "range_mode": range_mode,
            "hw_stats": self._dmm_meta["hw_stats"],
        }

    def read_current(self, samples: int = 1, interval_s: float = 0.0) -> dict[str, Any]:
        samples = max(1, min(samples, 500))
        func = self.query("FUNC?").strip('"')
        unit = FUNC_TO_UNIT.get(func, "")
        readings: list[dict[str, Any]] = []
        valid_vals: list[float] = []
        t0 = time.monotonic()
        for i in range(samples):
            raw = self.query("FETCh?" if (samples == 1 and i == 0) else "READ?", timeout_ms=8000)
            val, st = parse_scpi_float(raw)
            readings.append({
                "t_s": round(time.monotonic() - t0, 3),
                "value": val,
                "status": st,
                "formatted": format_si(val, unit) if st == "ok" else st,
            })
            if st == "ok" and val is not None:
                valid_vals.append(val)
            if interval_s > 0 and i + 1 < samples:
                time.sleep(interval_s)

        result: dict[str, Any] = {
            "transport": self._active_transport,
            "function": func,
            "unit": unit,
            "alert": self.query("SYST:ALERt?"),
            "samples": len(readings),
            "latest": readings[-1],
        }
        if samples > 1:
            result["series"] = readings
            if valid_vals:
                arr = np.array(valid_vals, dtype=float)
                result["stats"] = {
                    "min": float(arr.min()),
                    "max": float(arr.max()),
                    "avg": float(arr.mean()),
                    "std": float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
                    "min_fmt": format_si(float(arr.min()), unit),
                    "max_fmt": format_si(float(arr.max()), unit),
                    "avg_fmt": format_si(float(arr.mean()), unit),
                }
        return result

    def measure(self, mode: str, range_val: str | None = None, samples: int = 1, interval_s: float = 0.0) -> dict[str, Any]:
        key = mode.strip().upper()
        if key not in MODE_MAP:
            raise DM40Error(f"不支持的测量模式 '{mode}'")
        scpi_func, unit = MODE_MAP[key]
        samples = max(1, min(samples, 500))

        if key in ("POW", "POWER"):
            self.write("CONF:POW")
            time.sleep(0.4)
            return self.power_read_all()

        if range_val and scpi_func not in ("CONT", "DIOD", "FREQ", "TEMP"):
            self.write(f"CONF:{scpi_func} {range_val}")
        else:
            self.write(f"CONF:{scpi_func}")

        readings: list[dict[str, Any]] = []
        valid_vals: list[float] = []
        t0 = time.monotonic()
        for i in range(samples):
            raw = self.query("READ?", timeout_ms=10000)
            val, st = parse_scpi_float(raw)
            readings.append({
                "t_s": round(time.monotonic() - t0, 3),
                "value": val,
                "status": st,
                "formatted": format_si(val, unit) if st == "ok" else st,
            })
            if st == "ok" and val is not None:
                valid_vals.append(val)
            if interval_s > 0 and i + 1 < samples:
                time.sleep(interval_s)

        out: dict[str, Any] = {
            "transport": self._active_transport,
            "mode": key,
            "scpi_function": scpi_func,
            "config": self.query("CONF?"),
            "unit": unit,
            "alert": self.query("SYST:ALERt?"),
            "samples": len(readings),
            "latest": readings[-1],
            "errors": self.drain_errors(),
        }
        if samples > 1:
            out["series"] = readings
            if valid_vals:
                arr = np.array(valid_vals, dtype=float)
                out["stats"] = {
                    "min": float(arr.min()),
                    "max": float(arr.max()),
                    "avg": float(arr.mean()),
                    "std": float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
                    "min_fmt": format_si(float(arr.min()), unit),
                    "max_fmt": format_si(float(arr.max()), unit),
                    "avg_fmt": format_si(float(arr.mean()), unit),
                }
        return out

    def power_read_all(self, coupling: str | None = None) -> dict[str, Any]:
        cur_func = self.query("FUNC?").strip('"')
        if cur_func != "POW":
            self.write("CONF:POW")
        if coupling:
            self.write(f"POW:COUP {coupling.upper()}")
        if cur_func != "POW":
            self.query("MEAS:POW?", timeout_ms=16000)
        raw = self.query("FETCh:POW:ALL?", timeout_ms=10000)
        parts = [p.strip() for p in raw.split(",")]
        fields = [
            ("P_W", "W"), ("S_VA", "VA"), ("Q_var", "var"), ("PF", ""),
            ("Vrms_V", "V"), ("Irms_A", "A"), ("Freq_Hz", "Hz"), ("Energy_Wh", "Wh"),
            ("Elapsed_s", "s"), ("Vdc_V", "V"), ("Idc_A", "A"), ("VAh", "VAh"), ("Burden_V", "V"),
        ]
        parsed: dict[str, Any] = {}
        for idx, (name, unit) in enumerate(fields):
            if idx < len(parts):
                v, st = parse_scpi_float(parts[idx])
                parsed[name] = v if st == "ok" else st
                if st == "ok" and unit:
                    parsed[f"{name}_fmt"] = format_si(v, unit)
        return {
            "transport": self._active_transport,
            "coupling": self.query("POW:COUP?"),
            "alert": self.query("SYST:ALERt?"),
            "power": parsed,
            "errors": self.drain_errors(),
        }

    def scope_configure(
        self,
        timebase_s_div: float | None = None,
        v_div: float | None = None,
        coupling: str | None = None,
        offset_v: float | None = None,
        trigger_level_v: float | None = None,
        trigger_slope: str | None = None,
        trigger_sweep: str | None = None,
        trigger_source: str | None = None,
        run_state: str | None = None,
    ) -> dict[str, Any]:
        if timebase_s_div is not None:
            self.write(f"TIM:SCAL {timebase_s_div}")
        if v_div is not None:
            self.write(f"CHAN1:SCAL {v_div}")
        if coupling is not None:
            self.write(f"CHAN1:COUP {coupling.upper()}")
        if offset_v is not None:
            self.write(f"CHAN1:OFFS {offset_v}")
        if trigger_level_v is not None:
            self.write(f"TRIG:LEV {trigger_level_v}")
        if trigger_slope is not None:
            self.write(f"TRIG:SLOP {trigger_slope.upper()}")
        if trigger_sweep is not None:
            self.write(f"TRIG:SWE {trigger_sweep.upper()}")
        if trigger_source is not None:
            self.write(f"TRIG:SOUR {trigger_source.upper()}")
        if run_state is not None:
            st = run_state.strip().upper()
            if st in ("RUN", "STOP", "SINGLE", "SING", "DIGITIZE", "DIG"):
                self.write(st)
        self._scope_meta_ts = 0.0  # Force immediate preamble/meta refresh on next live frame

        return {
            "transport": self._active_transport,
            "timebase_s_div": float(self.query("TIM:SCAL?")),
            "v_div": float(self.query("CHAN1:SCAL?")),
            "coupling": self.query("CHAN1:COUP?"),
            "offset_v": float(self.query("CHAN1:OFFS?")),
            "trigger_level_v": float(self.query("TRIG:LEV?")),
            "trigger_slope": self.query("TRIG:SLOP?"),
            "trigger_sweep": self.query("TRIG:SWE?"),
            "trigger_source": self.query("TRIG:SOUR?"),
            "trigger_status": self.query("TRIG:STAT?"),
            "sample_rate_hz": float(self.query("ACQ:SRAT?")),
            "errors": self.drain_errors(),
        }

    def scope_live_frame(self, include_fft: bool = True) -> dict[str, Any]:
        """Single-roundtrip fast 400pt waveform (~12ms USB -> 60-80FPS / ~60ms BT -> 15-16FPS!)."""
        if self._active_transport is None:
            self.connect()
        is_usb = self._active_transport == "usb"
        now_m = time.monotonic()

        if not self._scope_live_ready:
            self.write("WAV:POIN SCR;WAV:FORM BYTE", high_priority=True)
            self._scope_live_ready = True
            self._scope_meta_ts = 0.0

        meta_interval = 0.35 if is_usb else 1.2
        if (now_m - self._scope_meta_ts >= meta_interval) or (self._scope_pre is None):
            pre_raw = self.query("WAV:PRE?", high_priority=True)
            meta_raw = self.query(
                "TIM:SCAL?;CHAN1:SCAL?;CHAN1:COUP?;CHAN1:OFFS?;TRIG:LEV?;TRIG:SLOP?;TRIG:SWE?;TRIG:STAT?;ACQ:SRAT?;SCOP:MEAS:FREQ?",
                high_priority=True,
            )
            self._scope_pre = tuple(map(float, pre_raw.split(",")))
            m = [x.strip() for x in meta_raw.split(";")]
            freq_m, _ = parse_scpi_float(m[9]) if len(m) > 9 else (None, "nan")
            self._scope_meta = {
                "timebase_s_div": float(m[0]) if len(m) > 0 else 1e-3,
                "v_div": float(m[1]) if len(m) > 1 else 1.0,
                "coupling": m[2] if len(m) > 2 else "DC",
                "offset_v": float(m[3]) if len(m) > 3 else 0.0,
                "trigger_level_v": float(m[4]) if len(m) > 4 else 0.0,
                "trigger_slope": m[5] if len(m) > 5 else "POS",
                "trigger_sweep": m[6] if len(m) > 6 else "AUTO",
                "trigger_status": m[7] if len(m) > 7 else "RUN",
                "sample_rate_hz": float(m[8]) if len(m) > 8 else 0.0,
                "freq_Hz": freq_m,
            }
            self._scope_meta_ts = now_m

        # Fast path: ONLY ONE single WAV:DATA? round-trip per frame!
        codes_raw = self.query_raw_block("WAV:DATA?", timeout_ms=8000, high_priority=True)
        fmt, typ, n_pts, _, xinc, xorig, xref, yinc, yorig, yref = self._scope_pre
        arr_codes = np.frombuffer(codes_raw, dtype=np.uint8).astype(float)
        idx = np.arange(len(arr_codes), dtype=float)
        t_arr = (idx - xref) * xinc + xorig
        v_arr = (arr_codes - yref) * yinc + yorig

        if len(v_arr) > 0:
            v_min = float(v_arr.min())
            v_max = float(v_arr.max())
            vpp_v = v_max - v_min
            vavg_v = float(v_arr.mean())
            vrms_v = float(np.sqrt(np.mean(v_arr ** 2)))
        else:
            v_min = v_max = vpp_v = vavg_v = vrms_v = None
        freq_m = self._scope_meta.get("freq_Hz")

        fft_freqs: list[float] = []
        fft_db: list[float] = []
        fft_peak_hz: float | None = None
        if include_fft and len(v_arr) >= 32 and xinc > 0:
            ac = v_arr - vavg_v
            win = np.hanning(len(ac))
            spec = np.fft.rfft(ac * win)
            freqs = np.fft.rfftfreq(len(ac), d=xinc)
            mag = (2.0 / np.sum(win)) * np.abs(spec)
            mag[0] = 0.0
            db = 20.0 * np.log10(np.maximum(mag, 1e-6))
            fft_freqs = [round(float(f), 2) for f in freqs[1:]]
            fft_db = [round(float(v), 2) for v in db[1:]]
            if len(mag) > 2:
                pk = int(np.argmax(mag[1:])) + 1
                fft_peak_hz = round(float(freqs[pk]), 2)

        sm = self._scope_meta
        return {
            "ts": time.time(),
            "transport": self._active_transport,
            "points": len(v_arr),
            "xinc": xinc,
            "xorig": xorig,
            "t": [round(float(x), 9) for x in t_arr],
            "v": [round(float(y), 5) for y in v_arr],
            "timebase_s_div": sm["timebase_s_div"],
            "v_div": sm["v_div"],
            "coupling": sm["coupling"],
            "offset_v": sm["offset_v"],
            "trigger_level_v": sm["trigger_level_v"],
            "trigger_slope": sm["trigger_slope"],
            "trigger_sweep": sm["trigger_sweep"],
            "trigger_status": sm["trigger_status"],
            "sample_rate_hz": sm["sample_rate_hz"],
            "measure": {
                "vpp_V": vpp_v, "vavg_V": vavg_v, "vrms_V": vrms_v, "freq_Hz": freq_m,
                "vpp_fmt": format_si(vpp_v, "V") if vpp_v is not None else "—",
                "vavg_fmt": format_si(vavg_v, "V") if vavg_v is not None else "—",
                "vrms_fmt": format_si(vrms_v, "V") if vrms_v is not None else "—",
                "freq_fmt": format_si(freq_m, "Hz") if freq_m is not None else "—",
                "vmin_V": round(v_min, 5) if v_min is not None else None,
                "vmax_V": round(v_max, 5) if v_max is not None else None,
            },
            "fft": {
                "freqs": fft_freqs, "db": fft_db,
                "peak_hz": fft_peak_hz,
                "peak_fmt": format_si(fft_peak_hz, "Hz") if fft_peak_hz is not None else "—",
            },
        }

    def scope_capture(
        self,
        source_mode: str = "record",
        max_points: int = 4000,
        resume_run: bool = True,
        save_plot: bool = True,
        save_csv: bool = True,
        compute_fft: bool = True,
        output_dir: str | Path = DEFAULT_CAPTURE_DIR,
    ) -> dict[str, Any]:
        if self._active_transport is None:
            self.connect()
        self._scope_live_ready = False  # Record capture alters WAV:POIN/WAV:FORM
        mode = source_mode.strip().lower()
        was_running = self.query("TRIG:STAT?") != "STOP"

        # Bluetooth link caps binary blocks at 6144 bytes -> cap WORD record to 2000 pts!
        if self._active_transport == "bt" and (max_points <= 0 or max_points > 2000):
            max_points = 2000

        if mode == "screen":
            self.write("WAV:POIN SCR")
            self.write("WAV:FORM BYTE")
            pre_raw = self.query("WAV:PRE?")
            codes = self.query_binary("WAV:DATA?", datatype="B", timeout_ms=15000)
        else:
            self.write("STOP")
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if self.query("TRIG:STAT?") == "STOP":
                    break
                time.sleep(0.05)
            else:
                self.write("STOP")
                time.sleep(0.1)

            self.write("WAV:POIN MAX" if max_points <= 0 else f"WAV:POIN {max_points}")
            self.write("WAV:FORM WORD")
            pre_raw = self.query("WAV:PRE?")
            codes = self.query_binary("WAV:DATA?", datatype="H", timeout_ms=25000)

        vpp_m, _ = parse_scpi_float(self.query("SCOP:MEAS:VPP?"))
        vavg_m, _ = parse_scpi_float(self.query("SCOP:MEAS:VAVG?"))
        vrms_m, _ = parse_scpi_float(self.query("SCOP:MEAS:VRMS?"))
        freq_m, _ = parse_scpi_float(self.query("SCOP:MEAS:FREQ?"))
        t_div = float(self.query("TIM:SCAL?"))
        v_div = float(self.query("CHAN1:SCAL?"))
        coupling = self.query("CHAN1:COUP?")
        srate = float(self.query("ACQ:SRAT?"))

        if mode != "screen" and resume_run and was_running:
            self.write("RUN")

        fmt, typ, n_pts, _, xinc, xorig, xref, yinc, yorig, yref = map(float, pre_raw.split(","))
        arr_codes = np.array(codes, dtype=float)
        idx = np.arange(len(arr_codes), dtype=float)
        t_arr = (idx - xref) * xinc + xorig
        v_arr = (arr_codes - yref) * yinc + yorig

        if len(v_arr) == 0:
            raise DM40Error("示波器未返回任何波形采样点。")

        v_min, v_max = float(v_arr.min()), float(v_arr.max())
        v_pp = v_max - v_min
        v_avg = float(v_arr.mean())
        v_rms = float(np.sqrt(np.mean(v_arr ** 2)))
        v_ac_rms = float(np.sqrt(np.mean((v_arr - v_avg) ** 2)))

        fft_info: dict[str, Any] = {}
        freqs = mag_db = None
        if compute_fft and len(v_arr) >= 32 and xinc > 0:
            fs = 1.0 / xinc
            ac = v_arr - v_avg
            win = np.hanning(len(ac))
            spec = np.fft.rfft(ac * win)
            freqs = np.fft.rfftfreq(len(ac), d=xinc)
            mag_v = (2.0 / np.sum(win)) * np.abs(spec)
            mag_v[0] = 0.0
            mag_db = 20.0 * np.log10(np.maximum(mag_v, 1e-9))
            if len(mag_v) > 2:
                peak_idx = int(np.argmax(mag_v[1:])) + 1
                fft_info = {
                    "sample_rate_hz": round(fs, 2),
                    "dominant_freq_hz": round(float(freqs[peak_idx]), 3),
                    "dominant_freq_fmt": format_si(float(freqs[peak_idx]), "Hz"),
                    "dominant_amp_v": round(float(mag_v[peak_idx]), 5),
                    "dominant_dbv": round(float(mag_db[peak_idx]), 2),
                }

        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        csv_path = png_path = None

        if save_csv:
            cpath = out_dir / f"dm40_scope_{stamp}.csv"
            with cpath.open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["time_s", "voltage_V"])
                for tv, vv in zip(t_arr, v_arr):
                    w.writerow([f"{tv:.9e}", f"{vv:.6f}"])
            csv_path = str(cpath)

        if save_plot:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt

            plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
            plt.rcParams["axes.unicode_minus"] = False

            t_span = abs(t_arr[-1] - t_arr[0]) if len(t_arr) > 1 else 1.0
            t_scale, t_unit = (1e6, "µs") if t_span < 1e-3 else ((1e3, "ms") if t_span < 1.0 else (1.0, "s"))
            has_fft = compute_fft and freqs is not None and mag_db is not None and len(freqs) > 4
            fig, axes = plt.subplots(2 if has_fft else 1, 1, figsize=(10, 6.5 if has_fft else 4.2), dpi=130)
            ax0 = axes[0] if has_fft else axes
            ax0.set_facecolor("#0f172a")
            fig.patch.set_facecolor("#0b1120")
            ax0.plot(t_arr * t_scale, v_arr, color="#38bdf8", linewidth=1.2)
            ax0.axhline(0, color="#475569", linewidth=0.7, linestyle="--")
            ax0.grid(True, color="#1e293b", linestyle="-", linewidth=0.6)
            ax0.set_xlabel(f"Time ({t_unit})", color="#cbd5e1")
            ax0.set_ylabel("Voltage (V)", color="#cbd5e1")
            ax0.tick_params(colors="#cbd5e1")
            for sp in ax0.spines.values():
                sp.set_color("#334155")
            title = (
                f"DM40A Scope ({(self._active_transport or '').upper()}) | {format_si(t_div, 's')}/div | "
                f"{format_si(v_div, 'V')}/div ({coupling}) | Vpp={format_si(v_pp, 'V')}  Vrms={format_si(v_rms, 'V')}"
            )
            ax0.set_title(title, color="#f8fafc", fontsize=10, pad=8)

            if has_fft:
                ax1 = axes[1]
                ax1.set_facecolor("#0f172a")
                f_max = freqs[-1]
                f_scale, f_unit = (1e-6, "MHz") if f_max >= 1e6 else ((1e-3, "kHz") if f_max >= 1e3 else (1.0, "Hz"))
                ax1.plot(freqs[1:] * f_scale, mag_db[1:], color="#f59e0b", linewidth=1.0)
                ax1.grid(True, color="#1e293b", linestyle="-", linewidth=0.6)
                ax1.set_xlabel(f"Frequency ({f_unit})", color="#cbd5e1")
                ax1.set_ylabel("Magnitude (dBV)", color="#cbd5e1")
                ax1.tick_params(colors="#cbd5e1")
                for sp in ax1.spines.values():
                    sp.set_color("#334155")
                if fft_info:
                    ax1.set_title(
                        f"FFT Spectrum | Peak: {fft_info['dominant_freq_fmt']} ({fft_info['dominant_dbv']} dBV)",
                        color="#fde68a", fontsize=9.5, pad=6,
                    )

            fig.tight_layout()
            ppath = out_dir / f"dm40_scope_{stamp}.png"
            fig.savefig(ppath, dpi=130)
            plt.close(fig)
            png_path = str(ppath)

        return {
            "transport": self._active_transport,
            "capture_mode": mode,
            "points": len(v_arr),
            "timebase_s_div": t_div,
            "v_div": v_div,
            "coupling": coupling,
            "sample_rate_hz": srate,
            "dt_s": xinc,
            "duration_s": float(t_arr[-1] - t_arr[0]) if len(t_arr) > 1 else 0.0,
            "computed": {
                "vmin_V": round(v_min, 6), "vmax_V": round(v_max, 6), "vpp_V": round(v_pp, 6),
                "vavg_V": round(v_avg, 6), "vrms_V": round(v_rms, 6), "vac_rms_V": round(v_ac_rms, 6),
                "vpp_fmt": format_si(v_pp, "V"), "vrms_fmt": format_si(v_rms, "V"),
                "vavg_fmt": format_si(v_avg, "V"), "vac_rms_fmt": format_si(v_ac_rms, "V"),
            },
            "meter_measure": {
                "vpp_V": vpp_m, "vavg_V": vavg_m, "vrms_V": vrms_m, "freq_Hz": freq_m,
                "freq_fmt": format_si(freq_m, "Hz") if freq_m is not None else None,
            },
            "fft": fft_info,
            "plot_png": png_path,
            "waveform_csv": csv_path,
            "errors": self.drain_errors(),
        }

    def generator_set(
        self,
        waveform: str | None = None,
        freq_hz: float | None = None,
        vpp: float | None = None,
        offset_v: float | str | None = None,
        duty_pct: float | None = None,
        output_on: bool | None = None,
    ) -> dict[str, Any]:
        if waveform is not None:
            w = waveform.strip().upper()
            wmap = {"SIN": "SIN", "SINE": "SIN", "SQU": "SQU", "SQUARE": "SQU", "TRI": "TRI", "TRIANGLE": "TRI", "RAMP": "RAMP", "SAW": "RAMP"}
            if w not in wmap:
                raise DM40Error(f"不支持的波形 '{waveform}'")
            self.write(f"SOUR:FUNC {wmap[w]}")
        if freq_hz is not None:
            self.write(f"SOUR:FREQ {int(round(freq_hz))}")
        if vpp is not None:
            self.write(f"SOUR:VOLT {vpp}")
        if offset_v is not None:
            if isinstance(offset_v, str) and offset_v.strip().upper() == "AUTO":
                self.write("SOUR:VOLT:OFFS AUTO")
            else:
                self.write(f"SOUR:VOLT:OFFS {offset_v}")
        if duty_pct is not None:
            self.write(f"SOUR:FUNC:SQU:DCYC {duty_pct}")
        if output_on is not None:
            self.write("OUTP ON" if output_on else "OUTP OFF")

        return {
            "transport": self._active_transport,
            "waveform": self.query("SOUR:FUNC?"),
            "freq_hz": float(self.query("SOUR:FREQ?")),
            "vpp": float(self.query("SOUR:VOLT?")),
            "offset_v": float(self.query("SOUR:VOLT:OFFS?")),
            "duty_pct": float(self.query("SOUR:FUNC:SQU:DCYC?")),
            "output_on": self.query("OUTP?") == "1",
            "errors": self.drain_errors(),
        }

    def decode_frames(
        self,
        protocol: str | None = None,
        baud: str | int | None = None,
        fmt: str | None = None,
        polarity: str | None = None,
        threshold: str | float | None = None,
    ) -> dict[str, Any]:
        if protocol is not None:
            self.write(f"DEC:PROT {protocol.upper()}")
        if baud is not None:
            self.write(f"DEC:BAUD {baud}")
        if fmt is not None:
            self.write(f"DEC:FORM {fmt.upper()}")
        if polarity is not None:
            self.write(f"DEC:POL {polarity.upper()}")
        if threshold is not None:
            self.write(f"DEC:THR {threshold}")

        raw = self.query_raw_block("DEC:FRAM?", timeout_ms=10000)
        text = raw.decode("utf-8", errors="replace")
        lines = [ln for ln in text.splitlines() if ln.strip()]
        return {
            "transport": self._active_transport,
            "protocol": self.query("DEC:PROT?"),
            "baud_setting": self.query("DEC:BAUD?"),
            "detected_rate": self.query("DEC:RATE?"),
            "format": self.query("DEC:FORM?"),
            "counts": self.query("DEC:COUN?"),
            "frames": lines,
            "errors": self.drain_errors(),
        }


# --- Transparent HTTP Proxy Client (when DM40 Studio Hub is running) ---

class DM40ProxyClient:
    """Routes calls through running DM40 Studio Hub (shares USB or Bluetooth with zero conflict!)."""

    def __init__(self, base_url: str = STUDIO_URL, caller: str = "AI-MCP") -> None:
        self.base_url = base_url.rstrip("/")
        self.caller = caller

    def _req(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 35.0) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json", "X-DM40-Caller": self.caller}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", errors="replace")
            try:
                msg = json.loads(msg).get("error", msg)
            except Exception:
                pass
            raise DM40Error(f"DM40 Studio 代理错误 ({e.code}): {msg}") from e
        except Exception as e:
            raise DM40Error(f"无法连接 DM40 Studio ({self.base_url}): {e}") from e

    def status(self) -> dict[str, Any]:
        return self._req("GET", "/api/status")

    def read_current(self, samples: int = 1, interval_s: float = 0.0) -> dict[str, Any]:
        return self._req("POST", "/api/dmm/read", {"samples": samples, "interval_s": interval_s})

    def measure(self, mode: str, range_val: str | None = None, samples: int = 1, interval_s: float = 0.0) -> dict[str, Any]:
        return self._req("POST", "/api/dmm/measure", {"mode": mode, "range_val": range_val, "samples": samples, "interval_s": interval_s})

    def power_read_all(self, coupling: str | None = None) -> dict[str, Any]:
        return self._req("POST", "/api/power/read", {"coupling": coupling})

    def scope_configure(self, **kwargs: Any) -> dict[str, Any]:
        return self._req("POST", "/api/scope/configure", kwargs)

    def scope_capture(self, **kwargs: Any) -> dict[str, Any]:
        return self._req("POST", "/api/scope/capture", kwargs, timeout=45.0)

    def generator_set(self, **kwargs: Any) -> dict[str, Any]:
        return self._req("POST", "/api/generator/set", kwargs)

    def decode_frames(self, **kwargs: Any) -> dict[str, Any]:
        return self._req("POST", "/api/decode", kwargs)

    def tap(self, x: int, y: int) -> dict[str, Any]:
        return self._req("POST", "/api/touch/tap", {"x": x, "y": y})

    def swipe(self, direction: str, fingers: int = 1) -> dict[str, Any]:
        return self._req("POST", "/api/touch/swipe", {"direction": direction, "fingers": fingers})

    def press_key(self, key: str | int, hold_ms: int | None = None) -> dict[str, Any]:
        return self._req("POST", "/api/touch/key", {"key": key, "hold_ms": hold_ms})

    def query(self, cmd: str, timeout_ms: int | None = None) -> str:
        r = self._req("POST", "/api/scpi", {"command": cmd, "is_query": True})
        return str(r.get("reply", ""))

    def write(self, cmd: str) -> None:
        self._req("POST", "/api/scpi", {"command": cmd, "is_query": False})

    def drain_errors(self) -> list[str]:
        return []


def is_studio_running(base_url: str = STUDIO_URL) -> bool:
    try:
        req = urllib.request.Request(f"{base_url.rstrip('/')}/api/health", method="GET")
        with urllib.request.urlopen(req, timeout=0.25) as resp:
            return resp.status == 200
    except Exception:
        return False


_default_client: DM40Client | None = None


def get_client() -> DM40Client:
    global _default_client
    if _default_client is None:
        _default_client = DM40Client()
    return _default_client


def get_smart_client(caller: str = "AI-MCP") -> DM40Client | DM40ProxyClient:
    if is_studio_running():
        return DM40ProxyClient(caller=caller)
    return get_client()
