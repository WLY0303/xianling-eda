# VS Code + GitHub Copilot（Agent 模式）接入线灵 MCP

> 适用：VS Code 自带 GitHub Copilot Chat，Agent 模式（会调用工具）。
> 本仓库已带**项目级配置** [`.vscode/mcp.json`](../../.vscode/mcp.json)，打开仓库即生效，通常不用改任何东西。

## 1. 前置
- VS Code 已登录 GitHub Copilot，且 Chat 面板能切到 **Agent** 模式；
- VS Code 设置里搜索 `mcp`，确认 **Features › Chat › Mcp: Enabled** 已勾选（旧版本才有这个开关，新版本默认开）；
- 仓库根执行过 `python -m pip install -e ".[mcp]"`（装 `mcp` SDK，并让 `python` 能导入 `xianling`）。

## 2. 配置（两种选一）

**A. 项目级（推荐，仓库已自带）**——`.vscode/mcp.json`：
```json
{
  "servers": {
    "xianling": {
      "type": "stdio",
      "command": "python",
      "args": ["${workspaceFolder}/scripts/mcp_launch.py"]
    }
  }
}
```
> 注意 VS Code 的顶层键是 `servers`（不是 `mcpServers`），stdio 服务器必须写 `"type": "stdio"`。
> `${workspaceFolder}` 由 VS Code 自动替换为打开的仓库根目录。

**B. 用户级（所有工作区可用）**——把上面 `servers.xianling` 一节合并进用户 `mcp.json`
（命令面板 `MCP: Open User Configuration`），把 `${workspaceFolder}` 换成**仓库绝对路径**：
```json
"args": ["D:/xianling-eda/scripts/mcp_launch.py"]
```
> 旧版也可以写在 `settings.json` 的 `"mcp": { "servers": { ... } }` 里。

> 如果 VS Code 进程找不到 `python`（Windows 上少见于用系统 Python 安装器安装的情况），
> 把 `command` 改成绝对路径（PowerShell `where python` 的结果，用正斜杠）。

## 3. 启用与使用
1. 用 VS Code 打开**仓库文件夹**（信任工作区），确保 `.vscode/mcp.json` 在 `.vscode/` 下；
2. 打开 Chat 面板（`Ctrl+Alt+I`）→ 模式下拉切到 **Agent**；
3. 点聊天框的工具图标（🛠 / Configure Tools）→ 应看到 **7 个** `xianling_*` 工具，全部勾选；
4. 发送：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

5. 期望：Copilot 依次调用 `xianling_read_board → xianling_classify_nets → xianling_rule → xianling_check`，
   最后一条给出 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。

## 4. 排查
- 命令面板 `MCP: List Servers` → 看 `xianling` 状态，可 **Start / Restart / Show Output**；
  报错多半是 `python` 找不到或 `mcp` 没装（看 Output 里的 Python traceback）。
- 改了配置后需要重启该服务器（`MCP: List Servers` → Restart 或重开窗口）。
- 首次启动会弹信任提示，选允许。
- 写类工具（`xianling_apply_rules` / `xianling_route`）默认只预览；真写回让 Copilot 必须先给 `confirm=true` 且 `dry_run=false`，并且只对 555 临时副本做。

## 5. 实测状态（2027-01-02）
- **配置链路已验证**：仓库自带 `.vscode/mcp.json` 由 `python scripts/check_client_configs.py` 按配置原样拉起服务端，
  `initialize → tools/list(7) → tools/call xianling_classify_nets` 全部通过（见 `docs/evidence/client-configs-2027-01-02.json`）。
- **界面内未实测**：本机 VS Code 未确认安装完整 GitHub Copilot（chat 扩展），未在 Agent 面板里录自然语言对话。

## 参考
- VS Code MCP 配置参考：<https://code.visualstudio.com/docs/agents/reference/mcp-configuration>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
