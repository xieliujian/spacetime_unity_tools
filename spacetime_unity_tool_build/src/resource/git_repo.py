"""资源仓库的 git 拉取、提交与推送。

配置打包完成后，build 工具把产物写进资源仓库并提交，游戏工程只需要拉取
资源仓库即可拿到最新配置。
"""

from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    """git 操作失败。"""


def _run(repo_dir: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    """执行一次 git 命令。"""
    command = ["git", "-C", str(repo_dir), *args]
    completed = subprocess.run(command, capture_output=True, check=False)
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).decode(
            "utf-8", errors="replace"
        )[-500:]
        raise GitError(f"git {' '.join(args)} 失败：{detail}")
    return completed


def ensure_repo(repo: str, repo_dir: Path, branch: str) -> None:
    """克隆或更新资源仓库到指定目录。

    参数：
        repo: 仓库地址或本地路径。
        repo_dir: 工作目录。
        branch: 分支名。

    约束与副作用：
        已有目录只做快进拉取，不覆盖本地未提交改动。
    """
    if not repo:
        raise ValueError("repo 不能为空")

    if repo_dir.is_dir():
        _run(repo_dir, "fetch", "origin", branch)
        _run(repo_dir, "merge", "--ff-only", f"origin/{branch}")
        return

    repo_dir.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        ["git", "clone", "--branch", branch, repo, str(repo_dir)],
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).decode(
            "utf-8", errors="replace"
        )[-500:]
        raise GitError(f"git clone 失败：{detail}")


def commit_paths(repo_dir: Path, paths: list[str], message: str) -> bool:
    """提交指定路径的改动，返回是否有提交产生。"""
    if not paths or not message:
        raise ValueError("paths 与 message 不能为空")

    _run(repo_dir, "add", "-A", "--", *paths)
    status = _run(repo_dir, "status", "--porcelain", "--", *paths)
    if not status.stdout.strip():
        return False

    _run(repo_dir, "commit", "-m", message, "--", *paths)
    return True


def push(repo_dir: Path, branch: str) -> None:
    """推送当前分支。"""
    _run(repo_dir, "push", "origin", f"HEAD:{branch}")

