import datetime
import os
import sys
from contextvars import ContextVar
from dataclasses import dataclass

# --- Global Debug logging setup (minimal dependencies) ---
SCRIPT_DIR_GLOBAL = os.path.dirname(os.path.abspath(__file__))
DEBUG_LOG_FILE_GLOBAL = os.path.join(SCRIPT_DIR_GLOBAL, "debug_mcp.log")

# Clear log file at start
try:
    with open(DEBUG_LOG_FILE_GLOBAL, "w") as f_global_log_clear:
        f_global_log_clear.write(
            f"{datetime.datetime.now()}: Log cleared for new session (global try).\n"
        )
except Exception as e_global_clear:
    sys.stderr.write(f"Initial log clear FAILED: {e_global_clear!s}\n")
    # Continue anyway, maybe append will work


def global_debug_log(message):
    try:
        with open(DEBUG_LOG_FILE_GLOBAL, "a") as f_global_log:
            f_global_log.write(f"{datetime.datetime.now()}: {message}\n")
    except Exception as e_global_log:
        sys.stderr.write(
            f"Global debug logging to {DEBUG_LOG_FILE_GLOBAL} FAILED: {e_global_log!s}\n"
        )
        sys.stderr.write(f"Original global message: {message}\n")


global_debug_log("main.py: Script execution started (top level).")

try:
    import psutil  # For getting parent process information

    parent_process = psutil.Process(os.getppid())
    parent_process_name = parent_process.name()
    parent_process_cmdline = " ".join(parent_process.cmdline())
    global_debug_log(
        f"main.py: Script launched by parent process: Name='{parent_process_name}', CMD='{parent_process_cmdline}', PID={os.getppid()}"
    )
except Exception as e_psutil:
    global_debug_log(
        f"main.py: Could not get parent process info: {e_psutil!s}. psutil might be missing."
    )
    sys.stderr.write(
        f"Could not get parent process info: {e_psutil!s}. Consider installing psutil.\n"
    )


