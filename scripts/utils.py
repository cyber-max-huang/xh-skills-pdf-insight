"""工具函数：日志、文件处理、参数校验."""

import logging
import os
import re
import sys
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

def setup_logger(verbose: bool = False) -> logging.Logger:
    """配置并返回项目 logger 实例。

    日志仅输出到 stderr；非 verbose 模式下会抑制 SDK 内部 HTTP 日志。
    """
    logger = logging.getLogger("pdf-insight")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False  # 防止重复输出到 root logger

    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setLevel(logging.DEBUG if verbose else logging.INFO)
        fmt = logging.Formatter(
            "[%(asctime)s] %(levelname)s: %(message)s",
            datefmt="%H:%M:%S",
        )
        handler.setFormatter(fmt)
        logger.addHandler(handler)

    return logger


def suppress_sdk_logging() -> None:
    """抑制 xparse_client SDK 的内部 HTTP 请求日志。

    应在 SDK 被导入后调用，遍历所有以 xparse_client 开头的 logger 并设为 WARNING 级别。
    """
    for name in logging.root.manager.loggerDict:
        if name.startswith("xparse_client"):
            logging.getLogger(name).setLevel(logging.WARNING)

# ---------------------------------------------------------------------------
# 文件系统
# ---------------------------------------------------------------------------

def ensure_output_dir(path: Path) -> Path:
    """确保输出目录存在，不存在则自动创建（含父目录）。"""
    path.mkdir(parents=True, exist_ok=True)
    return path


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
