"""测试 scripts/parse.py — 配置构建、解析器、校验逻辑."""

import argparse
import json
import logging
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.parse import (
    _is_transient_api,
    _is_transient_http,
    _validate_response,
    build_config,
    build_parser,
    _print_summary,
    _save_output,
)
from scripts.utils import setup_logger


# ======================================================================
# 可重试错误判定
# ======================================================================

class TestTransientPredicates:
    """测试 _is_transient_http / _is_transient_api（决定哪些错误值得重试）。"""

    def test_http_request_error_is_transient(self):
        import httpx
        assert _is_transient_http(httpx.ConnectError("net down")) is True

    def test_http_429_is_transient(self):
        import httpx
        req = httpx.Request("GET", "http://x")
        resp = httpx.Response(429, request=req)
        assert _is_transient_http(httpx.HTTPStatusError("429", request=req, response=resp)) is True

    def test_http_503_is_transient(self):
        import httpx
        req = httpx.Request("GET", "http://x")
        resp = httpx.Response(503, request=req)
        assert _is_transient_http(httpx.HTTPStatusError("503", request=req, response=resp)) is True

    def test_http_404_not_transient(self):
        import httpx
        req = httpx.Request("GET", "http://x")
        resp = httpx.Response(404, request=req)
        assert _is_transient_http(httpx.HTTPStatusError("404", request=req, response=resp)) is False

    def test_http_403_not_transient(self):
        import httpx
        req = httpx.Request("GET", "http://x")
        resp = httpx.Response(403, request=req)
        assert _is_transient_http(httpx.HTTPStatusError("403", request=req, response=resp)) is False

    def test_api_429_transient(self):
        from xparse_client.exceptions import RateLimitError
        assert _is_transient_api(RateLimitError("rate", status_code=429)) is True

    def test_api_500_transient(self):
        from xparse_client.exceptions import ServerError
        assert _is_transient_api(ServerError("boom", status_code=500)) is True

    def test_api_404_not_transient(self):
        from xparse_client.exceptions import NotFoundError
        assert _is_transient_api(NotFoundError("gone", status_code=404)) is False

    def test_api_no_status_transient(self):
        from xparse_client.exceptions import APIError
        assert _is_transient_api(APIError("net?", status_code=None)) is True


# ======================================================================
# build_parser
# ======================================================================

