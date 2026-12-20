"""使用临时本地 bare Git 仓库验证资源热更增量版本发布的仓库编排。"""

from __future__ import annotations

import json
import os
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pytest

from core.platforms import BuildPlatform
from core.errors import PublishError
from integrations.git_repository import GitCliRepository
from ports.git_repository import (
    GitBranchRef,
    GitCheckout,
    GitCommitRef,
    GitIdentity,
)
from resource_hotupdate.git_publish import (
    GitPublishIncompleteError,
    GitPublishRequest,
    _md5_zip_member,
    _read_entry_file,
    publish_git_release,
)
from resource_hotupdate.release_metadata import ReleaseTriggerMode

_GIT_ENV = {
    **os.environ,
    "GIT_TERMINAL_PROMPT": "0",
    "LC_ALL": "C",
    "LANG": "C",
}


@dataclass(slots=True)
class _RepositoryFixture:
    """记录 bare 远端与用于制造新提交的种子工作副本。"""

    bare: Path
    work: Path


def _git_bytes(cwd: Path, *arguments: str) -> bytes:
    """执行测试 Git 命令并返回原始字节，失败时给出可定位断言。"""
    completed = subprocess.run(
        ["git", "-C", str(cwd), *arguments],
        capture_output=True,
        check=False,
        env=_GIT_ENV,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace")
        raise AssertionError(f"git {' '.join(arguments)} 失败: {detail}")
    return completed.stdout


def _git_text(cwd: Path, *arguments: str) -> str:
    """执行测试 Git 命令并返回 UTF-8 文本。"""
    return _git_bytes(cwd, *arguments).decode("utf-8").strip()


def _write_files(root: Path, files: dict[str, bytes]) -> None:
    """把固定字节写入种子工作副本。"""
    for relative, data in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _create_repository(
    tmp_path: Path,
    name: str,
    files: dict[str, bytes],
) -> _RepositoryFixture:
    """创建带 main 初始提交的 bare 远端和对应工作副本。"""
    bare = tmp_path / "remotes" / f"{name}.git"
    work = tmp_path / "work" / name
    bare.parent.mkdir(parents=True, exist_ok=True)
    work.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(bare)],
        capture_output=True,
        check=True,
        env=_GIT_ENV,
    )
    subprocess.run(
        ["git", "init", "--initial-branch=main", str(work)],
        capture_output=True,
        check=True,
        env=_GIT_ENV,
    )
    _git_text(work, "config", "user.name", "热更测试")
    _git_text(work, "config", "user.email", "hotupdate@example.invalid")
    _write_files(work, files)
    _git_text(work, "add", "-A")
    _git_text(work, "commit", "-m", "初始化测试仓库")
    _git_text(work, "remote", "add", "origin", str(bare.resolve()))
    _git_text(work, "push", "-u", "origin", "main")
    return _RepositoryFixture(bare, work)


def _commit_repository_change(
    repository: _RepositoryFixture,
    files: dict[str, bytes],
    *,
    removed: tuple[str, ...] = (),
) -> str:
    """在 BuildRes 种子副本创建并推送一次新的固定资源提交。"""
    _write_files(repository.work, files)
    for relative in removed:
        (repository.work / relative).unlink()
    _git_text(repository.work, "add", "-A")
    _git_text(repository.work, "commit", "-m", "更新测试资源")
    _git_text(repository.work, "push", "origin", "main")
    return _git_text(repository.work, "rev-parse", "HEAD")


def _head(repository: _RepositoryFixture) -> str:
    """读取 bare 仓库 main 当前提交。"""
    bare_repository = Path(repository.bare)
    output = _git_text(bare_repository, "rev-parse", "refs/heads/main")
    return output


def _request(
    tmp_path: Path,
    buildres: _RepositoryFixture,
    buildres_commit: str,
    cdn: _RepositoryFixture,
    state: _RepositoryFixture,
    *,
    upload_build_no: int = 2770,
) -> GitPublishRequest:
    """构造自动上传来源齐全的 Git 发布请求。"""
    return GitPublishRequest(
        platform=BuildPlatform.ANDROID,
        buildres=GitCommitRef(str(buildres.bare.resolve()), buildres_commit),
        cdn=GitBranchRef(str(cdn.bare.resolve()), "main"),
        state=GitBranchRef(str(state.bare.resolve()), "main"),
        workspace_root=tmp_path / "workspaces",
        trigger_mode=ReleaseTriggerMode.AUTOMATIC,
        source_job="SE_Trunk_Default_Default_Android_Res_UI",
        source_build_no=1119,
        upload_job="SE_Trunk_Default_Default_Android_Res_Upload",
        upload_build_no=upload_build_no,
    )


