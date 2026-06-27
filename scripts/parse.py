"""PDF 解析命令行工具 — 基于 TextIn xParse 异步 API.

用法:
    python3 scripts/parse.py --file document.pdf
    python3 scripts/parse.py --file document.pdf --output ./my_output/
    python3 scripts/parse.py --url "https://example.com/doc.pdf"
    python3 scripts/parse.py --file encrypted.pdf --password "secret123"

环境变量:
    TEXTIN_APP_ID        TextIn 平台 App ID（必填）
    TEXTIN_SECRET_CODE   TextIn 平台 Secret Code（必填）

    前往 https://www.textin.com/console/dashboard/setting 获取。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# 当以 `python3 scripts/parse.py` 方式运行时，确保 scripts 包可导入
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR.parent))

from scripts.utils import (
    ensure_output_dir,
    format_file_size,
    load_env,
    retry_call,
    setup_logger,
    suppress_sdk_logging,
    validate_file,
    validate_output_stem,
)

# ---------------------------------------------------------------------------
# 默认配置（与用户确认的最终方案 —— 见 CLAUDE.md）
# ---------------------------------------------------------------------------

_DEFAULT_CAPABILITIES: dict = {
    "include_hierarchy": True,
    "include_table_structure": True,
    "title_tree": True,
    "table_view": "markdown",
}

_DEFAULT_ENGINE = "textin"
_DEFAULT_PARSE_MODE = "auto"
_DEFAULT_FORMULA_LEVEL = 1


# ---------------------------------------------------------------------------
# 可重试判定
# ---------------------------------------------------------------------------

def _is_transient_http(exc: BaseException) -> bool:
    """HTTP 下载错误是否值得重试：网络错误 + 429/5xx 重试，其余 4xx 不重试。"""
    import httpx
    if isinstance(exc, httpx.RequestError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (429, 500, 502, 503, 504)
    return False


def _is_transient_api(exc: BaseException) -> bool:
    """SDK API 错误是否值得重试：限流/5xx/无状态码（网络类）重试，4xx 不重试。"""
    from xparse_client.exceptions import APIError
    if isinstance(exc, APIError):
        sc = getattr(exc, "status_code", None)
        return sc is None or sc in (429, 500, 502, 503, 504)
    return True  # 非 APIError（如网络异常）默认重试


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """构建 argparse 参数解析器."""
    parser = argparse.ArgumentParser(
        description="PDF 解析工具 — 调用 TextIn xParse 异步 API，将 PDF 转为 Markdown + JSON。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  python3 scripts/parse.py --file report.pdf
  python3 scripts/parse.py --file doc.pdf -o ./out/ --page-range "1-5"
  python3 scripts/parse.py --url "https://example.com/doc.pdf" --engine paddle_ocr""",
    )

    # 输入源（二选一）
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", "-f", help="本地 PDF（或其他文档）路径")
    src.add_argument("--url", "-u", help="在线文档 URL（会先下载到内存再上传）")

    # 选项
    parser.add_argument("--output", "-o", default="./output",
                        help="输出目录（默认 ./output）")
    parser.add_argument("--password", help="加密 PDF 的密码")
    parser.add_argument("--parse-mode", choices=["auto", "scan", "parse", "lite", "vlm"],
                        default=_DEFAULT_PARSE_MODE,
                        help=f"PDF 解析模式（默认 {_DEFAULT_PARSE_MODE}）")
    parser.add_argument("--engine", choices=["textin", "mineru", "paddle_ocr"],
                        default=_DEFAULT_ENGINE,
                        help=f"解析引擎（默认 {_DEFAULT_ENGINE}）")
    parser.add_argument("--page-range", help='页码范围，如 "1-5" 或 "1-2,4-6"')
    parser.add_argument("--timeout", type=int, default=1800,
                        help="异步等待超时秒数（默认 1800）")
    parser.add_argument("--poll-interval", type=int, default=5,
                        help="轮询间隔秒数（默认 5）")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="调试输出（同时显示 SDK 内部日志）")

    return parser


# ---------------------------------------------------------------------------
# 配置构建
# ---------------------------------------------------------------------------

