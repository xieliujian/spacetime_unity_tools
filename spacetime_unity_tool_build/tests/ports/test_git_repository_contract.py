"""验证 Git 发布仓库端口的不可变数据类型和边界约束。"""

from pathlib import Path

import pytest

from ports.git_repository import GitBranchRef, GitCheckout, GitCommitRef, GitIdentity


def test_git_reference_requires_safe_repository_branch_and_commit() -> None:
    """验证仓库地址、分支和完整提交身份在进入适配器前严格校验。"""
    branch = GitBranchRef("https://github.com/example/res_cdn.git", "main")
    commit = GitCommitRef("https://github.com/example/res_android.git", "a" * 40)

    assert branch.branch == "main"
    assert commit.commit == "a" * 40

    with pytest.raises(ValueError):
        GitBranchRef("https://user:secret@github.com/example/res_cdn.git", "main")
    with pytest.raises(ValueError):
        GitBranchRef("https://github.com/example/res_cdn.git", "../main")
    with pytest.raises(ValueError):
        GitCommitRef("https://github.com/example/res_android.git", "abc123")


def test_git_checkout_and_identity_validate_path_and_text(tmp_path: Path) -> None:
    """验证检出记录绑定绝对目录、固定提交和分支，身份不含控制字符。"""
    reference = GitBranchRef("https://github.com/example/res_cdn.git", "main")
    checkout = GitCheckout(reference, tmp_path / "cdn", "b" * 40, "main")
    identity = GitIdentity("热更发布", "hotupdate@example.invalid")

    assert checkout.root == tmp_path / "cdn"
    assert identity.email == "hotupdate@example.invalid"

    with pytest.raises(ValueError):
        GitCheckout(reference, Path("relative"), "b" * 40, "main")
    with pytest.raises(ValueError):
        GitIdentity("bad\nname", "hotupdate@example.invalid")

