# `vibeforge/agents/prompts/` — 框架复用从这里改

**这是 vibeforge 所有 agent 行为的单一真相源。**

要让 vibeforge 适配你的场景（自媒体、修文、播客脚本、合同审查、...），你 **只需要改这个目录里的字符串**。不需要改 graph、不需要改 supervisor、不需要改 MCP server。

## 7 个 prompt 文件 = 7 个 agent

| 文件 | 控制的 agent | 改它能做什么 |
|---|---|---|
| `sketchpad.py` | SketchpadAgent | 改"听用户说什么、提取什么" |
| `pm.py` | PMAgent | 改 PRD 的章节结构 / 强制要求 |
| `architect.py` | ArchitectAgent | 改技术架构的关注点 |
| `frontend.py` | FrontendAgent | 改输出格式（默认 JSON manifest） |
| `tester.py` | TesterAgent | 改测试覆盖标准 |
| `drift_checker.py` | DriftCheckerAgent | 改漂移检测的关注点 |
| `supervisor.py` | SupervisorAgent | 软性评语 prompt（决策由 `HardRuleEngine` 决定） |

## 复用示例：把框架变成"公众号写作助手"

1. 改 `prompts/sketchpad.py` → "你是一位内容策划，听完用户的选题后，提取核心选题、目标读者、情绪基调、3-5 个核心论点"
2. 改 `prompts/pm.py` → "你是一位公众号主编，输出一份排版友好的写作大纲（含标题、开头钩子、分段小标题、结尾呼吁行动）"
3. 改 `prompts/frontend.py` → "你是一位文案，输出 Markdown 文章正文（不需要 JSON manifest）"
4. 改 `agents/frontend_parser.py` 的 `parse_frontend_output` 解析 Markdown 而非 JSON
5. **框架本身（multi-agent + supervisor 审查 + checkpoint + interrupt）一字不动**

## 复用示例：把框架变成"短视频脚本生成器"

1. `prompts/sketchpad.py` → "提取 60 秒内的核心信息、目标受众、风格（搞笑/科普/带货）"
2. `prompts/pm.py` → "输出一份分镜表（镜号/画面/台词/字幕/BGM），每行一个镜"
3. `prompts/frontend.py` → "输出 JSON manifest，每个文件是一个镜头的画面描述 + 旁白台词"

## 改完生效方式

| 改的内容 | 何时生效 |
|---|---|
| `prompts/*.py` | **下一次调用 MCP 工具时** —— MCP server 自动检测文件 mtime 变化，drop cache，重建 workflow。无需重启。 |
| `vibeforge.yaml` | 同上，hot-reload 检测会重建。 |
| `vibeforge/agents/*.py` 之外的代码 | 需要重启 MCP server。 |

## 不要改这里

- `vibeforge/engine/graph.py` — workflow 拓扑，是基础设施
- `vibeforge/agents/supervisor.py` — `HardRuleEngine` 是硬规则引擎（决定 PASS/REJECT），不归 prompt 控制
- `vibeforge/mcp_tools.py` — MCP 协议适配层

如果你发现必须改这些文件才能复用，说明框架抽象层漏了——欢迎提 issue。

## 参考：`bundles/` 子模块（可选）

如果你想把改好的 prompts 作为"配方"分享给团队，可以新建 `vibeforge/agents/bundles/media_writing.py`：

```python
# 这只是把改动打包成可重用的常量组
from vibeforge.agents.prompts import sketchpad, pm, frontend

# 重新赋值（YOLO but legal）
SKETCHPAD = sketchpad.SKETCHPAD_SYSTEM_PROMPT + "\n\n[media-writing tweak] add 3-5 hashtags"
PM = pm.PM_SYSTEM_PROMPT + "\n\n[media-writing tweak] add an audience-emotion section"
FRONTEND = frontend.FRONTEND_SYSTEM_PROMPT  # 不变
```

然后在 `agents/sketchpad.py` 等模块里改成 `from .prompts.bundles.media_writing import SKETCHPAD`。
**但这是高级用法，80% 用户直接改 `prompts/*.py` 即可。**
