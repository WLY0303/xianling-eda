# LobeChat / LobeHub（桌面端）接入线灵 MCP

> LobeChat / LobeHub 支持 MCP：**远程 HTTP 网页版也能用，本地 STDIO 仅桌面客户端支持**（网页版接不了本地进程）。

## 1. 前置
- 已安装 LobeChat / LobeHub **桌面客户端**（要连本地 stdio 服务）；
- 仓库根执行 `python -m pip install -e ".[mcp]"`（或 `pip install "mcp>=1.0"`）；
- 终端确认 `python scripts/mcp_launch.py --help` 能用；记下仓库绝对路径（下文 `D:/xianling-eda`）。

## 2. 添加自定义 MCP
**方式 A：图形界面（推荐）**
1. 打开 **设置 → 技能（插件）→ 自定义 MCP → 添加**；
2. 连接类型选 **STDIO**；
3. 填写：

| 字段 | 填什么 |
|---|---|
| MCP 名称 | `xianling`（只用字母/数字/连字符，避免下划线） |
| 命令 | `python`（Windows 上建议绝对路径，`where python` 查，正斜杠） |
| 参数 | `D:/xianling-eda/scripts/mcp_launch.py` |
| 环境变量 | 留空 |
| 说明 | 线灵：嘉立创EDA 布线决策层（规则/规划/校验/辅助布线） |

4. 点 **测试连接** —— 右侧预览应列出 7 个工具；通过后 **保存/安装**；
5. 到 **助手设置 → 技能** 里把 `xianling` 的开关打开（自定义 MCP 装好后默认只是装进工作区，**每个助手要单独启用**）。

**方式 B：从 JSON 导入**（旧版 LobeChat 自定义插件入口的「导入配置 JSON」）：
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

## 3. 使用
在已启用该技能的助手里新建对话，发送：

> 用 xianling 工具：读 examples/usbhub/board.json 和 examples/usbhub/netlist.json，按 jlc-4l-3313 出规则（USB 差分 90Ω、+5V 1A），再按 +5V 2A 检查有没有供电线太细。

期望：`xianling_read_board → classify_nets → rule → check`；`check` 返回 `overall FAIL`、`WIDTH-CURRENT-01`「+5V（2A）… 12mil < 31mil」、fix「加宽到 ≥31mil」。
写操作默认只预览；真写回需 `confirm=true` 且 `dry_run=false`，只对 555 临时副本试。

## 4. 常见问题
| 现象 | 处理 |
|---|---|
| 找不到 STDIO 选项 | 用的是网页版 → 换桌面客户端 |
| 测试连接失败 | 终端跑 `python D:/xianling-eda/scripts/mcp_launch.py --help`；检查「命令」那个 python 是否 `import mcp` 成功；Windows 用绝对路径 |
| 测试通过但助手不用 | 忘了在「助手设置 → 技能」里启用该自定义 MCP |
| 名称报错 | MCP 名称只用字母数字连字符，别用下划线/中文 |

## 5. 实测状态（2027-01-02）
- **未实测**：本机未安装 LobeChat / LobeHub 桌面端；步骤依据 LobeHub 官方文档（设置 → 技能 → 自定义 MCP，STDIO 字段：名称/命令/参数/环境变量，需「测试连接」并在助手里启用）。
- 服务端链路本身已验证：`scripts/mcp_e2e.py`（17 步 / 46 断言）。

## 参考
- LobeHub 自定义 MCP 文档：<https://lobehub.org.cn/docs/usage/community/custom-mcp>
- 工具/资源/写门禁说明：[`docs/MCP.md`](../MCP.md)
