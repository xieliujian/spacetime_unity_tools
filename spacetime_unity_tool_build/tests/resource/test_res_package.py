"""资源打包入口的参数解析测试。"""

from resource import res_package


def test_env_flags_enable_tasks(monkeypatch) -> None:
    """验证 Jenkins 布尔参数可以打开配置、Shader、UI 与角色任务。"""
    monkeypatch.setenv("BUILD_CONFIG", "true")
    monkeypatch.setenv("BUILD_SHADER", "1")
    monkeypatch.setenv("BUILD_UI", "on")
    monkeypatch.setenv("BUILD_CHARACTER", "yes")

    config, shader, ui, character = res_package.resolve_tasks(False, False, False)

    assert config is True
    assert shader is True
    assert ui is True
    assert character is True


def test_env_flags_default_to_disabled(monkeypatch) -> None:
    """验证没有参数时四个任务都关闭。"""
    monkeypatch.delenv("BUILD_CONFIG", raising=False)
    monkeypatch.delenv("BUILD_SHADER", raising=False)
    monkeypatch.delenv("BUILD_UI", raising=False)
    monkeypatch.delenv("BUILD_CHARACTER", raising=False)

    config, shader, ui, character = res_package.resolve_tasks(False, False, False)

    assert config is False
    assert shader is False
    assert ui is False
    assert character is False


def test_shader_task_forwards_container_output_root(monkeypatch) -> None:
    """验证资源入口默认并支持覆盖 project 容器输出根目录。"""
    captured: list[tuple[object, list[str]]] = []

    def capture_run(script: object, arguments: list[str]) -> None:
        """记录子任务脚本与参数，避免测试实际启动 Unity。"""
        captured.append((script, arguments))

    monkeypatch.setattr(res_package, "_run", capture_run)

    cases = [
        (["--shader"], "Assets/Shaders"),
        (["--shader", "--shader-container-root", "Assets/Shaders/Custom"], "Assets/Shaders/Custom"),
    ]
    for arguments, expected_root in cases:
        captured.clear()
        result = res_package.main(arguments)

        assert result == 0
        assert len(captured) == 1
        assert "--shader-container-root" in captured[0][1]
        root_index = captured[0][1].index("--shader-container-root")
        assert captured[0][1][root_index + 1] == expected_root
