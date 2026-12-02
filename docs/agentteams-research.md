# 用 AgentTeams v1.2.9 复核一张公开行情图

工作台默认在本机生成研究工件。在启用的环境中，单只股票的公开日 K 还可送往一个专用的 Matrix 经理私聊。经理可将核对工作指派给行情 Worker。Worker 用 `read_public_chart` 取得本轮冻结的 OHLCV、实际来源、复权及成交量单位。行情不足、经理未回或没有工具读取记录时，本地研究结果仍可查看。

## 准备实例和身份

需要一个已部署的 Core v1.2.9、配置了模型的 Manager、一个行情 Worker，以及专供公开研究的普通 Matrix 用户。该用户与 Manager 加入同一间只有这两个成员的非加密房间。MakeMoney 使用普通用户的令牌。实例运营者另行核对实际 Core 和 Harness 镜像标签或摘要并保存部署记录。Matrix 房间探测只验证通信身份、成员和加密状态。

Windows 官方部署使用 WSL 2 和 Docker Desktop，Manager 与 Worker 分别运行在 Linux 容器中。本机缺少这些运行条件时可以连接已有实例。独立的 Windows controller 可执行文件不能替代容器服务。[部署手册](https://github.com/agentscope-ai/AgentTeams/blob/v1.2.9/docs/zh-cn/usage/deployment/windows.md) · [架构说明](https://github.com/agentscope-ai/AgentTeams/blob/v1.2.9/docs/zh-cn/overview.md)

## 在 MakeMoney 后端配置桥接

在启动后端的同一 PowerShell 会话中执行以下命令。将示例地址和 Matrix 标识替换为实际值。令牌使用密码提示输入，仅放在相应服务进程的环境中。

```powershell
Set-Location D:\Codex\MakeMoney\backend
$env:MAKEMONEY_AGENTTEAMS_MATRIX_URL = 'https://matrix.example.org'
$env:MAKEMONEY_AGENTTEAMS_ROOM = '!research:example.org'
$env:MAKEMONEY_AGENTTEAMS_MANAGER = '@manager:example.org'
$env:MAKEMONEY_AGENTTEAMS_TOKEN = [Net.NetworkCredential]::new('', (Read-Host 'Matrix human access token' -AsSecureString)).Password
$env:MAKEMONEY_AGENTTEAMS_ENABLED = '1'
$env:MAKEMONEY_AGENTTEAMS_TIMEOUT = '8'
.\.venv\Scripts\python.exe -m app.team.upstream_probe
```

等待上限单位为秒，允许大于零且至多 180 秒，默认 8 秒。首次联调可适当调高，配置变更后重新启动后端以加载环境。明文 HTTP 仅支持回环地址。如果实例使用 Higress 的虚拟主机路由，请使用实例的有效 HTTPS 地址或提供正确上游 Host 的本机反向代理。探测成功时输出 `room_verified` 及实际身份标识。

## 为行情 Worker 接入 MCP

1. 在运行 MCP 的 PowerShell 会话中进入同一个 backend 目录，设置专用服务令牌，启动独立 HTTP 服务。默认存储位于 backend/app/data_cache/agentteams_research.db。如设置 `MAKEMONEY_AGENTTEAMS_STATE`，MCP 与后端需指向同一个绝对路径。

   ```powershell
   $env:MAKEMONEY_AGENTTEAMS_MCP_TOKEN = [Net.NetworkCredential]::new('', (Read-Host 'Dedicated MCP backend token' -AsSecureString)).Password
   .\.venv\Scripts\python.exe -m uvicorn app.team.upstream_mcp:app --host 127.0.0.1 --port 8792
   ```

2. 将这个独立服务通过允许 Higress 访问的私有入口映射到 `/mcp`。同机回环地址仅在同一网络命名空间中有效。网关 Console 新建 Streamable HTTP MCP 代理，名称用 `mcp-makemoney-research`，启用 key-auth。向后端发送固定的 `Authorization: Bearer <专用服务令牌>`，在此服务的 `consumerAuthInfo.allowedConsumers` 中仅加入对应的 `worker-<实际名称>`。官方快捷脚本默认给所有现存 Worker 授权，共享实例应直接设置目标 Consumer 列表。[上游代理说明](https://github.com/agentscope-ai/AgentTeams/blob/v1.2.9/manager/agent/skills/mcp-server-management/references/setup-mcp-proxy.md)

3. 管理员将下面的条目合入该 Worker 的原有 `spec.mcpServers`，用实例的实际 AI 网关域名和内部端口替换示例，按现有发布方式应用完整的 Worker manifest。controller 会注入 Worker 自己的 GatewayKey。Higress 按独立的 Consumer 授权决定是否放行。[Worker 资源契约](https://github.com/agentscope-ai/AgentTeams/blob/v1.2.9/docs/zh-cn/usage/resource-management.md) · [网关契约](https://github.com/agentscope-ai/AgentTeams/blob/v1.2.9/docs/zh-cn/usage/higress-gateway-api.md)

   ```yaml
   mcpServers:
     - name: mcp-makemoney-research
       url: http://aigw-local.agentteams.io:8080/mcp-servers/mcp-makemoney-research/mcp
       transport: http
   ```

4. 在该 Worker 中运行 `mcporter list mcp-makemoney-research --schema` 并确认只有 `read_public_chart`。在另一个没有获准的身份下访问同一网关服务，应得到拒绝。该只读工具需要完整匹配本次请求的 transaction_id 和 evidence_id，读取记录保存在桥接数据库。

## 走通一轮并核对证据

从工作台新建公开会话，问“看贵州茅台 2024 年 1 月至 6 月的日 K”。本地工件保留原数据版本，桥接只向经理发送代码、核对要求和证据引用。在工件的 `upstream` 中核对房间、请求与回答事件 ID、transaction_id、evidence_id 及 `evidence_reads`。从 AgentTeams 任务/Trace 核对实际受派 Worker 与工具调用；工具读取次数本身只能证明持有访问凭据的一方读到了该证据。对照经理回复与看板表格的最后一个交易日、收盘价和成交量单位。

终端可用下列命令重新等待同一次请求。它读取原游标和消息回执；若先前发送响应丢失，将使用原 Matrix 事务 ID 重试。已有完成结果可直接复读。此命令在终端显示迟到的回复。原网页工件保存初次等待结束时的状态。

```powershell
.\.venv\Scripts\python.exe -m app.team.upstream_probe --resume 'mm-<32位事务摘要>'
```

收到经理的匹配文本为 `received`，需要另查 `evidence_reads` 与 Trace 确认取数和分工。已经发送且等待超时为 `pending`，发送结果不明为 `unconfirmed`。遇到 Matrix 返回截断时间线时，适配器按房间和旧游标分页补读历史。服务端返回重复分页游标时记录 `history_gap`，保留旧游标以便复核。此桥接只识别目标经理对原事件的原生回复，或以本轮事务标记开头的经理文本。上游取消需要 Agent 宣告能力并确认对应运行；工作台此适配器未提供上游停止或改写能力。[官方发送实现](https://github.com/agentscope-ai/AgentTeams/blob/cc02c2a1d5da436ef2c4266b51b7a8fc19fa046d/agentteams-controller/cmd/agt/message_cmd.go) · [运行控制契约](https://github.com/agentscope-ai/AgentTeams/blob/v1.2.9/docs/design/direct-conversation-control.md)

离线契约和独立实机验收分别运行。真实用例要求操作者显式选择已保存的一张公开日 K 工件，并检查经理回复、请求与回复事件、真实 MCP 读取及最后一根日线。没有配置此编号时，测试框架将该用例列为跳过。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_agentteams_upstream.py -v
$env:MAKEMONEY_AGENTTEAMS_LIVE_ARTIFACT_ID = '<公开工件数字编号>'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_agentteams_live.py -v
```
