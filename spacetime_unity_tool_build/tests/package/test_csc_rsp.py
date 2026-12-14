"""打包阶段 csc.rsp 宏注入测试。"""

from pathlib import Path

from package.csc_rsp import DEBUG_DEFINE, debug_define_response_file


def _response_path(project_root: Path) -> Path:
    """返回测试工程的 Unity 响应文件路径。"""
    response_path = project_root / "Assets" / "csc.rsp"
    return response_path


def test_debug_define_created_only_during_context(tmp_path: Path) -> None:
    """Debug 构建期间写入 DEBUG_MODE，结束后清理临时文件。"""
    project_root = tmp_path / "project"
    response_path = _response_path(project_root)

    with debug_define_response_file(project_root, True):
        response_text = response_path.read_text(encoding="utf-8")
        assert response_text == "-define:" + DEBUG_DEFINE + "\n"

    is_file_exists = response_path.exists()
    assert not is_file_exists


def test_release_does_not_create_debug_define(tmp_path: Path) -> None:
    """Release 构建没有现存响应文件时不创建 csc.rsp。"""
    project_root = tmp_path / "project"
    response_path = _response_path(project_root)

    with debug_define_response_file(project_root, False):
        is_file_exists = response_path.exists()
        assert not is_file_exists

    is_file_exists = response_path.exists()
    assert not is_file_exists


def test_existing_response_file_is_filtered_and_restored(tmp_path: Path) -> None:
    """保留已有宏，Release 临时移除 DEBUG_MODE，完成后恢复原始文件。"""
    project_root = tmp_path / "project"
    response_path = _response_path(project_root)
    response_path.parent.mkdir(parents=True)
    original_content = "-define:SOUL_ENGINE;DEBUG_MODE\n-unsafe\n-define:OTHER\n"
    response_path.write_text(original_content, encoding="utf-8")

    with debug_define_response_file(project_root, False):
        release_content = response_path.read_text(encoding="utf-8")
        assert release_content == "-define:SOUL_ENGINE\n-unsafe\n-define:OTHER\n"

    restored_content = response_path.read_text(encoding="utf-8")
    assert restored_content == original_content

    with debug_define_response_file(project_root, True):
        debug_content = response_path.read_text(encoding="utf-8")
        assert debug_content.endswith("-define:" + DEBUG_DEFINE + "\n")

    restored_after_debug = response_path.read_text(encoding="utf-8")
    assert restored_after_debug == original_content
