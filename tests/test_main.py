"""Tests for main.py MCP server functionality."""

from unittest.mock import AsyncMock, Mock, call, patch

import pytest


def _build_mock_response(payload, status_code=200):
    response = Mock(status_code=status_code)
    response.json.return_value = payload
    response.raise_for_status = Mock()
    return response


class TestHomeboxConfig:
    """Test configuration and authentication."""

    def test_resolve_homebox_config_from_env(self, mock_homebox_config, monkeypatch):
        """Test that config is correctly resolved from environment variables."""
        monkeypatch.setenv("HOMEBOX_BASE_URL", mock_homebox_config["base_url"])
        monkeypatch.setenv("HOMEBOX_USERNAME", mock_homebox_config["username"])
        monkeypatch.setenv("HOMEBOX_PASSWORD", mock_homebox_config["password"])

        # Import after setting env vars
        from main import _resolve_homebox_config

        config = _resolve_homebox_config()
        assert config.base_url == mock_homebox_config["base_url"]
        assert config.username == mock_homebox_config["username"]
        assert config.password == mock_homebox_config["password"]

    def test_resolve_homebox_config_missing_credentials(self, monkeypatch):
        """Test that missing credentials raise RuntimeError."""
        monkeypatch.delenv("HOMEBOX_USERNAME", raising=False)
        monkeypatch.delenv("HOMEBOX_PASSWORD", raising=False)

        from main import _resolve_homebox_config

        with pytest.raises(
            RuntimeError, match="HOMEBOX_USERNAME or HOMEBOX_PASSWORD not found"
        ):
            _resolve_homebox_config()

    def test_request_config_ignores_base_url_override(self, monkeypatch):
        """Request config should always use runtime/env base URL."""
        monkeypatch.setenv("HOMEBOX_BASE_URL", "https://env-homebox.example.com")
        monkeypatch.setenv("HOMEBOX_USERNAME", "env-user")
        monkeypatch.setenv("HOMEBOX_PASSWORD", "env-pass")

        from main import (
            REQUEST_HOMEBOX_CONFIG,
            clear_request_homebox_config,
            set_request_homebox_config,
        )

        token = set_request_homebox_config("request-user", "request-pass", None)
        try:
            config = REQUEST_HOMEBOX_CONFIG.get()
            assert config is not None
            assert config.base_url == "https://env-homebox.example.com"
            assert config.username == "request-user"
            assert config.password == "request-pass"
        finally:
            clear_request_homebox_config(token)


class TestHomeboxAuth:
    """Test authentication state management."""

    @pytest.mark.anyio
    async def test_login_homebox_success(self, mock_homebox_config, mock_auth_response):
        """Test successful login flow."""
        with patch("httpx.AsyncClient") as mock_client:
            mock_response = Mock()
            mock_response.json.return_value = mock_auth_response
            mock_response.raise_for_status = Mock()
            mock_client.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=mock_response
            )

            from main import HomeboxConfig, _login_homebox

            config = HomeboxConfig(**mock_homebox_config)
            auth_state = {"token": None, "attachment_token": None, "expires_at": None}

            await _login_homebox(config, auth_state)

            assert auth_state["token"] == mock_auth_response["token"]
            assert (
                auth_state["attachment_token"] == mock_auth_response["attachmentToken"]
            )
            assert auth_state["expires_at"] == mock_auth_response["expiresAt"]

    @pytest.mark.anyio
    async def test_make_homebox_request_forwards_collection_header(self, monkeypatch):
        """Collection selection should be propagated as X-Tenant."""
        monkeypatch.setenv("HOMEBOX_BASE_URL", "https://homebox.example.com")
        monkeypatch.setenv("HOMEBOX_USERNAME", "test@example.com")
        monkeypatch.setenv("HOMEBOX_PASSWORD", "secret")

        from main import _make_homebox_request as make_homebox_request
        from main import clear_request_homebox_config, set_request_homebox_config

        token = set_request_homebox_config(
            "test@example.com",
            "secret",
            "74f8bd18-778f-429c-830f-8f06ba09f8cc",
        )

        mock_response = Mock(status_code=200)
        mock_response.json.return_value = {"items": []}

        with (
            patch("main._login_homebox", new=AsyncMock()) as login_homebox,
            patch("httpx.AsyncClient") as mock_client_cls,
        ):
            mock_client = mock_client_cls.return_value.__aenter__.return_value
            mock_client.request = AsyncMock(return_value=mock_response)

            try:
                await make_homebox_request("GET", "/api/v1/entities")
            finally:
                clear_request_homebox_config(token)

        login_homebox.assert_awaited_once()
        _, kwargs = mock_client.request.call_args
        assert kwargs["headers"]["X-Tenant"] == "74f8bd18-778f-429c-830f-8f06ba09f8cc"


