"""Command line: run the MCP server over stdio, or do a one-off read for testing an adapter."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .obdlink import ObdLink
from .server import Session, build_server
from .sim import SimulatedElm327, load_scenario, scenario_names


def make_session(args: argparse.Namespace) -> Session:
    if args.sim:
        scenario = load_scenario(args.sim)

        def make() -> ObdLink:
            return ObdLink(SimulatedElm327(scenario), args.protocol)

        return Session(make, f"simulator:{scenario['name']}")

    from obdii.transports.transport_serial import TransportSerial
    from obdii.transports.transport_socket import TransportSocket

    if args.port:

        def make() -> ObdLink:
            return ObdLink(TransportSerial(port=args.port, baudrate=args.baud), args.protocol)

        return Session(make, f"elm327:{args.port}")
    host, _, port = args.tcp.rpartition(":")
    if not host or not port.isdigit():
        raise SystemExit("--tcp expects HOST:PORT, e.g. 192.168.0.10:35000")

    def make() -> ObdLink:
        return ObdLink(TransportSocket(address=host, port=int(port)), args.protocol)

    return Session(make, f"elm327:{args.tcp}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="vfd-obd-mcp",
        description="Read-only OBD-II MCP server for ELM327-compatible adapters.",
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--sim",
        metavar="SCENARIO",
        help=f"simulated vehicle: {', '.join(scenario_names())}, or a .json path",
    )
    src.add_argument("--port", help="serial device, e.g. /dev/tty.usbserial-XXXX or COM3")
    src.add_argument("--tcp", metavar="HOST:PORT", help="wifi adapter, e.g. 192.168.0.10:35000")
    p.add_argument("--baud", type=int, default=38400, help="serial baud rate (default 38400)")
    p.add_argument(
        "--protocol",
        type=int,
        default=0,
        choices=range(0, 13),
        help="ELM327 protocol number; 0 = automatic (default), 2 = J1850 VPW",
    )
    p.add_argument(
        "--allow-clear",
        action="store_true",
        help="register the clear_dtcs tool (still needs the person's confirmation)",
    )
    p.add_argument(
        "--snapshot-dir",
        type=Path,
        help="where pre-clear snapshots go (default ~/vehicle-cases/snapshots)",
    )
    p.add_argument(
        "--once",
        choices=["info", "modules", "dtcs", "freeze", "mode6"],
        help="do one read, print JSON and exit instead of serving MCP",
    )
    p.add_argument("-v", "--verbose", action="store_true", help="adapter traffic on stderr")
    args = p.parse_args(argv)

    # stdout carries the MCP protocol: logs go to stderr, and py-obdii is chatty at INFO.
    logging.basicConfig(stream=sys.stderr, level=logging.DEBUG if args.verbose else logging.WARNING)
    logging.getLogger("obdii").setLevel(logging.DEBUG if args.verbose else logging.CRITICAL)

    session = make_session(args)
    if args.once:
        svc = session.service()
        fn = {
            "info": svc.info,
            "modules": svc.list_modules,
            "dtcs": svc.read_dtcs,
            "freeze": svc.freeze_frame,
            "mode6": svc.mode6,
        }[args.once]
        print(json.dumps(fn(), indent=2, default=str))
        session.close()
        return 0
    try:
        build_server(session, allow_clear=args.allow_clear, snapshot_dir=args.snapshot_dir).run(
            "stdio"
        )
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
