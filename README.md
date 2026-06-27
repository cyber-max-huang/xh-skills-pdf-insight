# PDF Insight

> Claude Code Skill — 将 PDF 解析为干净 Markdown + 结构化 JSON，由 [TextIn xParse](https://docs.textin.com/xparse/v1/quickstart) 异步 API 驱动。

在 Claude Code 中通过对话或 `/xh-pdf-insight` 命令，将 PDF（以及 Word、PPT、Excel、图片、扫描件）转换为：

- **Markdown** — 标题层级、表格、列表、行内格式、LaTeX 公式，直接喂给 LLM
- **JSON** — 完整结构化数据：元素类型、坐标、目录树、表格结构、父子关系

## 快速开始

```bash
# 1. 安装 Skill
npx skills install xh-skills-pdf-insight

# 2. 设置 API 凭证（推荐：全局配置，所有项目共享）
cat >> ~/.claude/.env << 'EOF'
TEXTIN_APP_ID=你的 App ID
TEXTIN_SECRET_CODE=你的 Secret Code
EOF

#   也可使用环境变量或项目级 .env（Skill 会按 ~/.claude/.env → 环境变量 → .env 顺序查找）

# 3. 在 Claude Code 中使用
#    直接说："解析这个 PDF" 或 "/xh-pdf-insight report.pdf"
```

> 📌 API 凭证获取：前往 [TextIn 工作台 → 账号设置 → 开发者信息](https://www.textin.com/console/dashboard/setting)。

## 安装

### 方式一：npx skills（推荐）

```bash
npx skills install xh-skills-pdf-insight
```

安装后，Skill 位于 `~/.claude/skills/xh-pdf-insight/`，在**所有项目**中均可使用。

### 方式二：手动安装

```bash
mkdir -p ~/.claude/skills/xh-pdf-insight
cp SKILL.md ~/.claude/skills/xh-pdf-insight/
cp -r scripts/ ~/.claude/skills/xh-pdf-insight/
cp requirements.txt .env.example ~/.claude/skills/xh-pdf-insight/
```

### 方式三：项目级安装

将仓库克隆到项目中，Skill 通过 `.claude/skills/xh-pdf-insight/SKILL.md` 自动发现：

```bash
git clone https://github.com/xhuang68/xh-skills-pdf-insight.git
cd xh-skills-pdf-insight
# 在该项目目录内启动 Claude Code 即可使用
```

## 在 Claude Code 中使用

### 自然语言触发

Claude 识别到以下意图时会自动加载 Skill：

> "帮我解析这份 PDF" · "提取这个文档的文字" · "把这个 PDF 转成 Markdown" · "这文件里面有什么内容" · "分析这份报告的结构" · "OCR 这份扫描件" · "提取 PDF 里的表格" · "把这个目录下的 PDF 全解析了" · "批量解析这些文档"

### 斜杠命令

```text
# 单文件
/xh-pdf-insight report.pdf
/xh-pdf-insight https://example.com/document.pdf
/xh-pdf-insight --engine mineru --parse-mode scan scanned.pdf

# 批量（传入目录 → 递归扫描，并发解析，输出 summary.json 汇总）
/xh-pdf-insight ./pdfs/
/xh-pdf-insight ./pdfs/ --flat --skip-existing
```

传入目录时自动走批量模式（`batch.py`）；传入单文件或 URL 走单文件模式（`parse.py`）。

### Claude 会自动完成

1. **环境准备**（首次使用） — 创建 Python 虚拟环境并安装依赖
2. **凭证检查** — 若未配置 API 凭证会给出明确指引
3. **解析执行** — 上传 PDF → 异步解析 → 下载结果
4. **结果呈现** — 在对话中直接展示内容摘要和预览
5. **后续建议** — 搜索、翻译、格式转换等

解析过程中你不需要手动执行任何命令，Claude 会处理所有步骤。

### 支持的参数

在对话中提出需求，Claude 会映射到对应参数：

| 需求 | 映射参数 |
|------|----------|
| 加密 PDF | `--password <密码>` |
| 只要前几页 | `--page-range "1-5"` |
| 扫描件/图片 PDF | `--engine mineru` 或 `--parse-mode scan` |
| 中文为主的文档 | `--engine paddle_ocr` |
| 复杂排版/图表 | `--parse-mode vlm` |
| 大文件（>100页） | `--timeout 3600` |
| 解析出错需要调试 | `--verbose` |
| 批量解析整个目录 | 传目录路径 → 自动走 `batch.py` |
| 中断后续跑/跳过已解析 | `--skip-existing`（批量） |
| 先预览要处理哪些文件 | `--dry-run`（批量） |
| 输出不分文件子目录 | `--flat`（批量） |
| 批量日志写文件 | `--log-file ./run.log`（批量） |

## CLI 独立使用

Skill 也可以脱离 Claude Code 作为命令行工具使用：

```bash
# 安装依赖
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 本地文件
python3 scripts/parse.py --file document.pdf

# 指定输出目录
python3 scripts/parse.py -f document.pdf -o ./results/

# 在线 URL
python3 scripts/parse.py --url "https://example.com/report.pdf"

# 加密 PDF
python3 scripts/parse.py --file encrypted.pdf --password "your-password"

# 指定页码范围
python3 scripts/parse.py --file huge.pdf --page-range "1-10"

# 切换引擎 + 模式
python3 scripts/parse.py --file scanned.pdf --engine mineru --parse-mode scan

# 调试
python3 scripts/parse.py -f doc.pdf -v
```

### CLI 参数一览

| 参数 | 简写 | 默认值 | 说明 |
|------|------|--------|------|
| `--file` | `-f` | — | 本地文档路径（PDF/Word/PPT/Excel/图片） |
| `--url` | `-u` | — | 在线文档 URL |
| `--output` | `-o` | `./output` | 输出目录 |
| `--password` | | — | 加密 PDF 的密码 |
| `--parse-mode` | | `auto` | `auto` / `scan` / `parse` / `lite` / `vlm` |
| `--engine` | | `textin` | `textin` / `mineru` / `paddle_ocr` |
| `--page-range` | | 全部 | 页码范围，如 `"1-5"` 或 `"1-2,4-6"` |
| `--timeout` | | `1800` | 异步等待超时（秒） |
| `--poll-interval` | | `5` | 状态轮询间隔（秒） |
| `--verbose` | `-v` | 关闭 | 调试输出 |

`--file` 和 `--url` 必须二选一。

### 批量解析

递归扫描目录，解析其中所有文档文件（PDF/Word/PPT/Excel/图片），默认 2 并发，生成 `summary.json` 汇总：

```bash
# 递归扫描目录（默认 2 并发，TextIn 并发上限）
python3 scripts/batch.py --dir ./pdfs/

# 串行
python3 scripts/batch.py --dir ./docs/ -o ./results/ --workers 1

# 扁平输出（不分文件子目录）
python3 scripts/batch.py --dir ./pdfs/ --flat

# 断点续跑：跳过已成功解析的文件（崩溃/中断后接着跑，不重复消耗配额）
python3 scripts/batch.py --dir ./pdfs/ --skip-existing

# 只预览将处理哪些文件，不调用 API
python3 scripts/batch.py --dir ./pdfs/ --dry-run

# 遇错即停 + 失败重试 3 次 + 日志写文件
python3 scripts/batch.py --dir ./pdfs/ --stop-on-error --retries 3 --log-file ./run.log

# 共享解析参数
python3 scripts/batch.py --dir ./scanned/ --engine mineru --parse-mode scan
```

> **并发上限**：TextIn xParse 异步任务并发上限为 **2**。`--workers` 默认 2（满并发），超过 2 会被自动 clamp 到 2 并告警，避免触发限流（429）。

#### 批量参数一览

| 参数 | 简写 | 默认值 | 说明 |
|------|------|--------|------|
| `--dir` | `-d` | **必填** | 要扫描的目录（递归） |
| `--output` | `-o` | `./batch_output` | 输出根目录 |
| `--workers` | `-w` | `2` | 并发 worker 数（上限 2） |
| `--retries` | | `2` | 单文件解析失败的整体重试次数 |
| `--flat` | | 关闭 | 扁平输出，所有文件直接输出到 output 目录 |
| `--stop-on-error` | | 关闭 | 遇到第一个失败立即中断 |
| `--skip-existing` | | 关闭 | 断点续跑：跳过已成功解析的文件 |
| `--dry-run` | | 关闭 | 只预览将处理的文件，不调用 API |
| `--password` | | — | 加密 PDF 的密码（所有文件共用） |
| `--parse-mode` | | `auto` | `auto` / `scan` / `parse` / `lite` / `vlm` |
| `--engine` | | `textin` | `textin` / `mineru` / `paddle_ocr` |
| `--page-range` | | 全部 | 页码范围，所有文件共用 |
| `--timeout` | | `1800` | 单文件异步等待超时（秒） |
| `--poll-interval` | | `5` | 状态轮询间隔（秒） |
| `--verbose` | `-v` | 关闭 | 调试输出 |
| `--log-file` | | — | 额外把日志写入指定文件（UTF-8，追加） |

#### 大批量健壮性

- **断点续跑** (`--skip-existing`)：依据 `summary.json` + 输出文件判断已成功解析的文件并跳过，多次运行幂等。崩溃/中断后可接着跑，不重复消耗 API 配额。
- **增量汇总**：`summary.json` 每完成一个文件就**原子写入**一次（写临时文件再 rename），中途被杀也不丢已完成结果。
- **Ctrl-C 优雅退出**：中断时取消未开始的任务、保存已完成结果并以退出码 **130** 立即退出。被中断的在跑任务可用 `--skip-existing` 续跑补回。
- **失败重试** (`--retries`，默认 2)：单文件解析失败后整体重试，覆盖瞬时网络抖动、限流。下载/轮询仅重试网络错误与 429/5xx，4xx 立即失败。
- **stem 去重**：不同源文件清理后若产生相同 stem，自动追加 `_2`/`_3`，杜绝静默覆盖。

#### 批量输出结构

```
batch_output/
├── summary.json            ← 批处理汇总（成功/失败列表、耗时等）
├── report/
│   ├── report.md
│   └── report.json
└── ...
```

使用 `--flat` 时，所有 `.md` 和 `.json` 直接输出到 `batch_output/` 下。

## 输出

每次解析生成两个文件，存放在 `./output/` 目录下：

| 文件 | 内容 |
|------|------|
| `{stem}.md` | Markdown 全文。保留 H1-H6 标题层级、GitHub 风格表格、列表、加粗/斜体、LaTeX 行内公式 |
| `{stem}.json` | 完整 API 响应。包含 elements 数组、title_tree、table_structure、metadata、坐标数据 |

文件名由源文件名自动生成（空格 → 下划线，特殊字符安全化）。例如 `关于举办...研修班.pdf` → `关于举办_...研修班.md`。

### JSON 结构摘要

| 字段 | 内容 |
|------|------|
| `elements[]` | 每个元素的 type、text、page_number、coordinates（四点归一化坐标）、metadata（父子关系） |
| `title_tree` | 文档目录树，含层级与页码 |
| `elements[].table_structure` | 表格单元格结构，含 row_span / col_span |
| `markdown` | 全文 Markdown 字符串 |
| `metadata` | 文件名、类型、总页数 |

## 引擎与解析模式

### 引擎

| 引擎 | 特点 |
|------|------|
| `textin`（默认） | 综合最佳：公式识别、表格结构、多语言 |
| `mineru` | 开源引擎，学术论文效果好 |
| `paddle_ocr` | 中文/亚洲文字 OCR 能力强 |

### 解析模式

| 模式 | 适用场景 |
|------|----------|
| `auto`（默认） | 通用，引擎自动选择策略 |
| `scan` | 扫描件、图片型 PDF |
| `parse` | 带文本层的数字原生 PDF |
| `lite` | 快速提取，输出简洁 |
| `vlm` | 复杂排版、图表、混合内容 |

## 默认配置

脚本已硬编码经确认的最优配置，无需手动调整：

| 配置项 | 值 |
|--------|-----|
| `include_hierarchy` | ✅ 元素父子关系 |
| `include_table_structure` | ✅ 表格行列/单元格结构 |
| `title_tree` | ✅ 文档目录树 |
| `table_view` | `markdown` |
| `formula_level` | `1`（增强公式识别） |

可通过 CLI 参数覆盖的有：`--engine`、`--parse-mode`、`--password`、`--page-range`。

## 项目结构

```
xh-skills-pdf-insight/
├── SKILL.md                          # Skill 入口（npm 发布版）
├── package.json                      # npm 包清单
├── README.md                         # 本文件
├── CLAUDE.md                         # 开发参考
├── requirements.txt                  # Python 运行时依赖
├── requirements-dev.txt              # 开发依赖（含 pytest）
├── .env.example                      # 凭证模板
├── scripts/
│   ├── parse.py                      # 单文件解析 CLI + 核心解析函数
│   ├── batch.py                      # 批量解析 CLI + 调度
│   └── utils.py                      # 工具函数（扫描/重试/日志）
├── tests/
│   ├── test_parse.py                 # parse 单元测试
│   ├── test_batch.py                 # batch 单元测试
│   └── test_utils.py                 # utils 单元测试
└── .claude/
    └── skills/xh-pdf-insight/SKILL.md   # 本地开发用 Skill
```

## 依赖

运行时（`requirements.txt`）：

| 包 | 用途 |
|----|------|
| [xparse-client](https://pypi.org/project/xparse-client/) | TextIn 官方 Python SDK |
| [httpx](https://www.python-httpx.org/) | HTTP 客户端（URL 下载/结果获取） |
| [python-dotenv](https://pypi.org/project/python-dotenv/) | `.env` 文件读取 |

开发（`requirements-dev.txt`，生产无需安装）：

| 包 | 用途 |
|----|------|
| [pytest](https://docs.pytest.org/) | 测试框架 |

## 许可证

MIT