class TestToolRegistration:
    """Test MCP tool registration against current FastMCP internals."""

    def test_search_products_tool_registered(self):
        """search_products should be registered."""
        from main import mcp

        tool = mcp._tool_manager.get_tool("search_products")
        assert tool is not None
        assert tool.name == "search_products"

    def test_add_product_tool_registered(self):
        """add_product should still be registered."""
        from main import mcp

        tool = mcp._tool_manager.get_tool("add_product")
        assert tool is not None
        assert tool.name == "add_product"

    def test_delete_product_tool_registered(self):
        """delete_product_by_id should still be registered."""
        from main import mcp

        tool = mcp._tool_manager.get_tool("delete_product_by_id")
        assert tool is not None
        assert tool.name == "delete_product_by_id"


class TestAddProductInputNormalization:
    """Validate compatibility input mappings for add_product and add_bulk_products."""

    @pytest.mark.anyio
    async def test_add_product_accepts_identity_title_alias(self):
        """identity.title should be normalized to identity.name."""
        from main import add_product

        mock_create_response = _build_mock_response(
            {
                "id": "item-1",
                "name": "Book",
                "parentId": "loc-1",
            }
        )

        with (
            patch(
                "main._execute_homebox_api_call",
                new=AsyncMock(return_value=mock_create_response),
            ) as execute_call,
            patch("main._resolve_tag_ids", new=AsyncMock(return_value=[])),
        ):
            result = await add_product(
                identity={"title": "Book", "description": "A book"},
                location={"id": "loc-1"},
            )

        assert isinstance(result, dict)
        assert execute_call.await_count == 1
        create_call = next(
            call_args
            for call_args in execute_call.await_args_list
            if call_args.args[1] == "/api/v1/entities"
        )
        assert create_call.kwargs["json_data"]["name"] == "Book"
        assert create_call.kwargs["json_data"]["parentId"] == "loc-1"
        assert create_call.kwargs["json_data"]["description"] == "A book"
        assert create_call.args[1] == "/api/v1/entities"

    @pytest.mark.anyio
    async def test_add_product_allows_parent_item_id_without_location(self):
        """Creating a subitem should work with parent_item.id only."""
        from main import add_product

        calls = []

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            calls.append(
                {"method": method, "endpoint": endpoint, "json_data": json_data}
            )
            if method == "GET" and endpoint == "/api/v1/entities/parent-1":
                return _build_mock_response(
                    {"id": "parent-1", "name": "Box", "parentId": "loc-parent"}
                )
            if method == "POST" and endpoint == "/api/v1/entities":
                return _build_mock_response(
                    {"id": "item-2", "name": "Subitem", "parentId": "parent-1"}
                )
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ) as execute_call:
            result = await add_product(
                identity={"name": "Subitem", "description": "Child entity"},
                parent_item={"id": "parent-1"},
            )

        assert isinstance(result, dict)
        assert execute_call.await_count == 2
        create_call = next(
            call_info for call_info in calls if call_info["method"] == "POST"
        )
        # In v0.26+, parentId is set to the parent item ID for subitems
        assert create_call["json_data"]["parentId"] == "parent-1"
        assert create_call["json_data"]["description"] == "Child entity"

    @pytest.mark.anyio
    async def test_add_product_resolves_parent_item_name_and_prefers_it_over_location(
        self,
    ):
        """If both are provided, parent_item should win over location."""
        from main import add_product

        calls = []

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            calls.append(
                {
                    "method": method,
                    "endpoint": endpoint,
                    "params": params,
                    "json_data": json_data,
                }
            )
            if method == "GET" and endpoint == "/api/v1/entities":
                return _build_mock_response(
                    {
                        "items": [
                            {"id": "parent-2", "name": "Desk"},
                        ]
                    }
                )
            if method == "GET" and endpoint == "/api/v1/entities/parent-2":
                return _build_mock_response(
                    {"id": "parent-2", "name": "Desk", "parent": {"id": "loc-parent"}}
                )
            if method == "POST" and endpoint == "/api/v1/entities":
                return _build_mock_response({"id": "child-1", "name": "Drawer"})
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await add_product(
                identity={"name": "Drawer"},
                location={"id": "loc-should-not-be-used"},
                parent_item={"name": "Desk"},
            )

        assert result["id"] == "child-1"
        create_call = next(
            call_info for call_info in calls if call_info["method"] == "POST"
        )
        # In v0.26+, parentId is set to the parent item ID when parent_item is provided
        assert create_call["json_data"]["parentId"] == "parent-2"

    @pytest.mark.anyio
    async def test_add_product_retries_creation_without_fields_then_asset_id(self):
        """Subitem creation retries should remove fragile fields but preserve parentId."""
        from main import add_product

        calls = []

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            calls.append(
                {"method": method, "endpoint": endpoint, "json_data": json_data}
            )
            if method == "GET" and endpoint == "/api/v1/entities/parent-1":
                return _build_mock_response(
                    {"id": "parent-1", "name": "Box", "parentId": "loc-parent"}
                )
            if method == "POST" and endpoint == "/api/v1/entities":
                post_count = sum(
                    1 for call_info in calls if call_info["method"] == "POST"
                )
                if post_count == 1:
                    return "Error creating product 'Spare Part': 400 - invalid fields"
                if post_count == 2:
                    return "Error creating product 'Spare Part': 400 - invalid asset"
                return _build_mock_response({"id": "child-1", "name": "Spare Part"})
            if method == "GET" and endpoint == "/api/v1/entities/child-1":
                return _build_mock_response(
                    {
                        "id": "child-1",
                        "name": "Spare Part",
                        "parentId": "parent-1",
                        "fields": [],
                    }
                )
            if method == "PUT" and endpoint == "/api/v1/entities/child-1":
                return _build_mock_response(json_data)
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await add_product(
                identity={"name": "Spare Part", "asset_id": "ASSET-1"},
                parent_item={"id": "parent-1"},
                metadata={
                    "quantity": 2,
                    "custom_fields": [{"name": "SKU", "value": "SKU-1"}],
                },
            )

        assert result["fields"] == [{"name": "SKU", "value": "SKU-1"}]
        post_payloads = [
            call_info["json_data"]
            for call_info in calls
            if call_info["method"] == "POST"
        ]
        assert len(post_payloads) == 3
        assert post_payloads[0]["parentId"] == "parent-1"
        assert "fields" in post_payloads[0]
        assert "assetId" in post_payloads[0]
        assert post_payloads[1]["parentId"] == "parent-1"
        assert "fields" not in post_payloads[1]
        assert "assetId" in post_payloads[1]
        assert post_payloads[2]["parentId"] == "parent-1"
        assert "fields" not in post_payloads[2]
        assert "assetId" not in post_payloads[2]

    @pytest.mark.anyio
    async def test_add_product_field_fallback_skips_patch_when_fields_applied(self):
        """Field fallback should fetch the created item and avoid PUT if fields stuck."""
        from main import add_product

        calls = []
        intended_fields = [{"name": "kcal", "value": "120"}]

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            calls.append(
                {"method": method, "endpoint": endpoint, "json_data": json_data}
            )
            if method == "POST" and endpoint == "/api/v1/entities":
                return _build_mock_response({"id": "item-1", "name": "Food"})
            if method == "GET" and endpoint == "/api/v1/entities/item-1":
                return _build_mock_response(
                    {"id": "item-1", "name": "Food", "fields": intended_fields}
                )
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await add_product(
                identity={"name": "Food"},
                location={"id": "loc-1"},
                metadata={"custom_fields": intended_fields},
            )

        assert result["fields"] == intended_fields
        assert [call_info["method"] for call_info in calls] == ["POST", "GET"]

    @pytest.mark.anyio
    async def test_add_product_errors_when_parent_item_name_not_found(self):
        """Parent item by name should return a clear error when missing."""
        from main import add_product

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(return_value=_build_mock_response({"items": []})),
        ):
            result = await add_product(
                identity={"name": "Subitem"},
                parent_item={"name": "Missing Parent"},
            )

        assert isinstance(result, str)
        assert "Parent item 'Missing Parent' not found" in result

    @pytest.mark.anyio
    async def test_add_bulk_products_accepts_grouped_shape(self):
        """Bulk flow should accept grouped payloads and map aliases."""
        from main import add_bulk_products

        with patch(
            "main.add_product", new=AsyncMock(return_value={"id": "bulk-1"})
        ) as add:
            result = await add_bulk_products(
                [
                    {
                        "identity": {"title": "Grouped Product"},
                        "location": {"id": "loc-2"},
                    }
                ]
            )

        assert result == [{"id": "bulk-1"}]
        add.assert_awaited_once()
        call_kwargs = add.await_args.kwargs
        assert call_kwargs["identity"]["name"] == "Grouped Product"
        assert call_kwargs["location"]["id"] == "loc-2"

    @pytest.mark.anyio
    async def test_add_bulk_products_passes_parent_item_grouped_shape(self):
        """Bulk flow should pass grouped parent_item to add_product."""
        from main import add_bulk_products

        with patch(
            "main.add_product", new=AsyncMock(return_value={"id": "bulk-3"})
        ) as add:
            result = await add_bulk_products(
                [
                    {
                        "identity": {"name": "Subitem"},
                        "parent_item": {"id": "parent-3"},
                    }
                ]
            )

        assert result == [{"id": "bulk-3"}]
        add.assert_awaited_once()
        call_kwargs = add.await_args.kwargs
        assert call_kwargs["parent_item"]["id"] == "parent-3"


