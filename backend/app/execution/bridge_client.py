from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass, field
import logging
from pathlib import Path
from queue import SimpleQueue
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Condition, Lock, Thread
from time import monotonic
from typing import Any, BinaryIO, Literal
from uuid import uuid4

from app.execution.broker import register_active_bridge, unregister_active_bridge
from qmt_bridge.protocol import BrokerQueryError, Frame, ProtocolError, decode, encode, make_frame, validate_token


logger = logging.getLogger(__name__)


class BridgeUnavailable(RuntimeError):
    """The command could not be delivered or its outcome is unconfirmed."""


class BridgeCommandError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class _BridgeSession:
    process: subprocess.Popen[bytes]
    epoch: str
    outgoing: SimpleQueue[bytes | None] = field(default_factory=SimpleQueue)
    pending: dict[str, tuple[str, Future[dict[str, Any]]]] = field(default_factory=dict)
    threads: list[Thread] = field(default_factory=list)
    seq: int = 0
    ready: bool = False
    failure: str | None = None


class QmtBridgeClient:
    """Supervise one broker account. Only callers of drain_events can write the ledger."""

    def __init__(
        self,
        mode: Literal["simulator", "xt"],
        account_ref: str,
        *,
        state_file: str | Path | None = None,
        xt_path: str | Path | None = None,
        python_executable: str | Path | None = None,
        request_timeout: float = 5.0,
        heartbeat_interval: float = 1.0,
    ):
        if mode not in {"simulator", "xt"} or not account_ref:
            raise ValueError("A bridge mode and broker account are required")
        if mode == "xt" and xt_path is None:
            raise ValueError("miniQMT requires its userdata_mini path")
        if request_timeout <= 0 or heartbeat_interval <= 0:
            raise ValueError("Bridge timeouts must be positive")
        self.mode = mode
        self.account_ref = account_ref
        self._state_file = Path(state_file).resolve() if state_file is not None else None
        self._xt_path = Path(xt_path).resolve() if xt_path is not None else None
        self._python = str(python_executable or sys.executable)
        self._timeout = request_timeout
        self._interval = heartbeat_interval
        self._condition = Condition()
        self._lifecycle = Lock()
        self._child: _BridgeSession | None = None
        self._monitor: Thread | None = None
        self._temporary: TemporaryDirectory[str] | None = None
        self._closing = False
        self._events: list[Frame] = []
        self._failure: str | None = None
        self._last_heartbeat: float | None = None

    @property
    def session_epoch(self) -> str | None:
        with self._condition:
            return self._child.epoch if self._is_ready() else None

    @property
    def pid(self) -> int | None:
        with self._condition:
            return self._child.process.pid if self._is_ready() else None

    @property
    def last_heartbeat(self) -> float | None:
        """Monotonic timestamp of the last successful round-trip heartbeat."""
        with self._condition:
            return self._last_heartbeat

    def start(self) -> QmtBridgeClient:
        with self._lifecycle:
            if self._monitor is None:
                if self.mode == "simulator" and self._state_file is None:
                    self._temporary = TemporaryDirectory(prefix="qmt-simulator-")
                with self._condition:
                    self._closing = False
                    self._failure = None
                    self._last_heartbeat = None
                    self._monitor = Thread(target=self._supervise, name="qmt-supervisor", daemon=True)
                    register_active_bridge(self)
                    self._monitor.start()
        try:
            self._await_ready()
        except BridgeUnavailable:
            self.close()
            raise
        return self

    def __enter__(self) -> QmtBridgeClient:
        return self.start()

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def request(self, name: str, *, session_epoch: str | None = None, **payload: Any) -> Any:
        result, _ = self.request_with_epoch(name, session_epoch=session_epoch, **payload)
        return result

    def request_with_epoch(
        self, name: str, *, session_epoch: str | None = None, **payload: Any,
    ) -> tuple[Any, str]:
        """Return the result with the epoch that produced it, even if the child exits afterward."""
        if name == "PLACE_ORDER":
            validate_token(payload.get("short_remark_token"))
        child = self._await_ready(session_epoch)
        return self._exchange(child, name, payload, self._timeout), child.epoch

    def drain_events(self) -> list[Frame]:
        with self._condition:
            events, self._events = self._events, []
            return events

    def restore_events(self, events: list[Frame]) -> None:
        """Restore already fenced events if the main-process transaction rolls back."""
        with self._condition:
            self._events[:0] = events

    def close(self) -> None:
        with self._lifecycle:
            with self._condition:
                if self._monitor is None:
                    return
                self._closing = True
                child = self._child
                self._condition.notify_all()
            if child is not None and child.ready and not child.failure:
                try:
                    self._exchange(child, "SHUTDOWN", {}, min(self._timeout, 2.0))
                except (BridgeUnavailable, BridgeCommandError, BrokerQueryError):
                    pass
            if child is not None and self._detach(child):
                self._dispose(child, graceful=True)
            self._monitor.join()
            with self._condition:
                self._monitor = None
            unregister_active_bridge(self)
            if self._temporary is not None:
                self._temporary.cleanup()
                self._temporary = None

    def _is_ready(self) -> bool:
        return self._child is not None and self._child.ready and not self._child.failure

    def _await_ready(self, expected_epoch: str | None = None) -> _BridgeSession:
        with self._condition:
            if self._monitor is None or self._closing:
                raise BridgeUnavailable("Bridge is closed")
            if expected_epoch is not None and (
                self._child is None or self._child.epoch != expected_epoch or self._child.failure
            ):
                raise ProtocolError("Stale bridge session epoch")
            self._condition.wait_for(lambda: self._closing or self._is_ready(), self._timeout)
            child = self._child
            if self._closing or child is None or not self._is_ready():
                raise BridgeUnavailable(self._failure or "Bridge did not become ready")
            if expected_epoch is not None and child.epoch != expected_epoch:
                raise ProtocolError("Stale bridge session epoch")
            return child

    def _exchange(self, child: _BridgeSession, name: str, payload: dict[str, Any], timeout: float) -> Any:
        request_id = uuid4().hex
        future: Future[dict[str, Any]] = Future()
        with self._condition:
            if self._child is not child or child.failure or (self._closing and name != "SHUTDOWN"):
                raise BridgeUnavailable("Bridge session ended before sending the command")
            child.seq += 1
            frame = make_frame(
                "request", self.account_ref, child.epoch, child.seq,
                request_id=request_id, name=name, payload=payload,
            )
            data = encode(frame).encode("utf-8")
            child.pending[request_id] = (name, future)
            child.outgoing.put(data)
        try:
            reply = future.result(timeout=timeout)
        except TimeoutError as exc:
            message = f"Bridge {name} timed out. Command outcome is unconfirmed."
            self._fail(child, message)
            raise BridgeUnavailable(message) from exc
        finally:
            with self._condition:
                child.pending.pop(request_id, None)
        if reply.get("ok") is True:
            return reply.get("result")
        code = reply.get("code", "BRIDGE_ERROR")
        message = reply.get("message", code)
        if code == "BROKER_QUERY_ERROR":
            raise BrokerQueryError(message)
        raise BridgeCommandError(code, message)

    def _spawn(self) -> _BridgeSession:
        epoch = uuid4().hex
        args = [
            self._python, "-u", "-m", "qmt_bridge.main", "--mode", self.mode,
            "--account-ref", self.account_ref, "--epoch", epoch,
        ]
        if self.mode == "simulator":
            state_file = self._state_file or Path(self._temporary.name) / "ledger.json"
            args += ["--state-file", str(state_file)]
        else:
            args += ["--xt-path", str(self._xt_path)]
        process = subprocess.Popen(
            args, cwd=Path(__file__).resolve().parents[2],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, close_fds=True,
        )
        child = _BridgeSession(process=process, epoch=epoch)
        self._child = child
        child.threads = [
            Thread(target=self._read, args=(child, process.stdout), name="qmt-reader", daemon=True),
            Thread(target=self._write, args=(child, process.stdin), name="qmt-writer", daemon=True),
        ]
        for thread in child.threads:
            thread.start()
        return child

    def _supervise(self) -> None:
        while True:
            child = None
            try:
                with self._condition:
                    if self._closing:
                        return
                    child = self._spawn()
                while True:
                    self._exchange(child, "HEARTBEAT", {}, self._timeout)
                    with self._condition:
                        if self._closing or child.failure:
                            break
                        child.ready = True
                        self._last_heartbeat = monotonic()
                        self._condition.notify_all()
                        if self._condition.wait_for(lambda: self._closing or child.failure, self._interval):
                            break
            except (OSError, BridgeUnavailable, BridgeCommandError, BrokerQueryError) as exc:
                if child is None:
                    with self._condition:
                        self._failure = str(exc)
                else:
                    self._fail(child, str(exc))
            with self._condition:
                if self._closing:
                    return  # close() owns disposal after asking the child to shut down.
            if child is not None and self._detach(child):
                self._dispose(child)
            # Bound restart attempts while a broker or its runtime is unavailable.
            with self._condition:
                if self._condition.wait_for(lambda: self._closing, self._interval):
                    return

    def _read(self, child: _BridgeSession, stdout: BinaryIO) -> None:
        try:
            for line in stdout:
                try:
                    frame = decode(line.decode("utf-8"))
                except (ProtocolError, UnicodeError):
                    logger.warning("Ignoring an invalid QMT bridge frame")
                    continue
                with self._condition:
                    if self._child is not child or child.failure:
                        return
                    if frame["account_ref"] != self.account_ref or frame["session_epoch"] != child.epoch:
                        continue
                    if frame["kind"] == "event":
                        self._events.append(frame)
                        if frame["name"] == "DISCONNECTED" and self.mode == "xt":
                            self._fail(child, "miniQMT disconnected")
                    elif frame["kind"] == "response":
                        pending = child.pending.get(frame["request_id"])
                        if pending is not None and pending[0] == frame["name"] and not pending[1].done():
                            pending[1].set_result(frame["payload"])
        except OSError as exc:
            self._fail(child, f"QMT bridge read failed: {exc}")
        finally:
            self._fail(child, "QMT bridge exited. In-flight command outcomes are unconfirmed.")

    def _write(self, child: _BridgeSession, stdin: BinaryIO) -> None:
        try:
            while (data := child.outgoing.get()) is not None:
                with self._condition:
                    if self._child is not child or child.failure:
                        return
                stdin.write(data)
                stdin.flush()
        except OSError as exc:
            self._fail(child, f"QMT bridge write failed: {exc}")

    def _fail(self, child: _BridgeSession, message: str) -> None:
        with self._condition:
            if self._child is not child or child.failure:
                return
            child.failure = self._failure = message
            for _, future in child.pending.values():
                if not future.done():
                    future.set_exception(BridgeUnavailable(message))
            self._condition.notify_all()

    def _detach(self, child: _BridgeSession) -> bool:
        with self._condition:
            if self._child is not child:
                return False
            self._fail(child, "Bridge session retired")
            self._child = None
            return True

    @staticmethod
    def _dispose(child: _BridgeSession, *, graceful: bool = False) -> None:
        child.outgoing.put(None)
        process = child.process
        if graceful:
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None:
            process.kill()
        process.wait()
        for thread in child.threads:
            thread.join()
        process.stdin.close()
        process.stdout.close()
