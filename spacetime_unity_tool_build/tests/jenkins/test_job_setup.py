"""验证 Jenkins 平台任务预设、视图和跨平台构建命令生成。"""

from __future__ import annotations

import importlib.util
import os
import shlex
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
JOB_SETUP_PATH = PROJECT_ROOT / "jenkins" / "job_setup.py"
PLATFORM_CONFIG_PATH = PROJECT_ROOT / "jenkins" / "platform_config.py"


def _load_job_setup() -> Any:
    """通过文件路径加载独立脚本，避免依赖当前工作目录和 sys.path。"""
    spec = importlib.util.spec_from_file_location("jenkins_job_setup", JOB_SETUP_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


JOB_SETUP = _load_job_setup()


def _load_platform_config() -> Any:
    """加载平台配置模块，验证 TOML 与宿主远程地址转换。"""
    spec = importlib.util.spec_from_file_location("jenkins_platform_config", PLATFORM_CONFIG_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PLATFORM_CONFIG = _load_platform_config()


def test_android_and_ios_presets_and_views_are_complete() -> None:
    """验证 Android、iOS 各包含 6 个完整任务并归入各自平台视图。"""
    android_jobs = [JOB_SETUP.PRESETS[name]["job"] for name in JOB_SETUP.select_presets("android")]
    ios_jobs = [JOB_SETUP.PRESETS[name]["job"] for name in JOB_SETUP.select_presets("ios")]

    assert len(android_jobs) == 6
    assert len(ios_jobs) == 6
    assert set(android_jobs) == set(JOB_SETUP.VIEWS["Android"])
    assert set(ios_jobs) == set(JOB_SETUP.VIEWS["iOS"])
    assert "spacetime_template_iOS_Pkg" in ios_jobs
    assert "spacetime_template_Android_Pkg" in android_jobs
    assert "spacetime_template_Android_Res_Upload" in android_jobs
    assert "spacetime_template_iOS_Res_Upload" in ios_jobs


def test_wechat_jobs_use_webgl_target_with_audio() -> None:
    """微信提供 Audio 在内的完整任务，并全部归入 WeChat 视图。"""
    wechat_jobs = [
        JOB_SETUP.PRESETS[name]["job"] for name in JOB_SETUP.select_presets("webgl")
    ]

    assert wechat_jobs == [
        "spacetime_template_WeChat_Res_Audio",
        "spacetime_template_WeChat_Res_Config",
        "spacetime_template_WeChat_Res_Shader",
        "spacetime_template_WeChat_Res_UI",
        "spacetime_template_WeChat_Res_Upload",
        "spacetime_template_WeChat_Pkg",
    ]
    assert set(wechat_jobs) == set(JOB_SETUP.VIEWS["WeChat"])


def test_wechat_audio_job_packages_web_banks_into_wechat_resources() -> None:
    """微信音效任务使用 WebGL 平台、音效入口和独立资源目录。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["wechat_audio"], "/Users/example/python3", "auto", "macos"
    )

    assert "<hudson.tasks.Shell>" in xml
    assert "export RES_PLATFORM=webgl" in xml
    assert "<name>BUILD_AUDIO</name>" in xml
    assert "<artifacts>BuildRes_wechat/audio/**, log/**</artifacts>" in xml
    assert JOB_SETUP.AUDIO_ENTRY_SCRIPT in xml


def test_wechat_resource_job_builds_webgl_resources_on_posix() -> None:
    """macOS 生成的微信资源任务设置 webgl 平台并使用 Shell。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["wechat_ui"], "/usr/bin/python3", "auto", "macos"
    )

    assert "<hudson.tasks.Shell>" in xml
    assert "export RES_PLATFORM=webgl" in xml
    assert "<name>BUILD_UI</name>" in xml
    assert "<artifacts>BuildRes_wechat/ui/**, log/**</artifacts>" in xml
    assert JOB_SETUP.ENTRY_SCRIPT in xml


def test_wechat_package_job_builds_converts_archives_and_uploads() -> None:
    """微信 Pkg 固定资源输入、默认上传开发版并归档 minigame 与包体信息。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["wechat_pkg"], "/Users/example/python3", "auto", "macos"
    )

    assert "<hudson.tasks.Shell>" in xml
    assert "<assignedNode>" not in xml
    assert "export RES_PLATFORM=webgl" in xml
    assert "<name>BUILD_WECHAT</name>" in xml
    assert "<name>BUILD_DEBUG</name>" in xml
    assert "<name>UPLOAD_WECHAT</name>" in xml
    upload_start = xml.index("<name>UPLOAD_WECHAT</name>")
    upload_end = xml.index("</hudson.model.BooleanParameterDefinition>", upload_start)
    assert "<defaultValue>true</defaultValue>" in xml[upload_start:upload_end]
    assert JOB_SETUP.MOBILE_RELEASE_ENTRY_SCRIPT in xml
    assert "<artifacts>out/wechat/minigame/**, out/wechat/pkg_info.json, log/**</artifacts>" in xml


def test_windows_view_is_marked_for_removal() -> None:
    """Mac Jenkins 不再展示 Windows 页签。"""
    assert "Windows" not in JOB_SETUP.VIEWS
    assert "Windows" not in JOB_SETUP.VIEW_PLATFORMS
    assert JOB_SETUP.REMOVED_VIEWS["Windows"] == "windows"


def test_windows_character_job_uses_resource_entry_with_character_flag() -> None:
    """Windows 角色任务勾选 BUILD_CHARACTER 并走资源入口脚本。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["character"], "C:/Python310/python.exe", "auto", "macos"
    )

    assert JOB_SETUP.PRESETS["character"]["job"] == "spacetime_template_Windows_Res_Character"
    assert "<hudson.tasks.BatchFile>" in xml
    assert "<name>BUILD_CHARACTER</name>" in xml
    assert JOB_SETUP.ENTRY_SCRIPT in xml
    assert "BuildRes/character/**" in xml