class TestBuildParser:
    """测试 CLI 参数解析器."""

    def test_returns_parser(self):
        parser = build_parser()
        assert isinstance(parser, argparse.ArgumentParser)

    def test_file_argument(self):
        parser = build_parser()
        args = parser.parse_args(["--file", "test.pdf"])
        assert args.file == "test.pdf"
        assert args.url is None

    def test_url_argument(self):
        parser = build_parser()
        args = parser.parse_args(["--url", "https://example.com/doc.pdf"])
        assert args.url == "https://example.com/doc.pdf"
        assert args.file is None

    def test_requires_one_source(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args([])

    def test_default_values(self):
        parser = build_parser()
        args = parser.parse_args(["--file", "test.pdf"])
        assert args.output == "./output"
        assert args.parse_mode == "auto"
        assert args.engine == "textin"
        assert args.password is None
        assert args.page_range is None
        assert args.timeout == 1800
        assert args.poll_interval == 5
        assert args.verbose is False

    def test_short_flags(self):
        parser = build_parser()
        args = parser.parse_args(["-f", "test.pdf", "-o", "/tmp/out", "-v"])
        assert args.file == "test.pdf"
        assert args.output == "/tmp/out"
        assert args.verbose is True

    def test_all_options(self):
        parser = build_parser()
        args = parser.parse_args([
            "--file", "enc.pdf",
            "--output", "./results",
            "--password", "secret",
            "--parse-mode", "scan",
            "--engine", "mineru",
            "--page-range", "1-10",
            "--timeout", "600",
            "--poll-interval", "10",
            "--verbose",
        ])
        assert args.file == "enc.pdf"
        assert args.output == "./results"
        assert args.password == "secret"
        assert args.parse_mode == "scan"
        assert args.engine == "mineru"
        assert args.page_range == "1-10"
        assert args.timeout == 600
        assert args.poll_interval == 10
        assert args.verbose is True

    def test_parse_mode_invalid(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["--file", "test.pdf", "--parse-mode", "invalid"])

    def test_engine_invalid(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["--file", "test.pdf", "--engine", "unknown"])


# ======================================================================
# build_config
# ======================================================================

class TestBuildConfig:
    """测试 SDK 配置构建."""

    def test_default_config(self):
        cfg = build_config(password=None, parse_mode="auto", engine="textin", page_range=None)
        # 序列化检查
        d = json.loads(cfg.model_dump_json())

        # 能力开关
        caps = d["capabilities"]
        assert caps["include_hierarchy"] is True
        assert caps["include_table_structure"] is True
        assert caps["title_tree"] is True
        assert caps["table_view"] == "markdown"
        assert caps["pages"] is False
        assert caps["include_inline_objects"] is False

        # 引擎
        eng = d["config"]
        assert eng["force_engine"] is None  # textin 是默认，不显式传
        assert eng["engine_params"]["formula_level"] == 1

        # 无密码时 document 为 null
        assert d["document"] is None

        # 无范围时 scope 为 null
        assert d["scope"] is None

    def test_custom_engine(self):
        cfg = build_config(password=None, parse_mode="auto", engine="mineru", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["config"]["force_engine"] == "mineru"

    def test_paddle_ocr_engine(self):
        cfg = build_config(password=None, parse_mode="auto", engine="paddle_ocr", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["config"]["force_engine"] == "paddle_ocr"

    def test_parse_mode_auto_not_in_engine_params(self):
        """auto 模式不写 parse_mode，让服务端自选."""
        cfg = build_config(password=None, parse_mode="auto", engine="textin", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert "parse_mode" not in d["config"]["engine_params"]

    def test_parse_mode_scan_in_engine_params(self):
        cfg = build_config(password=None, parse_mode="scan", engine="textin", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["config"]["engine_params"]["parse_mode"] == "scan"

    def test_parse_mode_vlm_in_engine_params(self):
        cfg = build_config(password=None, parse_mode="vlm", engine="textin", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["config"]["engine_params"]["parse_mode"] == "vlm"

    def test_password(self):
        cfg = build_config(password="secret123", parse_mode="auto", engine="textin", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["document"]["password"] == "secret123"

    def test_password_none_omits_document(self):
        cfg = build_config(password=None, parse_mode="auto", engine="textin", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["document"] is None

    def test_page_range(self):
        cfg = build_config(password=None, parse_mode="auto", engine="textin", page_range="1-5")
        d = json.loads(cfg.model_dump_json())
        assert d["scope"]["page_range"] == "1-5"

    def test_page_range_none_omits_scope(self):
        cfg = build_config(password=None, parse_mode="auto", engine="textin", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["scope"] is None

    def test_formula_level_always_set(self):
        cfg = build_config(password=None, parse_mode="auto", engine="textin", page_range=None)
        d = json.loads(cfg.model_dump_json())
        assert d["config"]["engine_params"]["formula_level"] == 1


# ======================================================================
# _validate_response
# ======================================================================

class TestValidateResponse:
    """测试 API 响应校验."""

    @pytest.fixture
    def logger(self):
        return setup_logger()

    def test_valid_response_with_elements(self, logger):
        raw = {"elements": [], "markdown": "# Hello"}
        assert _validate_response(raw, logger) is True

    def test_valid_response_markdown_only(self, logger):
        raw = {"markdown": "# Title\n\nContent"}
        assert _validate_response(raw, logger) is True

    def test_missing_elements_and_markdown(self, logger):
        raw = {"foo": "bar"}
        assert _validate_response(raw, logger) is False

    def test_empty_dict(self, logger):
        assert _validate_response({}, logger) is False

    def test_non_dict(self, logger):
        assert _validate_response([], logger) is False
        assert _validate_response("string", logger) is False
        assert _validate_response(None, logger) is False

    def test_error_response_with_code(self, logger):
        raw = {"code": 40003, "message": "余额不足"}
        assert _validate_response(raw, logger) is False

    def test_success_code_with_elements(self, logger):
        raw = {"code": 200, "message": "success", "elements": [], "markdown": "ok"}
        assert _validate_response(raw, logger) is True


# ======================================================================
# _save_output
# ======================================================================

class TestSaveOutput:
    """测试文件保存."""

    @pytest.fixture
    def logger(self):
        return setup_logger()

    def test_saves_md_and_json(self, logger):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "output"
            md_path, json_path = _save_output(
                out_dir, "test_stem", "# Hello", {"key": "value"}, logger,
            )
            assert md_path.exists()
            assert json_path.exists()
            assert md_path.read_text(encoding="utf-8") == "# Hello"
            data = json.loads(json_path.read_text(encoding="utf-8"))
            assert data["key"] == "value"

    def test_warns_on_overwrite(self, logger):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "output"
            # 先写一次
            _save_output(out_dir, "stem", "# first", {"a": 1}, logger)

            # 再写一次 — 用 logging 模块捕获 pdf-insight logger 的输出
            import io
            stream = io.StringIO()
            handler = logging.StreamHandler(stream)
            handler.setLevel(logging.WARNING)
            logging.getLogger("pdf-insight").addHandler(handler)
            try:
                _save_output(out_dir, "stem", "# second", {"a": 2}, logger)
                output = stream.getvalue()
                assert "覆盖已有文件" in output
            finally:
                logging.getLogger("pdf-insight").removeHandler(handler)

            # 内容应该是第二次写入的
            assert out_dir.joinpath("stem.md").read_text(encoding="utf-8") == "# second"

    def test_creates_nested_directories(self, logger):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "deeply" / "nested" / "output"
            md_path, json_path = _save_output(out_dir, "f", "# ok", {}, logger)
            assert out_dir.is_dir()
            assert md_path.exists()
