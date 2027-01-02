# Roo Code（VS Code 扩展）接入线灵 MCP

> Roo Code 支持**项目级** MCP 配置 `.roo/mcp.json`；本仓库已经带了这一份，用 Roo Code 打开仓库即可识别。

## 1. 前置
- VS Code 已安装 Roo Code 扩展，并已配置可用模型；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）。

## 2. 配置（两种选一）

**A. 项目级（仓库已自带）**——`.roo/mcp.json`：
```json
{
  "mcpServers": {
    "xianling": {
      "command": "python",
      "args": ["scripts/mcp_launch.py"],
      "disabled": false
    }
  }
}
```
> Roo Code 启动服务器时默认 cwd = 第一个工作区文件夹，所以相对路径 `scripts/mcp_launch.py` 可用；
> 如果你用多根工作区或改过 cwd，把 `args` 换成绝对路径 `["D:/xianling-eda/scripts/mcp_launch.py"]` 更稳。

**B. 全局（所有项目可用）**——在 Roo Code 的 MCP 设置里编辑全局配置文件，加同一段，但用绝对路径：
```json
{
  "mcpServers": {
    "xianling": {
      "command": "python",
      "args": ["D:/xianling-eda/scripts/mcp_launch.py"],
      "disabled": false
    }
  }
}
```
- Windows 上若 Roo 进程找不到 `python`，`command` 写绝对 python 路径（`where python` → 正斜杠）；
- 可选字段：`alwaysAllow`（自动批准的工具名数组，建议留空或只放只读工具，**不要放写工具**）、`env`、`cwd`。

## 3. 启用与使用
1. 用 VS Code 打开仓库文件夹（Roo Code 会在面板的 MCP 页读取 `.roo/mcp.json`，不存在时它会帮你创建）；
2. 打开 Roo Code 面板 → **MCP Servers** → 应看到 `xianling` 已连接，展开可见 7 个工具：
   `xianling_read_board / classify_nets / rule / apply_rules / plan / check / route`；
3. 在对话里发送：

   > 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

4. 期望：批准若干工具调用后，`xianling_check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
5. 试写回只对 `examples/555/project` 临时副本；`apply_rules` / `route` 默认 `dry_run=true` 只预览，真写需 `confirm=true` 且 `dry_run=false`。

## 4. 排查
- 面板里 MCP 没加载 `.roo/mcp.json`：确认文件在仓库根 `.roo/` 下、JSON 合法、Roo 版本支持项目级 MCP 配置；
- 启动失败：终端跑 `python scripts/mcp_launch.py --help` 自检；Windows PATH 问题改绝对 python 路径；
- 想先验配置：`python scripts/check_client_configs.py --config .roo/mcp.json`（预期 3 项检查全 ok）。

## 5. 实测状态（2027-01-02）
- **配置链路已验证**：仓库 `.roo/mcp.json` 经 `python scripts/check_client_configs.py` 原样拉起 → `initialize / tools=7 / classify_nets` 全通过（`docs/evidence/client-configs-2027-01-02.json`）。
- **界面内未实测**：本机未安装 Roo Code 扩展，未在 Roo 面板里录自然语言对话。

## 参考
- Roo Code MCP 文档：<http://docs.roocode.cn/features/mcp/using-mcp-in-roo>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
