"""MCP server package for OpsRelay."""

from opsrelay.mcp_server.server import TOOL_HANDLERS, execute_tool, mcp

__all__ = ["TOOL_HANDLERS", "execute_tool", "mcp"]
