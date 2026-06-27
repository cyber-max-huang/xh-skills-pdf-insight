# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# PDF Insight — PDF 解析命令行工具

基于 [TextIn xParse](https://docs.textin.com/xparse/v1/quickstart) 异步 API 的 PDF 解析 CLI 工具。将 PDF 转为 Markdown + JSON。

## 快速开始

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export TEXTIN_APP_ID="your-app-id"
export TEXTIN_SECRET_CODE="your-secret-code"
python3 scripts/parse.py --file document.pdf
```

## 架构（单文件 + 批量，共享核心）

**单文件模式** (`scripts/parse.py`)：

```
PDF 文件（本地路径 或 URL）
  │
  ▼
┌─────────────────────────────┐
│  scripts/parse.py (CLI)     │
│  1. 读取/下载 PDF            │
│  2. 上传 → TextIn xParse    │
│     异步 API → 轮询 → 下载   │
│  3. 保存 .md + .json        │
└─────────────────────────────┘
```

**批量模式** (`scripts/batch.py`)：

```
目录（递归扫描）
  │
  ▼
┌──────────────────────────────┐
│  scripts/batch.py            │
│  1. find_files() 扫描目录    │
│  2. 创建 XParseClient（复用） │
│  3. 对每个文件：              │
│     → parse_single_file()    │
│     （上传→轮询→下载→保存）   │
│  4. 生成 summary.json 汇总    │
└──────────────────────────────┘
```

两个模式共享 `parse_single_file()` 核心函数。全部走异步 API，避免 HTTP 超时。

### 健壮性要点

- **终态处理**：`_wait_for_job` 自行轮询 `get_job`，遇到任意终态（`completed`/`partial_completed`/`stopped`/`failed`/`deleted`）即返回，`failed` 视为失败，其余只要有 `result_url` 即可下载。不使用 SDK 的 `wait_job`（它只认 `completed`，对其余终态会轮询到超时）。
- **重试**：下载、轮询、查询均经 `retry_call` 带指数退避重试，仅重试网络错误与 429/5xx，4xx 立即失败（`_is_transient_http` / `_is_transient_api`）。
- **批量韧性**：断点续跑（`--skip-existing`，依据 `summary.json` + 输出文件幂等跳过）、`summary.json` 原子写入、Ctrl-C 优雅退出（退出码 130）、stem 去重、`--dry-run`、`--retries`。TextIn 异步任务并发上限为 2，`--workers` 自动 clamp。

## 默认 API 配置

硬编码于 `scripts/parse.py` 中的 `_DEFAULT_CAPABILITIES`：

| 配置项 | 值 |
|--------|-----|
| `include_hierarchy` | `true` |
| `include_table_structure` | `true` |
| `title_tree` | `true` |
| `table_view` | `markdown` |
| `force_engine` | `textin` |
| `parse_mode` | `auto` |
| `formula_level` | `1` |

可被 CLI 参数覆盖：`--engine`, `--parse-mode`, `--password`, `--page-range`。

## 关键文件

| 文件 | 用途 |
|------|------|
| `CLAUDE.md` | 本文件 |
| `SKILL.md` | Claude Code Skill 入口，使用 `${CLAUDE_SKILL_DIR}` 路径 |
| `README.md` | 用户面向文档 |
| `requirements.txt` | Python 运行时依赖 |
| `.env.example` | 环境变量模板 |
| `scripts/parse.py` | 单文件解析 CLI + 核心解析函数 `parse_single_file` |
| `scripts/batch.py` | 批量解析 CLI + 调度（扫描/并发/断点续跑/汇总） |
| `scripts/utils.py` | 工具函数（扫描、校验、重试、日志、env 加载） |

## Claude Code Skill 架构

本项目同时是一个 [Claude Code Skill](https://code.claude.com/docs/en/skills)，可通过 `/xh-pdf-insight` 命令调用，或由 Claude 在与 PDF 相关的对话中自动加载。

### 安装方式

```bash
# 用户安装：git clone + skills add
git clone https://github.com/cyber-max-huang/xh-skills-pdf-insight.git
cd xh-skills-pdf-insight
npx skills add .
```

`npx skills add .` 从本地路径安装时，`skills` CLI 会拷贝整个项目目录（排除 `.git`/`__pycache__`/`__pypackages__`），安装到 `~/.claude/skills/xh-pdf-insight/`。

### SKILL.md 路径说明

根 `SKILL.md` 使用 `${CLAUDE_SKILL_DIR}/scripts/parse.py` 等路径。`${CLAUDE_SKILL_DIR}` 在安装后自动解析为 `~/.claude/skills/xh-pdf-insight/`（全局安装），因此 `scripts/`、`requirements.txt` 等辅助文件在安装目录内均可用。

### 本地开发

在本仓库根目录下启动 Claude Code 时，根 `SKILL.md` 直接被识别（`skills` CLI 发现根目录的 SKILL.md 并自动加载）。开发时建议在 `.claude/settings.local.json` 中配置权限，避免每次都需要手动批准。
