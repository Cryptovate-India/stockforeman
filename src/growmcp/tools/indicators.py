"""Technical indicator and candlestick pattern tools for Groww MCP server."""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_indicator_tools(mcp: FastMCP) -> None:
    """Register technical indicator tools with the MCP server."""

    @mcp.tool()
    def get_technical_indicators(
        trading_symbol: str,
        exchange: str,
        segment: str,
        start_time: str,
        end_time: str,
        interval_in_minutes: Optional[int] = 1440,
        indicators: Optional[list[str]] = None,
    ) -> dict:
        """Calculate technical indicators for an instrument.

        Computes common technical indicators from historical candle data:
        SMA (Simple Moving Average), EMA (Exponential Moving Average),
        RSI (Relative Strength Index), MACD, and Bollinger Bands.

        Args:
            trading_symbol: Trading symbol (e.g., "RELIANCE")
            exchange: Stock exchange - NSE, BSE, or MCX
            segment: Market segment - CASH or FNO
            start_time: Start time in "YYYY-MM-DD HH:mm:ss" format
            end_time: End time in "YYYY-MM-DD HH:mm:ss" format
            interval_in_minutes: Candle interval (1, 5, 10, 60, 240, 1440, 10080)
            indicators: List of indicators to compute. Options:
                        "sma", "ema", "rsi", "macd", "bollinger".
                        Default: all of them.

        Returns:
            dict with calculated indicator values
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

        candles = groww.get_historical_candle_data(
            trading_symbol=trading_symbol,
            exchange=exchange_map.get(exchange.upper(), exchange),
            segment=segment_map.get(segment.upper(), segment),
            start_time=start_time,
            end_time=end_time,
            interval_in_minutes=interval_in_minutes,
        )

        data = candles.get("data", candles)
        candle_data = data.get("candles", data) if isinstance(data, dict) else data

        closes = []
        for c in candle_data:
            if isinstance(c, (list, tuple)) and len(c) >= 5:
                closes.append(float(c[4]))
            elif isinstance(c, dict):
                closes.append(float(c.get("close", c.get("c", 0))))

        if not closes:
            return {"error": "No candle data available"}

        if indicators is None:
            indicators = ["sma", "ema", "rsi", "macd", "bollinger"]

        result = {"symbol": trading_symbol, "close_count": len(closes),
                  "last_close": closes[-1]}

        # SMA
        if "sma" in indicators:
            sma_20 = sum(closes[-20:]) / min(20, len(closes)) if len(closes) >= 20 else None
            sma_50 = sum(closes[-50:]) / min(50, len(closes)) if len(closes) >= 50 else None
            sma_200 = sum(closes[-200:]) / min(200, len(closes)) if len(closes) >= 200 else None
            result["sma"] = {
                "sma_20": round(sma_20, 2) if sma_20 else None,
                "sma_50": round(sma_50, 2) if sma_50 else None,
                "sma_200": round(sma_200, 2) if sma_200 else None,
            }

        # EMA
        if "ema" in indicators:
            def _ema(values: list, period: int) -> float:
                if len(values) < period:
                    return None
                multiplier = 2 / (period + 1)
                ema = sum(values[:period]) / period
                for v in values[period:]:
                    ema = (v - ema) * multiplier + ema
                return ema

            ema_12 = _ema(closes, 12)
            ema_26 = _ema(closes, 26)
            ema_50 = _ema(closes, 50)
            result["ema"] = {
                "ema_12": round(ema_12, 2) if ema_12 else None,
                "ema_26": round(ema_26, 2) if ema_26 else None,
                "ema_50": round(ema_50, 2) if ema_50 else None,
            }

        # RSI (14-period)
        if "rsi" in indicators:
            period = 14
            if len(closes) > period:
                gains = []
                losses = []
                for i in range(1, len(closes)):
                    diff = closes[i] - closes[i - 1]
                    gains.append(max(diff, 0))
                    losses.append(max(-diff, 0))
                avg_gain = sum(gains[:period]) / period
                avg_loss = sum(losses[:period]) / period
                for i in range(period, len(gains)):
                    avg_gain = (avg_gain * (period - 1) + gains[i]) / period
                    avg_loss = (avg_loss * (period - 1) + losses[i]) / period
                if avg_loss == 0:
                    rsi = 100.0
                else:
                    rs = avg_gain / avg_loss
                    rsi = 100 - (100 / (1 + rs))
                result["rsi"] = {"period": period, "value": round(rsi, 2)}
            else:
                result["rsi"] = {"period": period, "value": None}

        # MACD
        if "macd" in indicators:
            def _ema_series(values: list, period: int) -> list:
                if len(values) < period:
                    return []
                multiplier = 2 / (period + 1)
                ema_values = [sum(values[:period]) / period]
                for v in values[period:]:
                    ema_values.append((v - ema_values[-1]) * multiplier + ema_values[-1])
                return ema_values

            ema_12 = _ema_series(closes, 12)
            ema_26 = _ema_series(closes, 26)
            if ema_12 and ema_26:
                macd_line = [a - b for a, b in zip(ema_12, ema_26)]
                signal_line = _ema_series(macd_line, 9)
                if signal_line:
                    result["macd"] = {
                        "macd_line": round(macd_line[-1], 2),
                        "signal_line": round(signal_line[-1], 2),
                        "histogram": round(macd_line[-1] - signal_line[-1], 2),
                    }
                else:
                    result["macd"] = {"macd_line": round(macd_line[-1], 2),
                                      "signal_line": None, "histogram": None}
            else:
                result["macd"] = {"macd_line": None, "signal_line": None, "histogram": None}

        # Bollinger Bands
        if "bollinger" in indicators:
            period = 20
            if len(closes) >= period:
                window = closes[-period:]
                mean = sum(window) / period
                variance = sum((x - mean) ** 2 for x in window) / period
                std_dev = variance ** 0.5
                result["bollinger"] = {
                    "period": period,
                    "std_dev_multiplier": 2,
                    "upper_band": round(mean + 2 * std_dev, 2),
                    "middle_band": round(mean, 2),
                    "lower_band": round(mean - 2 * std_dev, 2),
                }
            else:
                result["bollinger"] = {"period": period, "upper_band": None,
                                       "middle_band": None, "lower_band": None}

        return result

    @mcp.tool()
    def detect_candlestick_patterns(
        trading_symbol: str,
        exchange: str,
        segment: str,
        start_time: str,
        end_time: str,
        interval_in_minutes: Optional[int] = 1440,
    ) -> dict:
        """Detect common candlestick patterns in historical data.

        Scans recent historical candles and identifies common candlestick
        patterns including Doji, Hammer, Shooting Star, Engulfing, and
        Morning/Evening Star.

        Args:
            trading_symbol: Trading symbol (e.g., "RELIANCE")
            exchange: Stock exchange - NSE, BSE, or MCX
            segment: Market segment - CASH or FNO
            start_time: Start time in "YYYY-MM-DD HH:mm:ss" format
            end_time: End time in "YYYY-MM-DD HH:mm:ss" format
            interval_in_minutes: Candle interval (default: 1440 for daily)

        Returns:
            dict with detected patterns for the most recent candles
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

        candles = groww.get_historical_candle_data(
            trading_symbol=trading_symbol,
            exchange=exchange_map.get(exchange.upper(), exchange),
            segment=segment_map.get(segment.upper(), segment),
            start_time=start_time,
            end_time=end_time,
            interval_in_minutes=interval_in_minutes,
        )

        data = candles.get("data", candles)
        candle_data = data.get("candles", data) if isinstance(data, dict) else data

        parsed = []
        for c in candle_data:
            if isinstance(c, (list, tuple)) and len(c) >= 5:
                parsed.append({
                    "timestamp": c[0], "open": float(c[1]), "high": float(c[2]),
                    "low": float(c[3]), "close": float(c[4]),
                })
            elif isinstance(c, dict):
                parsed.append({
                    "timestamp": c.get("timestamp", c.get("time")),
                    "open": float(c.get("open", 0)),
                    "high": float(c.get("high", 0)),
                    "low": float(c.get("low", 0)),
                    "close": float(c.get("close", 0)),
                })

        if len(parsed) < 3:
            return {"error": "Not enough candle data for pattern detection"}

        def _detect_patterns(candles: list) -> list:
            patterns = []
            for i in range(len(candles)):
                c = candles[i]
                body = abs(c["close"] - c["open"])
                upper_shadow = c["high"] - max(c["open"], c["close"])
                lower_shadow = min(c["open"], c["close"]) - c["low"]
                range_ = c["high"] - c["low"]
                if range_ == 0:
                    continue

                found = []

                if body / range_ < 0.1:
                    found.append("Doji")

                if lower_shadow > 2 * body and upper_shadow < body and c["close"] > c["open"]:
                    found.append("Hammer")

                if upper_shadow > 2 * body and lower_shadow < body and c["close"] < c["open"]:
                    found.append("Shooting Star")

                if i > 0:
                    prev = candles[i - 1]
                    if (prev["close"] < prev["open"] and c["close"] > c["open"] and
                            c["open"] <= prev["close"] and c["close"] >= prev["open"]):
                        found.append("Bullish Engulfing")

                    if (prev["close"] > prev["open"] and c["close"] < c["open"] and
                            c["open"] >= prev["close"] and c["close"] <= prev["open"]):
                        found.append("Bearish Engulfing")

                if i >= 2:
                    c1, c2, c3 = candles[i - 2], candles[i - 1], candles[i]
                    if (c1["close"] < c1["open"] and abs(c2["close"] - c2["open"]) / (c2["high"] - c2["low"]) < 0.3
                            and c3["close"] > c3["open"] and c3["close"] > (c1["open"] + c1["close"]) / 2):
                        found.append("Morning Star")

                    if (c1["close"] > c1["open"] and abs(c2["close"] - c2["open"]) / (c2["high"] - c2["low"]) < 0.3
                            and c3["close"] < c3["open"] and c3["close"] < (c1["open"] + c1["close"]) / 2):
                        found.append("Evening Star")

                if found:
                    patterns.append({
                        "index": i,
                        "timestamp": c["timestamp"],
                        "open": c["open"],
                        "high": c["high"],
                        "low": c["low"],
                        "close": c["close"],
                        "patterns": found,
                    })

            return patterns

        detected = _detect_patterns(parsed)

        return {
            "symbol": trading_symbol,
            "candles_analyzed": len(parsed),
            "patterns_detected": detected,
            "latest_patterns": detected[-3:] if detected else [],
        }