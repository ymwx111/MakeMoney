from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr, StringConstraints, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.core.settings_store import get_runtime_settings


ProviderName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
AgentName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]
ModelID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:/@-]{1,128}$")]
Identity = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512, pattern=r"^[^\x00]+$")]
AgentKind = Literal["manager", "worker"]


class ProviderInput(BaseModel):
    name: ProviderName
    type: ProviderName
    protocol: Literal["openai/v1", "original"]
    api_key: Annotated[SecretStr, Field(max_length=16384)] | None = None
    base_url: Annotated[str, StringConstraints(max_length=2048)] | None = None
    model_mapping: dict[ModelID, ModelID] | None = None
    verify_model: ModelID | None = None
    update: bool = False


class VerifyInput(BaseModel):
    model: ModelID


class AgentPatch(BaseModel):
    model: ModelID | None = None
    model_provider: ProviderName | None = None
    runtime: AgentName | None = None
    identity: Identity | None = None
    state: Literal["Running", "Sleeping", "Stopped"] | None = None


class WorkerInput(BaseModel):
    name: AgentName
    identity: Identity
    model: ModelID
    runtime: AgentName
    model_provider: ProviderName | None = None
    soul_text: Annotated[str, StringConstraints(max_length=24000)] | None = None
    bind_makemoney_mcp: bool = False


@dataclass(frozen=True)
class AgentTeamsConfig:
    matrix_url: str = "http://127.0.0.1:18080"
    matrix_host: str = "matrix-local.agentteams.io"
    matrix_user: str = "admin"
    matrix_password: str = field(default="", repr=False)
    manager_matrix_id: str = "@manager:matrix-local.agentteams.io:18080"
    controller_container: str = "agentteams-controller"
    dashboard_url: str = "http://127.0.0.1:13000/"
    higress_console_url: str = "http://127.0.0.1:18001/"
    element_url: str = "http://127.0.0.1:18088/"

    @property
    def configured(self) -> bool:
        return bool(self.matrix_password)


def _env_file() -> Path:
    override = os.environ.get("MAKEMONEY_AGENTTEAMS_ENV_FILE")
    return Path(override).expanduser() if override else Path.home() / "agentteams-manager.env"


def load_agentteams_config() -> AgentTeamsConfig:
    path = _env_file()
    try:
        values = dotenv_values(path, encoding="utf-8-sig", interpolate=False) if path.is_file() else {}
    except (OSError, UnicodeError):
        values = {}

    def setting(name: str, default: str) -> str:
        return os.environ.get(name, values.get(name) or default)

    port = setting("AGENTTEAMS_PORT_GATEWAY", "18080")
    host = setting("MAKEMONEY_AGENTTEAMS_MATRIX_HOST", setting("AGENTTEAMS_MATRIX_DOMAIN", "matrix-local.agentteams.io"))
    server_name = host if re.search(r":\d+$", host) else f"{host}:{port}"
    return AgentTeamsConfig(
        matrix_url=setting("MAKEMONEY_AGENTTEAMS_MATRIX_URL", f"http://127.0.0.1:{port}"),
        matrix_host=host,
        matrix_user=setting("MAKEMONEY_AGENTTEAMS_ADMIN_USER", setting("AGENTTEAMS_ADMIN_USER", "admin")),
        matrix_password=setting("MAKEMONEY_AGENTTEAMS_ADMIN_PASSWORD", setting("AGENTTEAMS_ADMIN_PASSWORD", "")),
        manager_matrix_id=setting("MAKEMONEY_AGENTTEAMS_MANAGER_ID", f"@manager:{server_name}"),
        controller_container=setting("MAKEMONEY_AGENTTEAMS_CONTROLLER_CONTAINER", "agentteams-controller"),
        dashboard_url=f"http://127.0.0.1:{setting('AGENTTEAMS_PORT_DASHBOARD', '13000')}/",
        higress_console_url=f"http://127.0.0.1:{setting('AGENTTEAMS_PORT_CONSOLE', '18001')}/",
        element_url=f"http://127.0.0.1:{setting('AGENTTEAMS_PORT_ELEMENT_WEB', '18088')}/",
    )


