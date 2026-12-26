"""验证资源构建完成后的 Jenkins Upload 自动触发脚本。"""

from __future__ import annotations

import importlib.util
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
JENKINS_DIR = PROJECT_ROOT / "jenkins"
SRC_DIR = PROJECT_ROOT / "src"
for module_path in (str(JENKINS_DIR), str(SRC_DIR)):
    if module_path not in sys.path:
        sys.path.insert(0, module_path)

from core.platforms import BuildPlatform  # noqa: E402
from compatibility.file_list_dto import create_file_list_row  # noqa: E402
from ports.ci import CiJobHandle, CiJobRequest  # noqa: E402
from resource_hotupdate.git_publish import GitPublishResult  # noqa: E402
from resource_hotupdate.publisher import FileChangeSet  # noqa: E402
from resource_hotupdate.protocol import HotUpdateFileList  # noqa: E402
from resource_hotupdate.release_metadata import ReleaseMetadata, ReleaseTriggerMode  # noqa: E402


def _load_module(name: str, path: Path) -> Any:
    """按文件路径加载 Jenkins 脚本模块。"""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


AUTO_UPLOAD = _load_module("jenkins_auto_upload", JENKINS_DIR / "auto_upload.py")
RUN_RES = _load_module("jenkins_run_res_auto", JENKINS_DIR / "run_res.py")
RUN_AUDIO = _load_module("jenkins_run_audio_auto", JENKINS_DIR / "run_audio.py")
RUN_UPLOAD = _load_module("jenkins_run_upload_res", JENKINS_DIR / "run_upload_res.py")


class _TriggerClient:
    """记录自动 Upload 请求并返回固定队列句柄。"""

    def __init__(self) -> None:
        """初始化请求记录。"""
        self.requests: list[CiJobRequest] = []

    def trigger_parameterized_with_crumb(self, request: CiJobRequest) -> CiJobHandle:
        """保存请求并返回固定队列 ID。"""
        self.requests.append(request)
        return CiJobHandle(request.job_name, "71")


def _git_commit(repo: Path) -> str:
    """初始化带远端 main 的测试资源仓库并返回完整 SHA。"""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    bare = repo.parent / f"{repo.name}.git"
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(bare)],
        check=True,
        capture_output=True,
        env=env,
    )
    for arguments in (
        ("init", "--initial-branch=main"),
        ("config", "user.name", "自动触发测试"),
        ("config", "user.email", "trigger@example.invalid"),
    ):
        subprocess.run(["git", "-C", str(repo), *arguments], check=True, capture_output=True, env=env)
    (repo / "resource.bin").write_bytes(b"resource")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "初始化资源"],
        check=True,
        capture_output=True,
        env=env,
    )
    subprocess.run(
        ["git", "-C", str(repo), "remote", "add", "origin", str(bare)],
        check=True,
        capture_output=True,
        env=env,
    )
    subprocess.run(
        ["git", "-C", str(repo), "push", "-u", "origin", "main"],
        check=True,
        capture_output=True,
        env=env,
    )
    return subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        env=env,
    ).decode("ascii").strip()


def test_notify_upload_triggers_configured_job_with_current_resource_commit(
    tmp_path: Path,
) -> None:
    """验证 Jenkins 环境下自动触发传递当前资源 HEAD、平台与 Source 构建身份。"""
    repo = tmp_path / "BuildRes_android"
    repo.mkdir()
    commit = _git_commit(repo)
    client = _TriggerClient()
    environment = {
        "JENKINS_URL": "http://127.0.0.1:8080",
        "JOB_NAME": "spacetime_template_Android_Res_UI",
        "BUILD_NUMBER": "1119",
    }

    handle = AUTO_UPLOAD.notify_upload(
        BuildPlatform.ANDROID,
        {"upload_job": "spacetime_template_Android_Res_Upload"},
        repo,
        environ=environment,
        client=client,
    )

    assert handle == CiJobHandle("spacetime_template_Android_Res_Upload", "71")
    assert len(client.requests) == 1
    assert client.requests[0].parameters == (
        ("PLATFORM", "android"),
        ("RESOURCE_COMMIT", commit),
        ("SOURCE_JOB", "spacetime_template_Android_Res_UI"),
        ("SOURCE_BUILD_NO", "1119"),
    )


