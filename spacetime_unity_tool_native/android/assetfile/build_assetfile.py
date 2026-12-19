#!/usr/bin/env python3
"""从源码构建 assetfile 的 Java 包装类和 Android 原生库，并部署到 Unity 工程。"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# 当前脚本所在模块目录，所有相对源码和产物路径均以它为基准。
MODULE_ROOT = Path(__file__).resolve().parent

# 默认 Android 最低 API，与模板工程 AndroidMinSdkVersion 保持一致。
DEFAULT_ANDROID_API_LEVEL = 22

# 当前模板工程实际需要部署的两套 ABI；其他 ABI 可按需通过参数追加。
DEFAULT_ABIS = "arm64-v8a,armeabi-v7a"

# 模块内源码与预编译产物目录的默认名称。
DEFAULT_JAVA_SOURCE_DIR = "java"
DEFAULT_NATIVE_SOURCE_FILE = "cpp/assetfile.cpp"
DEFAULT_PREBUILT_DIR = "prebuilt"

# 本机 Windows 构建环境默认值，环境变量和命令行参数均可覆盖。
DEFAULT_WINDOWS_ANDROID_JAR = Path("D:/AndroidSDK/SDK/platforms/android-30/android.jar")
DEFAULT_WINDOWS_JDK_ROOT = Path("C:/Program Files/Java/jdk-15")
DEFAULT_WINDOWS_NDK_ROOT = Path("D:/UnityAndroidTools/NDK/android-ndk-r23b")

# Python、JNI 与 C# P/Invoke 共同约束的五个动态导出符号。
REQUIRED_EXPORTS = frozenset(
    {
        "JNI_OnLoad",
        "Java_com_spacetime_core_AssetFileHandler_SetAssetManager",
        "AssetFile_CopyAssetFile",
        "AssetFile_GetAssetFileLen",
        "AssetFile_ReadAssetFile",
    }
)

# ABI 到 NDK clang++ 编译器前缀的映射，完整名称会拼接 Android API 级别。
ABI_COMPILER_PREFIXES = {
    "arm64-v8a": "aarch64-linux-android",
    "armeabi-v7a": "armv7a-linux-androideabi",
    "x86": "i686-linux-android",
    "x86_64": "x86_64-linux-android",
}


def resolve_android_jar(explicit_path: str) -> Path:
    """解析 android.jar，按参数、环境变量和平台默认路径顺序查找。"""
    if explicit_path:
        return Path(explicit_path)

    environment_path = os.environ.get("ANDROID_JAR", "").strip()
    if environment_path:
        return Path(environment_path)

    system_name = platform.system().lower()
    if system_name == "windows":
        return DEFAULT_WINDOWS_ANDROID_JAR
    if system_name == "darwin":
        return Path.home() / "Library/Android/sdk/platforms/android-30/android.jar"
    return Path.home() / "Android/Sdk/platforms/android-30/android.jar"


def resolve_sdk_tool(explicit_path: str, environment_name: str, tool_name: str) -> str:
    """解析 javac 或 jar，优先使用参数和环境变量，再查找 PATH。"""
    if explicit_path:
        return explicit_path

    environment_path = os.environ.get(environment_name, "").strip()
    if environment_path:
        return environment_path

    # Windows 开发机沿用 JDK 15 默认安装位置，其他平台使用 PATH 中工具。
    if platform.system().lower() == "windows":
        executable_name = tool_name + (".exe" if tool_name in ("javac", "jar") else "")
        windows_default = DEFAULT_WINDOWS_JDK_ROOT / "bin" / executable_name
        if windows_default.is_file():
            return str(windows_default)

    located_tool = shutil.which(tool_name)
    if located_tool is not None:
        return located_tool

    return tool_name


def resolve_ndk_root(explicit_path: str) -> Path:
    """解析 Android NDK 根目录，支持参数和环境变量覆盖。"""
    if explicit_path:
        return Path(explicit_path)

    for environment_name in ("ANDROID_NDK_ROOT", "ANDROID_NDK_HOME"):
        environment_path = os.environ.get(environment_name, "").strip()
        if environment_path:
            return Path(environment_path)

    return DEFAULT_WINDOWS_NDK_ROOT


def resolve_project_root(explicit_path: str, module_root: Path) -> Path:
    """解析 Unity 工程目录，兼容独立工具仓库和模板子模块两种检出位置。"""
    if explicit_path:
        return Path(explicit_path).resolve()

    environment_path = os.environ.get("SPACETIME_GAME_PROJECT", "").strip()
    if environment_path:
        return Path(environment_path).resolve()

    tool_repo_root = module_root.parents[2]
    tool_repo_parent = tool_repo_root.parent
    candidates = (
        tool_repo_parent / "spacetime_game_template/client/project",
        tool_repo_parent / "project",
    )
    for candidate in candidates:
        if candidate.is_dir():
            return candidate.resolve()

    raise FileNotFoundError(
        "找不到 Unity 工程，请通过 --project-root 或 SPACETIME_GAME_PROJECT 指定"
    )


def resolve_toolchain_host_tag() -> str:
    """返回当前操作系统在 Android NDK 中对应的预编译宿主目录名。"""
    system_name = platform.system().lower()
    if system_name == "windows":
        return "windows-x86_64"
    if system_name == "darwin":
        return "darwin-x86_64"
    if system_name == "linux":
        return "linux-x86_64"

    raise RuntimeError(f"不支持的 NDK 宿主平台：{platform.system()}")


def run_command(command: list[str], description: str) -> None:
    """执行外部构建命令，并在非零退出码时抛出可读错误。"""
    completed = subprocess.run(command, check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"{description}失败，退出码 {completed.returncode}")


def build_java_wrapper(
    module_root: Path,
    build_root: Path,
    android_jar: Path,
    javac_path: str,
    jar_path: str,
    java_source_dir: str,
) -> Path:
    """编译 Java 包装类并返回临时 jar 文件路径。"""
    is_android_jar_missing = not android_jar.is_file()
    if is_android_jar_missing:
        raise FileNotFoundError(f"找不到 android.jar：{android_jar}")

    classes_dir = build_root / "java/classes"
    jar_file = build_root / "java/spacetime-assetfile-handler.jar"
    classes_dir.mkdir(parents=True, exist_ok=True)

    java_source_root = module_root / java_source_dir
    java_files = sorted(str(path) for path in java_source_root.rglob("*.java"))
    is_java_source_empty = len(java_files) == 0
    if is_java_source_empty:
        raise FileNotFoundError(f"没有找到 Java 源码：{java_source_root}")

    # Java 8 字节码兼容 Unity 2022 Android 工具链，并屏蔽 JDK 15 的旧目标警告。
    javac_command = [
        javac_path,
        "-encoding",
        "UTF-8",
        "-source",
        "1.8",
        "-target",
        "1.8",
        "-Xlint:-options",
        "-classpath",
        str(android_jar),
        "-d",
        str(classes_dir),
        *java_files,
    ]
    run_command(javac_command, "javac 编译")

    jar_command = [jar_path, "cf", str(jar_file), "-C", str(classes_dir), "."]
    run_command(jar_command, "jar 打包")
    print(f"[assetfile] 已构建 {jar_file}")
    return jar_file


def verify_native_exports(llvm_nm_path: Path, library_path: Path, abi: str) -> None:
    """核对原生库动态导出符号与公开 ABI 完全一致。"""
    is_llvm_nm_missing = not llvm_nm_path.is_file()
    if is_llvm_nm_missing:
        raise FileNotFoundError(f"找不到 llvm-nm：{llvm_nm_path}")

    command = [str(llvm_nm_path), "-D", "--defined-only", str(library_path)]
    completed = subprocess.run(command, check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        error_text = completed.stderr.strip()
        raise RuntimeError(f"{abi} 无法读取导出符号：{error_text}")

    actual_exports = {
        line.split()[-1]
        for line in completed.stdout.splitlines()
        if line.strip() and line.split()
    }
    missing_exports = sorted(REQUIRED_EXPORTS - actual_exports)
    unexpected_exports = sorted(actual_exports - REQUIRED_EXPORTS)
    is_export_set_valid = not missing_exports and not unexpected_exports
    if not is_export_set_valid:
        raise RuntimeError(
            f"{abi} 导出符号不符合约束，缺少={missing_exports}，多余={unexpected_exports}"
        )

    print(f"[assetfile] {abi} 导出符号校验通过：{len(actual_exports)} 个")


def build_native_libraries(
    module_root: Path,
    build_root: Path,
    prebuilt_root: Path,
    ndk_root: Path,
    android_api_level: int,
    abis_text: str,
    native_source_file: str,
) -> list[Path]:
    """按 ABI 编译并校验 libspacetime_file.so，然后覆盖工具仓库 prebuilt 产物。"""
    is_ndk_root_missing = not ndk_root.is_dir()
    if is_ndk_root_missing:
        raise FileNotFoundError(f"找不到 Android NDK：{ndk_root}")

    host_tag = resolve_toolchain_host_tag()
    ndk_bin_dir = ndk_root / "toolchains/llvm/prebuilt" / host_tag / "bin"
    is_ndk_bin_missing = not ndk_bin_dir.is_dir()
    if is_ndk_bin_missing:
        raise FileNotFoundError(f"找不到 NDK 工具链：{ndk_bin_dir}")

    native_source_path = module_root / native_source_file
    is_native_source_missing = not native_source_path.is_file()
    if is_native_source_missing:
        raise FileNotFoundError(f"找不到原生源码：{native_source_path}")

    requested_abis = [item.strip() for item in abis_text.split(",") if item.strip()]
    is_abi_list_empty = len(requested_abis) == 0
    if is_abi_list_empty:
        raise ValueError("未指定需要构建的 ABI")

    is_windows = platform.system().lower() == "windows"
    compiler_suffix = ".cmd" if is_windows else ""
    binary_suffix = ".exe" if is_windows else ""
    llvm_nm_path = ndk_bin_dir / f"llvm-nm{binary_suffix}"
    built_libraries: list[Path] = []

    for abi in requested_abis:
        compiler_prefix = ABI_COMPILER_PREFIXES.get(abi)
        is_abi_supported = compiler_prefix is not None
        if not is_abi_supported:
            raise ValueError(f"不支持的 ABI：{abi}")

        compiler_name = f"{compiler_prefix}{android_api_level}-clang++{compiler_suffix}"
        compiler_path = ndk_bin_dir / compiler_name
        is_compiler_missing = not compiler_path.is_file()
        if is_compiler_missing:
            raise FileNotFoundError(f"找不到 NDK 编译器：{compiler_path}")

        abi_build_dir = build_root / "native" / abi
        abi_build_dir.mkdir(parents=True, exist_ok=True)
        built_library = abi_build_dir / "libspacetime_file.so"

        # 静态链接 C++ 运行库，避免额外依赖需要随包分发的 libc++_shared.so。
        compiler_command = [
            str(compiler_path),
            "-shared",
            "-fPIC",
            "-std=c++17",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fvisibility=hidden",
            "-static-libstdc++",
            "-Wl,-soname,libspacetime_file.so",
            "-Wl,-s",
            str(native_source_path),
            "-llog",
            "-landroid",
            "-o",
            str(built_library),
        ]
        run_command(compiler_command, f"{abi} libspacetime_file.so 编译")
        verify_native_exports(llvm_nm_path, built_library, abi)

        abi_prebuilt_dir = prebuilt_root / abi
        abi_prebuilt_dir.mkdir(parents=True, exist_ok=True)
        prebuilt_library = abi_prebuilt_dir / "libspacetime_file.so"
        shutil.copy2(built_library, prebuilt_library)
        built_libraries.append(prebuilt_library)
        print(f"[assetfile] 已构建 {abi} -> {prebuilt_library}")

    return built_libraries


def deploy_artifacts(
    project_root: Path, prebuilt_root: Path, built_jar: Path | None
) -> None:
    """把本次构建的 jar 与 prebuilt 下全部 ABI 文件同步到 Unity 工程。"""
    is_project_missing = not project_root.is_dir()
    if is_project_missing:
        raise FileNotFoundError(f"找不到 Unity 工程：{project_root}")

    plugins_android = project_root / "Assets/Plugins/Android"
    plugins_android.mkdir(parents=True, exist_ok=True)

    # 本次没有重新编译 Java 时不覆盖工程已有 jar。
    if built_jar is not None:
        deployed_jar = plugins_android / "spacetime-assetfile-handler.jar"
        shutil.copy2(built_jar, deployed_jar)
        print(f"[assetfile] 已部署 {deployed_jar}")

    abi_directories = sorted(path for path in prebuilt_root.iterdir() if path.is_dir())
    is_prebuilt_empty = len(abi_directories) == 0
    if is_prebuilt_empty:
        raise FileNotFoundError(f"没有可部署的 prebuilt ABI：{prebuilt_root}")

    libs_root = plugins_android / "libs"
    for abi_directory in abi_directories:
        target_directory = libs_root / abi_directory.name
        target_directory.mkdir(parents=True, exist_ok=True)
        for source_file in sorted(abi_directory.iterdir()):
            if source_file.is_file():
                shutil.copy2(source_file, target_directory / source_file.name)
        deployed_library = target_directory / "libspacetime_file.so"
        print(f"[assetfile] 已部署 {deployed_library}")

    print(f"[assetfile] 完成：{project_root}")


def create_argument_parser() -> argparse.ArgumentParser:
    """创建命令行参数解析器，供 bat、sh 和 Python 直接调用共用。"""
    parser = argparse.ArgumentParser(
        description="构建 assetfile Java 包装类与 Android 原生库，并部署到 Unity 工程"
    )
    parser.add_argument("--project-root", default="", help="Unity 工程根目录")
    parser.add_argument("--android-jar", default="", help="Android SDK 的 android.jar")
    parser.add_argument("--javac", default="", help="javac 可执行文件")
    parser.add_argument("--jar", default="", help="jar 可执行文件")
    parser.add_argument("--ndk-root", default="", help="Android NDK 根目录")
    parser.add_argument(
        "--android-api-level",
        type=int,
        default=DEFAULT_ANDROID_API_LEVEL,
        help=f"编译使用的 Android API 级别，默认 {DEFAULT_ANDROID_API_LEVEL}",
    )
    parser.add_argument(
        "--abis",
        default=DEFAULT_ABIS,
        help=f"逗号分隔的 ABI 列表，默认 {DEFAULT_ABIS}",
    )
    parser.add_argument("--java-source-dir", default=DEFAULT_JAVA_SOURCE_DIR)
    parser.add_argument("--native-source-file", default=DEFAULT_NATIVE_SOURCE_FILE)
    parser.add_argument("--prebuilt-dir", default=DEFAULT_PREBUILT_DIR)
    parser.add_argument("--skip-java", action="store_true", help="跳过 Java 包装类构建")
    parser.add_argument("--skip-native", action="store_true", help="跳过原生库构建")
    parser.add_argument(
        "--skip-deploy", action="store_true", help="不覆盖 Unity 工程产物"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """命令行入口：构建、校验并部署 assetfile 产物。"""
    parser = create_argument_parser()
    args = parser.parse_args(argv)

    is_all_build_skipped = args.skip_java and args.skip_native
    if is_all_build_skipped:
        parser.error("--skip-java 与 --skip-native 不能同时启用")

    build_root = Path(tempfile.mkdtemp(prefix="assetfile-build-"))
    try:
        built_jar: Path | None = None
        if not args.skip_java:
            android_jar = resolve_android_jar(args.android_jar)
            javac_path = resolve_sdk_tool(args.javac, "JAVAC", "javac")
            jar_path = resolve_sdk_tool(args.jar, "JAR", "jar")
            built_jar = build_java_wrapper(
                MODULE_ROOT,
                build_root,
                android_jar,
                javac_path,
                jar_path,
                args.java_source_dir,
            )

        prebuilt_root = MODULE_ROOT / args.prebuilt_dir
        if not args.skip_native:
            ndk_root = resolve_ndk_root(args.ndk_root)
            build_native_libraries(
                MODULE_ROOT,
                build_root,
                prebuilt_root,
                ndk_root,
                args.android_api_level,
                args.abis,
                args.native_source_file,
            )

        if not args.skip_deploy:
            project_root = resolve_project_root(args.project_root, MODULE_ROOT)
            deploy_artifacts(project_root, prebuilt_root, built_jar)

        return 0
    except Exception as error:  # noqa: BLE001 - CLI 边界统一转换退出码
        print(f"[assetfile] 失败：{error}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(build_root, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    raise SystemExit(main())
