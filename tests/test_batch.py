"""测试 scripts/batch.py — 批处理 CLI、调度逻辑、结果收集.

以及 scripts/utils.py 新增的 find_files() 函数。
"""

import argparse
import json
import logging
import os
import signal
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.batch import (
    MAX_CONCURRENCY,
    _FileLogAdapter,
    _load_state,
    _output_exists,
    _print_batch_summary,
    _resolve_stem,
    _result_to_summary_entry,
    _save_summary,
    _seed_used_stems,
    _should_skip,
    _summary_meta,
    build_parser,
)
from scripts.parse import parse_single_file
from scripts.utils import find_files, setup_logger


# ======================================================================
# find_files（在 utils.py 中新增）
# ======================================================================

class TestFindFiles:
    """测试目录扫描."""

    def test_finds_pdf_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.pdf").touch()
            (Path(tmp) / "b.pdf").touch()
            (Path(tmp) / "c.xyz").touch()  # 非文档扩展名，应被过滤
            (Path(tmp) / "d.docx").touch()

            result = find_files(tmp)
            names = [p.name for p in result]
            assert names == ["a.pdf", "b.pdf", "d.docx"]  # 按文件名排序

    def test_finds_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "photo.png").touch()
            (Path(tmp) / "scan.jpg").touch()
            (Path(tmp) / "unknown.xyz").touch()

            result = find_files(tmp)
            names = [p.name for p in result]
            assert names == ["photo.png", "scan.jpg"]

    def test_recursive_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "root.pdf").touch()
            sub = Path(tmp) / "sub"
            sub.mkdir()
            (sub / "nested.pdf").touch()

            result = find_files(tmp)  # 默认 recursive=True
            names = [p.name for p in result]
            assert names == ["nested.pdf", "root.pdf"]

    def test_non_recursive(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "root.pdf").touch()
            sub = Path(tmp) / "sub"
            sub.mkdir()
            (sub / "nested.pdf").touch()

            result = find_files(tmp, recursive=False)
            names = [p.name for p in result]
            assert names == ["root.pdf"]
            assert "nested.pdf" not in names

    def test_skips_hidden_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".hidden.pdf").touch()
            (Path(tmp) / "visible.pdf").touch()

            result = find_files(tmp)
            names = [p.name for p in result]
            assert names == ["visible.pdf"]

    def test_skips_hidden_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            hidden_dir = Path(tmp) / ".hidden_dir"
            hidden_dir.mkdir()
            (hidden_dir / "inside.pdf").touch()
            (Path(tmp) / "top.pdf").touch()

            result = find_files(tmp)
            names = [p.name for p in result]
            assert names == ["top.pdf"]

    def test_skips_macosx_junk(self):
        with tempfile.TemporaryDirectory() as tmp:
            junk = Path(tmp) / "__MACOSX"
            junk.mkdir()
            (junk / "resource.pdf").touch()
            (Path(tmp) / "doc.pdf").touch()

            result = find_files(tmp)
            names = [p.name for p in result]
            assert names == ["doc.pdf"]

    def test_nonexistent_directory_raises(self):
        with pytest.raises(FileNotFoundError, match="目录不存在"):
            find_files("/tmp/__nonexistent_dir_xyz_12345")

    def test_file_not_directory_raises(self):
        with tempfile.NamedTemporaryFile() as f:
            with pytest.raises(NotADirectoryError, match="路径不是目录"):
                find_files(f.name)

    def test_empty_directory_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = find_files(tmp)
            assert result == []

    def test_result_paths_are_absolute(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "x.pdf").touch()
            result = find_files(tmp)
            assert result[0].is_absolute()

    def test_excel_ppt_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "data.xlsx").touch()
            (Path(tmp) / "slides.pptx").touch()
            (Path(tmp) / "sheet.xls").touch()

            result = find_files(tmp)
            names = [p.name for p in result]
            assert "data.xlsx" in names
            assert "slides.pptx" in names
            assert "sheet.xls" in names

    def test_sorting_is_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Z.pdf").touch()
            (Path(tmp) / "a.pdf").touch()
            (Path(tmp) / "B.pdf").touch()

            result = find_files(tmp)
            names = [p.name for p in result]
            # 大小写不敏感排序: a, B, Z
            assert names == ["a.pdf", "B.pdf", "Z.pdf"]


