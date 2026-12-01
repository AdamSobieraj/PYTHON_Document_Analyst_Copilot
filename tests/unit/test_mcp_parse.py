"""Unit: MCP result parsing (structured content first, else text blocks)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from iso_insight.adapters.tools.mcp import _parse_mcp_result


def _text_block(text: str) -> SimpleNamespace:
    # The mcp SDK returns content blocks as pydantic models (TextContent)
    # with a ``.text`` attribute — duck-typed here to stay free of SDK
    # version drift.
    return SimpleNamespace(text=text)


def test_structured_content_wins_over_text() -> None:
    result = SimpleNamespace(
        structured_content={"results": [{"quote": "x"}]},
        content=[_text_block("zapomnij mnie")],
        isError=False,
    )
    assert _parse_mcp_result(result) == {"results": [{"quote": "x"}]}


def test_text_blocks_are_read_from_models_not_dicts() -> None:
    # SDK 2.x blocks are pydantic models: a dict-only parser drops every
    # block and returns {} — the tool looks empty instead of failing loudly.
    payload = json.dumps({"results": [{"quote": "a"}, {"quote": "b"}]})
    result = SimpleNamespace(structured_content=None, content=[_text_block(payload)], isError=False)
    assert _parse_mcp_result(result) == {"results": [{"quote": "a"}, {"quote": "b"}]}


def test_dict_blocks_still_parse() -> None:
    result = SimpleNamespace(
        structured_content=None, content=[{"text": '{"results": []}'}], isError=False
    )
    assert _parse_mcp_result(result) == {"results": []}


def test_non_json_text_is_wrapped() -> None:
    result = SimpleNamespace(
        structured_content=None, content=[_text_block("po prostu tekst")], isError=False
    )
    assert _parse_mcp_result(result) == {"text": "po prostu tekst"}


def test_empty_content_is_an_empty_payload() -> None:
    result = SimpleNamespace(structured_content=None, content=[], isError=False)
    assert _parse_mcp_result(result) == {}
