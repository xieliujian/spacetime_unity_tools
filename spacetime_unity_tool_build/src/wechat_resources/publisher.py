"""把固定 WebGL 资源提交发布到公网 COS。

每个资源提交使用不可变目录 ``resources/<commit>/``；全部对象回读成功后才切换
``entry.json``。旧提交目录保留，微信代码包可按自身记录的提交地址继续加载资源。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from core.errors import PublishError
from core.manifest_codec import canonical_json_bytes
from ports.cos_storage import CosObjectExistsError, CosObjectGateway

_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True, slots=True)
class WeChatResourcePublishResult:
    """一次微信资源发布的对象统计和入口地址。"""

    resource_commit: str
    entry_url: str
    uploaded_keys: tuple[str, ...]
    reused_keys: tuple[str, ...]


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _base_prefix(base_url: str) -> str:
    """校验生产 HTTPS 基础地址并取对应的 COS 对象前缀。"""
    parsed = urlsplit(base_url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("WebGL COS 地址必须是无凭据、查询和片段的 HTTPS 地址")
    prefix = parsed.path.strip("/")
    segments = prefix.split("/") if prefix else []
    if any(segment in {"", ".", ".."} for segment in segments):
        raise ValueError("WebGL COS 地址路径非法")
    return "/".join(segments)


def _checkout(repo: str, commit: str, destination: Path) -> Path:
    """检出固定资源提交并核对实际 HEAD。"""
    subprocess.run(
        ["git", "clone", "--no-checkout", repo, str(destination)],
        check=True,
        capture_output=True,
    )
    exists = subprocess.run(
        ["git", "-C", str(destination), "cat-file", "-e", f"{commit}^{{commit}}"],
        check=False,
        capture_output=True,
    )
    if exists.returncode != 0:
        raise PublishError(f"资源仓库不存在固定提交: {commit}")
    subprocess.run(
        ["git", "-C", str(destination), "checkout", "--detach", commit],
        check=True,
        capture_output=True,
    )
    actual = subprocess.check_output(
        ["git", "-C", str(destination), "rev-parse", "HEAD"], text=True
    ).strip()
    if actual != commit:
        raise PublishError("资源仓库检出提交与固定输入不一致")
    return destination


def _put_immutable(
    gateway: CosObjectGateway,
    key: str,
    content: bytes,
    *,
    cache_control: str,
    uploaded: list[str],
    reused: list[str],
) -> None:
    digest = _sha256(content)
    existing = gateway.head(key)
    if existing is not None:
        if existing.size != len(content) or existing.sha256 != digest:
            raise PublishError(f"COS 不可变对象内容冲突: {key}")
        reused.append(key)
        return
    try:
        result = gateway.put_bytes(
            key,
            content,
            sha256=digest,
            cache_control=cache_control,
            forbid_overwrite=True,
        )
    except CosObjectExistsError:
        existing = gateway.head(key)
        if existing is None or existing.size != len(content) or existing.sha256 != digest:
            raise PublishError(f"COS 不可变对象内容冲突: {key}")
        reused.append(key)
        return
    if result.size != len(content) or result.sha256 != digest:
        raise PublishError(f"COS 上传回执不一致: {key}")
    uploaded.append(key)
    verified = gateway.head(key)
    if verified is None or verified.size != len(content) or verified.sha256 != digest:
        raise PublishError(f"COS 回读校验失败: {key}")


def publish_wechat_resources(
    resource_repo: str,
    resource_commit: str,
    base_url: str,
    *,
    gateway: CosObjectGateway,
    workspace_root: Path,
) -> WeChatResourcePublishResult:
    """发布固定 WebGL 资源提交，完成全部对象回读后再切换入口。"""
    commit = resource_commit.strip().lower()
    if not _COMMIT_PATTERN.fullmatch(commit):
        raise ValueError("resource_commit 必须是完整 40 位 Git 提交 SHA")
    if not resource_repo.strip():
        raise ValueError("微信资源仓库地址不能为空")
    base = base_url.rstrip("/")
    prefix = _base_prefix(base)
    key_root = f"{prefix}/" if prefix else ""
    resource_root = f"{key_root}resources/{commit}"
    entry_key = f"{key_root}entry.json"
    entry_url = f"{base}/entry.json"
    workspace_root.mkdir(parents=True, exist_ok=True)
    uploaded: list[str] = []
    reused: list[str] = []

    with tempfile.TemporaryDirectory(dir=workspace_root, prefix=".wechat-resources-") as temp:
        checkout = _checkout(resource_repo.strip(), commit, Path(temp) / "resources")
        files = sorted(path for path in checkout.rglob("*") if path.is_file())
        for path in files:
            if path.is_symlink():
                raise PublishError("微信资源仓库不允许符号链接")
            relative = path.relative_to(checkout).as_posix()
            if ".git" in path.relative_to(checkout).parts:
                continue
            _put_immutable(
                gateway,
                f"{resource_root}/{relative}",
                path.read_bytes(),
                cache_control="public, max-age=31536000, immutable",
                uploaded=uploaded,
                reused=reused,
            )

    entry = canonical_json_bytes(
        {
            "encoding": "utf-8",
            "resource_base_url": f"{base}/resources/{commit}",
            "resource_commit": commit,
            "schema_version": 1,
        }
    )
    digest = _sha256(entry)
    gateway.put_bytes(
        entry_key,
        entry,
        sha256=digest,
        cache_control="no-cache, no-store, must-revalidate",
        forbid_overwrite=False,
    )
    if gateway.get_bytes(entry_key) != entry:
        raise PublishError("COS 微信资源入口切换后回读不一致")
    return WeChatResourcePublishResult(
        resource_commit=commit,
        entry_url=entry_url,
        uploaded_keys=tuple(uploaded),
        reused_keys=tuple(reused),
    )


__all__ = ["WeChatResourcePublishResult", "publish_wechat_resources"]
