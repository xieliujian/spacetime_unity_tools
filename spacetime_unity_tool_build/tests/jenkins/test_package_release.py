"""验证移动端打包从同一个已发布 CDN 快照解析资源输入。"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = PROJECT_ROOT / "jenkins" / "package_release.py"


def _load_script() -> Any:
    """通过文件路径加载待验证的移动端发布资源入口。"""
    spec = importlib.util.spec_from_file_location("jenkins_package_release", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


PACKAGE_RELEASE = _load_script()


def _create_cdn_repository(
    root: Path,
    *,
    platform: str = "ios",
    version: int = 9,
    commit: str = "a" * 40,
    entry_version: int | None = None,
    with_entry: bool = True,
) -> tuple[Path, str]:
    """创建一个只包含入口和来源元数据的最小 CDN 仓库。"""
    repository = root / "cdn"
    repository.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repository, check=True)
    subprocess.run(["git", "config", "user.name", "测试"], cwd=repository, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.invalid"],
        cwd=repository,
        check=True,
    )
    if with_entry:
        directory = "wechat" if platform == "webgl" else platform
        (repository / "versions" / directory).mkdir(parents=True)
        entry = {
            "encoding": "utf-8",
            "file_list_base_url": f"/hotupdate/{directory}",
            "file_list_no": version if entry_version is None else entry_version,
            "schema_version": 1,
        }
        (repository / "versions" / directory / "entry.json").write_text(
            json.dumps(entry), encoding="utf-8"
        )
    version_dir = repository / (
        "wechat" if platform == "webgl" else platform
    ) / f"version_{version}"
    version_dir.mkdir(parents=True)
    metadata = {
        "platform": platform,
        "file_list_no": version,
        "version_dir": f"version_{version}",
        "trigger_mode": "manual",
        "source_job": None,
        "source_build_no": None,
        "buildres_commit": commit,
        "upload_job": (
            "spacetime_template_WeChat_Res_Upload"
            if platform == "webgl"
            else "spacetime_template_iOS_Res_Upload"
        ),
        "upload_build_no": 12,
    }
    (version_dir / "release.json").write_text(json.dumps(metadata), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repository, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "发布测试版本"], cwd=repository, check=True)
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repository, text=True
    ).strip()
    return repository, head


def _settings(repository: Path) -> dict[str, str]:
    """构造打包入口需要的平台配置。"""
    return {
        "cdn_repo": str(repository),
        "hotupdate_branch": "main",
        "hotupdate_entry_url": "http://192.168.199.244:8090/hotupdate/ios/entry.json",
    }


def test_resolve_inputs_from_one_published_cdn_snapshot(tmp_path: Path) -> None:
    """提交、版本和 CDN 提交必须来自入口指向的同一已发布快照。"""
    repository, cdn_commit = _create_cdn_repository(tmp_path)

    inputs = PACKAGE_RELEASE.resolve_published_package_inputs(
        "ios", _settings(repository)
    )

    assert inputs.resource_commit == "a" * 40
    assert inputs.resource_version == 9
    assert inputs.entry_url == "http://192.168.199.244:8090/hotupdate/ios/entry.json"
    assert inputs.cdn_commit == cdn_commit


def test_resolve_inputs_rejects_entry_without_matching_release_metadata(
    tmp_path: Path,
) -> None:
    """入口版本没有对应来源记录时必须失败，不能混用旧版本数据。"""
    repository, _ = _create_cdn_repository(tmp_path, version=9, entry_version=10)

    with pytest.raises(RuntimeError, match="对应版本的发布来源记录"):
        PACKAGE_RELEASE.resolve_published_package_inputs("ios", _settings(repository))


def test_resolve_inputs_reports_first_package_requires_successful_upload(
    tmp_path: Path,
) -> None:
    """尚无成功发布版本时给出先上传资源的明确提示，不能自行猜版本。"""
    repository, _ = _create_cdn_repository(tmp_path, with_entry=False)

    with pytest.raises(RuntimeError, match="尚无已发布的 ios 资源版本"):
        PACKAGE_RELEASE.resolve_published_package_inputs("ios", _settings(repository))


def test_build_packager_environment_replaces_stale_manual_values() -> None:
    """自动解析值必须覆盖环境中残留的手工输入。"""
    inputs = PACKAGE_RELEASE.PublishedPackageInputs(
        resource_commit="b" * 40,
        resource_version=11,
        entry_url="https://patch.example.invalid/hotupdate/ios/entry.json",
        cdn_commit="c" * 40,
    )

    environment = PACKAGE_RELEASE.build_packager_environment(
        inputs,
        {
            "RESOURCE_COMMIT": "wrong",
            "RESOURCE_VERSION": "1",
            "HOTUPDATE_ENTRY_URL": "http://wrong.invalid/entry.json",
            "BUILD_DEBUG": "true",
        },
    )

    assert environment["RESOURCE_COMMIT"] == "b" * 40
    assert environment["RESOURCE_VERSION"] == "11"
    assert environment["HOTUPDATE_ENTRY_URL"] == (
        "https://patch.example.invalid/hotupdate/ios/entry.json"
    )
    assert environment["BUILD_DEBUG"] == "true"


def test_resolve_inputs_builds_ordered_local_candidates_then_verified_cos(tmp_path: Path) -> None:
    """打包入口先列本地候选，并在 COS 入口与私有来源记录一致时追加 COS。"""
    repository, cdn_commit = _create_cdn_repository(tmp_path)
    cos_base = "https://bucket.invalid/ios"
    home = "http://192.168.199.180:8090/hotupdate/ios/entry.json"
    company = "http://192.168.5.62:8090/hotupdate/ios/entry.json"
    cos_entry = "https://bucket.invalid/versions/ios/entry.json"
    settings = _settings(repository)
    settings.update(
        {
            "hotupdate_entry_url": home,
            "hotupdate_local_entry_urls": f"{home},{company}",
            "cos_bucket": "bucket-1250000000",
            "cos_region": "ap-shanghai",
            "cos_file_list_base_url": cos_base,
        }
    )
    metadata_bytes = (repository / "ios" / "version_9" / "release.json").read_bytes()
    entry_bytes = json.dumps(
        {
            "encoding": "utf-8",
            "file_list_base_url": cos_base,
            "file_list_no": 9,
            "schema_version": 1,
        }
    ).encode("utf-8")

    class _Gateway:
        def get_bytes(self, key: str) -> bytes | None:
            values = {
                "versions/ios/entry.json": entry_bytes,
                "ios/version_9/release.json": metadata_bytes,
            }
            return values.get(key)

    inputs = PACKAGE_RELEASE.resolve_published_package_inputs(
        "ios", settings, cos_gateway=_Gateway()
    )

    assert inputs.entry_url == home
    assert inputs.fallback_entry_urls == (company, cos_entry)
    assert inputs.cdn_commit == cdn_commit
    environment = PACKAGE_RELEASE.build_packager_environment(inputs, {})
    assert environment["HOTUPDATE_ENTRY_URL"] == home
    assert environment["HOTUPDATE_FALLBACK_ENTRY_URLS"] == f"{company}\n{cos_entry}"


def test_resolve_inputs_rejects_cos_version_not_matching_local(tmp_path: Path) -> None:
    """COS 镜像版本不同不能进入同一安装包的双入口配置。"""
    repository, _ = _create_cdn_repository(tmp_path)
    cos_base = "https://bucket.invalid/ios"
    entry_bytes = json.dumps(
        {
            "encoding": "utf-8",
            "file_list_base_url": cos_base,
            "file_list_no": 10,
            "schema_version": 1,
        }
    ).encode("utf-8")

    class _Gateway:
        def get_bytes(self, key: str) -> bytes | None:
            return entry_bytes if key == "versions/ios/entry.json" else None

    settings = _settings(repository)
    settings.update(
        {
            "cos_bucket": "bucket-1250000000",
            "cos_region": "ap-shanghai",
            "cos_file_list_base_url": cos_base,
        }
    )
    with pytest.raises(RuntimeError, match="COS 镜像版本"):
        PACKAGE_RELEASE.resolve_published_package_inputs(
            "ios", settings, cos_gateway=_Gateway()
        )


def test_resolve_wechat_inputs_use_wechat_directories_and_https_cos_entry(
    tmp_path: Path,
) -> None:
    """微信打包必须从 wechat 目录解析版本，并只注入公网 HTTPS COS 入口。"""
    commit = "d" * 40
    repository, cdn_commit = _create_cdn_repository(
        tmp_path,
        platform="webgl",
        version=2,
        commit=commit,
    )
    cos_base = "https://bucket.invalid/wechat"
    cos_entry = "https://bucket.invalid/versions/wechat/entry.json"
    settings = {
        "cdn_repo": str(repository),
        "hotupdate_branch": "main",
        "cos_bucket": "bucket-1250000000",
        "cos_region": "ap-shanghai",
        "cos_file_list_base_url": cos_base,
    }
    metadata_bytes = (repository / "wechat" / "version_2" / "release.json").read_bytes()
    entry_bytes = json.dumps(
        {
            "encoding": "utf-8",
            "file_list_base_url": cos_base,
            "file_list_no": 2,
            "schema_version": 1,
        }
    ).encode("utf-8")

    class _Gateway:
        def get_bytes(self, key: str) -> bytes | None:
            values = {
                "versions/wechat/entry.json": entry_bytes,
                "wechat/version_2/release.json": metadata_bytes,
            }
            return values.get(key)

    inputs = PACKAGE_RELEASE.resolve_published_package_inputs(
        "webgl", settings, cos_gateway=_Gateway()
    )

    assert inputs.resource_commit == commit
    assert inputs.resource_version == 2
    assert inputs.entry_url == cos_entry
    assert inputs.fallback_entry_urls == ()
    assert inputs.cdn_commit == cdn_commit
    environment = PACKAGE_RELEASE.build_packager_environment(inputs, {})
    assert environment["HOTUPDATE_ENTRY_URL"] == cos_entry
    assert environment["HOTUPDATE_FALLBACK_ENTRY_URLS"] == ""