def build_config(
    password: str | None,
    parse_mode: str,
    engine: str,
    page_range: str | None,
) -> "ParseConfig":
    """把 CLI 参数拼成 SDK ParseConfig.

    Args:
        password: PDF 密码（可选）
        parse_mode: 解析模式（auto / scan / parse / lite / vlm）
        engine: 解析引擎（textin / mineru / paddle_ocr）
        page_range: 页码范围（可选）
    """
    from xparse_client import EngineConfig, ParseConfig, Scope
    from xparse_client.models.parse import Capabilities, DocumentConfig

    # 能力开关
    caps = Capabilities(**_DEFAULT_CAPABILITIES)

    # 引擎参数
    engine_params: dict[str, object] = {}
    if parse_mode != "auto":
        engine_params["parse_mode"] = parse_mode
    if _DEFAULT_FORMULA_LEVEL:
        engine_params["formula_level"] = _DEFAULT_FORMULA_LEVEL

    eng = EngineConfig(
        force_engine=engine if engine != _DEFAULT_ENGINE else None,
        engine_params=engine_params if engine_params else None,
    )

    # 文档级配置（仅在有密码时设置）
    doc = DocumentConfig(password=password) if password else None

    # 页面范围（仅在有指定时设置）
    scope = Scope(page_range=page_range) if page_range else None

    return ParseConfig(capabilities=caps, config=eng, document=doc, scope=scope)


# ---------------------------------------------------------------------------
# 输入读取
# ---------------------------------------------------------------------------

def _read_file_bytes(file_arg: str) -> tuple[bytes, str]:
    """读取本地文件，返回 (bytes, filename)。

    Raises:
        FileNotFoundError: 文件不存在
        PermissionError: 文件不可读
        ValueError: 路径不是文件
    """
    path = validate_file(file_arg)
    data = path.read_bytes()
    if not data:
        raise ValueError(f"文件为空: {path}")
    return data, path.name


