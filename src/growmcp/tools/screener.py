"""Screening tools for Groww MCP server.

Provides ETF screening, fundamental signal screening, and technical
signal screening using the instrument database and market data.
"""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_screener_tools(mcp: FastMCP) -> None:
    """Register screening tools with the MCP server."""

    @mcp.tool()
    def screen_etfs(
        query: Optional[str] = None,
        exchange: str = "NSE",
        limit: int = 20,
    ) -> list:
        """Screen ETFs available on the exchange.

        Searches the instrument database for ETFs and returns matching
        instruments with their details.

        Args:
            query: Optional search query to filter ETFs by name/symbol
            exchange: Stock exchange - NSE or BSE (default: NSE)
            limit: Maximum results to return (default: 20, max: 100)

        Returns:
            list of ETF instruments with their details
        """
        groww = get_groww_client()
        df = groww.get_all_instruments()

        # Filter for ETFs - symbols typically end with "ETF" or "IETF"
        # (e.g., "ABSLBANETF", "ALPHAETF", "NIFTYBEES", "GOLDBEES")
        mask = (
            df["trading_symbol"].str.contains("ETF", case=False, na=False)
            | df["trading_symbol"].str.contains("BEES", case=False, na=False)
            | df["trading_symbol"].str.contains("IETF", case=False, na=False)
            | df["name"].str.contains("ETF", case=False, na=False)
        )
        etfs = df[mask]

        # Also filter by exchange
        etfs = etfs[etfs["exchange"] == exchange.upper()]

        # Apply query filter if provided
        if query:
            etfs = etfs[
                etfs["trading_symbol"].str.contains(query.upper(), case=False, na=False)
                | etfs["groww_symbol"].str.contains(query.upper(), case=False, na=False)
            ]

        limit = min(limit, 100)
        return etfs.head(limit).to_dict(orient="records")

    @mcp.tool()
    def screen_fundamental_signals(
        trading_symbol: str,
        exchange: str = "NSE",
    ) -> dict:
        """Screen fundamental signals for a stock.

        Fetches the current quote and derives fundamental signals from
        available market data including price action, volume, and
        day-change metrics.

        Args:
            trading_symbol: Trading symbol (e.g., "RELIANCE")
            exchange: Stock exchange - NSE or BSE (default: NSE)

        Returns:
            dict with fundamental signals including:
            - Price action signals (52-week high/low proximity)
            - Volume signals
            - Day change analysis
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }

        quote = groww.get_quote(
            trading_symbol=trading_symbol.upper(),
            exchange=exchange_map.get(exchange.upper(), exchange),
            segment=groww.SEGMENT_CASH,
        )

        # Extract key metrics from quote
        ltp = float(quote.get("last_price", quote.get("ltp", 0)) or 0)
        day_change = float(quote.get("day_change", quote.get("change", 0)) or 0)
        day_change_pct = float(quote.get("day_change_perc", quote.get("day_change_percent", 0)) or 0)
        high_52w = float(quote.get("week_52_high", quote.get("high_52_week", 0)) or 0)
        low_52w = float(quote.get("week_52_low", quote.get("low_52_week", 0)) or 0)
        volume = float(quote.get("volume", 0) or 0)
        ohlc = quote.get("ohlc", {}) or {}
        open_price = float(ohlc.get("open", quote.get("open", 0)) or 0)
        close_price = float(ohlc.get("close", quote.get("close", 0)) or 0)

        signals = []

        # 52-week proximity signals
        if high_52w and ltp:
            pct_from_high = ((high_52w - ltp) / high_52w) * 100
            if pct_from_high <= 5:
                signals.append({
                    "signal": "Near 52-week high",
                    "strength": "bullish",
                    "detail": f"Trading within {pct_from_high:.1f}% of 52-week high ({high_52w})",
                })
            elif pct_from_high >= 30:
                signals.append({
                    "signal": "Far from 52-week high",
                    "strength": "neutral",
                    "detail": f"Trading {pct_from_high:.1f}% below 52-week high ({high_52w})",
                })

        if low_52w and ltp:
            pct_from_low = ((ltp - low_52w) / low_52w) * 100 if low_52w else 0
            if pct_from_low <= 5:
                signals.append({
                    "signal": "Near 52-week low",
                    "strength": "bearish",
                    "detail": f"Trading within {pct_from_low:.1f}% of 52-week low ({low_52w})",
                })

        # Day change signals
        if day_change_pct:
            if day_change_pct > 3:
                signals.append({
                    "signal": "Strong upward day",
                    "strength": "bullish",
                    "detail": f"Up {day_change_pct:.2f}% today",
                })
            elif day_change_pct < -3:
                signals.append({
                    "signal": "Strong downward day",
                    "strength": "bearish",
                    "detail": f"Down {abs(day_change_pct):.2f}% today",
                })

        # Gap analysis
        if open_price and close_price and ltp:
            gap = ((ltp - open_price) / open_price) * 100
            if abs(gap) > 1:
                direction = "up" if gap > 0 else "down"
                signals.append({
                    "signal": f"Gap {direction}",
                    "strength": "bullish" if gap > 0 else "bearish",
                    "detail": f"Price gapped {abs(gap):.2f}% from open",
                })

        return {
            "symbol": trading_symbol.upper(),
            "exchange": exchange.upper(),
            "ltp": ltp,
            "day_change": day_change,
            "day_change_percent": day_change_pct,
            "52_week_high": high_52w,
            "52_week_low": low_52w,
            "volume": volume,
            "signals": signals,
            "signal_count": len(signals),
        }

    @mcp.tool()
    def screen_technical_signals(
        trading_symbol: str,
        exchange: str = "NSE",
        segment: str = "CASH",
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> dict:
        """Screen technical signals for a stock.

        Analyzes recent price action using historical candles and computes
        technical signals including trend direction, momentum, and
        support/resistance levels.

        Args:
            trading_symbol: Trading symbol (e.g., "RELIANCE")
            exchange: Stock exchange - NSE, BSE, or MCX (default: NSE)
            segment: Market segment - CASH or FNO (default: CASH)
            start_time: Start time in "YYYY-MM-DD HH:mm:ss" format.
                       Defaults to 6 months ago.
            end_time: End time in "YYYY-MM-DD HH:mm:ss" format.
                     Defaults to now.

        Returns:
            list of technical signals with strength and detail
        """
        from datetime import datetime, timedelta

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

        if end_time is None:
            end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if start_time is None:
            start_time = (datetime.now() - timedelta(days=180)).strftime("%Y-%m-%d %H:%M:%S")

        candles = groww.get_historical_candle_data(
            trading_symbol=trading_symbol.upper(),
            exchange=exchange_map.get(exchange.upper(), exchange),
            segment=segment_map.get(segment.upper(), segment),
            start_time=start_time,
            end_time=end_time,
            interval_in_minutes=1440,
        )

        data = candles.get("data", candles)
        candle_data = data.get("candles", data) if isinstance(data, dict) else data

        closes = []
        for c in candle_data:
            if isinstance(c, (list, tuple)) and len(c) >= 5:
                closes.append(float(c[4]))
            elif isinstance(c, dict):
                closes.append(float(c.get("close", c.get("c", 0))))

        if len(closes) < 20:
            return [{"signal": "Insufficient data", "strength": "neutral",
                     "detail": "Need at least 20 candles for technical analysis"}]

        signals = []
        last_price = closes[-1]

        # Moving average signals
        sma_20 = sum(closes[-20:]) / 20
        sma_50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else None
        sma_200 = sum(closes[-200:]) / 200 if len(closes) >= 200 else None

        if last_price > sma_20:
            signals.append({"signal": "Price above 20-day SMA", "strength": "bullish",
                            "detail": f"Price {last_price:.2f} > SMA20 {sma_20:.2f}"})
        else:
            signals.append({"signal": "Price below 20-day SMA", "strength": "bearish",
                            "detail": f"Price {last_price:.2f} < SMA20 {sma_20:.2f}"})

        if sma_50 and last_price > sma_50:
            signals.append({"signal": "Price above 50-day SMA", "strength": "bullish",
                            "detail": f"Price {last_price:.2f} > SMA50 {sma_50:.2f}"})
        elif sma_50:
            signals.append({"signal": "Price below 50-day SMA", "strength": "bearish",
                            "detail": f"Price {last_price:.2f} < SMA50 {sma_50:.2f}"})

        if sma_200 and last_price > sma_200:
            signals.append({"signal": "Price above 200-day SMA", "strength": "bullish",
                            "detail": f"Price {last_price:.2f} > SMA200 {sma_200:.2f}"})
        elif sma_200:
            signals.append({"signal": "Price below 200-day SMA", "strength": "bearish",
                            "detail": f"Price {last_price:.2f} < SMA200 {sma_200:.2f}"})

        # Golden cross / death cross
        if sma_50 and len(closes) >= 60:
            prev_sma_20 = sum(closes[-21:-1]) / 20
            prev_sma_50 = sum(closes[-51:-1]) / 50
            if prev_sma_20 <= prev_sma_50 and sma_20 > sma_50:
                signals.append({"signal": "Golden Cross", "strength": "bullish",
                                "detail": "20-day SMA crossed above 50-day SMA"})
            elif prev_sma_20 >= prev_sma_50 and sma_20 < sma_50:
                signals.append({"signal": "Death Cross", "strength": "bearish",
                                "detail": "20-day SMA crossed below 50-day SMA"})

        # RSI
        period = 14
        if len(closes) > period:
            gains = []
            losses = []
            for i in range(1, len(closes)):
                diff = closes[i] - closes[i - 1]
                gains.append(max(diff, 0))
                losses.append(max(-diff, 0))
            avg_gain = sum(gains[-period:]) / period
            avg_loss = sum(losses[-period:]) / period
            if avg_loss == 0:
                rsi = 100.0
            else:
                rsi = 100 - (100 / (1 + (avg_gain / avg_loss)))

            if rsi >= 70:
                signals.append({"signal": "RSI Overbought", "strength": "bearish",
                                "detail": f"RSI at {rsi:.1f} (overbought threshold: 70)"})
            elif rsi <= 30:
                signals.append({"signal": "RSI Oversold", "strength": "bullish",
                                "detail": f"RSI at {rsi:.1f} (oversold threshold: 30)"})
            else:
                signals.append({"signal": "RSI Neutral", "strength": "neutral",
                                "detail": f"RSI at {rsi:.1f}"})

        # Support/resistance from recent range
        recent_high = max(c["high"] for c in candle_data[-20:]) if candle_data else None
        recent_low = min(c["low"] for c in candle_data[-20:]) if candle_data else None

        if recent_high and recent_low:
            signals.append({"signal": "Recent Range", "strength": "neutral",
                            "detail": f"20-day range: {recent_low:.2f} - {recent_high:.2f}"})

        return {
            "symbol": trading_symbol.upper(),
            "exchange": exchange.upper(),
            "last_price": last_price,
            "signals": signals,
            "signal_count": len(signals),
        }