"""Command line: `eximflow-tally-bridge [--config FILE] [run|once|check]`.

- `run` (default): poll until stopped (Ctrl+C, or the Windows service manager stopping it).
- `once`: one cycle (register, lease, carry out, report), then exit; prints counts only.
- `check`: can this machine reach Tally and EximFlow with this key? Prints OK/failed, never the key.
"""

from __future__ import annotations

import argparse
import asyncio
import signal
import sys
from collections.abc import Sequence
from pathlib import Path

from eximflow_tally_bridge import __version__
from eximflow_tally_bridge.api import ApiError, EximFlowApi
from eximflow_tally_bridge.config import BridgeConfig, ConfigError, load_config
from eximflow_tally_bridge.logging_setup import configure_logging
from eximflow_tally_bridge.runner import Bridge
from eximflow_tally_bridge.tally import TallyClient, TallyError
from eximflow_tally_bridge.xml_build import companies_request
from eximflow_tally_bridge.xml_parse import TallyResponseError, parse_collection


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eximflow-tally-bridge",
        description="Sync EximFlow vouchers and ledgers into Tally Prime on this machine.",
    )
    parser.add_argument("--config", type=Path, help="settings file (key = value lines)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "command", nargs="?", default="run", choices=("run", "once", "check"), help="what to do"
    )
    return parser


async def _run(config: BridgeConfig) -> int:
    bridge = Bridge.from_config(config)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop(*_: object) -> None:
        loop.call_soon_threadsafe(stop.set)

    # Ctrl+C, the service manager's stop (WinSW sends Ctrl+C) or SIGTERM: finish the item being
    # sent, report, exit. Windows has no loop signal handlers, so plain handlers are used there.
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            signal.signal(sig, request_stop)
    try:
        await bridge.run_forever(stop)
    finally:
        await bridge.aclose()
    return 0


async def _once(config: BridgeConfig) -> int:
    bridge = Bridge.from_config(config)
    try:
        report = await bridge.run_once()
    except ApiError as exc:
        print(f"failed: {exc}")
        return 1
    finally:
        await bridge.aclose()
    print(f"jobs={report.jobs} items={report.items} outcomes={dict(report.outcomes)}")
    return 0


async def _check(config: BridgeConfig) -> int:
    ok = True
    tally = TallyClient(
        config.tally_url, encoding=config.tally_encoding, timeout_s=config.tally_timeout_s
    )
    try:
        companies = parse_collection(await tally.post(companies_request()))
        print(f"Tally at {config.tally_url}: OK ({len(companies)} companies open)")
    except (TallyError, TallyResponseError) as exc:
        ok = False
        print(f"Tally at {config.tally_url}: failed ({exc})")
    finally:
        await tally.aclose()
    api = EximFlowApi(
        config.api_url, config.api_key, timeout_s=config.http_timeout_s, max_attempts=1
    )
    try:
        await api.register(
            machine_name=config.machine_name,
            tally_version=config.tally_version,
            companies=list(config.companies),
        )
        print(f"EximFlow at {config.api_url}: OK (key accepted)")
    except ApiError as exc:
        ok = False
        print(f"EximFlow at {config.api_url}: failed ({exc})")
    finally:
        await api.aclose()
    return 0 if ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"Settings problem: {exc}", file=sys.stderr)
        return 2
    configure_logging(config.log_dir if args.command == "run" else None, config.log_level)
    command = {"run": _run, "once": _once, "check": _check}[args.command]
    try:
        return asyncio.run(command(config))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
