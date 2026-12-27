"""一键创建或更新 Jenkins 资源打包任务与平台视图标签页。

在模板仓库已检出的机器上执行：

    python spacetime_unity_tool_build/jenkins/job_setup.py --preset all

本机 Jenkins 关闭安全校验时不需要账号；恢复登录后补 --user 与 --token。
"""

from __future__ import annotations

import argparse
import base64
import http.cookiejar
import json
import os
import shlex
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import cast
from xml.sax.saxutils import escape

BASE_URL = "http://127.0.0.1:8080"
TEMPLATE_REPO = "https://github.com/xieliujian/spacetime_game_template.git"
DEFAULT_PYTHON = (
    "C:/Users/xieliujian/AppData/Local/Programs/Python/Python310/python.exe"
    if os.name == "nt"
    else sys.executable
)
ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_res.py"
WINDOWS_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_package_win.py"
ANDROID_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_package_android.py"
IOS_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_package_ios.py"
MOBILE_RELEASE_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/package_release.py"
AUDIO_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_audio.py"
UPLOAD_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_upload_res.py"

PRESETS: dict[str, dict[str, object]] = {
    "config": {
        "job": "spacetime_template_Windows_Res_Config",
        "description": "配置打包：勾选 BUILD_CONFIG 后打配表并提交资源仓库。",
        "parameter": ("BUILD_CONFIG", "打包配表"),
        "artifacts": "BuildRes/config/**",
    },
    "shader": {
        "job": "spacetime_template_Windows_Res_Shader",
        "description": "Shader 打包：勾选 BUILD_SHADER 后运行 Unity -BUILD_SHADER 并提交资源仓库。",
        "parameter": ("BUILD_SHADER", "打包 Shader"),
        "artifacts": "BuildRes/depend/**, BuildRes/*.txt, log/**",
    },
    "ui": {
        "job": "spacetime_template_Windows_Res_UI",
        "description": "UI 打包：勾选 BUILD_UI 后运行 Unity -BUILD_UI 并提交资源仓库。",
        "parameter": ("BUILD_UI", "打包 UI"),
        "artifacts": "BuildRes/ui/**, log/**",
    },
    "character": {
        "job": "spacetime_template_Windows_Res_Character",
        "description": "角色打包：勾选 BUILD_CHARACTER 后先导出 zout 程序资源，再运行 Unity -BUILD_CHARACTER 并提交资源仓库。",
        "parameter": ("BUILD_CHARACTER", "打包角色"),
        "artifacts": "BuildRes/character/**, BuildRes/assetbundledb_character.txt, log/**",
    },
    "windows": {
        "job": "spacetime_template_Windows_Pkg",
        "description": "Windows 独立包：更新模板子模块并构建玩家到独立发布仓库的 bin。",
        "parameter": ("BUILD_WINDOWS", "打 Windows 包"),
        "has_debug_parameter": True,
        "artifacts": "publish/client/default/bin/**, src/log/**",
        "kind": "windows",
    },
    "audio": {
        "job": "spacetime_template_Windows_Res_Audio",
        "description": "音效打包：勾选 BUILD_AUDIO 后把 FMOD 银行同步到资源仓库并提交。",
        "parameter": ("BUILD_AUDIO", "打包音效"),
        "artifacts": "BuildRes/audio/**, log/**",
        "kind": "audio",
    },
    "android_config": {
        "job": "spacetime_template_Android_Res_Config",
        "description": "Android 配置打包：勾选 BUILD_CONFIG 后打配表并提交 Android 资源仓库。",
        "parameter": ("BUILD_CONFIG", "打包配表"),
        "artifacts": "BuildRes_android/config/**",
        "platform": "android",
    },
    "android_shader": {
        "job": "spacetime_template_Android_Res_Shader",
        "description": "Android Shader 打包：切到 Android 目标编译 Shader 变体并提交 Android 资源仓库。",
        "parameter": ("BUILD_SHADER", "打包 Shader"),
        "artifacts": "BuildRes_android/depend/**, BuildRes_android/*.txt, log/**",
        "platform": "android",
    },
    "android_ui": {
        "job": "spacetime_template_Android_Res_UI",
        "description": "Android UI 打包：切到 Android 目标打 UI bundle 并提交 Android 资源仓库。",
        "parameter": ("BUILD_UI", "打包 UI"),
        "artifacts": "BuildRes_android/ui/**, log/**",
        "platform": "android",
    },
    "android_audio": {
        "job": "spacetime_template_Android_Res_Audio",
        "description": "Android 音效打包：把 Build/Android 下的 FMOD 银行同步到 Android 资源仓库。",
        "parameter": ("BUILD_AUDIO", "打包音效"),
        "artifacts": "BuildRes_android/audio/**, log/**",
        "kind": "audio",
        "platform": "android",
    },
    "android_upload": {
        "job": "spacetime_template_Android_Res_Upload",
        "description": "Android 资源上传：按固定 BuildRes 提交发布完整 CDN 版本并回读确认。",
        "string_parameters": (
            ("PLATFORM", "发布平台，必须是 android", "android"),
            ("RESOURCE_COMMIT", "本次发布的完整 BuildRes Git 提交 SHA", ""),
            ("SOURCE_JOB", "自动上传来源资源任务，手动上传留空", ""),
            ("SOURCE_BUILD_NO", "自动上传来源构建号，手动上传留空", ""),
        ),
        "artifacts": "log/**",
        "kind": "upload",
        "platform": "android",
    },
    "android_pkg": {
        "job": "spacetime_template_Android_Pkg",
        "description": "Android 包：构建 APK 到工作区 out/android，只在 Jenkins 归档。",
        "parameter": ("BUILD_ANDROID", "打 Android 包"),
        "has_debug_parameter": True,
        "artifacts": "out/android/*.apk, log/**",
        "kind": "android",
        "platform": "android",
    },
    "ios_config": {
        "job": "spacetime_template_iOS_Res_Config",
        "description": "iOS 配置打包：勾选 BUILD_CONFIG 后打配表并提交 iOS 资源仓库。",
        "parameter": ("BUILD_CONFIG", "打包配表"),
        "artifacts": "BuildRes_ios/config/**",
        "platform": "ios",
    },
    "ios_shader": {
        "job": "spacetime_template_iOS_Res_Shader",
        "description": "iOS Shader 打包：切到 iOS 目标编译 Shader 变体并提交 iOS 资源仓库。",
        "parameter": ("BUILD_SHADER", "打包 Shader"),
        "artifacts": "BuildRes_ios/depend/**, BuildRes_ios/*.txt, log/**",
        "platform": "ios",
    },
    "ios_ui": {
        "job": "spacetime_template_iOS_Res_UI",
        "description": "iOS UI 打包：切到 iOS 目标打 UI bundle 并提交 iOS 资源仓库。",
        "parameter": ("BUILD_UI", "打包 UI"),
        "artifacts": "BuildRes_ios/ui/**, log/**",
        "platform": "ios",
    },
    "ios_audio": {
        "job": "spacetime_template_iOS_Res_Audio",
        "description": "iOS 音效打包：把移动平台 FMOD 银行同步到 iOS 资源仓库。",
        "parameter": ("BUILD_AUDIO", "打包音效"),
        "artifacts": "BuildRes_ios/audio/**, log/**",
        "kind": "audio",
        "platform": "ios",
    },
    "ios_upload": {
        "job": "spacetime_template_iOS_Res_Upload",
        "description": "iOS 资源上传：按固定 BuildRes 提交发布完整 CDN 版本并回读确认。",
        "string_parameters": (
            ("PLATFORM", "发布平台，必须是 ios", "ios"),
            ("RESOURCE_COMMIT", "本次发布的完整 BuildRes Git 提交 SHA", ""),
            ("SOURCE_JOB", "自动上传来源资源任务，手动上传留空", ""),
            ("SOURCE_BUILD_NO", "自动上传来源构建号，手动上传留空", ""),
        ),
        "artifacts": "log/**",
        "kind": "upload",
        "platform": "ios",
    },
    "ios_pkg": {
        "job": "spacetime_template_iOS_Pkg",
        "description": "iOS 包：在 macOS 节点导出 Xcode 工程并生成 IPA，自动发布到本机下载站。",
        "parameter": ("BUILD_IOS", "打 iOS 包"),
        "has_debug_parameter": True,
        "boolean_parameters": (
            (
                "HOTUPDATE_TEST_EMPTY_BASELINE",
                "空逻辑基线（仅 Debug，测试完整下载）",
                False,
            ),
        ),
        "artifacts": "jenkins_artifacts/ios/**, log/**",
        "kind": "ios",
        "platform": "ios",
    },
    "wechat_audio": {
        "job": "spacetime_template_WeChat_Res_Audio",
        "description": "微信小游戏音效打包：把 Build/Web 下的 FMOD 银行同步到独立微信资源仓库。",
        "parameter": ("BUILD_AUDIO", "打包音效"),
        "artifacts": "BuildRes_wechat/audio/**, log/**",
        "kind": "audio",
        "platform": "webgl",
    },
    "wechat_config": {
        "job": "spacetime_template_WeChat_Res_Config",
        "description": "微信小游戏配置打包：按 WebGL 目标打配表并提交独立微信资源仓库。",
        "parameter": ("BUILD_CONFIG", "打包配表"),
        "artifacts": "BuildRes_wechat/config/**",
        "platform": "webgl",
    },
    "wechat_shader": {
        "job": "spacetime_template_WeChat_Res_Shader",
        "description": "微信小游戏 Shader 打包：按 WebGL 目标编译 Shader 变体并提交独立微信资源仓库。",
        "parameter": ("BUILD_SHADER", "打包 Shader"),
        "artifacts": "BuildRes_wechat/depend/**, BuildRes_wechat/*.txt, log/**",
        "platform": "webgl",
    },
    "wechat_ui": {
        "job": "spacetime_template_WeChat_Res_UI",
        "description": "微信小游戏 UI 打包：按 WebGL 目标打 UI Bundle 并提交独立微信资源仓库。",
        "parameter": ("BUILD_UI", "打包 UI"),
        "artifacts": "BuildRes_wechat/ui/**, log/**",
        "platform": "webgl",
    },
    "wechat_upload": {
        "job": "spacetime_template_WeChat_Res_Upload",
        "description": "微信资源上传：按固定 WebGL 资源提交生成差异版本，发布到 Git CDN 与公网 COS。",
        "string_parameters": (
            ("PLATFORM", "发布平台，必须是 webgl", "webgl"),
            ("RESOURCE_COMMIT", "本次发布的完整 WebGL 资源提交 SHA", ""),
            ("SOURCE_JOB", "自动上传来源资源任务，手动上传留空", ""),
            ("SOURCE_BUILD_NO", "自动上传来源构建号，手动上传留空", ""),
        ),
        "artifacts": "log/**",
        "kind": "upload",
        "platform": "webgl",
    },
    "wechat_pkg": {
        "job": "spacetime_template_WeChat_Pkg",
        "description": "微信小游戏包：固定已发布资源构建 WebGL，经转换 SDK 导出 minigame、校验归档并上传微信开发版。",
        "parameter": ("BUILD_WECHAT", "打微信小游戏包"),
        "has_debug_parameter": True,
        "boolean_parameters": (
            ("UPLOAD_WECHAT", "构建成功后上传微信开发版", True),
        ),
        "artifacts": "out/wechat/minigame/**, out/wechat/pkg_info.json, log/**",
        "kind": "wechat",
        "platform": "webgl",
    },
}

