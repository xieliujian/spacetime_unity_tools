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
import sys
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape

BASE_URL = "http://127.0.0.1:8080"
TEMPLATE_REPO = "https://github.com/xieliujian/spacetime_game_template.git"
DEFAULT_PYTHON = "C:/Users/xieliujian/AppData/Local/Programs/Python/Python310/python.exe"
ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_res.py"
WINDOWS_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_package_win.py"
ANDROID_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_package_android.py"
AUDIO_ENTRY_SCRIPT = "src/client/spacetime_unity_tools/spacetime_unity_tool_build/jenkins/run_audio.py"

PRESETS = {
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
    "android_pkg": {
        "job": "spacetime_template_Android_Pkg",
        "description": "Android 包：构建 APK 到工作区 out/android，只在 Jenkins 归档。",
        "parameter": ("BUILD_ANDROID", "打 Android 包"),
        "has_debug_parameter": True,
        "artifacts": "out/android/*.apk, log/**",
        "kind": "android",
        "platform": "android",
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
        "spacetime_template_Android_Pkg",
    ),
    "Windows": (
        "spacetime_template_Windows_Res_Audio",
        "spacetime_template_Windows_Res_Config",
        "spacetime_template_Windows_Res_Shader",
        "spacetime_template_Windows_Res_UI",
        "spacetime_template_Windows_Pkg",
    ),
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

ENTRY_SCRIPTS = {
    "resource": ENTRY_SCRIPT,
    "audio": AUDIO_ENTRY_SCRIPT,
    "windows": WINDOWS_ENTRY_SCRIPT,
    "android": ANDROID_ENTRY_SCRIPT,
}


def build_command(python: str, kind: str = "resource", platform: str = "windows") -> str:
    """生成构建步骤命令：更新子模块后执行对应打包入口。"""
    lines = [
        "chcp 65001 >nul",
        'set "PYTHON_EXE=' + python + '"',
    ]
    needs_platform_env = platform != "windows"
    if needs_platform_env:
        lines.append('set "RES_PLATFORM=' + platform + '"')

    lines.append(SUBMODULE_COMMAND)
    entry_script = ENTRY_SCRIPTS[kind]
    lines.append('"%PYTHON_EXE%" ' + entry_script)
    return (chr(13) + chr(10)).join(lines) + chr(13) + chr(10)


def build_boolean_parameter_xml(name: str, description: str, default_value: bool = True) -> str:
    """生成一个默认勾选的 Jenkins 布尔参数。"""
    default_text = "true" if default_value else "false"
    parameter_xml = f"""        <hudson.model.BooleanParameterDefinition>
          <name>{escape(name)}</name>
          <description>{escape(description)}</description>
          <defaultValue>{default_text}</defaultValue>
        </hudson.model.BooleanParameterDefinition>"""
    return parameter_xml


def build_parameter_definitions(preset: dict[str, object]) -> str:
    """生成任务参数定义，平台包任务额外提供默认开启的 Debug 开关。"""
    parameter_name, parameter_description = preset["parameter"]
    parameter_xmls = [build_boolean_parameter_xml(parameter_name, parameter_description)]
    has_debug_parameter = preset.get("has_debug_parameter", False)
    if has_debug_parameter:
        parameter_xmls.append(build_boolean_parameter_xml("BUILD_DEBUG", "启用 Debug 构建"))

    parameter_definitions = "\n".join(parameter_xmls)
    return parameter_definitions


def build_job_xml(preset: dict[str, object], python: str) -> str:
    """生成单个 Freestyle 任务的 config.xml。"""
    parameter_definitions = build_parameter_definitions(preset)
    build_kind = preset.get("kind", "resource")
    build_platform = preset.get("platform", "windows")
    return f"""<?xml version='1.1' encoding='UTF-8'?>
<project>
  <description>{escape(preset["description"])}</description>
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
        <url>{escape(TEMPLATE_REPO)}</url>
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
  <canRoam>true</canRoam>
  <disabled>false</disabled>
  <blockBuildWhenDownstreamBuilding>false</blockBuildWhenDownstreamBuilding>
  <blockBuildWhenUpstreamBuilding>false</blockBuildWhenUpstreamBuilding>
  <triggers/>
  <concurrentBuild>false</concurrentBuild>
  <builders>
    <hudson.tasks.BatchFile>
      <command>{escape(build_command(python, build_kind, build_platform))}</command>
      <configuredLocalRules/>
    </hudson.tasks.BatchFile>
  </builders>
  <publishers>
    <hudson.tasks.ArtifactArchiver>
      <artifacts>{escape(preset["artifacts"])}</artifacts>
      <allowEmptyArchive>true</allowEmptyArchive>
      <onlyIfSuccessful>false</onlyIfSuccessful>
      <fingerprint>false</fingerprint>
      <defaultExcludes>true</defaultExcludes>
      <caseSensitive>true</caseSensitive>
      <followSymlinks>true</followSymlinks>
    </hudson.tasks.ArtifactArchiver>
{DESCRIPTION_PUBLISHERS}  </publishers>
  <buildWrappers/>
</project>
"""


def _csrf_headers(base: str, user: str, token: str) -> dict[str, str]:
    """取 crumb 并封装成请求头。"""
    _request(base + "/", user, token)
    payload = json.loads(_request(base + "/crumbIssuer/api/json", user, token).decode("utf-8"))
    return {payload["crumbRequestField"]: payload["crumb"]}


def apply_job(base: str, preset: dict[str, object], python: str, user: str, token: str) -> str:
    """写入任务配置，更新失败时先删后建。"""
    job = preset["job"]
    headers = _csrf_headers(base, user, token)
    xml = build_job_xml(preset, python).encode("utf-8")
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


def apply_views(base: str, user: str, token: str) -> int:
    """按平台创建或更新视图标签页。"""
    for name in VIEWS:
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
    parser.add_argument("--url", default=BASE_URL, help="Jenkins 地址")
    parser.add_argument("--python", default=DEFAULT_PYTHON, help="构建步骤使用的 Python 路径")
    parser.add_argument("--user", default="", help="Jenkins 用户名，关闭安全校验时留空")
    parser.add_argument("--token", default="", help="Jenkins API Token，关闭安全校验时留空")
    parser.add_argument("--views-only", action="store_true", help="只创建或更新 Android/Windows 视图标签页")
    args = parser.parse_args(argv)

    base = args.url.rstrip("/")
    if args.views_only:
        view_result = apply_views(base, args.user, args.token)
        if view_result != 0:
            return view_result
        print(f"[job_setup] 完成：{base}")
        return 0

    names = list(PRESETS) if args.preset == "all" else [args.preset]
    for name in names:
        preset = PRESETS[name]
        try:
            state = apply_job(base, preset, args.python, args.user, args.token)
        except urllib.error.HTTPError as error:
            print(f"[job_setup] {preset['job']} 失败：HTTP {error.code}", file=sys.stderr)
            return 1
        print(f"[job_setup] {preset['job']} {state}")

    view_result = apply_views(base, args.user, args.token)
    if view_result != 0:
        return view_result

    print(f"[job_setup] 完成：{base}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