try:
    # All other imports and the rest of the script go here
    import asyncio
    import re
    from typing import Any

    import httpx
    from dotenv import load_dotenv
    from mcp.server.fastmcp import FastMCP

    # Import our modular data models
    from models import (
        ProductIdentifiers,
        ProductIdentity,
        ProductLocation,
        ProductMetadata,
        ProductParentItem,
        ProductStatus,
        PurchaseDetails,
    )

    global_debug_log("main.py: Core imports successful.")

    # Explicitly load .env from the script's directory
    dotenv_path = os.path.join(SCRIPT_DIR_GLOBAL, ".env")
    loaded_dotenv = load_dotenv(dotenv_path=dotenv_path)
    global_debug_log(
        f"main.py: Attempted to load .env from {dotenv_path}. Success: {loaded_dotenv}"
    )
    global_debug_log(f"main.py: Current CWD: {os.getcwd()}")

    env_base_url = os.getenv("HOMEBOX_BASE_URL")
    env_username = os.getenv("HOMEBOX_USERNAME")
    env_password = os.getenv("HOMEBOX_PASSWORD")

    global_debug_log(f"main.py: HOMEBOX_BASE_URL from env: {env_base_url}")
    global_debug_log(
        f"main.py: HOMEBOX_USERNAME from env (is set): {bool(env_username)}"
    )
    global_debug_log(
        f"main.py: HOMEBOX_PASSWORD from env (is set): {bool(env_password)}"
    )

    @dataclass(frozen=True)
    class HomeboxConfig:
        base_url: str
        username: str
        password: str
        collection: str | None = None

    REQUEST_HOMEBOX_CONFIG: ContextVar[HomeboxConfig | None] = ContextVar(
        "homebox_request_config", default=None
    )

    def set_request_homebox_config(
        username: str | None,
        password: str | None,
        collection: str | None,
    ):
        resolved_base_url = os.getenv("HOMEBOX_BASE_URL") or "https://homebox"
        resolved_username = username or os.getenv("HOMEBOX_USERNAME") or ""
        resolved_password = password or os.getenv("HOMEBOX_PASSWORD") or ""
        resolved_collection = collection or None
        return REQUEST_HOMEBOX_CONFIG.set(
            HomeboxConfig(
                base_url=resolved_base_url,
                username=resolved_username,
                password=resolved_password,
                collection=resolved_collection,
            )
        )

    def clear_request_homebox_config(token) -> None:
        REQUEST_HOMEBOX_CONFIG.reset(token)

    def _resolve_homebox_config() -> HomeboxConfig:
        config = REQUEST_HOMEBOX_CONFIG.get()
        if config is not None:
            if not config.username or not config.password:
                raise RuntimeError(
                    "HOMEBOX_USERNAME or HOMEBOX_PASSWORD not found for this request."
                )
            return config

        base_url = os.getenv("HOMEBOX_BASE_URL") or "https://homebox"
        username = os.getenv("HOMEBOX_USERNAME")
        password = os.getenv("HOMEBOX_PASSWORD")

        if not username or not password:
            raise RuntimeError(
                "HOMEBOX_USERNAME or HOMEBOX_PASSWORD not found. Check server logs or .env settings."
            )

        return HomeboxConfig(base_url=base_url, username=username, password=password)

    mcp = FastMCP(
        name="HomeboxMCP",
        log_level="ERROR",
    )

    global_debug_log("main.py: FastMCP server initialized.")

    # Shared authentication states per Homebox config
    HOMEBOX_AUTH_STATES: dict[tuple[str, str, str], dict[str, str | None]] = {}
    HOMEBOX_ENTITIES_ENDPOINT = "/api/v1/entities"
    HOMEBOX_TAGS_ENDPOINT = "/api/v1/tags"

    GENERAL_TAG_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
        ("Electronics", ("electronics", "electronic", "gadget", "device")),
        (
            "Computer",
            (
                "computer",
                "pc",
                "desktop",
                "laptop",
                "notebook",
                "macbook",
                "chromebook",
                "monitor",
                "keyboard",
                "mouse",
                "printer",
                "router",
            ),
        ),
        (
            "Mobile",
            ("phone", "iphone", "android", "mobile", "smartphone", "tablet", "ipad"),
        ),
        ("Audio", ("audio", "speaker", "headphone", "earbud", "microphone", "amp")),
        ("Video", ("video", "camera", "tv", "television", "projector", "display")),
        (
            "Appliance",
            (
                "appliance",
                "vacuum",
                "washer",
                "dryer",
                "fridge",
                "refrigerator",
                "oven",
                "microwave",
            ),
        ),
        (
            "Furniture",
            ("furniture", "chair", "desk", "table", "sofa", "shelf", "cabinet"),
        ),
        (
            "Tool",
            ("tool", "drill", "saw", "hammer", "wrench", "screwdriver", "multimeter"),
        ),
        (
            "Kitchen",
            ("kitchen", "cookware", "pan", "pot", "blender", "toaster", "mixer"),
        ),
        ("Office", ("office", "stationery", "notebook", "paper", "filing", "document")),
        (
            "Vehicle",
            ("vehicle", "car", "bike", "bicycle", "motorcycle", "automotive", "tire"),
        ),
        ("Garden", ("garden", "lawn", "plant", "mower", "hose", "outdoor", "yard")),
        ("Book", ("book", "ebook", "novel", "manual", "textbook", "magazine")),
        (
            "Clothing",
            ("clothing", "shirt", "jacket", "shoe", "boots", "apparel", "wear"),
        ),
        (
            "Sports",
            ("sport", "fitness", "gym", "bicycle", "ball", "helmet", "exercise"),
        ),
    ]

    def _get_auth_state(config: HomeboxConfig) -> dict[str, str | None]:
        key = (config.base_url, config.username, config.password)
        if key not in HOMEBOX_AUTH_STATES:
            HOMEBOX_AUTH_STATES[key] = {
                "token": None,
                "attachment_token": None,
                "expires_at": None,
            }
        return HOMEBOX_AUTH_STATES[key]

    def _dedupe_preserving_order(values: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for value in values:
            if value and value not in seen:
                seen.add(value)
                result.append(value)
        return result

    def _normalize_tag_name(name: str) -> str:
        return re.sub(r"\s+", " ", name).strip()

    def _normalize_tag_lookup_key(name: str) -> str:
        return _normalize_tag_name(name).casefold()

    def _coerce_string_list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            cleaned_value = _normalize_tag_name(value)
            return [cleaned_value] if cleaned_value else []
        if isinstance(value, list):
            cleaned_values = []
            for entry in value:
                if isinstance(entry, str):
                    cleaned_entry = _normalize_tag_name(entry)
                    if cleaned_entry:
                        cleaned_values.append(cleaned_entry)
            return cleaned_values
        return []

    def _metadata_includes_tag_input(source: dict[str, Any] | None) -> bool:
        if not isinstance(source, dict):
            return False
        return any(
            key in source
            for key in (
                "tag_ids",
                "tagIds",
                "tag_names",
                "tagNames",
                "tags",
            )
        )

    def _extract_existing_tag_ids(entity_data: dict[str, Any]) -> list[str]:
        if not isinstance(entity_data, dict):
            return []

        direct_tag_ids = entity_data.get("tagIds")
        if isinstance(direct_tag_ids, list):
            return [tag_id for tag_id in direct_tag_ids if isinstance(tag_id, str)]

        tags = entity_data.get("tags")
        if isinstance(tags, list):
            return [
                tag["id"]
                for tag in tags
                if isinstance(tag, dict) and isinstance(tag.get("id"), str)
            ]

        return []

    def _extract_existing_field(entity_data: dict[str, Any], key: str) -> Any:
        """Read a field from a Homebox entity response, tolerating nesting.

        Only v0.26+ entity shapes are supported.
        """
        if not isinstance(entity_data, dict):
            return None

        alias_map = {
            "name": ("name",),
            "description": ("description",),
            "manufacturer": ("manufacturer",),
            "notes": ("notes",),
            "parentId": ("parentId",),
        }
        for alias in alias_map.get(key, (key,)):
            if alias in entity_data and entity_data[alias] is not None:
                return entity_data[alias]
        return None

    def _infer_general_tags(
        name: str | None,
        description: str | None,
        manufacturer: str | None,
        notes: str | None,
    ) -> list[str]:
        text_parts = [name, description, manufacturer, notes]
        combined_text = " ".join(part for part in text_parts if part).casefold()
        if not combined_text:
            return []

        inferred: list[str] = []
        for tag_name, keywords in GENERAL_TAG_KEYWORDS:
            if any(
                re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", combined_text)
                for keyword in keywords
            ):
                inferred.append(tag_name)
            if len(inferred) >= 3:
                break
        return inferred

    def _extract_tag_records(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return [record for record in payload if isinstance(record, dict)]
        if isinstance(payload, dict):
            for key in ("items", "tags", "data"):
                records = payload.get(key)
                if isinstance(records, list):
                    return [record for record in records if isinstance(record, dict)]
        return []

    def _homebox_error_status(error: str) -> int | None:
        """Extract an HTTP status code from _execute_homebox_api_call error text."""
        match = re.search(r": (\d{3}) -", error)
        if not match:
            return None
        return int(match.group(1))

    def _is_retryable_creation_error(result: httpx.Response | str) -> bool:
        """Creation fallbacks only apply to Homebox HTTP 4xx/5xx responses."""
        if not isinstance(result, str):
            return False
        status = _homebox_error_status(result)
        return status is not None and status >= 400

    def _extract_item_location_id(item_data: dict[str, Any]) -> str | None:
        """Read the parent ID from a Homebox v0.26+ entity response.

        `parentId` is the direct field on the unified entities API; `parent.id`
        is the nested reference returned when the parent is expanded.
        """
        parent_id = item_data.get("parentId")
        if isinstance(parent_id, str) and parent_id:
            return parent_id

        parent = item_data.get("parent")
        if isinstance(parent, dict):
            nested_id = parent.get("id")
            if isinstance(nested_id, str) and nested_id:
                return nested_id

        return None

    def _fields_match(
        existing_field: dict[str, Any], intended_field: dict[str, Any]
    ) -> bool:
        """Compare custom fields by name and value, tolerating Homebox value coercion."""
        existing_name = str(existing_field.get("name") or "").casefold()
        intended_name = str(intended_field.get("name") or "").casefold()
        if not existing_name or existing_name != intended_name:
            return False
        return str(existing_field.get("value")) == str(intended_field.get("value"))

    def _custom_fields_need_fallback(
        existing_fields: Any, intended_fields: list[dict[str, Any]]
    ) -> bool:
        """Return True when at least one intended custom field is missing."""
        if not intended_fields:
            return False
        if not isinstance(existing_fields, list):
            return True
        existing_dicts = [field for field in existing_fields if isinstance(field, dict)]
        return any(
            not any(_fields_match(existing, intended) for existing in existing_dicts)
            for intended in intended_fields
            if isinstance(intended, dict)
        )

    def _merge_custom_fields(
        existing_fields: Any, intended_fields: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Merge intended custom fields into Homebox's existing field list by name."""
        merged = (
            [field for field in existing_fields if isinstance(field, dict)]
            if isinstance(existing_fields, list)
            else []
        )
        index_by_name = {
            str(field.get("name") or "").casefold(): index
            for index, field in enumerate(merged)
            if field.get("name")
        }
        for intended in intended_fields:
            if not isinstance(intended, dict):
                continue
            field_name = str(intended.get("name") or "").casefold()
            if field_name and field_name in index_by_name:
                merged[index_by_name[field_name]] = intended
            else:
                merged.append(intended)
        return merged

    async def _create_item_with_fallbacks(
        item_name: str, create_payload: dict[str, Any]
    ) -> httpx.Response | str:
        """Create an item, then retry with fields/assetId removed for Homebox compatibility."""
        attempted_payloads: list[dict[str, Any]] = [dict(create_payload)]
        if "fields" in create_payload:
            without_fields = dict(create_payload)
            without_fields.pop("fields", None)
            attempted_payloads.append(without_fields)
        if "assetId" in create_payload:
            without_asset = dict(attempted_payloads[-1])
            without_asset.pop("assetId", None)
            attempted_payloads.append(without_asset)

        last_result: httpx.Response | str = "Failed to create item."
        seen_payloads: set[tuple[tuple[str, str], ...]] = set()
        for attempt_number, payload in enumerate(attempted_payloads, start=1):
            fingerprint = tuple(
                sorted((key, repr(value)) for key, value in payload.items())
            )
            if fingerprint in seen_payloads:
                continue
            seen_payloads.add(fingerprint)

            global_debug_log(
                "main.py: Creating entity with fallback attempt "
                f"{attempt_number}: keys={list(payload.keys())}"
            )
            last_result = await _execute_homebox_api_call(
                "POST",
                HOMEBOX_ENTITIES_ENDPOINT,
                f"creating product '{item_name}'",
                json_data=payload,
            )
            if not _is_retryable_creation_error(last_result):
                return last_result

        return last_result

    async def _apply_custom_field_fallback(
        item_id: str, intended_fields: list[dict[str, Any]]
    ) -> dict[str, Any] | str:
        """Fetch and patch custom fields when Homebox ignored them during creation."""
        get_item_result = await _execute_homebox_api_call(
            "GET",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{item_id}",
            f"fetching entity {item_id} for field fallback",
        )
        if isinstance(get_item_result, str):
            return get_item_result

        existing_data = get_item_result.json()
        if not _custom_fields_need_fallback(
            existing_data.get("fields"), intended_fields
        ):
            return existing_data

        merged_fields = _merge_custom_fields(
            existing_data.get("fields"), intended_fields
        )
        patched_payload = dict(existing_data)
        patched_payload["fields"] = merged_fields

        patch_result = await _execute_homebox_api_call(
            "PUT",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{item_id}",
            f"patching custom fields for product ID '{item_id}'",
            json_data=patched_payload,
        )
        if isinstance(patch_result, str):
            return patch_result
        return patch_result.json()

    async def _fetch_homebox_tags() -> list[dict[str, Any]] | str:
        result = await _execute_homebox_api_call(
            "GET", HOMEBOX_TAGS_ENDPOINT, "listing tags"
        )
        if isinstance(result, str):
            return result
        return _extract_tag_records(result.json())

    async def _ensure_tags_exist(tag_names: list[str]) -> list[str] | str:
        normalized_names = _dedupe_preserving_order(
            [
                _normalize_tag_name(name)
                for name in tag_names
                if _normalize_tag_name(name)
            ]
        )
        if not normalized_names:
            return []

        tags_result = await _fetch_homebox_tags()
        if isinstance(tags_result, str):
            return tags_result

        existing_tags = {
            _normalize_tag_lookup_key(tag.get("name", "")): tag
            for tag in tags_result
            if isinstance(tag.get("name"), str)
        }

        resolved_ids: list[str] = []
        for tag_name in normalized_names:
            lookup_key = _normalize_tag_lookup_key(tag_name)
            existing_tag = existing_tags.get(lookup_key)
            if existing_tag and isinstance(existing_tag.get("id"), str):
                resolved_ids.append(existing_tag["id"])
                continue

            create_result = await _execute_homebox_api_call(
                "POST",
                HOMEBOX_TAGS_ENDPOINT,
                f"creating tag '{tag_name}'",
                json_data={"name": tag_name},
            )
            if isinstance(create_result, str):
                refresh_tags_result = await _fetch_homebox_tags()
                if isinstance(refresh_tags_result, str):
                    return create_result

                existing_tags = {
                    _normalize_tag_lookup_key(tag.get("name", "")): tag
                    for tag in refresh_tags_result
                    if isinstance(tag.get("name"), str)
                }
                existing_tag = existing_tags.get(lookup_key)
                if not existing_tag or not isinstance(existing_tag.get("id"), str):
                    return create_result
                resolved_ids.append(existing_tag["id"])
                continue

            created_tag = create_result.json()
            created_tag_id = created_tag.get("id")
            if not isinstance(created_tag_id, str):
                return f"Failed to create tag '{tag_name}' or retrieve its ID."
            resolved_ids.append(created_tag_id)
            existing_tags[lookup_key] = created_tag

        return _dedupe_preserving_order(resolved_ids)

    async def _resolve_tag_ids(
        *,
        existing_entity: dict[str, Any] | None,
        explicit_tag_ids: list[str],
        explicit_tag_names: list[str],
        inferred_tag_names: list[str],
        preserve_existing: bool,
    ) -> list[str] | str:
        resolved_ids: list[str] = []
        if preserve_existing and existing_entity:
            resolved_ids.extend(_extract_existing_tag_ids(existing_entity))

        resolved_ids.extend(explicit_tag_ids)

        tag_names_to_resolve = _dedupe_preserving_order(
            explicit_tag_names + inferred_tag_names
        )
        if tag_names_to_resolve:
            names_result = await _ensure_tags_exist(tag_names_to_resolve)
            if isinstance(names_result, str):
                return names_result
            resolved_ids.extend(names_result)

        return _dedupe_preserving_order(resolved_ids)

    async def _login_homebox(config: HomeboxConfig, auth_state: dict[str, str | None]):
        """Logs in to Homebox and updates the shared auth state."""
        global_debug_log(
            "main.py: _login_homebox: Attempting login for provided Homebox config."
        )
        login_url = f"{config.base_url}/api/v1/users/login"
        payload = {
            "username": config.username,
            "password": config.password,
            "stayLoggedIn": False,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "*/*",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:146.0) Gecko/20100101 Firefox/146.0",
        }

        async with httpx.AsyncClient(timeout=30.0) as client:
            try:
                response = await client.post(login_url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
                auth_state["token"] = data.get("token")
                auth_state["attachment_token"] = data.get("attachmentToken")
                auth_state["expires_at"] = data.get("expiresAt")
                global_debug_log("main.py: _login_homebox: Login successful.")
            except Exception as e:
                global_debug_log(f"main.py: _login_homebox: Login failed: {e!s}")
                raise

    async def _make_homebox_request(
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
    ) -> httpx.Response:
        config = _resolve_homebox_config()
        auth_state = _get_auth_state(config)
        log_message_brief = (
            f"main.py: _make_homebox_request called: {method} {endpoint}"
        )
        if json_data and (method.upper() == "POST" or method.upper() == "PUT"):
            log_message_brief += " with payload."
        global_debug_log(log_message_brief)

        # Ensure we are logged in
        if not auth_state["token"]:
            await _login_homebox(config, auth_state)

        # Homebox v0.26+ returns a `token` value that already includes the
        # `Bearer ` prefix — use it directly as the Authorization header value.
        headers = {
            "Accept": "application/json",
            "Authorization": auth_state["token"] or "",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:146.0) Gecko/20100101 Firefox/146.0",
        }
        if config.collection:
            # Homebox uses X-Tenant to select which collection/group to target.
            headers["X-Tenant"] = config.collection

        async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
            url = f"{config.base_url}{endpoint}"
            global_debug_log(f"main.py: _make_homebox_request: Requesting URL: {url}")

            try:
                response = await client.request(
                    method=method.upper(),
                    url=url,
                    headers=headers,
                    params=params,
                    json=json_data,
                )

                # If we get a 401, maybe the token expired. Try logging in again once.
                if response.status_code == 401:
                    global_debug_log(
                        "main.py: _make_homebox_request: Received 401, attempting re-login."
                    )
                    await _login_homebox(config, auth_state)
                    # Update Authorization header with the fresh token
                    # (token includes the `Bearer ` prefix already).
                    client.headers["Authorization"] = auth_state["token"] or ""
                    response = await client.request(
                        method=method.upper(),
                        url=url,
                        headers=headers,
                        params=params,
                        json=json_data,
                    )

            except Exception as e:
                global_debug_log(
                    f"main.py: _make_homebox_request request failed: {e!s}"
                )
                raise

            global_debug_log(
                f"main.py: _make_homebox_request response status: {response.status_code} for URL: {url}"
            )
            return response

    async def _execute_homebox_api_call(
        method: str,
        endpoint: str,
        action_description: str,
        params: dict[str, Any] | None = None,
        json_data: dict[str, Any] | None = None,
    ) -> httpx.Response | str:
        """
        Wraps _make_homebox_request to provide standardized error handling.
        Returns httpx.Response on success, or an error string on failure.
        """
        log_context = f"main.py: _execute_homebox_api_call ({action_description})"
        # Sensitive data in json_data is not logged here to keep logs cleaner.
        # _make_homebox_request logs method, endpoint, and presence of params/json_data.
        try:
            response = await _make_homebox_request(method, endpoint, params, json_data)

            # For DELETE 204, it's a success without content, raise_for_status won't trigger.
            if method.upper() == "DELETE" and response.status_code == 204:
                global_debug_log(f"{log_context} - Success (204 No Content).")
                return response

            response.raise_for_status()  # Raises HTTPStatusError for 4xx/5xx responses.
            global_debug_log(f"{log_context} - Success. Status: {response.status_code}")
            return response
        except httpx.HTTPStatusError as e:
            error_msg = f"Error {action_description}: {e.response.status_code} - {e.response.text}"
            global_debug_log(f"{log_context} - HTTPStatusError: {error_msg}")
            return error_msg
        except httpx.RequestError as e:
            error_msg = f"Request error {action_description}: {e}"
            global_debug_log(f"{log_context} - RequestError: {error_msg}")
            return error_msg
        except Exception as e:
            error_msg = (
                f"An unexpected error occurred while {action_description}: {e!s}"
            )
            global_debug_log(f"{log_context} - Exception: {error_msg}")
            return error_msg

    def _split_non_empty_terms(value: str | None) -> list[str]:
        if not value:
            return []
        return [term.strip() for term in value.split() if term.strip()]

    def _extract_item_value(item: dict[str, Any], keys: list[str]) -> str:
        for key in keys:
            value = item.get(key)
            if value is not None:
                return str(value)
        return ""

    async def _search_items_by_query_terms(
        terms: list[str],
    ) -> list[dict[str, Any]] | str:
        if not terms:
            return []

        if len(terms) == 1:
            result = await _execute_homebox_api_call(
                method="GET",
                endpoint=HOMEBOX_ENTITIES_ENDPOINT,
                action_description=f"searching for term '{terms[0]}'",
                params={"q": terms[0]},
            )
            if isinstance(result, str):
                return result
            return result.json().get("items", [])

        global_debug_log(
            f"main.py: _search_items_by_query_terms: running parallel searches for {terms}"
        )

        async def search_single_term(term: str) -> list[dict[str, Any]]:
            result = await _execute_homebox_api_call(
                method="GET",
                endpoint=HOMEBOX_ENTITIES_ENDPOINT,
                action_description=f"searching for term '{term}'",
                params={"q": term},
            )
            if isinstance(result, str):
                return []
            return result.json().get("items", [])

        all_results = await asyncio.gather(
            *[search_single_term(term) for term in terms]
        )

        seen_ids: set[str] = set()
        combined_items: list[dict[str, Any]] = []
        for items in all_results:
            for item in items:
                item_id = item.get("id")
                if item_id and item_id not in seen_ids:
                    seen_ids.add(item_id)
                    combined_items.append(item)

        return combined_items

    def _item_matches_search_filters(
        item: dict[str, Any],
        *,
        item_id: str | None,
        name: str | None,
        asset_id: str | None,
        serial_number: str | None,
        model_number: str | None,
        manufacturer: str | None,
        query: str | None,
    ) -> bool:
        normalized_id = (item_id or "").strip().casefold()
        if normalized_id:
            item_value = _extract_item_value(item, ["id"]).strip().casefold()
            if item_value != normalized_id:
                return False

        filter_mapping = {
            "name": (name, ["name"]),
            "asset_id": (asset_id, ["assetId", "asset_id"]),
            "serial_number": (serial_number, ["serialNumber", "serial_number"]),
            "model_number": (model_number, ["modelNumber", "model_number"]),
            "manufacturer": (manufacturer, ["manufacturer"]),
        }

        for filter_name, (filter_value, item_keys) in filter_mapping.items():
            normalized_filter = (filter_value or "").strip().casefold()
            if not normalized_filter:
                continue
            item_value = _extract_item_value(item, item_keys).casefold()
            if normalized_filter not in item_value:
                global_debug_log(
                    f"main.py: search_products filtered out item '{item.get('id')}' by {filter_name}"
                )
                return False

        normalized_query = (query or "").strip().casefold()
        if normalized_query:
            query_haystack = " ".join(
                [
                    _extract_item_value(item, ["name"]),
                    _extract_item_value(item, ["description"]),
                    _extract_item_value(item, ["manufacturer"]),
                    _extract_item_value(item, ["modelNumber", "model_number"]),
                    _extract_item_value(item, ["serialNumber", "serial_number"]),
                    _extract_item_value(item, ["assetId", "asset_id"]),
                ]
            ).casefold()
            query_terms = _split_non_empty_terms(normalized_query)
            if not all(term.casefold() in query_haystack for term in query_terms):
                return False

        return True

    @mcp.tool()
    async def search_products(
        name: str | None = None,
        item_id: str | None = None,
        asset_id: str | None = None,
        serial_number: str | None = None,
        model_number: str | None = None,
        manufacturer: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]] | str:
        """Search products using Homebox query + local filters.

        Provide at least one filter. `name` is split into terms and each term
        is queried in parallel when no other strict filter is provided.
        """
        global_debug_log(
            "main.py: search_products called with "
            f"name={name}, item_id={item_id}, asset_id={asset_id}, "
            f"serial_number={serial_number}, model_number={model_number}, "
            f"manufacturer={manufacturer}, query={query}"
        )

        provided_filters = [
            name,
            item_id,
            asset_id,
            serial_number,
            model_number,
            manufacturer,
            query,
        ]
        if not any(value for value in provided_filters):
            return (
                "Error: Provide at least one filter "
                "(name, item_id, asset_id, serial_number, model_number, "
                "manufacturer, or query)."
            )

        # Name-only searches split the phrase and query each term in parallel
        # to surface the broadest set of candidate matches.
        only_name_filter = bool(name) and not any(
            [item_id, asset_id, serial_number, model_number, manufacturer, query]
        )
        if only_name_filter:
            search_terms = _split_non_empty_terms(name)
            if not search_terms:
                return "Error: No valid search terms provided."
            search_result = await _search_items_by_query_terms(search_terms)
            if isinstance(search_result, str):
                return search_result
            global_debug_log(
                "main.py: search_products (name-only mode) returned "
                f"{len(search_result)} items from {len(search_terms)} terms"
            )
            return search_result

        # Build query terms from all text filters to keep remote search efficient,
        # then apply strict local filtering by the provided fields.
        query_terms: list[str] = []
        for raw_value in [
            name,
            asset_id,
            serial_number,
            model_number,
            manufacturer,
            query,
        ]:
            query_terms.extend(_split_non_empty_terms(raw_value))

        candidate_items: list[dict[str, Any]] = []

        if query_terms:
            search_result = await _search_items_by_query_terms(
                _dedupe_preserving_order(query_terms)
            )
            if isinstance(search_result, str):
                return search_result
            candidate_items = search_result

        # If only item_id was provided (or no query term produced a hit),
        # fetch the product directly by ID and include it in candidate matching.
        if item_id and (not query_terms or not candidate_items):
            item_result = await _execute_homebox_api_call(
                method="GET",
                endpoint=f"{HOMEBOX_ENTITIES_ENDPOINT}/{item_id}",
                action_description=f"fetching product by ID '{item_id}'",
            )
            if isinstance(item_result, str):
                # Avoid turning missing ID into hard failure when used with other filters.
                if not query_terms:
                    return item_result
            else:
                candidate_items.append(item_result.json())

        deduped_candidates: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in candidate_items:
            current_id = str(item.get("id") or "")
            if current_id and current_id in seen_ids:
                continue
            if current_id:
                seen_ids.add(current_id)
            deduped_candidates.append(item)

        filtered_items = [
            item
            for item in deduped_candidates
            if _item_matches_search_filters(
                item,
                item_id=item_id,
                name=name,
                asset_id=asset_id,
                serial_number=serial_number,
                model_number=model_number,
                manufacturer=manufacturer,
                query=query,
            )
        ]

        global_debug_log(
            "main.py: search_products returning "
            f"{len(filtered_items)} items after filtering "
            f"({len(deduped_candidates)} candidates)"
        )
        return filtered_items

    # Helper function to consolidate update parameters from dataclasses
    def _build_update_params(
        identity: ProductIdentity | None = None,
        identifiers: ProductIdentifiers | None = None,
        purchase: PurchaseDetails | None = None,
        metadata: ProductMetadata | None = None,
        status: ProductStatus | None = None,
        location_id: str | None = None,
    ) -> dict[str, Any]:
        """Build update parameters dictionary from dataclass objects."""
        params: dict[str, Any] = {}
        if not any([identity, identifiers, purchase, metadata, status, location_id]):
            return params

        # Identity fields
        if identity:
            if identity.asset_id:
                params["asset_id"] = identity.asset_id
            if identity.description:
                params["description"] = identity.description

        # Identifiers fields
        if identifiers:
            if identifiers.serial_number:
                params["serial_number"] = identifiers.serial_number
            if identifiers.model_number:
                params["model_number"] = identifiers.model_number
            if identifiers.manufacturer:
                params["manufacturer"] = identifiers.manufacturer

        # Purchase fields
        if purchase:
            if purchase.price is not None:
                params["purchase_price"] = purchase.price
            if purchase.seller:
                params["purchase_from"] = purchase.seller
            if purchase.date:
                params["purchase_time"] = purchase.date
            if purchase.warranty_expires:
                params["warranty_expires"] = purchase.warranty_expires

        # Metadata fields
        if metadata:
            if metadata.quantity is not None:
                params["quantity"] = metadata.quantity
            if metadata.notes:
                params["notes"] = metadata.notes
            if metadata.custom_fields:
                params["fields"] = metadata.custom_fields

        # Status fields
        if status:
            if status.archived is not None:
                params["archived"] = status.archived
            if status.insured is not None:
                params["insured"] = status.insured
            if status.lifetime_warranty is not None:
                params["lifetime_warranty"] = status.lifetime_warranty

        # Location
        if location_id:
            params["location_id"] = location_id

        return params

    def _first_non_empty(source: dict[str, Any], keys: list[str]) -> Any:
        """Return first non-None value found under any key."""
        for key in keys:
            if key in source and source[key] is not None:
                return source[key]
        return None

    def _normalize_identity_payload(source: dict[str, Any] | None) -> dict[str, Any]:
        source = source or {}
        normalized: dict[str, Any] = {}

        name = _first_non_empty(source, ["name", "title", "new_name"])
        if name is not None:
            normalized["name"] = name

        description = _first_non_empty(source, ["description"])
        if description is not None:
            normalized["description"] = description

        asset_id = _first_non_empty(source, ["asset_id", "assetId"])
        if asset_id is not None:
            normalized["asset_id"] = asset_id

        return normalized

    def _normalize_location_payload(source: dict[str, Any] | None) -> dict[str, Any]:
        source = source or {}
        normalized: dict[str, Any] = {}

        location_id = _first_non_empty(source, ["id"])
        if location_id is not None:
            normalized["id"] = location_id

        location_name = _first_non_empty(source, ["name"])
        if location_name is not None:
            normalized["name"] = location_name

        return normalized

    def _normalize_parent_item_payload(source: dict[str, Any] | None) -> dict[str, Any]:
        source = source or {}
        normalized: dict[str, Any] = {}

        parent_id = _first_non_empty(source, ["id"])
        if parent_id is not None:
            normalized["id"] = parent_id

        parent_name = _first_non_empty(source, ["name"])
        if parent_name is not None:
            normalized["name"] = parent_name

        return normalized

    def _normalize_identifiers_payload(source: dict[str, Any] | None) -> dict[str, Any]:
        source = source or {}
        normalized: dict[str, Any] = {}

        serial_number = _first_non_empty(source, ["serial_number", "serialNumber"])
        if serial_number is not None:
            normalized["serial_number"] = serial_number

        model_number = _first_non_empty(source, ["model_number", "modelNumber"])
        if model_number is not None:
            normalized["model_number"] = model_number

        manufacturer = _first_non_empty(source, ["manufacturer"])
        if manufacturer is not None:
            normalized["manufacturer"] = manufacturer

        return normalized

    def _normalize_purchase_payload(source: dict[str, Any] | None) -> dict[str, Any]:
        source = source or {}
        normalized: dict[str, Any] = {}

        price = _first_non_empty(source, ["price", "purchase_price", "purchasePrice"])
        if price is not None:
            normalized["price"] = price

        seller = _first_non_empty(source, ["seller", "purchase_from", "purchaseFrom"])
        if seller is not None:
            normalized["seller"] = seller

        date = _first_non_empty(source, ["date", "purchase_time", "purchaseTime"])
        if date is not None:
            normalized["date"] = date

        warranty_expires = _first_non_empty(
            source, ["warranty_expires", "warrantyExpires"]
        )
        if warranty_expires is not None:
            normalized["warranty_expires"] = warranty_expires

        return normalized

    def _normalize_metadata_payload(source: dict[str, Any] | None) -> dict[str, Any]:
        source = source or {}
        normalized: dict[str, Any] = {}

        quantity = _first_non_empty(source, ["quantity"])
        if quantity is not None:
            normalized["quantity"] = quantity

        tag_ids = _first_non_empty(source, ["tag_ids", "tagIds"])
        if tag_ids is not None:
            normalized["tag_ids"] = _coerce_string_list(tag_ids)

        tag_names = _first_non_empty(source, ["tag_names", "tagNames", "tags"])
        if tag_names is not None:
            normalized["tag_names"] = _coerce_string_list(tag_names)

        notes = _first_non_empty(source, ["notes"])
        if notes is not None:
            normalized["notes"] = notes

        custom_fields = _first_non_empty(source, ["custom_fields", "fields"])
        if custom_fields is not None:
            normalized["custom_fields"] = custom_fields

        return normalized

    def _normalize_status_payload(source: dict[str, Any] | None) -> dict[str, Any]:
        source = source or {}
        normalized: dict[str, Any] = {}

        archived = _first_non_empty(source, ["archived"])
        if archived is not None:
            normalized["archived"] = archived

        insured = _first_non_empty(source, ["insured"])
        if insured is not None:
            normalized["insured"] = insured

        lifetime_warranty = _first_non_empty(
            source, ["lifetime_warranty", "lifetimeWarranty"]
        )
        if lifetime_warranty is not None:
            normalized["lifetime_warranty"] = lifetime_warranty

        return normalized

    def _coerce_bulk_item_to_grouped_payload(
        item_data: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        """Normalize a bulk item entry to the grouped payload shape."""

        grouped_identity = item_data.get("identity")
        grouped_location = item_data.get("location")
        grouped_parent_item = item_data.get("parent_item")
        grouped_identifiers = item_data.get("identifiers")
        grouped_purchase = item_data.get("purchase")
        grouped_metadata = item_data.get("metadata")
        grouped_status = item_data.get("status")

        identity_source = (
            grouped_identity if isinstance(grouped_identity, dict) else item_data
        )
        location_source = (
            grouped_location if isinstance(grouped_location, dict) else item_data
        )
        parent_item_source = (
            grouped_parent_item if isinstance(grouped_parent_item, dict) else item_data
        )
        identifiers_source = (
            grouped_identifiers if isinstance(grouped_identifiers, dict) else item_data
        )
        purchase_source = (
            grouped_purchase if isinstance(grouped_purchase, dict) else item_data
        )
        metadata_source = (
            grouped_metadata if isinstance(grouped_metadata, dict) else item_data
        )
        status_source = (
            grouped_status if isinstance(grouped_status, dict) else item_data
        )

        payload: dict[str, dict[str, Any]] = {
            "identity": _normalize_identity_payload(identity_source),
            "location": _normalize_location_payload(location_source),
        }

        parent_item_payload = _normalize_parent_item_payload(parent_item_source)
        if parent_item_payload:
            payload["parent_item"] = parent_item_payload

        identifiers_payload = _normalize_identifiers_payload(identifiers_source)
        purchase_payload = _normalize_purchase_payload(purchase_source)
        metadata_payload = _normalize_metadata_payload(metadata_source)
        status_payload = _normalize_status_payload(status_source)

        if identifiers_payload:
            payload["identifiers"] = identifiers_payload
        if purchase_payload:
            payload["purchase"] = purchase_payload
        if metadata_payload:
            payload["metadata"] = metadata_payload
        if status_payload:
            payload["status"] = status_payload

        return payload

    @mcp.tool()
    async def add_product(  # noqa: PLR0912
        identity: dict[str, Any],
        location: dict[str, Any] | None = None,
        parent_item: dict[str, Any] | None = None,
        identifiers: dict[str, Any] | None = None,
        purchase: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        status: dict[str, Any] | None = None,
    ) -> dict[str, Any] | str:
        """Add a new product (or subitem) to Homebox with grouped parameters.

        Args:
            identity: Required product identity {"name": str, "description": str, "asset_id": str}
            location: Optional location {"id": str} or {"name": str}
            parent_item: Optional parent item {"id": str} or {"name": str}.
                If provided, the new item is created as a subitem and parent_item
                takes precedence over location.
            identifiers: Optional manufacturing info {"serial_number", "model_number", "manufacturer"}
            purchase: Optional purchase details {"price": float, "seller": str, "date": str, "warranty_expires": str}
            metadata: Optional extra info {"notes": str, "quantity": int, "tag_ids": [str], "tag_names": [str], "custom_fields": [{}]}
            status: Optional flags {"archived": bool, "insured": bool, "lifetime_warranty": bool}

        Behavior:
            - Standalone product: provide a location (id or name).
            - Subitem product: provide parent_item (id or name).
            - If both parent_item and location are provided, parent_item wins.
        """
        global_debug_log(
            "main.py: add_product called with "
            f"identity: {identity}, location: {location}, parent_item: {parent_item}"
        )

        if not isinstance(identity, dict):
            return "Invalid parameter format: 'identity' must be an object."
        if location is not None and not isinstance(location, dict):
            return (
                "Invalid parameter format: 'location' must be an object when provided."
            )
        if parent_item is not None and not isinstance(parent_item, dict):
            return "Invalid parameter format: 'parent_item' must be an object when provided."

        # Parse input dictionaries into dataclasses for validation
        try:
            identity_payload = _normalize_identity_payload(identity)
            location_payload = _normalize_location_payload(location)
            parent_item_payload = _normalize_parent_item_payload(parent_item)
            identifiers_payload = _normalize_identifiers_payload(identifiers)
            purchase_payload = _normalize_purchase_payload(purchase)
            metadata_payload = _normalize_metadata_payload(metadata)
            status_payload = _normalize_status_payload(status)

            if not identity_payload.get("name"):
                return (
                    "Invalid parameter format: identity.name is required "
                    "(alias identity.title is also accepted)."
                )

            identity_obj = ProductIdentity(**identity_payload)
            location_obj = ProductLocation(**location_payload)
            parent_item_obj = ProductParentItem(**parent_item_payload)
            identifiers_obj = ProductIdentifiers(**identifiers_payload)
            purchase_obj = PurchaseDetails(**purchase_payload)
            metadata_obj = ProductMetadata(**metadata_payload)
            status_obj = ProductStatus(**status_payload)
        except TypeError as e:
            error_msg = f"Invalid parameter format: {e!s}"
            global_debug_log(f"main.py: add_product parameter error: {error_msg}")
            return error_msg

        # Resolve hierarchy target first: parent item (subitem mode) has priority.
        actual_parent_id = parent_item_obj.id
        if actual_parent_id and (location_obj.id or location_obj.name):
            global_debug_log(
                "main.py: add_product: parent_item and location provided; "
                "using parent_item and inheriting the parent location"
            )

        if not actual_parent_id and parent_item_obj.name:
            global_debug_log(
                f"main.py: add_product: Resolving parent item name '{parent_item_obj.name}'"
            )
            parent_search_result = await _execute_homebox_api_call(
                "GET",
                HOMEBOX_ENTITIES_ENDPOINT,
                "resolving parent item by name",
                params={"q": parent_item_obj.name},
            )
            if isinstance(parent_search_result, str):
                return f"Error resolving parent item '{parent_item_obj.name}': {parent_search_result}"

            parent_items = parent_search_result.json().get("items", [])
            found_parent = next(
                (
                    item
                    for item in parent_items
                    if item.get("name", "").lower() == parent_item_obj.name.lower()
                ),
                None,
            )
            if found_parent and isinstance(found_parent.get("id"), str):
                actual_parent_id = found_parent["id"]
                global_debug_log(
                    f"main.py: Found parent item ID '{actual_parent_id}' for '{parent_item_obj.name}'"
                )
            else:
                return (
                    f"Parent item '{parent_item_obj.name}' not found. "
                    "Use search_products(name=...) to find candidate parent items."
                )

        actual_location_id = None
        parent_item_data: dict[str, Any] | None = None
        if actual_parent_id:
            parent_result = await _execute_homebox_api_call(
                "GET",
                f"{HOMEBOX_ENTITIES_ENDPOINT}/{actual_parent_id}",
                f"fetching parent item '{actual_parent_id}' for location inheritance",
            )
            if isinstance(parent_result, str):
                return (
                    f"Error fetching parent item '{actual_parent_id}': {parent_result}"
                )
            parent_item_data = parent_result.json()
            actual_location_id = _extract_item_location_id(parent_item_data)
            if not actual_location_id:
                return (
                    f"Parent item '{actual_parent_id}' does not include a parentId; "
                    "cannot create subitem without an inherited location."
                )
        else:
            actual_location_id = location_obj.id
            if not actual_location_id and location_obj.name:
                global_debug_log(
                    f"main.py: add_product: Resolving location name '{location_obj.name}'"
                )
                loc_list_result = await _execute_homebox_api_call(
                    "GET",
                    HOMEBOX_ENTITIES_ENDPOINT,
                    "resolving location_name",
                    params={"isLocation": "true"},
                )
                if isinstance(loc_list_result, str):
                    return f"Error resolving location '{location_obj.name}': {loc_list_result}"

                locations = loc_list_result.json().get("items", loc_list_result.json())
                found_location = next(
                    (
                        loc
                        for loc in locations
                        if loc.get("name", "").lower() == location_obj.name.lower()
                    ),
                    None,
                )
                if found_location and "id" in found_location:
                    actual_location_id = found_location["id"]
                    global_debug_log(
                        f"main.py: Found location ID '{actual_location_id}' for '{location_obj.name}'"
                    )
                else:
                    return f"Location '{location_obj.name}' not found. Use list_locations to see available locations."

        if not actual_location_id:
            return (
                "No valid target for item creation. "
                "Provide location (id or name) for a standalone product, "
                "or parent_item (id or name) for a subitem. "
                "If both are provided, parent_item is used."
            )

        inferred_tag_names = _infer_general_tags(
            name=identity_obj.name,
            description=identity_obj.description,
            manufacturer=identifiers_obj.manufacturer,
            notes=metadata_obj.notes,
        )
        explicit_tag_ids = _dedupe_preserving_order(metadata_obj.tag_ids)
        explicit_tag_names = _dedupe_preserving_order(metadata_obj.tag_names)

        resolved_tag_ids = await _resolve_tag_ids(
            existing_entity=None,
            explicit_tag_ids=explicit_tag_ids,
            explicit_tag_names=explicit_tag_names,
            inferred_tag_names=inferred_tag_names,
            preserve_existing=False,
        )
        if isinstance(resolved_tag_ids, str):
            return resolved_tag_ids

        # Primary creation call. In Homebox v0.26+, items and locations are
        # unified entities with `parentId` denoting the parent entity.
        create_payload: dict[str, Any] = {
            "name": identity_obj.name,
            "parentId": actual_location_id,
        }
        if actual_parent_id:
            create_payload["parentId"] = actual_parent_id
        if identity_obj.description:
            create_payload["description"] = identity_obj.description
        if metadata_obj.quantity is not None:
            create_payload["quantity"] = metadata_obj.quantity
        if metadata_obj.custom_fields:
            create_payload["fields"] = metadata_obj.custom_fields
        if identity_obj.asset_id:
            create_payload["assetId"] = identity_obj.asset_id
        if resolved_tag_ids:
            create_payload["tagIds"] = resolved_tag_ids

        global_debug_log(
            f"main.py: Creating entity with payload keys: {list(create_payload.keys())}"
        )

        create_result = await _create_item_with_fallbacks(
            identity_obj.name, create_payload
        )

        if isinstance(create_result, str):
            return create_result

        created_item_data = create_result.json()
        new_item_id = created_item_data.get("id")
        if not new_item_id:
            return "Failed to create entity or retrieve its ID from creation response."

        global_debug_log(
            f"main.py: Successfully created entity '{identity_obj.name}' with ID '{new_item_id}'"
        )

        existing_data_for_update: dict[str, Any] | None = None
        if metadata_obj.custom_fields:
            field_fallback_result = await _apply_custom_field_fallback(
                new_item_id, metadata_obj.custom_fields
            )
            if isinstance(field_fallback_result, str):
                return {
                    "created_item": created_item_data,
                    "field_fallback_error": field_fallback_result,
                }
            existing_data_for_update = field_fallback_result

        # Build update parameters for fields that are not part of the primary create
        # call. This keeps the happy path to parent GET + item POST when possible.
        update_params = _build_update_params(
            identifiers=identifiers_obj,
            purchase=purchase_obj,
            metadata=ProductMetadata(notes=metadata_obj.notes),
            status=status_obj,
        )

        if not update_params:
            global_debug_log(
                f"main.py: No additional details to update for entity '{new_item_id}'"
            )
            return existing_data_for_update or created_item_data

        global_debug_log(
            f"main.py: Updating entity '{new_item_id}' with: {list(update_params.keys())}"
        )

        updated_item_response = await _update_product_details(
            item_id=new_item_id,
            new_name=identity_obj.name,
            existing_data=existing_data_for_update,
            **update_params,
        )

        if isinstance(updated_item_response, str):
            global_debug_log(
                f"main.py: Update failed for '{new_item_id}': {updated_item_response}"
            )
            return {
                "created_item": created_item_data,
                "update_error": updated_item_response,
            }

        global_debug_log(f"main.py: Successfully updated entity '{new_item_id}'")
        return updated_item_response

    # Internal helper function for updating product details
    # Used by both add_product and update_product_by_id
    async def _update_product_details(
        item_id: str,
        new_name: str,
        description: str | None = None,
        quantity: int | None = None,
        location_id: str | None = None,
        tag_ids: list[str] | None = None,
        asset_id: str | None = None,
        serial_number: str | None = None,
        model_number: str | None = None,
        manufacturer: str | None = None,
        notes: str | None = None,
        purchase_price: float | None = None,
        purchase_from: str | None = None,
        purchase_time: str | None = None,
        warranty_expires: str | None = None,
        fields: list[dict[str, Any]] | None = None,
        archived: bool | None = None,
        insured: bool | None = None,
        lifetime_warranty: bool | None = None,
        existing_data: dict[str, Any] | None = None,
    ) -> dict[str, Any] | str:
        """Internal helper to update product details after creation."""
        # Fetch existing item data to merge with updates
        if existing_data is None:
            get_item_result = await _execute_homebox_api_call(
                "GET",
                f"{HOMEBOX_ENTITIES_ENDPOINT}/{item_id}",
                f"fetching entity {item_id} for update",
            )
            if isinstance(get_item_result, str):
                return get_item_result

            existing_data = get_item_result.json()

        # Build update payload merging existing data with new values
        data_for_put: dict[str, Any] = {"id": item_id}

        # Map all possible update fields
        field_mapping = {
            "name": new_name,
            "description": description,
            "parentId": location_id,
            "tagIds": tag_ids,
            "assetId": asset_id,
            "serialNumber": serial_number,
            "modelNumber": model_number,
            "manufacturer": manufacturer,
            "notes": notes,
            "purchasePrice": purchase_price,
            "purchaseFrom": purchase_from,
            "purchaseTime": purchase_time,
            "warrantyExpires": warranty_expires,
            "fields": fields,
            "archived": archived,
            "insured": insured,
            "lifetimeWarranty": lifetime_warranty,
        }

        for api_key, new_val in field_mapping.items():
            if new_val is not None:
                data_for_put[api_key] = new_val
            elif api_key == "tagIds":
                data_for_put[api_key] = _extract_existing_tag_ids(existing_data)
            elif api_key == "parentId":
                # v0.26+: parentId is the canonical field; parent.id is nested
                parent = existing_data.get("parent")
                if isinstance(parent, dict) and "id" in parent:
                    data_for_put[api_key] = parent["id"]
                elif "parentId" in existing_data:
                    data_for_put[api_key] = existing_data["parentId"]
            elif api_key == "name" and "name" in existing_data:
                data_for_put[api_key] = existing_data["name"]
            elif api_key in existing_data:
                data_for_put[api_key] = existing_data[api_key]

        # Ensure name is always present
        if "name" not in data_for_put:
            return (
                f"Critical error: 'name' could not be determined for item ID {item_id}"
            )

        update_result = await _execute_homebox_api_call(
            "PUT",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{item_id}",
            f"updating product ID '{item_id}'",
            json_data=data_for_put,
        )

        if isinstance(update_result, str):
            return update_result

        return update_result.json()

    @mcp.tool()
    async def update_product_by_id(
        item_id: str,
        identity: dict[str, Any] | None = None,
        location: dict[str, Any] | None = None,
        identifiers: dict[str, Any] | None = None,
        purchase: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        status: dict[str, Any] | None = None,
    ) -> dict[str, Any] | str:
        """Update an existing product with grouped parameters.

        Args:
            item_id: UUID of the item to update (required)
            identity: Optional identity updates {"new_name": str, "description": str, "asset_id": str}
            location: Optional location change {"id": str} or {"name": str}
            identifiers: Optional manufacturing updates {"serial_number", "model_number", "manufacturer"}
            purchase: Optional purchase updates {"price": float, "seller": str, "date": str, "warranty_expires": str}
            metadata: Optional metadata updates {"notes": str, "quantity": int, "tag_ids": [str], "tag_names": [str], "custom_fields": [{}]}
            status: Optional flag updates {"archived": bool, "insured": bool, "lifetime_warranty": bool}
        """
        global_debug_log(f"main.py: update_product_by_id called for item ID: {item_id}")

        # Parse input dictionaries
        identity_data = _normalize_identity_payload(identity)
        location_data = _normalize_location_payload(location)
        identifiers_data = _normalize_identifiers_payload(identifiers)
        purchase_data = _normalize_purchase_payload(purchase)
        metadata_data = _normalize_metadata_payload(metadata)
        status_data = _normalize_status_payload(status)

        get_result = await _execute_homebox_api_call(
            "GET",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{item_id}",
            f"fetching entity {item_id}",
        )
        if isinstance(get_result, str):
            return get_result

        existing_data = get_result.json()

        # Resolve location if name provided
        actual_location_id = location_data.get("id")
        location_name = location_data.get("name")
        if not actual_location_id and location_name:
            global_debug_log(
                f"main.py: update_product_by_id: Resolving location '{location_name}'"
            )
            loc_list_result = await _execute_homebox_api_call(
                "GET",
                HOMEBOX_ENTITIES_ENDPOINT,
                "resolving location_name",
                params={"isLocation": "true"},
            )
            if isinstance(loc_list_result, str):
                return f"Error resolving location '{location_name}': {loc_list_result}"

            locations = loc_list_result.json().get("items", loc_list_result.json())
            found_location = next(
                (
                    loc
                    for loc in locations
                    if loc.get("name", "").lower() == location_name.lower()
                ),
                None,
            )
            if found_location and "id" in found_location:
                actual_location_id = found_location["id"]
                global_debug_log(
                    f"main.py: Found location ID '{actual_location_id}' for '{location_name}'"
                )
            else:
                return f"Location '{location_name}' not found. Use list_locations to see available locations."

        # Build update parameters
        update_params: dict[str, Any] = {}
        if identity_data.get("new_name"):
            update_params["new_name"] = identity_data["new_name"]
        if identity_data.get("description"):
            update_params["description"] = identity_data["description"]
        if identity_data.get("asset_id"):
            update_params["asset_id"] = identity_data["asset_id"]
        if actual_location_id:
            update_params["location_id"] = actual_location_id
        if identifiers_data.get("serial_number"):
            update_params["serial_number"] = identifiers_data["serial_number"]
        if identifiers_data.get("model_number"):
            update_params["model_number"] = identifiers_data["model_number"]
        if identifiers_data.get("manufacturer"):
            update_params["manufacturer"] = identifiers_data["manufacturer"]
        if metadata_data.get("quantity") is not None:
            update_params["quantity"] = metadata_data["quantity"]
        if metadata_data.get("notes"):
            update_params["notes"] = metadata_data["notes"]
        if metadata_data.get("custom_fields"):
            update_params["fields"] = metadata_data["custom_fields"]
        if purchase_data.get("price") is not None:
            update_params["purchase_price"] = purchase_data["price"]
        if purchase_data.get("seller"):
            update_params["purchase_from"] = purchase_data["seller"]
        if purchase_data.get("date"):
            update_params["purchase_time"] = purchase_data["date"]
        if purchase_data.get("warranty_expires"):
            update_params["warranty_expires"] = purchase_data["warranty_expires"]
        if status_data.get("archived") is not None:
            update_params["archived"] = status_data["archived"]
        if status_data.get("insured") is not None:
            update_params["insured"] = status_data["insured"]
        if status_data.get("lifetime_warranty") is not None:
            update_params["lifetime_warranty"] = status_data["lifetime_warranty"]

        global_debug_log(
            f"main.py: Updating item '{item_id}' with: {list(update_params.keys())}"
        )

        update_params["new_name"] = identity_data.get("name") or existing_data.get(
            "name", "Unknown"
        )

        inferred_tag_names = _infer_general_tags(
            name=update_params["new_name"],
            description=identity_data.get("description")
            or _extract_existing_field(existing_data, "description"),
            manufacturer=identifiers_data.get("manufacturer")
            or _extract_existing_field(existing_data, "manufacturer"),
            notes=metadata_data.get("notes")
            or _extract_existing_field(existing_data, "notes"),
        )

        explicit_tag_ids = _dedupe_preserving_order(metadata_data.get("tag_ids", []))
        explicit_tag_names = _dedupe_preserving_order(
            metadata_data.get("tag_names", [])
        )

        resolved_tag_ids = await _resolve_tag_ids(
            existing_entity=existing_data,
            explicit_tag_ids=explicit_tag_ids,
            explicit_tag_names=explicit_tag_names,
            inferred_tag_names=inferred_tag_names,
            preserve_existing=True,
        )
        if isinstance(resolved_tag_ids, str):
            return resolved_tag_ids

        if resolved_tag_ids or _metadata_includes_tag_input(metadata):
            update_params["tag_ids"] = resolved_tag_ids

        result = await _update_product_details(
            item_id=item_id,
            existing_data=existing_data,
            **update_params,
        )

        if isinstance(result, str):
            return result

        global_debug_log(f"main.py: Successfully updated product ID: {item_id}")
        return result

    @mcp.tool()
    async def list_locations() -> list[dict[str, Any]] | str:
        global_debug_log("main.py: list_locations (tree view) called.")
        result = await _execute_homebox_api_call(
            "GET", f"{HOMEBOX_ENTITIES_ENDPOINT}/tree", "listing locations tree"
        )
        if isinstance(result, str):  # Error
            return result

        locations_tree_data = result.json()
        global_debug_log(
            f"main.py: list_locations (tree view) successfully retrieved {len(locations_tree_data)} top-level tree nodes."
        )
        return locations_tree_data

    @mcp.tool()
    async def create_location(
        name: str,
        description: str | None = None,
        parent_id: str | None = None,
    ) -> dict[str, Any] | str:
        global_debug_log(
            f"main.py: create_location called with name: {name}, "
            f"description: {description}, parent_id: {parent_id}"
        )
        # In Homebox v0.26+, items and locations are unified entities. To make
        # the new entity appear in the location tree it must have the Location
        # entity type. We look up the Location entity type ID and pass it via
        # ``entityTypeId`` (the API ignores ``entityType.isLocation`` on POST).
        entity_type_result = await _execute_homebox_api_call(
            "GET",
            "/api/v1/entity-types",
            "looking up Location entity type",
        )
        entity_type_id: str | None = None
        if not isinstance(entity_type_result, str):
            for et in entity_type_result.json():
                if et.get("isLocation"):
                    entity_type_id = et.get("id")
                    break
        payload: dict[str, Any] = {"name": name}
        if entity_type_id:
            payload["entityTypeId"] = entity_type_id
        if description is not None:
            payload["description"] = description
        if parent_id is not None:
            payload["parentId"] = parent_id

        global_debug_log(f"main.py: create_location payload: {payload}")

        result = await _execute_homebox_api_call(
            "POST",
            HOMEBOX_ENTITIES_ENDPOINT,
            f"creating location '{name}'",
            json_data=payload,
        )
        if isinstance(result, str):  # Error
            return result

        created_location_data = result.json()
        global_debug_log(
            f"main.py: create_location successfully created location '{name}' with data: {created_location_data}"
        )
        return created_location_data

    @mcp.tool()
    async def update_location_by_id(
        location_id: str,
        new_name: str | None = None,
        new_description: str | None = None,
        new_parent_id: str | None = None,
    ) -> dict[str, Any] | str:
        global_debug_log(
            f"main.py: update_location_by_id called for location ID: {location_id} with new_name: {new_name}, new_description: {new_description}, new_parent_id: {new_parent_id}"
        )

        get_loc_result = await _execute_homebox_api_call(
            "GET",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{location_id}",
            f"fetching location {location_id} for update",
        )
        if isinstance(get_loc_result, str):
            return get_loc_result

        current_data = get_loc_result.json()

        update_payload = {
            "id": location_id,
            "name": new_name if new_name is not None else current_data.get("name"),
            "description": (
                new_description
                if new_description is not None
                else current_data.get("description")
            ),
        }
        if new_parent_id is not None:
            update_payload["parentId"] = new_parent_id if new_parent_id else None
        elif (
            "parent" in current_data
            and current_data["parent"]
            and "id" in current_data["parent"]
        ):
            update_payload["parentId"] = current_data["parent"]["id"]
        else:
            update_payload["parentId"] = None

        global_debug_log(
            f"main.py: update_location_by_id: Update payload: {update_payload}"
        )

        put_result = await _execute_homebox_api_call(
            "PUT",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{location_id}",
            f"updating location '{location_id}'",
            json_data=update_payload,
        )
        if isinstance(put_result, str):  # Error
            return put_result

        updated_location_data = put_result.json()
        global_debug_log(
            f"main.py: update_location_by_id successfully updated location '{location_id}'."
        )
        return updated_location_data

    @mcp.tool()
    async def add_bulk_products(
        items: list[dict[str, Any]],
    ) -> list[dict[str, Any] | str]:
        global_debug_log(f"main.py: add_bulk_products called with {len(items)} items.")
        results = []
        for i, item_data in enumerate(items):
            if not isinstance(item_data, dict):
                error_msg = f"Error for item {i + 1}: each item must be an object/dict."
                global_debug_log(f"main.py: add_bulk_products: {error_msg}")
                results.append(error_msg)
                continue

            grouped_payload = _coerce_bulk_item_to_grouped_payload(item_data)

            identity_payload = grouped_payload.get("identity", {})
            item_name_for_log = identity_payload.get(
                "name", f"Item {i + 1} (name not provided)"
            )
            global_debug_log(
                f"main.py: add_bulk_products: Processing item {i + 1}/{len(items)}: {item_name_for_log}"
            )

            if "name" not in identity_payload:
                error_msg = (
                    f"Error for item {i + 1}: identity.name is required "
                    "(alias title is accepted)."
                )
                global_debug_log(f"main.py: add_bulk_products: {error_msg}")
                results.append(error_msg)
                continue

            try:
                result = await add_product(
                    identity=grouped_payload["identity"],
                    location=grouped_payload["location"],
                    parent_item=grouped_payload.get("parent_item"),
                    identifiers=grouped_payload.get("identifiers"),
                    purchase=grouped_payload.get("purchase"),
                    metadata=grouped_payload.get("metadata"),
                    status=grouped_payload.get("status"),
                )
                results.append(result)
                log_level = (
                    "Error" if isinstance(result, str) else "Successfully processed"
                )
                global_debug_log(
                    f"main.py: add_bulk_products: {log_level} item '{item_name_for_log}': {result if isinstance(result, str) else 'OK'}"
                )
            except TypeError as te:
                error_msg = f"Error processing item '{item_name_for_log}': Invalid arguments. Details: {te!s}"
                global_debug_log(
                    f"main.py: add_bulk_products: TypeError for item '{item_name_for_log}': {te!s}"
                )
                results.append(error_msg)
            except Exception as e:
                error_msg = (
                    f"Unexpected error processing item '{item_name_for_log}': {e!s}"
                )
                global_debug_log(
                    f"main.py: add_bulk_products: Exception for item '{item_name_for_log}': {e!s}"
                )
                results.append(error_msg)
        global_debug_log(
            f"main.py: add_bulk_products finished. Results: {len(results)}"
        )
        return results

    @mcp.tool()
    async def list_tags() -> list[dict[str, str]] | str:
        """List Homebox tags from the current /api/v1/tags endpoint."""
        global_debug_log("main.py: list_tags called.")
        result = await _fetch_homebox_tags()
        if isinstance(result, str):
            return result

        formatted_tags = []
        for tag in result:
            if isinstance(tag.get("id"), str) and isinstance(tag.get("name"), str):
                formatted_tags.append({"id": tag["id"], "name": tag["name"]})
            else:
                global_debug_log(
                    f"main.py: list_tags: Skipping malformed tag data: {tag}"
                )

        global_debug_log(
            f"main.py: list_tags successfully retrieved {len(formatted_tags)} tags."
        )
        return formatted_tags

    @mcp.tool()
    async def create_tag(name: str) -> dict[str, Any] | str:
        """Create a Homebox tag if it does not already exist."""
        cleaned_name = _normalize_tag_name(name)
        if not cleaned_name:
            return "Tag name is required."

        global_debug_log(f"main.py: create_tag called with name: {cleaned_name}")

        existing_tags = await _fetch_homebox_tags()
        if isinstance(existing_tags, str):
            return existing_tags

        existing_tag = next(
            (
                tag
                for tag in existing_tags
                if _normalize_tag_lookup_key(tag.get("name", ""))
                == _normalize_tag_lookup_key(cleaned_name)
            ),
            None,
        )
        if existing_tag is not None:
            return existing_tag

        result = await _execute_homebox_api_call(
            "POST",
            HOMEBOX_TAGS_ENDPOINT,
            f"creating tag '{cleaned_name}'",
            json_data={"name": cleaned_name},
        )
        if isinstance(result, str):
            return result

        return result.json()

    @mcp.tool()
    async def list_items_by_location(
        location_id: str,
    ) -> list[dict[str, Any]] | str:
        global_debug_log(
            f"main.py: list_items_by_location called with location_id: {location_id}"
        )
        params = {"parentIds": [location_id]}
        result = await _execute_homebox_api_call(
            "GET",
            HOMEBOX_ENTITIES_ENDPOINT,
            f"listing items for location '{location_id}'",
            params=params,
        )
        if isinstance(result, str):  # Error
            return result

        items_data = result.json()
        raw_items = items_data.get("items", [])
        formatted_items = []
        for item in raw_items:
            if isinstance(item, dict) and "id" in item and "name" in item:
                formatted_items.append({"id": item["id"], "name": item["name"]})
            else:
                # Log if an item doesn't have expected structure, but don't break the whole request
                global_debug_log(
                    f"main.py: list_items_by_location: Skipping malformed item data: {item} for location_id {location_id}"
                )

        global_debug_log(
            f"main.py: list_items_by_location successfully retrieved and formatted {len(formatted_items)} items for location_id {location_id}."
        )
        return formatted_items

    @mcp.tool()
    async def delete_product_by_id(item_id: str, product_name: str) -> str:
        global_debug_log(
            f"main.py: delete_product_by_id called for item_id: {item_id}, product_name: {product_name}"
        )
        result = await _execute_homebox_api_call(
            "DELETE",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{item_id}",
            f"deleting product '{product_name}' (ID: '{item_id}')",
        )
        if isinstance(result, str):  # Error (already logged by helper)
            return result

        # Success is status_code 204 for DELETE
        if result.status_code == 204:
            success_msg = (
                f"Product '{product_name}' (ID: '{item_id}') deleted successfully."
            )
            global_debug_log(f"main.py: delete_product_by_id: {success_msg}")
            return success_msg
        else:
            # Should be caught by raise_for_status in helper, but as a fallback:
            error_msg = f"Failed to delete product '{product_name}' (ID: '{item_id}'). Status: {result.status_code}. Response: {result.text}"
            global_debug_log(
                f"main.py: delete_product_by_id Unexpected Status: {error_msg}"
            )
            return error_msg

    @mcp.tool()
    async def delete_location_by_id(location_id: str) -> str:
        global_debug_log(
            f"main.py: delete_location_by_id called for location_id: {location_id}"
        )
        result = await _execute_homebox_api_call(
            "DELETE",
            f"{HOMEBOX_ENTITIES_ENDPOINT}/{location_id}",
            f"deleting location ID '{location_id}'",
        )
        if isinstance(result, str):  # Error
            return result

        if result.status_code == 204:
            success_msg = f"Location with ID '{location_id}' deleted successfully."
            global_debug_log(f"main.py: delete_location_by_id: {success_msg}")
            return success_msg
        else:
            error_msg = f"Failed to delete location with ID '{location_id}'. Status: {result.status_code}. Response: {result.text}"
            global_debug_log(
                f"main.py: delete_location_by_id Unexpected Status: {error_msg}"
            )
            return error_msg

    @mcp.tool()
    async def delete_bulk_products(
        items: list[dict[str, str]],
    ) -> list[str]:
        global_debug_log(
            f"main.py: delete_bulk_products called with {len(items)} items."
        )
        results = []
        for i, item_data in enumerate(items):
            item_id = item_data.get("item_id")
            product_name = item_data.get("product_name", f"Item with ID {item_id}")
            if not item_id:
                error_msg = f"Error for item {i + 1}: 'item_id' is a required field."
                global_debug_log(f"main.py: delete_bulk_products: {error_msg}")
                results.append(error_msg)
                continue
            global_debug_log(
                f"main.py: delete_bulk_products: Processing item {i + 1}/{len(items)}: ID '{item_id}', Name '{product_name}'"
            )
            try:
                result_str = await delete_product_by_id(
                    item_id=item_id, product_name=product_name
                )
                results.append(result_str)
                global_debug_log(
                    f"main.py: delete_bulk_products: Result for item '{product_name}' (ID: {item_id}): {result_str}"
                )
            except Exception as e:
                error_msg = f"Unexpected error processing deletion for item '{product_name}' (ID: {item_id}): {e!s}"
                global_debug_log(
                    f"main.py: delete_bulk_products: Exception for item '{product_name}' (ID: {item_id}): {e!s}"
                )
                results.append(error_msg)
        global_debug_log(
            f"main.py: delete_bulk_products finished. Results: {len(results)}"
        )
        return results

    @mcp.tool(
        annotations={
            "title": "Create Maintenance Entry for Product",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
        }
    )
    async def create_maintenance_entry_for_product(
        product_id: str | None = None,
        product_name: str | None = None,
        name: str = "",
        description: str | None = None,
        cost: float | None = None,
        scheduled_date: str | None = None,
        completed_date: str | None = None,
    ) -> dict[str, Any] | str:
        """Create a maintenance entry for a specific Homebox product/entity.

        Use this when the user wants to log servicing, repairs, inspections,
        scheduled maintenance, or maintenance cost for an item.

        If only a product name is known, provide `product_name` and this tool
        will resolve the product first, then create the maintenance entry.
        If the product ID is known, provide `product_id` directly for faster execution.

        At least one of `scheduled_date` or `completed_date` must be provided.
        If neither is provided, both default to today's date.

        Args:
            product_id: UUID of the product/entity (preferred if known).
            product_name: Name of the product to search for (used if product_id not provided).
            name: Title/summary of the maintenance task (required).
            description: Detailed description of the work performed or planned.
            cost: Cost of the maintenance in numeric format (e.g., 150.50).
            scheduled_date: Scheduled date for maintenance (ISO 8601: YYYY-MM-DD).
                              Defaults to today if neither date is provided.
            completed_date: Completion date for maintenance (ISO 8601: YYYY-MM-DD).
                              Defaults to today if neither date is provided.

        Returns:
            Created maintenance entry dict on success, or error string on failure.
        """
        global_debug_log(
            f"main.py: create_maintenance_entry_for_product called with "
            f"product_id={product_id}, product_name={product_name}, name={name}"
        )

        # Validate required fields
        if not name:
            return "Error: 'name' is required to create a maintenance entry."

        # Resolve product_id from product_name if needed
        entity_id = product_id
        if not entity_id:
            if not product_name:
                return (
                    "Error: Either 'product_id' or 'product_name' must be provided "
                    "to identify the product for maintenance."
                )

            global_debug_log(
                f"main.py: Resolving product_name '{product_name}' to entity ID"
            )
            search_result = await _execute_homebox_api_call(
                method="GET",
                endpoint=HOMEBOX_ENTITIES_ENDPOINT,
                action_description=f"searching for product '{product_name}'",
                params={"q": product_name, "isLocation": "false"},
            )
            if isinstance(search_result, str):
                return f"Error searching for product '{product_name}': {search_result}"

            search_data = search_result.json()
            items = search_data.get("items", [])
            if not items:
                return (
                    f"Product '{product_name}' not found. "
                    "Use search_products(name=...) to find available products."
                )

            # Use first matching item
            entity_id = items[0].get("id")
            found_name = items[0].get("name", "Unknown")
            global_debug_log(
                f"main.py: Found product '{found_name}' with ID '{entity_id}'"
            )

        if not entity_id:
            return "Error: Could not determine entity ID for maintenance entry."

        # Default dates to today if neither provided
        today_str = datetime.datetime.now().strftime("%Y-%m-%d")
        if not scheduled_date and not completed_date:
            scheduled_date = today_str
            completed_date = today_str
            global_debug_log(f"main.py: Defaulting both dates to today: {today_str}")
        elif not scheduled_date and completed_date:
            # Only completed date provided, set scheduled same
            scheduled_date = completed_date
        elif not completed_date and scheduled_date:
            # Only scheduled date provided, set completed same
            completed_date = scheduled_date

        # Build maintenance entry payload
        payload: dict[str, Any] = {
            "name": name,
            "scheduledDate": scheduled_date,
            "completedDate": completed_date,
        }
        if description:
            payload["description"] = description
        if cost is not None:
            # Homebox API expects cost as string per swagger
            payload["cost"] = str(cost)

        global_debug_log(
            f"main.py: Creating maintenance entry for entity '{entity_id}' with payload: {list(payload.keys())}"
        )

        result = await _execute_homebox_api_call(
            method="POST",
            endpoint=f"{HOMEBOX_ENTITIES_ENDPOINT}/{entity_id}/maintenance",
            action_description=f"creating maintenance entry '{name}' for entity '{entity_id}'",
            json_data=payload,
        )

        if isinstance(result, str):
            return result

        created_entry = result.json()
        global_debug_log(
            f"main.py: Successfully created maintenance entry with ID: {created_entry.get('id')}"
        )
        return created_entry

    @mcp.tool(
        annotations={
            "title": "List Maintenance Entries",
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
        }
    )
    async def list_maintenance_entries(
        product_id: str | None = None,
        product_name: str | None = None,
    ) -> list[dict[str, Any]] | str:
        """List maintenance entries from Homebox.

        If `product_id` (or `product_name`) is provided, returns entries for
        that product only. Otherwise aggregates maintenance entries across
        all non-location entities (the global `/api/v1/maintenance` endpoint
        is not available on Homebox v0.26+).

        Args:
            product_id: UUID of the product/entity. Preferred for speed.
            product_name: Name of the product to resolve when `product_id`
                is not provided.

        Returns:
            List of maintenance entries (each is a dict), or an error string.
        """
        global_debug_log(
            f"main.py: list_maintenance_entries called with "
            f"product_id={product_id}, product_name={product_name}"
        )

        if product_id is None and product_name is not None:
            search_result = await _execute_homebox_api_call(
                method="GET",
                endpoint=HOMEBOX_ENTITIES_ENDPOINT,
                action_description=f"searching for product '{product_name}'",
                params={"q": product_name, "isLocation": "false"},
            )
            if isinstance(search_result, str):
                return f"Error searching for product '{product_name}': {search_result}"
            items = search_result.json().get("items", [])
            if not items:
                return f"Product '{product_name}' not found."
            product_id = items[0].get("id")

        target_entity_ids: list[str] = []
        if product_id:
            target_entity_ids.append(product_id)
        else:
            list_result = await _execute_homebox_api_call(
                method="GET",
                endpoint=HOMEBOX_ENTITIES_ENDPOINT,
                action_description="enumerating entities for maintenance list",
                params={"isLocation": "false"},
            )
            if isinstance(list_result, str):
                return list_result
            for entity in list_result.json().get("items", []):
                if isinstance(entity, dict) and isinstance(entity.get("id"), str):
                    target_entity_ids.append(entity["id"])

        aggregated: list[dict[str, Any]] = []
        for entity_id in target_entity_ids:
            entity_result = await _execute_homebox_api_call(
                method="GET",
                endpoint=f"{HOMEBOX_ENTITIES_ENDPOINT}/{entity_id}/maintenance",
                action_description=f"listing maintenance for entity '{entity_id}'",
            )
            if isinstance(entity_result, str):
                # Skip entities without maintenance (or non-fatal errors).
                global_debug_log(
                    f"main.py: list_maintenance_entries skipping entity "
                    f"'{entity_id}': {entity_result}"
                )
                continue
            entries = entity_result.json()
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict):
                        aggregated.append(entry)

        global_debug_log(
            f"main.py: list_maintenance_entries aggregated {len(aggregated)} entries"
        )
        return aggregated

    @mcp.tool(
        annotations={
            "title": "Update Maintenance Entry",
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
        }
    )
    async def update_maintenance_entry(
        entry_id: str,
        product_id: str | None = None,
        product_name: str | None = None,
        name: str | None = None,
        description: str | None = None,
        cost: float | None = None,
        scheduled_date: str | None = None,
        completed_date: str | None = None,
    ) -> dict[str, Any] | str:
        """Update an existing maintenance entry.

        Homebox v0.26+ only exposes maintenance entries per-product, so this
        tool requires either `product_id` (preferred) or `product_name` to
        locate the entry's owning entity before issuing the PUT.

        Args:
            entry_id: UUID of the maintenance entry to update (required).
            product_id: UUID of the product/entity owning the entry.
            product_name: Name of the product (used to resolve the entity
                when `product_id` is missing).
            name: New title for the maintenance task.
            description: New detailed description.
            cost: New cost value (numeric).
            scheduled_date: New scheduled date (ISO 8601: YYYY-MM-DD).
            completed_date: New completion date (ISO 8601: YYYY-MM-DD).

        Returns:
            Updated maintenance entry dict on success, or error string on failure.
        """
        global_debug_log(
            f"main.py: update_maintenance_entry called for entry_id={entry_id}"
        )

        if not entry_id:
            return "Error: 'entry_id' is required to update a maintenance entry."

        entity_id = product_id
        if entity_id is None and product_name is not None:
            search_result = await _execute_homebox_api_call(
                method="GET",
                endpoint=HOMEBOX_ENTITIES_ENDPOINT,
                action_description=f"searching for product '{product_name}'",
                params={"q": product_name, "isLocation": "false"},
            )
            if isinstance(search_result, str):
                return (
                    f"Error searching for product '{product_name}': "
                    f"{search_result}"
                )
            items = search_result.json().get("items", [])
            if not items:
                return (
                    f"Product '{product_name}' not found. Provide product_id "
                    "directly if you know it."
                )
            entity_id = items[0].get("id")

        if not entity_id:
            return (
                "Error: 'product_id' (or 'product_name' to resolve it) must "
                "be provided to update a maintenance entry."
            )

        # Fetch this entity's maintenance list to find the existing entry.
        list_result = await _execute_homebox_api_call(
            method="GET",
            endpoint=f"{HOMEBOX_ENTITIES_ENDPOINT}/{entity_id}/maintenance",
            action_description=f"fetching maintenance entry '{entry_id}'",
        )
        if isinstance(list_result, str):
            return f"Error retrieving maintenance entry: {list_result}"

        existing_entry = None
        for entry in list_result.json():
            if isinstance(entry, dict) and entry.get("id") == entry_id:
                existing_entry = entry
                break

        if not existing_entry:
            return (
                f"Error: Maintenance entry '{entry_id}' not found on entity "
                f"'{entity_id}'."
            )

        payload: dict[str, Any] = {
            "name": name if name is not None else existing_entry.get("name"),
            "scheduledDate": (
                scheduled_date
                if scheduled_date is not None
                else existing_entry.get("scheduledDate")
            ),
            "completedDate": (
                completed_date
                if completed_date is not None
                else existing_entry.get("completedDate")
            ),
        }
        if description is not None:
            payload["description"] = description
        elif existing_entry.get("description"):
            payload["description"] = existing_entry["description"]

        if cost is not None:
            payload["cost"] = str(cost)
        elif existing_entry.get("cost"):
            payload["cost"] = existing_entry["cost"]

        global_debug_log(
            f"main.py: Updating maintenance entry '{entry_id}' with payload: "
            f"{list(payload.keys())}"
        )

        result = await _execute_homebox_api_call(
            method="PUT",
            endpoint=f"/api/v1/maintenance/{entry_id}",
            action_description=f"updating maintenance entry '{entry_id}'",
            json_data=payload,
        )

        if isinstance(result, str):
            return result

        updated_entry = result.json()
        global_debug_log(
            f"main.py: Successfully updated maintenance entry with ID: "
            f"{updated_entry.get('id')}"
        )
        return updated_entry

    @mcp.tool(
        annotations={
            "title": "Delete Maintenance Entry",
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
        }
    )
    async def delete_maintenance_entry(entry_id: str) -> str:
        """Delete a maintenance entry from Homebox.

        Use this to remove maintenance records that are no longer needed.

        Args:
            entry_id: UUID of the maintenance entry to delete (required).

        Returns:
            Success message on success, or error string on failure.
        """
        global_debug_log(
            f"main.py: delete_maintenance_entry called for entry_id={entry_id}"
        )

        if not entry_id:
            return "Error: 'entry_id' is required to delete a maintenance entry."

        result = await _execute_homebox_api_call(
            method="DELETE",
            endpoint=f"/api/v1/maintenance/{entry_id}",
            action_description=f"deleting maintenance entry '{entry_id}'",
        )

        if isinstance(result, str):
            return result

        success_msg = f"Maintenance entry '{entry_id}' deleted successfully."
        global_debug_log(f"main.py: {success_msg}")
        return success_msg

    if __name__ == "__main__":
        global_debug_log("main.py: Starting MCP server on stdio.")
        try:
            _resolve_homebox_config()
            mcp.run(transport="stdio")
        except Exception as e:
            global_debug_log(f"main.py: MCP server crashed: {e!s}")
            sys.stderr.write(f"MCP server crashed: {e!s}\n")
            raise
        global_debug_log("main.py: MCP server finished.")

except Exception as e_outer:
    global_debug_log(f"main.py: CRITICAL SCRIPT-LEVEL ERROR: {e_outer!s}")
    sys.stderr.write(f"CRITICAL SCRIPT-LEVEL ERROR: {e_outer!s}\n")
    sys.exit(1)