def _gateway() -> GitCliRepository:
    """返回使用固定测试身份的真实 Git 命令行适配器。"""
    return GitCliRepository(
        identity=GitIdentity("热更发布", "hotupdate@example.invalid")
    )


class _AdvancingGateway:
    """在指定仓库推送前先向远端写入并发提交，用于验证冲突边界。"""

    def __init__(
        self,
        inner: GitCliRepository,
        attacked_reference: GitBranchRef,
        remote: _RepositoryFixture,
        race_worktree: Path,
    ) -> None:
        """保存真实适配器、目标分支和并发提交的临时工作副本。"""
        self._inner = inner
        self._attacked_reference = attacked_reference
        self._remote = remote
        self._race_worktree = race_worktree
        self._injected = False

    def checkout_branch(self, reference: GitBranchRef, destination: Path) -> GitCheckout:
        """委托真实适配器克隆分支。"""
        return self._inner.checkout_branch(reference, destination)

    def materialize_commit(self, reference: GitCommitRef, destination: Path) -> GitCheckout:
        """委托真实适配器物化固定提交。"""
        return self._inner.materialize_commit(reference, destination)

    def commit_paths(
        self,
        checkout: GitCheckout,
        relative_paths: tuple[str, ...],
        message: str,
    ) -> str | None:
        """委托真实适配器创建本地提交。"""
        return self._inner.commit_paths(checkout, relative_paths, message)

    def push(self, checkout: GitCheckout, reference: GitBranchRef) -> str:
        """在目标仓库首次推送前制造远端前进，再委托真实推送。"""
        if reference == self._attacked_reference and not self._injected:
            self._inject_competing_commit()
        return self._inner.push(checkout, reference)

    def remote_head(self, reference: GitBranchRef) -> str:
        """委托真实适配器回读远端分支。"""
        return self._inner.remote_head(reference)

    def _inject_competing_commit(self) -> None:
        """克隆目标远端并推送一个无关提交来触发非快进拒绝。"""
        self._injected = True
        _git_text(self._race_worktree.parent, "clone", str(self._remote.bare), str(self._race_worktree))
        _git_text(self._race_worktree, "config", "user.name", "并发测试")
        _git_text(self._race_worktree, "config", "user.email", "race@example.invalid")
        _write_files(self._race_worktree, {"race.txt": b"remote advanced"})
        _git_text(self._race_worktree, "add", "-A")
        _git_text(self._race_worktree, "commit", "-m", "模拟状态并发提交")
        _git_text(self._race_worktree, "push", "origin", "main")


def test_git_publish_first_release_pushes_complete_cdn_and_state(tmp_path: Path) -> None:
    """验证首次发布一次提交完整版本和入口，再提交并回读比较状态。"""
    buildres = _create_repository(
        tmp_path,
        "android",
        {
            "config/item.txt": b"new-config",
            "ui/login.assetbundle": b"bundle-content",
            "audio/new.bank": b"new",
        },
    )
    buildres_commit = _head(buildres)
    cdn = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    state = _create_repository(tmp_path, "state", {".gitkeep": b""})

    result = publish_git_release(
        _request(tmp_path, buildres, buildres_commit, cdn, state),
        gateway=_gateway(),
    )

    assert result.metadata.file_list_no == 1
    assert result.metadata.buildres_commit == buildres_commit
    assert result.changes.added == (
        "audio/new.bank",
        "config/item.txt",
        "ui/login.assetbundle",
    )
    assert result.state_published is True
    assert _head(cdn) == result.cdn_commit
    assert _head(state) == result.state_commit
    assert _git_bytes(
        cdn.bare,
        "show",
        "main:android/version_1/ui/login.assetbundle",
    ) == b"bundle-content"
    assert len(_git_bytes(cdn.bare, "show", "main:versions/android/entry.json")) > 0
    state_manifest = _git_bytes(
        state.bare,
        "show",
        "main:android/server_file_list.txt",
    )
    assert state_manifest == result.manifest.to_bytes()
    commit_message = _git_text(cdn.bare, "log", "-1", "--pretty=%B", "refs/heads/main")
    assert "[热更] 发布 Android 资源 version_1" in commit_message
    assert "来源任务：SE_Trunk_Default_Default_Android_Res_UI" in commit_message
    assert "来源构建：1119" in commit_message
    assert f"BuildRes 提交：{buildres_commit}" in commit_message
    assert "Upload 任务：SE_Trunk_Default_Default_Android_Res_Upload" in commit_message
    assert "Upload 构建：2770" in commit_message


