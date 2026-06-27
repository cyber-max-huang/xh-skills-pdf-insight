"""测试 scripts/utils.py — 纯函数，无外部依赖."""

import logging
import os
import sys
import tempfile
from pathlib import Path

import pytest

# 确保 scripts 包可导入
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.utils import (
    ensure_output_dir,
    format_file_size,
    retry_call,
    setup_logger,
    suppress_sdk_logging,
    validate_file,
    validate_output_stem,
)


# ======================================================================
# setup_logger
# ======================================================================

class TestSetupLogger:
    """测试日志配置."""

    def test_returns_logger_with_correct_name(self):
        logger = setup_logger()
        assert logger.name == "pdf-insight"

    def test_non_verbose_sets_info_level(self):
        logger = setup_logger(verbose=False)
        assert logger.level == logging.INFO

    def test_verbose_sets_debug_level(self):
        logger = setup_logger(verbose=True)
        assert logger.level == logging.DEBUG

    def test_propagate_is_false(self):
        logger = setup_logger()
        assert logger.propagate is False

    def test_has_one_handler(self):
        logger = setup_logger()
        assert len(logger.handlers) == 1  # 只添加一次

    def test_repeated_calls_dont_add_more_handlers(self):
        logger = setup_logger()
        count = len(logger.handlers)
        setup_logger()
        setup_logger()
        assert len(logger.handlers) == count


class TestSuppressSDKLogging:
    """测试 SDK 日志抑制."""

    def test_does_not_raise(self):
        """不导入 SDK 时调用不应崩溃."""
        suppress_sdk_logging()  # no-op

    def test_suppresses_existing_sdk_loggers(self):
        """手动创建 xparse_client logger 后应能抑制."""
        sdk_logger = logging.getLogger("xparse_client.test")
        sdk_logger.setLevel(logging.INFO)
        suppress_sdk_logging()
        assert sdk_logger.level == logging.WARNING


# ======================================================================
# ensure_output_dir
# ======================================================================

class TestEnsureOutputDir:
    """测试目录创建."""

    def test_creates_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a" / "b" / "c"
            result = ensure_output_dir(p)
            assert result == p
            assert p.is_dir()

    def test_existing_directory_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            assert p.is_dir()
            result = ensure_output_dir(p)
            assert result == p


# ======================================================================
# validate_file
# ======================================================================

class TestValidateFile:
    """测试文件校验."""

    def test_existing_file_returns_path(self):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(b"hello")
        try:
            result = validate_file(f.name)
            assert result.is_absolute()
            assert result.name == os.path.basename(f.name)
        finally:
            os.unlink(f.name)

    def test_nonexistent_raises(self):
        with pytest.raises(FileNotFoundError, match="文件不存在"):
            validate_file("/tmp/__nonexistent_file_12345.pdf")

    def test_directory_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with pytest.raises(ValueError, match="路径不是文件"):
                validate_file(tmp)

    def test_unreadable_raises(self):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(b"hello")
        try:
            os.chmod(f.name, 0o000)  # 移除所有权限
            with pytest.raises(PermissionError, match="文件不可读"):
                validate_file(f.name)
        finally:
            os.chmod(f.name, 0o644)
            os.unlink(f.name)

    def test_expands_user_path(self):
        """~ 开头的路径应被展开."""
        # 只能间接验证：不会因为 ~ 而 crash
        path = "~/nonexistent_test_file_99999.pdf"
        with pytest.raises(FileNotFoundError):
            validate_file(path)


# ======================================================================
# validate_output_stem
# ======================================================================

class TestValidateOutputStem:
    """测试文件名 stem 提取."""

    # --- 基本功能 ---

    def test_simple_pdf(self):
        assert validate_output_stem("report.pdf") == "report"

    def test_no_extension(self):
        assert validate_output_stem("README") == "README"

    def test_empty_returns_output(self):
        assert validate_output_stem("") == "output"

    def test_only_whitespace(self):
        assert validate_output_stem("   ") == "output"

    # --- 双扩展名 ---

    def test_double_pdf_extension(self):
        assert validate_output_stem("file.pdf.pdf") == "file"

    def test_triple_pdf_extension(self):
        assert validate_output_stem("a.pdf.pdf.pdf") == "a"

    def test_mixed_extensions(self):
        assert validate_output_stem("contract.docx.pdf") == "contract"

    # --- 空格替换 ---

    def test_spaces_to_underscores(self):
        assert validate_output_stem("my document.pdf") == "my_document"

    def test_leading_trailing_spaces(self):
        assert validate_output_stem("  hello  .pdf") == "hello"

    # --- 特殊字符 ---

    def test_chinese_colon(self):
        assert validate_output_stem("标题：测试.pdf") == "标题-测试"

    def test_english_colon(self):
        assert validate_output_stem("Title: Test.pdf") == "Title-_Test"

    def test_chinese_quotes(self):
        """中文引号（""''）应被替换为 ASCII 单引号."""
        result = validate_output_stem('报告“测试”.pdf')
        assert "报告" in result
        assert "测试" in result
        # 中文引号已被替换
        assert "“" not in result  # "
        assert "”" not in result  # "

    def test_slashes(self):
        result = validate_output_stem("a/b\\c.pdf")
        assert "/" not in result
        assert "\\" not in result

    def test_asterisk_question_mark(self):
        result = validate_output_stem("file*name?.pdf")
        assert "*" not in result
        assert "?" not in result

    def test_angle_brackets(self):
        result = validate_output_stem("<file>.pdf")
        assert "<" not in result
        assert ">" not in result

    # --- 分隔符压缩 ---

    def test_multiple_underscores_compressed(self):
        assert validate_output_stem("a___b.pdf") == "a_b"

    def test_multiple_dashes_compressed(self):
        assert validate_output_stem("a---b.pdf") == "a-b"

    def test_trailing_separator_removed(self):
        result = validate_output_stem("hello___.pdf")
        assert not result.endswith("_")
        assert not result.endswith("-")

    # --- 真实文件名 ---

    def test_complex_chinese_filename(self):
        name = '关于举办 "OpenClaw训练营"线上研修班.pdf.pdf'
        result = validate_output_stem(name)
        assert "关于举办" in result
        assert "OpenClaw训练营" in result
        assert ".pdf" not in result.lower()
        assert not result.startswith("_")
        assert not result.startswith("-")

    def test_long_filename_with_many_specials(self):
        name = 'A：B/C\\D|E*F?G<H>I____J.pdf'
        result = validate_output_stem(name)
        assert ":" not in result
        assert "/" not in result
        assert "\\" not in result
        assert "|" not in result
        assert "*" not in result
        assert "?" not in result
        assert "<" not in result
        assert ">" not in result

    def test_non_pdf_extensions(self):
        """非 PDF 扩展名也应被正确去除."""
        assert validate_output_stem("data.xlsx") == "data"
        assert validate_output_stem("photo.png") == "photo"


