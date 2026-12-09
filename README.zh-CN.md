# guide

[English](README.md) | [简体中文](README.zh-CN.md)

一个可移植、跨 Agent 通用的智能路由 Skill：能够读取当前 Agent 可使用的全部 Skills（包括可自动触发的与 `disable-model-invocation: true` 仅手动调用的），探测当前 Agent 可用的模型列表与推理等级，综合 **Artificial Analysis** 与 **LMArena** 两个平台的最新评估数据，为你匹配最合适的 Skill、模型与推理等级，并生成适配工作区上下文的高精度提示词。

## 核心特性

- **完整盘点自动 + 手动 Skills**：普通 Agent 系统提示词会自动隐藏 `disable-model-invocation: true` 的手动技能。`guide` 直接读取工作区与当前 Agent 的技能目录及 `skills.json`，确保不会漏掉 `/implement`、`/grill-me` 等高价值手动 Skill。
- **零幻觉模型与推理等级探测**：对支持本地目录的 Agent（如 Codex 的 `models_cache.json` / `config.toml`、Antigravity CLI 的 `settings.json`）自动读取全部模型与支持的推理等级；对仅在 UI 下拉框展示模型的 Agent（如 Antigravity 桌面端 / IDE、Claude Code、Cursor），通过 Skill 目录外置的个人档案 `~/.agents/guide/models.json`（或首次交互建档）确认可用列表，绝不凭空编造。
- **以 Artificial Analysis 为主、LMArena 为辅（按任务分类精准匹配）**：默认以 **Artificial Analysis** 中与当前任务最匹配或最接近的专项榜单与指标（Coding、Agentic、Reasoning、Math/Science、Long Context、行业指数以及生成速度 `tok/s`、首字延迟 TTFT）为主导依据，并用对应（或最接近）的 **LMArena** 细分榜单（`code`、`webdev`、`agent`、`vision`、`search`、`document`、`text` 或媒体榜）进行辅助校验与同分裁决。
- **上下文感知 + 分层调优提示词**：轻量扫描 `AGENTS.md`、项目清单与目录结构，结合目标 Skill 的 `SKILL.md` 规范及目标推理等级（`low` / `medium` / `high` / `xhigh` / `max`）生成可直接复制执行的精准提示词。
- **零第三方依赖**：纯 Python 3.10+ 标准库实现，并在受限终端沙箱下提供完整的内置文件/联网工具回退方案。

## 快速部署

### 方式一：通过 Skills Manager 或 `npx skills` 安装

```bash
# 使用 Skills Manager CLI
skills-manager-cli skills install https://github.com/strange978/guide.git
skills-manager-cli skills deploy guide --agent antigravity --agent claude_code --agent codex

# 或使用 skills.sh
npx skills add strange978/guide
```

### 方式二：手动复制到任意 Agent 目录

将本仓库目录复制（或软链接）到对应 Agent 的 Skills 目录即可：

- **通用 / Antigravity / Codex / Cursor**：项目内 `.agents/skills/guide` 或全局 `~/.agents/skills/guide`
- **Claude Code**：`~/.claude/skills/guide`
- **Codex**：`~/.codex/skills/guide`
- **Cursor**：`~/.cursor/skills/guide`

## 可选配置

### 1. 个人可用模型档案（针对仅 UI 可见模型的 Agent）

Antigravity 桌面端 / IDE、Claude Code 等 Agent 不会把完整模型下拉列表写入可读本地文件。建议运行以下命令在 Skill 目录之外生成模板（避免 `skills update` 时被覆盖或冲突）：

```bash
python scripts/discover_env.py --init-profile
```

生成的模板默认带有 `"is_template": true`，因此未确认的示例模型绝不会被当作真实可用候选。编辑 `~/.agents/guide/models.json` 填入你账号实际可用的模型和推理等级（或显式设置 `"is_template": false` 确认）后即生效；也可以在首次调用 `/guide` 时按提示交互确认并保存。

自动检测会把技能盘点收窄到当前宿主真正可调用的目录（避免跨宿主不可调用的技能干扰）。如需跨 Agent 全量审计所有已知技能目录，可使用 `--agent all`：

```bash
python scripts/discover_env.py --agent all --skills --compact --json
```

### 2. Artificial Analysis API Key（可选）

