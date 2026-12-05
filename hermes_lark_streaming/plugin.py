"""Hermes >= 0.23.4 的正式平台注册入口."""

from __future__ import annotations

import re
from typing import Any

PLATFORM = "feishu"


def check_host() -> None:
    from hermes_cli import plugins
    from hermes_cli.version_info import get_version_info

    from .__main__ import legacy_files

    legacy = legacy_files()
    if legacy:
        raise RuntimeError(
            f"Old injections detected in {', '.join(legacy)}; uninstall them with the OLD plugin release first"
        )
    version = get_version_info().base_version
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", version)
    if match and tuple(map(int, match.groups())) < (0, 23, 4):
        raise RuntimeError("hermes-lark-streaming requires Hermes >= 0.23.4")
    required = {
        "on_stream_start",
        "on_stream_delta",
        "pre_tool_call",
        "post_tool_call",
        "post_api_request",
        "on_session_end",
    }
    if not required <= plugins.VALID_HOOKS or not hasattr(plugins.PluginContext, "register_platform"):
        raise RuntimeError("Hermes native platform/stream hooks unavailable; Hermes >= 0.23.4 required")


def register(ctx: Any) -> None:
    check_host()
    # 官方插件源码原样内置；只借用它的 PlatformEntry 参数，不调用它的 register()，
    # 本插件是唯一注册 feishu 平台的地方
    from ._vendor.feishu import adapter as builtin
    from ._vendor.feishu.register import platform_kwargs
    from .adapter import FeishuStreamingAdapter
    from .hooks import (
        observe_end,
        observe_reasoning,
        observe_start,
        observe_tool_end,
        observe_tool_start,
        observe_usage,
    )
    from .sender import standalone_send

    def configured(config: Any) -> bool:
        settings = builtin.FeishuAdapter._load_settings(config.extra or {})
        return bool(settings.app_id and settings.app_secret)

    # platform_kwargs() 已按宿主 PlatformEntry 实际字段过滤可选项，包括 core 移除飞书后
    # 改由插件提供的 env→config 桥接、授权 env、send_message 目标、webhook 端口与话题锚点
    ctx.register_platform(
        **{
            **platform_kwargs(),
            "name": PLATFORM,
            "label": "Feishu / Lark Streaming Cards",
            "adapter_factory": FeishuStreamingAdapter,
            "validate_config": configured,
            "is_connected": configured,
            "standalone_sender_fn": standalone_send,
            # 上游提示安装官方 feishu 插件，而它与本插件互斥
            "install_hint": "Feishu: lark-oapi is not installed. Reinstall the hermes-lark-streaming plugin",
        }
    )
    for name, callback in (
        ("on_stream_start", observe_start),
        ("on_stream_delta", observe_reasoning),
        ("pre_tool_call", observe_tool_start),
        ("post_tool_call", observe_tool_end),
        ("post_api_request", observe_usage),
        ("on_session_end", observe_end),
    ):
        ctx.register_hook(name, callback)