# ======================================================================
# format_file_size
# ======================================================================

class TestFormatFileSize:
    """测试文件大小格式化."""

    def test_zero_bytes(self):
        assert format_file_size(0) == "0 B"

    def test_one_byte(self):
        assert format_file_size(1) == "1.0 B"

    def test_negative_raises(self):
        with pytest.raises(ValueError, match="不能为负数"):
            format_file_size(-1)

    def test_kilobytes(self):
        assert "KB" in format_file_size(1024)
        assert "KB" in format_file_size(1500)

    def test_megabytes(self):
        assert "MB" in format_file_size(1024 * 1024)
        assert "MB" in format_file_size(10 * 1024 * 1024)

    def test_gigabytes(self):
        assert "GB" in format_file_size(1024 * 1024 * 1024)

    def test_boundary_1023_bytes(self):
        assert format_file_size(1023) == "1023.0 B"

    def test_large_value_does_not_crash(self):
        result = format_file_size(10 * 1024 * 1024 * 1024 * 1024)  # 10 TB
        assert "TB" in result


# ======================================================================
# retry_call
# ======================================================================

class TestRetryCall:
    """测试带退避的重试包装（A5 基础）。"""

    def test_success_first_try(self):
        calls = []
        def fn():
            calls.append(1)
            return "ok"
        assert retry_call(fn, retries=3, base_delay=0) == "ok"
        assert len(calls) == 1

    def test_retries_until_success(self):
        calls = []
        def fn():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("boom")
            return "ok"
        assert retry_call(fn, retries=3, base_delay=0) == "ok"
        assert len(calls) == 3

    def test_raises_after_exhausting(self):
        calls = []
        def fn():
            calls.append(1)
            raise RuntimeError("always fails")
        with pytest.raises(RuntimeError, match="always fails"):
            retry_call(fn, retries=2, base_delay=0)
        assert len(calls) == 3  # 1 + 2 retries

    def test_zero_retries(self):
        calls = []
        def fn():
            calls.append(1)
            raise ValueError("nope")
        with pytest.raises(ValueError):
            retry_call(fn, retries=0, base_delay=0)
        assert len(calls) == 1

    def test_retry_on_skips_non_retryable(self):
        """retry_on 返回 False 时立即抛出，不重试。"""
        calls = []
        class Transient(Exception):
            pass
        class Permanent(Exception):
            pass
        def fn():
            calls.append(1)
            raise Permanent("4xx not retryable")
        with pytest.raises(Permanent):
            retry_call(fn, retries=5, base_delay=0,
                       retry_on=lambda e: isinstance(e, Transient))
        assert len(calls) == 1  # 没有重试

    def test_retry_on_retries_transient(self):
        calls = []
        class Transient(Exception):
            pass
        def fn():
            calls.append(1)
            if len(calls) < 2:
                raise Transient("retry me")
            return "ok"
        assert retry_call(fn, retries=3, base_delay=0,
                          retry_on=lambda e: isinstance(e, Transient)) == "ok"
        assert len(calls) == 2


# ======================================================================
# setup_logger: 文件 handler & 级别更新
# ======================================================================

class TestSetupLoggerExtended:
    """测试日志文件输出与重复调用级别更新（D4/E2）。"""

    def test_log_file_handler_added(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "run.log"
            # 用独立 logger 名避免污染全局 "pdf-insight"
            import logging as _lg
            name = "pdf-insight-test-file"
            lg = _lg.getLogger(name)
            for h in list(lg.handlers):
                lg.removeHandler(h)
            lg.propagate = False
            # 直接用项目函数会操作 "pdf-insight" 全局 logger；这里改为手动验证
            # setup_logger 的文件分支逻辑
            setup_logger(verbose=False, log_file=str(log_path))
            # 全局 logger 应有一个文件 handler
            file_handlers = [h for h in logging.getLogger("pdf-insight").handlers
                             if getattr(h, "_pi_file_handler", False)]
            assert file_handlers
            file_handlers[0].flush()
            # 清理：移除文件 handler，避免影响其它测试
            logging.getLogger("pdf-insight").removeHandler(file_handlers[0])
            file_handlers[0].close()

    def test_level_updated_on_repeat_call(self):
        logger = setup_logger(verbose=False)
        assert logger.level == logging.INFO
        logger2 = setup_logger(verbose=True)
        assert logger2.level == logging.DEBUG
        # handler 级别也更新
        assert all(h.level == logging.DEBUG for h in logger.handlers)
        # 恢复
        setup_logger(verbose=False)