class TestSearchProducts:
    """Validate filter-based product search behavior."""

    @pytest.mark.anyio
    async def test_search_products_name_only_mode_runs_split_queries(self):
        """Name-only search should split the phrase into per-term queries."""
        from main import search_products

        calls = []

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            calls.append((method, endpoint, params))
            term = (params or {}).get("q")
            if term == "Office":
                return _build_mock_response(
                    {"items": [{"id": "item-1", "name": "Office"}]}
                )
            if term == "Chair":
                return _build_mock_response(
                    {
                        "items": [
                            {"id": "item-1", "name": "Office Chair"},
                            {"id": "item-2", "name": "Chair"},
                        ]
                    }
                )
            raise AssertionError(f"Unexpected term: {term}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await search_products(name="Office Chair")

        assert isinstance(result, list)
        assert [item["id"] for item in result] == ["item-1", "item-2"]
        assert len(calls) == 2

    @pytest.mark.anyio
    async def test_search_products_applies_additional_filters(self):
        """Non-name filters should refine deduplicated candidate items."""
        from main import search_products

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            if method == "GET" and endpoint == "/api/v1/entities":
                return _build_mock_response(
                    {
                        "items": [
                            {
                                "id": "item-1",
                                "name": "Workstation",
                                "manufacturer": "Acme",
                                "modelNumber": "WS-100",
                            },
                            {
                                "id": "item-2",
                                "name": "Workstation",
                                "manufacturer": "Other",
                                "modelNumber": "WS-100",
                            },
                        ]
                    }
                )
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await search_products(name="Workstation", manufacturer="Acme")

        assert result == [
            {
                "id": "item-1",
                "name": "Workstation",
                "manufacturer": "Acme",
                "modelNumber": "WS-100",
            }
        ]

    @pytest.mark.anyio
    async def test_search_products_fetches_by_item_id(self):
        """ID-only search should use direct entity lookup."""
        from main import search_products

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            if method == "GET" and endpoint == "/api/v1/entities/item-42":
                return _build_mock_response(
                    {"id": "item-42", "name": "Router", "assetId": "ASSET-42"}
                )
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await search_products(item_id="item-42")

        assert result == [{"id": "item-42", "name": "Router", "assetId": "ASSET-42"}]


class TestHomeboxTagSupport:
    """Validate Homebox tag inference and assignment behavior."""

    def test_infer_general_tags_returns_broad_categories_only(self):
        """Inference should use broad categories instead of product-specific words."""
        from main import _infer_general_tags

        inferred = _infer_general_tags(
            name="Office Desk Lamp",
            description="Workspace desk accessory for office lighting",
            manufacturer="Ikea",
            notes="Used in the home office",
        )

        assert inferred == ["Furniture", "Office"]
        assert "Lamp" not in inferred
        assert "Ikea" not in inferred

    @pytest.mark.anyio
    async def test_list_tags_uses_tags_endpoint(self, mock_tags_response):
        """list_tags should read from /api/v1/tags."""
        from main import list_tags

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(return_value=_build_mock_response(mock_tags_response)),
        ) as execute_call:
            result = await list_tags()

        assert result == [
            {"id": "tag-electronics", "name": "Electronics"},
            {"id": "tag-office", "name": "Office"},
        ]
        execute_call.assert_awaited_once_with("GET", "/api/v1/tags", "listing tags")

    @pytest.mark.anyio
    async def test_create_tag_reuses_existing_tag(self, mock_tags_response):
        """create_tag should avoid duplicates when a tag already exists."""
        from main import create_tag

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(return_value=_build_mock_response(mock_tags_response)),
        ) as execute_call:
            result = await create_tag("office")

        assert result == {"id": "tag-office", "name": "Office"}
        execute_call.assert_awaited_once_with("GET", "/api/v1/tags", "listing tags")

    @pytest.mark.anyio
    async def test_add_product_creates_missing_tags_and_uses_entities_endpoints(self):
        """Missing explicit/inferred tags should be created before entity assignment."""
        from main import add_product

        calls = []

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            calls.append(
                {
                    "method": method,
                    "endpoint": endpoint,
                    "params": params,
                    "json_data": json_data,
                }
            )
            if method == "GET" and endpoint == "/api/v1/tags":
                return _build_mock_response(
                    [
                        {"id": "tag-electronics", "name": "Electronics"},
                        {"id": "tag-office", "name": "Office"},
                    ]
                )
            if method == "POST" and endpoint == "/api/v1/tags":
                return _build_mock_response({"id": "tag-computer", "name": "Computer"})
            if method == "POST" and endpoint == "/api/v1/entities":
                return _build_mock_response({"id": "entity-1", "name": "Office Laptop"})
            if method == "GET" and endpoint == "/api/v1/entities/entity-1":
                return _build_mock_response(
                    {
                        "id": "entity-1",
                        "name": "Office Laptop",
                        "parent": {"id": "loc-1"},
                        "tags": [
                            {"id": "tag-office", "name": "Office"},
                            {"id": "tag-computer", "name": "Computer"},
                        ],
                    }
                )
            if method == "PUT" and endpoint == "/api/v1/entities/entity-1":
                return _build_mock_response(
                    {
                        "id": "entity-1",
                        "name": json_data["name"],
                        "tagIds": json_data.get("tagIds", []),
                    }
                )
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await add_product(
                identity={"name": "Office Laptop", "description": "Work laptop"},
                location={"id": "loc-1"},
                metadata={"tag_names": ["Office"]},
            )

        assert result["id"] == "entity-1"
        assert calls[0]["endpoint"] == "/api/v1/tags"
        assert calls[1] == {
            "method": "POST",
            "endpoint": "/api/v1/tags",
            "params": None,
            "json_data": {"name": "Computer"},
        }
        assert calls[2]["endpoint"] == "/api/v1/entities"
        assert calls[2]["json_data"]["parentId"] == "loc-1"
        assert calls[2]["json_data"]["tagIds"] == ["tag-office", "tag-computer"]
        assert [call_info["method"] for call_info in calls] == ["GET", "POST", "POST"]

    @pytest.mark.anyio
    async def test_update_product_by_id_preserves_existing_tags_when_inferred_tags_added(
        self,
    ):
        """Update flow should merge inferred tag IDs with existing entity tags."""
        from main import update_product_by_id

        calls = []

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            calls.append(
                {
                    "method": method,
                    "endpoint": endpoint,
                    "params": params,
                    "json_data": json_data,
                }
            )
            if method == "GET" and endpoint == "/api/v1/tags":
                return _build_mock_response([{"id": "tag-office", "name": "Office"}])
            if method == "POST" and endpoint == "/api/v1/tags":
                return _build_mock_response(
                    {"id": "tag-furniture", "name": "Furniture"}
                )
            if method == "GET" and endpoint == "/api/v1/entities/item-1":
                return _build_mock_response(
                    {
                        "id": "item-1",
                        "name": "Desk Lamp",
                        "parent": {"id": "loc-1"},
                        "tags": [{"id": "tag-existing", "name": "Lighting"}],
                    }
                )
            if method == "PUT" and endpoint == "/api/v1/entities/item-1":
                return _build_mock_response(
                    {"id": "item-1", "tagIds": json_data.get("tagIds", [])}
                )
            raise AssertionError(f"Unexpected API call: {method} {endpoint}")

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ):
            result = await update_product_by_id(
                item_id="item-1",
                identity={"description": "Office desk accessory"},
            )

        assert result["id"] == "item-1"
        assert calls[-1]["endpoint"] == "/api/v1/entities/item-1"
        assert calls[-1]["json_data"]["tagIds"] == [
            "tag-existing",
            "tag-furniture",
            "tag-office",
        ]

    @pytest.mark.anyio
    async def test_add_product_stops_when_missing_tag_creation_fails(self):
        """Entity creation should not proceed if a required inferred tag cannot be created."""
        from main import add_product

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            if method == "GET" and endpoint == "/api/v1/tags":
                return _build_mock_response([])
            if method == "POST" and endpoint == "/api/v1/tags":
                return "Error creating tag 'Office': 500 - boom"
            raise AssertionError(
                f"Unexpected API call after tag creation failure: {method} {endpoint}"
            )

        with patch(
            "main._execute_homebox_api_call", new=AsyncMock(side_effect=side_effect)
        ) as execute_call:
            result = await add_product(
                identity={"name": "Office Laptop", "description": "Laptop"},
                location={"id": "loc-1"},
                metadata={"tag_names": ["Office"]},
            )

        assert isinstance(result, str)
        assert "Error creating tag 'Office'" in result
        assert execute_call.await_args_list == [
            call("GET", "/api/v1/tags", "listing tags"),
            call(
                "POST",
                "/api/v1/tags",
                "creating tag 'Office'",
                json_data={"name": "Office"},
            ),
            call("GET", "/api/v1/tags", "listing tags"),
        ]


