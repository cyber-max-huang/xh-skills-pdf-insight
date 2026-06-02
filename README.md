# PDF Insight

基于 [TextIn xParse](https://docs.textin.com/xparse/v1/quickstart) 异步 API 的 PDF 解析命令行工具。将 PDF 文件转为：

- **Markdown**（LLM 友好，保留标题层级、表格、列表）  
- **JSON**（完整结构化数据，包含元素坐标、类型、层级关系）

## 快速开始

```bash
# 1. 安装依赖
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. 设置 API 凭证
cp .env.example .env
# 编辑 .env 填入你的真实凭证

# 3. 解析！
python3 scripts/parse.py --file document.pdf
```

API 凭证获取：前往 [TextIn 工作台 → 账号设置 → 开发者信息](https://www.textin.com/console/dashboard/setting)。

## 用法

```bash
# 基本用法
python3 scripts/parse.py --file report.pdf

# 指定输出目录
python3 scripts/parse.py -f document.pdf -o ./results/

# 从 URL 下载后解析
python3 scripts/parse.py --url "https://example.com/report.pdf"

# 加密 PDF
python3 scripts/parse.py --file encrypted.pdf --password "your-password"

# 只解析前 10 页
python3 scripts/parse.py --file huge.pdf --page-range "1-10"

# 使用 MinerU 引擎 + scan 模式（适合扫描件）
python3 scripts/parse.py --file scanned.pdf --engine mineru --parse-mode scan

# 调试模式（显示 SDK 内部 HTTP 日志）
python3 scripts/parse.py -f doc.pdf -v
```

## 参数说明

| 参数 | 简写 | 类型 | 默认值 | 说明 |
|------|------|------|--------|------|
| `--file` | `-f` | string | — | 本地文档路径（PDF、图片、Word 等） |
| `--url` | `-u` | string | — | 在线文档 URL |
| `--output` | `-o` | string | `./output` | 输出目录 |
| `--password` | | string | — | 加密 PDF 的密码 |
| `--parse-mode` | | string | `auto` | 解析模式：`auto` / `scan` / `parse` / `lite` / `vlm` |
| `--engine` | | string | `textin` | 解析引擎：`textin` / `mineru` / `paddle_ocr` |
| `--page-range` | | string | 全部 | 页码范围，如 `"1-5"` 或 `"1-2,4-6"` |
| `--timeout` | | int | `1800` | 异步等待超时（秒） |
| `--poll-interval` | | int | `5` | 状态轮询间隔（秒） |
| `--verbose` | `-v` | flag | 关闭 | 显示调试信息和 SDK 日志 |

`--file` 和 `--url` 必须二选一。

## 输出

### 文件

| 文件 | 说明 |
|------|------|
| `{stem}.md` | Markdown 全文。标题层级（H1-H6）、表格（GitHub 风格）、列表、加粗/斜体、行内公式（LaTeX） |
| `{stem}.json` | 完整 API 返回。包含 elements、title_tree、metadata、table_structure、坐标等 |

文件名为源文件名去除扩展名、空格转下划线、特殊字符安全化处理。例如 `关于举办...线上研修班.pdf.pdf` → `关于举办_...线上研修班.md`。

### JSON 中包含的内容

| 字段 | 说明 |
|------|------|
| `elements[].type` | Title / NarrativeText / Table / Image / Header / Footer / … |
| `elements[].text` | 元素文本 |
| `elements[].page_number` | 所在页码 |
| `elements[].coordinates` | 归一化四点坐标（左上→右上→右下→左下，[0,1] 范围） |
| `elements[].metadata` | 父子关系（parent_id, children_ids）、跨页续接标记 |
| `title_tree` | 文档目录树（层级、页码） |
| `elements[].table_structure` | 表格 JSON 结构（行列数、每个单元格的 row_span/col_span） |
| `metadata` | 文件名、类型、总页数 |

## 配置

### 默认解析配置

以下能力开关在脚本中硬编码（经确认的最优配置）：

| 配置项 | 值 | 说明 |
|--------|-----|------|
| `include_hierarchy` | ✅ | 元素间父子关系 |
| `include_table_structure` | ✅ | 表格行列/单元格结构 |
| `title_tree` | ✅ | 文档目录树 |
| `table_view` | `markdown` | 表格用 Markdown 格式 |
| `parse_mode` | `auto` | 引擎自动选择解析方式 |
| `force_engine` | `textin` | TextIn 自研引擎 |
| `formula_level` | `1`（增强） | 公式识别增强 |

### 自定义配置

通过 CLI 参数覆盖：`--parse-mode`, `--engine`, `--password`, `--page-range`。

## 开发

### 项目结构

```
pdf-insight/
├── README.md
├── CLAUDE.md              # 项目内部参考
├── requirements.txt
├── .env.example           # 环境变量模板
├── .gitignore
├── scripts/
│   ├── __init__.py
│   ├── parse.py           # CLI 主入口
│   └── utils.py           # 工具函数
└── tests/
    ├── __init__.py
    ├── test_utils.py       # 工具函数单元测试
    └── test_parse.py       # 配置/校验单元测试
```

### 运行测试

```bash
python3 -m pytest tests/ -v
```

### 架构

```
PDF 文件（本地 / URL）
  │
  ▼
┌─────────────────────────────┐
│  scripts/parse.py           │
│  1. 读取或下载 PDF           │
│  2. 上传 → TextIn xParse    │
│     异步 API（create_job）   │
│  3. 轮询状态（wait_job）     │
│  4. 下载结果（result_url）   │
│  5. 校验 & 保存 .md + .json  │
└─────────────────────────────┘
```

全部走异步 API，避免 HTTP 超时。代码路径统一，不区分文件大小。

## 依赖

- **[xparse-client](https://pypi.org/project/xparse-client/)** — TextIn 官方 Python SDK
- **[httpx](https://www.python-httpx.org/)** — HTTP 客户端（下载 URL/结果）
- **[python-dotenv](https://pypi.org/project/python-dotenv/)** — .env 文件读取
- **[pytest](https://docs.pytest.org/)** — 测试框架（仅开发依赖）

## 许可证

MIT