DESCRIPTION_PUBLISHERS = """    <hudson.plugins.descriptionsetter.DescriptionSetterPublisher>
      <regexp>\\[结果\\] (.*)</regexp>
      <description>\\1</description>
      <regexpForFailed>\\[结果\\] (.*)</regexpForFailed>
      <descriptionForFailed>\\1</descriptionForFailed>
      <appendMode>false</appendMode>
    </hudson.plugins.descriptionsetter.DescriptionSetterPublisher>
    <hudson.plugins.descriptionsetter.DescriptionSetterPublisher>
      <regexp>__never__</regexp>
      <description></description>
      <regexpForFailed>Failed to connect to github.*port 443|Could not connect to server|unable to access .*github\\.com</regexpForFailed>
      <descriptionForFailed>失败：拉取模板仓库超时（GitHub 443 无法连接），请重跑</descriptionForFailed>
      <appendMode>false</appendMode>
    </hudson.plugins.descriptionsetter.DescriptionSetterPublisher>
"""

VIEWS = {
    "Android": (
        "spacetime_template_Android_Res_Audio",
        "spacetime_template_Android_Res_Config",
        "spacetime_template_Android_Res_Shader",
        "spacetime_template_Android_Res_UI",
        "spacetime_template_Android_Res_Upload",
        "spacetime_template_Android_Pkg",
    ),
    "iOS": (
        "spacetime_template_iOS_Res_Audio",
        "spacetime_template_iOS_Res_Config",
        "spacetime_template_iOS_Res_Shader",
        "spacetime_template_iOS_Res_UI",
        "spacetime_template_iOS_Res_Upload",
        "spacetime_template_iOS_Pkg",
    ),
    "WeChat": (
        "spacetime_template_WeChat_Res_Audio",
        "spacetime_template_WeChat_Res_Config",
        "spacetime_template_WeChat_Res_Shader",
        "spacetime_template_WeChat_Res_UI",
        "spacetime_template_WeChat_Res_Upload",
        "spacetime_template_WeChat_Pkg",
    ),
}

