from __future__ import annotations

import asyncio
import json
import re
import sys
from contextlib import aclosing
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import team_routes
from app.core import database
from app.core.config import settings
from app.core.runtime_guard import get_local_session_token
from app.core.settings_store import update_runtime_settings
from app.main import app
from app.mcp.artifact_bus import artifact_bus
from app.models.entities import AgentTeamsSessionRoom, TeamMessage, TeamSession
from app.team import agentteams_bridge as bridge, agentteams_control as control


AsyncClient = httpx.AsyncClient
ROOM = "!workbench:matrix.test"
MATRIX_HOST = "matrix.test"
MANAGER = "@manager:matrix.test:18080"
ADMIN = "@admin:matrix.test:18080"
TOKEN = {"X-MakeMoney-Token": get_local_session_token()}


@pytest.fixture
def db_session(tmp_path, monkeypatch):
    engine = database.create_database_engine(f"sqlite:///{(tmp_path / 'agentteams.db').as_posix()}")
    database.Base.metadata.create_all(engine)
    with Session(engine) as db:
        session = TeamSession()
        db.add(session)
        db.flush()
        session_id = session.id
        db.commit()

    def get_db():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, database.get_db, get_db)
    yield engine, session_id
    engine.dispose()


@pytest.fixture
def matrix_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_PRIMARY", "1")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_ENV_FILE", str(tmp_path / "absent.env"))
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_MATRIX_URL", "http://127.0.0.1:18080")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_MATRIX_HOST", MATRIX_HOST)
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_ADMIN_USER", "admin")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_ADMIN_PASSWORD", "matrix-password-private")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_MANAGER_ID", MANAGER)
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_CHAT_TIMEOUT", "3")
    monkeypatch.setattr(bridge, "_LOGIN", None)


def use_matrix(monkeypatch, handler):
    def new_client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["headers"]["Host"] == MATRIX_HOST

        async def check(request):
            assert request.headers["Host"] == MATRIX_HOST
            return await handler(request)

        return AsyncClient(**kwargs, transport=httpx.MockTransport(check))

    monkeypatch.setattr(httpx, "AsyncClient", new_client)


def parse_sse(response):
    assert response.status_code == 200
    return [
        (event.removeprefix("event: "), json.loads(data.removeprefix("data: ")))
        for frame in response.text.strip().split("\n\n")
        if frame
        for event, data in [frame.split("\n", 1)]
    ]