def test_apply_views_keeps_windows_view_on_windows_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows 控制器部署时保留 Windows 页签，不在 Windows 宿主删除它。"""
    deleted: list[str] = []

    def fake_delete_view(base: str, name: str, user: str, token: str) -> str:
        deleted.append(name)
        return "已删除"

    monkeypatch.setattr(JOB_SETUP, "delete_view", fake_delete_view)
    monkeypatch.setattr(JOB_SETUP.os, "name", "nt")

    result = JOB_SETUP.apply_views("http://127.0.0.1:8080", "", "", "windows")

    assert result == 0
    assert "Windows" not in deleted


def test_upload_jobs_define_identity_parameters_and_serial_execution() -> None:
    """验证 Upload 任务提供结构化来源参数、禁用并发并执行独立入口脚本。"""
    android_xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["android_upload"],
        "/Users/example/python3",
        "posix",
        "macos",
    )
    ios_xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["ios_upload"],
        "/Users/example/python3",
        "auto",
        "macos",
    )

    for xml, platform in ((android_xml, "android"), (ios_xml, "ios")):
        for parameter_name in (
            "PLATFORM",
            "RESOURCE_COMMIT",
            "SOURCE_JOB",
            "SOURCE_BUILD_NO",
        ):
            assert f"<name>{parameter_name}</name>" in xml
        assert "<concurrentBuild>false</concurrentBuild>" in xml
        assert "<hudson.model.StringParameterDefinition>" in xml
        assert "<hudson.model.BooleanParameterDefinition>" not in xml
        if "<hudson.tasks.Shell>" in xml:
            assert f"export RES_PLATFORM={platform}" in xml
        else:
            assert f'set "RES_PLATFORM={platform}"' in xml
        assert JOB_SETUP.UPLOAD_ENTRY_SCRIPT in xml
    assert "<defaultValue>android</defaultValue>" in android_xml
    assert "<defaultValue>ios</defaultValue>" in ios_xml
    assert "<assignedNode>" not in android_xml
    assert "<assignedNode>" not in ios_xml
    expected_upload_runner = "windows" if os.name == "nt" else "posix"
    assert JOB_SETUP.resolve_runner(JOB_SETUP.PRESETS["android_upload"], "auto") == (
        expected_upload_runner
    )
    assert JOB_SETUP.resolve_runner(JOB_SETUP.PRESETS["ios_upload"], "auto") == (
        expected_upload_runner
    )


def test_upload_job_can_bind_jenkins_username_password_credentials() -> None:
    """验证部署参数可为 Upload 任务生成用户名密码环境变量绑定。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["android_upload"],
        "C:/Python310/python.exe",
        "windows",
        "macos",
        JOB_SETUP.TEMPLATE_REPO,
        None,
        "jenkins-upload-ci",
    )

    assert "org.jenkinsci.plugins.credentialsbinding.impl.SecretBuildWrapper" in xml
    assert "org.jenkinsci.plugins.credentialsbinding.impl.UsernamePasswordMultiBinding" in xml
    assert "<credentialsId>jenkins-upload-ci</credentialsId>" in xml
    assert "<usernameVariable>JENKINS_USER</usernameVariable>" in xml
    assert "<passwordVariable>JENKINS_API_TOKEN</passwordVariable>" in xml


