"""End-to-end tests for Homebox MCP Server against a real, pinned Homebox v0.26.2 instance.

Run with:
    just test-e2e

These tests:
1. Spin up Homebox v0.26.2 and the MCP server via docker-compose.e2e.yml
   (orchestrated by the `just test-e2e` recipe).
2. Drive EVERY MCP tool over the Streamable HTTP transport.
3. Verify each tool's effect against the real Homebox API
   (not just the MCP response wrapping).

Coverage (17 tools):
    - search_products
    - add_product
    - update_product_by_id
    - add_bulk_products
    - delete_product_by_id
    - delete_bulk_products
    - list_locations
    - create_location
    - update_location_by_id
    - delete_location_by_id
    - list_items_by_location
    - list_tags
    - create_tag
    - create_maintenance_entry_for_product
    - list_maintenance_entries
    - update_maintenance_entry
    - delete_maintenance_entry
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

import httpx
import pytest

# ── Configuration ───────────────────────────────────────────────────────────
HOMEBOX_URL = os.getenv("HOMEBOX_URL", "http://localhost:31745")
HOMEBOX_MCP_URL = os.getenv("HOMEBOX_MCP_URL", "http://localhost:31746")
HOMEBOX_USERNAME = os.getenv("HOMEBOX_USERNAME", "e2e@test.local")
HOMEBOX_PASSWORD = os.getenv("HOMEBOX_PASSWORD", "e2e-test-password-123!")

RUN_ID = uuid.uuid4().hex[:8]

PROTOCOL_VERSION = "2025-03-26"


# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture(scope="session")
def homebox_auth_token() -> str:
    """Obtain a session token from the Homebox instance."""
    deadline = time.time() + 60
    last_exc: Exception | None = None
    while time.time() < deadline:
        try:
            with httpx.Client(timeout=15.0) as client:
                r = client.post(
                    f"{HOMEBOX_URL}/api/v1/users/login",
                    json={
                        "username": HOMEBOX_USERNAME,
                        "password": HOMEBOX_PASSWORD,
                        "stayLoggedIn": False,
                    },
                )
                if r.status_code == 200:
                    data = r.json()
                    assert data.get("token"), f"No token in login response: {data}"
                    return data["token"]
        except Exception as exc:
            last_exc = exc
        time.sleep(1)
    if last_exc:
        pytest.exit(
            f"Could not reach Homebox at {HOMEBOX_URL} for login: {last_exc}",
            returncode=1,
        )
    pytest.exit(f"Homebox at {HOMEBOX_URL} never accepted login", returncode=1)


@pytest.fixture(scope="session")
def homebox_client(homebox_auth_token: str) -> httpx.Client:
    """Authenticated httpx client for direct Homebox API calls.

    Homebox v0.26+ authenticates via the `Authorization` header, and the login
    response's `token` value already includes the `Bearer ` prefix.
    """
    client = httpx.Client(
        base_url=HOMEBOX_URL,
        timeout=20.0,
        headers={"Authorization": homebox_auth_token},
    )
    yield client
    client.close()


@pytest.fixture(scope="session")
def mcp_headers() -> dict[str, str]:
    """Headers required on every MCP request.

    Includes Homebox credentials (for the middleware to scope per-request)
    plus the Accept header FastMCP's Streamable HTTP transport requires.
    """
    return {
        "HOMEBOX_USERNAME": HOMEBOX_USERNAME,
        "HOMEBOX_PASSWORD": HOMEBOX_PASSWORD,
        "Accept": "application/json, text/event-stream",
    }


@pytest.fixture(scope="session")
def mcp_client() -> httpx.Client:
    """HTTP client targeting the MCP server's streamable HTTP endpoint.

    Streamable HTTP responses use SSE framing (`event:`/`data:` lines), so the
    tests parse the `data:` payload with `_parse_sse_json`.
    """
    url = HOMEBOX_MCP_URL.rstrip("/")
    if not url.endswith("/mcp"):
        url = f"{url}/mcp"
    client = httpx.Client(base_url=url, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


def _parse_sse_json(resp: httpx.Response) -> Any:
    """Parse an MCP response, tolerating SSE framing.

    FastMCP sometimes returns SSE (`event: message\\ndata: {...}\\n\\n`) and
    sometimes plain JSON. This helper detects the form and returns the parsed
    JSON-RPC envelope dict.
    """
    ctype = (resp.headers.get("content-type") or "").lower()
    text = resp.text
    if "text/event-stream" in ctype or text.lstrip().startswith("event:"):
        # Find the first non-empty `data:` line and JSON-decode its payload.
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if line.startswith("data:"):
                payload = line[len("data:") :].strip()
                if payload:
                    return json.loads(payload)
        pytest.fail(f"SSE response had no data line: {text!r}")
    return resp.json()


# ── MCP JSON-RPC helpers ────────────────────────────────────────────────────


@pytest.fixture(scope="session")
def mcp_session(mcp_client: httpx.Client, mcp_headers: dict[str, str]) -> dict:
    """Initialize an MCP session once and reuse it for the suite.

    FastMCP Streamable HTTP requires:
      1. initialize handshake — server returns `Mcp-Session-Id` header
      2. notifications/initialized notification
      3. every subsequent request carries `Mcp-Session-Id`

    Returns a dict with `init` (init result) and `session_id`.
    """
    init_resp = mcp_client.post(
        "",
        json={
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "homebox-e2e", "version": "0.1.0"},
            },
        },
        headers=mcp_headers,
    )
    assert init_resp.status_code == 200, (
        f"MCP initialize failed: {init_resp.status_code} {init_resp.text}"
    )

    init_payload = _parse_sse_json(init_resp)
    assert "result" in init_payload, (
        f"MCP initialize returned no result: {init_payload}"
    )

    # Capture session id — FastMCP returns it as the Mcp-Session-Id header.
    session_id = init_resp.headers.get("Mcp-Session-Id") or init_resp.headers.get(
        "mcp-session-id"
    )

    # notifications/initialized — must carry the same session id when present.
    notif_headers = dict(mcp_headers)
    if session_id:
        notif_headers["Mcp-Session-Id"] = session_id
    mcp_client.post(
        "",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers=notif_headers,
    )

    return {"init": init_payload["result"], "session_id": session_id}


def _session_headers(mcp_headers: dict[str, str], mcp_session: dict) -> dict[str, str]:
    """Build request headers, attaching the MCP session id if one was issued."""
    headers = dict(mcp_headers)
    session_id = mcp_session.get("session_id") if isinstance(mcp_session, dict) else None
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    return headers


_req_counter = {"n": 0}


def _next_id() -> int:
    _req_counter["n"] += 1
    return _req_counter["n"]


def _rpc(request_id: int, method: str, params: dict | None = None) -> dict:
    payload: dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
    }
    if params is not None:
        payload["params"] = params
    return payload


def call_tool(
    mcp_client: httpx.Client,
    mcp_headers: dict[str, str],
    mcp_session: dict,
    tool_name: str,
    arguments: dict,
) -> dict:
    """Invoke an MCP tool and return the parsed JSON-RPC result envelope."""
    resp = mcp_client.post(
        "",
        json=_rpc(
            _next_id(),
            "tools/call",
            {"name": tool_name, "arguments": arguments},
        ),
        headers=_session_headers(mcp_headers, mcp_session),
    )
    assert resp.status_code == 200, (
        f"tools/call failed for {tool_name}: HTTP {resp.status_code} {resp.text}"
    )
    envelope = _parse_sse_json(resp)
    assert "error" not in envelope, (
        f"JSON-RPC error calling {tool_name}: {envelope['error']}"
    )
    assert envelope.get("id") is not None, f"Missing id on RPC response: {envelope}"
    assert "result" in envelope, (
        f"Missing result on RPC response calling {tool_name}: {envelope}"
    )
    return envelope["result"]


def parse_tool_payload(result: dict) -> Any:
    """Extract the tool payload from an MCP result.

    FastMCP returns two parallel shapes:
      - `structuredContent.result` — the structured value (lists/dicts).
      - `content` — legacy array of text chunks. For list returns, each chunk
        holds one item; we prefer structuredContent to recover the full list.

    For string-returning tools (success messages, error strings) — which often
    have no structuredContent — we fall back to `content[0].text`.

    On error FastMCP sets `isError: true`; we surface that as a marker dict.
    """
    assert isinstance(result, dict), f"Unexpected result type: {result!r}"
    is_error = result.get("isError", False)

    # Prefer structured content when present (covers list / dict returns).
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and "result" in structured:
        value = structured["result"]
        if is_error:
            return {"_error": value, "_is_error": True}
        return value

    content = result.get("content", [])
    if not content:
        # Tools that return an empty list/dict FastMCP may serialize as
        # structuredContent only (handled above) or as zero chunks.
        # Treat the empty-content non-error case as an empty list so callers
        # that assert `items == []` succeed.
        if not is_error:
            return []
        return {"_error": "empty content", "_is_error": True}

    # Fall back to legacy text content; assume single chunk for strings.
    first = content[0]
    text = first.get("text", "") if isinstance(first, dict) else str(first)
    if not text:
        return {"_error": "empty text", "_is_error": bool(is_error)}

    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        parsed = text

    if is_error:
        return {"_error": parsed, "_is_error": True}
    return parsed


def is_error_payload(payload: Any) -> bool:
    """Return True if the payload represents a tool error."""
    if isinstance(payload, dict) and payload.get("_is_error"):
        return True
    if isinstance(payload, str):
        low = payload.strip().lower()
        return (
            low.startswith("error")
            or "not found" in low
            or "failed" in low
            or "does not exist" in low
        )
    return False


def require_ok(payload: Any, ctx: str = "") -> Any:
    """Assert a payload is not an error and return it."""
    if isinstance(payload, dict) and payload.get("_is_error"):
        pytest.fail(f"Tool returned error for {ctx}: {payload['_error']!r}")
    if isinstance(payload, str) and is_error_payload(payload):
        pytest.fail(f"Tool returned error string for {ctx}: {payload!r}")
    return payload


def require_error(payload: Any, ctx: str = "") -> Any:
    """Assert a payload represents an error (negative tests)."""
    if isinstance(payload, dict) and payload.get("_is_error"):
        return payload["_error"]
    if isinstance(payload, str) and is_error_payload(payload):
        return payload
    pytest.fail(f"Expected tool error for {ctx}, got success: {payload!r}")


# ── Homebox API verification helpers ────────────────────────────────────────


def extract_parent_id(entity: dict) -> str | None:
    """Read the parent ID from a Homebox v0.26+ entity response.

    Accepts both the direct `parentId` field and the nested `parent.id`.
    """
    parent_id = entity.get("parentId")
    if isinstance(parent_id, str) and parent_id:
        return parent_id
    parent = entity.get("parent")
    if isinstance(parent, dict):
        nested = parent.get("id")
        if isinstance(nested, str) and nested:
            return nested
    return None


def get_entity(homebox_client: httpx.Client, entity_id: str) -> dict:
    r = homebox_client.get(f"/api/v1/entities/{entity_id}")
    assert r.status_code == 200, (
        f"GET /api/v1/entities/{entity_id} failed: {r.status_code} {r.text}"
    )
    return r.json()


def get_entity_status(homebox_client: httpx.Client, entity_id: str) -> int:
    r = homebox_client.get(f"/api/v1/entities/{entity_id}")
    return r.status_code


def create_location_via_api(
    homebox_client: httpx.Client, name: str, description: str = ""
) -> dict:
    # Look up the Location entity type ID so the entity appears in the tree.
    types = homebox_client.get("/api/v1/entity-types")
    location_type_id = None
    if types.status_code == 200:
        for et in types.json():
            if et.get("isLocation"):
                location_type_id = et.get("id")
                break
    body: dict = {"name": name, "description": description}
    if location_type_id:
        body["entityTypeId"] = location_type_id
    r = homebox_client.post("/api/v1/entities", json=body)
    assert r.status_code in (200, 201), f"create_location failed: {r.text}"
    return r.json()


def create_product_via_api(
    homebox_client: httpx.Client, name: str, parent_id: str, **fields: Any
) -> dict:
    payload: dict[str, Any] = {"name": name, "parentId": parent_id}
    payload.update(fields)
    r = homebox_client.post("/api/v1/entities", json=payload)
    assert r.status_code in (200, 201), f"create_product failed: {r.text}"
    return r.json()


# ── Tests: connectivity & transport ────────────────────────────────────────


@pytest.mark.e2e
class TestE2EConnectivity:
    """Verify Homebox, the MCP server, and the v0.26 entity API."""

    def test_homebox_status_endpoint(self, mcp_client, mcp_headers, mcp_session):
        with httpx.Client(timeout=10.0) as c:
            r = c.get(f"{HOMEBOX_URL}/api/v1/status")
            assert r.status_code == 200

    def test_login_succeeds(self, homebox_auth_token: str):
        assert homebox_auth_token, "Login must return a non-empty token"

    def test_homebox_entities_endpoint_present(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        r = homebox_client.get("/api/v1/entities")
        assert r.status_code == 200
        assert "items" in r.json(), f"Expected 'items' key: {r.json().keys()}"

    def test_homebox_entities_tree_endpoint_present(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        r = homebox_client.get("/api/v1/entities/tree")
        assert r.status_code == 200

    def test_homebox_tags_endpoint_present(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        r = homebox_client.get("/api/v1/tags")
        assert r.status_code == 200, f"/api/v1/tags failed: {r.text}"

    def test_homebox_maintenance_per_entity_endpoint_present(
        self, mcp_client, mcp_headers, mcp_session, homebox_client
    ):
        """v0.26+ exposes maintenance per-entity (no global /api/v1/maintenance)."""
        r = homebox_client.get("/api/v1/entities", params={"isLocation": "false"})
        assert r.status_code == 200
        items = r.json().get("items", [])
        if not items:
            pytest.skip("No non-location entity available to probe maintenance")
        sample_id = items[0]["id"]
        r = homebox_client.get(f"/api/v1/entities/{sample_id}/maintenance")
        assert r.status_code == 200, (
            f"/api/v1/entities/{{id}}/maintenance failed: {r.text}"
        )

    def test_mcp_session_initialized(self, mcp_session):
        init = mcp_session["init"]
        assert init.get("protocolVersion"), (
            f"No protocolVersion in init: {init}"
        )
        caps = init.get("capabilities", {})
        assert caps.get("tools"), (
            f"Server did not advertise tools capability: {init}"
        )

    def test_mcp_lists_all_seventeen_tools(self, mcp_client, mcp_headers, mcp_session):
        """tools/list must expose exactly the 17 documented tools."""
        resp = mcp_client.post(
            "",
            json=_rpc(_next_id(), "tools/list"),
            headers=_session_headers(mcp_headers, mcp_session),
        )
        assert resp.status_code == 200, f"tools/list failed: {resp.text}"
        names = {t["name"] for t in _parse_sse_json(resp)["result"]["tools"]}
        expected = {
            "search_products",
            "add_product",
            "update_product_by_id",
            "add_bulk_products",
            "delete_product_by_id",
            "delete_bulk_products",
            "list_locations",
            "create_location",
            "update_location_by_id",
            "delete_location_by_id",
            "list_items_by_location",
            "list_tags",
            "create_tag",
            "create_maintenance_entry_for_product",
            "list_maintenance_entries",
            "update_maintenance_entry",
            "delete_maintenance_entry",
        }
        assert names == expected, (
            f"Tool set mismatch.\n  missing: {expected - names}\n"
            f"  extra:   {names - expected}"
        )


# ── Tests: locations (5 tools) ─────────────────────────────────────────────


@pytest.mark.e2e
class TestE2ELocationTools:
    """Cover: list_locations, create_location, update_location_by_id,
    list_items_by_location, delete_location_by_id."""

    def test_create_location(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        name = f"E2E-Loc-Create-{RUN_ID}"
        result = call_tool(
            mcp_client,
            mcp_headers,
            mcp_session,
            "create_location",
            {"name": name, "description": "created by E2E"},
        )
        data = require_ok(parse_tool_payload(result), "create_location")
        assert isinstance(data, dict)
        location_id = data["id"]

        verified = get_entity(homebox_client, location_id)
        assert verified["name"] == name
        assert verified["description"] == "created by E2E"
        # cleanup
        homebox_client.delete(f"/api/v1/entities/{location_id}")

    def test_list_locations_returns_tree(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        seed = create_location_via_api(homebox_client, f"E2E-Loc-List-{RUN_ID}")
        try:
            result = call_tool(mcp_client, mcp_headers, mcp_session, "list_locations", {})
            tree = require_ok(parse_tool_payload(result), "list_locations")
            assert isinstance(tree, list), f"list_locations returned {tree!r}"

            ids_seen: list[str] = []

            def walk(node: dict) -> None:
                if not isinstance(node, dict):
                    return
                if isinstance(node.get("id"), str):
                    ids_seen.append(node["id"])
                for child in node.get("children", []) or []:
                    walk(child)

            for node in tree:
                walk(node)

            assert seed["id"] in ids_seen, (
                f"Seed location {seed['id']} not found in list_locations tree"
            )
        finally:
            homebox_client.delete(f"/api/v1/entities/{seed['id']}")

    def test_update_location_by_id(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        seed = create_location_via_api(
            homebox_client, f"E2E-Loc-Update-{RUN_ID}", "before update"
        )
        try:
            new_name = f"E2E-Loc-Renamed-{RUN_ID}"
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "update_location_by_id",
                {
                    "location_id": seed["id"],
                    "new_name": new_name,
                    "new_description": "after update",
                },
            )
            data = require_ok(parse_tool_payload(result), "update_location_by_id")
            assert isinstance(data, dict)

            verified = get_entity(homebox_client, seed["id"])
            assert verified["name"] == new_name
            assert verified["description"] == "after update"
        finally:
            homebox_client.delete(f"/api/v1/entities/{seed['id']}")

    def test_list_items_by_location(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        parent = create_location_via_api(homebox_client, f"E2E-Loc-Items-{RUN_ID}")
        child1 = create_product_via_api(
            homebox_client, f"E2E Item A {RUN_ID}", parent["id"]
        )
        child2 = create_product_via_api(
            homebox_client, f"E2E Item B {RUN_ID}", parent["id"]
        )
        try:
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "list_items_by_location",
                {"location_id": parent["id"]},
            )
            items = require_ok(parse_tool_payload(result), "list_items_by_location")
            assert isinstance(items, list), f"expected list: {items!r}"
            ids = {item["id"] for item in items if isinstance(item, dict)}
            assert child1["id"] in ids, f"child1 {child1['id']} not in {ids}"
            assert child2["id"] in ids, f"child2 {child2['id']} not in {ids}"
        finally:
            homebox_client.delete(f"/api/v1/entities/{child1['id']}")
            homebox_client.delete(f"/api/v1/entities/{child2['id']}")
            homebox_client.delete(f"/api/v1/entities/{parent['id']}")

    def test_delete_location_by_id(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        seed = create_location_via_api(homebox_client, f"E2E-Loc-Del-{RUN_ID}")
        result = call_tool(
            mcp_client,
            mcp_headers,
            mcp_session,
            "delete_location_by_id",
            {"location_id": seed["id"]},
        )
        msg = require_ok(parse_tool_payload(result), "delete_location_by_id")
        assert isinstance(msg, str)
        assert "deleted successfully" in msg.lower()

        status = get_entity_status(homebox_client, seed["id"])
        assert status in (404, 410), f"Location still exists after delete: {status}"


# ── Tests: products (6 tools) ──────────────────────────────────────────────


@pytest.mark.e2e
class TestE2EProductTools:
    """Cover: search_products, add_product, update_product_by_id,
    add_bulk_products, delete_product_by_id, delete_bulk_products."""

    def _ensure_location(self, homebox_client) -> dict:
        loc_name = f"E2E-Loc-{RUN_ID}-{uuid.uuid4().hex[:6]}"
        return create_location_via_api(homebox_client, loc_name, "seeded for products")

    def test_add_product(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        loc = self._ensure_location(homebox_client)
        try:
            name = f"E2E-Add-Product-{RUN_ID}"
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "add_product",
                {
                    "identity": {
                        "name": name,
                        "description": "added via MCP",
                        "asset_id": f"ASSET-{RUN_ID}",
                    },
                    "location": {"id": loc["id"]},
                    "identifiers": {
                        "manufacturer": "TestCorp",
                        "model_number": "TC-100",
                        "serial_number": f"SN-{RUN_ID}",
                    },
                },
            )
            data = require_ok(parse_tool_payload(result), "add_product")
            assert isinstance(data, dict) and "id" in data

            verified = get_entity(homebox_client, data["id"])
            assert verified["name"] == name
            assert extract_parent_id(verified) == loc["id"]
            assert verified.get("description") == "added via MCP"
            homebox_client.delete(f"/api/v1/entities/{data['id']}")
        finally:
            homebox_client.delete(f"/api/v1/entities/{loc['id']}")

    def test_add_product_as_subitem(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        loc = self._ensure_location(homebox_client)
        parent = create_product_via_api(
            homebox_client, f"E2E-Parent-{RUN_ID}", loc["id"]
        )
        try:
            sub_name = f"E2E-Sub-{RUN_ID}"
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "add_product",
                {
                    "identity": {"name": sub_name},
                    "parent_item": {"id": parent["id"]},
                },
            )
            data = require_ok(parse_tool_payload(result), "add_product (subitem)")
            verified = get_entity(homebox_client, data["id"])
            assert verified["name"] == sub_name
            assert extract_parent_id(verified) == parent["id"]
            homebox_client.delete(f"/api/v1/entities/{data['id']}")
        finally:
            homebox_client.delete(f"/api/v1/entities/{parent['id']}")
            homebox_client.delete(f"/api/v1/entities/{loc['id']}")

    def test_update_product_by_id(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        loc = self._ensure_location(homebox_client)
        product = create_product_via_api(homebox_client, f"E2E-Upd-{RUN_ID}", loc["id"])
        try:
            new_name = f"E2E-Upd-Renamed-{RUN_ID}"
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "update_product_by_id",
                {
                    "item_id": product["id"],
                    "identity": {
                        "new_name": new_name,
                        "description": "renamed via MCP",
                    },
                    "identifiers": {"manufacturer": "RenamedCorp"},
                },
            )
            data = require_ok(parse_tool_payload(result), "update_product_by_id")
            assert isinstance(data, dict)

            verified = get_entity(homebox_client, product["id"])
            assert verified["name"] == new_name
            assert verified["description"] == "renamed via MCP"
            assert verified.get("manufacturer") == "RenamedCorp"
        finally:
            homebox_client.delete(f"/api/v1/entities/{product['id']}")
            homebox_client.delete(f"/api/v1/entities/{loc['id']}")

    def test_search_products_by_name(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        loc = self._ensure_location(homebox_client)
        unique = f"E2E-Search-{RUN_ID}"
        product = create_product_via_api(homebox_client, unique, loc["id"])
        try:
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "search_products",
                {"name": unique},
            )
            items = require_ok(parse_tool_payload(result), "search_products")
            assert isinstance(items, list), f"expected list: {items!r}"
            ids = {item["id"] for item in items if isinstance(item, dict)}
            assert product["id"] in ids, (
                f"created product {product['id']} not in search results {ids}"
            )
        finally:
            homebox_client.delete(f"/api/v1/entities/{product['id']}")
            homebox_client.delete(f"/api/v1/entities/{loc['id']}")

    def test_search_products_no_results(self, mcp_client, mcp_headers, mcp_session):
        result = call_tool(
            mcp_client,
            mcp_headers,
            mcp_session,
            "search_products",
            {"name": f"does-not-exist-{RUN_ID}-{uuid.uuid4().hex}"},
        )
        items = require_ok(parse_tool_payload(result), "search_products (none)")
        assert items == [] or items == "", f"expected empty result: {items!r}"

    def test_search_products_requires_at_least_one_filter(
        self, mcp_client, mcp_headers, mcp_session
    ):
        """search_products with no filters must surface an error string."""
        result = call_tool(
            mcp_client, mcp_headers, mcp_session, "search_products", {}
        )
        payload = parse_tool_payload(result)
        assert is_error_payload(payload), (
            f"Expected errornous response for empty filter, got {payload!r}"
        )

    def test_add_bulk_products(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        loc = self._ensure_location(homebox_client)
        try:
            names = [f"E2E-Bulk-{RUN_ID}-{i}" for i in range(3)]
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "add_bulk_products",
                {
                    "items": [
                        {
                            "identity": {
                                "name": names[i],
                                "description": f"bulk item {i}",
                            },
                            "location": {"id": loc["id"]},
                        }
                        for i in range(3)
                    ]
                },
            )
            data = require_ok(parse_tool_payload(result), "add_bulk_products")
            assert isinstance(data, list), f"expected list, got {data!r}"
            assert len(data) == 3

            created_ids = []
            for entry in data:
                assert isinstance(entry, dict), f"expected dict, got {entry!r}"
                assert "id" in entry
                created_ids.append(entry["id"])

            for i, entity_id in enumerate(created_ids):
                verified = get_entity(homebox_client, entity_id)
                assert verified["name"] == names[i], (
                    f"expected {names[i]!r} for {entity_id}, got {verified['name']!r}"
                )
        finally:
            homebox_client.delete(f"/api/v1/entities/{loc['id']}")

    def test_delete_product_by_id(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        loc = self._ensure_location(homebox_client)
        product = create_product_via_api(homebox_client, f"E2E-Del-{RUN_ID}", loc["id"])
        try:
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "delete_product_by_id",
                {
                    "item_id": product["id"],
                    "product_name": f"E2E-Del-{RUN_ID}",
                },
            )
            msg = require_ok(parse_tool_payload(result), "delete_product_by_id")
            assert isinstance(msg, str)
            assert "deleted successfully" in msg.lower()

            status = get_entity_status(homebox_client, product["id"])
            assert status in (404, 410), f"product still exists after delete: {status}"
        finally:
            homebox_client.delete(f"/api/v1/entities/{loc['id']}")

    def test_delete_bulk_products(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        loc = self._ensure_location(homebox_client)
        prods = [
            create_product_via_api(
                homebox_client, f"E2E-BulkDel-{RUN_ID}-{i}", loc["id"]
            )
            for i in range(2)
        ]
        try:
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "delete_bulk_products",
                {
                    "items": [
                        {"item_id": p["id"], "product_name": p["name"]} for p in prods
                    ]
                },
            )
            msgs = require_ok(parse_tool_payload(result), "delete_bulk_products")
            assert isinstance(msgs, list) and len(msgs) == 2
            for p in prods:
                status = get_entity_status(homebox_client, p["id"])
                assert status in (404, 410), (
                    f"{p['id']} still exists after bulk delete ({status})"
                )
        finally:
            homebox_client.delete(f"/api/v1/entities/{loc['id']}")


# ── Tests: tags (2 tools) ──────────────────────────────────────────────────


@pytest.mark.e2e
class TestE2ETagTools:
    """Cover: list_tags, create_tag."""

    def test_list_tags(
        self, mcp_client, mcp_headers, mcp_session, homebox_client
    ):
        # Pre-seed a tag so the list is non-empty when we call list_tags.
        seed_name = f"E2E-Tag-List-{RUN_ID}"
        seed_r = homebox_client.post("/api/v1/tags", json={"name": seed_name})
        assert seed_r.status_code in (200, 201), f"seed tag failed: {seed_r.text}"
        seed_id = seed_r.json()["id"]
        try:
            result = call_tool(mcp_client, mcp_headers, mcp_session, "list_tags", {})
            tags = require_ok(parse_tool_payload(result), "list_tags")
            assert isinstance(tags, list), f"expected list, got {tags!r}"
            ids = {t["id"] for t in tags if isinstance(t, dict)}
            assert seed_id in ids, f"seed tag {seed_id} not in {ids}"
        finally:
            homebox_client.delete(f"/api/v1/tags/{seed_id}")

    def test_create_tag(
        self, mcp_client, mcp_headers, mcp_session, homebox_client
    ):
        tag_name = f"E2E-Tag-Create-{RUN_ID}"
        result = call_tool(mcp_client, mcp_headers, mcp_session, "create_tag", {"name": tag_name})
        data = require_ok(parse_tool_payload(result), "create_tag")
        assert isinstance(data, dict)
        tag_id = data.get("id")
        assert tag_id, f"missing tag id: {data!r}"

        # Verify via API: tag must appear in the API list.
        r = homebox_client.get("/api/v1/tags")
        assert r.status_code == 200
        names = [t["name"] for t in r.json()] if isinstance(r.json(), list) else []
        assert tag_name in names, f"tag {tag_name} not in API list: {names}"

        # create_tag is idempotent (returns existing tag, not an error)
        result2 = call_tool(mcp_client, mcp_headers, mcp_session, "create_tag", {"name": tag_name})
        data2 = require_ok(parse_tool_payload(result2), "create_tag (idempotent)")
        assert isinstance(data2, dict)
        assert data2.get("id") == tag_id

        # Cleanup via API so subsequent runs are deterministic.
        homebox_client.delete(f"/api/v1/tags/{tag_id}")


# ── Tests: maintenance (4 tools) ───────────────────────────────────────────


@pytest.mark.e2e
class TestE2EMaintenanceTools:
    """Cover: create_maintenance_entry_for_product, list_maintenance_entries,
    update_maintenance_entry, delete_maintenance_entry."""

    def _seed_product(self, homebox_client) -> dict:
        loc = create_location_via_api(
            homebox_client, f"E2E-Maint-Loc-{RUN_ID}-{uuid.uuid4().hex[:6]}"
        )
        return create_product_via_api(
            homebox_client,
            f"E2E-Maint-Prod-{RUN_ID}-{uuid.uuid4().hex[:6]}",
            loc["id"],
        )

    def _cleanup_product(self, homebox_client, product: dict) -> None:
        # Deleting the entity cascades its maintenance entries on Homebox v0.26+.
        homebox_client.delete(f"/api/v1/entities/{product['id']}")

    def test_create_maintenance_entry(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        product = self._seed_product(homebox_client)
        try:
            name = f"Oil change {RUN_ID}"
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "create_maintenance_entry_for_product",
                {
                    "product_id": product["id"],
                    "name": name,
                    "description": "scheduled via MCP",
                    "cost": 42.5,
                    "scheduled_date": "2026-01-01",
                    "completed_date": "2026-01-05",
                },
            )
            data = require_ok(
                parse_tool_payload(result),
                "create_maintenance_entry_for_product",
            )
            assert isinstance(data, dict)
            entry_id = data.get("id")
            assert entry_id, f"missing entry id: {data!r}"
            assert data.get("name") == name
            # cost may be returned as string or number
            assert float(data.get("cost", 0)) == 42.5

            # Verify via API: the entry must appear in the entity's list.
            r = homebox_client.get(
                f"/api/v1/entities/{product['id']}/maintenance"
            )
            assert r.status_code == 200
            ids = {e["id"] for e in r.json() if isinstance(e, dict)}
            assert entry_id in ids, f"maintenance entry {entry_id} not in {ids}"
        finally:
            self._cleanup_product(homebox_client, product)

    def test_list_maintenance_entries(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        product = self._seed_product(homebox_client)
        seed_name = f"Inspection {RUN_ID}-{uuid.uuid4().hex[:6]}"
        seed_r = homebox_client.post(
            f"/api/v1/entities/{product['id']}/maintenance",
            json={
                "name": seed_name,
                "scheduledDate": "2026-02-01",
                "completedDate": "2026-02-02",
            },
        )
        assert seed_r.status_code in (200, 201), f"seed maint failed: {seed_r.text}"
        seed_id = seed_r.json()["id"]
        try:
            result = call_tool(mcp_client, mcp_headers, mcp_session, "list_maintenance_entries", {})
            entries = require_ok(parse_tool_payload(result), "list_maintenance_entries")
            assert isinstance(entries, list), f"expected list: {entries!r}"
            ids = {e["id"] for e in entries if isinstance(e, dict)}
            assert seed_id in ids, f"seed entry {seed_id} not in {ids}"
        finally:
            self._cleanup_product(homebox_client, product)

    def test_update_maintenance_entry(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        product = self._seed_product(homebox_client)
        seed_r = homebox_client.post(
            f"/api/v1/entities/{product['id']}/maintenance",
            json={
                "name": f"Original {RUN_ID}",
                "scheduledDate": "2026-03-01",
                "completedDate": "2026-03-02",
            },
        )
        assert seed_r.status_code in (200, 201), f"seed maint failed: {seed_r.text}"
        seed_entry = seed_r.json()
        try:
            new_name = f"Updated {RUN_ID}"
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "update_maintenance_entry",
                {
                    "entry_id": seed_entry["id"],
                    "product_id": product["id"],
                    "name": new_name,
                    "description": "updated via MCP",
                    "cost": 99.99,
                    "scheduled_date": "2026-04-01",
                    "completed_date": "2026-04-05",
                },
            )
            data = require_ok(parse_tool_payload(result), "update_maintenance_entry")
            assert isinstance(data, dict)
            assert data.get("id") == seed_entry["id"]

            # Verify via API: fetch the entity's maintenance and find the entry.
            r = homebox_client.get(
                f"/api/v1/entities/{product['id']}/maintenance"
            )
            assert r.status_code == 200
            found = None
            for entry in r.json():
                if entry.get("id") == seed_entry["id"]:
                    found = entry
                    break
            assert found is not None, (
                f"updated entry {seed_entry['id']} not in API list"
            )
            assert found.get("name") == new_name
            assert found.get("description") == "updated via MCP"
            assert float(found.get("cost", 0)) == 99.99
            assert found.get("scheduledDate") == "2026-04-01"
            assert found.get("completedDate") == "2026-04-05"
        finally:
            self._cleanup_product(homebox_client, product)

    def test_delete_maintenance_entry(self, mcp_client, mcp_headers, mcp_session, homebox_client):
        product = self._seed_product(homebox_client)
        seed_r = homebox_client.post(
            f"/api/v1/entities/{product['id']}/maintenance",
            json={
                "name": f"ToDelete {RUN_ID}",
                "scheduledDate": "2026-05-01",
                "completedDate": "2026-05-02",
            },
        )
        assert seed_r.status_code in (200, 201), f"seed maint failed: {seed_r.text}"
        entry_id = seed_r.json()["id"]
        try:
            result = call_tool(
                mcp_client,
                mcp_headers,
                mcp_session,
                "delete_maintenance_entry",
                {"entry_id": entry_id},
            )
            msg = require_ok(parse_tool_payload(result), "delete_maintenance_entry")
            assert isinstance(msg, str)
            assert "deleted successfully" in msg.lower()

            # Verify via API: entry must no longer be in the entity's list.
            r = homebox_client.get(
                f"/api/v1/entities/{product['id']}/maintenance"
            )
            assert r.status_code == 200
            ids = {e["id"] for e in r.json() if isinstance(e, dict)}
            assert entry_id not in ids, (
                f"entry {entry_id} still present after delete"
            )
        finally:
            self._cleanup_product(homebox_client, product)
