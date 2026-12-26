"""FMOD Studio 命令行构建模块的单元测试。"""

from pathlib import Path
import subprocess

import pytest

from resource import fmod_build


def test_build_command_orders_options_before_project() -> None:
    """验证构建命令先写选项、最后写工程路径，并拼接多平台与银行名单。"""
    log_dir = Path("logs/fmod")
    request = fmod_build.FmodBuildRequest(
        project=Path("client/art/fmod/default/demo.fspro"),
        platforms=("Desktop", "Mobile", "WebGL"),
        banks=("UI_01", "UI_02"),
        diagnostic=True,
        ignore_warnings=True,
        log_dir=log_dir,
    )

    command = fmod_build.build_command(Path("fmodstudiocl.exe"), request)

    assert command == (
        "fmodstudiocl.exe",
        "-build",
        "-banks",
        "UI_01,UI_02",
        "-platforms",
        "Desktop,Mobile,WebGL",
        "-diagnostic",
        "-ignore-warnings",
        "-log-dir",
        str(log_dir),
        str(request.project),
    )


def test_build_command_omits_empty_optional_options() -> None:
    """验证没有银行、平台等可选参数时只保留 -build 与工程路径。"""
    request = fmod_build.FmodBuildRequest(project=Path("demo.fspro"), platforms=())

    command = fmod_build.build_command(Path("fmodstudiocl.exe"), request)

    assert command == ("fmodstudiocl.exe", "-build", "demo.fspro")


def test_split_csv_trims_items_and_drops_empty_entries() -> None:
    """验证逗号分隔参数会去掉空白项与首尾空格。"""
    assert fmod_build.split_csv(" Desktop, ,Mobile ,") == ("Desktop", "Mobile")
    assert fmod_build.split_csv("") == ()


def test_resolve_fmod_exe_prefers_explicit_path(tmp_path: Path) -> None:
    """验证显式传入的可执行文件存在时优先使用。"""
    explicit = tmp_path / "fmodstudiocl.exe"
    explicit.write_bytes(b"stub")

    resolved = fmod_build.resolve_fmod_exe(explicit)

    assert resolved == explicit


def test_resolve_fmod_exe_rejects_missing_explicit_path(tmp_path: Path) -> None:
    """验证显式传入不存在的可执行文件时直接报错。"""
    missing = tmp_path / "missing" / "fmodstudiocl.exe"

    with pytest.raises(fmod_build.FmodStudioNotFoundError):
        fmod_build.resolve_fmod_exe(missing)


def test_resolve_fmod_exe_uses_environment_variable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """验证没有显式参数时读取 FMOD_STUDIO_CLI 环境变量。"""
    env_exe = tmp_path / "fmodstudiocl.exe"
    env_exe.write_bytes(b"stub")
    monkeypatch.setenv(fmod_build.FMOD_EXE_ENV, str(env_exe))

    resolved = fmod_build.resolve_fmod_exe(None)

    assert resolved == env_exe


def test_resolve_fmod_exe_falls_back_to_default_candidates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """验证 PATH 没有命中时回退到默认安装目录候选。"""
    candidate = tmp_path / "FMOD Studio 2.03.11" / "fmodstudiocl.exe"
    candidate.parent.mkdir(parents=True)
    candidate.write_bytes(b"stub")
    monkeypatch.delenv(fmod_build.FMOD_EXE_ENV, raising=False)
    monkeypatch.setattr(fmod_build.shutil, "which", lambda name: None)
    monkeypatch.setattr(fmod_build, "default_exe_candidates", lambda: (candidate,))

    resolved = fmod_build.resolve_fmod_exe(None)

    assert resolved == candidate


def test_build_fmod_project_invokes_subprocess(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """验证实际构建会把拼好的命令交给 subprocess.run 并返回退出码。"""
    exe = tmp_path / "fmodstudiocl.exe"
    exe.write_bytes(b"stub")
    project = tmp_path / "demo.fspro"
    project.write_text("<objects />", encoding="utf-8")
    captured: list[list[str]] = []

    def fake_run(args: list[str], check: bool = False) -> subprocess.CompletedProcess[bytes]:
        """记录传入的命令行参数并返回成功退出码，避免测试启动真实 FMOD Studio。"""
        captured.append(args)
        return subprocess.CompletedProcess(args=args, returncode=0)

    monkeypatch.setattr(fmod_build.subprocess, "run", fake_run)
    request = fmod_build.FmodBuildRequest(
        project=project,
        platforms=("Desktop", "Mobile", "WebGL"),
        fmod_exe=exe,
    )

    result = fmod_build.build_fmod_project(request)

    assert captured == [list(result.command)]
    assert result.exit_code == 0
    assert result.succeeded is True


def test_build_fmod_project_dry_run_skips_subprocess(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """验证演练模式只生成命令，不真正启动进程。"""
    exe = tmp_path / "fmodstudiocl.exe"
    exe.write_bytes(b"stub")
    project = tmp_path / "demo.fspro"
    project.write_text("<objects />", encoding="utf-8")

    def fail_run(args: list[str], check: bool = False) -> subprocess.CompletedProcess[bytes]:
        """演练模式不应调用子进程，一旦调用就让测试失败。"""
        raise AssertionError("dry-run 不应调用 subprocess.run")

    monkeypatch.setattr(fmod_build.subprocess, "run", fail_run)
    request = fmod_build.FmodBuildRequest(project=project, fmod_exe=exe, dry_run=True)

    result = fmod_build.build_fmod_project(request)

    assert result.dry_run is True
    assert result.succeeded is True
    assert result.command[-1] == str(project)


def test_build_fmod_project_rejects_missing_project(tmp_path: Path) -> None:
    """验证工程文件不存在时抛出 FileNotFoundError。"""
    request = fmod_build.FmodBuildRequest(project=tmp_path / "missing.fspro")

    with pytest.raises(FileNotFoundError):
        fmod_build.build_fmod_project(request)


def test_main_reports_missing_fmod_exe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """验证找不到 FMOD Studio 命令行时返回非零退出码并输出错误。"""
    project = tmp_path / "demo.fspro"
    project.write_text("<objects />", encoding="utf-8")

    def raise_missing(explicit: Path | None) -> Path:
        """模拟本机没有安装 FMOD Studio 的情况。"""
        raise fmod_build.FmodStudioNotFoundError("找不到 FMOD Studio 命令行")

    monkeypatch.setattr(fmod_build, "resolve_fmod_exe", raise_missing)

    exit_code = fmod_build.main(["--project", str(project)])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "找不到 FMOD Studio 命令行" in captured.err


def test_main_dry_run_uses_desktop_mobile_webgl_defaults(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """验证命令行默认平台包含 Desktop、Mobile、WebGL，演练模式返回 0。"""
    exe = tmp_path / "fmodstudiocl.exe"
    exe.write_bytes(b"stub")
    project = tmp_path / "demo.fspro"
    project.write_text("<objects />", encoding="utf-8")

    exit_code = fmod_build.main(["--project", str(project), "--fmod-exe", str(exe), "--dry-run"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Desktop,Mobile,WebGL" in captured.out
    assert "仅演练" in captured.out
