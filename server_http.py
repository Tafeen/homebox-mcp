import os

import uvicorn

from main import global_debug_log, mcp
from request_config_middleware import HomeboxRequestConfigMiddleware

app = mcp.streamable_http_app()
app.add_middleware(HomeboxRequestConfigMiddleware)


if __name__ == "__main__":
    host = os.getenv("FASTMCP_HOST", mcp.settings.host)
    port = int(os.getenv("FASTMCP_PORT", str(mcp.settings.port)))
    global_debug_log(
        f"server_http.py: Starting Streamable HTTP server on {host}:{port}{mcp.settings.streamable_http_path}"
    )
    uvicorn.run(app, host=host, port=port)
