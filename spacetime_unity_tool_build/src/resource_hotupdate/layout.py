"""资源热更新 CDN 仓库内的确定性逻辑路径。

所有函数只处理 POSIX 相对逻辑路径，不访问文件系统。允许 Android、iOS 与
WebGL 微信资源，每个成功发布使用 ``{platform}/version_{FileListNo}`` 增量对象版本目录。
"""

from __future__ import annotations

from urllib.parse import quote

from core.platforms import BuildPlatform

_PLATFORM_DIRECTORIES = {
    BuildPlatform.ANDROID: "android",
    BuildPlatform.IOS: "ios",
    BuildPlatform.WEBGL: "wechat",
}
_ALLOWED_PLATFORMS = tuple(_PLATFORM_DIRECTORIES)
_INT32_MAX = 2**31 - 1
_RESERVED_ROOT_METADATA_NAMES = frozenset(
    {
        "external_file_list.txt",
        "external_file_list.txt.tmp",
        "writingbin.txt",
        "writingbin.txt.tmp",
        "hotupdate_active_version.txt",
        "hotupdate_active_version.txt.tmp",
    }
)
_INSTALL_TEMP_SUFFIX = ".hotupdate.install.tmp"


def _platform_name(platform: BuildPlatform) -> str:
    """返回当前热更支持的平台目录名。

    参数：
        platform: 共享平台枚举。

    返回：
        ``android``、``ios`` 或 ``wechat``。

    异常：
        传入 Windows 或其他不支持平台时抛出 ``ValueError``。

    约束与副作用：
        纯函数，不执行 I/O。
    """
    if platform not in _ALLOWED_PLATFORMS:
        raise ValueError(f"资源发布不支持平台: {platform!r}")
    return _PLATFORM_DIRECTORIES[platform]


def platform_directory_name(platform: BuildPlatform) -> str:
    """返回 CDN、发布状态和 COS 共用的平台目录名。"""
    return _platform_name(platform)


def _positive_file_list_no(file_list_no: int) -> int:
    """校验资源版本为正 Int32。

    参数：
        file_list_no: 待校验的 FileListNo。

    返回：
        原样返回合法版本号。

    异常：
        非整数、布尔值、零、负数或超过 Int32 时抛出 ``ValueError``。

    约束与副作用：
        纯函数，与客户端协议范围一致。
    """
    if (
        not isinstance(file_list_no, int)
        or isinstance(file_list_no, bool)
        or file_list_no <= 0
        or file_list_no > _INT32_MAX
    ):
        raise ValueError("file_list_no 必须是正 Int32")
    return file_list_no


def _validate_relative_path(path: str) -> str:
    """校验当前协议使用的安全相对路径。

    参数：
        path: POSIX 相对路径。

    返回：
        原样返回合法路径。

    异常：
        空路径、绝对路径、反斜杠、空段、点段、控制字符或客户端事务保留名称时
        抛出 ``ValueError``。

    约束与副作用：
        纯函数，统一要求 ``/`` 分隔。
    """
    if not isinstance(path, str) or not path:
        raise ValueError("path 必须是非空字符串")
    if path.startswith("/") or (len(path) >= 2 and path[1] == ":") or "\\" in path:
        raise ValueError(f"path 必须是 POSIX 相对路径: {path!r}")
    if any(char in path for char in "\t\r\n"):
        raise ValueError("path 不得包含控制分隔符")
    segments = path.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        raise ValueError(f"path 含非法路径段: {path!r}")
    is_reserved_root_metadata = segments[0].casefold() in _RESERVED_ROOT_METADATA_NAMES
    is_install_temp = any(segment.casefold().endswith(_INSTALL_TEMP_SUFFIX) for segment in segments)
    if is_reserved_root_metadata or is_install_temp:
        raise ValueError(f"path 使用了客户端事务保留名称: {path!r}")
    return path


def version_directory_name(file_list_no: int) -> str:
    """返回版本对象目录名。

    参数：
        file_list_no: 正 Int32 资源版本。

    返回：
        ``version_{FileListNo}``。

    异常：
        版本号非法时抛出 ``ValueError``。

    约束与副作用：
        纯函数。
    """
    version = _positive_file_list_no(file_list_no)
    return f"version_{version}"


def version_directory_path(platform: BuildPlatform, file_list_no: int) -> str:
    """返回 CDN 仓库中的平台版本目录。

    参数：
        platform: Android 或 iOS。
        file_list_no: 正 Int32 资源版本。

    返回：
        ``{platform}/version_{FileListNo}``。

    异常：
        平台或版本号非法时抛出 ``ValueError``。

    约束与副作用：
        纯函数。
    """
    platform_name = _platform_name(platform)
    directory_name = version_directory_name(file_list_no)
    return f"{platform_name}/{directory_name}"


def manifest_path(platform: BuildPlatform, file_list_no: int) -> str:
    """返回 CDN 仓库中压缩服务端清单的相对路径。

    参数：
        platform: Android 或 iOS。
        file_list_no: 正 Int32 资源版本。

    返回：
        ``{platform}/version_N/file_list.txt.zip``。

    异常：
        平台或版本号非法时抛出 ``ValueError``。

    约束与副作用：
        纯函数。
    """
    directory = version_directory_path(platform, file_list_no)
    return f"{directory}/file_list.txt.zip"


def metadata_path(platform: BuildPlatform, file_list_no: int) -> str:
    """返回 CDN 仓库中发布来源元数据的相对路径。

    参数：
        platform: Android 或 iOS。
        file_list_no: 正 Int32 资源版本。

    返回：
        ``{platform}/version_N/release.json``。

    异常：
        平台或版本号非法时抛出 ``ValueError``。

    约束与副作用：
        纯函数。
    """
    directory = version_directory_path(platform, file_list_no)
    return f"{directory}/release.json"


def entry_path(platform: BuildPlatform) -> str:
    """返回平台当前版本入口在 CDN 仓库中的相对路径。

    参数：
        platform: Android 或 iOS。

    返回：
        ``versions/{platform}/entry.json``。

    异常：
        平台不支持时抛出 ``ValueError``。

    约束与副作用：
        纯函数。
    """
    return f"versions/{_platform_name(platform)}/entry.json"


def object_url(platform: BuildPlatform, file_list_no: int, transfer_path: str) -> str:
    """返回当前版本对象的 URL 相对地址。

    参数：
        platform: Android 或 iOS，仅用于校验平台范围。
        file_list_no: 正 Int32 资源版本。
        transfer_path: 版本目录内的传输相对路径，zip 对象包含 ``.zip``。

    返回：
        经 URL 编码的 ``version_N/{transfer_path}``。

    异常：
        平台、版本号或路径非法时抛出 ``ValueError``。

    约束与副作用：
        纯函数；本次新增或变化对象落在 version_N，未变化行可引用历史版本目录。
    """
    _platform_name(platform)
    directory_name = version_directory_name(file_list_no)
    path = _validate_relative_path(transfer_path)
    return quote(f"{directory_name}/{path}", safe="/")