# ======================================================================
# build_parser
# ======================================================================

class TestBatchBuildParser:
    """测试批处理 CLI 参数解析."""

    def test_returns_parser(self):
        parser = build_parser()
        assert isinstance(parser, argparse.ArgumentParser)

    def test_dir_required(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args([])

    def test_dir_argument(self):
        parser = build_parser()
        args = parser.parse_args(["--dir", "./pdfs/"])
        assert args.dir == "./pdfs/"

    def test_short_flag(self):
        parser = build_parser()
        args = parser.parse_args(["-d", "/data"])
        assert args.dir == "/data"

    def test_default_values(self):
        parser = build_parser()
        args = parser.parse_args(["--dir", "./pdfs/"])
        assert args.output == "./batch_output"
        assert args.workers == 2  # 默认满并发（TextIn 上限 2）
        assert args.retries == 2
        assert args.flat is False
        assert args.stop_on_error is False
        assert args.skip_existing is False
        assert args.dry_run is False
        assert args.log_file is None
        assert args.parse_mode == "auto"
        assert args.engine == "textin"
        assert args.password is None
        assert args.page_range is None
        assert args.timeout == 1800
        assert args.poll_interval == 5
        assert args.verbose is False

    def test_all_options(self):
        parser = build_parser()
        args = parser.parse_args([
            "--dir", "./docs/",
            "--output", "./results/",
            "--workers", "2",
            "--retries", "3",
            "--flat",
            "--stop-on-error",
            "--skip-existing",
            "--dry-run",
            "--password", "secret",
            "--parse-mode", "scan",
            "--engine", "mineru",
            "--page-range", "1-10",
            "--timeout", "600",
            "--poll-interval", "10",
            "--verbose",
            "--log-file", "/tmp/batch.log",
        ])
        assert args.dir == "./docs/"
        assert args.output == "./results/"
        assert args.workers == 2
        assert args.retries == 3
        assert args.flat is True
        assert args.stop_on_error is True
        assert args.skip_existing is True
        assert args.dry_run is True
        assert args.log_file == "/tmp/batch.log"
        assert args.password == "secret"
        assert args.parse_mode == "scan"
        assert args.engine == "mineru"
        assert args.page_range == "1-10"
        assert args.timeout == 600
        assert args.poll_interval == 10
        assert args.verbose is True

    def test_workers_zero_accepted_by_parser(self):
        """workers=0 argparse 不拒绝；clamp 在 run_batch 内处理（max(1,0)=1）。"""
        parser = build_parser()
        args = parser.parse_args(["--dir", "./x/", "--workers", "0"])
        assert args.workers == 0

    def test_parse_mode_invalid(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["--dir", "./x/", "--parse-mode", "invalid"])

    def test_engine_invalid(self):
        parser = build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["--dir", "./x/", "--engine", "unknown"])


# ======================================================================
# _result_to_summary_entry
# ======================================================================

class TestResultToSummaryEntry:
    """测试结果 → summary 条目转换."""

    def test_success_entry(self):
        result = {
            "filename": "report.pdf",
            "stem": "report",
            "md_path": Path("/out/report/report.md"),
            "json_path": Path("/out/report/report.json"),
            "raw": {"success_count": 5, "elements": [{"type": "Title"}] * 10},
            "markdown": "# Hello",
            "elapsed": 12.3,
        }
        entry = _result_to_summary_entry(result, "report.pdf")
        assert entry["filename"] == "report.pdf"
        assert entry["stem"] == "report"
        assert entry["status"] == "success"
        assert entry["elapsed"] == 12.3
        assert entry["pages"] == 5
        assert entry["elements"] == 10
        assert "md_path" in entry
        assert "json_path" in entry

    def test_failed_entry(self):
        entry = _result_to_summary_entry(None, "bad.pdf")
        assert entry["filename"] == "bad.pdf"
        assert entry["status"] == "failed"
        assert "error" in entry

    def test_success_with_zero_pages(self):
        result = {
            "filename": "empty.pdf",
            "stem": "empty",
            "md_path": Path("/out/empty.md"),
            "json_path": Path("/out/empty.json"),
            "raw": {},
            "markdown": "",
            "elapsed": 1.0,
        }
        entry = _result_to_summary_entry(result, "empty.pdf")
        assert entry["status"] == "success"
        assert entry["pages"] == 0
        assert entry["elements"] == 0


