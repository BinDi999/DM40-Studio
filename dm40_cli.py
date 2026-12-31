#!/usr/bin/env python3
"""Command-line tool for Alientek DM40 (opendm40) over USBTMC / SCPI.

Examples:
    python dm40_cli.py status
    python dm40_cli.py read -n 5 -i 0.2
    python dm40_cli.py measure VDC
    python dm40_cli.py measure RES -n 3
    python dm40_cli.py scope --mode record --points 4000
    python dm40_cli.py gen --wave SQU --freq 1000 --vpp 3 --on
    python dm40_cli.py scpi "*IDN?"
"""

from __future__ import annotations

import argparse
import json
import sys

from dm40_driver import get_smart_client

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def main() -> None:
    p = argparse.ArgumentParser(description="Alientek DM40 (opendm40) CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show meter status and current display reading")

    pr = sub.add_parser("read", help="Read active function without switching mode")
    pr.add_argument("-n", "--samples", type=int, default=1)
    pr.add_argument("-i", "--interval", type=float, default=0.0)

    pm = sub.add_parser("measure", help="Switch function and measure")
    pm.add_argument("mode", help="VDC, VAC, VACDC, IDC, IAC, RES, CONT, DIOD, CAP, FREQ, TEMP, POWER")
    pm.add_argument("-r", "--range", dest="range_val", default=None)
    pm.add_argument("-n", "--samples", type=int, default=1)
    pm.add_argument("-i", "--interval", type=float, default=0.0)

    ps = sub.add_parser("scope", help="Configure and/or capture oscilloscope waveform")
    ps.add_argument("--mode", choices=["record", "screen"], default="record")
    ps.add_argument("--points", type=int, default=4000)
    ps.add_argument("--tdiv", type=float, default=None, help="Timebase s/div")
    ps.add_argument("--vdiv", type=float, default=None, help="Vertical V/div")
    ps.add_argument("--coupling", choices=["AC", "DC"], default=None)
    ps.add_argument("--no-plot", action="store_true")
    ps.add_argument("--no-csv", action="store_true")
    ps.add_argument("--no-fft", action="store_true")

    pg = sub.add_parser("gen", help="Configure signal generator")
    pg.add_argument("--wave", choices=["SIN", "SQU", "TRI", "RAMP"], default=None)
    pg.add_argument("--freq", type=float, default=None)
    pg.add_argument("--vpp", type=float, default=None)
    pg.add_argument("--offset", default=None)
    pg.add_argument("--duty", type=float, default=None)
    grp = pg.add_mutually_exclusive_group()
    grp.add_argument("--on", action="store_true")
    grp.add_argument("--off", action="store_true")

    px = sub.add_parser("scpi", help="Send raw SCPI command")
    px.add_argument("command")
    px.add_argument("--write", action="store_true", help="Write without reading reply")

    args = p.parse_args()
    cli = get_smart_client(caller="CLI")

    if args.cmd == "status":
        res = cli.status()
    elif args.cmd == "read":
        res = cli.read_current(samples=args.samples, interval_s=args.interval)
    elif args.cmd == "measure":
        res = cli.measure(args.mode, range_val=args.range_val, samples=args.samples, interval_s=args.interval)
    elif args.cmd == "scope":
        if any(x is not None for x in (args.tdiv, args.vdiv, args.coupling)):
            cli.scope_configure(timebase_s_div=args.tdiv, v_div=args.vdiv, coupling=args.coupling)
        res = cli.scope_capture(
            source_mode=args.mode,
            max_points=args.points,
            save_plot=not args.no_plot,
            save_csv=not args.no_csv,
            compute_fft=not args.no_fft,
        )
    elif args.cmd == "gen":
        on_flag = True if args.on else (False if args.off else None)
        res = cli.generator_set(
            waveform=args.wave,
            freq_hz=args.freq,
            vpp=args.vpp,
            offset_v=args.offset,
            duty_pct=args.duty,
            output_on=on_flag,
        )
    elif args.cmd == "scpi":
        if args.write:
            cli.write(args.command)
            res = {"command": args.command, "ok": True, "errors": cli.drain_errors()}
        else:
            res = {"command": args.command, "reply": cli.query(args.command), "errors": cli.drain_errors()}
    else:
        raise SystemExit(2)

    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
