"""批量 PDF 解析 — 递归扫描目录，依次/并行调用 TextIn xParse API。

用法:
    python3 scripts/batch.py --dir ./pdfs/
    python3 scripts/batch.py --dir ./pdfs/ -o ./results/ --workers 2
    python3 scripts/batch.py --dir ./pdfs/ --flat --stop-on-error
    python3 scripts/batch.py --dir ./pdfs/ --skip-existing      # 断点续跑
    python3 scripts/batch.py --dir ./pdfs/ --dry-run             # 只预览不调 API

环境变量:
    TEXTIN_APP_ID        TextIn 平台 App ID（必填）
    TEXTIN_SECRET_CODE   TextIn 平台 Secret Code（必填）
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
from concurrent.futures import CancelledError, ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime
from pathlib import Path

# 当以 `python3 scripts/batch.py` 方式运行时，确保 scripts 包可导入
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR.parent))

from scripts.parse import (
    build_config,
    parse_single_file,
)
from scripts.utils import (
    ensure_output_dir,
    find_files,
    format_file_size,
    load_env,
    setup_logger,
    suppress_sdk_logging,
    validate_output_stem,
)

# ---------------------------------------------------------------------------
# 默认值 & 约束
# ---------------------------------------------------------------------------

_DEFAULT_OUTPUT_DIR = "./batch_output"
# TextIn xParse 异步任务并发上限为 2：默认即满并发，超过会被 clamp 到此值。
_DEFAULT_WORKERS = 2
MAX_CONCURRENCY = 2
_DEFAULT_RETRIES = 2
_SUMMARY_NAME = "summary.json"

# 线程局部存储：每个 worker 线程复用一个 XParseClient，避免每文件重建连接池
_thread_local = threading.local()


def _sigint_to_keyboard_interrupt(signum, frame):
    """显式 SIGINT 处理器：抛出 KeyboardInterrupt。

    Python 默认的 SIGINT 处理器在主线程阻塞于 ``concurrent.futures.wait`` /
    ``threading`` 条件变量时不能可靠地中断（C 层 sem_timedwait 不响应信号）。
    显式注册一个直接 raise 的处理器可让 Ctrl-C 及时生效。
    """
    raise KeyboardInterrupt


# ---------------------------------------------------------------------------
# 日志适配器：给每条日志加 [filename] 前缀，便于并发模式下区分来源
# ---------------------------------------------------------------------------

class _FileLogAdapter(logging.LoggerAdapter):
    """在日志消息前加上 ``[filename]`` 前缀。"""

    def process(self, msg, kwargs):
        return f"[{self.extra['filename']}] {msg}", kwargs


# ---------------------------------------------------------------------------
# 客户端复用
# ---------------------------------------------------------------------------

def _get_thread_client(logger) -> "object | None":
    """返回当前线程复用的 XParseClient；配置失败返回 None。

    每个 worker 线程首次调用时创建一个 client 并缓存到 thread_local，
    后续该线程处理的所有文件都复用同一个连接池。
    """
    from xparse_client import XParseClient
    from xparse_client.exceptions import ConfigurationError

    client = getattr(_thread_local, "client", None)
    if client is not None:
        return client

    try:
        client = XParseClient()
    except ConfigurationError as e:
        logger.error("客户端配置错误: %s", e)
        logger.error("请设置环境变量 TEXTIN_APP_ID 和 TEXTIN_SECRET_CODE。")
        return None

    _thread_local.client = client
    return client


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """构建批量模式的 argparse 参数解析器."""
    parser = argparse.ArgumentParser(
        description="批量 PDF 解析工具 — 递归扫描目录，调用 TextIn xParse API。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例:
  python3 scripts/batch.py --dir ./pdfs/
  python3 scripts/batch.py --dir ./docs/ -o ./results/ --workers 2
  python3 scripts/batch.py --dir ./pdfs/ --flat --engine mineru --parse-mode scan
  python3 scripts/batch.py --dir ./pdfs/ --skip-existing        # 断点续跑
  python3 scripts/batch.py --dir ./pdfs/ --dry-run              # 预览""",
    )

    # 输入
    parser.add_argument("--dir", "-d", required=True,
                        help="要扫描的目录（递归扫描所有子目录中的文档文件）")

    # 输出
    parser.add_argument("--output", "-o", default=_DEFAULT_OUTPUT_DIR,
                        help=f"输出根目录（默认 {_DEFAULT_OUTPUT_DIR}）")
    parser.add_argument("--flat", action="store_true",
                        help="扁平输出模式：所有文件直接输出到 output 目录（不分子目录）")

    # 并发 & 重试
    parser.add_argument("--workers", "-w", type=int, default=_DEFAULT_WORKERS,
                        help=f"并发 worker 数（默认 {_DEFAULT_WORKERS}，上限 {MAX_CONCURRENCY}）"
                             f"——TextIn xParse 异步任务并发上限为 {MAX_CONCURRENCY}")
    parser.add_argument("--retries", type=int, default=_DEFAULT_RETRIES,
                        help=f"单个文件解析失败后的整体重试次数（默认 {_DEFAULT_RETRIES}）")

    # 错误处理 & 可恢复性
    parser.add_argument("--stop-on-error", action="store_true",
                        help="遇到第一个失败立即中断所有任务")
    parser.add_argument("--skip-existing", action="store_true",
                        help="断点续跑：跳过已成功解析的文件（依据 output 目录下已有结果）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只扫描并预览将处理的文件，不调用 API、不产生输出")

    # 解析参数（与单文件模式一致）
    parser.add_argument("--password", help="加密 PDF 的密码（所有文件共用）")
    parser.add_argument("--parse-mode", choices=["auto", "scan", "parse", "lite", "vlm"],
                        default="auto",
                        help="PDF 解析模式（默认 auto）")
    parser.add_argument("--engine", choices=["textin", "mineru", "paddle_ocr"],
                        default="textin",
                        help="解析引擎（默认 textin）")
    parser.add_argument("--page-range", help='页码范围，如 "1-5" 或 "1-2,4-6"（所有文件共用）')

    # 超时 & 轮询
    parser.add_argument("--timeout", type=int, default=1800,
                        help="异步等待超时秒数（默认 1800）")
    parser.add_argument("--poll-interval", type=int, default=5,
                        help="轮询间隔秒数（默认 5）")

    # 调试
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="调试输出（同时显示 SDK 内部日志）")
    parser.add_argument("--log-file",
                        help="额外把日志写入指定文件（UTF-8，追加）")

    return parser


