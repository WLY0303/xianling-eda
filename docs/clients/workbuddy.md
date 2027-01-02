# WorkBuddy 接入线灵 MCP（本机已配置）

> WorkBuddy 的自定义 MCP 服务器写在 `~/.workbuddy/mcp.json` 的 `mcpServers` 里（stdio：`command`/`args`/`cwd`/`env`）。
> 本机（2027-01-02）已把 `xianling` 写入该文件并**按配置原样拉起握手验证通过**；界面内自然语言对话实测待做（需在连接器管理页点一次「信任」并新开会话）。

## 1. 前置
- WorkBuddy 桌面端（本机 5.13.2）；
- `mcp` SDK 需装在配置里 `command` 指向的那个 Python（本机用 WorkBuddy 自带 Python：`C:/Users/WLY/.workbuddy/binaries/python/versions/3.13.12/python.exe`，已装 `mcp` 2.4.1）。

## 2. 配置（写入 `~/.workbuddy/mcp.json`）

在 `mcpServers` 下追加（**保留已有条目**，如 `chatcut`）：

```json
{
  "mcpServers": {
    "xianling": {
      "command": "C:/Users/WLY/.workbuddy/binaries/python/versions/3.13.12/python.exe",
      "args": ["-m", "xianling", "mcp", "--transport", "stdio"],
      "cwd": "D:/王利烨/嘉立创/AI生态热身赛/xianling-eda",
      "env": {
        "PYTHONPATH": "D:/王利烨/嘉立创/AI生态热身赛/xianling-eda"
      },
      "disabled": false
    }
  }
}
```
- 也可以把 `command` 改成 `python`、`args` 改成 `["D:/.../xianling-eda/scripts/mcp_launch.py"]`（跨客户端启动器，不依赖 cwd/PYTHONPATH）；
- 本机写法绑定 `python 3.13.12` 目录：WorkBuddy 升级自带 Python 换目录后要改 `command`（或在仓库 `pip install -e ".[mcp]"` 后改用 `xianling-mcp`）。

## 3. 启用步骤（本机）
1. 打开 WorkBuddy → **连接器管理** → 右上角「自定义连接器」入口 → 对新出现的 **`xianling`** 点 **「信任」**；
2. **新开一个会话**（当前会话不会自动加载新 MCP）；
3. 新会话里（cwd 选仓库目录更好，但配置已带 `cwd`/`PYTHONPATH`，别的目录也行）发送：

   > 用 xianling 的 MCP 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 四层板配规则，USB 差分对设 90 欧姆、+5V 1A，再按 +5V 2A 检查有没有供电线太细的地方。

4. 期望：工具调用 `xianling_read_board → xianling_classify_nets → xianling_rule → xianling_check`，最后 `check` 给出 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」；对话过程可截图/复制存档，作为 A12「AI 工具自然语言改板」实测证据；
5. 试写回：让助手只用 `examples/555/project` 的**临时副本**，并显式要求 `confirm=true` 且 `dry_run=false`（默认只预览）；别对 `四层板.eprj2` 等真实工程做写操作。

## 4. 已验证的部分（2027-01-02）
- 写入后按 `mcp.json` 里 `xianling` 条目**原样拉起**（command/args/cwd/env 不改）→ `initialize` 握手 `serverInfo.name = xianling`，`tools/list` = 7 个工具 → `CFG-OK`；
- 同协议链路的完整 17 步调用与门禁见 `scripts/mcp_e2e.py`（46 断言全过，`docs/evidence/mcp-chain-2027-01-02.json`）；
- **未做**：在 WorkBuddy 连接器管理页点「信任」后的界面内对话实测（需要本人在界面操作）。

## 5. 排查
| 现象 | 处理 |
|---|---|
| 连接器管理里看不到 xianling | 重启 WorkBuddy 或重新打开连接器管理页；确认 `~/.workbuddy/mcp.json` JSON 合法 |
| 信任后仍无工具 | 是否新开了会话；查看服务器日志/重启 WorkBuddy |
| 启动失败 | 在终端用配置里的 python 跑 `-m xianling mcp --help` 自检；确认 `mcp` 在该解释器里可 import |

## 参考
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
- 其他客户端：[`docs/clients/README.md`](README.md)
