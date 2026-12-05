"""Shader 打包配置：按目录把 Shader 资产分组到 depend/shader_* Bundle。

本模块只定义规则与文件枚举，不调用 Unity、不生成 AssetBundle，也不写资源标签。
编辑器侧的构建项生成与标签同步在后续实现。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

BUNDLE_PREFIX = "depend/shader_"
DEFAULT_EXTENSIONS = (".shader", ".compute", ".shadergraph", ".shadersubgraph")


def _validate_relative_dir(value: str, field: str) -> None:
    """校验字段是安全的相对目录。"""
    if not value or value.startswith(("/", "\\")) or ".." in value:
        raise ValueError(f"{field} 必须是相对子目录")


@dataclass(frozen=True, slots=True)
class ShaderBundleGroup:
    """一个 Shader Bundle 分组。

    参数：
        name: 分组名，用于日志与查找。
        source_dir: 相对 Shader 根目录的子目录。
        bundle_name: 目标 Bundle 名，必须以 depend/shader_ 开头。
    """

    name: str
    source_dir: str
    bundle_name: str

    def __post_init__(self) -> None:
        """校验分组名、目录与 Bundle 命名。"""
        if not self.name or any(char in self.name for char in "/\\"):
            raise ValueError("name 必须是非空且不含路径分隔符的文本")
        _validate_relative_dir(self.source_dir, "source_dir")
        if not self.bundle_name.startswith(BUNDLE_PREFIX):
            raise ValueError(f"bundle_name 必须以 {BUNDLE_PREFIX} 开头")


@dataclass(frozen=True, slots=True)
class ShaderPackageConfig:
    """一个 Shader 包的分组配置。

    参数：
        package_dir: Shader 所属 Unity 包的绝对路径。
        shader_root: 相对 package_dir 的 Shader 根目录。
        groups: Bundle 分组。
        extensions: 参与分组的资产后缀。
    """

    package_dir: Path
    shader_root: str
    groups: tuple[ShaderBundleGroup, ...]
    extensions: tuple[str, ...] = DEFAULT_EXTENSIONS

    def __post_init__(self) -> None:
        """校验包路径、分组唯一性与后缀格式。"""
        if not isinstance(self.package_dir, Path) or not self.package_dir.is_absolute():
            raise ValueError("package_dir 必须是绝对 Path")
        if not self.package_dir.is_dir():
            raise ValueError(f"package_dir 不存在: {self.package_dir}")
        _validate_relative_dir(self.shader_root, "shader_root")

        if not self.groups:
            raise ValueError("groups 不能为空")
        names = [group.name.casefold() for group in self.groups]
        if len(set(names)) != len(names):
            raise ValueError("分组名不得重复")
        bundles = [group.bundle_name for group in self.groups]
        if len(set(bundles)) != len(bundles):
            raise ValueError("Bundle 名不得重复")

        if not self.extensions:
            raise ValueError("extensions 不能为空")
        for extension in self.extensions:
            if not extension.startswith(".") or len(extension) < 2:
                raise ValueError(f"非法后缀: {extension}")

    @property
    def shader_root_dir(self) -> Path:
        """返回 Shader 根目录的绝对路径。"""
        return self.package_dir / self.shader_root

    def find_group(self, name: str) -> ShaderBundleGroup | None:
        """按名称查找分组，忽略大小写。"""
        for group in self.groups:
            if group.name.casefold() == name.casefold():
                return group
        return None

    def group_dir(self, group: ShaderBundleGroup) -> Path:
        """返回分组目录的绝对路径。"""
        return self.shader_root_dir / group.source_dir

    def collect_group_files(self, group: ShaderBundleGroup) -> tuple[Path, ...]:
        """返回分组目录下参与打包的资产，按相对路径排序。"""
        root = self.group_dir(group)
        if not root.is_dir():
            return ()

        suffixes = {extension.casefold() for extension in self.extensions}
        files: list[Path] = []
        for path in root.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.casefold() in suffixes:
                files.append(path)

        files.sort(
            key=lambda item: item.relative_to(self.shader_root_dir).as_posix()
        )
        return tuple(files)

    def collect_all(self) -> dict[str, tuple[Path, ...]]:
        """返回全部分组的资产映射。"""
        return {group.name: self.collect_group_files(group) for group in self.groups}

    def missing_groups(self) -> tuple[str, ...]:
        """返回目录尚不存在的分组名。"""
        missing = tuple(
            group.name for group in self.groups if not self.group_dir(group).is_dir()
        )
        return missing

    @classmethod
    def for_core(cls, core_package_dir: Path) -> "ShaderPackageConfig":
        """spacetime core 的默认配置：character、particle、scene、ui 四组。"""
        groups = (
            ShaderBundleGroup("character", "Character", "depend/shader_character"),
            ShaderBundleGroup("particle", "Particle", "depend/shader_particle"),
            ShaderBundleGroup("scene", "Scene", "depend/shader_scene"),
            ShaderBundleGroup("ui", "UI", "depend/shader_ui"),
        )
        return cls(core_package_dir, "Shaders", groups)