def test_notify_upload_triggers_wechat_upload_with_current_resource_commit(
    tmp_path: Path,
) -> None:
    """验证微信 WebGL 自动触发传递独立 Upload 任务、平台名、提交与来源身份。"""
    repo = tmp_path / "BuildRes_wechat"
    repo.mkdir()
    commit = _git_commit(repo)
    client = _TriggerClient()
    environment = {
        "JENKINS_URL": "http://127.0.0.1:8080",
        "JOB_NAME": "spacetime_template_WeChat_Res_Shader",
        "BUILD_NUMBER": "73",
    }

    handle = AUTO_UPLOAD.notify_upload(
        BuildPlatform.WEBGL,
        {"upload_job": "spacetime_template_WeChat_Res_Upload"},
        repo,
        environ=environment,
        client=client,
    )

    assert handle == CiJobHandle("spacetime_template_WeChat_Res_Upload", "71")
    assert len(client.requests) == 1
    assert client.requests[0].parameters == (
        ("PLATFORM", "webgl"),
        ("RESOURCE_COMMIT", commit),
        ("SOURCE_JOB", "spacetime_template_WeChat_Res_Shader"),
        ("SOURCE_BUILD_NO", "73"),
    )


def test_notify_upload_skips_local_run_and_rejects_partial_jenkins_environment(
    tmp_path: Path,
) -> None:
    """验证本地运行不访问 Jenkins，Jenkins 环境缺项时明确失败。"""
    repo = tmp_path / "BuildRes_ios"
    repo.mkdir()
    _git_commit(repo)
    client = _TriggerClient()
    settings = {"upload_job": "spacetime_template_iOS_Res_Upload"}

    local = AUTO_UPLOAD.notify_upload(
        BuildPlatform.IOS,
        settings,
        repo,
        environ={},
        client=client,
    )
    assert local is None
    assert client.requests == []

    with pytest.raises(RuntimeError, match="JENKINS_URL"):
        AUTO_UPLOAD.notify_upload(
            BuildPlatform.IOS,
            settings,
            repo,
            environ={"JOB_NAME": "job", "BUILD_NUMBER": "1"},
            client=client,
        )
    assert client.requests == []


def test_notify_upload_rejects_single_jenkins_credential_value(tmp_path: Path) -> None:
    """验证只设置用户名或只设置 API Token 时不会发送无认证或拼接错误请求。"""
    repo = tmp_path / "BuildRes_android"
    repo.mkdir()
    _git_commit(repo)
    environment = {
        "JENKINS_URL": "http://127.0.0.1:8080",
        "JOB_NAME": "source-job",
        "BUILD_NUMBER": "1",
        "JENKINS_USER": "user-only",
    }

    with pytest.raises(RuntimeError, match="JENKINS_API_TOKEN"):
        AUTO_UPLOAD.notify_upload(
            BuildPlatform.ANDROID,
            {"upload_job": "upload-job"},
            repo,
            environ=environment,
        )


def test_notify_upload_rejects_local_head_not_pushed_to_origin(tmp_path: Path) -> None:
    """验证本地 HEAD 领先资源远端时不会触发不存在的提交发布。"""
    repo = tmp_path / "BuildRes_android"
    repo.mkdir()
    _git_commit(repo)
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    (repo / "local-only.bin").write_bytes(b"unpublished")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", "仅本地提交"],
        check=True,
        capture_output=True,
        env=env,
    )
    client = _TriggerClient()

    with pytest.raises(RuntimeError, match="尚未推送"):
        AUTO_UPLOAD.notify_upload(
            BuildPlatform.ANDROID,
            {"upload_job": "spacetime_template_Android_Res_Upload"},
            repo,
            environ={
                "JENKINS_URL": "http://127.0.0.1:8080",
                "JOB_NAME": "source-job",
                "BUILD_NUMBER": "1",
            },
            client=client,
        )

    assert client.requests == []