# ---------------------------------------------------------------------------
# 结果收集 & 汇总
# ---------------------------------------------------------------------------

def _result_to_summary_entry(
    result: dict | None,
    filename: str,
    *,
    source_path: str | None = None,
) -> dict:
    """将 parse_single_file 返回结果转为 summary.json 条目."""
    if result is None:
        return {
            "filename": filename,
            "source_path": source_path,
            "status": "failed",
            "error": "解析失败（详见日志）",
        }

    raw = result["raw"]
    return {
        "filename": filename,
        "source_path": source_path,
        "stem": result["stem"],
        "status": "success",
        "elapsed": round(result["elapsed"], 1),
        "md_path": str(result["md_path"]),
        "json_path": str(result["json_path"]),
        "pages": raw.get("success_count", 0),
        "elements": len(raw.get("elements", [])),
    }


def _summary_meta(started_at: str, input_dir: str, args: argparse.Namespace, workers: int) -> dict:
    """构建 summary.json 顶部的元信息（时间戳、输入目录、配置）。"""
    return {
        "version": 1,
        "started_at": started_at,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "input_dir": str(Path(input_dir).expanduser().resolve()),
        "config": {
            "engine": args.engine,
            "parse_mode": args.parse_mode,
            "workers": workers,
            "retries": args.retries,
            "flat": args.flat,
            "page_range": args.page_range,
            "timeout": args.timeout,
        },
    }


def _save_summary(
    entries: list[dict],
    output_dir: Path,
    logger,
    meta: dict | None = None,
) -> Path:
    """原子地保存 summary.json 到输出目录。

    先写临时文件再 rename，避免写入过程中崩溃导致 summary 损坏
    （这对断点续跑至关重要——损坏的 summary 会让 _load_state 失败）。
    """
    ensure_output_dir(output_dir)
    summary_path = output_dir / _SUMMARY_NAME

    total = len(entries)
    success_count = sum(1 for e in entries if e["status"] == "success")
    failed_count = sum(1 for e in entries if e["status"] == "failed")
    skipped_count = sum(1 for e in entries if e["status"] == "skipped")

    summary: dict = {
        "total": total,
        "success": success_count,
        "failed": failed_count,
        "skipped": skipped_count,
        "results": entries,
    }
    if meta:
        summary = {**meta, **summary}

    tmp_path = summary_path.with_name(summary_path.name + ".tmp")
    tmp_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(summary_path)
    return summary_path


