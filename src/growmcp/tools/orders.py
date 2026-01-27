"""Order management tools for Groww MCP server."""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_order_tools(mcp: FastMCP) -> None:
    """Register order management tools with the MCP server."""

    @mcp.tool()
    def place_order(
        trading_symbol: str,
        quantity: int,
        exchange: str,
        segment: str,
        product: str,
        order_type: str,
        transaction_type: str,
        validity: str = "DAY",
        price: Optional[float] = None,
        trigger_price: Optional[float] = None,
        order_reference_id: Optional[str] = None,
    ) -> dict:
        """Place a new order on Groww.

        Args:
            trading_symbol: Trading symbol as defined by exchange (e.g., "RELIANCE", "NIFTY24JAN23000CE")
            quantity: Number of units to order
            exchange: Stock exchange - NSE, BSE, or MCX
            segment: Market segment - CASH, FNO, or COMMODITY
            product: Product type - CNC (delivery), MIS (intraday), NRML (F&O normal)
            order_type: Order type - LIMIT, MARKET, STOP_LOSS, or STOP_LOSS_MARKET
            transaction_type: BUY or SELL
            validity: Order validity - DAY or IOC (default: DAY)
            price: Price for limit orders (required for LIMIT and STOP_LOSS)
            trigger_price: Trigger price for stop-loss orders
            order_reference_id: Optional 8-20 char alphanumeric reference ID

        Returns:
            dict with groww_order_id, order_status, and order_reference_id
        """
        groww = get_groww_client()

        # Map string values to SDK constants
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
        validity_map = {
            "DAY": groww.VALIDITY_DAY,
            "IOC": groww.VALIDITY_IOC,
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
            "validity": validity_map.get(validity.upper(), validity),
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
        if trigger_price is not None:
            kwargs["trigger_price"] = trigger_price
        if order_reference_id is not None:
            kwargs["order_reference_id"] = order_reference_id

        return groww.place_order(**kwargs)

    @mcp.tool()
    def modify_order(
        groww_order_id: str,
        segment: str,
        quantity: int,
        order_type: str,
        price: Optional[float] = None,
        trigger_price: Optional[float] = None,
    ) -> dict:
        """Modify an existing pending or open order.

        Args:
            groww_order_id: The Groww order ID to modify
            segment: Market segment - CASH, FNO, or COMMODITY
            quantity: New quantity for the order
            order_type: New order type - LIMIT, MARKET, STOP_LOSS, or STOP_LOSS_MARKET
            price: New price for limit orders
            trigger_price: New trigger price for stop-loss orders

        Returns:
            dict with updated groww_order_id and order_status
        """
        groww = get_groww_client()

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

        kwargs = {
            "groww_order_id": groww_order_id,
            "segment": segment_map.get(segment.upper(), segment),
            "quantity": quantity,
            "order_type": order_type_map.get(order_type.upper(), order_type),
        }

        if price is not None:
            kwargs["price"] = price
        if trigger_price is not None:
            kwargs["trigger_price"] = trigger_price

        return groww.modify_order(**kwargs)

    @mcp.tool()
    def cancel_order(groww_order_id: str, segment: str) -> dict:
        """Cancel a pending or open order.

        Args:
            groww_order_id: The Groww order ID to cancel
            segment: Market segment - CASH, FNO, or COMMODITY

        Returns:
            dict with groww_order_id and final order_status
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.cancel_order(
            groww_order_id=groww_order_id,
            segment=segment_map.get(segment.upper(), segment),
        )

    @mcp.tool()
    def get_order_list(
        page: int = 0,
        page_size: int = 25,
        segment: Optional[str] = None,
    ) -> dict:
        """Get list of orders (including pending, executed, cancelled).

        Args:
            page: Page number for pagination (default: 0)
            page_size: Number of orders per page (default: 25)
            segment: Optional filter by segment - CASH, FNO, or COMMODITY

        Returns:
            dict with list of orders including:
            - groww_order_id, trading_symbol, exchange, segment
            - order_type, transaction_type, product
            - quantity, price, trigger_price
            - order_status (PENDING, OPEN, EXECUTED, CANCELLED, REJECTED)
            - placed_at, updated_at timestamps
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        kwargs = {"page": page, "page_size": page_size}
        if segment:
            kwargs["segment"] = segment_map.get(segment.upper(), segment)

        return groww.get_order_list(**kwargs)

    @mcp.tool()
    def get_order_status(groww_order_id: str, segment: str) -> dict:
        """Get the status of a specific order.

        Args:
            groww_order_id: The Groww order ID
            segment: Market segment - CASH, FNO, or COMMODITY

        Returns:
            dict with order status details
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.get_order_status(
            groww_order_id=groww_order_id,
            segment=segment_map.get(segment.upper(), segment),
        )

    @mcp.tool()
    def get_order_detail(groww_order_id: str, segment: str) -> dict:
        """Get detailed information about a specific order.

        Args:
            groww_order_id: The Groww order ID
            segment: Market segment - CASH, FNO, or COMMODITY

        Returns:
            dict with complete order details including:
            - Order info (symbol, quantity, price, type)
            - Status and timestamps
            - Execution details
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.get_order_detail(
            groww_order_id=groww_order_id,
            segment=segment_map.get(segment.upper(), segment),
        )

    @mcp.tool()
    def get_trades_for_order(
        groww_order_id: str,
        segment: str,
        page: int = 0,
        page_size: int = 25,
    ) -> dict:
        """Get list of trades executed for a specific order.

        Args:
            groww_order_id: The Groww order ID
            segment: Market segment - CASH, FNO, or COMMODITY
            page: Page number for pagination (default: 0)
            page_size: Number of trades per page (default: 25)

        Returns:
            dict with list of trades for the order
        """
        groww = get_groww_client()

        segment_map = {
            "CASH": groww.SEGMENT_CASH,
            "FNO": groww.SEGMENT_FNO,
            "COMMODITY": groww.SEGMENT_COMMODITY,
        }

        return groww.get_trade_list_for_order(
            groww_order_id=groww_order_id,
            segment=segment_map.get(segment.upper(), segment),
            page=page,
            page_size=page_size,
        )
