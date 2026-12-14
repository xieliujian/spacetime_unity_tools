"""Jenkins Android 独立包入口：导出 Unity Gradle 工程，再用 gradle 生成 APK。

用法：
    python run_package_android.py

流程与参考工程一致：Unity 只负责导出 Gradle 工程，APK 由 gradlew assembleRelease 产出，
最终拷贝到工作区 out/android/game.apk，由 Jenkins 归档，不提交到任何 Git 仓库。
SDK 渠道由 SDK_CHANNEL 或 BuildConfig.json 的 sdkChannel 指定，缺省为 SDKBase，导出后注入 AAR/Manifest。
签名相关环境变量由 Jenkins 凭据注入，Unity 侧直接读取，四项都提供时才启用自定义签名：
    ANDROID_KEYSTORE_PATH、ANDROID_KEYSTORE_PASS、ANDROID_KEYALIAS_NAME、ANDROID_KEYALIAS_PASS
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

MODULE_DIR = Path(__file__).resolve().parent
BUILD_SRC = MODULE_DIR.parent / "src"
if str(BUILD_SRC) not in sys.path:
    sys.path.insert(0, str(BUILD_SRC))
from package.csc_rsp import debug_define_response_file  # noqa: E402

TEMPLATE_SUBMODULES = (
    "client/spacetime_unity_tools",
    "client/spacetime_unity_packages",
)
UNITY_EXECUTE_METHOD = "ST.Core.PlayerBuilder.BuildAndroid"
DEFAULT_UNITY_EXE = "D:/Program Files/Unity 2022.3.35f1/Editor/Unity.exe"
DEFAULT_GRADLE_EXE = "D:/gradle-7.6.6/bin/gradle.bat"
DEFAULT_JAVA_HOME = "C:/Program Files/Java/jdk-15"
PROJECT_RELATIVE = "out/android/project"
APK_RELATIVE = "out/android/game.apk"
CONFIG_RELATIVE = "client/project/BuildConfig.json"
GRADLE_TASK = "assembleRelease"
APK_NAME_PREFIX = "launcher-release"
LOG_SUFFIX = "_android.log"
LOG_TAIL_LINES = 40
TRUE_VALUES = {"1", "true", "yes", "on"}
BUILD_TARGET = "Android"
DEFAULT_ARCH = "ARM64"
RESOURCE_REPO = "https://github.com/xieliujian/spacetime_game_template_res_android.git"
RESOURCE_DIR_NAME = "Res_android"
STREAMING_RELATIVE = "client/project/Assets/StreamingAssets"
SDK_RELATIVE = "client/project/SDK"
DEFAULT_SDK_CHANNEL = "SDKBase"


def _find_template_root(start: Path) -> Path | None:
    """向上查找模板仓库根目录：同时存在 design/table 与 client/spacetime_unity_tools。"""
    for candidate in (start, *start.parents):
        has_table = (candidate / "design" / "table").is_dir()
        has_tools = (candidate / "client" / "spacetime_unity_tools").is_dir()
        if has_table and has_tools:
            return candidate
    return None


def _report(text: str) -> None:
    """输出 Jenkins 描述行，构建列表会显示这行内容。"""
    print("[结果] " + text, flush=True)


def _run(command: list[str], cwd: Path, extra_env: dict[str, str] | None = None) -> None:
    """执行命令，失败时抛出异常。"""
    print("[run_package_android] " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True, env=extra_env)


def _print_log_tail(log_path: Path) -> None:
    """打印 Unity 日志尾部，便于 Jenkins 控制台定位失败原因。"""
    is_log_exists = log_path.is_file()
    if not is_log_exists:
        return

    content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    start_index = max(0, len(content) - LOG_TAIL_LINES)
    for line in content[start_index:]:
        print(line, flush=True)


def _resolve_android_java_home(unity_exe: Path) -> str:
    """按 Unity OpenJDK、默认 JDK、环境变量 JAVA_HOME 的顺序定位 gradle 用的 JDK。"""
    editor_data = unity_exe.parent / "Data"
    java_home = editor_data / "PlaybackEngines" / "AndroidPlayer" / "OpenJDK"
    is_java_home_exists = java_home.is_dir()
    if is_java_home_exists:
        java_home_text = str(java_home)
        return java_home_text

    # Gradle 7.6 不支持 Java 21，Jenkins 环境里的 JAVA_HOME 不能直接沿用
    default_java = Path(DEFAULT_JAVA_HOME)
    is_default_java_exists = default_java.is_dir()
    if is_default_java_exists:
        default_java_text = str(default_java)
        return default_java_text

    env_java_home = os.environ.get("JAVA_HOME", "").strip()
    return env_java_home


def _resolve_gradle_command(project_dir: Path) -> str:
    """按 gradlew、GRADLE_EXE、默认安装路径、PATH 的顺序解析 gradle 命令。"""
    wrapper = project_dir / "gradlew.bat"
    is_wrapper_exists = wrapper.is_file()
    if is_wrapper_exists:
        wrapper_text = str(wrapper)
        return wrapper_text

    gradle_exe = os.environ.get("GRADLE_EXE", "").strip()
    has_env_gradle = bool(gradle_exe)
    if has_env_gradle:
        return gradle_exe

    # Unity 导出工程不带 gradlew，缺省用本机安装的 gradle
    default_gradle = Path(DEFAULT_GRADLE_EXE)
    is_default_exists = default_gradle.is_file()
    if is_default_exists:
        default_text = str(default_gradle)
        return default_text

    path_gradle = shutil.which("gradle")
    if path_gradle is None:
        return ""

    return path_gradle


def _find_release_apk(project_dir: Path) -> Path | None:
    """在导出的 Gradle 工程里查找 release APK，优先取 launcher 产物。"""
    apk_paths = sorted(project_dir.glob("**/build/outputs/apk/release/*.apk"))
    selected: Path | None = None
    for apk_path in apk_paths:
        is_launcher_apk = apk_path.name.startswith(APK_NAME_PREFIX)
        if is_launcher_apk:
            selected = apk_path
            break

    is_selected_missing = selected is None
    if is_selected_missing and apk_paths:
        selected = apk_paths[0]

    return selected


def _sync_resources(root: Path, work_root: Path) -> None:
    """把 Android 资源仓库同步到工程 StreamingAssets，Unity 会把它打进 APK 的 assets 目录。"""
    resource_dir = work_root / RESOURCE_DIR_NAME
    is_repo_exists = (resource_dir / ".git").exists()
    if is_repo_exists:
        _run(["git", "-C", str(resource_dir), "fetch", "origin", "main"], resource_dir)
        _run(["git", "-C", str(resource_dir), "reset", "--hard", "origin/main"], resource_dir)
    else:
        _run(["git", "clone", "--branch", "main", RESOURCE_REPO, str(resource_dir)], work_root)

    streaming_dir = root / STREAMING_RELATIVE
    streaming_dir.mkdir(parents=True, exist_ok=True)
    for item in resource_dir.iterdir():
        is_git_dir = item.name == ".git"
        if is_git_dir:
            continue

        target = streaming_dir / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)
    print("[run_package_android] 资源已同步到 " + str(streaming_dir), flush=True)


def _read_sdk_channel(config_path: Path) -> str:
    """读取 SDK_CHANNEL、BuildConfig.json 的 sdkChannel，缺省使用 SDKBase。"""
    env_channel = os.environ.get("SDK_CHANNEL", "").strip()
    if env_channel:
        return env_channel
    if not config_path.is_file():
        return DEFAULT_SDK_CHANNEL
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RuntimeError(f"读取 BuildConfig.json 失败: {error}") from error
    if not isinstance(data, dict):
        raise RuntimeError("BuildConfig.json 根节点必须是对象")
    channel = data.get("sdkChannel", DEFAULT_SDK_CHANNEL)
    if not isinstance(channel, str):
        raise RuntimeError("BuildConfig.json 的 sdkChannel 必须是字符串")
    text = channel.strip()
    if not text:
        return DEFAULT_SDK_CHANNEL
    return text


def _inject_sdk(root: Path, project_dir: Path, config_path: Path) -> None:
    """在 Unity 导出 Gradle 工程后、Gradle 构建前注入渠道 SDK。"""
    channel = _read_sdk_channel(config_path)
    androidproj = root / SDK_RELATIVE / channel / "AndroidProj"
    if not androidproj.is_dir():
        if channel == DEFAULT_SDK_CHANNEL:
            print("[run_package_android] SDKBase 未准备，跳过 SDK 注入", flush=True)
            return
        raise RuntimeError(f"SDK 渠道目录不存在: {androidproj}")
    from sdk.native.inject import GradleInjectionRequest, UnityGradleSdkInjector

    result = UnityGradleSdkInjector().inject(
        GradleInjectionRequest(project_dir, androidproj)
    )
    print(
        "[run_package_android] SDK 注入 {0} 个 AAR，changed={1}".format(
            len(result.copied_aars), result.changed
        ),
        flush=True,
    )


def main() -> int:
    """导出 Gradle 工程、执行 gradle 打包并收集 APK。"""
    root = _find_template_root(MODULE_DIR)
    if root is None:
        print(f"[run_package_android] 找不到模板仓库根目录，当前脚本位于 {MODULE_DIR}", file=sys.stderr)
        _report("失败：找不到模板仓库根目录")
        return 1

    flag_value = os.environ.get("BUILD_ANDROID", "true").strip().lower()
    is_enabled = flag_value in TRUE_VALUES
    if not is_enabled:
        _report("失败：未勾选 BUILD_ANDROID")
        return 1

    debug_flag_value = os.environ.get("BUILD_DEBUG", "true").strip().lower()
    is_debug_enabled = debug_flag_value in TRUE_VALUES
    debug_value = "true"
    if not is_debug_enabled:
        debug_value = "false"

    unity_exe = Path(os.environ.get("UNITY_EXE", DEFAULT_UNITY_EXE))
    # 产物放在工作区根目录，与 src 同级，方便 Jenkins 归档
    work_root = root.parent
    project_dir = work_root / PROJECT_RELATIVE
    apk_path = work_root / APK_RELATIVE
    config_path = root / CONFIG_RELATIVE
    log_dir = work_root / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    build_number = os.environ.get("BUILD_NUMBER", "").strip()
    build_version = ""
    is_build_number_numeric = build_number.isdigit()
    if is_build_number_numeric:
        build_version = "0.0." + build_number
    log_name = build_number if build_number else "local"
    log_path = log_dir / (log_name + LOG_SUFFIX)
    target_arch = os.environ.get("ANDROID_ARCH", DEFAULT_ARCH).strip()

    try:
        _run(
            [
                "git",
                "-c",
                "url.https://github.com/.insteadOf=git@github.com:",
                "submodule",
                "update",
                "--init",
                "--force",
                "--recursive",
                *TEMPLATE_SUBMODULES,
            ],
            root,
        )

        _sync_resources(root, work_root)

        if project_dir.exists():
            print("[run_package_android] 清理上次导出的工程 " + str(project_dir), flush=True)
            shutil.rmtree(project_dir, ignore_errors=True)

        unity_command = [
            str(unity_exe),
            "-batchmode",
            "-quit",
            "-projectPath",
            str(root / "client" / "project"),
            "-buildTarget",
            BUILD_TARGET,
            "-executeMethod",
            UNITY_EXECUTE_METHOD,
            "-logFile",
            str(log_path),
            "-BUILD_OUTPUT",
            str(project_dir),
            "-BUILD_CONFIG",
            str(config_path),
            "-BUILD_ARCH",
            target_arch,
            "-BUILD_DEBUG",
            debug_value,
        ]
        if is_build_number_numeric:
            unity_command.extend(["-BUILD_VERSION", build_version])
        project_root = root / "client" / "project"
        with debug_define_response_file(project_root, is_debug_enabled):
            _run(unity_command, root)

        _inject_sdk(root, project_dir, config_path)

        gradle_command = _resolve_gradle_command(project_dir)
        is_gradle_missing = not gradle_command
        if is_gradle_missing:
            print("[run_package_android] 找不到 gradle：gradlew.bat、GRADLE_EXE、默认路径与 PATH 都不可用",
                file=sys.stderr)
            _report("失败：找不到 gradle，无法生成 APK")
            return 1

        java_home = _resolve_android_java_home(unity_exe)
        gradle_env = dict(os.environ)
        has_java_home = bool(java_home)
        if has_java_home:
            gradle_env["JAVA_HOME"] = java_home
        print("[run_package_android] gradle={0}，JAVA_HOME={1}".format(gradle_command, java_home), flush=True)
        _run([gradle_command, GRADLE_TASK], project_dir, gradle_env)
    except (subprocess.CalledProcessError, RuntimeError) as error:
        print(f"[run_package_android] 失败：{error}", file=sys.stderr)
        _print_log_tail(log_path)
        _report("失败：Android 打包，原因见控制台")
        return 1

    release_apk = _find_release_apk(project_dir)
    is_release_missing = release_apk is None
    if is_release_missing:
        print("[run_package_android] gradle 执行完成但没有找到 release APK", file=sys.stderr)
        _report("失败：gradle 没有生成 APK")
        return 1

    apk_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(release_apk, apk_path)
    apk_size = apk_path.stat().st_size
    print(f"[run_package_android] APK 输出：{apk_path}，大小 {apk_size} 字节", flush=True)
    _report("成功：Android 打包")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ.setdefault("PYTHONUTF8", "1")
    raise SystemExit(main())

