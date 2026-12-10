from __future__ import annotations

import textwrap

import pytest

from sdk.native.catalog import SdkCatalogLoader
from sdk.native.model import SdkCatalog, SdkModule, SdkModuleKind
from sdk.native.planner import SdkModulePlanner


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

        [[modules]]
        module_id = "ad.applovin"
        gradle_path = ":ad:applovin"
        kind = "ads"
        aar_name = "ad-applovin-release.aar"
        unity_destination = "SDK/AdAppLovin/AndroidProj"
        depends_on = ["sdkbase"]
        """
    )


def test_plan_includes_dependencies_before_selected_module() -> None:
    catalog = SdkCatalogLoader.from_toml(_catalog_text().encode("utf-8"))
    plan = SdkModulePlanner.plan(catalog, ("pay.alipay",))
    assert [module.module_id for module in plan.modules] == ["sdkbase", "pay.alipay"]


def test_plan_is_deterministic_for_same_modules() -> None:
    catalog = SdkCatalogLoader.from_toml(_catalog_text().encode("utf-8"))
    first = SdkModulePlanner.plan(catalog, ("ad.applovin", "pay.alipay"))
    second = SdkModulePlanner.plan(catalog, ("pay.alipay", "ad.applovin"))
    assert first.plan_id == second.plan_id
    assert [module.module_id for module in first.modules] == [
        "sdkbase",
        "ad.applovin",
        "pay.alipay",
    ]


def test_plan_rejects_missing_dependency() -> None:
    module = _module("pay.alipay", ":pay:alipay", "SDK/Pay/AndroidProj", ("missing",))
    catalog = SdkCatalog((module,))
    with pytest.raises(KeyError):
        SdkModulePlanner.plan(catalog, ("pay.alipay",))


def test_plan_rejects_cycle() -> None:
    first = _module("a", ":a", "SDK/A/AndroidProj", ("b",))
    second = _module("b", ":b", "SDK/B/AndroidProj", ("a",))
    catalog = SdkCatalog((first, second))
    with pytest.raises(ValueError):
        SdkModulePlanner.plan(catalog, ("a",))


def test_plan_rejects_destination_conflict() -> None:
    first = _module("a", ":a", "SDK/Same/AndroidProj")
    second = _module("b", ":b", "SDK/Same/AndroidProj")
    catalog = SdkCatalog((first, second))
    with pytest.raises(ValueError):
        SdkModulePlanner.plan(catalog, ("a", "b"))


def _module(
    module_id: str,
    gradle_path: str,
    destination: str,
    depends_on: tuple[str, ...] = (),
) -> SdkModule:
    return SdkModule(
        module_id=module_id,
        gradle_path=gradle_path,
        kind=SdkModuleKind.OTHER,
        aar_name=f"{module_id}-release.aar",
        unity_destination=destination,
        depends_on=depends_on,
    )
