"""微信 WebGL 固定资源提交的 COS 发布测试。"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from core.errors import PublishError
from ports.cos_storage import CosObjectExistsError, CosObjectHead
from wechat_resources.publisher import publish_wechat_resources


class FakeGateway:
    """在内存中保存对象并执行禁止覆盖约束。"""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.writes: list[str] = []

    def list_keys(self, prefix: str) -> tuple[str, ...]:
        return tuple(sorted(key for key in self.objects if key.startswith(prefix)))

    def get_bytes(self, key: str) -> bytes | None:
        item = self.objects.get(key)
        return None if item is None else item[0]

    def head(self, key: str) -> CosObjectHead | None:
        item = self.objects.get(key)
        if item is None:
            return None
        content, cache_control = item
        return CosObjectHead(key, len(content), hashlib.sha256(content).hexdigest(), cache_control)

    def put_bytes(
        self,
        key: str,
        content: bytes,
        *,
        sha256: str,
        cache_control: str,
        forbid_overwrite: bool,
    ) -> CosObjectHead:
        if forbid_overwrite and key in self.objects:
            raise CosObjectExistsError(key)
        self.objects[key] = (content, cache_control)
        self.writes.append(key)
        return CosObjectHead(key, len(content), sha256, cache_control)

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)


def _resource_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "resources-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    (repo / "config").mkdir()
    (repo / "config" / "item.txt").write_text("item", encoding="utf-8")
    (repo / "ui").mkdir()
    (repo / "ui" / "main").write_bytes(b"bundle")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "资源"], cwd=repo, check=True, capture_output=True)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    return repo, commit


def test_publish_wechat_resources_uploads_immutable_objects_then_entry(tmp_path: Path) -> None:
    repo, commit = _resource_repo(tmp_path)
    gateway = FakeGateway()

    result = publish_wechat_resources(
        str(repo),
        commit,
        "https://cdn.example.com/wechat",
        gateway=gateway,
        workspace_root=tmp_path / "work",
    )

    base = f"wechat/resources/{commit}"
    assert result.uploaded_keys == (f"{base}/config/item.txt", f"{base}/ui/main")
    assert result.reused_keys == ()
    assert gateway.writes[-1] == "wechat/entry.json"
    entry = json.loads(gateway.objects["wechat/entry.json"][0])
    assert entry == {
        "encoding": "utf-8",
        "resource_base_url": f"https://cdn.example.com/wechat/resources/{commit}",
        "resource_commit": commit,
        "schema_version": 1,
    }


def test_publish_wechat_resources_reuses_identical_commit(tmp_path: Path) -> None:
    repo, commit = _resource_repo(tmp_path)
    gateway = FakeGateway()
    args = (str(repo), commit, "https://cdn.example.com/wechat")

    first = publish_wechat_resources(
        *args, gateway=gateway, workspace_root=tmp_path / "work"
    )
    second = publish_wechat_resources(
        *args, gateway=gateway, workspace_root=tmp_path / "work"
    )

    assert len(first.uploaded_keys) == 2
    assert second.uploaded_keys == ()
    assert second.reused_keys == first.uploaded_keys


def test_publish_wechat_resources_rejects_conflicting_existing_object(tmp_path: Path) -> None:
    repo, commit = _resource_repo(tmp_path)
    gateway = FakeGateway()
    conflict = f"wechat/resources/{commit}/ui/main"
    gateway.objects[conflict] = (b"different", "immutable")

    with pytest.raises(PublishError, match="内容冲突"):
        publish_wechat_resources(
            str(repo),
            commit,
            "https://cdn.example.com/wechat",
            gateway=gateway,
            workspace_root=tmp_path / "work",
        )


def test_publish_wechat_resources_requires_https(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        publish_wechat_resources(
            str(tmp_path),
            "a" * 40,
            "http://cdn.example.com/wechat",
            gateway=FakeGateway(),
            workspace_root=tmp_path / "work",
        )
