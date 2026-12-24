"""验证本地 Git CDN 到 COS 的整版镜像与迁移导入。"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

from compatibility.file_list_dto import create_file_list_row
from core.platforms import BuildPlatform
from ports.cos_storage import CosObjectExistsError, CosObjectHead
from ports.git_repository import GitBranchRef, GitCheckout
from resource_hotupdate.cos_mirror import import_git_cdn_checkout, mirror_published_release
from resource_hotupdate.layout import platform_directory_name
from resource_hotupdate.protocol import HotUpdateFileList
from resource_hotupdate.release_metadata import ReleaseMetadata, ReleaseTriggerMode

_COMMIT = "a" * 40
_BUCKET_BASE = "https://bucket.cos.ap-shanghai.myqcloud.com/android"


class _MemoryCosGateway:
    """不访问网络的 COS 最小替身，保留覆盖约束和回读内容。"""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.put_order: list[str] = []
        self.get_order: list[str] = []

    def list_keys(self, prefix: str) -> tuple[str, ...]:
        return tuple(sorted(key for key in self.objects if key.startswith(prefix)))

    def get_bytes(self, key: str) -> bytes | None:
        self.get_order.append(key)
        item = self.objects.get(key)
        return None if item is None else item[0]

    def head(self, key: str) -> CosObjectHead | None:
        item = self.objects.get(key)
        if item is None:
            return None
        content, _ = item
        return CosObjectHead(key, len(content), hashlib.sha256(content).hexdigest(), "etag")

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
        assert hashlib.sha256(content).hexdigest() == sha256
        self.objects[key] = (content, cache_control)
        self.put_order.append(key)
        result = self.head(key)
        assert result is not None
        return result

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)


class _GitGateway:
    """把固定本地目录作为已检出的 CDN 分支返回。"""

    def __init__(self, root: Path, commit: str) -> None:
        self.root = root
        self.commit = commit

    def checkout_branch(self, reference: GitBranchRef, target: Path) -> GitCheckout:
        assert target.name == "cdn"
        return GitCheckout(reference, self.root.resolve(), self.commit, reference.branch)


def _zip_manifest(manifest: HotUpdateFileList) -> bytes:
    """生成只含一个 ``file_list.txt`` 的确定性测试 zip。"""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("file_list.txt", manifest.to_bytes())
    return output.getvalue()


def _create_cdn_checkout(root: Path, *, platform: BuildPlatform, version: int) -> None:
    """在临时目录建立一个已通过本地发布器规则的完整平台版本。"""
    content = b"bundle-content"
    row = create_file_list_row(
        file_name="ui/login.assetbundle",
        file_version=version,
        file_size=len(content),
        file_md5=hashlib.md5(content).hexdigest(),
        file_url=f"version_{version}/ui/login.assetbundle",
        subpackage_flag=0,
    )
    manifest = HotUpdateFileList(file_list_no=version, rows=(row,))
    directory_name = platform_directory_name(platform)
    version_dir = root / directory_name / f"version_{version}"
    (version_dir / "ui").mkdir(parents=True)
    (version_dir / "ui" / "login.assetbundle").write_bytes(content)
    (version_dir / "file_list.txt.zip").write_bytes(_zip_manifest(manifest))
    metadata = ReleaseMetadata(
        platform=platform,
        file_list_no=version,
        trigger_mode=ReleaseTriggerMode.MANUAL,
        source_job=None,
        source_build_no=None,
        buildres_commit=_COMMIT,
        upload_job=f"spacetime_template_{platform.value}_Res_Upload",
        upload_build_no=8,
    )
    (version_dir / "release.json").write_bytes(metadata.to_json_bytes())
    entry_dir = root / "versions" / directory_name
    entry_dir.mkdir(parents=True, exist_ok=True)
    entry = {
        "encoding": "utf-8",
        "file_list_base_url": f"/hotupdate/{directory_name}",
        "file_list_no": version,
        "schema_version": 1,
    }
    (entry_dir / "entry.json").write_text(json.dumps(entry), encoding="utf-8")


def test_mirror_uploads_one_complete_version_and_rewrites_entry(tmp_path: Path) -> None:
    """镜像先写公开对象和私有记录，入口最后切换且 release.json 不进入公开前缀。"""
    checkout = tmp_path / "cdn"
    _create_cdn_checkout(checkout, platform=BuildPlatform.ANDROID, version=3)
    gateway = _MemoryCosGateway()
    reference = GitBranchRef("file:///tmp/local-cdn.git", "main")

    result = mirror_published_release(
        BuildPlatform.ANDROID,
        reference,
        _COMMIT,
        _BUCKET_BASE,
        gateway=gateway,
        git_gateway=_GitGateway(checkout, _COMMIT),
        workspace_root=tmp_path / "work",
    )

    assert result.file_list_no == 3
    assert "android/version_3/ui/login.assetbundle" in gateway.objects
    assert "android/version_3/file_list.txt.zip" in gateway.objects
    assert "android/version_3/release.json" in gateway.objects
    assert not any(key.startswith("internal/") for key in gateway.objects)
    entry = json.loads(gateway.objects["versions/android/entry.json"][0])
    assert entry["file_list_no"] == 3
    assert entry["file_list_base_url"] == _BUCKET_BASE
    assert gateway.put_order[-1] == "versions/android/entry.json"


def test_mirror_is_idempotent_for_same_version_and_content(tmp_path: Path) -> None:
    """同一 Upload 重试遇到相同对象和入口时应成功复用，不制造新版本。"""
    checkout = tmp_path / "cdn"
    _create_cdn_checkout(checkout, platform=BuildPlatform.ANDROID, version=3)
    gateway = _MemoryCosGateway()
    reference = GitBranchRef("file:///tmp/local-cdn.git", "main")
    arguments = {
        "gateway": gateway,
        "git_gateway": _GitGateway(checkout, _COMMIT),
        "workspace_root": tmp_path / "work",
    }

    first = mirror_published_release(
        BuildPlatform.ANDROID, reference, _COMMIT, _BUCKET_BASE, **arguments
    )
    second = mirror_published_release(
        BuildPlatform.ANDROID, reference, _COMMIT, _BUCKET_BASE, **arguments
    )

    assert first.uploaded_keys
    assert second.uploaded_keys == ()
    assert set(second.reused_keys) == {
        "android/version_3/ui/login.assetbundle",
        "android/version_3/file_list.txt.zip",
        "android/version_3/release.json",
    }
    assert all(key not in gateway.get_order for key in second.reused_keys)


def test_mirror_wechat_uses_wechat_directory_and_https_prefix(tmp_path: Path) -> None:
    """WebGL 平台在 COS 中映射到 wechat/，入口最后切换。"""
    checkout = tmp_path / "cdn"
    _create_cdn_checkout(checkout, platform=BuildPlatform.WEBGL, version=1)
    gateway = _MemoryCosGateway()
    base_url = "https://bucket.cos.ap-shanghai.myqcloud.com/wechat"

    result = mirror_published_release(
        BuildPlatform.WEBGL,
        GitBranchRef("file:///tmp/local-cdn.git", "main"),
        _COMMIT,
        base_url,
        gateway=gateway,
        git_gateway=_GitGateway(checkout, _COMMIT),
        workspace_root=tmp_path / "work",
    )

    assert "wechat/version_1/ui/login.assetbundle" in gateway.objects
    assert "wechat/version_1/file_list.txt.zip" in gateway.objects
    assert "wechat/version_1/release.json" in gateway.objects
    assert result.entry_url.endswith("/versions/wechat/entry.json")
    entry = json.loads(gateway.objects["versions/wechat/entry.json"][0])
    assert entry["file_list_base_url"] == base_url


def test_import_existing_git_checkout_uploads_all_versions_once(tmp_path: Path) -> None:
    """迁移入口导入历史版本、隔离来源记录并同步改写活动入口。"""
    checkout = tmp_path / "old-cdn"
    _create_cdn_checkout(checkout, platform=BuildPlatform.ANDROID, version=1)
    _create_cdn_checkout(checkout, platform=BuildPlatform.ANDROID, version=2)
    gateway = _MemoryCosGateway()

    results = import_git_cdn_checkout(
        checkout,
        {BuildPlatform.ANDROID: _BUCKET_BASE},
        gateway=gateway,
    )

    assert [result.file_list_no for result in results] == [2]
    assert "android/version_1/ui/login.assetbundle" in gateway.objects
    assert "android/version_2/ui/login.assetbundle" in gateway.objects
    assert "android/version_1/release.json" in gateway.objects
    assert "android/version_2/release.json" in gateway.objects
    assert not any(key.startswith("internal/") for key in gateway.objects)
    entry = json.loads(gateway.objects["versions/android/entry.json"][0])
    assert entry["file_list_base_url"] == _BUCKET_BASE
