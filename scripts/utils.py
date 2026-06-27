"""工具函数：日志、文件处理、参数校验."""

import logging
import os
import re
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# 已知文档扩展名（用于 validate_output_stem 去除双扩展名）
# ---------------------------------------------------------------------------

_KNOWN_DOC_EXTS = (
    '.pdf', '.doc', '.docx', '.ppt', '.pptx', '.xls', '.xlsx',
    '.txt', '.rtf', '.ofd', '.csv', '.html', '.mhtml',
    '.png', '.jpg', '.jpeg', '.bmp', '.tiff', '.webp', '.gif',
)

# 文件名中需要替换的跨平台不安全字符
# key:   原始字符（Unicode）
# value: 替换为
_UNSAFE_CHAR_MAP: dict[str, str] = {
    "：": "-",   # ：中文冒号
    ":": "-",         # : 英文冒号
    "“": "'",    # " 中文左双引号
    "”": "'",    # " 中文右双引号
    "‘": "'",    # ' 中文左单引号
    "’": "'",    # ' 中文右单引号
    "\"": "'",        # ASCII 双引号
    "、": "-",    # 、中文顿号
    "/": "-",
    "\\": "-",
    "|": "-",
    "*": "",
    "?": "",
    "<": "",
    ">": "",
}

# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------

def setup_logger(
    verbose: bool = False,
    log_file: str | Path | None = None,
) -> logging.Logger:
    """配置并返回项目 logger 实例。

    日志默认输出到 stderr；``log_file`` 给定时同时写入文件。重复调用会
    **更新**已有 handler 的级别（而非忽略），因此 verbose 切换能即时生效，
    且不会叠加重复 handler。

    Args:
        verbose: 调试模式（DEBUG 级别）
        log_file: 可选日志文件路径（追加写入，UTF-8）
    """
    logger = logging.getLogger("pdf-insight")
    level = logging.DEBUG if verbose else logging.INFO
    logger.setLevel(level)
    logger.propagate = False  # 防止重复输出到 root logger

    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(fmt)
        logger.addHandler(handler)

    # 重复调用时更新级别（verbose 切换即时生效）
    for h in logger.handlers:
        h.setLevel(level)

    # 可选：追加文件 handler（带标记，避免重复添加）
    if log_file is not None:
        already = any(getattr(h, "_pi_file_handler", False) for h in logger.handlers)
        if not already:
            log_path = Path(log_file)
            if log_path.parent and not log_path.parent.exists():
                log_path.parent.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(log_path, encoding="utf-8")
            fh.setFormatter(fmt)
            fh.setLevel(level)
            fh._pi_file_handler = True  # type: ignore[attr-defined]
            logger.addHandler(fh)

    return logger


def suppress_sdk_logging() -> None:
    """抑制 xparse_client SDK 的内部 HTTP 请求日志。

    与调用时机无关地生效：先尝试导入 SDK（触发各模块的 ``getLogger``），
    再把 ``xparse_client`` 父 logger 及其所有子 logger 设为 WARNING。
    父 logger 级别会被 NOTSET 的子 logger 继承，因此即便某个子 logger
    尚未显式创建也能被覆盖。幂等，无副作用；未安装 SDK 时静默跳过。
    """
    try:
        import xparse_client  # noqa: F401  触发模块级 getLogger
    except ImportError:
        pass
    # 父 logger：NOTSET 的子 logger 会继承其有效级别
    logging.getLogger("xparse_client").setLevel(logging.WARNING)
    # 兜底：遍历已注册的子 logger（处理已显式设置过级别的）
    for name in list(logging.root.manager.loggerDict):
        if name.startswith("xparse_client"):
            logging.getLogger(name).setLevel(logging.WARNING)