def is_agentteams_primary_enabled(db: Session | None = None) -> bool:
    override = os.environ.get("MAKEMONEY_AGENTTEAMS_PRIMARY", "").strip().lower()
    if override in {"1", "true", "0", "false"}:
        return override in {"1", "true"}
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    enabled = db is None or get_runtime_settings(db)["agentteams_enabled"]
    return enabled and (load_agentteams_config().configured or _env_file().is_file())


class AgentTeamsUnavailable(RuntimeError):
    pass


class AgentTeamsInputError(ValueError):
    pass


# The script is constant. The generated path and CLI arguments are positional parameters.
# cat receives the secret over stdin. Close stdin for agt and delete the file on exit.
_WITH_STDIN_FILE = """
set -euC
umask 077
file=$1
shift
trap 'rm -f -- "$file"' EXIT
trap 'exit 1' HUP INT TERM
cat > "$file"
"$@" </dev/null
"""


async def run_agt(
    args: list[str], *, json_file_payload: dict | None = None, file_flag_index: int | None = None,
    soul_text: str | None = None, timeout: float = 30.0,
) -> tuple[int, str, str]:
    cfg = load_agentteams_config()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", cfg.controller_container):
        return 127, "", ""
    argv = ["docker", "exec", "-i", cfg.controller_container]
    command = ["agt", *args]
    stdin = None
    if json_file_payload is not None or soul_text is not None:
        if json_file_payload is not None and soul_text is not None:
            raise ValueError("仅支持一种 AgentTeams 文件输入。")
        if json_file_payload is not None:
            path = f"/tmp/mm-agt-{uuid4().hex}.json"
            stdin = json.dumps(json_file_payload, ensure_ascii=False).encode("utf-8")
            flag = "-f"
        else:
            path = f"/tmp/mm-soul-{uuid4().hex}.md"
            stdin = soul_text.encode("utf-8")
            flag = "--soul-file"
        index = len(command) if file_flag_index is None else file_flag_index + 1
        command[index:index] = [flag, path]
        argv.extend(["sh", "-c", _WITH_STDIN_FILE, "mm-agt", path])
    argv.extend(command)
    if sys.platform == "win32" and isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop):
        # Uvicorn's Windows reload loop cannot launch async subprocesses.
        def run_on_proactor():
            with asyncio.Runner(loop_factory=asyncio.ProactorEventLoop) as runner:
                return runner.run(_run_process(argv, stdin, timeout))

        return await asyncio.to_thread(run_on_proactor)
    return await _run_process(argv, stdin, timeout)


async def _run_process(argv: list[str], stdin: bytes | None, timeout: float) -> tuple[int, str, str]:
    try:
        process = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
    except OSError:
        return 127, "", ""
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(stdin), timeout)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        return 124, "", ""
    return process.returncode, stdout.decode("utf-8", errors="replace"), stderr.decode("utf-8", errors="replace")


def _validate(schema, payload):
    try:
        return TypeAdapter(schema).validate_python(payload)
    except ValidationError:
        raise AgentTeamsInputError("请检查名称、模型 ID 和其他必填配置。") from None


async def _agt(args: list[str], **kwargs) -> str:
    code, output, _ = await run_agt(args, **kwargs)
    if code:
        raise AgentTeamsUnavailable("AgentTeams 命令执行失败。请检查 Docker、控制器和网关配置。")
    return output


def _json(output: str) -> Any:
    # Gateway commands can surround their JSON with CLI status lines.
    offset = 0
    for line in output.splitlines(keepends=True):
        candidate = line.lstrip()
        if candidate.startswith(("[", "{")):
            try:
                return json.JSONDecoder().raw_decode(output, offset + len(line) - len(candidate))[0]
            except ValueError:
                pass
        offset += len(line)
    return None


def _rows(output: str, keys: tuple[str, ...]) -> list[dict]:
    payload = _json(output)
    if isinstance(payload, dict) and "data" in payload:
        payload = payload["data"]
    if isinstance(payload, dict):
        payload = next((payload[key] for key in keys if key in payload), [])
    if not isinstance(payload, list):
        return []
    return [row for row in payload if isinstance(row, dict)]


def _public_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            return ""
        return urlunsplit((parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, "", ""))
    except ValueError:
        return ""


