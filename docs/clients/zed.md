# Zed 接入线灵 MCP

> Zed 的 MCP 服务器配置写在 `settings.json` 的 `context_servers` 里（也可是 Settings → AI → MCP Servers 图形界面添加）。

## 1. 前置
- 已安装 Zed 编辑器，已配置 Agent 面板可用模型；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 仓库绝对路径（下文 `D:/xianling-eda`）。

## 2. 配置（两种选一）

**A. 图形界面**：`Settings → AI → MCP Servers → Add Server → Add Local Server`，填：
- Server Name：`xianling`
- Command：`python`（或绝对 python 路径）
- Arguments：`D:/xianling-eda/scripts/mcp_launch.py`（表单里是空格分隔的一行，不是 JSON 数组）
- Environment Variables：留空

**B. 编辑 `settings.json`**（`zed: open settings file` 或 `agent: open settings`）：
```json
{
  "context_servers": {
    "xianling": {
      "command": "python",
      "args": ["D:/xianling-eda/scripts/mcp_launch.py"],
      "env": {}
    }
  }
}
```
> 注意：本地服务器条目里 `command` 就是普通字符串，旁边配 `args` / `env`；**不要写 `"source"` 键**（部分 Zed 版本会把整个条目校验拒绝）。

## 3. 启用与使用
1. 保存设置后打开 **Agent 面板**（`Ctrl+Shift+A` 或命令面板 `agent: open`），在工具/服务器列表里应看到 `xianling` 的 7 个工具；
2. 在 Agent 对话里输入：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

3. 期望：`xianling_read_board → classify_nets → rule → check`；`check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
4. 写操作默认只预览；真写回需 `confirm=true` 且 `dry_run=false`，只对 555 临时副本试。

## 4. 排查
| 现象 | 处理 |
|---|---|
| 设置里条目报校验错 | 去掉 `"source"` 键；确认 JSON 括号/逗号正确 |
| 服务器起不来 | Zed 启动超时 60 秒；终端先跑 `python D:/xianling-eda/scripts/mcp_launch.py --help`，并确认那个 python 能 `import mcp` |
| 工具不出现 | 重开 Agent 面板 / 重开窗口；点服务器列表的重新加载 |

## 5. 实测状态（2027-01-02）
- **未实测**：本机未安装 Zed；配置方式依据 Zed 官方文档（`context_servers` 的 `command`/`args`/`env`、Settings → AI → MCP Servers → Add Local Server、启动超时 60s）。
- 服务端链路本身已验证：`scripts/mcp_e2e.py`（17 步 / 46 断言）。

## 参考
- Zed MCP 文档：<https://zed.dev/docs/ai/mcp>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
