"""角色打包命令构造的回归测试。"""

from pathlib import Path

from resource.character_package import build_export_command, build_unity_command


def test_build_export_command_contains_zout_export_method(tmp_path: Path) -> None:
    """验证 zout 导出命令使用角色导出入口并写入日志文件。"""
    unity = tmp_path / "Unity.exe"
    unity.write_text("", encoding="utf-8")
    project = tmp_path / "art_character"
    project.mkdir()
    log_file = tmp_path / "log" / "00001_character_zout.log"

    command = build_export_command(unity, project, log_file)

    assert "-batchmode" in command
    assert "ST.Core.CharacterZoutExporter.Export" in command
    assert "-logFile" in command
    assert str(log_file) in command


def test_build_unity_command_contains_character_arguments(tmp_path: Path) -> None:
    """验证角色打包命令包含类别开关、平台、输出目录与日志文件。"""
    unity = tmp_path / "Unity.exe"
    unity.write_text("", encoding="utf-8")
    project = tmp_path / "art_character"
    project.mkdir()
    output = tmp_path / "BuildRes"
    output.mkdir()
    log_file = tmp_path / "log" / "00001_other_character.log"

    command = build_unity_command(unity, project, output, "windows", log_file)

    assert "-batchmode" in command
    assert "ST.Core.Builder.Build" in command
    assert "-BUILD_CHARACTER" in command
    assert "-logFile" in command
    assert str(log_file) in command
    assert "BUILD_TARGET_NAME=standalone" in command
    assert "RES_OUT_PUT_DIR_PATH=" + str(output) in command