def _agent(row: dict) -> dict:
    phase = row.get("phase")
    ready = bool(row.get("ready")) or (phase == "Running" and row.get("containerState") == "running")
    return {
        "name": row.get("name"), "ready": ready, "phase": phase, "model": row.get("model"),
        "model_provider": row.get("modelProvider") or row.get("model_provider"),
        "runtime": row.get("runtime"), "matrix_user_id": row.get("matrixUserId") or row.get("matrixUserID")
        or row.get("matrix_user_id"),
    }


def _names(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    names = [item.get("name") if isinstance(item, dict) else item for item in value]
    return [name for name in names if isinstance(name, str)]


def _provider(row: dict) -> dict:
    raw = row.get("rawConfigs")
    raw = raw if isinstance(raw, dict) else {}
    tokens = row.get("tokens")
    count = row.get("tokenCount", row.get("token_count"))
    mapping = raw.get("modelMapping") or row.get("modelMapping") or row.get("model_mapping")
    return {
        "name": row.get("name"), "type": row.get("type"), "protocol": row.get("protocol"),
        "base_url": _public_url(raw.get("openaiCustomUrl") or row.get("baseUrl") or row.get("base_url")),
        "token_count": count if isinstance(count, int) else len(tokens) if isinstance(tokens, list) else 0,
        "model_mapping": {key: value for key, value in mapping.items() if isinstance(value, str)} if isinstance(mapping, dict) else {},
    }


def _mcp(row: dict) -> dict:
    workers = row.get("authorizedWorkers", row.get("authorized_workers", []))
    return {
        "name": row.get("name"), "gateway_state": row.get("gatewayState") or row.get("gateway_state"),
        "transport": row.get("transport"), "authorized_workers": _names(workers),
        "tool_count": row.get("toolCount", row.get("tool_count", len(row.get("tools") or []))),
        "url": _public_url(row.get("url")),
    }


async def get_cluster_status(db: Session | None = None) -> dict[str, Any]:
    cfg = load_agentteams_config()
    primary = is_agentteams_primary_enabled(db)
    if db is not None:
        db.rollback()

    async def matrix_ready() -> bool:
        try:
            async with httpx.AsyncClient(
                base_url=cfg.matrix_url, headers={"Host": cfg.matrix_host}, trust_env=False, timeout=5.0,
            ) as client:
                return (await client.get("/_matrix/client/versions")).is_success
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            return False

    results = await asyncio.gather(
        run_agt(["get", "managers", "-o", "json"], timeout=6.0),
        run_agt(["get", "workers", "-o", "json"], timeout=6.0),
        run_agt(["gateway", "models", "list"], timeout=6.0),
        run_agt(["gateway", "mcps", "list"], timeout=6.0),
        matrix_ready(),
    )
    managers, workers, providers, mcps, matrix = results
    agent_rows = _rows(managers[1], ("managers", "items")) if not managers[0] else []
    manager = next((row for row in agent_rows if row.get("name") == "default"), agent_rows[0] if agent_rows else None)
    connected = bool(matrix and manager and not workers[0])
    gateway_ready = not (providers[0] or mcps[0])
    return {
        "connected": connected, "matrix_ready": matrix, "primary_enabled": primary,
        "error": ("请检查 Docker、AgentTeams 控制器和 Matrix 服务。" if not connected else
                  "无法读取 Higress 网关配置，请检查网关服务。" if not gateway_ready else None),
        "dashboard_url": _public_url(cfg.dashboard_url), "higress_console_url": _public_url(cfg.higress_console_url),
        "element_url": _public_url(cfg.element_url), "manager": _agent(manager) if manager else None,
        "workers": [
            {**_agent(row), "identity": row.get("identity"), "agent_status": row.get("agentStatus") or row.get("agent_status"),
             "mcp_servers": _names(row.get("mcpServers") or row.get("mcp_servers"))}
            for row in _rows(workers[1], ("workers", "items")) if not workers[0]
        ],
        "providers": [_provider(row) for row in _rows(providers[1], ("providers", "models", "items")) if not providers[0]],
        "mcps": [_mcp(row) for row in _rows(mcps[1], ("mcps", "servers", "items")) if not mcps[0]],
    }


async def save_provider(payload: dict) -> dict:
    settings = _validate(ProviderInput, payload)
    spec: dict[str, Any] = {"name": settings.name, "type": settings.type, "protocol": settings.protocol}
    if settings.api_key and (key := settings.api_key.get_secret_value()):
        spec["tokens"] = [key]
    raw: dict[str, Any] = {}
    if settings.base_url:
        if _public_url(settings.base_url) != settings.base_url:
            raise AgentTeamsInputError("服务地址须为 HTTP 或 HTTPS URL，且不能包含凭据、查询参数或片段。")
        raw["openaiCustomUrl"] = settings.base_url
    if settings.model_mapping:
        raw["modelMapping"] = settings.model_mapping
    if raw:
        spec["rawConfigs"] = raw
    args = ["gateway", "models", "save"]
    if settings.update:
        args.append("--update")
    await _agt(args, json_file_payload=spec)
    result: dict[str, Any] = {"ok": True, "name": settings.name}
    if settings.verify_model:
        try:
            result["verification"] = await verify_provider(settings.name, settings.verify_model)
        except AgentTeamsUnavailable:
            result["verification"] = {"ok": False, "message": "服务商已保存，模型验证失败。"}
    return result


async def verify_provider(name: str, model: str) -> dict:
    name = _validate(ProviderName, name)
    model = _validate(ModelID, model)
    code, output, _ = await run_agt(["gateway", "models", "verify", name, "--model", model])
    parsed = _json(output)
    success = parsed.get("success", parsed.get("ok")) if isinstance(parsed, dict) else None
    if (code and success is not False) or not isinstance(success, bool):
        raise AgentTeamsUnavailable("无法验证模型。请检查 Docker、AgentTeams 控制器和网关配置。")
    ok = not code and success
    return {"ok": ok, "message": "模型验证通过。" if ok else "模型验证失败，请检查服务商与模型配置。"}


async def _bind_model(worker: str, provider: str, model: str) -> None:
    await _agt(["gateway", "models", "bind", "--worker", worker, "--provider", provider, "--model", model])


async def update_agent(kind: AgentKind, name: str, patch: dict) -> dict:
    name = _validate(AgentName, name)
    fields = _validate(AgentPatch, patch)
    if kind not in {"manager", "worker"}:
        raise AgentTeamsInputError("智能体类型无效。")
    if kind == "manager" and (fields.identity is not None or fields.state is not None):
        raise AgentTeamsInputError("经理支持更新模型、服务商和运行时。")
    if kind == "worker" and fields.model_provider and not fields.model:
        raise AgentTeamsInputError("修改 Worker 的模型服务商时须指定模型 ID。")
    bind = kind == "worker" and bool(fields.model_provider and fields.model)
    args = [("runtime", fields.runtime)]
    if kind == "manager":
        args = [("model", fields.model), ("model-provider", fields.model_provider), *args]
    else:
        args = [("model", None if bind else fields.model), *args, ("identity", fields.identity), ("state", fields.state)]
    flags = [part for flag, value in args if value is not None for part in (f"--{flag}", value)]
    if not flags and not bind:
        raise AgentTeamsInputError("请指定要更新的智能体配置。")
    if bind:
        await _bind_model(name, fields.model_provider, fields.model)
    if flags:
        await _agt(["update", kind, "--name", name, *flags])
    return {"ok": True, "name": name}


async def create_worker(payload: dict) -> dict:
    worker = _validate(WorkerInput, payload)
    args = [
        "create", "worker", "--name", worker.name, "--identity", worker.identity, "--model", worker.model,
        "--runtime", worker.runtime, "--no-wait",
    ]
    kwargs = {"soul_text": worker.soul_text, "file_flag_index": len(args) - 1} if worker.soul_text else {}
    await _agt(args, **kwargs)
    notes = []
    if worker.model_provider:
        try:
            await _bind_model(worker.name, worker.model_provider, worker.model)
        except AgentTeamsUnavailable:
            notes.append("模型绑定未完成。Worker 启动后可在智能体列表重新应用模型。")
    if worker.bind_makemoney_mcp:
        try:
            await _agt(["gateway", "mcps", "bind", "makemoney", "--worker", worker.name])
        except AgentTeamsUnavailable:
            notes.append("MakeMoney MCP 绑定未完成。请在 AgentTeams 控制台检查 Worker 和网关状态。")
    return {"ok": True, "name": worker.name, "notes": notes}

