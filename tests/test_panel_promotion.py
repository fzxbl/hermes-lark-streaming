"""过渡文字（工具调用之前的正文）必须收进过程面板，不能留在卡片正文."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from hermes_lark_streaming.cardkit.builder import build_complete_card
from hermes_lark_streaming.config import Config
from hermes_lark_streaming.controller import StreamCardController
from hermes_lark_streaming.feishu import FeishuAPIError, FeishuClient
from hermes_lark_streaming.streaming.session import CardSession, SessionState


def _setup():
    cfg = Config(extra={"card": {"enabled": True}})
    client = AsyncMock(spec=FeishuClient)
    client.cardkit_create.return_value = "card_1"
    client.reply_card_by_id.return_value = "msg_1"
    actions: list[tuple[str, dict]] = []

    async def batch(card_id, payload, **kwargs):
        actions.extend((a["action"], a.get("params", {})) for a in payload)

    client.cardkit_batch_update = AsyncMock(side_effect=batch)
    return StreamCardController(cfg, client), actions


def _session() -> CardSession:
    session = CardSession("msg_1", "chat_1", asyncio.get_running_loop())
    session.anchor_id = "msg_1"
    session.state = SessionState.STREAMING
    session.card_id = "card_1"
    session.card_msg_id = "msg_1"
    return session


def _add_targets(actions: list[tuple[str, dict]]) -> list[str]:
    return [p.get("target_element_id") or "root" for a, p in actions if a == "add_elements"]


@pytest.mark.asyncio
async def test_commentary_before_tool_moves_into_panel() -> None:
    ctrl, actions = _setup()
    session = _session()

    session.segment_state.on_answer_delta("先看下目录结构。")
    await ctrl._do_flush(session)
    assert _add_targets(actions) == ["loading_icon"]  # 过渡文字先平铺

    actions.clear()
    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    await ctrl._do_flush(session)

    # 旧正文被删除，面板连同挪进去的正文一起建立
    assert actions[0][0] == "delete_elements"
    assert actions[0][1]["element_ids"] == ["answer_0"]
    assert _add_targets(actions)[0] == "loading_icon"  # 面板本身插到 loading 前
    panel = next(p for a, p in actions if a == "add_elements")["elements"][0]
    assert panel["tag"] == "collapsible_panel"
    assert panel["element_id"] == "process_panel"
    child = panel["elements"][0]
    assert child["tag"] == "markdown"
    assert child["element_id"] == "answer_0_p"
    # 正文由 stream_element 补进去（新元素 id 必须跟着换）
    streamed = [(c.args[1], c.args[2]) for c in ctrl._client.cardkit_stream_element.await_args_list]
    assert ("answer_0_p", "先看下目录结构。") in streamed

    seg = session.segment_state.segments[0]
    assert seg.in_panel is True
    assert seg.panel_move_pending is False
    assert seg.created is True


@pytest.mark.asyncio
async def test_later_commentary_goes_straight_into_existing_panel() -> None:
    ctrl, actions = _setup()
    session = _session()

    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    await ctrl._do_flush(session)
    assert "process_panel" in " ".join(str(a) for a in actions)

    actions.clear()
    session.segment_state.on_answer_delta("接着核对版本。")
    await ctrl._do_flush(session)
    assert _add_targets(actions) == ["loading_icon"]  # 最后一段正文仍平铺

    actions.clear()
    session.tool_use.record_start("terminal", "git log")
    session.segment_state.on_tool_event(2)
    await ctrl._do_flush(session)

    moved = [p for a, p in actions if a == "add_elements"]
    assert moved and all(p["target_element_id"] == "process_panel" for p in moved)
    assert [p["element_ids"] for a, p in actions if a == "delete_elements"] == [["answer_1"]]


@pytest.mark.asyncio
async def test_promoted_text_survives_rewrite_of_open_answer() -> None:
    """宿主改写正文（新段不带旧前缀）时，已进面板的过渡文字不能被清空."""
    ctrl, _ = _setup()
    session = _session()

    session.segment_state.on_answer_delta("过渡文字")
    await ctrl._do_flush(session)
    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    await ctrl._do_flush(session)

    session.segment_state.on_answer_delta("完全不同的最终回答")
    assert session.segment_state.segments[0].text == "过渡文字"
    assert session.segment_state.segments[-1].text == "完全不同的最终回答"


@pytest.mark.asyncio
async def test_complete_card_keeps_promoted_text_in_panel() -> None:
    session = _session()
    session.segment_state.on_answer_delta("过渡文字")
    session.tool_use.record_start("terminal", "ls")
    session.tool_use.record_end("terminal", output="ok")
    session.segment_state.on_tool_event(1)
    session.segment_state.on_answer_delta("最终回答")

    card = build_complete_card(
        segments=session.active_segments(),
        all_tool_steps=session.tool_use.build_display_steps(),
        show_tool_use=True,
    )
    body = card["body"]["elements"]
    panel = next((e for e in body if e.get("tag") == "collapsible_panel"), None)
    assert panel is not None
    texts = [c.get("content") for c in panel["elements"] if c.get("tag") == "markdown"]
    assert "过渡文字" in texts
    outside = [e.get("content") for e in body if e.get("tag") == "markdown" and e is not panel]
    assert any(t == "最终回答" for t in outside)


@pytest.mark.asyncio
async def test_complete_card_without_tools_stays_flat() -> None:
    session = _session()
    session.segment_state.on_answer_delta("只有回答")
    card = build_complete_card(
        segments=session.active_segments(),
        all_tool_steps=[],
        show_tool_use=True,
    )
    body = card["body"]["elements"]
    assert not any(e.get("tag") == "collapsible_panel" for e in body)
    assert any(e.get("content") == "只有回答" for e in body)


@pytest.mark.asyncio
async def test_hidden_tools_keep_transitional_text_flat() -> None:
    """show_tool_use=False 时工具面板不渲染，过渡文字也不该被塞进空面板."""
    session = _session()
    session.segment_state.on_answer_delta("过渡文字")
    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1, promote_answers=False)
    session.segment_state.on_answer_delta("最终回答")

    assert session.segment_state.segments[0].in_panel is False
    card = build_complete_card(
        segments=session.active_segments(),
        all_tool_steps=session.tool_use.build_display_steps(),
        show_tool_use=False,
    )
    body = card["body"]["elements"]
    assert not any(e.get("tag") == "collapsible_panel" for e in body)
    assert [e.get("content") for e in body if e.get("tag") == "markdown"][:2] == ["过渡文字", "最终回答"]


@pytest.mark.asyncio
async def test_failed_move_batch_deletes_leftover_on_next_flush() -> None:
    """搬家那一批失败时，旧元素留到下一轮补删，避免正文重复."""
    ctrl, actions = _setup()
    session = _session()

    session.segment_state.on_answer_delta("过渡文字")
    await ctrl._do_flush(session)
    assert session.segment_state.segments[0].created is True

    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    ctrl._client.cardkit_batch_update.side_effect = FeishuAPIError("boom", code=300000)
    await ctrl._do_flush(session)
    assert session.stale_element_ids == {"answer_0"}

    actions.clear()
    ctrl._client.cardkit_batch_update.side_effect = None

    async def ok(card_id, payload, **kwargs):
        actions.extend((a["action"], a.get("params", {})) for a in payload)

    ctrl._client.cardkit_batch_update.side_effect = ok
    await ctrl._do_flush(session)

    deletes = [p["element_ids"] for a, p in actions if a == "delete_elements"]
    assert deletes == [["answer_0"]]
    assert session.stale_element_ids == set()
    assert session.segment_state.segments[0].created is True


@pytest.mark.asyncio
async def test_panel_title_counts_promoted_text_as_thought() -> None:
    """标题要保留“思考 N 段”，过渡正文按思考段计数."""
    ctrl, _ = _setup()
    session = _session()

    session.segment_state.on_answer_delta("第一段")
    await ctrl._do_flush(session)
    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    await ctrl._do_flush(session)

    title = ctrl._process_panel_title(session, session.tool_use.build_display_steps())
    assert "💭 1" in title
    assert "🔧 1" in title


@pytest.mark.asyncio
async def test_complete_panel_title_counts_promoted_text_as_thought() -> None:
    session = _session()
    session.segment_state.on_answer_delta("第一段")
    session.tool_use.record_start("terminal", "ls")
    session.tool_use.record_end("terminal", output="ok")
    session.segment_state.on_tool_event(1)
    session.segment_state.on_answer_delta("第二段")
    session.tool_use.record_start("terminal", "pwd")
    session.segment_state.on_tool_event(2)
    session.segment_state.on_answer_delta("最终回答")

    card = build_complete_card(
        segments=session.active_segments(),
        all_tool_steps=session.tool_use.build_display_steps(),
        show_tool_use=True,
    )
    panel = next(e for e in card["body"]["elements"] if e.get("tag") == "collapsible_panel")
    title = panel["header"]["title"]["content"]
    assert "💭 2" in title and "🔧 2" in title


@pytest.mark.asyncio
async def test_new_panel_absorbs_same_batch_children() -> None:
    """面板与本批其它过程段同批创建时，子元素要并进创建 action，不能另发 append.

    Feishu 对同批新建的元素做 append 会落到卡片根上，工具面板就漏在面板外了。
    """
    ctrl, actions = _setup()
    session = _session()

    session.segment_state.on_answer_delta("过渡文字")
    await ctrl._do_flush(session)

    actions.clear()
    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    await ctrl._do_flush(session)

    adds = [(a, p) for a, p in actions if a == "add_elements"]
    assert len(adds) == 1  # 只有建面板这一条 add
    panel = adds[0][1]["elements"][0]
    assert [c["tag"] for c in panel["elements"]] == ["markdown", "collapsible_panel"]
    assert panel["elements"][1]["element_id"] == "tools_1"
    assert not [
        p
        for a, p in actions
        if a == "add_elements" and "target_element_id" in p and p["target_element_id"] == "process_panel"
    ]


@pytest.mark.asyncio
async def test_text_after_tool_goes_straight_into_panel() -> None:
    """工具之后的正文直接进面板，不再先落正文等下一轮搬."""
    ctrl, actions = _setup()
    session = _session()

    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    await ctrl._do_flush(session)

    actions.clear()
    session.segment_state.on_answer_delta("工具之后的叙述", provisional=True)
    await ctrl._do_flush(session)

    adds = [(a, p) for a, p in actions if a == "add_elements"]
    assert len(adds) == 1 and adds[0][1]["target_element_id"] == "process_panel"


@pytest.mark.asyncio
async def test_completion_hoists_only_trailing_answer() -> None:
    session = _session()
    session.segment_state.on_answer_delta("过渡")
    session.tool_use.record_start("terminal", "ls")
    session.tool_use.record_end("terminal", output="ok")
    session.segment_state.on_tool_event(1)
    session.segment_state.on_answer_delta("最终回答", provisional=True)

    card = build_complete_card(
        segments=session.active_segments(),
        all_tool_steps=session.tool_use.build_display_steps(),
        show_tool_use=True,
    )
    body = card["body"]["elements"]
    panel = next(e for e in body if e.get("tag") == "collapsible_panel")
    assert "过渡" in str(panel)
    outside = [e.get("content") for e in body if e.get("tag") == "markdown"]
    assert outside[0] == "最终回答" and "过渡" not in outside


@pytest.mark.asyncio
async def test_text_after_split_is_still_provisional(tmp_path) -> None:
    """拆卡后 active_segments() 里没有工具，但整轮已有工具：正文仍要进面板."""
    from hermes_lark_streaming.streaming.session import SessionState

    ctrl, _ = _setup()
    session = _session()
    session.state = SessionState.STREAMING

    session.tool_use.record_start("terminal", "ls")
    session.segment_state.on_tool_event(1)
    await ctrl._do_flush(session)

    session.split_index = len(session.segment_state.segments)  # 模拟已拆卡
    turn = type("T", (), {})()
    turn.session = session
    turn.text = ""
    turn.clarify_prompt = None
    ctrl._replace_text(turn, "拆卡之后的正文")

    assert session.segment_state.segments[-1].in_panel is True
