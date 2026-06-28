from request_config_middleware import HomeboxRequestConfigMiddleware


def _has_middleware(app, middleware_cls) -> bool:
    return any(m.cls is middleware_cls for m in app.user_middleware)


def test_streamable_http_app_has_request_config_middleware():
    from server_http import app

    assert _has_middleware(app, HomeboxRequestConfigMiddleware)


def test_streamable_http_app_exposes_mcp_route():
    from server_http import app

    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/mcp" in paths
