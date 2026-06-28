# Pytest configuration and shared fixtures


import pytest


@pytest.fixture
def anyio_backend():
    """Force anyio-backed tests to use asyncio only."""
    return "asyncio"


@pytest.fixture
def mock_homebox_config():
    """Mock Homebox configuration for testing."""
    return {
        "base_url": "https://test-homebox.example.com",
        "username": "test@example.com",
        "password": "test_password",
    }


@pytest.fixture
def mock_auth_response():
    """Mock successful authentication response."""
    return {
        "token": "test_token_123",
        "attachmentToken": "test_attachment_token_456",
        "expiresAt": "2025-12-31T23:59:59Z",
    }


@pytest.fixture
def mock_locations_response():
    """Mock locations tree response."""
    return [
        {
            "id": "808a28e1-f714-40d5-8295-d4f4cd1f3e43",
            "name": "Living Room",
            "description": "Main living area",
            "children": [
                {
                    "id": "908a28e1-f714-40d5-8295-d4f4cd1f3e44",
                    "name": "Storage Closet",
                    "description": "Under stairs storage",
                    "children": [],
                }
            ],
        },
        {
            "id": "a08a28e1-f714-40d5-8295-d4f4cd1f3e45",
            "name": "Garage",
            "description": "Workshop and storage",
            "children": [],
        },
    ]


@pytest.fixture
def mock_items_response():
    """Mock items search response."""
    return {
        "items": [
            {
                "id": "b08a28e1-f714-40d5-8295-d4f4cd1f3e46",
                "name": "Test Product",
                "description": "A test product for unit tests",
                "locationId": "808a28e1-f714-40d5-8295-d4f4cd1f3e43",
                "quantity": 1,
            }
        ],
        "pagination": {"currentPage": 1, "totalPages": 1, "totalItems": 1},
    }


@pytest.fixture
def mock_tags_response():
    """Mock Homebox tags response."""
    return [
        {"id": "tag-electronics", "name": "Electronics"},
        {"id": "tag-office", "name": "Office"},
    ]
