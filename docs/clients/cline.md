# Cline（VS Code 扩展）接入线灵 MCP

> Cline 的 MCP 配置是**用户级**的（扩展全局存储里的 `cline_mcp_settings.json`），没有项目级配置文件；在 Cline 面板里改即可。

## 1. 前置
- VS Code 已安装 Cline 扩展（使用会调用工具的模型，支持 MCP 的模型）；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 知道仓库绝对路径（下文用 `D:/xianling-eda` 示意）。

## 2. 打开配置
Cline 面板顶部工具栏 → **MCP Servers** 图标（叠放服务器图标）→ **Configure** 选项卡 → 底部 **Configure MCP Servers** 按钮 → 打开 `cline_mcp_settings.json`。
（用 Cline CLI 的话默认在 `~/.cline/data/settings/cline_mcp_settings.json`，可用环境变量 `CLINE_MCP_SETTINGS_PATH` 覆盖。）

## 3. 加入 xianling
在 `mcpServers` 对象里加一项：

```json
{
  "mcpServers": {
    "xianling": {
      "command": "python",
      "args": ["D:/xianling-eda/scripts/mcp_launch.py"],
      "disabled": false,
      "alwaysAllow": []
    }
  }
}
```
- `command` 填**绝对 python 路径**更稳（Cline 扩展进程的 PATH 在 Windows 上常找不到 `python`；终端 `where python` 查）；
- `alwaysAllow` 建议留空：每次调用由你批准。只读工具（`xianling_read_board` 等）熟悉后可考虑放进去，**写操作**（`xianling_apply_rules` / `xianling_route`）不要自动批准；
- 不需要 `cwd`：`mcp_launch.py` 按自身位置定位仓库根。

CLI 用户也可以一条命令：
```bash
cline mcp add xianling -- python D:/xianling-eda/scripts/mcp_launch.py
```

## 4. 启用与使用
1. 保存 JSON 后回到 Cline 面板 → MCP Servers 列表里 `xianling` 变为可用（可展开看 7 个工具）；
2. 在 Cline 对话里发送：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

3. 期望：批准几次工具调用后，`xianling_check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
4. 写回测试只对 `examples/555/project` 的临时副本做；`apply_rules` 默认 `dry_run=true` 只预览，真写需 `confirm=true` 且 `dry_run=false`。

## 5. 排查
- 列表里不出现：确认 JSON 合法（多余逗号会整份失效）→ 检查 python 路径 → 点服务器旁的 Restart；
- 想看服务端报错：终端先跑 `python scripts/mcp_launch.py --help`，能出用法说明即服务端正常；
- 显示"Connected"但模型不调用：在话里点名工具名（如「用 xianling_rule」）。

## 6. 实测状态（2027-01-02）
- **未实测**：本机未安装 Cline；配置片段按 Cline 官方文档的 `mcpServers` 结构（`command/args/env/alwaysAllow/disabled`）编写。
  仓库没有为 Cline 预置配置文件（它是用户级配置）。可先用 `python scripts/check_client_configs.py --config <你保存的 json>` 验证这份 JSON 能拉起服务。

## 参考
- Cline MCP 文档：<https://docs.cline.bot/mcp/mcp-overview>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