如果希望脚本直连 Artificial Analysis API v2，可设置环境变量 `ARTIFICIAL_ANALYSIS_API_KEY`。**免费层 key 也能用**：脚本会先探测 `https://artificialanalysis.ai/api/v2/language/models`（Pro+ 专属），遇到 403 自动降级到 `.../models/free`（任意有效 key 均可）。未设置时，Skill 会自动回退到联网搜索 / AA MCP 与本地带时间戳缓存（`~/.agents/guide/leaderboard-cache.json`）。

## 使用方法

手动斜杠调用或自然语言触发均可：

```text
/guide 我想重构项目里的 OAuth 令牌刷新逻辑，修复并发竞争 Bug 并保持现有会话兼容。
```

也可以直接提问：
> 「帮我看看这个任务用哪个 skill、哪个模型和推理等级最合适，顺便写出提示词。」

默认按 **均衡模式（效果 × 效率）** 推荐；你也可以在请求中追加偏好：`quality`（极致质量优先）或 `fast`（极速低延迟优先）。

如需从命令行直接执行一体化环境盘点或按任务域（`coding`、`agentic`、`reasoning`、`frontend`、`research`、`math`、`domain_pro`、`writing`、`quick_edit`、`media`）查询榜单与确定性选型：

```bash
# 一体化盘点本地技能、模型与工作区上下文（紧凑投影 + 按任务预排）
python scripts/discover_env.py --all --context --compact --task "fix OAuth race condition" --json

# 显式指定任务域
python scripts/fetch_benchmarks.py --task-domain coding --json

# 从任务描述自动推断任务域，并输出选型理由链
python scripts/fetch_benchmarks.py --task "修复认证刷新流程里的并发竞争问题" --explain

# 只读本地缓存（紧凑投影 + 理由链，不联网）
python scripts/fetch_benchmarks.py --cache-only --compact --explain --json

# 针对指定模型执行确定性选型与推理等级推荐
python scripts/fetch_benchmarks.py --task "fix the auth race" --complexity high --preference balanced --query "Claude Opus 4.6" --compact --json

# 基于本地候选模型 JSON 执行确定性选型
python scripts/fetch_benchmarks.py --candidates-json models.json --task-domain coding --complexity medium --preference balanced --compact --json
```

### 榜单说明

- **已退役指标**：Artificial Analysis 已永久下线 `artificial_analysis_coding_index` 与 `artificial_analysis_agentic_index`，两者对所有模型恒为 `null`，本 Skill 绝不引用。针对 `coding` / `agentic` / `frontend` 域，脚本会先从实际返回数据中发现真实的专项评测分量，再回退到 Engineering / Intelligence Index。
- **`performance_v3`**：旧 `performance` 字段自 2026-12-10 起全部返回 `null`，因此生成速度与 TTFT 优先读取 `performance_v3`（保留旧字段兜底，并做键名别名兼容）。
- **分源与分类目缓存 TTL**：Artificial Analysis 与 LMArena 各自记录 `fetched_at`，LMArena 进一步按类目记录 `category_fetched_at` 与 `category_failed_at`（负缓存），切换任务域时只增量补拉缺失或过期类目；可用 `--aa-ttl-hours`、`--lmarena-ttl-hours` 与 `--timeout` 调整。

## 运行测试

```bash
python -m unittest discover -s tests -v
```

所有测试均使用隔离临时目录与 Mock HTTP 响应，不会读写你的真实主目录，也不依赖外部网络。GitHub Actions 会在 Ubuntu Python 3.10–3.13 + Windows Python 3.12 上运行同一套测试；推送 `v*` 标签会自动创建 GitHub Release。

### 版本号规则

发布版本号**完全来自 git tag**，仓库内不设版本号文件。发布工作流只接受严格 SemVer 标签：

- 格式：`vMAJOR.MINOR.PATCH`，例如 `v0.2.0`。不允许前导零、不允许多余段、不允许后缀（`v1.2`、`v01.2.3`、`v1.2.3-beta`、`vtest` 一律拒绝，不会发布任何 Release）。
- **在正式版之前，只接受 `v0.x.y` 标签。** 推送 `v1.0.0` 及以上会直接报错失败。
- 主版本号由 `.github/workflows/release.yml` 顶部的 `ALLOW_MAJOR` 开关控制（`"0"` = 仅预发布）。**只有在你明确要发正式版时**才把它改成 `"1"`；打开后 `v1.0.0` 及以上即可正常发布。

递增规则：**patch** 用于纯修复（无新参数、无新字段）；**minor** 用于向后兼容的新功能（新增 CLI 参数、新增 JSON 字段）；**major** 用于破坏性契约变更（重命名或删除 JSON 字段、删除 CLI 参数）。

## 开源协议

MIT
