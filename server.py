#!/usr/bin/env python3
"""Entry point for the Groww MCP server."""

from src.growmcp.server import mcp, main

# Expose mcp for `mcp dev` command
__all__ = ["mcp", "main"]

if __name__ == "__main__":
    main()
