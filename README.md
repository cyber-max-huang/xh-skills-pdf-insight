# PDF Insight

> Claude Code Skill — 将 PDF 解析为干净 Markdown + 结构化 JSON，由 [TextIn xParse](https://docs.textin.com/xparse/v1/quickstart) 异步 API 驱动。

在 Claude Code 中通过对话或 `/xh-pdf-insight` 命令，将 PDF（以及 Word、PPT、Excel、图片、扫描件）转换为：

- **Markdown** — 标题层级、表格、列表、行内格式、LaTeX 公式，直接喂给 LLM
- **JSON** — 完整结构化数据：元素类型、坐标、目录树、表格结构、父子关系

## 快速开始

```bash
# 1. 安装 Skill
npx skills install xh-skills-pdf-insight

# 2. 设置 API 凭证（二选一）
#    方式 A：环境变量（推荐）
export TEXTIN_APP_ID="你的 App ID"
export TEXTIN_SECRET_CODE="你的 Secret Code"

#    方式 B：在项目根目录创建 .env 文件
cp ~/.claude/skills/xh-pdf-insight/.env.example .env
# 编辑 .env 填入真实凭证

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

> "帮我解析这份 PDF" · "提取这个文档的文字" · "把这个 PDF 转成 Markdown" · "这文件里面有什么内容" · "分析这份报告的结构" · "OCR 这份扫描件" · "提取 PDF 里的表格"

### 斜杠命令

```text
/xh-pdf-insight report.pdf
/xh-pdf-insight https://example.com/document.pdf
/xh-pdf-insight --engine mineru --parse-mode scan scanned.pdf
```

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
├── requirements.txt                  # Python 依赖
├── .env.example                      # 凭证模板
├── scripts/
│   ├── parse.py                      # CLI 主入口
│   └── utils.py                      # 工具函数
├── tests/
│   ├── test_parse.py                 # parse 单元测试（74 tests）
│   └── test_utils.py                 # utils 单元测试
└── .claude/
    └── skills/xh-pdf-insight/SKILL.md   # 本地开发用 Skill
```

## 依赖

| 包 | 用途 |
|----|------|
| [xparse-client](https://pypi.org/project/xparse-client/) | TextIn 官方 Python SDK |
| [httpx](https://www.python-httpx.org/) | HTTP 客户端（URL 下载/结果获取） |
| [python-dotenv](https://pypi.org/project/python-dotenv/) | `.env` 文件读取 |
| [pytest](https://docs.pytest.org/) | 测试框架（仅开发依赖） |

## 许可证

MIT