def test_git_publish_uses_incremental_version_and_repairs_state(tmp_path: Path) -> None:
    """验证后续发布只写变化对象、复用历史行并修复错误比较状态。"""
    buildres = _create_repository(
        tmp_path,
        "android",
        {
            "config/item.txt": b"old-config",
            "ui/login.assetbundle": b"bundle-content",
        },
    )
    first_commit = _head(buildres)
    cdn = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    state = _create_repository(tmp_path, "state", {".gitkeep": b""})
    gateway = _gateway()
    publish_git_release(
        _request(tmp_path, buildres, first_commit, cdn, state),
        gateway=gateway,
    )

    _git_text(state.work, "pull", "--ff-only", "origin", "main")
    _write_files(state.work, {"android/server_file_list.txt": b"stale-state"})
    _git_text(state.work, "add", "-A")
    _git_text(state.work, "commit", "-m", "模拟状态仓库损坏")
    _git_text(state.work, "push", "origin", "main")
    second_commit = _commit_repository_change(
        buildres,
        {"config/item.txt": b"new-config", "audio/new.bank": b"new"},
    )

    result = publish_git_release(
        _request(tmp_path, buildres, second_commit, cdn, state),
        gateway=gateway,
    )

    assert result.metadata.file_list_no == 2
    assert result.changes.changed == ("config/item.txt",)
    assert result.changes.unchanged == ("ui/login.assetbundle",)
    assert result.changes.added == ("audio/new.bank",)
    assert _git_bytes(
        cdn.bare,
        "show",
        "main:android/version_2/config/item.txt.zip",
    )
    assert _git_bytes(
        cdn.bare,
        "show",
        "main:android/version_1/config/item.txt.zip",
    )
    assert _git_text(cdn.bare, "ls-tree", "--name-only", "main:android/version_2") == (
        "audio\nconfig\nfile_list.txt.zip\nrelease.json"
    )
    manifest_rows = {row.file_name: row for row in result.manifest.rows}
    assert manifest_rows["ui/login.assetbundle"].file_version == 1
    assert manifest_rows["ui/login.assetbundle"].file_url == (
        "version_1/ui/login.assetbundle"
    )
    assert manifest_rows["config/item.txt"].file_version == 2
    assert manifest_rows["audio/new.bank"].file_version == 2
    state_manifest = _git_bytes(
        state.bare,
        "show",
        "main:android/server_file_list.txt",
    )
    assert state_manifest == result.manifest.to_bytes()


def test_git_adapter_rejects_non_fast_forward_push_without_overwrite(tmp_path: Path) -> None:
    """验证两个工作副本并发提交时第二个推送失败且远端保留先到提交。"""
    remote = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    reference = GitBranchRef(str(remote.bare.resolve()), "main")
    gateway = _gateway()
    first = gateway.checkout_branch(reference, tmp_path / "first")
    second = gateway.checkout_branch(reference, tmp_path / "second")
    _write_files(first.root, {"first.txt": b"first"})
    _write_files(second.root, {"second.txt": b"second"})
    first_commit = gateway.commit_paths(first, ("first.txt",), "[热更] 第一个并发提交")
    second_commit = gateway.commit_paths(second, ("second.txt",), "[热更] 第二个并发提交")
    assert first_commit is not None
    assert second_commit is not None

    gateway.push(first, reference)
    with pytest.raises(PublishError, match="push"):
        gateway.push(second, reference)

    assert second_commit != first_commit
    assert gateway.remote_head(reference) == first_commit
    assert _head(remote) == first_commit


