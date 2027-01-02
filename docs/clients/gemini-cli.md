# Gemini CLI 接入线灵 MCP

> Gemini CLI 在 `~/.gemini/settings.json`（用户级）或 `.gemini/settings.json`（项目级）的 `mcpServers` 里配置 MCP，也可以直接用 `gemini mcp add` 命令写入。

## 1. 前置
- 已安装 Gemini CLI（`gemini --version` 可用并已登录）；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 仓库绝对路径（下文 `D:/xianling-eda`）。

## 2. 配置（两种选一）

**A. 命令添加（推荐）**：
```bash
# 默认写项目级 .gemini/settings.json；加 -s user 写 ~/.gemini/settings.json
gemini mcp add xianling python D:/xianling-eda/scripts/mcp_launch.py
# 想连项目外也能用，可加 --scope user：
gemini mcp add -s user xianling python D:/xianling-eda/scripts/mcp_launch.py
# 看参数说明：gemini mcp add --help
```

**B. 手写 JSON** —— 在 `~/.gemini/settings.json`（或项目 `.gemini/settings.json`）加：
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
- 服务器别名建议只用字母数字连字符（`xianling` 即可），不要含下划线（工具全名 `mcp_xianling_工具名` 按第一个下划线切分）。
- Windows 上 Gemini CLI 找不到 `python` 时，`command` 写绝对路径（`where python` 结果，正斜杠）。
- 可选字段：`cwd`、`env`、`timeout`（毫秒）、`trust`（跳过工具调用确认 —— **不建议**为线灵开，写操作需人确认）、`includeTools` / `excludeTools`。

## 3. 启用与使用
1. 重开 `gemini` 会话（或 `/mcp reload`）；
2. 输入 `/mcp list` —— 应看到 `xianling` 状态 Connected，工具名形如 `mcp_xianling_xianling_read_board` 等 7 个；
3. 直接说：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

4. 期望：`check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
5. 写操作默认只预览；真写回需 `confirm=true` 且 `dry_run=false`，只对 555 临时副本试。

## 4. 排查
| 现象 | 处理 |
|---|---|
| `/mcp list` 显示 Disconnected | 终端跑 `python D:/xianling-eda/scripts/mcp_launch.py --help` 自检；确认该 python 能 `import mcp` |
| 工具没出现 | `/mcp reload` 刷新；或重开会话 |
| 工具名奇怪的策略问题 | 别名别用下划线 |

## 5. 实测状态（2027-01-02）
- **未实测**：本机未安装 Gemini CLI；配置方式依据 Gemini CLI 官方文档（`~/.gemini/settings.json` 的 `mcpServers`、`gemini mcp add`、`/mcp list`、`/mcp reload`）。
- 服务端链路本身已验证：`scripts/mcp_e2e.py`（17 步 / 46 断言）。

## 参考
- Gemini CLI MCP 文档：<https://geminicli.com/docs/tools/mcp-server>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