# ======================================================================
# _save_summary
# ======================================================================

class TestSaveSummary:
    """测试 summary.json 保存."""

    @pytest.fixture
    def logger(self):
        return setup_logger()

    def test_saves_valid_json(self, logger):
        entries = [
            {"filename": "a.pdf", "stem": "a", "status": "success",
             "elapsed": 5.0, "md_path": "/out/a/a.md", "json_path": "/out/a/a.json",
             "pages": 3, "elements": 20},
            {"filename": "b.pdf", "status": "failed", "error": "timeout"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "batch_output"
            path = _save_summary(entries, out_dir, logger)
            assert path.exists()
            data = json.loads(path.read_text(encoding="utf-8"))
            assert data["total"] == 2
            assert data["success"] == 1
            assert data["failed"] == 1
            assert len(data["results"]) == 2

    def test_all_success(self, logger):
        entries = [
            {"filename": f"f{i}.pdf", "status": "success"} for i in range(5)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "all_ok"
            path = _save_summary(entries, out_dir, logger)
            data = json.loads(path.read_text(encoding="utf-8"))
            assert data["total"] == 5
            assert data["success"] == 5
            assert data["failed"] == 0

    def test_all_failed(self, logger):
        entries = [
            {"filename": f"f{i}.pdf", "status": "failed"} for i in range(3)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "all_bad"
            path = _save_summary(entries, out_dir, logger)
            data = json.loads(path.read_text(encoding="utf-8"))
            assert data["total"] == 3
            assert data["success"] == 0
            assert data["failed"] == 3

    def test_creates_output_dir(self, logger):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "deeply" / "nested" / "summary_out"
            path = _save_summary([], out_dir, logger)
            assert out_dir.is_dir()
            assert path.exists()


# ======================================================================
# _print_batch_summary（不验证输出内容，只确保不抛异常）
# ======================================================================

class TestPrintBatchSummary:
    """测试终端汇总打印."""

    def test_does_not_raise(self):
        logger = setup_logger()
        entries = [
            {"filename": "ok.pdf", "status": "success",
             "pages": 5, "elements": 42, "elapsed": 10.0},
            {"filename": "bad.pdf", "status": "failed",
             "error": "创建任务失败"},
        ]
        _print_batch_summary(entries, 15.0, logger)  # 不应抛异常

    def test_empty_entries(self):
        logger = setup_logger()
        _print_batch_summary([], 0.0, logger)  # 不应抛异常

    def test_all_success_no_errors_in_log(self):
        logger = setup_logger()
        entries = [
            {"filename": "a.pdf", "status": "success",
             "pages": 1, "elements": 1, "elapsed": 1.0},
        ]
        _print_batch_summary(entries, 1.0, logger)


# ======================================================================
# parse_single_file 导入 & 签名验证
# ======================================================================

class TestParseSingleFileImport:
    """验证 parse_single_file 可从 parse 模块导入且签名正确."""

    def test_is_callable(self):
        assert callable(parse_single_file)

    def test_has_expected_params(self):
        import inspect
        sig = inspect.signature(parse_single_file)
        params = list(sig.parameters.keys())
        assert "client" in params
        assert "file_data" in params
        assert "filename" in params
        assert "config" in params
        assert "output_dir" in params
        assert "flat" in params
        assert "timeout" in params
        assert "poll_interval" in params
        assert "logger" in params
        assert "stem" in params  # 新增：批量去重时由调度方传入


# ======================================================================
# 并发上限 & 默认值
# ======================================================================

class TestConcurrency:
    """并发约束相关."""

    def test_max_concurrency_is_two(self):
        assert MAX_CONCURRENCY == 2

    def test_default_workers_is_two(self):
        parser = build_parser()
        args = parser.parse_args(["--dir", "./x/"])
        assert args.workers == 2


# ======================================================================
# stem 去重
# ======================================================================

class TestResolveStem:
    """测试 stem 冲突去重（C2）。"""

    def test_no_collision(self):
        import threading
        used: set[str] = set()
        lock = threading.Lock()
        assert _resolve_stem("report.pdf", used, lock) == "report"
        assert "report" in used

    def test_collision_appends_suffix(self):
        import threading
        used = {"report"}
        lock = threading.Lock()
        assert _resolve_stem("report.pdf", used, lock) == "report_2"

    def test_multiple_collisions(self):
        import threading
        used = {"report", "report_2", "report_3"}
        lock = threading.Lock()
        assert _resolve_stem("report.pdf", used, lock) == "report_4"

    def test_case_insensitive_collision(self):
        """report.pdf 与 report.PDF 清理后 stem 相同 → 去重."""
        import threading
        used: set[str] = set()
        lock = threading.Lock()
        s1 = _resolve_stem("report.pdf", used, lock)
        s2 = _resolve_stem("report.PDF", used, lock)
        assert s1 != s2
        assert {s1, s2} == {"report", "report_2"}


class TestSeedUsedStems:
    """测试 stem 种子收集（不覆盖历史输出）。"""

    def test_flat_reserves_foreign_stems(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "old.md").touch()
            (out / "old.json").touch()
            # "old" 不在当前批次 → 保留；"report" 在当前批次 → 不保留
            stems = _seed_used_stems(out, flat=True, current_stems={"report"})
            assert "old" in stems
            assert "summary" in stems  # flat 模式保留 summary
            assert "report" not in stems

    def test_nonflat_reserves_foreign_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "old").mkdir()
            (out / "old" / "old.md").touch()
            stems = _seed_used_stems(out, flat=False, current_stems={"report"})
            assert "old" in stems
            assert "report" not in stems


# ======================================================================
# 断点续跑
# ======================================================================

class TestResume:
    """测试断点续跑（A1）。"""

    def test_output_exists_flat(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "doc.md").touch()
            assert _output_exists(out, "doc", flat=True) is False  # 缺 json
            (out / "doc.json").touch()
            assert _output_exists(out, "doc", flat=True) is True

    def test_output_exists_subdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "doc").mkdir()
            (out / "doc" / "doc.md").touch()
            (out / "doc" / "doc.json").touch()
            assert _output_exists(out, "doc", flat=False) is True

    def test_should_skip_success_with_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "doc").mkdir()
            (out / "doc" / "doc.md").touch()
            (out / "doc" / "doc.json").touch()
            state = {"/x/doc.pdf": {"status": "success", "stem": "doc"}}
            assert _should_skip("/x/doc.pdf", state, out, flat=False) is True

    def test_should_skip_skipped_status(self):
        """上一轮被跳过的文件，下一轮仍应跳过（多次运行幂等）。"""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "doc").mkdir()
            (out / "doc" / "doc.md").touch()
            (out / "doc" / "doc.json").touch()
            state = {"/x/doc.pdf": {"status": "skipped", "stem": "doc"}}
            assert _should_skip("/x/doc.pdf", state, out, flat=False) is True

    def test_should_not_skip_failed(self):
        state = {"/x/doc.pdf": {"status": "failed", "stem": "doc"}}
        assert _should_skip("/x/doc.pdf", state, Path("/tmp"), flat=False) is False

    def test_should_not_skip_if_files_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = {"/x/doc.pdf": {"status": "success", "stem": "doc"}}
            assert _should_skip("/x/doc.pdf", state, Path(tmp), flat=False) is False

    def test_load_state_roundtrip(self):
        """_save_summary 写出后 _load_state 能按 source_path 读回."""
        logger = setup_logger()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            entries = [
                {"filename": "a.pdf", "source_path": "/x/a.pdf", "stem": "a",
                 "status": "success", "md_path": str(out / "a/a.md")},
                {"filename": "b.pdf", "source_path": "/x/b.pdf",
                 "status": "failed", "error": "boom"},
            ]
            _save_summary(entries, out, logger)
            state = _load_state(out, logger)
            assert set(state.keys()) == {"/x/a.pdf", "/x/b.pdf"}
            assert state["/x/a.pdf"]["stem"] == "a"

    def test_load_state_missing_file_returns_empty(self):
        logger = setup_logger()
        with tempfile.TemporaryDirectory() as tmp:
            assert _load_state(Path(tmp), logger) == {}

    def test_load_state_corrupt_returns_empty(self):
        logger = setup_logger()
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "summary.json").write_text("not json{{", encoding="utf-8")
            assert _load_state(Path(tmp), logger) == {}