def test_posix_command_exports_platform_and_runs_ios_entry() -> None:
    """验证 macOS/Linux 命令使用 POSIX 语法且正确引用 Python 路径。"""
    python_path = "/Users/example/Python 3/bin/python3"
    command = JOB_SETUP.build_command(python_path, "ios", "ios", "posix")

    assert "chcp" not in command.lower()
    assert "export RES_PLATFORM=ios" in command
    assert (
        shlex.quote(python_path) + " " + JOB_SETUP.MOBILE_RELEASE_ENTRY_SCRIPT
        in command
    )
    assert JOB_SETUP.POSIX_SUBMODULE_COMMAND in command
    assert "url.git@github.com:.insteadOf=https://github.com/" in command
    assert ".insteadOf=git@github.com:" not in command


def test_windows_command_keeps_batch_syntax() -> None:
    """验证 Windows 控制器继续生成批处理命令并保留平台环境变量。"""
    command = JOB_SETUP.build_command(
        "C:/Python310/python.exe", "android", "android", "windows"
    )

    assert command.startswith("chcp 65001 >nul\r\n")
    assert 'set "PYTHON_EXE=C:/Python310/python.exe"' in command
    assert 'set "RES_PLATFORM=android"' in command
    assert '"%PYTHON_EXE%" ' + JOB_SETUP.MOBILE_RELEASE_ENTRY_SCRIPT in command
    assert "export " not in command