def test_git_adapter_commit_paths_returns_none_without_content_difference(
    tmp_path: Path,
) -> None:
    """验证提交路径没有差异时返回 None 且不产生空提交。"""
    remote = _create_repository(tmp_path, "noop", {"file.txt": b"same"})
    reference = GitBranchRef(str(remote.bare.resolve()), "main")
    gateway = _gateway()
    before = _head(remote)
    checkout = gateway.checkout_branch(reference, tmp_path / "noop-checkout")

    commit = gateway.commit_paths(checkout, ("file.txt",), "[热更] 无变化提交")

    assert commit is None
    assert _head(remote) == before


def test_git_adapter_checkout_preserves_protocol_lf_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证用户全局开启 autocrlf 时清单文本仍按原始 LF 字节检出。"""
    remote = _create_repository(
        tmp_path,
        "protocol",
        {"server_file_list.txt": b"row-a\nrow-b\n"},
    )
    global_config = tmp_path / "gitconfig"
    global_config.write_text("[core]\n\tautocrlf = true\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(global_config))
    reference = GitBranchRef(str(remote.bare.resolve()), "main")

    checkout = _gateway().checkout_branch(reference, tmp_path / "protocol-checkout")

    assert (checkout.root / "server_file_list.txt").read_bytes() == b"row-a\nrow-b\n"


def test_git_publish_rejects_missing_buildres_commit_before_remote_changes(
    tmp_path: Path,
) -> None:
    """验证 RESOURCE_COMMIT 无法物化时不会修改 CDN 或发布状态远端。"""
    buildres = _create_repository(
        tmp_path,
        "android",
        {"ui/login.assetbundle": b"bundle-content"},
    )
    cdn = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    state = _create_repository(tmp_path, "state", {".gitkeep": b""})
    cdn_before = _head(cdn)
    state_before = _head(state)

    with pytest.raises(PublishError):
        publish_git_release(
            _request(tmp_path, buildres, "f" * 40, cdn, state),
            gateway=_gateway(),
        )

    assert _head(cdn) == cdn_before
    assert _head(state) == state_before


def test_git_publish_reports_partial_when_state_push_is_rejected(tmp_path: Path) -> None:
    """验证状态仓库并发前进时 CDN 保持新版本并返回可审计的部分结果。"""
    buildres = _create_repository(
        tmp_path,
        "android",
        {"ui/login.assetbundle": b"bundle-content"},
    )
    buildres_commit = _head(buildres)
    cdn = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    state = _create_repository(tmp_path, "state", {".gitkeep": b""})
    state_reference = GitBranchRef(str(state.bare.resolve()), "main")
    gateway = _AdvancingGateway(
        _gateway(),
        state_reference,
        state,
        tmp_path / "race-state",
    )

    with pytest.raises(GitPublishIncompleteError) as captured:
        publish_git_release(
            _request(tmp_path, buildres, buildres_commit, cdn, state),
            gateway=gateway,
        )

    partial = captured.value.result
    assert partial.state_published is False
    assert partial.state_commit is None
    assert partial.state_candidate_commit is not None
    assert partial.state_candidate_commit != _head(state)
    assert _head(cdn) == partial.cdn_commit
    assert "状态并发提交" in _git_text(
        state.bare,
        "log",
        "-1",
        "--pretty=%s",
        "refs/heads/main",
    )
    entry = json.loads(
        _git_bytes(cdn.bare, "show", "main:versions/android/entry.json")
    )
    assert entry["file_list_no"] == 1


def test_git_publish_unchanged_upload_creates_manifest_only_version(
    tmp_path: Path,
) -> None:
    """验证内容完全相同的手动 Upload 仍分配新版本并复用未变化对象。"""
    buildres = _create_repository(
        tmp_path,
        "ios",
        {"ui/login.assetbundle": b"bundle-content"},
    )
    buildres_commit = _head(buildres)
    cdn = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    state = _create_repository(tmp_path, "state", {".gitkeep": b""})
    gateway = _gateway()
    request = GitPublishRequest(
        platform=BuildPlatform.IOS,
        buildres=GitCommitRef(str(buildres.bare.resolve()), buildres_commit),
        cdn=GitBranchRef(str(cdn.bare.resolve()), "main"),
        state=GitBranchRef(str(state.bare.resolve()), "main"),
        workspace_root=tmp_path / "workspaces",
        trigger_mode=ReleaseTriggerMode.MANUAL,
        source_job=None,
        source_build_no=None,
        upload_job="manual-upload",
        upload_build_no=9,
    )

    first = publish_git_release(request, gateway=gateway)
    second_request = GitPublishRequest(
        platform=BuildPlatform.IOS,
        buildres=request.buildres,
        cdn=request.cdn,
        state=request.state,
        workspace_root=request.workspace_root,
        trigger_mode=ReleaseTriggerMode.MANUAL,
        source_job=None,
        source_build_no=None,
        upload_job="manual-upload",
        upload_build_no=10,
    )
    second = publish_git_release(second_request, gateway=gateway)

    assert first.metadata.file_list_no == 1
    assert second.metadata.file_list_no == 2
    assert second.changes.added == ()
    assert second.changes.changed == ()
    assert second.changes.removed == ()
    assert second.changes.unchanged == ("ui/login.assetbundle",)
    assert _git_text(cdn.bare, "ls-tree", "--name-only", "main:ios/version_2") == (
        "file_list.txt.zip\nrelease.json"
    )
    assert _git_bytes(
        cdn.bare,
        "show",
        "main:ios/version_1/ui/login.assetbundle",
    ) == b"bundle-content"
    replayed = publish_git_release(request, gateway=gateway)

    assert replayed.metadata.file_list_no == 1
    assert replayed.reused_existing is True
    assert replayed.cdn_commit == second.cdn_commit
    assert replayed.state_commit == second.state_commit
    assert _git_text(cdn.bare, "ls-tree", "--name-only", "main:ios") == (
        "version_1\nversion_2"
    )
    active_entry = json.loads(
        _git_bytes(cdn.bare, "show", "main:versions/ios/entry.json")
    )
    assert active_entry["file_list_no"] == 2
    assert second.manifest.rows[0].file_version == 1
    assert second.manifest.rows[0].file_url == "version_1/ui/login.assetbundle"


def test_git_publish_retry_same_upload_repairs_state_without_new_version(
    tmp_path: Path,
) -> None:
    """验证同一 Upload 重试只修复状态，不重复分配版本或推送 CDN 提交。"""
    buildres = _create_repository(
        tmp_path,
        "android",
        {"ui/login.assetbundle": b"bundle-content"},
    )
    buildres_commit = _head(buildres)
    cdn = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    state = _create_repository(tmp_path, "state", {".gitkeep": b""})
    gateway = _gateway()
    request = _request(tmp_path, buildres, buildres_commit, cdn, state)
    first = publish_git_release(request, gateway=gateway)

    _git_text(state.work, "pull", "--ff-only", "origin", "main")
    _write_files(state.work, {"android/server_file_list.txt": b"broken-state"})
    _git_text(state.work, "add", "-A")
    _git_text(state.work, "commit", "-m", "模拟重试前状态损坏")
    _git_text(state.work, "push", "origin", "main")

    repaired = publish_git_release(request, gateway=gateway)
    stable_retry = publish_git_release(request, gateway=gateway)

    assert repaired.metadata.file_list_no == 1
    assert repaired.cdn_commit == first.cdn_commit
    assert repaired.state_commit != first.state_commit
    assert repaired.changes == first.changes
    assert repaired.state_published is True
    assert repaired.reused_existing is True
    assert stable_retry.cdn_commit == first.cdn_commit
    assert stable_retry.state_commit == repaired.state_commit
    assert stable_retry.state_published is True
    assert stable_retry.reused_existing is True
    assert _git_text(cdn.bare, "ls-tree", "--name-only", "main:android") == "version_1"
    assert _head(state) == repaired.state_commit
    assert _git_bytes(state.bare, "show", "main:android/server_file_list.txt") == (
        first.manifest.to_bytes()
    )


def test_git_publish_rejects_corrupt_active_cdn_object_before_new_version(
    tmp_path: Path,
) -> None:
    """验证活动 CDN 对象被篡改时失败关闭，不基于损坏基线创建新版本。"""
    buildres = _create_repository(
        tmp_path,
        "android",
        {"ui/login.assetbundle": b"bundle-content"},
    )
    buildres_commit = _head(buildres)
    cdn = _create_repository(tmp_path, "cdn", {".gitkeep": b""})
    state = _create_repository(tmp_path, "state", {".gitkeep": b""})
    gateway = _gateway()
    first = publish_git_release(
        _request(tmp_path, buildres, buildres_commit, cdn, state),
        gateway=gateway,
    )

    _git_text(cdn.work, "pull", "--ff-only", "origin", "main")
    _write_files(cdn.work, {"android/version_1/ui/login.assetbundle": b"tampered-value"})
    _git_text(cdn.work, "add", "-A")
    _git_text(cdn.work, "commit", "-m", "模拟 CDN 对象损坏")
    _git_text(cdn.work, "push", "origin", "main")
    corrupt_head = _head(cdn)
    state_head = _head(state)

    with pytest.raises(PublishError, match="MD5 不一致"):
        publish_git_release(
            _request(
                tmp_path,
                buildres,
                buildres_commit,
                cdn,
                state,
                upload_build_no=2771,
            ),
            gateway=gateway,
        )

    assert first.cdn_commit != corrupt_head
    assert _head(cdn) == corrupt_head
    assert _head(state) == state_head
    assert _git_text(cdn.bare, "ls-tree", "--name-only", "main:android") == "version_1"


def test_git_adapter_rejects_transforming_attributes_before_use(tmp_path: Path) -> None:
    """验证仓库显式 crlf 或 filter 属性不会被静默接受为精确发布输入。"""
    remote = _create_repository(
        tmp_path,
        "attributes",
        {
            ".gitattributes": b"*.txt eol=crlf\n",
            "protocol.txt": b"row-a\nrow-b\n",
        },
    )
    reference = GitBranchRef(str(remote.bare.resolve()), "main")

    with pytest.raises(PublishError, match="属性"):
        _gateway().checkout_branch(reference, tmp_path / "attributes-checkout")


def test_git_adapter_ignores_inherited_repository_override_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 GIT_DIR 等环境污染变量不会把命令重定向到其他仓库。"""
    remote = _create_repository(tmp_path, "clean-env", {"file.bin": b"data"})
    reference = GitBranchRef(str(remote.bare.resolve()), "main")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "wrong.git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "wrong-worktree"))

    checkout = _gateway().checkout_branch(reference, tmp_path / "clean-env-checkout")

    assert (checkout.root / "file.bin").read_bytes() == b"data"