VIEW_PLATFORMS = {
    "Android": "android",
    "iOS": "ios",
    "WeChat": "webgl",
}

# 已下线的视图：重建 all 或对应平台视图时从 Jenkins 删除
REMOVED_VIEWS = {
    "Windows": "windows",
}

VIEW_COLUMNS = (
    "hudson.views.StatusColumn",
    "hudson.views.WeatherColumn",
    "hudson.views.JobColumn",
    "hudson.views.LastSuccessColumn",
    "hudson.views.LastFailureColumn",
    "hudson.views.LastDurationColumn",
    "hudson.views.BuildButtonColumn",
)

_OPENER = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
)


def _request(
    url: str,
    user: str,
    token: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> bytes:
    """发送请求，会话 Cookie 由全局 opener 复用。"""
    request = urllib.request.Request(url, data=data, method=method)
    if user and token:
        credentials = base64.b64encode(f"{user}:{token}".encode("utf-8")).decode("ascii")
        request.add_header("Authorization", "Basic " + credentials)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with _OPENER.open(request, timeout=30) as response:
        return response.read()


SUBMODULE_COMMAND = (
    "git -C src -c url.https://github.com/.insteadOf=git@github.com: submodule update --init --force --recursive "
    "client/spacetime_unity_tools client/spacetime_unity_packages"
)
POSIX_SUBMODULE_COMMAND = (
    "git -C src -c url.git@github.com:.insteadOf=https://github.com/ submodule update --init --force --recursive "
    "client/spacetime_unity_tools client/spacetime_unity_packages"
)

ENTRY_SCRIPTS = {
    "resource": ENTRY_SCRIPT,
    "audio": AUDIO_ENTRY_SCRIPT,
    "windows": WINDOWS_ENTRY_SCRIPT,
    "android": MOBILE_RELEASE_ENTRY_SCRIPT,
    "ios": MOBILE_RELEASE_ENTRY_SCRIPT,
    "wechat": MOBILE_RELEASE_ENTRY_SCRIPT,
    "upload": UPLOAD_ENTRY_SCRIPT,
}


def build_command(
    python: str,
    kind: str = "resource",
    platform: str = "windows",
    runner: str = "windows",
    extra_env: dict[str, str] | None = None,
) -> str:
    """生成构建步骤命令：更新子模块后执行对应打包入口。"""
    entry_script = ENTRY_SCRIPTS[kind]
    if runner == "posix":
        posix_lines: list[str] = []
        if platform != "windows":
            posix_lines.append("export RES_PLATFORM=" + shlex.quote(platform))
        for key in sorted(extra_env or {}):
            value = (extra_env or {})[key]
            posix_lines.append("export " + key + "=" + shlex.quote(value))
        posix_lines.append("export PYTHONUTF8=1")
        posix_lines.append(POSIX_SUBMODULE_COMMAND)
        posix_lines.append(shlex.quote(python) + " " + entry_script)
        return "\n".join(posix_lines) + "\n"

    lines = [
        "chcp 65001 >nul",
        'set "PYTHON_EXE=' + python + '"',
    ]
    needs_platform_env = platform != "windows"
    if needs_platform_env:
        lines.append('set "RES_PLATFORM=' + platform + '"')
    for key in sorted(extra_env or {}):
        value = (extra_env or {})[key]
        lines.append('set "' + key + "=" + value + '"')

    lines.append(SUBMODULE_COMMAND)
    lines.append('"%PYTHON_EXE%" ' + entry_script)
    return (chr(13) + chr(10)).join(lines) + chr(13) + chr(10)


def resolve_runner(preset: dict[str, object], requested_runner: str = "auto") -> str:
    """按显式参数和平台选择 Windows 批处理或 POSIX Shell。"""
    is_explicit = requested_runner != "auto"
    if is_explicit:
        return requested_runner

    # Upload 只执行 Python 与 Git，跟随控制器系统选择外壳，不依赖 iOS 构建节点。
    if preset.get("kind") == "upload":
        return "windows" if os.name == "nt" else "posix"

    platform = str(preset.get("platform", "windows"))
    if platform == "windows":
        return "windows"
    if platform == "ios":
        return "posix"
    # Android 在 Windows 控制器使用批处理，在 macOS/Linux 控制器使用 Shell。
    if os.name == "nt":
        return "windows"
    return "posix"


def select_presets(platform: str = "all") -> list[str]:
    """按平台过滤任务预设，all 返回全部任务。"""
    if platform == "all":
        if os.name != "nt":
            return [
                name
                for name, preset in PRESETS.items()
                if str(preset.get("platform", "windows")) != "windows"
            ]
        return list(PRESETS)
    return [
        name
        for name, preset in PRESETS.items()
        if str(preset.get("platform", "windows")) == platform
    ]


def build_boolean_parameter_xml(name: str, description: str, default_value: bool = True) -> str:
    """生成一个带指定默认值的 Jenkins 布尔参数。"""
    default_text = "true" if default_value else "false"
    parameter_xml = f"""        <hudson.model.BooleanParameterDefinition>
          <name>{escape(name)}</name>
          <description>{escape(description)}</description>
          <defaultValue>{default_text}</defaultValue>
        </hudson.model.BooleanParameterDefinition>"""
    return parameter_xml


def build_string_parameter_xml(name: str, description: str, default_value: str) -> str:
    """生成一个保留空字符串默认值的 Jenkins 文本参数。"""
    parameter_xml = f"""        <hudson.model.StringParameterDefinition>
          <name>{escape(name)}</name>
          <description>{escape(description)}</description>
          <defaultValue>{escape(default_value)}</defaultValue>
          <trim>true</trim>
        </hudson.model.StringParameterDefinition>"""
    return parameter_xml


def build_parameter_definitions(preset: dict[str, object]) -> str:
    """生成布尔或 Upload 文本参数定义。"""
    string_parameter_xmls: list[str] = []
    raw_string_parameters = preset.get("string_parameters")
    if isinstance(raw_string_parameters, tuple):
        string_parameters = cast(tuple[tuple[str, str, str], ...], raw_string_parameters)
        for item in string_parameters:
            name, description, default_value = item
            string_parameter_xmls.append(
                build_string_parameter_xml(name, description, default_value)
            )

    parameter_xmls: list[str] = []
    raw_parameter = preset.get("parameter")
    if isinstance(raw_parameter, tuple):
        parameter_spec = cast(tuple[str, str], raw_parameter)
        parameter_name, parameter_description = parameter_spec
        parameter_xmls.append(build_boolean_parameter_xml(parameter_name, parameter_description))
    has_debug_parameter = preset.get("has_debug_parameter", False)
    if has_debug_parameter:
        parameter_xmls.append(build_boolean_parameter_xml("BUILD_DEBUG", "启用 Debug 构建"))
    raw_boolean_parameters = preset.get("boolean_parameters")
    if isinstance(raw_boolean_parameters, tuple):
        boolean_parameters = cast(
            tuple[tuple[str, str, bool], ...], raw_boolean_parameters
        )
        for name, description, default_value in boolean_parameters:
            parameter_xmls.append(
                build_boolean_parameter_xml(name, description, default_value)
            )
    parameter_xmls.extend(string_parameter_xmls)

    parameter_definitions = "\n".join(parameter_xmls)
    return parameter_definitions


def build_job_xml(
    preset: dict[str, object],
    python: str,
    runner: str = "auto",
    ios_node: str = "macos",
    template_repo: str = TEMPLATE_REPO,
    extra_env: dict[str, str] | None = None,
    jenkins_credential_id: str = "",
) -> str:
    """生成单个 Freestyle 任务的 config.xml。"""
    parameter_definitions = build_parameter_definitions(preset)
    build_kind = str(preset.get("kind", "resource"))
    build_platform = str(preset.get("platform", "windows"))
    build_runner = resolve_runner(preset, runner)
    uses_macos_agent = build_platform == "ios" and build_kind != "upload"
    assigned_node_xml = ""
    can_roam = "true"
    if uses_macos_agent:
        assigned_node_xml = f"  <assignedNode>{escape(ios_node)}</assignedNode>\n"
        can_roam = "false"

    command = build_command(
        python, build_kind, str(build_platform), build_runner, extra_env
    )
    if build_runner == "posix":
        builder_xml = f"""    <hudson.tasks.Shell>
      <command>{escape(command)}</command>
    </hudson.tasks.Shell>"""
    else:
        builder_xml = f"""    <hudson.tasks.BatchFile>
      <command>{escape(command)}</command>
      <configuredLocalRules/>
    </hudson.tasks.BatchFile>"""
    build_wrappers_xml = "  <buildWrappers/>"
    if build_kind == "upload" and jenkins_credential_id.strip():
        credential_id = jenkins_credential_id.strip()
        if any(character in credential_id for character in "\r\n\t"):
            raise ValueError("jenkins_credential_id 必须是单行文本")
        build_wrappers_xml = f"""  <buildWrappers>
    <org.jenkinsci.plugins.credentialsbinding.impl.SecretBuildWrapper>
      <bindings>
        <org.jenkinsci.plugins.credentialsbinding.impl.UsernamePasswordMultiBinding>
          <credentialsId>{escape(credential_id)}</credentialsId>
          <usernameVariable>JENKINS_USER</usernameVariable>
          <passwordVariable>JENKINS_API_TOKEN</passwordVariable>
        </org.jenkinsci.plugins.credentialsbinding.impl.UsernamePasswordMultiBinding>
      </bindings>
    </org.jenkinsci.plugins.credentialsbinding.impl.SecretBuildWrapper>
  </buildWrappers>"""
    return f"""<?xml version='1.1' encoding='UTF-8'?>
<project>
  <description>{escape(str(preset["description"]))}</description>
  <keepDependencies>false</keepDependencies>
  <properties>
    <hudson.model.ParametersDefinitionProperty>
      <parameterDefinitions>
{parameter_definitions}
      </parameterDefinitions>
    </hudson.model.ParametersDefinitionProperty>
  </properties>
  <scm class="hudson.plugins.git.GitSCM" plugin="git">
    <configVersion>2</configVersion>
    <userRemoteConfigs>
      <hudson.plugins.git.UserRemoteConfig>
        <url>{escape(template_repo)}</url>
      </hudson.plugins.git.UserRemoteConfig>
    </userRemoteConfigs>
    <branches>
      <hudson.plugins.git.BranchSpec>
        <name>*/main</name>
      </hudson.plugins.git.BranchSpec>
    </branches>
    <doGenerateSubmoduleConfigurations>false</doGenerateSubmoduleConfigurations>
    <submoduleCfg class="empty-list"/>
    <extensions>
      <hudson.plugins.git.extensions.impl.RelativeTargetDirectory>
        <relativeTargetDir>src</relativeTargetDir>
      </hudson.plugins.git.extensions.impl.RelativeTargetDirectory>
      <extension class="hudson.plugins.git.extensions.impl.SubmoduleOption">
        <disableSubmodules>true</disableSubmodules>
        <recursiveSubmodules>false</recursiveSubmodules>
        <trackingSubmodules>false</trackingSubmodules>
        <parentCredentials>false</parentCredentials>
        <shallow>false</shallow>
      </extension>
    </extensions>
  </scm>
{assigned_node_xml}  <canRoam>{can_roam}</canRoam>
  <disabled>false</disabled>
  <blockBuildWhenDownstreamBuilding>false</blockBuildWhenDownstreamBuilding>
  <blockBuildWhenUpstreamBuilding>false</blockBuildWhenUpstreamBuilding>
  <triggers/>
  <concurrentBuild>false</concurrentBuild>
  <builders>
{builder_xml}
  </builders>
  <publishers>
    <hudson.tasks.ArtifactArchiver>
      <artifacts>{escape(str(preset["artifacts"]))}</artifacts>
      <allowEmptyArchive>true</allowEmptyArchive>
      <onlyIfSuccessful>false</onlyIfSuccessful>
      <fingerprint>false</fingerprint>
      <defaultExcludes>true</defaultExcludes>
      <caseSensitive>true</caseSensitive>
      <followSymlinks>true</followSymlinks>
    </hudson.tasks.ArtifactArchiver>
{DESCRIPTION_PUBLISHERS}  </publishers>
{build_wrappers_xml}
</project>
"""


def _csrf_headers(base: str, user: str, token: str) -> dict[str, str]:
    """取 crumb 并封装成请求头。"""
    _request(base + "/", user, token)
    payload = json.loads(_request(base + "/crumbIssuer/api/json", user, token).decode("utf-8"))
    return {payload["crumbRequestField"]: payload["crumb"]}


def apply_job(
    base: str,
    preset: dict[str, object],
    python: str,
    user: str,
    token: str,
    runner: str = "auto",
    ios_node: str = "macos",
    template_repo: str = TEMPLATE_REPO,
    extra_env: dict[str, str] | None = None,
    jenkins_credential_id: str = "",
) -> str:
    """写入任务配置，更新失败时先删后建。"""
    job = str(preset["job"])
    headers = _csrf_headers(base, user, token)
    xml = build_job_xml(
        preset,
        python,
        runner,
        ios_node,
        template_repo,
        extra_env,
        jenkins_credential_id,
    ).encode("utf-8")
    post_headers = {**headers, "Content-Type": "application/xml; charset=UTF-8"}
    config_url = f"{base}/job/{urllib.parse.quote(job)}/config.xml"

    try:
        _request(config_url, user, token, method="POST", data=xml, headers=post_headers)
        return "已更新"
    except urllib.error.HTTPError as error:
        update_error_code = error.code
        if update_error_code not in (404, 500):
            raise

    try:
        _request(
            f"{base}/job/{urllib.parse.quote(job)}/doDelete",
            user,
            token,
            method="POST",
            headers=headers,
        )
    except urllib.error.HTTPError as error:
        delete_error_code = error.code
        if delete_error_code != 404:
            raise

    _request(
        f"{base}/createItem?name={urllib.parse.quote(job)}",
        user,
        token,
        method="POST",
        data=xml,
        headers=post_headers,
    )
    return "已重建"


def build_view_xml(name: str, job_names: tuple[str, ...]) -> str:
    """生成单个列表视图的 config.xml，只列出属于该视图的任务。"""
    job_lines: list[str] = []
    for job_name in job_names:
        job_lines.append("      <string>" + escape(job_name) + "</string>")
    job_block = chr(10).join(job_lines)

    column_lines: list[str] = []
    for column in VIEW_COLUMNS:
        column_lines.append("    <" + column + "/>")
    column_block = chr(10).join(column_lines)

    xml = f"""<?xml version='1.1' encoding='UTF-8'?>
<hudson.model.ListView>
  <name>{escape(name)}</name>
  <filterExecutors>false</filterExecutors>
  <filterQueue>false</filterQueue>
  <properties class="hudson.model.View$PropertyList"/>
  <jobNames>
    <comparator class="java.lang.String$CaseInsensitiveComparator"/>
{job_block}
  </jobNames>
  <jobFilters/>
  <columns>
{column_block}
  </columns>
  <recurse>false</recurse>
</hudson.model.ListView>
"""
    return xml


def apply_view(base: str, name: str, job_names: tuple[str, ...], user: str, token: str) -> str:
    """创建或更新视图标签页，视图不存在时再走创建接口。"""
    headers = _csrf_headers(base, user, token)
    xml = build_view_xml(name, job_names).encode("utf-8")
    post_headers = {**headers, "Content-Type": "application/xml; charset=UTF-8"}
    quoted_name = urllib.parse.quote(name)

    try:
        _request(
            f"{base}/view/{quoted_name}/config.xml",
            user,
            token,
            method="POST",
            data=xml,
            headers=post_headers,
        )
        return "已更新"
    except urllib.error.HTTPError as error:
        view_error_code = error.code
        if view_error_code != 404:
            raise

    _request(
        f"{base}/createView?name={quoted_name}",
        user,
        token,
        method="POST",
        data=xml,
        headers=post_headers,
    )
    return "已创建"


def delete_view(base: str, name: str, user: str, token: str) -> str:
    """删除已下线视图；视图原本不存在时视为已完成。"""
    headers = _csrf_headers(base, user, token)
    quoted_name = urllib.parse.quote(name)
    try:
        _request(
            f"{base}/view/{quoted_name}/doDelete",
            user,
            token,
            method="POST",
            data=b"",
            headers=headers,
        )
        return "已删除"
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return "不存在"
        raise


def apply_views(base: str, user: str, token: str, platform: str = "all") -> int:
    """按平台创建或更新视图标签页。"""
    for name in REMOVED_VIEWS:
        removed_platform = REMOVED_VIEWS[name]
        if platform != "all" and platform != removed_platform:
            continue
        # Windows 控制器保留 Windows 页签，只有 macOS/Linux 控制器需要移除旧视图
        is_windows_host = os.name == "nt"
        is_windows_view = name == "Windows"
        if is_windows_host and is_windows_view:
            continue
        try:
            state = delete_view(base, name, user, token)
        except urllib.error.HTTPError as error:
            print(f"[job_setup] 删除视图 {name} 失败：HTTP {error.code}", file=sys.stderr)
            return 1
        print(f"[job_setup] 视图 {name} {state}")

    for name in VIEWS:
        if platform != "all" and VIEW_PLATFORMS.get(name) != platform:
            continue
        job_names = VIEWS[name]
        try:
            state = apply_view(base, name, job_names, user, token)
        except urllib.error.HTTPError as error:
            print(f"[job_setup] 视图 {name} 失败：HTTP {error.code}", file=sys.stderr)
            return 1
        print(f"[job_setup] 视图 {name} {state}")

    return 0


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="一键创建或更新 Jenkins 资源打包任务")
    parser.add_argument("--preset", choices=[*PRESETS, "all"], default="all", help="任务预设")
    parser.add_argument(
        "--platform",
        choices=["all", "windows", "android", "ios", "webgl"],
        default="all",
        help="只部署指定平台的任务和视图",
    )
    parser.add_argument(
        "--runner",
        choices=["auto", "windows", "posix"],
        default="auto",
        help="构建步骤外壳：auto 按平台与当前系统选择",
    )
    parser.add_argument("--ios-node", default="macos", help="iOS 任务锁定的 macOS 节点标签")
    parser.add_argument(
        "--ios-signing-mode",
        choices=["unsigned", "signed"],
        default="unsigned",
        help="iOS 包任务签名模式",
    )
    parser.add_argument("--ios-team-id", default="", help="iOS 自动签名 Team ID")
    parser.add_argument("--ios-export-method", default="development", help="iOS IPA 导出方式")
    parser.add_argument("--ios-device-id", default="", help="可选 iOS 真机 UDID")
    parser.add_argument(
        "--jenkins-credential-id",
        default="",
        help="Upload 任务绑定的 Jenkins 用户名密码凭据 ID，本地无校验 Jenkins 可留空",
    )
    parser.add_argument("--template-repo", default=TEMPLATE_REPO, help="Jenkins 源码管理里的模板仓库地址")
    parser.add_argument("--url", default=BASE_URL, help="Jenkins 地址")
    parser.add_argument("--python", default=DEFAULT_PYTHON, help="构建步骤使用的 Python 路径")
    parser.add_argument("--user", default="", help="Jenkins 用户名，关闭安全校验时留空")
    parser.add_argument("--token", default="", help="Jenkins API Token，关闭安全校验时留空")
    parser.add_argument("--views-only", action="store_true", help="只创建或更新当前筛选平台的视图标签页")
    args = parser.parse_args(argv)

    base = args.url.rstrip("/")
    ios_env: dict[str, str] = {}
    if args.ios_signing_mode == "signed":
        if not args.ios_team_id:
            print("[job_setup] --ios-signing-mode signed 需要同时提供 --ios-team-id", file=sys.stderr)
            return 2
        ios_env = {
            "IOS_SIGNING_MODE": "signed",
            "IOS_TEAM_ID": args.ios_team_id,
            "IOS_EXPORT_METHOD": args.ios_export_method,
        }
        if args.ios_device_id:
            ios_env["IOS_DEVICE_ID"] = args.ios_device_id
    if args.views_only:
        view_result = apply_views(base, args.user, args.token, args.platform)
        if view_result != 0:
            return view_result
        print(f"[job_setup] 完成：{base}")
        return 0

    if args.preset == "all":
        names = select_presets(args.platform)
    else:
        names = [args.preset]
        preset_platform = str(PRESETS[args.preset].get("platform", "windows"))
        if args.platform != "all" and preset_platform != args.platform:
            print(
                f"[job_setup] 预设 {args.preset} 属于 {preset_platform}，与 --platform {args.platform} 不一致",
                file=sys.stderr,
            )
            return 1

    for name in names:
        preset = PRESETS[name]
        try:
            state = apply_job(
                base,
                preset,
                args.python,
                args.user,
                args.token,
                args.runner,
                args.ios_node,
                args.template_repo,
                ios_env if str(preset.get("kind", "resource")) == "ios" else None,
                args.jenkins_credential_id if str(preset.get("kind", "resource")) == "upload" else "",
            )
        except urllib.error.HTTPError as error:
            print(f"[job_setup] {preset['job']} 失败：HTTP {error.code}", file=sys.stderr)
            return 1
        print(f"[job_setup] {preset['job']} {state}")

    view_result = apply_views(base, args.user, args.token, args.platform)
    if view_result != 0:
        return view_result

    print(f"[job_setup] 完成：{base}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

