"""Utility tools for Groww MCP server.

Provides general-purpose computation tools for trading calculations.
"""

from mcp.server.fastmcp import FastMCP


def register_utils_tools(mcp: FastMCP) -> None:
    """Register utility tools with the MCP server."""

    @mcp.tool()
    def compute_numbers(
        expression: str,
    ) -> dict:
        """Compute a mathematical expression.

        Evaluates a mathematical expression safely. Supports basic
        arithmetic (+, -, *, /), parentheses, and common functions
        (abs, min, max, round, pow, sqrt).

        Args:
            expression: Mathematical expression to evaluate
                       (e.g., "100 * 0.5 + 25", "max(10, 20) * 2")

        Returns:
            dict with the computed result
        """
        import math

        # Whitelist of allowed functions
        allowed = {
            "abs": abs,
            "min": min,
            "max": max,
            "round": round,
            "pow": pow,
            "sqrt": math.sqrt,
            "floor": math.floor,
            "ceil": math.ceil,
        }

        # Basic safety: only allow digits, operators, parentheses, dots, commas, spaces, and function names
        import re
        if not re.match(r'^[0-9+\-*/().,\s\w]+$', expression):
            return {"error": "Expression contains disallowed characters"}

        try:
            # Use eval with restricted globals
            result = eval(expression, {"__builtins__": {}}, allowed)
            return {
                "expression": expression,
                "result": result,
                "result_type": type(result).__name__,
            }
        except ZeroDivisionError:
            return {"error": "Division by zero"}
        except Exception as e:
            return {"error": f"Failed to evaluate expression: {str(e)}"}