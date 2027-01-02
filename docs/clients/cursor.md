# Cursor 接入线灵 MCP

> 本仓库已带**项目级配置** [`.cursor/mcp.json`](../../.cursor/mcp.json)，用 Cursor 打开仓库即可在设置里看到 `xianling`。

## 1. 前置
- 已安装 Cursor（桌面 IDE）；
- 仓库根执行过 `python -m pip install -e ".[mcp]"`（或至少 `pip install "mcp>=1.0"` 且 `python -c "import xianling"` 能通——用启动器 `mcp_launch.py` 时后者不需要，启动器会自己把仓库根加进 `sys.path`）。

## 2. 配置（两种选一）

**A. 项目级（推荐，仓库已自带）**——`.cursor/mcp.json`：
```json
{
  "mcpServers": {
    "xianling": {
      "command": "python",
      "args": ["${workspaceFolder}/scripts/mcp_launch.py"]
    }
  }
}
```
> Cursor 支持 `${workspaceFolder}`（= 含 `.cursor/mcp.json` 的项目根）、`${userHome}`、`${env:NAME}` 插值。

**B. 用户级（所有项目可用）**——`~/.cursor/mcp.json`（Windows：`C:\Users\<你>\.cursor\mcp.json`）：
```json
{
  "mcpServers": {
    "xianling": {
      "command": "python",
      "args": ["D:/xianling-eda/scripts/mcp_launch.py"]
    }
  }
}
```
> 把 `D:/xianling-eda` 换成你的仓库绝对路径。个别 Cursor 版本文档把 `type` 列为字段；如果设置页提示缺字段，可加 `"type": "stdio"`。

> Windows 上 Cursor 进程若找不到 `python`，把 `command` 写成绝对路径（终端 `where python` 查，正斜杠）。

## 3. 启用与使用
1. 用 Cursor 打开仓库文件夹；
2. 打开 **Cursor Settings → MCP**（或 Tools & MCP / MCP Servers 面板），`xianling` 应显示为已连接（绿点），展开能看到 7 个工具：
   `xianling_read_board / classify_nets / rule / apply_rules / plan / check / route`；
   如果没出现：点刷新/重启服务器，或确认 `python` 路径；
3. 打开 **Agent / Composer**（Agent 模式，不是 Ask/Edit），发送：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

4. 首次调用工具 Cursor 会弹批准（点箭头可看参数）——允许即可；
5. 期望：走到 `xianling_read_board → xianling_classify_nets → xianling_rule → xianling_check`，
   最后 `check` 返回 `overall FAIL` + `WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」+ fix「加宽到 ≥31mil」。

## 4. 排查
- 面板里 `xianling` 红色/失败：在终端先跑 `python scripts/mcp_launch.py --help`，能出用法说明则服务端 OK，问题在路径/`python`；
  也可以直接看 Cursor 的 MCP 日志（设置面板里可看服务器输出）。
- 工具列表有但模型不用：明确在话里点名「用 xianling_check」；或在工具列表里确认没有把工具关掉（点工具名可开关）。
- 写类工具默认只预览；真写回需 `confirm=true` 且 `dry_run=false`，只对 `examples/555/project` 临时副本试。

## 5. 实测状态（2027-01-02）
- **配置链路已验证**：`.cursor/mcp.json` 经 `python scripts/check_client_configs.py` 原样拉起 → `initialize / tools=7 / classify_nets` 全通过（`docs/evidence/client-configs-2027-01-02.json`）。
- **界面内未实测**：本机未安装 Cursor，未在 Cursor Agent 里录自然语言对话。

## 参考
- Cursor MCP 文档：<https://cursor.com/docs/mcp>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