def load_env() -> None:
    """显式加载项目根目录的 ``.env`` 到环境变量。

    SDK 内部也会尝试加载，但显式调用一次更可靠、更易排查。
    未安装 python-dotenv 或无 .env 文件时静默跳过。
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    # .env 位于项目根（scripts/ 的上一级）
    env_path = Path(__file__).resolve().parent.parent / ".env"
    load_dotenv(env_path)


def retry_call(
    func,
    *,
    retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    logger: logging.Logger | None = None,
    what: str = "操作",
    retry_on=None,
):
    """带指数退避的重试包装。

    Args:
        func: 无参可调用对象
        retries: 失败后的最大重试次数（总尝试 = retries + 1）
        base_delay: 首次重试前等待秒数
        max_delay: 单次退避上限秒数
        logger: 可选 logger，用于记录重试
        what: 操作描述（用于日志）
        retry_on: 可选谓词 ``callable[[BaseException], bool]``。给出时仅当
            它对异常返回 ``True`` 才重试；返回 ``False`` 则立即抛出（用于
            跳过 4xx 等不可重试错误）。未给出时重试所有异常。

    Returns:
        func 的返回值

    Raises:
        最后一次尝试仍失败时，或 ``retry_on`` 判定不可重试时，抛出原始异常
    """
    attempt = 0
    while True:
        try:
            return func()
        except Exception as e:
            attempt += 1
            if retry_on is not None and not retry_on(e):
                raise
            if attempt > retries:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            if logger is not None:
                logger.warning(
                    "%s失败（第 %d 次，将在 %d 次后放弃）：%s，%.1fs 后重试",
                    what, attempt, retries, e, delay,
                )
            time.sleep(delay)

# ---------------------------------------------------------------------------
# 文件系统
# ---------------------------------------------------------------------------

def ensure_output_dir(path: Path) -> Path:
    """确保输出目录存在，不存在则自动创建（含父目录）。"""
    path.mkdir(parents=True, exist_ok=True)
    return path


def find_files(directory: str | Path, *, recursive: bool = True) -> list[Path]:
    """扫描目录下的已知文档文件，返回排序后的绝对路径列表。

    自动跳过隐藏文件（以 `.` 开头）和 `__MACOSX` 等 macOS 垃圾目录。

    Args:
        directory: 要扫描的目录路径
        recursive: 是否递归扫描子目录（默认 True）

    Returns:
        按文件名排序的绝对路径列表（仅普通文件）

    Raises:
        FileNotFoundError: 目录不存在
        NotADirectoryError: 路径不是目录
    """
    base = Path(directory).expanduser().resolve()

    if not base.exists():
        raise FileNotFoundError(f"目录不存在: {base}")
    if not base.is_dir():
        raise NotADirectoryError(f"路径不是目录: {base}")

    files: list[Path] = []

    if recursive:
        iterator = base.rglob("*")
    else:
        iterator = base.glob("*")

    for entry in iterator:
        # 跳过隐藏文件/目录 & macOS 垃圾
        if any(part.startswith(".") or part.startswith("__MACOSX")
               for part in entry.relative_to(base).parts):
            continue

        if not entry.is_file():
            continue

        # 检查扩展名是否在已知文档扩展名列表中
        ext = entry.suffix.lower()
        if ext in _KNOWN_DOC_EXTS:
            files.append(entry.resolve())

    # 按文件名排序（大小写不敏感）
    files.sort(key=lambda p: p.name.lower())
    return files


def validate_file(file_path: str) -> Path:
    """校验本地文件存在、为普通文件、且可读，返回解析后的绝对路径。

    Raises:
        FileNotFoundError: 路径不存在
        ValueError: 路径不是文件
        PermissionError: 文件不可读
    """
    path = Path(file_path).expanduser().resolve()

    if not path.exists():
        raise FileNotFoundError(f"文件不存在: {path}")
    if not path.is_file():
        raise ValueError(f"路径不是文件: {path}")
    if not os.access(path, os.R_OK):
        raise PermissionError(f"文件不可读: {path}")

    return path


def validate_output_stem(name: str) -> str:
    """从文件名提取安全的输出前缀。

    功能：
    - 去除已知文档扩展名（处理 .pdf.pdf 等双扩展名）
    - 替换跨平台不安全字符（冒号、引号、斜杠等）
    - 压缩连续的分隔符

    Returns:
        清理后的文件名 stem，空输入返回 ``"output"``。

    Examples:
        >>> validate_output_stem('报告.pdf')
        '报告'
        >>> validate_output_stem('file.pdf.pdf')
        'file'
        >>> validate_output_stem('a b：测试.docx')
        'a_b-测试'
    """
    stem = name

    # 循环去除已知扩展名（处理 .pdf.pdf 等情况）
    while any(stem.lower().endswith(ext) for ext in _KNOWN_DOC_EXTS):
        stem = Path(stem).stem

    # 首尾空白
    stem = stem.strip()

    # 空格 → 下划线
    stem = stem.replace(" ", "_")

    # 跨平台不安全字符替换
    for ch, replacement in _UNSAFE_CHAR_MAP.items():
        stem = stem.replace(ch, replacement)

    # 压缩连续的分隔符（3 个以上压为 1 个）
    stem = re.sub(r"_{2,}", "_", stem)
    stem = re.sub(r"-{2,}", "-", stem)
    # 去掉首尾的分隔符
    stem = stem.strip("_-")

    return stem or "output"


# ---------------------------------------------------------------------------
# 格式化
# ---------------------------------------------------------------------------

def format_file_size(size_bytes: int) -> str:
    """将字节数格式化为人类可读字符串。

    Args:
        size_bytes: 字节数，必须 >= 0

    Returns:
        ``"0 B"``, ``"1.5 KB"``, ``"310.6 KB"`` 等。

    Raises:
        ValueError: 输入为负数
    """
    if size_bytes < 0:
        raise ValueError(f"文件大小不能为负数: {size_bytes}")
    if size_bytes == 0:
        return "0 B"

    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"
