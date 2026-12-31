#!/usr/bin/env python3
"""MCP Server for Alientek DM40 (opendm40) over USBTMC / SCPI.

Automatically shares the live DM40 Studio Upper-Computer Hub when running (zero USB
port conflict, live AI activity logging on screen!), and falls back to direct USBTMC
when the Upper-Computer is closed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from dm40_driver import DEFAULT_CAPTURE_DIR, DM40Error, get_smart_client

mcp = MCPServer(
    name="alientek-dm40",
    instructions=(
        "Alientek DM40A/B/C (opendm40) 3-in-1 multimeter, 10MHz oscilloscope, "
        "signal generator, and live touchscreen mirror over USBTMC/SCPI. "
        "Works concurrently alongside DM40 Studio PC Upper-Computer. "
        "Always warn the user about USB ground isolation before probing mains or non-isolated high-voltage circuits."
    ),
)


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _cli():
    return get_smart_client(caller="AI-MCP")


@mcp.tool(description="查询正点原子 DM40 的连接状态、型号、当前档位、当前显示读数、芯片温度与安全告警。")
def dm40_status() -> str:
    return _dump(_cli().status())


@mcp.tool(
    description=(
        "不切换档位，直接读取万用表当前正在测量的数值。"
        "支持多次采样统计（samples > 1 时自动计算最小/最大/均值/标准差）。"
    )
)
def dm40_read(samples: int = 1, interval_s: float = 0.0) -> str:
    return _dump(_cli().read_current(samples=samples, interval_s=interval_s))


@mcp.tool(
    description=(
        "切换万用表测量模式并读取数值。"
        "mode 可选: VDC, VAC, VACDC, VAUTO, IDC, IAC, IACDC, IAUTO, RES, CONT, DIOD, CAP, FREQ, TEMP, POWER。"
        "range_val 可选量程数字（如 '6', '60'）或 'AUTO'。"
        "samples > 1 可连续采样并返回统计值。"
    )
)
def dm40_measure(
    mode: str = "VDC",
    range_val: str | None = None,
    samples: int = 1,
    interval_s: float = 0.0,
) -> str:
    return _dump(
        _cli().measure(
            mode=mode,
            range_val=range_val,
            samples=samples,
            interval_s=interval_s,
        )
    )


@mcp.tool(
    description=(
        "读取 DM40 功率计全部参数（有功功率 P、视在功率 S、无功功率 Q、功率因数 PF、Vrms、Irms、频率、电能 Wh、Vdc、Idc、压降）。"
        "coupling 可选 DC, AC, ACDC。"
    )
)
def dm40_power_read(coupling: str | None = None) -> str:
    return _dump(_cli().power_read_all(coupling=coupling))


@mcp.tool(
    description=(
        "配置 DM40 示波器参数：时基 timebase_s_div（秒/格，如 0.001=1ms/div）、"
        "垂直档位 v_div（伏/格）、耦合 coupling（AC/DC）、偏置 offset_v、"
        "触发电平 trigger_level_v、触发沿 trigger_slope（POS/NEG）、"
        "扫描模式 trigger_sweep（AUTO/NORM/SING）、触发源 trigger_source（CHAN1/GEN）、"
        "运行控制 run_state（RUN/STOP/SINGLE/DIGITIZE）。留空的参数保持不变。"
    )
)
def dm40_scope_configure(
    timebase_s_div: float | None = None,
    v_div: float | None = None,
    coupling: str | None = None,
    offset_v: float | None = None,
    trigger_level_v: float | None = None,
    trigger_slope: str | None = None,
    trigger_sweep: str | None = None,
    trigger_source: str | None = None,
    run_state: str | None = None,
) -> str:
    return _dump(
        _cli().scope_configure(
            timebase_s_div=timebase_s_div,
            v_div=v_div,
            coupling=coupling,
            offset_v=offset_v,
            trigger_level_v=trigger_level_v,
            trigger_slope=trigger_slope,
            trigger_sweep=trigger_sweep,
            trigger_source=trigger_source,
            run_state=run_state,
        )
    )


@mcp.tool(
    description=(
        "抓取 DM40 示波器波形数据，自动计算 Vmin/Vmax/Vpp/Vavg/Vrms/纹波 AC-RMS 及 FFT 主频，"
        "并保存波形+频谱 PNG 图和原始 CSV 文件供查看与分析。"
        "source_mode='record' 抓高精度 10-bit 完整存储波形（推荐，默认最多 4000 点，设 0 为 MAX 全部点）；"
        "source_mode='screen' 快速抓 400 点屏幕波形（不暂停采集）。"
    )
)
def dm40_scope_capture(
    source_mode: str = "record",
    max_points: int = 4000,
    resume_run: bool = True,
    save_plot: bool = True,
    save_csv: bool = True,
    compute_fft: bool = True,
) -> str:
    return _dump(
        _cli().scope_capture(
            source_mode=source_mode,
            max_points=max_points,
            resume_run=resume_run,
            save_plot=save_plot,
            save_csv=save_csv,
            compute_fft=compute_fft,
        )
    )


@mcp.tool(
    description=(
        "设置并控制 DM40 内置信号发生器。"
        "waveform 可选 SIN（正弦）/SQU（方波）/TRI（三角）/RAMP（锯齿）；"
        "freq_hz 为频率（Hz，正弦/三角/锯齿最高 50kHz，方波最高 10MHz）；"
        "vpp 为峰峰值（0~3V）；offset_v 为中心偏置电压或 'AUTO'；"
        "duty_pct 为方波占空比（0~100%）；output_on 设为 true 开启输出、false 关闭输出。"
    )
)
def dm40_generator_set(
    waveform: str | None = None,
    freq_hz: float | None = None,
    vpp: float | None = None,
    offset_v: str | None = None,
    duty_pct: float | None = None,
    output_on: bool | None = None,
) -> str:
    off: float | str | None = offset_v
    if offset_v is not None and offset_v.strip().upper() != "AUTO":
        try:
            off = float(offset_v)
        except ValueError:
            off = offset_v
    return _dump(
        _cli().generator_set(
            waveform=waveform,
            freq_hz=freq_hz,
            vpp=vpp,
            offset_v=off,
            duty_pct=duty_pct,
            output_on=output_on,
        )
    )


@mcp.tool(
    description=(
        "配置或读取 DM40 示波器协议解码结果（支持 UART、Modbus RTU、DALI）。"
        "protocol 可选 OFF/UART/DALI；baud 可选 AUTO 或 300~115200；fmt 可选 8N1/8E1/8O1/7E1。"
    )
)
def dm40_decode_frames(
    protocol: str | None = None,
    baud: str | None = None,
    fmt: str | None = None,
    polarity: str | None = None,
    threshold: str | None = None,
) -> str:
    return _dump(
        _cli().decode_frames(
            protocol=protocol,
            baud=baud,
            fmt=fmt,
            polarity=polarity,
            threshold=threshold,
        )
    )


@mcp.tool(
    description=(
        "远程操作 DM40 触摸屏或侧边实体按键。"
        "action='tap' 时传 x(0..479), y(0..319)；"
        "action='key' 时传 key ('MENU'/'RUN'/'AUTO'/'MF')；"
        "action='swipe' 时传 direction ('L'/'R'/'D')。"
    )
)
def dm40_remote_ui(
    action: str = "key",
    x: int = 0,
    y: int = 0,
    key: str = "MENU",
    direction: str = "L",
    hold_ms: int | None = None,
) -> str:
    c = _cli()
    act = action.strip().lower()
    if act == "tap":
        return _dump(c.tap(x, y))
    if act == "key":
        return _dump(c.press_key(key, hold_ms=hold_ms))
    if act == "swipe":
        return _dump(c.swipe(direction))
    return _dump({"error": f"不支持的 action: {action}（可选 tap/key/swipe）"})


@mcp.tool(
    description=(
        "直接向 DM40 发送任意原生 SCPI 指令（参考 docs/scpi-reference.md）。"
        "查询类指令（以 ? 结尾）设 is_query=True，设置类指令设 is_query=False。"
    )
)
def dm40_scpi(command: str, is_query: bool = True) -> str:
    cli = _cli()
    try:
        if is_query or command.strip().endswith("?"):
            reply = cli.query(command)
            return _dump({"command": command, "reply": reply, "errors": cli.drain_errors()})
        cli.write(command)
        return _dump({"command": command, "ok": True, "errors": cli.drain_errors()})
    except DM40Error as exc:
        return _dump({"command": command, "error": str(exc)})


if __name__ == "__main__":
    try:
        mcp.run(transport="stdio")
    except KeyboardInterrupt:
        sys.exit(0)
