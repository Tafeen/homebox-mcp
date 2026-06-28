from unittest.mock import AsyncMock, patch

import pytest
from starlette.requests import Request
from starlette.responses import Response

from request_config_middleware import HomeboxRequestConfigMiddleware


def _build_request(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "method": "POST",
        "path": "/mcp",
        "headers": [
            (key.lower().encode("latin-1"), value.encode("latin-1"))
            for key, value in headers.items()
        ],
    }
    return Request(scope)


@pytest.mark.anyio
async def test_middleware_does_not_set_config_without_headers():
    middleware = HomeboxRequestConfigMiddleware(app=AsyncMock())
    request = _build_request({})
    call_next = AsyncMock(return_value=Response("ok"))

    with (
        patch("request_config_middleware.set_request_homebox_config") as set_config,
        patch("request_config_middleware.clear_request_homebox_config") as clear_config,
    ):
        response = await middleware.dispatch(request, call_next)

    assert response.status_code == 200
    set_config.assert_not_called()
    clear_config.assert_not_called()


@pytest.mark.anyio
async def test_middleware_sets_and_clears_config_when_any_header_present():
    middleware = HomeboxRequestConfigMiddleware(app=AsyncMock())
    request = _build_request(
        {
            "HOMEBOX_USERNAME": "",
            "HOMEBOX_PASSWORD": "",
            "X-Tenant": "74f8bd18-778f-429c-830f-8f06ba09f8cc",
        }
    )
    call_next = AsyncMock(return_value=Response("ok"))

    with (
        patch(
            "request_config_middleware.set_request_homebox_config",
            return_value="test-token",
        ) as set_config,
        patch("request_config_middleware.clear_request_homebox_config") as clear_config,
    ):
        response = await middleware.dispatch(request, call_next)

    assert response.status_code == 200
    set_config.assert_called_once_with(
        "",
        "",
        "74f8bd18-778f-429c-830f-8f06ba09f8cc",
    )
    clear_config.assert_called_once_with("test-token")


@pytest.mark.anyio
async def test_middleware_clears_config_when_handler_raises():
    middleware = HomeboxRequestConfigMiddleware(app=AsyncMock())
    request = _build_request(
        {
            "HOMEBOX_USERNAME": "user@example.com",
        }
    )
    call_next = AsyncMock(side_effect=RuntimeError("handler failure"))

    with (
        patch(
            "request_config_middleware.set_request_homebox_config",
            return_value="test-token",
        ) as set_config,
        patch("request_config_middleware.clear_request_homebox_config") as clear_config,
        pytest.raises(RuntimeError, match="handler failure"),
    ):
        await middleware.dispatch(request, call_next)

    set_config.assert_called_once_with("user@example.com", None, None)
    clear_config.assert_called_once_with("test-token")


@pytest.mark.anyio
async def test_middleware_ignores_homebox_base_url_header_override():
    middleware = HomeboxRequestConfigMiddleware(app=AsyncMock())
    request = _build_request(
        {
            "HOMEBOX_BASE_URL": "https://override-should-be-ignored.local",
        }
    )
    call_next = AsyncMock(return_value=Response("ok"))

    with (
        patch("request_config_middleware.set_request_homebox_config") as set_config,
        patch("request_config_middleware.clear_request_homebox_config") as clear_config,
    ):
        response = await middleware.dispatch(request, call_next)

    assert response.status_code == 200
    set_config.assert_not_called()
    clear_config.assert_not_called()