# ======================================================================
# summary 元信息 & 原子写
# ======================================================================

class TestSummaryMeta:
    """测试 summary.json 元信息（D1）与原子写。"""

    def test_meta_includes_required_fields(self):
        parser = build_parser()
        args = parser.parse_args(["--dir", "./x/", "--engine", "mineru"])
        meta = _summary_meta("2026-06-27T10:00:00", "./x/", args, workers=2)
        assert meta["version"] == 1
        assert meta["started_at"] == "2026-06-27T10:00:00"
        assert "updated_at" in meta
        assert "input_dir" in meta
        assert meta["config"]["engine"] == "mineru"
        assert meta["config"]["workers"] == 2

    def test_save_summary_atomic_no_tmp_left(self):
        logger = setup_logger()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            _save_summary([], out, logger)
            assert (out / "summary.json").exists()
            assert not (out / "summary.json.tmp").exists()  # 临时文件已 rename

    def test_save_summary_counts_skipped(self):
        logger = setup_logger()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            entries = [
                {"filename": "a.pdf", "status": "success"},
                {"filename": "b.pdf", "status": "failed"},
                {"filename": "c.pdf", "status": "skipped"},
            ]
            _save_summary(entries, out, logger, meta={"version": 1})
            data = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            assert data["success"] == 1
            assert data["failed"] == 1
            assert data["skipped"] == 1
            assert data["version"] == 1