def test_git_adapter_requires_finite_positive_timeout() -> None:
    """验证命令超时必须在构造适配器时显式约束为有限正数。"""
    with pytest.raises(ValueError):
        GitCliRepository(timeout_seconds=0)
    with pytest.raises(ValueError):
        GitCliRepository(timeout_seconds=float("inf"))
    with pytest.raises(TypeError):
        GitCliRepository(timeout_seconds=True)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        (
            b'{"encoding":"utf-8","file_list_base_url":"/hotupdate/android",'
            b'"file_list_no":1,"schema_version":true}',
            "schema_version",
        ),
        (
            b'{"encoding":"utf-8","file_list_base_url":"/hotupdate/android",'
            b'"file_list_no":1,"file_list_no":2,"schema_version":1}',
            "JSON",
        ),
    ],
)
def test_entry_reader_rejects_bool_schema_and_duplicate_keys(
    tmp_path: Path,
    payload: bytes,
    match: str,
) -> None:
    """验证活动入口解析不接受布尔假整数或重复 JSON 字段。"""
    entry = tmp_path / "entry.json"
    entry.write_bytes(payload)

    with pytest.raises(PublishError, match=match):
        _read_entry_file(entry, BuildPlatform.ANDROID)


def test_corrupt_deflate_stream_maps_to_publish_error(tmp_path: Path) -> None:
    """验证损坏 deflate 数据不会泄漏底层 zlib 异常。"""
    archive_path = tmp_path / "config.zip"
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("config/item.txt", b"config-content" * 20)
    payload = bytearray(archive_path.read_bytes())
    name_length = int.from_bytes(payload[26:28], "little")
    extra_length = int.from_bytes(payload[28:30], "little")
    compressed_length = int.from_bytes(payload[18:22], "little")
    data_offset = 30 + name_length + extra_length
    payload[data_offset : data_offset + compressed_length] = b"\xff" * compressed_length
    archive_path.write_bytes(payload)

    with pytest.raises(PublishError, match="zip"):
        _md5_zip_member(archive_path, "config/item.txt")

