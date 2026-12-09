# guide

[English](README.md) | [简体中文](README.zh-CN.md)

装了一堆 Skill，面对十几个模型和不同思考深度，每次开工前总纠结该选哪个、提示词怎么写？直接叫 `/guide`——它会基于你当前环境里**真正可用**的技能与模型，帮你挑出最佳组合，并生成一段贴合项目的精准提示词，复制就能开干。

## 核心能力

- **找对 Skill（连隐藏的手动技能也不漏）**：Agent 的系统提示词通常会隐藏 `disable-model-invocation: true` 的手动技能。`guide` 直接扫描工作区和当前 Agent 的技能目录，确保 `/implement`、`/grill-me` 这类高价值手动 Skill 不会被漏掉。
- **选对模型与推理等级（零幻觉，有据可依）**：探测当前 Agent 真实可用的模型与推理等级（绝不凭空编造你没有的模型），再以 **Artificial Analysis** 专项榜单为主、**LMArena** 细分榜单为辅，为你权衡出最佳的 **效果 × 效率** 组合。
- **生成可直接开干的精准 Prompt**：轻量扫描项目上下文（`AGENTS.md`、项目清单、目录结构），结合目标 Skill 的规范与选定的推理等级（`low` / `medium` / `high` / `xhigh` / `max`）输出可直接复制执行的提示词。
- **零第三方依赖**：纯 Python 3.10+ 标准库实现，在受限终端沙箱下也内置了完整的 Agent 工具回退方案。

## 实战示例

**你输入：**

```text
/guide 重构项目里的 OAuth 令牌刷新逻辑，修复并发竞争 Bug，同时保持现有会话兼容。
```

**`guide` 输出：**

> **1. 推荐 Skill**
> `/diagnosing-bugs`（先定位并发竞争根因）→ `/tdd` *（手动技能）* 用测试驱动完成修复。
>
> **2. 推荐模型与推理等级**
> `Claude Opus 4.6` · `high` 推理等级 *（从你当前可用模型中选出，`balanced` 模式）*
>
> **3. 榜单依据**
> 在你的可用模型中，Artificial Analysis 编程与推理评测排名领先且输出速度稳健，LMArena `code` 榜交叉印证；`high` 档足以覆盖跨文件并发修复，又无需承担 `max` 档的额外等待开销。
>
> **4. 可直接复制的提示词**
> ```text
> /tdd 重构 `src/auth/` 下的 OAuth 令牌刷新流程，修复并发刷新竞争问题：
> 1. 先编写一个失败的并发测试，复现两个过期请求同时触发重复刷新的场景；
> 2. 为令牌刷新引入 single-flight / 互斥协调机制，同时保持现有会话 Cookie 与 Refresh Token 兼容性不变；
> 3. 运行认证模块测试集，确认既有会话行为无回归。
> ```

## 快速安装

### 方式一：一行命令安装

```bash
npx skills add strange978/guide
```

### 方式二：Git Clone 或手动复制（任意 Agent 通用）

将本仓库克隆或复制到对应 Agent 的 Skills 目录即可：

```bash
git clone https://github.com/strange978/guide.git ~/.agents/skills/guide
```

常见 Agent 的 Skills 目录路径：

| Agent | 全局路径 | 项目路径 |
| :--- | :--- | :--- |
| **通用 / 共享** | `~/.agents/skills/guide` | `.agents/skills/guide` |
| **Claude Code** | `~/.claude/skills/guide` | `.claude/skills/guide` |
| **Codex** | `~/.codex/skills/guide` | `.codex/skills/guide` |
| **Cursor** | `~/.cursor/skills/guide` | `.cursor/skills/guide` |
| **Antigravity** | `~/.agents/skills/guide` 或 `~/.gemini/skills/guide` | `.agents/skills/guide` |
| **Gemini CLI** | `~/.gemini/skills/guide` | `.gemini/skills/guide` |

## 日常用法

在任意支持的 Agent 中，用斜杠命令或自然语言触发均可：

```text
/guide 给 webhook 接口加上限流保护，并确保重试请求具备幂等性。
```

也可以直接提问：
> 「帮我看看这个任务用哪个 skill、哪个模型和推理等级最合适，顺便写出提示词。」

### 偏好模式

- **`balanced`（默认）**：综合 **效果 × 效率** 的均衡推荐。
- **`quality`**：极致质量优先，适合高难度、核心架构或高风险改动。
- **`fast`**：极速低延迟优先，适合小改动、快速排查与高频迭代。

需要切换时，在提问里顺手带上 `quality` 或 `fast` 即可。

## 可选增强配置

**不配置也能直接开箱使用。** 以下两项可选配置只是为了让模型匹配更精准、榜单更新更顺畅。

### 1. 个人模型档案（针对仅 UI 可见模型列表的 Agent）

Antigravity 桌面端 / IDE、Claude Code、Cursor 等 Agent 的模型下拉框不会写入可读本地文件。想让 `guide` 严格从你账号实际可用的模型里挑选，有两种方式：

- **交互建档（最省心）**：首次直接运行 `/guide`，按提示确认一遍即可，它会自动帮你保存到 `~/.agents/guide/models.json`。
- **手动生成模板**：在 Skill 目录之外生成模板，编辑填入你的可用模型与推理等级，并将 `"is_template"` 改为 `false` 确认生效：

```bash
python scripts/discover_env.py --init-profile
```

由于 `~/.agents/guide/models.json` 存放在 Skill 目录之外，后续更新 `guide` 时不会被覆盖。

### 2. Artificial Analysis API Key

在环境变量中配置 `ARTIFICIAL_ANALYSIS_API_KEY` 即可直连 Artificial Analysis API v2 拉取最新数据（免费层 Key 也自动支持）。不配置时，`guide` 会自动通过本地缓存（`~/.agents/guide/leaderboard-cache.json`）与联网回退正常工作。

<details>
<summary><strong>进阶 CLI 用法</strong>（面向进阶用户的脚本直调命令）</summary>

你可以直接运行内置脚本进行本地环境盘点、跨 Agent 技能审计，或按任务域（`coding`、`agentic`、`reasoning`、`frontend`、`research`、`math`、`domain_pro`、`writing`、`quick_edit`、`media`）查询榜单与确定性选型：

```bash
# 一体化盘点本地技能、模型与工作区上下文（紧凑投影 + 按任务预排）
python scripts/discover_env.py --all --context --compact --task "fix OAuth race condition" --json

# 跨所有已知 Agent 目录审计全部技能
python scripts/discover_env.py --agent all --skills --compact --json

# 显式指定任务域拉取榜单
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

缓存有效期与请求超时可通过 `--aa-ttl-hours`、`--lmarena-ttl-hours` 和 `--timeout` 调整。

</details>

## 运行测试

```bash
python -m unittest discover -s tests -v
```

所有测试均在离线环境下运行，使用隔离临时目录与 Mock HTTP 响应，不依赖网络，也不会改动你的真实主目录。

## 开源协议

MIT
