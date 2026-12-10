from __future__ import annotations

from pathlib import Path
import textwrap

import pytest

from sdk.native.catalog import SdkCatalogLoader
from sdk.native.model import SdkModuleKind


def _catalog_text() -> str:
    return textwrap.dedent(
        """
        [[modules]]
        module_id = "sdkbase"
        gradle_path = ":sdkbase"
        kind = "base"
        aar_name = "sdkbase-release.aar"
        unity_destination = "SDK/SDKBase/AndroidProj"

        [[modules]]
        module_id = "pay.alipay"
        gradle_path = ":pay:alipay"
        kind = "payment"
        aar_name = "pay-alipay-release.aar"
        unity_destination = "SDK/PayAlipay/AndroidProj"
        depends_on = ["sdkbase"]
        manifest_fragments = ["UnityManifestActivity.txt", "UnityManifestPermission.txt"]
        secret_refs = ["alipay.app_id"]
        variant = "release"
        """
    )


def test_load_catalog_sorts_and_parses_modules() -> None:
    catalog = SdkCatalogLoader.from_toml(_catalog_text().encode("utf-8"))
    assert [module.module_id for module in catalog.modules] == ["pay.alipay", "sdkbase"]
    assert catalog.find("pay.alipay").kind is SdkModuleKind.PAYMENT
    assert catalog.find("pay.alipay").gradle_project_dir == "pay/alipay"
    assert catalog.find("pay.alipay").assemble_task == ":pay:alipay:assembleRelease"


def test_load_catalog_rejects_unknown_module_field() -> None:
    text = _catalog_text() + '\nunexpected = "x"\n'
    with pytest.raises(ValueError):
        SdkCatalogLoader.from_toml(text.encode("utf-8"))


def test_load_catalog_rejects_duplicate_module_id() -> None:
    duplicate = textwrap.dedent(
        """
        [[modules]]
        module_id = "sdkbase"
        gradle_path = ":sdkbase2"
        kind = "base"
        aar_name = "sdkbase2-release.aar"
        unity_destination = "SDK/SDKBase2/AndroidProj"
        """
    )
    with pytest.raises(ValueError):
        SdkCatalogLoader.from_toml((_catalog_text() + duplicate).encode("utf-8"))


def test_load_catalog_accepts_file_bytes(tmp_path: Path) -> None:
    path = tmp_path / "sdk.toml"
    path.write_text(_catalog_text(), encoding="utf-8")
    catalog = SdkCatalogLoader.from_toml(path.read_bytes())
    assert len(catalog.modules) == 2