def _print_batch_summary(
    entries: list[dict],
    total_elapsed: float,
    logger,
) -> None:
    """打印批处理完成汇总."""
    total = len(entries)
    success_count = sum(1 for e in entries if e["status"] == "success")
    failed_count = sum(1 for e in entries if e["status"] == "failed")
    skipped_count = sum(1 for e in entries if e["status"] == "skipped")

    logger.info("=" * 60)
    logger.info("批处理完成")
    logger.info("  总数:    %d", total)
    logger.info("  成功:    %d", success_count)
    logger.info("  失败:    %d", failed_count)
    if skipped_count:
        logger.info("  跳过:    %d", skipped_count)
    logger.info("  总耗时:  %.1fs", total_elapsed)

    # 成功的 — 简要列出
    if success_count:
        logger.info("---")
        logger.info("成功文件:")
        for e in entries:
            if e["status"] == "success":
                logger.info("  ✓ %s  (%d 页, %d 元素, %.1fs)",
                            e["filename"], e.get("pages", 0),
                            e.get("elements", 0), e.get("elapsed", 0))

    # 失败的 — 列出原因
    if failed_count:
        logger.info("---")
        logger.warning("失败文件:")
        for e in entries:
            if e["status"] == "failed":
                logger.warning("  ✗ %s  — %s", e["filename"], e.get("error", "未知错误"))

    logger.info("=" * 60)


# ---------------------------------------------------------------------------
# 断点续跑 & stem 去重
# ---------------------------------------------------------------------------

def _load_state(output_dir: Path, logger) -> dict[str, dict]:
    """读取已有的 summary.json，按 source_path 建立索引，用于断点续跑。

    无文件或解析失败时返回空 dict（从头开始）。
    """
    p = output_dir / _SUMMARY_NAME
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        logger.warning("读取已有 %s 失败，将从头开始: %s", _SUMMARY_NAME, e)
        return {}

    state: dict[str, dict] = {}
    for e in data.get("results", []):
        sp = e.get("source_path")
        if sp:
            state[sp] = e
    return state


def _output_exists(output_dir: Path, stem: str, flat: bool) -> bool:
    """检查指定 stem 的输出（.md + .json）是否都已存在。"""
    if flat:
        md = output_dir / f"{stem}.md"
        js = output_dir / f"{stem}.json"
    else:
        md = output_dir / stem / f"{stem}.md"
        js = output_dir / stem / f"{stem}.json"
    return md.exists() and js.exists()


def _should_skip(source_path: str, state: dict[str, dict], output_dir: Path, flat: bool) -> bool:
    """断点续跑：该源文件是否已成功解析过（success 或 skipped 均视为已完成）。

    同时接受 ``skipped`` 是为了让断点续跑在多次运行间幂等：上一轮被跳过
    的文件，下一轮仍应跳过，而不是被重新解析。
    """
    entry = state.get(source_path)
    if not entry or entry.get("status") not in ("success", "skipped"):
        return False
    stem = entry.get("stem")
    if not stem:
        return False
    return _output_exists(output_dir, stem, flat)


def _seed_used_stems(output_dir: Path, flat: bool, current_stems: set[str]) -> set[str]:
    """收集 output 目录中"不属于本次批次"的已有 stem，避免覆盖历史输出。

    本次批次自身产生的 stem 不保留（允许覆盖各自的历史输出），
    其余（其它来源或已删除文件留下的）则保留以避免冲突。
    """
    stems: set[str] = set()
    if output_dir.is_dir():
        if flat:
            candidates = (p.stem for p in output_dir.glob("*.md"))
        else:
            candidates = (d.name for d in output_dir.iterdir() if d.is_dir())
        for s in candidates:
            if s not in current_stems:
                stems.add(s)
    if flat:
        # summary.json 与扁平输出共享目录，保留 "summary" 这个 stem
        stems.add("summary")
    return stems


