"""Hermes 集成测试使用独立临时配置，不读取用户的运行配置."""

from unittest.mock import MagicMock

import pytest


@pytest.fixture(scope="session", autouse=True)
def feishu_platform_member():
    """core 已不自带飞书，Platform("feishu") 只在插件注册后才能解析.

    生产中先注册插件再构造适配器；直接构造适配器的测试先用插件的真实注册参数解析一次，
    随后注销，不留下注册表条目。
    """
    try:
        from gateway.config import Platform
        from gateway.platform_registry import PlatformEntry, platform_registry
    except ImportError:  # 渲染库测试可在 Hermes 之外运行
        return
    if "feishu" in Platform._value2member_map_:
        return
    from hermes_lark_streaming.plugin import register

    ctx = MagicMock()
    register(ctx)
    scope = platform_registry.current_scope_key()
    platform_registry.register(PlatformEntry(**ctx.register_platform.call_args.kwargs), scope=scope)
    try:
        Platform("feishu")
    finally:
        platform_registry.unregister("feishu", scope=scope)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    from hermes_lark_streaming.streaming import unavailable_guard

    monkeypatch.setattr(unavailable_guard, "_unavailable_cache", {})
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setenv("FEISHU_APP_ID", "test-app")
    monkeypatch.setenv("FEISHU_APP_SECRET", "test-secret")
