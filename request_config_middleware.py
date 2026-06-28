from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from main import clear_request_homebox_config, set_request_homebox_config


class HomeboxRequestConfigMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        header_username = request.headers.get("HOMEBOX_USERNAME")
        header_password = request.headers.get("HOMEBOX_PASSWORD")
        header_collection = request.headers.get("X-Tenant")

        token = None
        if (
            header_username is not None
            or header_password is not None
            or header_collection
        ):
            token = set_request_homebox_config(
                header_username,
                header_password,
                header_collection,
            )

        try:
            return await call_next(request)
        finally:
            if token is not None:
                clear_request_homebox_config(token)