def _resolve_stem(filename: str, used_stems: set[str], lock: threading.Lock) -> str:
    """为文件分配一个不冲突的输出 stem（线程安全）。

    若 base 已被占用，依次尝试 base_2、base_3……
    """
    base = validate_output_stem(filename)
    stem = base
    i = 2
    with lock:
        while stem in used_stems:
            stem = f"{base}_{i}"
            i += 1
        used_stems.add(stem)
    return stem


# ---------------------------------------------------------------------------
# 调度核心
# ---------------------------------------------------------------------------


def _process_file(
    file_path: Path,
    *,
    config,
    output_dir: Path,
    flat: bool,
    timeout: int,
    poll_interval: int,
    retries: int,
    stem: str,
    base_logger,
) -> tuple[str, dict | None]:
    """处理单个文件：复用线程局部 client → 读取 → 解析（带重试）。

    返回 (filename, result_or_none)。每条日志带 [filename] 前缀。
    """
    filename = file_path.name
    logger = _FileLogAdapter(base_logger, {"filename": filename})

    try:
        size_str = format_file_size(file_path.stat().st_size)
    except OSError:
        size_str = "?"
    logger.info("开始处理 (%s)...", size_str)

    client = _get_thread_client(logger)
    if client is None:
        return (filename, None)

    # 读取文件（防御性：文件可能在扫描后被删除）
    try:
        file_data = file_path.read_bytes()
    except (PermissionError, OSError) as e:
        logger.error("读取文件失败: %s", e)
        return (filename, None)

    if not file_data:
        logger.error("文件为空")
        return (filename, None)

    # 整体重试：覆盖瞬时网络抖动、限流等
    result = None
    for attempt in range(1, retries + 2):
        result = parse_single_file(
            client, file_data, filename,
            config=config,
            output_dir=output_dir,
            flat=flat,
            timeout=timeout,
            poll_interval=poll_interval,
            logger=logger,
            stem=stem,
        )
        if result is not None:
            break
        if attempt <= retries:
            delay = min(30.0, 2.0 ** attempt)
            logger.warning("解析失败，第 %d/%d 次重试（%.0fs 后）", attempt, retries, delay)
            time.sleep(delay)

    return (filename, result)


def _print_discovered(file_list: list[Path], logger) -> None:
    """打印发现的文件清单。"""
    logger.info("发现 %d 个文档文件:", len(file_list))
    for fp in file_list:
        try:
            size_str = format_file_size(fp.stat().st_size)
        except OSError:
            size_str = "?"
        logger.info("  - %s  (%s)", fp.name, size_str)


def _run_dry_run(
    file_list: list[Path],
    state: dict[str, dict],
    output_dir: Path,
    flat: bool,
    logger,
) -> int:
    """dry-run：只预览不调 API。"""
    logger.info("（dry-run）以下文件将被处理：")
    skip_count = 0
    total_size = 0
    for fp in file_list:
        sp = str(fp)
        try:
            total_size += fp.stat().st_size
        except OSError:
            pass
        if _should_skip(sp, state, output_dir, flat):
            skip_count += 1
            logger.info("  ~ %s  (已解析，将跳过)", fp.name)
        else:
            logger.info("  - %s", fp.name)
    logger.info("=" * 60)
    logger.info("总计 %d 个文件，将跳过 %d 个，待处理 %d 个",
                len(file_list), skip_count, len(file_list) - skip_count)
    logger.info("总大小: %s", format_file_size(total_size))
    logger.info("（dry-run 模式，未调用 API、未产生输出）")
    return 0


