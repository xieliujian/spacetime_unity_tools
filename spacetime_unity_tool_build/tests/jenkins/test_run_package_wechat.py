"""验证微信小游戏打包脚本的固定输入校验、包体限制和产物检查。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = PROJECT_ROOT / "jenkins" / "run_package_wechat.py"


def _load_script() -> Any:
    """通过文件路径加载微信打包脚本。"""
    spec = importlib.util.spec_from_file_location("jenkins_run_package_wechat", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


PACKAGE_WECHAT = _load_script()


def _create_minigame(root: Path, appid: str = "wx80c263e85f4203e4") -> Path:
    """创建满足必需文件结构的最小微信小游戏产物。"""
    root.mkdir(parents=True)
    (root / "game.js").write_bytes(b"console.log('game');")
    (root / "project.config.json").write_text(
        json.dumps({"appid": appid, "compileType": "game"}), encoding="utf-8"
    )
    (root / "game.json").write_text(
        json.dumps(
            {
                "subpackages": [
                    {"name": "wasmcode", "root": "wasmcode/"},
                    {"name": "data-package", "root": "data-package/"},
                ]
            }
        ),
        encoding="utf-8",
    )
    (root / "wx-game-kit").mkdir()
    (root / "wx-game-kit" / "config.json").write_text("{}", encoding="utf-8")
    (root / "wasmcode").mkdir()
    (root / "wasmcode" / "code.br").write_bytes(b"w" * 20)
    (root / "data-package").mkdir()
    (root / "data-package" / "data.bin").write_bytes(b"d" * 30)
    return root


def test_validate_wechat_package_reports_main_and_total_sizes(tmp_path: Path) -> None:
    """有效小游戏产物应通过 AppID、必需文件和大小校验。"""
    minigame = _create_minigame(tmp_path / "minigame")

    report = PACKAGE_WECHAT.validate_wechat_package(
        minigame, "wx80c263e85f4203e4"
    )

    assert report["file_count"] == 6
    assert report["main_package_bytes"] < 1024
    assert report["total_package_bytes"] == report["main_package_bytes"] + 50
    assert report["subpackages"] == ["wasmcode", "data-package"]


def test_validate_wechat_package_rejects_wrong_appid(tmp_path: Path) -> None:
    """产物 AppID 与目标账号不一致时不得归档或上传。"""
    minigame = _create_minigame(tmp_path / "minigame", appid="wx0000000000000000")

    with pytest.raises(RuntimeError, match="AppID"):
        PACKAGE_WECHAT.validate_wechat_package(minigame, "wx80c263e85f4203e4")


def test_validate_wechat_package_rejects_forbidden_bank(tmp_path: Path) -> None:
    """音频 Bank 不得进入微信代码包，应随资源 CDN 发布。"""
    minigame = _create_minigame(tmp_path / "minigame")
    (minigame / "UI_01.bank").write_bytes(b"bank")

    with pytest.raises(RuntimeError, match="禁止文件"):
        PACKAGE_WECHAT.validate_wechat_package(minigame, "wx80c263e85f4203e4")


def test_validate_wechat_package_rejects_main_package_over_limit(tmp_path: Path) -> None:
    """主包超过 4 MiB 时应直接失败。"""
    minigame = _create_minigame(tmp_path / "minigame")
    (minigame / "game.js").write_bytes(b"x" * (4 * 1024 * 1024))

    with pytest.raises(RuntimeError, match="主包超过 4 MiB"):
        PACKAGE_WECHAT.validate_wechat_package(minigame, "wx80c263e85f4203e4")


def test_unity_export_toggles_debug_mode_and_restores_response_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """微信 Debug 定义 DEBUG_MODE，Release 移除它，导出后恢复原 csc.rsp。"""
    project = tmp_path / "project"
    response = project / "Assets" / "csc.rsp"
    response.parent.mkdir(parents=True)
    original = "-define:OTHER;DEBUG_MODE\n-unsafe\n"
    response.write_text(original, encoding="utf-8")
    seen: list[str] = []

    def fake_run(_command: list[str], _cwd: Path) -> None:
        """记录 Unity 进程启动时实际可见的响应文件内容。"""
        seen.append(response.read_text(encoding="utf-8"))

    monkeypatch.setattr(PACKAGE_WECHAT, "_run", fake_run)

    PACKAGE_WECHAT._run_unity_export(["Unity"], tmp_path, project, True)
    assert response.read_text(encoding="utf-8") == original
    PACKAGE_WECHAT._run_unity_export(["Unity"], tmp_path, project, False)
    assert response.read_text(encoding="utf-8") == original

    assert "-define:OTHER\n-unsafe\n-define:DEBUG_MODE\n" == seen[0]
    assert "-define:OTHER\n-unsafe\n" == seen[1]


def test_read_inputs_requires_https_and_fixed_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    """微信热更入口必须为 HTTPS，资源提交必须是完整 SHA。"""
    monkeypatch.setenv("RESOURCE_COMMIT", "a" * 40)
    monkeypatch.setenv("RESOURCE_VERSION", "2")
    monkeypatch.setenv(
        "HOTUPDATE_ENTRY_URL",
        "https://spacetime-game-template-res-cdn-1251962014.cos.ap-shanghai.myqcloud.com/"
        "versions/wechat/entry.json",
    )
    monkeypatch.setenv("HOTUPDATE_FALLBACK_ENTRY_URLS", "")

    commit, version, entry, fallbacks = PACKAGE_WECHAT._read_package_hotupdate_inputs()

    assert commit == "a" * 40
    assert version == 2
    assert entry.startswith("https://")
    assert fallbacks == ()

    monkeypatch.setenv("HOTUPDATE_ENTRY_URL", "http://example.invalid/entry.json")
    with pytest.raises(RuntimeError, match="HTTPS"):
        PACKAGE_WECHAT._read_package_hotupdate_inputs()
