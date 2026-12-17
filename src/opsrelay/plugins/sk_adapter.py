"""Optional Microsoft Semantic Kernel plugin adapter for OpsRelay enterprise tools.

Demonstrates cross-framework interoperability: the same SQLite-backed MCP tool
handlers can be exposed as Semantic Kernel `@kernel_function` methods without
requiring `semantic-kernel` in the default runtime environment.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, TypeVar

from opsrelay.mcp_server.server import execute_tool

F = TypeVar("F", bound=Callable[..., Any])

try:
    from semantic_kernel.functions import kernel_function

    SK_AVAILABLE = True
except ImportError:
    SK_AVAILABLE = False

    def kernel_function(
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> Callable[[F], F]:
        """Lightweight fallback decorator matching Semantic Kernel's @kernel_function signature."""

        def decorator(func: F) -> F:
            func.__sk_function__ = True  # type: ignore[attr-defined]
            func.__sk_name__ = name or func.__name__  # type: ignore[attr-defined]
            func.__sk_description__ = description or (func.__doc__ or "")  # type: ignore[attr-defined]
            return func

        return decorator


class OpsRelaySKPlugin:
    """Semantic Kernel plugin wrapping OpsRelay's enterprise governance tools."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path

    @kernel_function(
        name="lookup_employee",
        description="Look up a Northbridge Systems employee by ID, email, or name.",
    )
    def lookup_employee(self, identifier: str) -> str:
        res = execute_tool(
            "lookup_employee",
            {"identifier": identifier},
            db_path=self.db_path,
            enforce_rbac=False,
        )
        return json.dumps(res)

    @kernel_function(
        name="find_stale_licenses",
        description="Find SaaS licenses unused for more than 30 days to reclaim spend.",
    )
    def find_stale_licenses(self, days_threshold: int = 30) -> str:
        res = execute_tool(
            "find_stale_licenses",
            {"days_threshold": days_threshold},
            db_path=self.db_path,
            enforce_rbac=False,
        )
        return json.dumps(res)

    @kernel_function(
        name="check_department_budget",
        description="Check remaining annual budget and overrun risk for a department.",
    )
    def check_department_budget(self, department: str, proposed_spend_usd: float = 0.0) -> str:
        res = execute_tool(
            "check_department_budget",
            {"department": department, "proposed_spend_usd": proposed_spend_usd},
            db_path=self.db_path,
            enforce_rbac=False,
        )
        return json.dumps(res)

    @kernel_function(
        name="check_vendor_compliance",
        description="Check if a vendor is compliant or on the forbidden vendor list.",
    )
    def check_vendor_compliance(self, vendor_name: str) -> str:
        res = execute_tool(
            "check_vendor_compliance",
            {"vendor_name": vendor_name},
            db_path=self.db_path,
            enforce_rbac=False,
        )
        return json.dumps(res)


def register_with_kernel(kernel: Any, plugin_name: str = "OpsRelay") -> Any:
    """Register OpsRelaySKPlugin with a Semantic Kernel instance."""
    plugin = OpsRelaySKPlugin()
    return kernel.add_plugin(plugin, plugin_name=plugin_name)
