"""Analysis tools for Groww MCP server.

Provides greeks loading, open interest analysis, ATM straddle calculations,
and options payoff instructions.
"""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from ..auth import get_groww_client


def register_analysis_tools(mcp: FastMCP) -> None:
    """Register analysis tools with the MCP server."""

    @mcp.tool()
    def get_greeks_for_contract(
        exchange: str,
        underlying: str,
        trading_symbol: str,
        expiry: str,
    ) -> dict:
        """Load Greeks data for a specific F&O option contract.

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying: Underlying symbol (e.g., "NIFTY", "RELIANCE")
            trading_symbol: The option contract's trading symbol
            expiry: Expiry date in YYYY-MM-DD format

        Returns:
            dict with greeks data including delta, gamma, theta, vega, rho
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        return groww.get_greeks(
            exchange=exchange_map.get(exchange.upper(), exchange),
            underlying=underlying.upper(),
            trading_symbol=trading_symbol.upper(),
            expiry=expiry,
        )

    @mcp.tool()
    def aggregate_greeks(
        exchange: str,
        underlying: str,
        expiry_date: str,
    ) -> dict:
        """Aggregate Greeks data for a symbol across all option strikes.

        Fetches the full option chain for a symbol and aggregates the Greeks
        (delta, gamma, theta, vega, rho) across all call and put strikes.

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying: Underlying symbol (e.g., "NIFTY", "BANKNIFTY")
            expiry_date: Expiry date in YYYY-MM-DD format

        Returns:
            dict with aggregated greeks by option type (CE/PE) and
            summary statistics across all strikes
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        chain = groww.get_option_chain(
            exchange=exchange_map.get(exchange.upper(), exchange),
            underlying=underlying.upper(),
            expiry_date=expiry_date,
        )

        result = {
            "exchange": exchange.upper(),
            "underlying": underlying.upper(),
            "expiry": expiry_date,
            "calls": {},
            "puts": {},
            "summary": {},
        }

        # Option chain structure: {"underlying_ltp": float, "strikes": {strike: {"CE": {...}, "PE": {...}}}}
        strikes = chain.get("strikes", {})

        def _aggregate(contracts: list, label: str) -> None:
            totals = {"delta": 0.0, "gamma": 0.0, "theta": 0.0,
                      "vega": 0.0, "rho": 0.0}
            count = 0
            strike_list = []
            for c in contracts:
                g = c.get("greeks", c)
                for key in totals:
                    totals[key] += float(g.get(key, 0) or 0)
                if c.get("strike_price"):
                    strike_list.append(c["strike_price"])
                count += 1
            if count:
                result[label] = {
                    "count": count,
                    "total_delta": totals["delta"],
                    "total_gamma": totals["gamma"],
                    "total_theta": totals["theta"],
                    "total_vega": totals["vega"],
                    "total_rho": totals["rho"],
                    "avg_delta": totals["delta"] / count,
                    "avg_gamma": totals["gamma"] / count,
                    "avg_theta": totals["theta"] / count,
                    "avg_vega": totals["vega"] / count,
                    "avg_rho": totals["rho"] / count,
                    "strikes": strike_list,
                }

        calls = []
        puts = []
        for strike_str, strike_data in strikes.items():
            strike = float(strike_str)
            ce = strike_data.get("CE")
            pe = strike_data.get("PE")
            if ce:
                ce = dict(ce)
                ce["strike_price"] = strike
                calls.append(ce)
            if pe:
                pe = dict(pe)
                pe["strike_price"] = strike
                puts.append(pe)

        _aggregate(calls, "calls")
        _aggregate(puts, "puts")

        total_calls = result["calls"].get("count", 0)
        total_puts = result["puts"].get("count", 0)
        result["summary"] = {
            "total_contracts": total_calls + total_puts,
            "total_calls": total_calls,
            "total_puts": total_puts,
        }

        return result

    @mcp.tool()
    def get_oi_analysis(
        exchange: str,
        underlying: str,
        expiry_date: str,
    ) -> dict:
        """Get Open Interest (OI) analysis for a symbol.

        Fetches the option chain and analyzes open interest distribution
        across strikes, identifying the maximum OI strikes (often regarded
        as support/resistance levels) and the put-call ratio.

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying: Underlying symbol (e.g., "NIFTY", "BANKNIFTY")
            expiry_date: Expiry date in YYYY-MM-DD format

        Returns:
            dict with OI analysis including:
            - Max OI call and put strikes
            - Put-call ratio (PCR)
            - OI distribution across strikes
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        chain = groww.get_option_chain(
            exchange=exchange_map.get(exchange.upper(), exchange),
            underlying=underlying.upper(),
            expiry_date=expiry_date,
        )

        # Option chain structure: {"underlying_ltp": float, "strikes": {strike: {"CE": {...}, "PE": {...}}}}
        strikes = chain.get("strikes", {})

        call_oi = []
        put_oi = []
        for strike_str, strike_data in strikes.items():
            strike = float(strike_str)
            ce = strike_data.get("CE")
            pe = strike_data.get("PE")
            if ce:
                call_oi.append({"strike": strike, "oi": float(ce.get("open_interest", 0) or 0)})
            if pe:
                put_oi.append({"strike": strike, "oi": float(pe.get("open_interest", 0) or 0)})

        max_call = max(call_oi, key=lambda x: x["oi"]) if call_oi else None
        max_put = max(put_oi, key=lambda x: x["oi"]) if put_oi else None

        total_call_oi = sum(x["oi"] for x in call_oi)
        total_put_oi = sum(x["oi"] for x in put_oi)
        pcr = total_put_oi / total_call_oi if total_call_oi else 0

        return {
            "exchange": exchange.upper(),
            "underlying": underlying.upper(),
            "expiry": expiry_date,
            "max_call_oi_strike": max_call["strike"] if max_call else None,
            "max_call_oi": max_call["oi"] if max_call else 0,
            "max_put_oi_strike": max_put["strike"] if max_put else None,
            "max_put_oi": max_put["oi"] if max_put else 0,
            "put_call_ratio": round(pcr, 4),
            "total_call_oi": total_call_oi,
            "total_put_oi": total_put_oi,
            "call_oi_distribution": call_oi,
            "put_oi_distribution": put_oi,
        }

    @mcp.tool()
    def get_atm_straddle(
        exchange: str,
        underlying: str,
        expiry_date: str,
        spot_price: Optional[float] = None,
    ) -> dict:
        """Get the ATM (At-The-Money) Straddle details for a symbol.

        Identifies the ATM strike from the option chain and computes the
        combined cost of buying both the ATM Call and ATM Put (a straddle).

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying: Underlying symbol (e.g., "NIFTY", "BANKNIFTY")
            expiry_date: Expiry date in YYYY-MM-DD format
            spot_price: Optional current spot price. If not provided, uses the
                       ATM strike from the option chain.

        Returns:
            dict with ATM straddle details:
            - ATM strike price
            - Call premium and Put premium
            - Total straddle cost
            - Break-even points (upper and lower)
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }
        chain = groww.get_option_chain(
            exchange=exchange_map.get(exchange.upper(), exchange),
            underlying=underlying.upper(),
            expiry_date=expiry_date,
        )

        # Option chain structure: {"underlying_ltp": float, "strikes": {strike: {"CE": {...}, "PE": {...}}}}
        strikes = chain.get("strikes", {})
        underlying_ltp = chain.get("underlying_ltp")

        if spot_price is None and underlying_ltp:
            spot_price = float(underlying_ltp)

        call_map = {}
        put_map = {}
        for strike_str, strike_data in strikes.items():
            strike = float(strike_str)
            ce = strike_data.get("CE")
            pe = strike_data.get("PE")
            if ce:
                call_map[strike] = float(ce.get("ltp", 0) or 0)
            if pe:
                put_map[strike] = float(pe.get("ltp", 0) or 0)

        all_strikes = sorted(set(call_map.keys()) | set(put_map.keys()))
        if not all_strikes:
            return {"error": "No option data found for the given parameters"}

        if spot_price:
            atm_strike = min(all_strikes, key=lambda s: abs(s - spot_price))
        else:
            atm_strike = all_strikes[len(all_strikes) // 2]

        call_premium = call_map.get(atm_strike, 0)
        put_premium = put_map.get(atm_strike, 0)
        total_cost = call_premium + put_premium

        return {
            "exchange": exchange.upper(),
            "underlying": underlying.upper(),
            "expiry": expiry_date,
            "spot_price": spot_price,
            "atm_strike": atm_strike,
            "atm_call_premium": call_premium,
            "atm_put_premium": put_premium,
            "straddle_cost": total_cost,
            "upper_breakeven": atm_strike + total_cost,
            "lower_breakeven": atm_strike - total_cost,
            "max_profit": "Unlimited",
            "max_loss": total_cost,
        }

    @mcp.tool()
    def get_options_payoff(
        exchange: str,
        underlying: str,
        expiry_date: str,
        strike_price: float,
        option_type: str,
        transaction_type: str,
        quantity: int = 1,
        lot_size: int = 1,
        spot_price_low: Optional[float] = None,
        spot_price_high: Optional[float] = None,
        steps: int = 20,
    ) -> dict:
        """Get Options Payoff instructions for a given option contract.

        Computes the payoff diagram for a single option leg (Call or Put)
        across a range of underlying spot prices at expiry.

        Args:
            exchange: Stock exchange - NSE or BSE
            underlying: Underlying symbol (e.g., "NIFTY", "RELIANCE")
            expiry_date: Expiry date in YYYY-MM-DD format
            strike_price: The option's strike price
            option_type: "CE" for Call, "PE" for Put
            transaction_type: "BUY" (long) or "SELL" (short)
            quantity: Number of lots (default: 1)
            lot_size: Contract lot size (default: 1)
            spot_price_low: Lower bound for spot price range (default: strike * 0.9)
            spot_price_high: Upper bound for spot price range (default: strike * 1.1)
            steps: Number of points in the payoff curve (default: 20)

        Returns:
            dict with payoff instructions:
            - Premium paid/received
            - Break-even price
            - Max profit and max loss
            - Payoff table across spot price range
        """
        groww = get_groww_client()
        exchange_map = {
            "NSE": groww.EXCHANGE_NSE,
            "BSE": groww.EXCHANGE_BSE,
            "MCX": groww.EXCHANGE_MCX,
        }

        option_type_upper = option_type.upper()
        transaction_upper = transaction_type.upper()

        trading_symbol = f"{underlying.upper()}{expiry_date.replace('-', '')[:6]}{int(strike_price):05d}{option_type_upper}"

        try:
            quote = groww.get_quote(
                trading_symbol=trading_symbol,
                exchange=exchange_map.get(exchange.upper(), exchange),
                segment=groww.SEGMENT_FNO,
            )
            premium = float(quote.get("ltp", quote.get("last_price", 0)) or 0)
        except Exception:
            try:
                chain = groww.get_option_chain(
                    exchange=exchange_map.get(exchange.upper(), exchange),
                    underlying=underlying.upper(),
                    expiry_date=expiry_date,
                )
                strikes = chain.get("strikes", {})
                premium = 0
                for strike_str, strike_data in strikes.items():
                    if float(strike_str) == strike_price:
                        contract = strike_data.get(option_type_upper)
                        if contract:
                            premium = float(contract.get("ltp", 0) or 0)
                        break
            except Exception:
                premium = 0

        if spot_price_low is None:
            spot_price_low = strike_price * 0.9
        if spot_price_high is None:
            spot_price_high = strike_price * 1.1

        step_size = (spot_price_high - spot_price_low) / steps
        payoff_table = []

        for i in range(steps + 1):
            spot = spot_price_low + i * step_size
            if option_type_upper == "CE":
                intrinsic = max(0, spot - strike_price)
            else:
                intrinsic = max(0, strike_price - spot)

            if transaction_upper == "BUY":
                per_unit = intrinsic - premium
            else:
                per_unit = premium - intrinsic

            total = per_unit * quantity * lot_size
            payoff_table.append({
                "spot_price": round(spot, 2),
                "intrinsic_value": round(intrinsic, 2),
                "per_unit_pnl": round(per_unit, 2),
                "total_pnl": round(total, 2),
            })

        if option_type_upper == "CE":
            breakeven = strike_price + premium if transaction_upper == "BUY" else strike_price - premium
        else:
            breakeven = strike_price - premium if transaction_upper == "BUY" else strike_price + premium

        if transaction_upper == "BUY":
            if option_type_upper == "CE":
                max_profit = "Unlimited"
                max_loss = premium * quantity * lot_size
            else:
                max_profit = strike_price * quantity * lot_size
                max_loss = premium * quantity * lot_size
        else:
            if option_type_upper == "CE":
                max_profit = premium * quantity * lot_size
                max_loss = "Unlimited"
            else:
                max_profit = premium * quantity * lot_size
                max_loss = strike_price * quantity * lot_size

        return {
            "exchange": exchange.upper(),
            "underlying": underlying.upper(),
            "expiry": expiry_date,
            "strike_price": strike_price,
            "option_type": option_type_upper,
            "transaction_type": transaction_upper,
            "quantity": quantity,
            "lot_size": lot_size,
            "premium": premium,
            "breakeven_price": round(breakeven, 2),
            "max_profit": max_profit,
            "max_loss": max_loss,
            "payoff_table": payoff_table,
        }