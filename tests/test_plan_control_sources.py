"""Plan source tools send requests through the scoped HTTP client."""

from unittest.mock import AsyncMock

import pytest

from agents.tools_pkg import http_client
from tests.test_mcp_plan_tools_use_http import tools_by_name  # noqa: F401


@pytest.mark.asyncio
async def test_plan_tools(tools_by_name, monkeypatch):  # noqa: F811
    request = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(http_client, "request", request)
    await tools_by_name["plan_sources_get"]({"project_id": "p"})
    request.assert_awaited_with("GET", "/api/plan/meta/adapters", params={"project_id": "p"})
    args = {"project_id": "p", "disabled_adapters": ["aws"], "disabled_connectors": []}
    assert not (await tools_by_name["plan_sources_set"](args)).get("is_error")
    request.assert_awaited_with(
        "PATCH",
        "/api/projects/p/plan-sources",
        json={"disabledPlanSources": {"adapters": ["aws"], "connectors": []}},
    )
    request.side_effect = http_client.MCPHTTPError("details", status_code=403)
    result = await tools_by_name["plan_sources_set"](args)
    assert result["is_error"]
    assert "HTTP 403" in result["content"][0]["text"]