class TestCreateMaintenanceEntry:
    """Test maintenance entry creation functionality."""

    @pytest.fixture
    def mock_maintenance_response(self):
        """Mock successful maintenance entry creation response."""
        return {
            "id": "maint-123-uuid",
            "name": "Oil Change",
            "description": "Changed engine oil and filter",
            "cost": "45.99",
            "completedDate": "2025-01-15",
            "scheduledDate": "2025-01-15",
        }

    @pytest.fixture
    def mock_entities_search_response(self):
        """Mock entities search response for product resolution."""
        return {
            "items": [
                {
                    "id": "entity-456-uuid",
                    "name": "Lawn Mower",
                    "description": "Gas powered lawn mower",
                    "parentId": "loc-789-uuid",
                }
            ],
            "pagination": {"currentPage": 1, "totalPages": 1, "totalItems": 1},
        }

    @pytest.mark.anyio
    async def test_create_maintenance_entry_with_product_id(
        self, mock_maintenance_response
    ):
        """Test creating maintenance entry with direct product ID."""
        from main import create_maintenance_entry_for_product

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(return_value=Mock(json=lambda: mock_maintenance_response)),
        ) as execute_call:
            result = await create_maintenance_entry_for_product(
                product_id="entity-456-uuid",
                name="Oil Change",
                description="Changed engine oil and filter",
                cost=45.99,
            )

        assert isinstance(result, dict)
        assert result["id"] == "maint-123-uuid"
        assert result["name"] == "Oil Change"
        # Verify the correct endpoint was called
        execute_call.assert_awaited_once()
        call_args = execute_call.await_args
        assert call_args.kwargs["method"] == "POST"
        assert "entities/entity-456-uuid/maintenance" in call_args.kwargs["endpoint"]
        # Verify payload
        assert call_args.kwargs["json_data"]["name"] == "Oil Change"
        assert (
            call_args.kwargs["json_data"]["description"]
            == "Changed engine oil and filter"
        )
        assert call_args.kwargs["json_data"]["cost"] == "45.99"

    @pytest.mark.anyio
    async def test_create_maintenance_entry_with_product_name(
        self, mock_entities_search_response, mock_maintenance_response
    ):
        """Test creating maintenance entry by resolving product name first."""
        from main import create_maintenance_entry_for_product

        search_mock = Mock()
        search_mock.json.return_value = mock_entities_search_response

        create_mock = Mock()
        create_mock.json.return_value = mock_maintenance_response

        async def side_effect(
            method, endpoint, action_description, params=None, json_data=None
        ):
            if "entities" in endpoint and method == "GET":
                return search_mock
            return create_mock

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(side_effect=side_effect),
        ) as execute_call:
            result = await create_maintenance_entry_for_product(
                product_name="Lawn Mower",
                name="Blade Sharpening",
                cost=25.0,
            )

        assert isinstance(result, dict)
        assert result["name"] == "Oil Change"  # From mock response
        # Should have 2 calls: search + create
        assert execute_call.await_count == 2

    @pytest.mark.anyio
    async def test_create_maintenance_entry_defaults_dates_to_today(self):
        """Test that dates default to today when neither is provided."""
        from main import create_maintenance_entry_for_product

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(
                return_value=Mock(
                    json=lambda: {
                        "id": "maint-today",
                        "name": "Inspection",
                        "scheduledDate": "2025-01-15",
                        "completedDate": "2025-01-15",
                    }
                )
            ),
        ) as execute_call:
            await create_maintenance_entry_for_product(
                product_id="entity-uuid",
                name="Annual Inspection",
            )

        call_args = execute_call.await_args
        payload = call_args.kwargs["json_data"]
        # Both dates should be set (to today's date)
        assert "scheduledDate" in payload
        assert "completedDate" in payload
        # Verify dates are in ISO 8601 format (YYYY-MM-DD)
        assert len(payload["scheduledDate"]) == 10
        assert len(payload["completedDate"]) == 10

    @pytest.mark.anyio
    async def test_create_maintenance_entry_missing_name_error(self):
        """Test that missing name returns error."""
        from main import create_maintenance_entry_for_product

        result = await create_maintenance_entry_for_product(
            product_id="entity-uuid",
            name="",  # Empty name
        )

        assert isinstance(result, str)
        assert "name" in result.lower()
        assert "required" in result.lower()

    @pytest.mark.anyio
    async def test_create_maintenance_entry_missing_product_identifier(self):
        """Test that missing product_id and product_name returns error."""
        from main import create_maintenance_entry_for_product

        result = await create_maintenance_entry_for_product(
            name="Maintenance Task",
        )

        assert isinstance(result, str)
        assert "product_id" in result.lower() or "product_name" in result.lower()

    @pytest.mark.anyio
    async def test_create_maintenance_entry_product_not_found(self):
        """Test error handling when product name search returns no results."""
        from main import create_maintenance_entry_for_product

        empty_search_mock = Mock()
        empty_search_mock.json.return_value = {
            "items": [],
            "pagination": {"totalItems": 0},
        }

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(return_value=empty_search_mock),
        ):
            result = await create_maintenance_entry_for_product(
                product_name="NonExistent Product",
                name="Some Task",
            )

        assert isinstance(result, str)
        assert "not found" in result.lower()

    @pytest.mark.anyio
    async def test_create_maintenance_entry_api_error(self):
        """Test handling of API errors during creation."""
        from main import create_maintenance_entry_for_product

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(return_value="Error: 500 Internal Server Error"),
        ):
            result = await create_maintenance_entry_for_product(
                product_id="entity-uuid",
                name="Failed Task",
            )

        assert isinstance(result, str)
        assert "error" in result.lower()

    @pytest.mark.anyio
    async def test_maintenance_entry_scheduled_date_only_copies_to_completed(self):
        """Test that scheduled_date is copied to completed_date when only scheduled provided."""
        from main import create_maintenance_entry_for_product

        with patch(
            "main._execute_homebox_api_call",
            new=AsyncMock(
                return_value=Mock(
                    json=lambda: {
                        "id": "maint-scheduled",
                        "name": "Scheduled Task",
                        "scheduledDate": "2025-06-01",
                        "completedDate": "2025-06-01",
                    }
                )
            ),
        ) as execute_call:
            await create_maintenance_entry_for_product(
                product_id="entity-uuid",
                name="Scheduled Maintenance",
                scheduled_date="2025-06-01",
            )

        call_args = execute_call.await_args
        payload = call_args.kwargs["json_data"]
        # When only scheduled_date provided, completed_date should be set to same value
        assert payload["scheduledDate"] == "2025-06-01"
        assert payload["completedDate"] == "2025-06-01"
