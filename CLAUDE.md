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

## 测试

```bash
python3 -m pytest tests/ -v
```

## 架构（单阶段）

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
| `README.md` | 用户面向文档 |
| `requirements.txt` | Python 依赖 |
| `.env.example` | 环境变量模板 |
| `scripts/parse.py` | CLI 主入口 |
| `scripts/utils.py` | 工具函数 |
| `tests/test_parse.py` | parse 单元测试 |
| `tests/test_utils.py` | utils 单元测试 |
