"""Margin calculation tools for Groww MCP server."""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_margin_tools(mcp: FastMCP) -> None:
    """Register margin calculation tools with the MCP server."""

    @mcp.tool()
    def get_available_margin() -> dict:
        """Get available margin details across all segments.

        Returns margin information for equity, F&O, and commodity segments
        including cash available, collateral, and segment-specific details.

        Returns:
            dict with:
            - clear_cash_available: Available cash
            - net_margin_used: Total margin used across segments
            - brokerage_and_charges: Estimated charges
            - collateral_used, collateral_available: Collateral details
            - fno_details: SPAN margin, exposure margin, balance for futures/options
            - equity_details: CNC and MIS margin tracking
            - commodity_details: SPAN, exposure, tender, special margins, MTM
        """
        groww = get_groww_client()
        return groww.get_available_margin_details()

    @mcp.tool()
    def calculate_order_margin(
        trading_symbol: str,
        quantity: int,
        exchange: str,
        segment: str,
        product: str,
        order_type: str,
        transaction_type: str,
        price: Optional[float] = None,
    ) -> dict:
        """Calculate margin required for a potential order.

        Useful for checking margin requirements before placing an order.
        Primarily used for F&O segment orders.

        Args:
            trading_symbol: Trading symbol as defined by exchange
            quantity: Number of units for the order
            exchange: Stock exchange - NSE, BSE, or MCX
            segment: Market segment - CASH, FNO, or COMMODITY
            product: Product type - CNC, MIS, or NRML
            order_type: Order type - LIMIT, MARKET, STOP_LOSS, STOP_LOSS_MARKET
            transaction_type: BUY or SELL
            price: Price for limit orders (optional)

        Returns:
            dict with:
            - exposure_margin, span_margin: F&O margin components
            - option_premium: Premium cost for options
            - brokerage_and_charges: Estimated charges
            - total_margin_required: Total margin needed
            - cnc_margin, mis_margin: Equity margin details
            - physical_delivery_margin: For derivative delivery
        """
        groww = get_groww_client()

        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }
        order_type_map = {
            "LIMIT": groww.ORDER_TYPE_LIMIT,
            "MARKET": groww.ORDER_TYPE_MARKET,
            "STOP_LOSS": groww.ORDER_TYPE_STOP_LOSS,
            "STOP_LOSS_MARKET": groww.ORDER_TYPE_STOP_LOSS_MARKET,
        }
        transaction_type_map = {
            "BUY": groww.TRANSACTION_TYPE_BUY,
            "SELL": groww.TRANSACTION_TYPE_SELL,
        }
        product_map = {
            "CNC": groww.PRODUCT_CNC,
            "MIS": groww.PRODUCT_MIS,
            "NRML": groww.PRODUCT_NRML,
        }

        kwargs = {
            "trading_symbol": trading_symbol,
            "quantity": quantity,
            "exchange": exchange_map.get(exchange.upper(), exchange),
            "segment": segment_map.get(segment.upper(), segment),
            "product": product_map.get(product.upper(), product),
            "order_type": order_type_map.get(order_type.upper(), order_type),
            "transaction_type": transaction_type_map.get(
                transaction_type.upper(), transaction_type
            ),
        }

        if price is not None:
            kwargs["price"] = price

        return groww.get_order_margin_details(**kwargs)
