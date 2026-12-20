"""资源热更发布使用的 Git 命令行适配器。

适配器通过隔离克隆、显式提交、非强制推送和远端回读实现端口。认证沿用 Git 凭据
助手或环境配置；命令不拼接令牌，提交者身份可显式注入。导入模块不会执行命令。
"""

from __future__ import annotations

import os
import math
import re
import shutil
import subprocess
import time
from pathlib import Path

from core.errors import PublishError
from ports.git_repository import (
    GitBranchRef,
    GitCheckout,
    GitCommitRef,
    GitIdentity,
    GitRepositoryGateway,
)

_GIT_COMMIT_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_MAX_ERROR_CHARACTERS = 1200
_NETWORK_MAX_ATTEMPTS = 3
_NETWORK_RETRY_DELAY_SECONDS = 1.0
_NEUTRAL_GIT_CONFIG = (
    "-c",
    "core.autocrlf=false",
    "-c",
    "core.eol=lf",
    "-c",
    "core.safecrlf=false",
)
_REPOSITORY_OVERRIDE_ENVIRONMENT = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CEILING_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
        "GIT_DIR",
        "GIT_DISCOVERY_ACROSS_FILESYSTEM",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_QUARANTINE_PATH",
        "GIT_WORK_TREE",
    }
)
_REPOSITORY_CONFIG_ENVIRONMENT_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
_TRANSFORMING_ATTRIBUTE_NAMES = (
    "crlf",
    "eol",
    "filter",
    "ident",
    "working-tree-encoding",
)


def _validate_destination(destination: Path) -> None:
    """校验克隆目标为不存在的绝对目录。

    参数：
        destination: 调用方规划的隔离工作副本目录。

    返回：
        无。

    异常：
        非绝对路径或目标已存在时抛出 ``ValueError`` / ``FileExistsError``。

    约束与副作用：
        只检查路径元数据，不创建或删除目录。
    """
    if not isinstance(destination, Path) or not destination.is_absolute():
        raise ValueError("destination 必须是绝对 Path")
    if destination.exists():
        raise FileExistsError(f"Git 工作副本目录已存在: {destination}")


def _validate_repo_relative_path(path: str) -> str:
    """校验提交路径为安全仓库相对 POSIX 路径。

    参数：
        path: 计划暂存和提交的相对路径。

    返回：
        原合法路径。

    异常：
        空值、绝对路径、反斜杠、盘符、控制字符或点段时抛出 ``ValueError``。

    约束与副作用：
        纯内存校验。
    """
    if not isinstance(path, str) or not path:
        raise ValueError("Git 提交路径必须是非空字符串")
    if path.startswith("/") or "\\" in path or (len(path) >= 2 and path[1] == ":"):
        raise ValueError(f"Git 提交路径必须是仓库相对 POSIX 路径: {path!r}")
    if any(character in path for character in "\t\r\n"):
        raise ValueError("Git 提交路径不得包含控制分隔符")
    if any(segment in {"", ".", ".."} for segment in path.split("/")):
        raise ValueError(f"Git 提交路径包含非法路径段: {path!r}")
    return path


def _decode_detail(data: bytes) -> str:
    """把命令错误输出压缩为有界的单行诊断。

    参数：
        data: Git 的 stderr 或 stdout 原始字节。

    返回：
        保留末尾细节且移除控制换行的 UTF-8 文本。

    异常：
        无；非法 UTF-8 字节替换为占位字符。

    约束与副作用：
        纯内存转换，避免把超长日志写入异常。
    """
    decoded = data.decode("utf-8", errors="replace")
    compact = " ".join(decoded.split())
    return compact[-_MAX_ERROR_CHARACTERS:]