def test_ios_package_job_uses_shell_macos_node_and_debug_parameters() -> None:
    """验证 iOS 打包任务锁定 macOS 节点、使用 Shell 并提供打包与 Debug 参数。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["ios_pkg"], "/Users/example/python3", "auto", "macos"
    )

    assert "<assignedNode>macos</assignedNode>" in xml
    assert "<canRoam>false</canRoam>" in xml
    assert "<hudson.tasks.Shell>" in xml
    assert "<hudson.tasks.BatchFile>" not in xml
    assert "<name>BUILD_IOS</name>" in xml
    assert "<name>BUILD_DEBUG</name>" in xml
    assert "export RES_PLATFORM=ios" in xml
    assert JOB_SETUP.MOBILE_RELEASE_ENTRY_SCRIPT in xml
    assert "<artifacts>jenkins_artifacts/ios/**, log/**</artifacts>" in xml
    assert "out/ios/**/*.ipa" not in xml


def test_ios_package_job_hides_resource_inputs_and_empty_baseline_default_off() -> None:
    """iOS 打包页面不要求手填资源身份，空逻辑基线测试默认关闭。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["ios_pkg"], "/Users/example/python3", "auto", "macos"
    )

    assert "<name>HOTUPDATE_TEST_EMPTY_BASELINE</name>" in xml
    for parameter_name in ("RESOURCE_COMMIT", "RESOURCE_VERSION", "HOTUPDATE_ENTRY_URL"):
        assert f"<name>{parameter_name}</name>" not in xml
    assert "<hudson.model.StringParameterDefinition>" not in xml
    empty_baseline_start = xml.index("<name>HOTUPDATE_TEST_EMPTY_BASELINE</name>")
    empty_baseline_end = xml.index("</hudson.model.BooleanParameterDefinition>", empty_baseline_start)
    assert "<defaultValue>false</defaultValue>" in xml[empty_baseline_start:empty_baseline_end]


def test_ios_signed_job_exports_apple_signing_environment() -> None:
    """验证签名 iOS 任务把 Team ID 和签名模式写入 Jenkins Shell 步骤。"""
    command = JOB_SETUP.build_command(
        "/usr/bin/python3",
        "ios",
        "ios",
        "posix",
        {
            "IOS_SIGNING_MODE": "signed",
            "IOS_TEAM_ID": "K4SC7QF5AD",
            "IOS_EXPORT_METHOD": "development",
        },
    )
    assert "export IOS_SIGNING_MODE=signed" in command
    assert "export IOS_TEAM_ID=K4SC7QF5AD" in command
    assert "export IOS_EXPORT_METHOD=development" in command
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["ios_pkg"],
        "/usr/bin/python3",
        "posix",
        "macos",
        JOB_SETUP.TEMPLATE_REPO,
        {"IOS_SIGNING_MODE": "signed", "IOS_TEAM_ID": "K4SC7QF5AD"},
    )
    assert "export IOS_SIGNING_MODE=signed" in xml