def run_batch(args: argparse.Namespace) -> int:
    """批量主流程，返回 0 成功 / 1 有失败 / 130 被中断."""
    logger = setup_logger(args.verbose, log_file=args.log_file)
    load_env()
    if not args.verbose:
        suppress_sdk_logging()

    # ---- 并发数约束（TextIn 上限 2）-------------------------------------
    workers = max(1, args.workers)
    if workers > MAX_CONCURRENCY:
        logger.warning(
            "--workers %d 超过 TextIn 并发上限 %d，已自动调整为 %d",
            args.workers, MAX_CONCURRENCY, MAX_CONCURRENCY,
        )
        workers = MAX_CONCURRENCY

    # ---- 扫描文件 ----------------------------------------------------
    try:
        file_list = find_files(args.dir, recursive=True)
    except (FileNotFoundError, NotADirectoryError) as e:
        logger.error("%s", e)
        return 1

    if not file_list:
        logger.warning("目录中没有已知格式的文档文件: %s", args.dir)
        return 1

    _print_discovered(file_list, logger)

    # ---- 输出目录 & 配置 ----------------------------------------------
    output_dir = Path(args.output).expanduser().resolve()
    config = build_config(args.password, args.parse_mode, args.engine, args.page_range)

    # ---- 断点续跑：加载历史状态 --------------------------------------
    state: dict[str, dict] = _load_state(output_dir, logger) if args.skip_existing else {}

    # ---- stem 去重种子 -----------------------------------------------
    current_stems = {validate_output_stem(fp.name) for fp in file_list}
    used_stems = _seed_used_stems(output_dir, args.flat, current_stems)
    # 历史成功/跳过的 stem 也保留，避免覆盖
    for e in state.values():
        if e.get("status") in ("success", "skipped") and e.get("stem"):
            used_stems.add(e["stem"])

    if args.verbose:
        logger.debug("配置: %s", config.model_dump_json(indent=2))
        logger.debug("输出目录: %s", output_dir)
        logger.debug("并发: %d（上限 %d），重试: %d", workers, MAX_CONCURRENCY, args.retries)
        logger.debug("模式: %s", "flat" if args.flat else "分子目录")
        if args.skip_existing:
            logger.debug("断点续跑：已加载 %d 条历史记录", len(state))

    # ---- dry-run（不创建输出目录、不调 API）--------------------------
    if args.dry_run:
        return _run_dry_run(file_list, state, output_dir, args.flat, logger)

    # ---- 真正处理时才创建输出目录 ------------------------------------
    ensure_output_dir(output_dir)

    # ---- 执行批处理 --------------------------------------------------
    started_at = datetime.now().isoformat(timespec="seconds")
    lock = threading.Lock()
    t_batch_start = time.monotonic()
    interrupted = False

    def _flush() -> None:
        """把当前 state 增量写入 summary.json（原子、线程安全）。"""
        with lock:
            entries = [state[str(fp)] for fp in file_list if str(fp) in state]
            _save_summary(entries, output_dir, logger, meta=_summary_meta(started_at, args.dir, args, workers))

    # 显式 SIGINT 处理器：让 Ctrl-C 能及时中断 wait 轮询（见函数注释）
    try:
        prev_sigint = signal.signal(signal.SIGINT, _sigint_to_keyboard_interrupt)
    except (ValueError, OSError):
        prev_sigint = signal.SIG_DFL  # 非主线程或不支持信号时

    try:
        if workers <= 1:
            # ---- 串行模式 -------------------------------------------------
            for i, file_path in enumerate(file_list, 1):
                sp = str(file_path)
                if args.skip_existing and _should_skip(sp, state, output_dir, args.flat):
                    logger.info("[%d/%d] %s 已解析，跳过", i, len(file_list), file_path.name)
                    prior = state[sp]
                    state[sp] = {**prior, "status": "skipped"}
                    _flush()
                    continue

                stem = _resolve_stem(file_path.name, used_stems, lock)
                logger.info("--- [%d/%d] %s ---", i, len(file_list), file_path.name)
                filename, result = _process_file(
                    file_path,
                    config=config,
                    output_dir=output_dir,
                    flat=args.flat,
                    timeout=args.timeout,
                    poll_interval=args.poll_interval,
                    retries=args.retries,
                    stem=stem,
                    base_logger=logger,
                )
                state[sp] = _result_to_summary_entry(result, filename, source_path=sp)
                _flush()

                if result is None and args.stop_on_error:
                    logger.error("遇到错误，停止批处理")
                    break
        else:
            # ---- 并行模式 -------------------------------------------------
            # 设计要点：
            # - 用 wait(timeout=0.5) 短轮询排空 future，使主线程每 0.5s 醒一次、
            #   能及时响应 Ctrl-C（as_completed 会阻塞在 C 层等待，无法及时响应信号）。
            # - stop-on-error：取消"未开始"的 future，继续排空"已在运行"的，
            #   确保在跑的结果不丢失、线程干净退出。
            # - Ctrl-C：取消未开始的，立即保存退出（worker 线程在跑的任务无法被
            #   中断，用 os._exit 避免等待其完成；已完成的已落盘，可 --skip-existing 续跑）。
            executor = ThreadPoolExecutor(max_workers=workers)
            future_to_sp: dict = {}
            stop = False

            def _collect(future) -> bool:
                """把一个 future 的结果写入 state 并 flush。返回是否为失败。"""
                sp = future_to_sp[future]
                try:
                    filename, result = future.result()
                except CancelledError:
                    # 未开始即被取消（stop-on-error / Ctrl-C）
                    state[sp] = {
                        "filename": Path(sp).name, "source_path": sp,
                        "status": "skipped", "error": "已取消（未开始）",
                    }
                    _flush()
                    return False
                except Exception as e:
                    logger.error("[%s] 未预期错误: %s", Path(sp).name, e)
                    state[sp] = {
                        "filename": Path(sp).name, "source_path": sp,
                        "status": "failed", "error": str(e),
                    }
                    _flush()
                    return True
                state[sp] = _result_to_summary_entry(result, filename, source_path=sp)
                _flush()
                return result is None

            def _cancel_not_started() -> None:
                for f in future_to_sp:
                    f.cancel()

            try:
                for i, file_path in enumerate(file_list, 1):
                    sp = str(file_path)
                    if args.skip_existing and _should_skip(sp, state, output_dir, args.flat):
                        logger.info("[%d/%d] %s 已解析，跳过", i, len(file_list), file_path.name)
                        prior = state[sp]
                        state[sp] = {**prior, "status": "skipped"}
                        _flush()
                        continue

                    stem = _resolve_stem(file_path.name, used_stems, lock)
                    future = executor.submit(
                        _process_file,
                        file_path,
                        config=config,
                        output_dir=output_dir,
                        flat=args.flat,
                        timeout=args.timeout,
                        poll_interval=args.poll_interval,
                        retries=args.retries,
                        stem=stem,
                        base_logger=logger,
                    )
                    future_to_sp[future] = sp

                # 排空：短超时轮询，保证 Ctrl-C 可被及时响应
                pending = set(future_to_sp)
                while pending:
                    done, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
                    for future in done:
                        is_failure = _collect(future)
                        if not stop and is_failure and args.stop_on_error:
                            logger.error("遇到错误，取消剩余未开始任务（已运行的等其完成后保存）...")
                            _cancel_not_started()
                            stop = True
                executor.shutdown(wait=True)
            except KeyboardInterrupt:
                interrupted = True
                logger.warning("收到中断信号（Ctrl-C），取消未开始任务，保存已完成结果并退出...")
                _cancel_not_started()
                executor.shutdown(wait=False, cancel_futures=True)
                # worker 线程正在跑的任务无法中断；os._exit 绕过 atexit 的线程 join，
                # 立即退出。已完成的已写入 summary，未完成的可用 --skip-existing 续跑。
                entries = [state[str(fp)] for fp in file_list if str(fp) in state]
                _save_summary(entries, output_dir, logger, meta=_summary_meta(started_at, args.dir, args, workers))
                logger.info("汇总已保存（中断退出，退出码 130）")
                _print_batch_summary(entries, time.monotonic() - t_batch_start, logger)
                os._exit(130)
    except KeyboardInterrupt:
        # 串行模式的中断（并行模式已在内部处理）
        interrupted = True
        logger.warning("收到中断信号（Ctrl-C），正在保存已完成结果并退出...")
        _flush()
    finally:
        # 恢复默认 SIGINT 处理器
        try:
            signal.signal(signal.SIGINT, prev_sigint)
        except (ValueError, OSError):
            pass

    total_elapsed = time.monotonic() - t_batch_start

    # ---- 汇总 --------------------------------------------------------
    entries = [state[str(fp)] for fp in file_list if str(fp) in state]
    summary_path = _save_summary(entries, output_dir, logger, meta=_summary_meta(started_at, args.dir, args, workers))
    logger.info("汇总已保存: %s", summary_path)
    _print_batch_summary(entries, total_elapsed, logger)

    if interrupted:
        return 130
    failed = sum(1 for e in entries if e["status"] == "failed")
    return 1 if failed > 0 else 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    sys.exit(run_batch(args))


if __name__ == "__main__":
    main()
