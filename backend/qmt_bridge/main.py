"""Entry point for the inherited stdin/stdout bridge."""

from __future__ import annotations

import argparse
from itertools import count
import logging
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Thread
from typing import TextIO

from .protocol import BrokerQueryError, Frame, ProtocolError, decode, encode, make_frame
from .simulator import Simulator
from .xt_adapter import XtAdapter


logger = logging.getLogger(__name__)


def _protocol_output() -> TextIO:
    # Save the parent pipe before importing any SDK modules. Python and native
    # SDK diagnostics may write to stdout during import, connection, or shutdown.
    wire = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", newline="\n", buffering=1)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt

        set_std_handle = ctypes.windll.kernel32.SetStdHandle
        set_std_handle.argtypes = (wintypes.DWORD, wintypes.HANDLE)
        set_std_handle(wintypes.DWORD(-11), msvcrt.get_osfhandle(sys.stderr.fileno()))
    return wire


def _read_input(lines: SimpleQueue[bytes | None]) -> None:
    # Read the raw fd so interpreter shutdown never waits on a daemon thread
    # holding the BufferedReader lock after SHUTDOWN has been acknowledged.
    pending = b""
    try:
        while block := os.read(sys.stdin.fileno(), 65536):
            *complete, pending = (pending + block).split(b"\n")
            for line in complete:
                lines.put(line)
    except OSError:
        logger.exception("Bridge input failed")
    finally:
        lines.put(None)


def serve(adapter: Simulator | XtAdapter, account_ref: str, epoch: str, wire: TextIO) -> None:
    outgoing = count(1)
    commands = {
        "HEARTBEAT": lambda: {"connected": adapter.connected},
        "SHUTDOWN": lambda: {},
        "SNAPSHOT": adapter.snapshot,
        "QUERY_ACCOUNT": adapter.query_account,
        "QUERY_ORDERS": adapter.query_orders,
        "QUERY_TRADES": adapter.query_trades,
        "QUERY_POSITIONS": adapter.query_positions,
        "PLACE_ORDER": adapter.place_order,
        "CANCEL_ORDER": adapter.cancel_order,
    }
    if isinstance(adapter, Simulator):
        commands.update({
            "SIM_FILL": adapter.fill,
            "SIM_EXTERNAL_ORDER": adapter.external_order,
            "SIM_EXTERNAL_FILL": lambda **params: adapter.fill(**params, external=True),
            "SIM_EXTERNAL_CANCEL": adapter.external_cancel,
            "SIM_FAULT": adapter.configure_faults,
            "SIM_DISCONNECT": adapter.disconnect,
            "SIM_RECONNECT": adapter.reconnect,
            "SIM_ROLLOVER": adapter.rollover,
            "SIM_CRASH": adapter.crash,
        })

    def flush_events() -> None:
        frames = [
            make_frame("event", account_ref, epoch, next(outgoing), name=name, payload=payload)
            for name, payload in adapter.drain_events()
        ]
        if isinstance(adapter, Simulator):
            frames = adapter.deliver(frames)
        for frame in frames:
            wire.write(encode(frame))

    def reply(request: Frame, payload: dict) -> None:
        wire.write(encode(make_frame(
            "response", account_ref, epoch, next(outgoing), name=request["name"],
            request_id=request["request_id"], payload=payload,
        )))

    lines: SimpleQueue[bytes | None] = SimpleQueue()
    Thread(target=_read_input, args=(lines,), name="bridge-input", daemon=True).start()
    last_request_seq = 0
    mutation_ids: set[str] = set()
    while True:
        flush_events()
        try:
            line = lines.get(timeout=0.05)
        except Empty:
            continue
        if line is None:
            return
        try:
            request = decode(line.decode("utf-8"), validate_payload=False)
        except (ProtocolError, UnicodeError) as error:
            logger.warning("Rejected bridge input: %s", error)
            continue
        if request["kind"] != "request":
            continue
        if request["account_ref"] != account_ref or request["session_epoch"] != epoch:
            reply(request, {"ok": False, "code": "STALE_SESSION", "message": "account or session mismatch"})
            continue
        request_id = request["request_id"]
        if request["seq"] <= last_request_seq or request_id in mutation_ids:
            reply(request, {"ok": False, "code": "DUPLICATE_REQUEST", "message": "request already consumed"})
            continue
        last_request_seq = request["seq"]
        name = request["name"]
        # Polling has no side effects and need not grow the replay set.
        if name in ("PLACE_ORDER", "CANCEL_ORDER") or name.startswith("SIM_"):
            mutation_ids.add(request_id)
        try:
            if name not in commands:
                raise ProtocolError("unsupported bridge command")
            result = commands[name](**request["payload"])
            payload = {"ok": True, "result": result}
        except BrokerQueryError as error:
            payload = {"ok": False, "code": "BROKER_QUERY_ERROR", "message": str(error)}
        except (TypeError, ValueError, ArithmeticError) as error:
            payload = {"ok": False, "code": "PROTOCOL_ERROR", "message": str(error)}
        except ConnectionError as error:
            payload = {"ok": False, "code": "BROKER_DISCONNECTED", "message": str(error)}
        except Exception:
            logger.exception("Bridge broker command failed")
            payload = {"ok": False, "code": "BROKER_ERROR", "message": "broker command failed"}
        if name in ("PLACE_ORDER", "CANCEL_ORDER") and payload["ok"]:
            reply(request, payload)
            flush_events()
        else:
            flush_events()
            reply(request, payload)
        if name == "SHUTDOWN" and payload["ok"]:
            return


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("simulator", "xt"), required=True)
    parser.add_argument("--account-ref", required=True)
    parser.add_argument("--epoch", required=True)
    parser.add_argument("--xt-path", help="miniQMT userdata_mini path")
    parser.add_argument("--state-file", type=Path, help="optional simulator ledger checkpoint")
    args = parser.parse_args()
    if not args.account_ref.strip() or not args.epoch.strip():
        parser.error("account-ref and epoch must be nonempty")
    if args.mode == "xt" and not args.xt_path:
        parser.error("--xt-path is required in xt mode")

    with _protocol_output() as wire:
        adapter = (
            Simulator(args.account_ref, args.state_file)
            if args.mode == "simulator" else XtAdapter(args.account_ref, args.xt_path)
        )
        try:
            serve(adapter, args.account_ref, args.epoch, wire)
        finally:
            adapter.close()


if __name__ == "__main__":
    main()
