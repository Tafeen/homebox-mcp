"""Data models for Homebox MCP Server.

Grouped dataclasses that make the MCP tool surface intuitive for both
human operators and LLM agents. Targets the Homebox v0.26+ unified
`/api/v1/entities` API.
"""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProductIdentity:
    """Core product identification information.

    Fields:
        name: Product name (required)
        description: Detailed description of the product
        asset_id: Internal asset tracking ID
    """

    name: str
    description: str | None = None
    asset_id: str | None = None


@dataclass
class ProductIdentifiers:
    """Manufacturing and identification numbers.

    Fields:
        serial_number: Manufacturer serial number
        model_number: Product model number
        manufacturer: Manufacturer/brand name
    """

    serial_number: str | None = None
    model_number: str | None = None
    manufacturer: str | None = None


@dataclass
class PurchaseDetails:
    """Purchase and warranty information.

    Fields:
        price: Purchase price in your local currency
        seller: Where the item was purchased from (store name, website, etc.)
        date: Purchase date in ISO format (YYYY-MM-DD)
        warranty_expires: Warranty expiration date in ISO format (YYYY-MM-DD)
    """

    price: float | None = None
    seller: str | None = None
    date: str | None = None
    warranty_expires: str | None = None


@dataclass
class ProductStatus:
    """Product status flags.

    Fields:
        archived: Whether the item is archived (no longer actively tracked)
        insured: Whether the item is covered by insurance
        lifetime_warranty: Whether the item has a lifetime warranty
    """

    archived: bool | None = None
    insured: bool | None = None
    lifetime_warranty: bool | None = None


@dataclass
class ProductLocation:
    """Location information for organizing items.

    Fields:
        id: UUID of the location (preferred)
        name: Name of the location (will be looked up if id not provided)

    Note: Provide either id or name. If both provided, id takes precedence.
    """

    id: str | None = None  # UUID format: 808a28e1-f714-40d5-8295-d4f4cd1f3e43
    name: str | None = None


@dataclass
class ProductParentItem:
    """Parent item information for creating subitems.

    Fields:
        id: UUID of the parent item (preferred)
        name: Name of the parent item (resolved to ID when id is not provided)

    Note: Provide either id or name. If both provided, id takes precedence.
    """

    id: str | None = None
    name: str | None = None


@dataclass
class ProductMetadata:
    """Additional metadata and custom fields.

    Fields:
        notes: Free-form notes about the item
        quantity: Number of items (default 1)
        tag_ids: List of tag UUIDs to assign directly
        tag_names: List of tag names to resolve/create before assignment
        custom_fields: List of custom field dictionaries with 'name' and 'value' keys
    """

    notes: str | None = None
    quantity: int | None = None
    tag_ids: list[str] = field(default_factory=list)
    tag_names: list[str] = field(default_factory=list)
    custom_fields: list[dict[str, Any]] = field(default_factory=list)
