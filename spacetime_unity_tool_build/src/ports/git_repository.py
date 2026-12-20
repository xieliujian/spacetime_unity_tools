"""资源热更发布使用的 Git 仓库端口契约。

端口只描述固定提交物化、分支检出、提交、推送和远端回读，不保存凭据，也不执行
Git 命令。具体工作副本和网络副作用由外部集成适配器实现。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypeAlias
from urllib.parse import urlsplit

_GIT_COMMIT_PATTERN = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_FORBIDDEN_BRANCH_CHARACTERS = frozenset(" ~^:?*[\\")


def _validate_text(value: object, *, field_name: str) -> str:
    """校验非空且不含控制字符的文本。

    参数：
        value: 待校验对象。
        field_name: 错误消息字段名。

    返回：
        通过校验的原字符串。

    异常：
        非字符串时抛出 ``TypeError``；为空或含控制字符时抛出 ``ValueError``。

    约束与副作用：
        纯内存校验，不访问文件系统或网络。
    """
    if not isinstance(value, str):
        raise TypeError(f"{field_name} 必须是 str")
    if not value or any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"{field_name} 必须非空且不能包含控制字符")
    return value


def _validate_repository_url(value: object) -> str:
    """校验仓库地址不携带嵌入凭据。

    参数：
        value: 仓库地址或本地路径。

    返回：
        原仓库地址。

    异常：
        非字符串或为空时抛出 ``TypeError`` / ``ValueError``；HTTP(S) URL 含
        userinfo 或任意 URL 含密码时抛出 ``ValueError``。

    约束与副作用：
        纯内存校验；允许本地路径和 ``git@host:repo`` 形式，要求令牌通过 Git
        凭据助手或环境提供。
    """
    repository_url = _validate_text(value, field_name="repo_url")
    if repository_url.startswith("-"):
        raise ValueError("repo_url 不得以选项前缀开头")
    parsed = urlsplit(repository_url)
    has_password = parsed.password is not None
    has_http_userinfo = parsed.scheme.casefold() in {"http", "https"} and parsed.username is not None
    if has_password or has_http_userinfo:
        raise ValueError("repo_url 不得嵌入用户名、令牌或密码")
    return repository_url


def _validate_branch(value: object, *, field_name: str = "branch") -> str:
    """校验可作为单一 Git 分支名的安全文本。

    参数：
        value: 待校验分支名。
        field_name: 错误消息字段名。

    返回：
        合法分支名。

    异常：
        非字符串、空值、选项前缀、路径段或 Git 保留字符非法时抛出异常。

    约束与副作用：
        纯内存校验，执行 Git 前仍由适配器拒绝工具报告的其他非法 ref。
    """
    branch = _validate_text(value, field_name=field_name)
    invalid_character = any(
        ord(character) < 32 or character in _FORBIDDEN_BRANCH_CHARACTERS for character in branch
    )
    invalid_shape = (
        branch.startswith(("-", "/", "."))
        or branch.endswith(("/", ".", ".lock"))
        or ".." in branch
        or "//" in branch
        or "@{" in branch
    )
    if invalid_character or invalid_shape:
        raise ValueError(f"{field_name} 不是合法 Git 分支名: {branch!r}")
    return branch


@dataclass(frozen=True, slots=True)
class GitBranchRef:
    """可读写远端分支的仓库引用。"""

    repo_url: str
    branch: str

    def __post_init__(self) -> None:
        """校验仓库地址与分支，避免后续命令注入。"""
        _validate_repository_url(self.repo_url)
        _validate_branch(self.branch)


@dataclass(frozen=True, slots=True)
class GitCommitRef:
    """只读仓库中一个固定完整提交的引用。

    ``commit`` 必须能从该仓库克隆后的已发布 refs 到达；当前 BuildRes 输入固定来自
    Android、iOS 资源仓库 ``main`` 历史，不用于抓取不可达的孤立对象。
    """

    repo_url: str
    commit: str

    def __post_init__(self) -> None:
        """校验仓库地址与完整小写提交 SHA。"""
        _validate_repository_url(self.repo_url)
        if not isinstance(self.commit, str) or _GIT_COMMIT_PATTERN.fullmatch(self.commit) is None:
            raise ValueError("commit 必须是完整的小写 Git 提交 SHA")


@dataclass(frozen=True, slots=True)
class GitIdentity:
    """适配器创建提交时使用的显式作者与提交者身份。"""

    name: str
    email: str

    def __post_init__(self) -> None:
        """校验姓名和邮箱为不含控制字符的单行文本。"""
        _validate_text(self.name, field_name="name")
        email = _validate_text(self.email, field_name="email")
        if "@" not in email or any(character.isspace() for character in email):
            raise ValueError("email 必须是单行邮箱地址")


GitRepositoryReference: TypeAlias = GitBranchRef | GitCommitRef


@dataclass(frozen=True, slots=True)
class GitCheckout:
    """一个隔离工作副本的固定起点。

    字段：
        reference: 创建该工作副本的分支或固定提交引用。
        root: 工作副本绝对根目录。
        commit: 检出时固定的完整提交 SHA。
        branch: 本地分支名；固定提交物化为 ``None``。
    """

    reference: GitRepositoryReference
    root: Path
    commit: str
    branch: str | None

    def __post_init__(self) -> None:
        """校验固定提交、绝对目录和引用类型之间的一致性。"""
        if not isinstance(self.reference, (GitBranchRef, GitCommitRef)):
            raise TypeError("reference 必须是 GitBranchRef 或 GitCommitRef")
        if not isinstance(self.root, Path) or not self.root.is_absolute():
            raise ValueError("root 必须是绝对 Path")
        if not isinstance(self.commit, str) or _GIT_COMMIT_PATTERN.fullmatch(self.commit) is None:
            raise ValueError("commit 必须是完整的小写 Git 提交 SHA")
        if isinstance(self.reference, GitCommitRef):
            if self.branch is not None:
                raise ValueError("固定提交检出不得声明本地分支")
            return
        if not isinstance(self.branch, str):
            raise ValueError("分支检出必须声明本地分支")
        branch = _validate_branch(self.branch)
        if branch != self.reference.branch:
            raise ValueError("本地分支必须与 GitBranchRef 一致")


class GitRepositoryGateway(Protocol):
    """资源热更编排所需的最小 Git 操作集合。"""

    def checkout_branch(self, reference: GitBranchRef, destination: Path) -> GitCheckout:
        """把远端分支克隆到空目录并返回干净工作副本。

        参数：
            reference: 远端地址和分支。
            destination: 不存在的绝对目标目录。

        返回：
            绑定远端分支当前提交的 ``GitCheckout``。
        """
        ...

    def materialize_commit(self, reference: GitCommitRef, destination: Path) -> GitCheckout:
        """把指定完整提交检出到空目录，禁止退回到其他提交。

        参数：
            reference: 远端地址和完整提交 SHA。
            destination: 不存在的绝对目标目录。

        返回：
            固定提交的只读 ``GitCheckout``。
        """
        ...

    def commit_paths(
        self,
        checkout: GitCheckout,
        relative_paths: tuple[str, ...],
        message: str,
    ) -> str | None:
        """按需提交指定路径并保证工作副本保持干净。

        参数：
            checkout: 待提交的分支工作副本。
            relative_paths: 仓库内 POSIX 相对路径。
            message: 完整中文提交标题与正文。

        返回：
            新建提交的完整 SHA；暂存后没有实际内容差异时返回 ``None``。
        """
        ...

    def push(self, checkout: GitCheckout, reference: GitBranchRef) -> str:
        """把工作副本提交快进推送到对应远端分支。

        参数：
            checkout: 已提交的工作副本。
            reference: 与工作副本一致的远端分支引用。

        返回：
            尝试推送的完整本地提交 SHA。
        """
        ...

    def remote_head(self, reference: GitBranchRef) -> str:
        """直接读取远端分支当前完整提交，供推送后回读确认。

        参数：
            reference: 远端地址和分支。

        返回：
            远端分支唯一的完整提交 SHA。
        """
        ...
