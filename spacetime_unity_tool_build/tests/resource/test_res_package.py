"""资源打包入口的参数解析测试。"""

from resource import res_package


def test_env_flags_enable_tasks(monkeypatch) -> None:
    """验证 Jenkins 布尔参数可以打开配置、Shader 与 UI 任务。"""
    monkeypatch.setenv("BUILD_CONFIG", "true")
    monkeypatch.setenv("BUILD_SHADER", "1")
    monkeypatch.setenv("BUILD_UI", "on")

    config, shader, ui = res_package.resolve_tasks(False, False, False)

    assert config is True
    assert shader is True
    assert ui is True


def test_env_flags_default_to_disabled(monkeypatch) -> None:
    """验证没有参数时三个任务都关闭。"""
    monkeypatch.delenv("BUILD_CONFIG", raising=False)
    monkeypatch.delenv("BUILD_SHADER", raising=False)
    monkeypatch.delenv("BUILD_UI", raising=False)

    config, shader, ui = res_package.resolve_tasks(False, False, False)

    assert config is False
    assert shader is False
    assert ui is False
