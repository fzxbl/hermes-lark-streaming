"""内置的官方飞书适配器：宿主已不再自带 plugins.platforms.feishu 时插件仍可独立加载."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

pytest.importorskip("gateway.platform_registry", reason="Requires a Hermes checkout")

import hermes_lark_streaming

PKG = Path(hermes_lark_streaming.__file__).resolve().parent


def test_adapter_imports_without_core_feishu(monkeypatch):
    monkeypatch.setitem(sys.modules, "plugins.platforms.feishu", None)  # 模拟 core 已无飞书
    # 重新导入一份独立模块，结束后恢复原模块，避免其它测试持有的类对象失效
    monkeypatch.delitem(sys.modules, "hermes_lark_streaming.adapter", raising=False)
    monkeypatch.setattr(hermes_lark_streaming, "adapter", None, raising=False)
    mod = importlib.import_module("hermes_lark_streaming.adapter")
    assert mod.builtin.__name__ == "hermes_lark_streaming._vendor.feishu.adapter"
    assert issubclass(mod.FeishuStreamingAdapter, mod.builtin.FeishuAdapter)


def test_vendored_marker_records_source():
    text = (PKG / "_vendor" / "feishu" / "VENDORED").read_text()
    assert "repo=https://github.com/NousResearch/hermes-official-plugins" in text and "sha=" in text


def test_vendored_license_is_kept():
    assert "MIT" in (PKG / "_vendor" / "feishu" / "LICENSE").read_text()


def test_register_registers_feishu_platform_once():
    from hermes_lark_streaming.adapter import FeishuStreamingAdapter
    from hermes_lark_streaming.plugin import register
    from hermes_lark_streaming.sender import standalone_send

    ctx = MagicMock()
    register(ctx)
    assert ctx.register_platform.call_count == 1
    kwargs = ctx.register_platform.call_args.kwargs
    assert kwargs["name"] == "feishu"
    assert kwargs["adapter_factory"] is FeishuStreamingAdapter
    assert kwargs["standalone_sender_fn"] is standalone_send


def test_registered_entry_bridges_env_credentials_into_config(monkeypatch):
    """core 已删除飞书的 env→config 桥接，只配 .env 的 profile 也必须能启用平台."""
    from hermes_lark_streaming.plugin import register

    monkeypatch.setenv("FEISHU_HOME_CHANNEL", "oc_home")
    ctx = MagicMock()
    register(ctx)
    seed = ctx.register_platform.call_args.kwargs["env_enablement_fn"]()
    assert seed["app_id"] == "test-app" and seed["app_secret"] == "test-secret"
    assert seed["home_channel"]["chat_id"] == "oc_home"