def test_run_res_triggers_android_upload_after_successful_push(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Android 资源打包命令成功后立即通知 Android Upload。"""
    root = tmp_path / "template"
    tool_entry = tmp_path / "package_res.py"
    tool_entry.write_text("# tool", encoding="utf-8")
    settings = {
        "resource_repo": "https://github.com/example/res_android.git",
        "resource_dir": "BuildRes_android",
        "upload_job": "spacetime_template_Android_Res_Upload",
    }
    commands: list[list[str]] = []
    notifications: list[tuple[BuildPlatform, dict[str, str], Path]] = []

    def find_root(_start: Path) -> Path:
        """返回测试模板根目录。"""
        return root

    def resolve_platform() -> str:
        """返回 Android 平台名。"""
        return "android"

    def load_platform(_name: str) -> dict[str, str]:
        """返回测试 Android 配置。"""
        return settings

    def keep_url(url: str) -> str:
        """原样返回本地测试仓库地址。"""
        return url

    def selected_tasks() -> list[tuple[str, str]]:
        """返回固定 UI 任务。"""
        return [("ui", "UI 打包")]

    def record_command(command: list[str], _cwd: Path) -> None:
        """记录脚本生成的命令。"""
        commands.append(command)

    monkeypatch.setattr(RUN_RES, "_find_template_root", find_root)
    monkeypatch.setattr(RUN_RES, "TOOL_ENTRY", tool_entry)
    monkeypatch.setattr(RUN_RES, "resolve_platform_name", resolve_platform)
    monkeypatch.setattr(RUN_RES, "load_platform", load_platform)
    monkeypatch.setattr(RUN_RES, "remote_url_for_host", keep_url)
    monkeypatch.setattr(RUN_RES, "_selected_tasks", selected_tasks)
    monkeypatch.setattr(RUN_RES, "_run", record_command)

    def fake_notify(
        platform: BuildPlatform,
        platform_settings: dict[str, str],
        repo_dir: Path,
    ) -> CiJobHandle:
        """记录资源完成后调用的自动 Upload 参数。"""
        notifications.append((platform, dict(platform_settings), repo_dir))
        return CiJobHandle(platform_settings["upload_job"], "1")

    monkeypatch.setattr(RUN_RES, "notify_upload", fake_notify)

    assert RUN_RES.main() == 0
    assert len(commands) == 2
    assert notifications == [
        (BuildPlatform.ANDROID, settings, root.parent / "BuildRes_android")
    ]


def test_run_res_triggers_wechat_upload_after_successful_push(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """验证微信 WebGL 资源打包推送成功后立即通知微信专用 Upload。"""
    root = tmp_path / "template"
    tool_entry = tmp_path / "package_res.py"
    tool_entry.write_text("# tool", encoding="utf-8")
    settings = {
        "resource_repo": "https://github.com/example/res_wechat.git",
        "resource_dir": "BuildRes_wechat",
        "upload_job": "spacetime_template_WeChat_Res_Upload",
    }
    commands: list[list[str]] = []
    notifications: list[tuple[BuildPlatform, dict[str, str], Path]] = []

    monkeypatch.setattr(RUN_RES, "_find_template_root", lambda _start: root)
    monkeypatch.setattr(RUN_RES, "TOOL_ENTRY", tool_entry)
    monkeypatch.setattr(RUN_RES, "resolve_platform_name", lambda: "webgl")
    monkeypatch.setattr(RUN_RES, "load_platform", lambda _name: settings)
    monkeypatch.setattr(RUN_RES, "remote_url_for_host", lambda url: url)
    monkeypatch.setattr(RUN_RES, "_selected_tasks", lambda: [("shader", "Shader 打包")])
    monkeypatch.setattr(RUN_RES, "_run", lambda command, _cwd: commands.append(command))

    def fake_notify(
        platform: BuildPlatform,
        platform_settings: dict[str, str],
        repo_dir: Path,
    ) -> CiJobHandle:
        """记录微信资源完成后调用的自动 Upload 参数。"""
        notifications.append((platform, dict(platform_settings), repo_dir))
        return CiJobHandle(platform_settings["upload_job"], "73")

    monkeypatch.setattr(RUN_RES, "notify_upload", fake_notify)

    assert RUN_RES.main() == 0
    assert len(commands) == 2
    assert notifications == [
        (BuildPlatform.WEBGL, settings, root.parent / "BuildRes_wechat")
    ]
    output = capsys.readouterr().out
    assert "[结果] 成功：Shader 打包，已触发 Upload" in output


def test_run_audio_triggers_ios_upload_after_successful_sync(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 iOS 音效推送成功后立即通知 iOS Upload。"""
    root = tmp_path / "template"
    audio_root = root / "client/art/fmod/default/Build/Mobile"
    audio_root.mkdir(parents=True)
    (audio_root / "sound.bank").write_bytes(b"bank")
    tool_entry = tmp_path / "package_audio.py"
    tool_entry.write_text("# tool", encoding="utf-8")
    settings = {
        "resource_repo": "https://github.com/example/res_ios.git",
        "resource_dir": "BuildRes_ios",
        "audio_source": "client/art/fmod/default/Build/Mobile",
        "upload_job": "spacetime_template_iOS_Res_Upload",
    }
    commands: list[list[str]] = []
    notifications: list[tuple[BuildPlatform, dict[str, str], Path]] = []

    def find_root(_start: Path) -> Path:
        """返回测试模板根目录。"""
        return root

    def resolve_platform() -> str:
        """返回 iOS 平台名。"""
        return "ios"

    def load_platform(_name: str) -> dict[str, str]:
        """返回测试 iOS 配置。"""
        return settings

    def keep_url(url: str) -> str:
        """原样返回本地测试仓库地址。"""
        return url

    def record_command(command: list[str], _cwd: Path) -> None:
        """记录脚本生成的命令。"""
        commands.append(command)

    monkeypatch.setattr(RUN_AUDIO, "_find_template_root", find_root)
    monkeypatch.setattr(RUN_AUDIO, "TOOL_ENTRY", tool_entry)
    monkeypatch.setattr(RUN_AUDIO, "resolve_platform_name", resolve_platform)
    monkeypatch.setattr(RUN_AUDIO, "load_platform", load_platform)
    monkeypatch.setattr(RUN_AUDIO, "remote_url_for_host", keep_url)
    monkeypatch.setattr(RUN_AUDIO, "_run", record_command)
    monkeypatch.setenv("BUILD_AUDIO", "true")

    def fake_notify(
        platform: BuildPlatform,
        platform_settings: dict[str, str],
        repo_dir: Path,
    ) -> CiJobHandle:
        """记录音效完成后调用的自动 Upload 参数。"""
        notifications.append((platform, dict(platform_settings), repo_dir))
        return CiJobHandle(platform_settings["upload_job"], "2")

    monkeypatch.setattr(RUN_AUDIO, "notify_upload", fake_notify)

    assert RUN_AUDIO.main() == 0
    assert len(commands) == 2
    assert notifications == [
        (BuildPlatform.IOS, settings, root.parent / "BuildRes_ios")
    ]


def test_run_audio_triggers_wechat_upload_after_successful_sync(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """验证微信 Web 音效推送成功后按 webgl 平台通知微信 Upload。"""
    root = tmp_path / "template"
    audio_root = root / "client/art/fmod/default/Build/Web"
    audio_root.mkdir(parents=True)
    (audio_root / "UI_01.bank").write_bytes(b"bank")
    tool_entry = tmp_path / "package_audio.py"
    tool_entry.write_text("# tool", encoding="utf-8")
    settings = {
        "resource_repo": "https://github.com/example/res_wechat.git",
        "resource_dir": "BuildRes_wechat",
        "audio_source": "client/art/fmod/default/Build/Web",
        "upload_job": "spacetime_template_WeChat_Res_Upload",
    }
    commands: list[list[str]] = []
    notifications: list[tuple[BuildPlatform, dict[str, str], Path]] = []

    monkeypatch.setattr(RUN_AUDIO, "_find_template_root", lambda _start: root)
    monkeypatch.setattr(RUN_AUDIO, "TOOL_ENTRY", tool_entry)
    monkeypatch.setattr(RUN_AUDIO, "resolve_platform_name", lambda: "webgl")
    monkeypatch.setattr(RUN_AUDIO, "load_platform", lambda _name: settings)
    monkeypatch.setattr(RUN_AUDIO, "remote_url_for_host", lambda url: url)
    monkeypatch.setattr(RUN_AUDIO, "_run", lambda command, _cwd: commands.append(command))
    monkeypatch.setenv("BUILD_AUDIO", "true")

    def fake_notify(
        platform: BuildPlatform,
        platform_settings: dict[str, str],
        repo_dir: Path,
    ) -> CiJobHandle:
        """记录微信音效完成后调用的自动 Upload 参数。"""
        notifications.append((platform, dict(platform_settings), repo_dir))
        return CiJobHandle(platform_settings["upload_job"], "6")

    monkeypatch.setattr(RUN_AUDIO, "notify_upload", fake_notify)

    assert RUN_AUDIO.main() == 0
    assert len(commands) == 2
    assert notifications == [
        (BuildPlatform.WEBGL, settings, root.parent / "BuildRes_wechat")
    ]
    output = capsys.readouterr().out
    assert "[结果] 成功：音效打包，已触发 Upload" in output


def test_run_upload_script_prints_structured_audit_description(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """验证 Upload 入口从 Jenkins 参数构造发布请求并输出完整审计描述。"""
    root = tmp_path / "template"
    commit = "c" * 40
    settings = {
        "resource_repo": "C:/remotes/res_android.git",
        "cdn_repo": "C:/remotes/res_cdn.git",
        "publish_state_repo": "C:/remotes/res_publish_state.git",
        "upload_job": "spacetime_template_Android_Res_Upload",
        "hotupdate_branch": "main",
    }
    captured_requests: list[object] = []
    manifest = HotUpdateFileList(
        file_list_no=1,
        rows=(
            create_file_list_row(
                file_name="ui/login.assetbundle",
                file_version=1,
                file_size=1,
                file_md5=hashlib.md5(b"x").hexdigest(),
                file_url="version_1/ui/login.assetbundle",
                subpackage_flag=0,
            ),
        ),
    )

    def fake_publish(request: object, *, gateway: object) -> GitPublishResult:
        """记录脚本构造的请求并返回固定成功结果。"""
        assert gateway is not None
        captured_requests.append(request)
        metadata = ReleaseMetadata(
            platform=BuildPlatform.ANDROID,
            file_list_no=1,
            trigger_mode=ReleaseTriggerMode.AUTOMATIC,
            source_job="spacetime_template_Android_Res_UI",
            source_build_no=1119,
            buildres_commit=commit,
            upload_job="spacetime_template_Android_Res_Upload",
            upload_build_no=2770,
        )
        return GitPublishResult(
            metadata=metadata,
            changes=FileChangeSet(("ui/login.assetbundle",), (), (), ()),
            manifest=manifest,
            cdn_base_commit="1" * 40,
            state_base_commit="2" * 40,
            cdn_commit="3" * 40,
            state_commit="4" * 40,
            state_published=True,
        )

    def find_root(_start: Path) -> Path:
        """返回 Upload 模板根目录。"""
        return root

    def load_platform(_name: str) -> dict[str, str]:
        """返回测试 Android Upload 配置。"""
        return dict(settings)

    def keep_url(url: str) -> str:
        """原样返回本地测试仓库地址。"""
        return url

    def create_gateway() -> object:
        """返回被 fake 发布函数忽略的网关对象。"""
        return object()

    monkeypatch.setattr(RUN_UPLOAD, "_find_template_root", find_root)
    monkeypatch.setattr(RUN_UPLOAD, "load_platform", load_platform)
    monkeypatch.setattr(RUN_UPLOAD, "remote_url_for_host", keep_url)
    monkeypatch.setattr(RUN_UPLOAD, "GitCliRepository", create_gateway)
    monkeypatch.setattr(RUN_UPLOAD, "publish_git_release", fake_publish)
    monkeypatch.setenv("HOTUPDATE_WORK_ROOT", str(tmp_path / "upload-work"))
    monkeypatch.setenv("RES_PLATFORM", "android")
    monkeypatch.setenv("PLATFORM", "android")
    monkeypatch.setenv("RESOURCE_COMMIT", commit)
    monkeypatch.setenv("SOURCE_JOB", "spacetime_template_Android_Res_UI")
    monkeypatch.setenv("SOURCE_BUILD_NO", "1119")
    monkeypatch.setenv("JOB_NAME", "spacetime_template_Android_Res_Upload")
    monkeypatch.setenv("BUILD_NUMBER", "2770")

    assert RUN_UPLOAD.main() == 0

    output = capsys.readouterr().out
    assert len(captured_requests) == 1
    assert "[upload] file_list_no=1" in output
    assert f"[upload] buildres_commit={commit}" in output
    assert "[结果] 成功：Android version_1" in output
    assert "Source=spacetime_template_Android_Res_UI#1119" in output
    assert "Upload=spacetime_template_Android_Res_Upload#2770" in output