def test_migration_persists_mapping_and_cascades():
    engine = database.create_database_engine("sqlite://")
    try:
        config = database._alembic_config()
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0007_today_ack")
            connection.exec_driver_sql(
                "INSERT INTO team_sessions (id, title, created_at, updated_at) "
                "VALUES (20, 'Existing research', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
            command.upgrade(config, "0008_agentteams_rooms")
            assert connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one() == "0008_agentteams_rooms"
            connection.exec_driver_sql("INSERT INTO agentteams_session_rooms (session_id, matrix_room_id) VALUES (20, ?)", (ROOM,))
            since, modified = connection.exec_driver_sql(
                "SELECT matrix_since, updated_at FROM agentteams_session_rooms WHERE session_id = 20"
            ).one()
            assert since == "" and modified
            connection.exec_driver_sql("DELETE FROM team_sessions WHERE id = 20")
            assert connection.exec_driver_sql("SELECT COUNT(*) FROM agentteams_session_rooms").scalar_one() == 0
            command.downgrade(config, "0007_today_ack")
            assert connection.exec_driver_sql("PRAGMA table_info(agentteams_session_rooms)").all() == []
    finally:
        engine.dispose()


def test_config_and_primary_precedence(monkeypatch, tmp_path, db_session):
    for name in (
        "PRIMARY", "MATRIX_URL", "MATRIX_HOST", "ADMIN_USER", "ADMIN_PASSWORD", "MANAGER_ID", "CONTROLLER_CONTAINER",
    ):
        monkeypatch.delenv(f"MAKEMONEY_AGENTTEAMS_{name}", raising=False)
    for name in ("ADMIN_USER", "ADMIN_PASSWORD", "MATRIX_DOMAIN", "PORT_GATEWAY", "PORT_DASHBOARD", "PORT_CONSOLE", "PORT_ELEMENT_WEB"):
        monkeypatch.delenv(f"AGENTTEAMS_{name}", raising=False)
    env_file = tmp_path / "agentteams-manager.env"
    env_file.write_text(
        "AGENTTEAMS_ADMIN_PASSWORD='file#pass=word'\nAGENTTEAMS_ADMIN_USER=file-admin\n"
        "AGENTTEAMS_MATRIX_DOMAIN=matrix.file:28080\nAGENTTEAMS_PORT_GATEWAY=28080\nAGENTTEAMS_PORT_DASHBOARD=23000\n"
        "AGENTTEAMS_PORT_CONSOLE=28001\nAGENTTEAMS_PORT_ELEMENT_WEB=28088\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_ENV_FILE", str(env_file))
    cfg = control.load_agentteams_config()
    assert cfg.configured and cfg.matrix_password == "file#pass=word"
    assert cfg.matrix_user == "file-admin"
    assert cfg.matrix_host == "matrix.file:28080" and cfg.manager_matrix_id == "@manager:matrix.file:28080"
    assert cfg.matrix_url == "http://127.0.0.1:28080"
    assert cfg.dashboard_url == "http://127.0.0.1:23000/"
    assert cfg.higress_console_url == "http://127.0.0.1:28001/" and cfg.element_url == "http://127.0.0.1:28088/"
    assert "file#pass" not in repr(cfg)

    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_MATRIX_URL", "http://127.0.0.1:38080")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_MATRIX_HOST", "matrix.override")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_ADMIN_USER", "override-admin")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_ADMIN_PASSWORD", "override-password")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_MANAGER_ID", "@custom:matrix.override")
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_CONTROLLER_CONTAINER", "my-controller")
    cfg = control.load_agentteams_config()
    assert (cfg.matrix_url, cfg.matrix_host) == ("http://127.0.0.1:38080", "matrix.override")
    assert (cfg.matrix_user, cfg.matrix_password) == ("override-admin", "override-password")
    assert (cfg.manager_matrix_id, cfg.controller_container) == ("@custom:matrix.override", "my-controller")

    assert "PYTEST_CURRENT_TEST" in bridge.os.environ and not control.is_agentteams_primary_enabled()
    engine, _ = db_session
    with Session(engine) as db:
        update_runtime_settings(db, {"agentteams_enabled": False})
        for explicit in ("1", "true"):
            monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_PRIMARY", explicit)
            assert control.is_agentteams_primary_enabled(db)
        for explicit in ("0", "false"):
            monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_PRIMARY", explicit)
            assert not control.is_agentteams_primary_enabled(db)
        monkeypatch.delenv("MAKEMONEY_AGENTTEAMS_PRIMARY")
        monkeypatch.delenv("PYTEST_CURRENT_TEST")
        assert not control.is_agentteams_primary_enabled(db)
        update_runtime_settings(db, {"agentteams_enabled": True})
        assert control.is_agentteams_primary_enabled(db)
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_ENV_FILE", str(tmp_path / "missing"))
    assert control.is_agentteams_primary_enabled()  # Explicit credentials alone suffice.
    monkeypatch.delenv("MAKEMONEY_AGENTTEAMS_ADMIN_PASSWORD")
    assert not control.is_agentteams_primary_enabled()


def test_status_normalizes_controller_payload_and_omits_secrets(monkeypatch, matrix_env, db_session):
    responses = {
        ("get", "managers", "-o", "json"): {"managers": [
            {"name": "default", "ready": True, "phase": "Running", "model": "qwen-plus", "runtime": "qwenpaw",
             "matrixUserID": MANAGER, "env": {"secret": "matrix-password-private"}},
        ]},
        ("get", "workers", "-o", "json"): [
            {"name": "market-analyst", "phase": "Running", "containerState": "running", "agentStatus": "idle",
             "modelProvider": "deepseek", "mcpServers": [{"name": "makemoney", "authorization": "mcp-private"}]},
        ],
        ("gateway", "models", "list"): [{"name": "deepseek", "type": "deepseek", "protocol": "openai/v1",
                                       "tokens": ["provider-secret"], "rawConfigs": {
                                           "openaiCustomUrl": "https://user:url-private@api.example.com/v1?token=provider-secret",
                                           "modelMapping": {"chat": "deepseek-chat"}, "apiTokens": ["duplicate-value"],
                                       }}],
        ("gateway", "mcps", "list"): [{"name": "makemoney", "gatewayState": "configured", "transport": "streaminghttp",
                                     "authorizedWorkers": ["market-analyst"], "toolCount": 11,
                                     "url": "http://api.local/mcp?token=mcp-private", "probe": {"key": "probe-private"}}],
    }
    called = set()

    async def run(args, **_):
        called.add(tuple(args))
        return 0, json.dumps(responses[tuple(args)]), "stderr-secret"

    async def handle(request):
        assert request.url.path == "/_matrix/client/versions"
        return httpx.Response(200, json={"versions": ["v1.11"]})

    monkeypatch.setattr(control, "run_agt", run)
    use_matrix(monkeypatch, handle)
    response = TestClient(app, base_url="http://localhost").get("/api/agentteams/status")
    assert response.status_code == 200 and called == set(responses)
    status = response.json()
    assert status["connected"] and status["matrix_ready"] and status["primary_enabled"]
    assert status["manager"]["model_provider"] is None and status["manager"]["matrix_user_id"] == MANAGER
    assert status["workers"][0]["ready"] and status["workers"][0]["mcp_servers"] == ["makemoney"]
    assert status["providers"] == [{
        "name": "deepseek", "type": "deepseek", "protocol": "openai/v1",
        "base_url": "https://api.example.com/v1", "token_count": 1, "model_mapping": {"chat": "deepseek-chat"},
    }]
    assert status["mcps"][0]["tool_count"] == 11 and status["mcps"][0]["url"] == "http://api.local/mcp"
    for secret in ("password-private", "provider-secret", "url-private", "duplicate-value", "mcp-private", "probe-private", "stderr-secret"):
        assert secret not in response.text


def test_management_api_uses_exact_agt_arguments_and_stdin(monkeypatch, matrix_env):
    monkeypatch.setattr(settings, "enforce_session_token", True)
    monkeypatch.setenv("MAKEMONEY_AGENTTEAMS_CONTROLLER_CONTAINER", "agentteams-controller")
    commands = []

    async def launch(*argv, **pipes):
        assert pipes == {"stdin": asyncio.subprocess.PIPE, "stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.PIPE}

        class Process:
            returncode = 0

            async def communicate(self, stdin):
                commands.append((list(argv), stdin))
                command_index = argv.index("agt")
                if argv[command_index + 1:command_index + 4] == ("gateway", "models", "verify"):
                    return b'{"success":true,"message":"provider-key-must-stay-private"}', b"private-stderr"
                return b"{}", b"private-stderr"

        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    client = TestClient(app, base_url="http://localhost")
    provider = {
        "name": "model_api", "type": "openai", "protocol": "openai/v1", "api_key": "provider-key-must-stay-private",
        "base_url": "https://example.com/v1", "model_mapping": {"chat": "deepseek-chat"}, "verify_model": "chat", "update": True,
    }
    calls = [
        ("POST", "/providers", provider),
        ("PATCH", "/agents/manager/default", {"model": "chat", "model_provider": "model_api", "runtime": "qwenpaw"}),
        ("PATCH", "/agents/worker/market-analyst", {
            "model": "deepseek-chat", "model_provider": "model_api", "runtime": "qwenpaw",
            "identity": "行情与统计", "state": "Running",
        }),
        ("POST", "/workers", {
            "name": "custom-worker", "model": "chat", "model_provider": "model_api", "identity": "量化顾问",
            "runtime": "qwenpaw", "soul_text": "$(keep this literal)\n研究指令", "bind_makemoney_mcp": True,
        }),
        ("POST", "/providers/model_api/verify", {"model": "deepseek-chat"}),
    ]
    for method, url, body in calls:
        assert client.request(method, "/api/agentteams" + url, json=body).status_code == 403
        response = client.request(method, "/api/agentteams" + url, json=body, headers=TOKEN)
        assert response.status_code == 200, response.text
        assert "provider-key" not in response.text and "private-stderr" not in response.text

    for argv, _ in commands:
        assert argv[:4] == ["docker", "exec", "-i", "agentteams-controller"]
        assert "provider-key" not in " ".join(argv) and "$(keep this literal)" not in " ".join(argv)
    provider_path = commands[0][0][-1]
    soul_path = commands[5][0][-2]
    assert re.fullmatch(r"/tmp/mm-agt-[a-f0-9]{32}\.json", provider_path)
    assert re.fullmatch(r"/tmp/mm-soul-[a-f0-9]{32}\.md", soul_path)
    for (argv, _), path in [(commands[0], provider_path), (commands[5], soul_path)]:
        script = argv[6]
        assert argv[4:6] == ["sh", "-c"] and argv[8] == path
        assert "umask 077" in script and 'rm -f -- "$file"' in script
    assert json.loads(commands[0][1]) == {
        "name": "model_api", "type": "openai", "protocol": "openai/v1", "tokens": ["provider-key-must-stay-private"],
        "rawConfigs": {"openaiCustomUrl": "https://example.com/v1", "modelMapping": {"chat": "deepseek-chat"}},
    }
    assert commands[5][1].decode() == calls[3][2]["soul_text"]
    assert [argv[argv.index("agt") + 1:] for argv, _ in commands] == [
        ["gateway", "models", "save", "--update", "-f", provider_path],
        ["gateway", "models", "verify", "model_api", "--model", "chat"],
        ["update", "manager", "--name", "default", "--model", "chat", "--model-provider", "model_api", "--runtime", "qwenpaw"],
        ["gateway", "models", "bind", "--worker", "market-analyst", "--provider", "model_api", "--model", "deepseek-chat"],
        ["update", "worker", "--name", "market-analyst", "--runtime", "qwenpaw", "--identity", "行情与统计", "--state", "Running"],
        ["create", "worker", "--name", "custom-worker", "--identity", "量化顾问", "--model", "chat", "--runtime", "qwenpaw",
         "--soul-file", soul_path, "--no-wait"],
        ["gateway", "models", "bind", "--worker", "custom-worker", "--provider", "model_api", "--model", "chat"],
        ["gateway", "mcps", "bind", "makemoney", "--worker", "custom-worker"],
        ["gateway", "models", "verify", "model_api", "--model", "deepseek-chat"],
    ]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows reload uses a Selector loop")
def test_agt_process_uses_proactor_under_windows_reload(monkeypatch):
    async def launch(*argv, **kwargs):
        assert isinstance(asyncio.get_running_loop(), asyncio.ProactorEventLoop)
        assert argv[-4:] == ("agt", "get", "managers", "--help")

        class Process:
            returncode = 0

            async def communicate(self, stdin):
                return b"help", b""

        return Process()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        assert runner.run(control.run_agt(["get", "managers", "--help"])) == (0, "help", "")


@pytest.mark.parametrize(("method", "url", "payload"), [
    ("POST", "/providers", {"name": "bad;echo", "type": "openai", "protocol": "openai/v1"}),
    ("POST", "/providers", {"name": "ok", "type": "bad;echo", "protocol": "openai/v1"}),
    ("POST", "/providers", {"name": "ok", "type": "openai", "protocol": "openai;echo"}),
    ("POST", "/providers", {"name": "ok", "type": "openai", "protocol": "openai/v1", "base_url": "https://secret:password@example.com"}),
    ("POST", "/providers/bad%3Becho/verify", {"model": "chat"}),
    ("PATCH", "/agents/worker/bad%3Becho", {"model": "chat"}),
    ("PATCH", "/agents/manager/default", {"model": "$(echo)"}),
    ("POST", "/workers", {"name": "Bad&name", "identity": "test", "model": "chat", "runtime": "qwenpaw"}),
    ("POST", "/workers", {"name": "valid-name", "identity": "bad\0text", "model": "chat", "runtime": "qwenpaw"}),
])
def test_invalid_cli_inputs_are_rejected_before_invocation(monkeypatch, method, url, payload):
    async def unexpected(*args, **kwargs):
        pytest.fail("Invalid request reached agt")

    monkeypatch.setattr(control, "run_agt", unexpected)
    response = TestClient(app, base_url="http://localhost").request(
        method, "/api/agentteams" + url, headers=TOKEN, json={**payload, "api_key": "key-that-must-not-echo"},
    )
    assert response.status_code == 422 and "key-that-must-not-echo" not in response.text


def test_management_errors_and_partial_worker_creation_are_clear(monkeypatch):
    calls = []

    async def run(args, **kwargs):
        calls.append(args)
        if args[-1] == "unavailable-model":
            return 1, '{"success": false, "message": "gateway-secret"}', "docker-stderr"
        return (0 if args[:2] == ["create", "worker"] else 1), "gateway-secret", "docker-stderr"

    monkeypatch.setattr(control, "run_agt", run)
    client = TestClient(app, base_url="http://localhost")
    failed = client.post("/api/agentteams/providers/test/verify", json={"model": "chat"}, headers=TOKEN)
    assert failed.status_code == 503 and "Docker" in failed.json()["detail"] and "gateway-secret" not in failed.text
    rejected = client.post("/api/agentteams/providers/test/verify", json={"model": "unavailable-model"}, headers=TOKEN)
    assert rejected.status_code == 200 and rejected.json()["ok"] is False and "gateway-secret" not in rejected.text
    created = client.post("/api/agentteams/workers", headers=TOKEN, json={
        "name": "new-worker", "identity": "研究", "model": "chat", "model_provider": "test",
        "runtime": "qwenpaw", "bind_makemoney_mcp": True,
    })
    assert created.status_code == 200 and len(created.json()["notes"]) == 2
    assert calls[-1] == ["gateway", "mcps", "bind", "makemoney", "--worker", "new-worker"]


def matrix_event(event_id, content, *, event_type="m.room.message", sender=MANAGER):
    return {"type": event_type, "sender": sender, "event_id": event_id, "content": content}


def matrix_sync(cursor, *events):
    return httpx.Response(200, json={
        "next_batch": cursor, "rooms": {"join": {ROOM: {"timeline": {"events": list(events)}}}},
    })


def execution(run_id, state):
    return matrix_event(f"${state}", {"msgtype": "m.notice", "com.agentteams.execution": {"run_id": run_id, "status": state}})


def test_tool_labels_support_native_and_shell_mcp_calls():
    blocks = [
        {"type": "tool_call", "tool_name": "makemoney__get_daily_bars_and_stats"},
        {"type": "tool_call", "tool_name": "makemoney__compare_stocks"},
        {"type": "tool_call", "tool_name": "exec", "arguments": {"command": "mcporter call mcp-makemoney.compare_stocks"}},
    ]
    assert list(bridge._tool_labels(blocks)) == [
        ("get_daily_bars_and_stats", "日线与区间统计"), ("compare_stocks", "证券对比"), ("compare_stocks", "证券对比"),
    ]


def test_two_turn_matrix_chat_with_real_sse_canvas_and_replay(monkeypatch, matrix_env, db_session):
    engine, session_id = db_session
    joins = logins = 0
    sent = []
    cursor_reads = []
    canvas_received = asyncio.Event()
    midturn_frames = []

    async def handle(request):
        nonlocal joins, logins
        path = request.url.path.removeprefix("/_matrix/client/v3")
        if path == "/login":
            logins += 1
            assert json.loads(request.content)["password"] == "matrix-password-private"
            return httpx.Response(200, json={"user_id": ADMIN, "access_token": f"matrix-key-{logins}"})
        assert request.headers["Authorization"] == f"Bearer matrix-key-{logins}"
        if path == "/createRoom":
            assert not sent
            assert json.loads(request.content) == {
                "preset": "trusted_private_chat", "is_direct": True, "invite": [MANAGER], "name": f"MakeMoney #{session_id}",
            }
            return httpx.Response(200, json={"room_id": ROOM})
        if path == f"/rooms/{ROOM}/joined_members":
            joins += 1
            return httpx.Response(200, json={"joined": {MANAGER: {}} if joins == 2 else {ADMIN: {}}})
        if path.startswith(f"/rooms/{ROOM}/send/m.room.message/"):
            assert request.method == "PUT"
            if sent and logins == 1:
                return httpx.Response(401, json={"errcode": "M_UNKNOWN_TOKEN"})
            turn = artifact_bus.get_turn_context(session_id)
            assert turn and turn.turn_id and turn.account_id == 19
            sent.append((turn.turn_id, json.loads(request.content)))
            return httpx.Response(200, json={"event_id": f"$turn-{len(sent)}"})
        assert path == "/sync"
        since = request.url.params.get("since")
        cursor_reads.append(since)
        if since is None:
            assert request.url.params["timeout"] == "0"
            return matrix_sync("initial")
        if since == "initial":
            return matrix_sync("progress", execution("$turn-1", "running"), matrix_event("$tool", {
                "msgtype": "m.text", "org.agentteams.progress_only": True, "body": "工具调试过程",
                "org.agentteams.run.blocks": [{
                    "type": "tool_call", "tool_name": "makemoney__get_daily_bars_and_stats",
                }],
            }))
        if since == "progress":
            overlapping_rerun, rerun_queue = artifact_bus.register_stream(session_id, turn_id=999, account_id=20)
            try:
                artifact = await asyncio.to_thread(
                    artifact_bus.publish_research_artifact, None, {"kind": "intraday", "title": "分时走势"},
                    tool_name="get_intraday_chart", db_bind=engine,
                )
                assert artifact["payload"]["turn_id"] == sent[0][0]
                await asyncio.wait_for(canvas_received.wait(), 2)
                assert rerun_queue.empty()
            finally:
                artifact_bus.unregister_stream(session_id, overlapping_rerun)
            return matrix_sync(
                "after-first",
                matrix_event("$receipt", {"m.relates_to": {"event_id": "$turn-1"}, "status": "completed"},
                             event_type="com.agentteams.session_receipt"),
                matrix_event("$reply", {"msgtype": "m.text", "body": "修改前"}),
                matrix_event("$edit", {
                    "msgtype": "m.text", "body": "* 修改后的回复",
                    "m.relates_to": {"rel_type": "m.replace", "event_id": "$reply"},
                    "m.new_content": {"msgtype": "m.text", "body": "> <@admin:matrix.test> 用户问题\n\n第一轮分析。"},
                }),
                matrix_event("$echo", {"msgtype": "m.text", "body": "管理员回声"}, sender=ADMIN),
                execution("$turn-1", "completed"),
            )
        if since == "after-first":
            return matrix_sync("second-progress", matrix_event("$old-unmarked", {"msgtype": "m.text", "body": "上轮旧消息"}),
                               matrix_event("$turn-2", {"msgtype": "m.text", "body": "接着比较"}, sender=ADMIN),
                               execution("$turn-1", "failed"), matrix_event("$stale", {
                "msgtype": "m.text", "body": "上轮残留", "org.agentteams.run_id": "$turn-1",
            }), matrix_event("$second-tool", {
                "msgtype": "m.notice", "org.agentteams.run": {"run_id": "$turn-2", "blocks": [
                    {"type": "tool_call", "tool_name": "makemoney__compare_stocks"},
                ]},
            }))
        assert since == "second-progress"
        return matrix_sync("after-second", matrix_event("$second", {"msgtype": "m.text", "body": "第二轮继续比较。"}),
                           execution("$turn-2", "completed"))

    async def observe(scope, receive, send):
        async def send_checked(message):
            body = message.get("body", b"")
            if body.startswith(b"event: artifact\n"):
                midturn_frames.append(body)
                canvas_received.set()
            await send(message)

        await app(scope, receive, send_checked)

    async def exercise():
        async with AsyncClient(transport=httpx.ASGITransport(app=observe), base_url="http://localhost", trust_env=False) as client:
            route = f"/api/team/sessions/{session_id}/chat"
            first = {
                "workspace": True, "message": "@行情分析师 看一下这只股票", "account_id": 19, "focus_symbol": "600519",
                "focus_days": 30, "focus_range": {"start_date": "2026-11-01", "end_date": "2026-12-01"},
                "artifact_id": 7, "chart_context": {"date": "2026-11-20"}, "client_request_id": "research-first",
            }
            response = await client.post(route, json=first)
            initial = parse_sse(response)
            assert [event for event, _ in initial] == ["message", "status", "status", "status", "artifact", "message", "done"]
            assert initial[0][1]["content"] == first["message"]
            assert initial[3][1]["message"] == "正在调用日线与区间统计工具…"
            assert initial[4][1]["payload"]["turn_id"] == initial[0][1]["id"]
            assert initial[5][1]["content"] == "第一轮分析。"
            assert initial[5][1]["tool_calls"] == [{
                "turn_id": initial[0][1]["id"], "account_id": 19, "tool": "get_daily_bars_and_stats", "summary": "调用日线与区间统计工具",
            }]
            assert initial[5][1]["sender_name"] == "投研经理"
            assert len(midturn_frames) == 1
            with Session(engine) as db:
                mapping = db.get(AgentTeamsSessionRoom, session_id)
                assert (mapping.matrix_room_id, mapping.matrix_since) == (ROOM, "after-first")

            second = parse_sse(await client.post(route, json={
                "workspace": True, "message": "接着比较", "account_id": 19, "client_request_id": "research-second",
            }))
            assert [data["content"] for event, data in second if event == "message"] == ["接着比较", "第二轮继续比较。"]
            assert "正在调用证券对比工具…" in [data["message"] for event, data in second if event == "status"]
            assert second[-2][1]["tool_calls"][0]["tool"] == "compare_stocks"
            assert second[-2][1]["tool_calls"][0]["turn_id"] == second[0][1]["id"]
            repeated = parse_sse(await client.post(route, json=first))
            assert repeated == [initial[i] for i in (0, 4, 5, 6)]
            cross_account = parse_sse(await client.post(route, json={**first, "account_id": 20}))
            assert [event for event, _ in cross_account] == ["error", "done"]

    use_matrix(monkeypatch, handle)
    asyncio.run(exercise())
    assert joins == 2 and logins == 2
    assert cursor_reads == [None, "initial", "progress", "after-first", "second-progress"]
    assert len(sent) == 2
    turn, prompt = sent[0]
    assert prompt["m.mentions"] == {"user_ids": [MANAGER]}
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    assert prompt["body"] == (
        f"[MakeMoney Context]\nsession_id: {session_id}\nturn_id: {turn}\ntoday: {today}\n"
        'account_id: 19\nfocus_symbol: 600519\nfocus_days: 30\nfocus_range: 2026-11-01..2026-12-01\n'
        'attached_artifact_id: 7\nchart_context: {"date":"2026-11-20"}\n[/MakeMoney Context]\n\n@market-analyst 看一下这只股票'
    )
    with Session(engine) as db:
        assert db.get(AgentTeamsSessionRoom, session_id).matrix_since == "after-second"
        assert len(list(db.scalars(select(TeamMessage)))) == 4


def test_matrix_unreachable_emits_error_and_never_falls_back(monkeypatch, matrix_env, db_session):
    engine, session_id = db_session

    async def unavailable(request):
        raise httpx.ConnectError("connection refused", request=request)

    async def fallback(*args, **kwargs):
        pytest.fail("Regex routing should never run while AgentTeams is primary")
        yield

    use_matrix(monkeypatch, unavailable)
    monkeypatch.setattr(team_routes, "stream_workspace_chat", fallback)
    events = parse_sse(TestClient(app, base_url="http://localhost").post(
        f"/api/team/sessions/{session_id}/chat", json={"workspace": True, "message": "看看行情"},
    ))
    assert [event for event, _ in events] == ["message", "error", "done"]
    assert "Docker" in events[1][1]["message"] and "无法连接 AgentTeams" in events[1][1]["message"]
    with Session(engine) as db:
        assert list(db.scalars(select(TeamMessage.sender_role))) == ["user"]


def test_direct_rule_run_still_routes_to_workspace(monkeypatch, matrix_env, db_session):
    _, session_id = db_session
    inputs = []

    async def workspace(db, sid, message, **kwargs):
        inputs.append((sid, message, kwargs["run_spec"]))
        yield {"event": "done", "data": {"session_id": sid}}

    async def matrix(*args, **kwargs):
        pytest.fail("Direct rule run must stay deterministic")
        yield

    monkeypatch.setattr(team_routes, "stream_workspace_chat", workspace)
    monkeypatch.setattr(team_routes, "stream_agentteams_chat", matrix)
    spec = {"symbol": "600519", "conditions": []}
    response = TestClient(app, base_url="http://localhost").post(
        f"/api/team/sessions/{session_id}/chat", json={"workspace": True, "message": "再检验", "run_spec": spec},
    )
    assert parse_sse(response) == [("done", {"session_id": session_id})]
    assert inputs == [(session_id, "再检验", spec)]


def test_cursor_is_saved_when_stream_closes_during_progress(monkeypatch, matrix_env, db_session):
    engine, session_id = db_session
    with Session(engine) as db:
        db.add(AgentTeamsSessionRoom(session_id=session_id, matrix_room_id=ROOM, matrix_since="old"))
        db.commit()

    async def handle(request):
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"user_id": ADMIN, "access_token": "test-key"})
        if "/send/" in request.url.path:
            return httpx.Response(200, json={"event_id": "$sent"})
        assert request.url.params["since"] == "old"
        return matrix_sync("latest", execution("$sent", "running"))

    async def exercise():
        with Session(engine) as db:
            async with aclosing(bridge.stream_agentteams_chat(db, session_id, "只收到进展")) as stream:
                assert (await anext(stream))["event"] == "message"
                assert (await anext(stream))["event"] == "status"
                assert "已接收" in (await anext(stream))["data"]["message"]
        with Session(engine) as db:
            assert db.get(AgentTeamsSessionRoom, session_id).matrix_since == "latest"
            assert list(db.scalars(select(TeamMessage.sender_role))) == ["user"]

    use_matrix(monkeypatch, handle)
    asyncio.run(exercise())

