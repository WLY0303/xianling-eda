# Chatbox（桌面客户端）接入线灵 MCP

> Chatbox 1.14+ 支持 MCP，图形界面添加；**本地（stdio）只在桌面端可用**。

## 1. 前置
- 已安装 Chatbox 桌面版（版本 ≥ 1.14，设置里能看到 MCP）；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 在终端确认 `python scripts/mcp_launch.py --help` 能打印用法；记下仓库绝对路径（下文 `D:/xianling-eda`）。

## 2. 添加服务器
1. 打开 Chatbox → **设置 → MCP**；
2. 点 **添加服务器 → 自定义服务器**；
3. 填写：

| 字段 | 填什么 |
|---|---|
| 名称 | `xianling` |
| 类型 | **本地（stdio）** |
| 命令 | `python`（Windows 上建议填绝对路径，见下） |
| 参数 | `D:/xianling-eda/scripts/mcp_launch.py` |
| 环境变量 | 留空 |

4. 点 **测试** —— Chatbox 要求测试连通后才能保存；通过后能看到服务器提供的 7 个工具，再点 **保存**；
5. 重启 Chatbox（如提示），在会话的工具/MCP 面板里确认 `xianling` 开关已启用。

> Windows GUI 进程可能找不到 `python`：把「命令」填成绝对路径（终端 `where python` 的结果，正斜杠），或用装过 `pip install -e ".[mcp]"` 的那个解释器。

## 3. 使用
新建会话（模型需支持工具调用），发送：

> 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

期望：`xianling_read_board → classify_nets → rule → check`；`check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
写操作默认只预览（`dry_run=true`）；真写回需 `confirm=true` 且 `dry_run=false`，只对 555 临时副本试。

## 4. 常见问题
| 现象 | 处理 |
|---|---|
| 点「测试」失败 | 终端跑 `python D:/xianling-eda/scripts/mcp_launch.py --help` 自检；失败时看是不是「命令」那个 python 没装 `mcp`：`<python> -c "import mcp"` |
| 测试通过但对话不调用 | 确认会话里启用了该 server；模型需支持函数调用；话里点名「用 xianling_check」 |
| 找不到 MCP 入口 | Chatbox 版本太旧（需 ≥1.14） |

## 5. 实测状态（2027-01-02）
- **未实测**：本机未安装 Chatbox；步骤依据 Chatbox 官方文档（设置 → MCP → 添加服务器，本地 stdio 需填命令/参数/环境变量，保存前必须点「测试」）。
- 服务端链路本身已验证：`scripts/mcp_e2e.py`（17 步 / 46 断言）。

## 参考
- Chatbox MCP 文档：<https://docs.chatboxai.app/guides/mcp>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