# ======================================================================
# 日志适配器
# ======================================================================

class TestFileLogAdapter:
    """测试 [filename] 前缀日志适配器（D3）。"""

    def test_prefixes_filename(self):
        logger = setup_logger()
        adapter = _FileLogAdapter(logger, {"filename": "doc.pdf"})
        msg, _ = adapter.process("开始处理", {})
        assert msg == "[doc.pdf] 开始处理"


# ======================================================================
# SIGINT 处理器
# ======================================================================

class TestSigintHandler:
    """测试显式 SIGINT 处理器抛出 KeyboardInterrupt。"""

    def test_raises_keyboard_interrupt(self):
        from scripts.batch import _sigint_to_keyboard_interrupt
        with pytest.raises(KeyboardInterrupt):
            _sigint_to_keyboard_interrupt(signal.SIGINT, None)


# ======================================================================
# _result_to_summary_entry 含 source_path
# ======================================================================

class TestResultToSummaryEntrySourcePath:
    """测试 summary 条目带 source_path。"""

    def test_success_includes_source_path(self):
        result = {
            "filename": "report.pdf", "stem": "report",
            "md_path": Path("/out/report/report.md"),
            "json_path": Path("/out/report/report.json"),
            "raw": {"success_count": 3, "elements": []},
            "markdown": "# x", "elapsed": 5.0,
        }
        entry = _result_to_summary_entry(result, "report.pdf", source_path="/x/report.pdf")
        assert entry["source_path"] == "/x/report.pdf"
        assert entry["status"] == "success"

    def test_failed_includes_source_path(self):
        entry = _result_to_summary_entry(None, "bad.pdf", source_path="/x/bad.pdf")
        assert entry["source_path"] == "/x/bad.pdf"
        assert entry["status"] == "failed"
