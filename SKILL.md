---
name: xh-pdf-insight
description: Parse PDF files to clean Markdown + structured JSON via TextIn xParse async API. Use when the user asks to extract text, convert PDF to Markdown, analyze a document, or asks "what's in this PDF/file?"
when_to_use: |
  Trigger when the user: says "parse this PDF", "extract text from PDF", "convert PDF to markdown", "read this PDF", "what's in this file", "analyze this document", "OCR this PDF", "extract tables from PDF"; shares a .pdf file path; or asks about PDF content extraction. Also trigger for Word, PPT, Excel, and image files since the same API handles them.
argument-hint: [file-path-or-url]
allowed-tools: Bash(python3 *) Bash(pip *) Bash(source *) Bash(.venv/bin/python3 *) Bash(.venv/bin/pip *) Read
---

# PDF Insight — PDF 解析

ultrathink

Parse PDFs (local or URL) into **Markdown** (headings, tables, lists, formulas) + **JSON** (elements, coordinates, title tree, table structures). Also handles Word, PPT, Excel, images, and scanned documents via [TextIn xParse](https://docs.textin.com/xparse/v1/quickstart).

## Instructions

### 1. One-time setup

If `${CLAUDE_SKILL_DIR}/.venv` does not exist or `xparse_client` is not importable:

```bash
python3 -m venv ${CLAUDE_SKILL_DIR}/.venv
source ${CLAUDE_SKILL_DIR}/.venv/bin/activate
pip install -r ${CLAUDE_SKILL_DIR}/requirements.txt
```

Skip if already set up.

### 2. Verify credentials

Check for `TEXTIN_APP_ID` and `TEXTIN_SECRET_CODE` in this order:

1. **Environment variables**: run `echo $TEXTIN_APP_ID` to test
2. **Global config**: check if `~/.claude/.env` exists and run `grep TEXTIN_APP_ID ~/.claude/.env`
3. **Project `.env`**: check the current directory

If found in any of these sources, proceed. If not found anywhere:

> ⚠️ TextIn API credentials not found.
> 1. Visit https://www.textin.com/console/dashboard/setting
> 2. Copy your App ID + Secret Code
> 3. Add them to `~/.claude/.env` (recommended, shared across projects):
>    ```
>    TEXTIN_APP_ID=your-app-id
>    TEXTIN_SECRET_CODE=your-secret-code
>    ```
>    Or export them, or create a local `.env` from `${CLAUDE_SKILL_DIR}/.env.example`.
>
> Then try again.

Stop here if credentials are missing — do not proceed to parse.

### 3. Parse

Determine the input source from `$ARGUMENTS` or by asking the user. Always load credentials from `~/.claude/.env` if it exists before running the parse (the SDK needs them as environment variables):

**Local file:**
```bash
[ -f ~/.claude/.env ] && export $(grep -E '^TEXTIN_APP_ID=|^TEXTIN_SECRET_CODE=' ~/.claude/.env | xargs)
source ${CLAUDE_SKILL_DIR}/.venv/bin/activate
python3 ${CLAUDE_SKILL_DIR}/scripts/parse.py --file "$FILE" --output ./output/
```

**URL:**
```bash
[ -f ~/.claude/.env ] && export $(grep -E '^TEXTIN_APP_ID=|^TEXTIN_SECRET_CODE=' ~/.claude/.env | xargs)
source ${CLAUDE_SKILL_DIR}/.venv/bin/activate
python3 ${CLAUDE_SKILL_DIR}/scripts/parse.py --url "$URL" --output ./output/
```

**When to add flags** (only when the user asks or the situation demands):

| Flag | When |
|------|------|
| `--password <pwd>` | Encrypted PDF |
| `--page-range "1-5"` | Specific pages only |
| `--engine mineru` | Scanned/image-based PDFs |
| `--engine paddle_ocr` | Chinese/Asian-heavy documents |
| `--parse-mode scan` | Image-heavy, no text layer |
| `--parse-mode vlm` | Complex layouts, charts, mixed content |
| `--verbose` | Debugging a failed parse |
| `--timeout <seconds>` | Large documents (>100 pages) |

### 4. Handle errors

If the parse command exits non-zero or prints errors:

| Error | Action |
|-------|--------|
| `认证失败` / `AuthenticationError` | Tell user their App ID or Secret Code is wrong. Link to console. |
| `余额不足` / `InsufficientBalance` | Tell user to top up at TextIn console. |
| `文件过大` / `FileSizeError` | Suggest splitting the PDF or using a smaller file. |
| `等待超时` / `RequestTimeoutError` | Suggest retrying with `--timeout 3600` or simplifying the document. |
| Any other error | Relay the exact error message. Suggest `--verbose` for debugging. |

If the command succeeds but output is empty or missing `markdown`/`elements`, warn the user the document might be empty or unparseable.

### 5. Present results

Read `output/{stem}.md` and present a summary:

```
## 📄 {filename}

- **Pages**: {page_count}
- **Elements**: {element_count}
- **Output**: `output/{stem}.md` + `output/{stem}.json`

### Preview
{first 40-60 lines of markdown}
```

For large outputs, show a preview and offer to read more, search, or analyze specific sections.

### 6. Follow-up

Suggest only if relevant:
- Search for sections/tables in the output
- Convert markdown to formatted PDF: `/xh-md-to-pdf`
- Extract specific data from the JSON (tables, coordinates, structure)
- Translate content to another language

## Reference

| Mode | Best for |
|------|----------|
| `auto` (default) | General purpose |
| `scan` | Scanned/image PDFs |
| `parse` | Digital-native PDFs |
| `lite` | Fast, simple output |
| `vlm` | Complex layouts, charts |

| Engine | Strength |
|--------|----------|
| `textin` | Best overall, formulas, tables |
| `mineru` | Academic papers, open-source |
| `paddle_ocr` | Chinese/Asian OCR |

Source: `${CLAUDE_SKILL_DIR}/scripts/parse.py` (main), `${CLAUDE_SKILL_DIR}/scripts/utils.py` (utilities).