class GitCliRepository(GitRepositoryGateway):
    """通过本机 ``git`` 命令实现隔离仓库操作。"""

    def __init__(
        self,
        *,
        identity: GitIdentity | None = None,
        executable: str = "git",
        timeout_seconds: float = 300.0,
    ) -> None:
        """保存显式提交身份和 Git 可执行文件名。

        参数：
            identity: 可选提交作者与提交者身份；缺省时使用 Git 配置。
            executable: Git 可执行文件名或绝对路径。
            timeout_seconds: 单次本地或远端 Git 命令的有限正超时秒数。

        返回：
            无。

        异常：
            参数类型或文本非法时抛出 ``TypeError`` / ``ValueError``。

        约束与副作用：
            只保存配置，不探测 Git，也不执行命令。
        """
        if identity is not None and not isinstance(identity, GitIdentity):
            raise TypeError("identity 必须是 GitIdentity 或 None")
        if not isinstance(executable, str) or not executable:
            raise ValueError("executable 必须是非空字符串")
        if any(ord(character) < 32 for character in executable):
            raise ValueError("executable 不得包含控制字符")
        if (
            not isinstance(timeout_seconds, (int, float))
            or isinstance(timeout_seconds, bool)
        ):
            raise TypeError("timeout_seconds 必须是有限正数")
        normalized_timeout = float(timeout_seconds)
        if not math.isfinite(normalized_timeout) or normalized_timeout <= 0:
            raise ValueError("timeout_seconds 必须是有限正数")
        self._identity = identity
        self._executable = executable
        self._timeout_seconds = normalized_timeout

    def checkout_branch(self, reference: GitBranchRef, destination: Path) -> GitCheckout:
        """单分支克隆远端并记录固定起点提交。

        参数：
            reference: 远端仓库地址与分支。
            destination: 不存在的绝对目录。

        返回：
            分支工作副本记录。

        异常：
            参数非法或 Git 克隆失败时抛出 ``ValueError`` / ``PublishError``。

        约束与副作用：
            创建隔离目录并访问远端；禁止交互式终端提示。
        """
        if not isinstance(reference, GitBranchRef):
            raise TypeError("reference 必须是 GitBranchRef")
        _validate_destination(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        clone_result = self._run_network_raw(
            (
                "clone",
                "--quiet",
                "--no-checkout",
                "--single-branch",
                "--branch",
                reference.branch,
                "--",
                reference.repo_url,
                str(destination),
            ),
            cleanup_path=destination,
        )
        self._require_success("clone", clone_result)
        self._configure_neutral_checkout(destination)
        checkout_result = self._run_raw(
            ("-C", str(destination), "checkout", "--quiet", reference.branch)
        )
        self._require_success("checkout", checkout_result)
        self._reject_transforming_attributes(destination)
        commit = self._current_head(destination)
        checkout = GitCheckout(reference, destination, commit, reference.branch)
        return checkout

    def materialize_commit(self, reference: GitCommitRef, destination: Path) -> GitCheckout:
        """克隆仓库并检出精确提交，不把分支最新提交当输入。

        参数：
            reference: 远端仓库地址与完整提交 SHA。
            destination: 不存在的绝对目录。

        返回：
            指向固定提交的分离工作副本记录。

        异常：
            参数非法、提交不可用或检出后身份不一致时抛出异常。

        约束与副作用：
            创建隔离目录并访问远端；只读物化指定提交。
        """
        if not isinstance(reference, GitCommitRef):
            raise TypeError("reference 必须是 GitCommitRef")
        _validate_destination(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        clone_result = self._run_network_raw(
            (
                "clone",
                "--quiet",
                "--no-checkout",
                "--",
                reference.repo_url,
                str(destination),
            ),
            cleanup_path=destination,
        )
        self._require_success("clone", clone_result)
        self._configure_neutral_checkout(destination)
        checkout_result = self._run_raw(
            ("-C", str(destination), "checkout", "--quiet", "--detach", reference.commit)
        )
        self._require_success("checkout", checkout_result)
        self._reject_transforming_attributes(destination)
        commit = self._current_head(destination)
        if commit != reference.commit:
            raise PublishError("Git 检出提交与 RESOURCE_COMMIT 不一致")
        checkout = GitCheckout(reference, destination, commit, None)
        return checkout

    def commit_paths(
        self,
        checkout: GitCheckout,
        relative_paths: tuple[str, ...],
        message: str,
    ) -> str | None:
        """按需暂存并提交允许的路径，验证提交后工作副本完全干净。

        参数：
            checkout: 分支工作副本。
            relative_paths: 仓库相对路径元组。
            message: 中文提交标题和正文。

        返回：
            新提交的完整 SHA；没有内容差异时返回 ``None``。

        异常：
            工作副本状态不一致或 Git 命令失败时抛出 ``PublishError``；内容无差异返回
            ``None``。

        约束与副作用：
            只修改传入路径并创建本地提交，不推送远端。
        """
        self._validate_writable_checkout(checkout)
        if not isinstance(relative_paths, tuple) or not relative_paths:
            raise ValueError("relative_paths 必须是非空 tuple")
        validated_paths = tuple(_validate_repo_relative_path(path) for path in relative_paths)
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message 必须是非空字符串")
        base_commit = self._current_head(checkout.root)
        if base_commit != checkout.commit:
            raise PublishError("Git 提交前工作副本起点已变化")

        add_result = self._run_raw(
            ("-C", str(checkout.root), "add", "-A", "--", *validated_paths)
        )
        self._require_success("add", add_result)
        diff_result = self._run_raw(
            (
                "-C",
                str(checkout.root),
                "diff",
                "--cached",
                "--quiet",
                "--",
                *validated_paths,
            )
        )
        if diff_result.returncode == 0:
            status_result = self._run_raw(
                (
                    "-C",
                    str(checkout.root),
                    "status",
                    "--porcelain=v1",
                    "--untracked-files=all",
                )
            )
            self._require_success("status", status_result)
            if status_result.stdout.strip():
                raise PublishError("Git 提交路径无差异但工作副本仍有未提交改动")
            return None
        if diff_result.returncode != 1:
            raise PublishError(f"Git diff 失败: {_decode_detail(diff_result.stderr)}")

        commit_arguments: list[str] = ["-C", str(checkout.root)]
        identity = self._identity
        if identity is not None:
            commit_arguments.extend(
                (
                    "-c",
                    f"user.name={identity.name}",
                    "-c",
                    f"user.email={identity.email}",
                )
            )
        commit_arguments.extend(("commit", "--quiet", "-m", message, "--", *validated_paths))
        commit_result = self._run_raw(tuple(commit_arguments))
        self._require_success("commit", commit_result)
        commit = self._current_head(checkout.root)
        if _GIT_COMMIT_PATTERN.fullmatch(commit) is None:
            raise PublishError("Git commit 返回了非法提交 SHA")
        status_result = self._run_raw(
            (
                "-C",
                str(checkout.root),
                "status",
                "--porcelain=v1",
                "--untracked-files=all",
            )
        )
        self._require_success("status", status_result)
        if status_result.stdout.strip():
            raise PublishError("Git 工作副本在提交后仍有未提交改动")
        return commit

    def push(self, checkout: GitCheckout, reference: GitBranchRef) -> str:
        """以普通快进方式推送工作副本当前提交。

        参数：
            checkout: 已提交的分支工作副本。
            reference: 必须与工作副本一致的远端分支引用。

        返回：
            本地 HEAD 完整提交 SHA。

        异常：
            引用不一致、工作副本不干净或远端拒绝推送时抛出异常。

        约束与副作用：
            不使用强制推送；远端分叉时保持远端历史不变。
        """
        self._validate_writable_checkout(checkout)
        if not isinstance(reference, GitBranchRef) or reference != checkout.reference:
            raise ValueError("push reference 必须与 checkout.reference 一致")
        commit = self._current_head(checkout.root)
        push_result = self._run_network_raw(
            (
                "-C",
                str(checkout.root),
                "push",
                "--porcelain",
                "origin",
                f"HEAD:refs/heads/{reference.branch}",
            )
        )
        self._require_success("push", push_result)
        return commit

    def remote_head(self, reference: GitBranchRef) -> str:
        """通过 ls-remote 回读远端分支唯一完整提交。

        参数：
            reference: 远端地址和分支。

        返回：
            远端 ref 对应完整提交 SHA。

        异常：
            分支不存在、返回多个 ref 或结果含非法 SHA 时抛出 ``PublishError``。

        约束与副作用：
            只读访问远端，不更新任何本地 ref。
        """
        if not isinstance(reference, GitBranchRef):
            raise TypeError("reference 必须是 GitBranchRef")
        expected_ref = f"refs/heads/{reference.branch}"
        result = self._run_network_raw(
            (
                "ls-remote",
                "--heads",
                "--",
                reference.repo_url,
                expected_ref,
            )
        )
        self._require_success("ls-remote", result)
        lines = [line for line in result.stdout.decode("utf-8", errors="replace").splitlines() if line]
        if len(lines) != 1:
            raise PublishError(f"Git 远端分支不存在或不唯一: {reference.branch}")
        fields = lines[0].split("\t", maxsplit=1)
        if len(fields) != 2 or fields[1] != expected_ref:
            raise PublishError("Git ls-remote 返回了非预期引用")
        commit = fields[0]
        if _GIT_COMMIT_PATTERN.fullmatch(commit) is None:
            raise PublishError("Git ls-remote 返回了非法提交 SHA")
        return commit

    def _run_network_raw(
        self,
        arguments: tuple[str, ...],
        *,
        cleanup_path: Path | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """执行有限重试的远端 Git 操作，瞬时网络失败时等待后再次尝试。"""
        completed: subprocess.CompletedProcess[bytes] | None = None
        for attempt in range(1, _NETWORK_MAX_ATTEMPTS + 1):
            completed = self._run_raw(arguments)
            if completed.returncode == 0:
                return completed
            if attempt >= _NETWORK_MAX_ATTEMPTS:
                break
            if cleanup_path is not None and cleanup_path.exists():
                shutil.rmtree(cleanup_path, ignore_errors=True)
            delay_seconds = _NETWORK_RETRY_DELAY_SECONDS * attempt
            time.sleep(delay_seconds)

        assert completed is not None
        return completed

    def _validate_writable_checkout(self, checkout: GitCheckout) -> None:
        """确认传入对象是可提交和推送的分支检出。

        参数：
            checkout: 待检查的工作副本记录。

        返回：
            无。

        异常：
            非 ``GitCheckout``、固定提交或目录缺失时抛出异常。

        约束与副作用：
            只检查内存类型和固定路径。
        """
        if not isinstance(checkout, GitCheckout):
            raise TypeError("checkout 必须是 GitCheckout")
        if not isinstance(checkout.reference, GitBranchRef) or checkout.branch is None:
            raise ValueError("只有分支检出才能提交或推送")
        if not checkout.root.is_dir():
            raise PublishError("Git 工作副本目录不存在")

    def _current_head(self, repo_root: Path) -> str:
        """读取工作副本 HEAD 并校验完整提交 SHA。

        参数：
            repo_root: 工作副本根目录。

        返回：
            完整小写提交 SHA。

        异常：
            Git 失败或返回值非法时抛出 ``PublishError``。

        约束与副作用：
            只读本地仓库。
        """
        result = self._run_raw(("-C", str(repo_root), "rev-parse", "--verify", "HEAD"))
        self._require_success("rev-parse", result)
        commit = result.stdout.decode("ascii", errors="strict").strip()
        if _GIT_COMMIT_PATTERN.fullmatch(commit) is None:
            raise PublishError("Git rev-parse 返回了非法提交 SHA")
        return commit

    def _run_raw(
        self,
        arguments: tuple[str, ...],
        *,
        input_bytes: bytes | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        """执行非交互 Git 命令并返回完整结果。

        参数：
            arguments: 紧随 Git 可执行文件之后的参数序列。
            input_bytes: 可选标准输入原始字节；``None`` 时保持空输入。

        返回：
            捕获 stdout 和 stderr 的完成结果。

        异常：
            Git 可执行文件无法启动时由标准库抛出 ``OSError``。

        约束与副作用：
            继承认证与代理环境，但移除会重定向仓库的 Git 覆盖变量并关闭终端提示；
            调用方负责检查退出码。
        """
        environment = os.environ.copy()
        for key in tuple(environment):
            is_repository_override = key in _REPOSITORY_OVERRIDE_ENVIRONMENT
            is_dynamic_config = key.startswith(_REPOSITORY_CONFIG_ENVIRONMENT_PREFIXES)
            if is_repository_override or is_dynamic_config:
                del environment[key]
        environment["GIT_TERMINAL_PROMPT"] = "0"
        environment["LC_ALL"] = "C"
        environment["LANG"] = "C"
        command = [self._executable, *_NEUTRAL_GIT_CONFIG, *arguments]
        try:
            completed = subprocess.run(
                command,
                input=input_bytes,
                stdin=subprocess.DEVNULL if input_bytes is None else None,
                capture_output=True,
                check=False,
                env=environment,
                timeout=self._timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise PublishError(
                f"Git 命令执行超时: {self._timeout_seconds:g} 秒"
            ) from exc
        except OSError as exc:
            raise PublishError("Git 命令无法启动") from exc
        return completed

    def _reject_transforming_attributes(self, destination: Path) -> None:
        """拒绝会改写工作副本字节的仓库属性或 filter。

        参数：
            destination: 已检出但仍位于隔离临时目录的仓库根。

        返回：
            无。

        异常：
            文件列表或属性查询失败，或发现 crlf、filter、ident 等转换属性时
            抛出 ``PublishError``。

        约束与副作用：
            只读 Git 索引与属性结果；发现风险后在克隆进入业务编排前失败关闭。
        """
        tracked_result = self._run_raw(("-C", str(destination), "ls-files", "-z"))
        self._require_success("ls-files", tracked_result)
        if not tracked_result.stdout:
            return
        attribute_result = self._run_raw(
            (
                "-C",
                str(destination),
                "check-attr",
                "-z",
                "--stdin",
                *_TRANSFORMING_ATTRIBUTE_NAMES,
            ),
            input_bytes=tracked_result.stdout,
        )
        self._require_success("check-attr", attribute_result)
        fields = attribute_result.stdout.split(b"\0")
        if fields and fields[-1] == b"":
            fields.pop()
        if len(fields) % 3 != 0:
            raise PublishError("Git check-attr 返回结构非法")
        for offset in range(0, len(fields), 3):
            path_text = fields[offset].decode("utf-8", errors="replace")
            attribute = fields[offset + 1].decode("ascii", errors="replace")
            value = fields[offset + 2].decode("utf-8", errors="replace")
            safe_values: set[str] = {"lf"} if attribute == "eol" else set()
            safe_values.update({"unset", "unspecified"})
            if value not in safe_values:
                raise PublishError(
                    f"Git 仓库包含会改写精确字节的属性: {path_text} {attribute}={value}"
                )

    def _configure_neutral_checkout(self, destination: Path) -> None:
        """固定新克隆行尾规则，防止 Windows 全局 autocrlf 改写协议字节。

        参数：
            destination: 刚创建但尚未检出工作树的克隆目录。

        返回：
            无。

        异常：
            Git 配置写入失败时抛出 ``PublishError``。

        约束与副作用：
            只修改当前隔离克隆的本地配置，不改变用户全局 Git 配置。
        """
        settings = (
            ("core.autocrlf", "false"),
            ("core.eol", "lf"),
            ("core.safecrlf", "false"),
        )
        for key, value in settings:
            result = self._run_raw(("-C", str(destination), "config", key, value))
            self._require_success("config", result)

    def _require_success(
        self,
        operation: str,
        result: subprocess.CompletedProcess[bytes],
    ) -> None:
        """把非零 Git 结果转换为稳定的发布异常。

        参数：
            operation: 不含仓库地址的命令语义名称。
            result: 已执行命令的结果。

        返回：
            无。

        异常：
            退出码非零时抛出 ``PublishError``，仅保留有界错误细节。

        约束与副作用：
            不打印完整环境、凭据或命令参数。
        """
        if result.returncode == 0:
            return
        raw_detail = result.stderr if result.stderr.strip() else result.stdout
        detail = _decode_detail(raw_detail)
        raise PublishError(f"Git {operation} 失败: {detail}")