def test_android_package_job_uses_posix_shell_without_macos_node_restriction() -> None:
    """验证在 macOS 部署时 Android 任务使用 Shell，但不被错误限制到 iOS 节点配置。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["android_pkg"], "/Users/example/python3", "posix", "macos"
    )

    assert "<assignedNode>" not in xml
    assert "<canRoam>true</canRoam>" in xml
    assert "<hudson.tasks.Shell>" in xml
    assert "export RES_PLATFORM=android" in xml
    assert JOB_SETUP.MOBILE_RELEASE_ENTRY_SCRIPT in xml


def test_android_package_job_hides_resource_inputs() -> None:
    """Android 打包页面不要求手填资源提交、版本和内网入口地址。"""
    xml = JOB_SETUP.build_job_xml(
        JOB_SETUP.PRESETS["android_pkg"], "C:/Python310/python.exe", "windows", "macos"
    )

    for parameter_name in ("RESOURCE_COMMIT", "RESOURCE_VERSION", "HOTUPDATE_ENTRY_URL"):
        assert f"<name>{parameter_name}</name>" not in xml
    assert "<name>BUILD_ANDROID</name>" in xml
    assert "<name>BUILD_DEBUG</name>" in xml
    assert "<hudson.model.StringParameterDefinition>" not in xml


def test_runner_selection_respects_fixed_platforms() -> None:
    """验证 Windows 任务始终用批处理、iOS 始终用 Shell、Android 随宿主系统选择。"""
    assert JOB_SETUP.resolve_runner(JOB_SETUP.PRESETS["windows"], "auto") == "windows"
    assert JOB_SETUP.resolve_runner(JOB_SETUP.PRESETS["ios_pkg"], "auto") == "posix"
    expected_android_runner = "windows" if os.name == "nt" else "posix"
    assert JOB_SETUP.resolve_runner(JOB_SETUP.PRESETS["android_pkg"], "auto") == expected_android_runner


def test_ios_view_xml_lists_all_ios_jobs() -> None:
    """验证生成的 iOS 视图配置包含全部 iOS 任务名称。"""
    xml = JOB_SETUP.build_view_xml("iOS", JOB_SETUP.VIEWS["iOS"])

    for job_name in JOB_SETUP.VIEWS["iOS"]:
        assert f"<string>{job_name}</string>" in xml


def test_platform_toml_contains_android_and_ios_mobile_audio_settings() -> None:
    """验证 Android 与 iOS 平台复用移动 FMOD 银行并指向各自独立资源目录。"""
    platforms = PLATFORM_CONFIG.load_platforms()

    assert platforms["android"]["resource_dir"] == "BuildRes_android"
    assert platforms["ios"]["resource_dir"] == "BuildRes_ios"
    assert platforms["android"]["audio_source"] == "client/art/fmod/default/Build/Mobile"
    assert platforms["ios"]["audio_source"] == "client/art/fmod/default/Build/Mobile"


def test_platform_toml_contains_independent_webgl_resource_settings() -> None:
    """微信 WebGL 资源使用独立仓库和目录，不复用移动端资源。"""
    platforms = PLATFORM_CONFIG.load_platforms()
    webgl = platforms["webgl"]

    assert webgl["label"] == "微信小游戏"
    assert webgl["resource_repo"].endswith("spacetime_game_template_res_wechat.git")
    assert webgl["resource_dir"] == "BuildRes_wechat"
    assert webgl["audio_source"] == "client/art/fmod/default/Build/Web"
    assert webgl["build_target"] == "WebGL"
    assert webgl["appid"] == "wx80c263e85f4203e4"
    assert webgl["upload_job"] == "spacetime_template_WeChat_Res_Upload"
    assert webgl["cos_file_list_base_url"].endswith("/wechat")
    assert webgl["cdn_repo"].endswith("spacetime_game_template_res_cdn.git")
    assert webgl["publish_state_repo"].endswith(
        "spacetime_game_template_res_publish_state.git"
    )


def test_platform_toml_contains_mobile_hotupdate_repository_settings() -> None:
    """验证 Android、iOS 先写私有 GitHub 仓库、再写 COS 并配置多本地入口。"""
    platforms = PLATFORM_CONFIG.load_platforms()

    for platform in ("android", "ios"):
        settings = platforms[platform]
        assert settings["cdn_repo"] == (
            "https://github.com/xieliujian/spacetime_game_template_res_cdn.git"
        )
        assert settings["publish_state_repo"] == (
            "https://github.com/xieliujian/spacetime_game_template_res_publish_state.git"
        )
        assert settings["hotupdate_branch"] == "main"
        assert settings["upload_job"].endswith("_Res_Upload")
        assert settings["upload_job"] == JOB_SETUP.PRESETS[f"{platform}_upload"]["job"]
        assert settings["hotupdate_entry_url"] == (
            f"http://192.168.199.180:8090/hotupdate/{platform}/entry.json"
        )
        assert "192.168.5.62:8090" in settings["hotupdate_local_entry_urls"]
        assert settings["cos_bucket"] == "spacetime-game-template-res-cdn-1251962014"
        assert settings["cos_region"] == "ap-shanghai"
        assert settings["cos_file_list_base_url"].endswith(f"/{platform}")
    assert "upload_job" not in platforms["windows"]


def test_remote_url_for_host_selects_ssh_only_on_posix() -> None:
    """验证非 Windows 宿主把 GitHub HTTPS 仓库地址转为 SSH，Windows 保持 HTTPS。"""
    https_url = "https://github.com/xieliujian/example.git"
    expected = "git@github.com:xieliujian/example.git" if os.name != "nt" else https_url

    assert PLATFORM_CONFIG.remote_url_for_host(https_url) == expected