def _download_url(url: str, logger) -> tuple[bytes, str]:
    """下载远程 URL，返回 (bytes, filename)。

    Raises:
        RuntimeError: 下载失败或 HTTP 错误
    """
    import httpx

    logger.info("正在下载: %s", url)

    def _do_download() -> bytes:
        with httpx.Client(timeout=300, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
        return resp.content

    try:
        data = retry_call(_do_download, retries=3, base_delay=2.0, retry_on=_is_transient_http,
                          logger=logger, what="下载文档")
    except httpx.HTTPStatusError as e:
        raise RuntimeError(f"HTTP {e.response.status_code}: 下载失败") from e
    except httpx.RequestError as e:
        raise RuntimeError(f"网络请求失败: {e}") from e

    if not data:
        raise RuntimeError("下载的文件为空")

    # 从 URL 路径推断文件名
    filename = url.rstrip("/").rsplit("/", 1)[-1] or "document.pdf"
    if "?" in filename:
        filename = filename.split("?")[0]
    if not filename:
        filename = "document.pdf"
    # 如果 URL 路径没有文件扩展名，补上 .pdf
    if "." not in filename.rsplit("/", 1)[-1]:
        filename = f"{filename}.pdf"

    logger.info("下载完成，大小 %s", format_file_size(len(data)))
    return data, filename


# ---------------------------------------------------------------------------
# API 交互
# ---------------------------------------------------------------------------

def _create_job(client, file_data: bytes, filename: str, config, logger):
    """创建异步解析任务，返回 job_id 字符串。

    如果 SDK 抛出已知异常（认证失败、余额不足、文件超大等），会输出友好信息。
    返回 None 表示失败。
    """
    from xparse_client.exceptions import (
        APIError,
        AuthenticationError,
        FileSizeError,
        InsufficientBalanceError,
    )

    logger.info("创建异步解析任务（文件: %s，大小: %s）...",
                filename, format_file_size(len(file_data)))
    try:
        job = client.parse.create_job(file=file_data, filename=filename, config=config)
    except AuthenticationError as e:
        logger.error("认证失败: %s", e)
        logger.error("请检查 TEXTIN_APP_ID 和 TEXTIN_SECRET_CODE 是否正确")
        return None
    except InsufficientBalanceError as e:
        logger.error("余额不足: %s", e)
        return None
    except FileSizeError as e:
        logger.error("文件过大: %s", e)
        return None
    except APIError as e:
        logger.error("创建任务失败: %s", e)
        return None

    logger.info("任务已创建: %s", job.job_id)
    return job.job_id


def _wait_for_job(client, job_id: str, timeout: int, poll_interval: int, logger):
    """轮询等待异步任务到达终态，返回 JobStatusResponse。失败返回 None。

    不直接使用 SDK 的 ``client.parse.wait_job``：它只认 ``status == "completed"``
    为完成，对 ``partial_completed`` / ``stopped`` / ``deleted`` 等其它终态会
    一直轮询直到超时。这里改为自行轮询 ``get_job``，遇到任意终态即返回，
    其中 ``failed`` 视为失败，其余只要有 ``result_url`` 即视为可下载。
    """
    from xparse_client.exceptions import APIError

    # 所有终态（与 SDK JobStatusResponse._TERMINAL_STATUSES 保持一致）
    terminal = {"completed", "partial_completed", "stopped", "failed", "deleted"}

    logger.info("等待解析完成（超时: %ds，轮询间隔: %ds）...", timeout, poll_interval)
    t_start = time.monotonic()

    status = None
    while True:
        # get_job 本身 SDK 已对 5xx/429 做了重试；这里再包一层防止偶发轮询抖动
        try:
            status = retry_call(
                lambda: client.parse.get_job(job_id=job_id),
                retries=2, base_delay=2.0, retry_on=_is_transient_api,
                logger=logger, what="查询任务状态",
            )
        except APIError as e:
            logger.error("查询任务状态失败: %s", e)
            return None

        if status.status in terminal:
            break

        if time.monotonic() - t_start > timeout:
            logger.error("等待超时（%ds），任务 %s 可能仍在处理中（最后状态: %s）",
                         timeout, job_id, status.status)
            return None

        time.sleep(poll_interval)

    elapsed = time.monotonic() - t_start

    if status.status == "failed":
        logger.error("解析任务失败（状态: failed）: %s",
                     getattr(status, "error_message", None) or "无错误信息")
        return None

    if status.status != "completed":
        logger.warning("任务终态为 %s（非 completed），仍尝试下载结果", status.status)

    logger.info("解析完成，耗时 %.1fs，状态: %s", elapsed, status.status)

    if not status.result_url:
        logger.error("任务终态 %s 但未返回 result_url", status.status)
        return None

    return status


def _download_result(result_url: str, logger) -> dict:
    """从 result_url 下载并解析 JSON 结果。

    Raises:
        RuntimeError: 下载失败、HTTP 错误、或 JSON 解析失败
    """
    import httpx

    logger.info("正在下载解析结果...")

    def _do_fetch() -> dict:
        with httpx.Client(timeout=120, follow_redirects=True) as client:
            resp = client.get(result_url)
            resp.raise_for_status()
        return resp.json()

    try:
        data = retry_call(_do_fetch, retries=3, base_delay=2.0, retry_on=_is_transient_http,
                          logger=logger, what="下载解析结果")
    except httpx.HTTPStatusError as e:
        raise RuntimeError(f"HTTP {e.response.status_code}: 下载结果失败") from e
    except httpx.RequestError as e:
        raise RuntimeError(f"网络请求失败: {e}") from e
    except ValueError as e:
        raise RuntimeError(f"结果 JSON 解析失败: {e}") from e

    return data


# ---------------------------------------------------------------------------
# 输出保存
# ---------------------------------------------------------------------------

def _save_output(
    output_dir: Path, stem: str,
    markdown: str, full_result: dict, logger,
) -> tuple[Path, Path]:
    """保存 .md 和 .json 到输出目录，返回两个文件路径."""
    ensure_output_dir(output_dir)

    md_path = output_dir / f"{stem}.md"
    json_path = output_dir / f"{stem}.json"

    if md_path.exists():
        logger.warning("覆盖已有文件: %s", md_path)
    if json_path.exists():
        logger.warning("覆盖已有文件: %s", json_path)

    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(
        json.dumps(full_result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return md_path, json_path


def _validate_response(raw: dict, logger) -> bool:
    """校验下载的 API 响应是否包含解析结果。"""
    if not isinstance(raw, dict):
        logger.error("API 返回格式异常（非 JSON 对象）")
        return False
    if "elements" not in raw and "markdown" not in raw:
        # 可能是错误响应 — 检查错误码
        code = raw.get("code")
        msg = raw.get("message", "未知错误")
        if code and code != 200:
            logger.error("API 返回错误 (code=%s): %s", code, msg)
        else:
            logger.error("API 返回缺少 elements 或 markdown 字段")
        return False
    return True


def _print_summary(raw: dict, filename: str, md_path: Path, json_path: Path, logger) -> None:
    """打印解析结果摘要."""
    elements = raw.get("elements", [])
    page_count = raw.get("success_count", 0)
    type_counts: dict[str, int] = {}
    for el in elements:
        t = el.get("type", "Unknown")
        type_counts[t] = type_counts.get(t, 0) + 1

    logger.info("=" * 50)
    logger.info("解析摘要:")
    logger.info("  文档: %s", filename)
    logger.info("  页数: %s", page_count)
    logger.info("  元素总数: %d", len(elements))
    logger.info("  元素类型分布:")
    for t, c in sorted(type_counts.items(), key=lambda x: -x[1]):
        logger.info("    %-20s %d", t, c)
    logger.info("  Markdown: %s", md_path)
    logger.info("  JSON:     %s", json_path)


# ---------------------------------------------------------------------------
# 单文件解析（公开 API — 供 parse.py 自身 和 batch.py 复用）
# ---------------------------------------------------------------------------

def parse_single_file(
    client,
    file_data: bytes,
    filename: str,
    *,
    config,
    output_dir: Path,
    flat: bool = False,
    timeout: int = 1800,
    poll_interval: int = 5,
    logger,
    stem: str | None = None,
) -> dict | None:
    """解析单个文件：上传 → 轮询 → 下载 → 保存。

    此函数不处理文件读取和客户端初始化，由调用者准备好后传入。
    适用于单文件和批量两种场景。

    Args:
        client: XParseClient 实例（可由调用者复用以减少开销）
        file_data: 文件原始字节
        filename: 原始文件名（用于日志显示和输出 stem 推导）
        config: SDK ParseConfig 实例
        output_dir: 输出根目录
        flat: ``True`` 时平面输出到 *output_dir* 下；
              ``False`` 时输出到 ``output_dir/{stem}/`` 子目录
        timeout: 异步等待超时秒数
        poll_interval: 轮询间隔秒数
        logger: Python Logger 实例
        stem: 可选，显式指定输出 stem。批量模式下由调度方做冲突去重后
              传入；为 ``None`` 时（单文件模式）从 ``filename`` 推导。

    Returns:
        成功时返回包含解析元信息的字典，字段为 ``filename``, ``stem``,
        ``md_path``, ``json_path``, ``raw``, ``markdown``, ``elapsed``。

        失败时返回 ``None``（具体错误已通过 logger 输出）。
    """
    stem = stem or validate_output_stem(filename)
    t_start = time.monotonic()

    # ---- 异步解析 ----------------------------------------------------
    job_id = _create_job(client, file_data, filename, config, logger)
    if job_id is None:
        return None

    status = _wait_for_job(client, job_id, timeout, poll_interval, logger)
    if status is None:
        return None

    try:
        raw = _download_result(status.result_url, logger)
    except RuntimeError as e:
        logger.error("下载结果失败: %s", e)
        return None

    if not _validate_response(raw, logger):
        return None

    markdown = raw.get("markdown", "")
    if not markdown:
        logger.warning("API 未返回 markdown 字段，将输出空 Markdown 文件")

    # ---- 输出路径 ----------------------------------------------------
    save_dir = output_dir if flat else output_dir / stem
    md_path, json_path = _save_output(save_dir, stem, markdown, raw, logger)

    elapsed = time.monotonic() - t_start
    return {
        "filename": filename,
        "stem": stem,
        "md_path": md_path,
        "json_path": json_path,
        "raw": raw,
        "markdown": markdown,
        "elapsed": elapsed,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(args: argparse.Namespace) -> int:
    """主流程，返回 0 成功 / 1 失败."""
    logger = setup_logger(args.verbose)
    load_env()

    # ---- 初始化客户端 ------------------------------------------------
    try:
        from xparse_client import XParseClient
        from xparse_client.exceptions import ConfigurationError

        if not args.verbose:
            suppress_sdk_logging()

        client = XParseClient()
    except ConfigurationError as e:
        logger.error("配置错误: %s", e)
        logger.error("请设置环境变量 TEXTIN_APP_ID 和 TEXTIN_SECRET_CODE，")
        logger.error("或在项目根目录创建 .env 文件（参考 .env.example）。")
        return 1

    # ---- 读取输入 ------------------------------------------------
    try:
        if args.file:
            file_data, filename = _read_file_bytes(args.file)
        else:
            file_data, filename = _download_url(args.url, logger)
    except (FileNotFoundError, PermissionError, ValueError, RuntimeError) as e:
        logger.error("读取输入失败: %s", e)
        return 1
    except Exception as e:
        logger.error("读取输入时发生未预期错误: %s", e)
        return 1

    config = build_config(args.password, args.parse_mode, args.engine, args.page_range)
    output_dir = Path(args.output).expanduser().resolve()

    if args.verbose:
        logger.debug("配置: %s", config.model_dump_json(indent=2))

    # ---- 单文件解析（flat=True 保持原有输出行为）----------------------
    result = parse_single_file(
        client, file_data, filename,
        config=config,
        output_dir=output_dir,
        flat=True,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
        logger=logger,
    )

    if result is None:
        return 1

    _print_summary(result["raw"], filename, result["md_path"], result["json_path"], logger)
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    sys.exit(run(args))


if __name__ == "__main__":
    main()
