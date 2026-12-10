"""Client for pulling stock quotes, price history, options, and depth via yfinance."""

from datetime import datetime
import math
from typing import Any
import yfinance as yf

from market_models import OptionRow, StockTracker


class MarketError(Exception):
    """Something went wrong while fetching market data."""


class MarketClient:
    """Thin wrapper around yfinance for quotes, history, options, and depth."""

    # Map UI timeframe labels to (period, interval) pairs yfinance expects.
    _TF: dict[str, tuple[str, str]] = {
        "1D": ("1d", "5m"),
        "1W": ("5d", "30m"),
        "1M": ("1mo", "1d"),
        "1Y": ("1y", "1d"),
    }

    @staticmethod
    def _float(val: Any, default: float = 0.0) -> float:
        """Parse a finite float, falling back to default on bad or NaN/inf values."""
        try:
            num: float = float(val)
            return default if math.isnan(num) or math.isinf(num) else num
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _int(val: Any, default: int = 0) -> int:
        """Parse an int safely, falling back to default on bad or non-finite values."""
        try:
            num: float = float(val)
            return default if math.isnan(num) or math.isinf(num) else int(num)
        except (TypeError, ValueError):
            return default

    def get_history(self, symbol: str, tf: str) -> tuple[list[float], list[str]]:
        """Get closing prices and formatted time labels for the chosen timeframe."""
        period, interval = self._TF.get(tf, ("1d", "5m"))
        try:
            hist = yf.Ticker(symbol).history(period=period, interval=interval)
            closes = hist["Close"].dropna() if hist is not None and "Close" in hist else None
            if closes is None or closes.empty:
                raise MarketError(f"No {tf} chart data for {symbol}.")
            prices: list[float] = [float(x) for x in closes.tolist()]
            fmt: str = "%H:%M" if tf == "1D" else "%m/%d %H:%M" if tf == "1W" else "%Y-%m-%d"
            labels: list[str] = [
                idx.strftime(fmt) if hasattr(idx, "strftime") else str(idx)
                for idx in closes.index
            ]
            return prices, labels
        except MarketError:
            raise
        except Exception as exc:
            raise MarketError(f"History error for {symbol}: {exc}") from exc

    def get_snapshot(self, symbol: str) -> dict[str, Any]:
        """Pull a snapshot with company info, price, 52-week range, options, and depth."""
        try:
            ticker = yf.Ticker(symbol)
            hist_1y = ticker.history(period="1y", interval="1d")
            closes = hist_1y["Close"].dropna() if hist_1y is not None and "Close" in hist_1y else None
            if closes is None or closes.empty:
                raise MarketError(f"No market data found for {symbol}.")

            low_52w: float = float(closes.min())
            high_52w: float = float(closes.max())
            price: float = float(closes.iloc[-1])

            company: str = symbol
            try:
                info = dict(ticker.info or {})
                company = str(info.get("longName") or info.get("shortName") or symbol).strip() or symbol
            except Exception:
                # ticker.info can occasionally fail or rate-limit; keep symbol as fallback.
                pass

            fast: dict[str, Any] = {}
            try:
                fast = dict(ticker.fast_info)
            except Exception:
                pass

            price = self._float(fast.get("lastPrice"), price) or price
            high_52w = max(high_52w, self._float(fast.get("yearHigh"), high_52w))
            low_52w = min(low_52w, self._float(fast.get("yearLow"), low_52w) or low_52w)

            # Synthesize a tight spread if bid/ask aren't reported or look crossed/empty.
            bid: float = max(0.01, self._float(fast.get("bid"), price - 0.01))
            ask: float = self._float(fast.get("ask"), price + 0.01)
            if ask <= bid:
                ask = round(bid + 0.02, 2)

            expiry, options, atm_iv = self._get_options(ticker, price)
            depth: list[dict[str, Any]] = self._get_depth(price, bid, ask)

            return {
                "time": datetime.now().strftime("%H:%M:%S"),
                "symbol": symbol,
                "company": company,
                "price": price,
                "high_52w": high_52w,
                "low_52w": low_52w,
                "atm_iv": atm_iv,
                "expiry": expiry,
                "options": options,
                "depth": depth,
            }
        except MarketError:
            raise
        except Exception as exc:
            raise MarketError(f"Fetch failed for {symbol}: {exc}") from exc

    def _get_options(self, ticker: yf.Ticker, spot: float) -> tuple[str, list[OptionRow], float]:
        """Grab nearest expiry, closest ITM/ATM/OTM calls and puts, and average ATM IV."""
        try:
            expiries = getattr(ticker, "options", None) or ()
            if not expiries:
                return "N/A", [], 0.0
            expiry: str = str(expiries[0])
            chain = ticker.option_chain(expiry)
            picked: list[OptionRow] = []
            ivs: list[float] = []

            for side, df in (("CALL", chain.calls), ("PUT", chain.puts)):
                if df is None or df.empty:
                    continue
                rows: list[OptionRow] = []
                for _, r in df.iterrows():
                    strike: float = self._float(r.get("strike"))
                    if strike <= 0:
                        continue
                    iv_raw: float = self._float(r.get("impliedVolatility"))
                    # yfinance usually returns IV as a decimal (e.g., 0.25 for 25%).
                    iv_pct: float = iv_raw * 100.0 if 0 < iv_raw <= 5.0 else iv_raw
                    state: str = StockTracker.moneyness(side, strike, spot)
                    rows.append(
                        OptionRow(
                            side=side,
                            state=state,
                            strike=strike,
                            last=self._float(r.get("lastPrice")),
                            bid=self._float(r.get("bid")),
                            ask=self._float(r.get("ask")),
                            iv_pct=iv_pct,
                            oi=self._int(r.get("openInterest")),
                        )
                    )
                    if state == "ATM" and iv_pct > 0:
                        ivs.append(iv_pct)

                # Pick one representative contract per moneyness bucket closest to spot.
                for target in ("ITM", "ATM", "OTM"):
                    matches = [item for item in rows if item.state == target]
                    if matches:
                        picked.append(min(matches, key=lambda item: abs(item.strike - spot)))

            return expiry, picked, (sum(ivs) / len(ivs) if ivs else 0.0)
        except Exception:
            return "N/A", [], 0.0

    @staticmethod
    def _get_depth(spot: float, bid: float, ask: float) -> list[dict[str, Any]]:
        """Generate 5 estimated book levels around bid/ask (not real Level 2 data)."""
        step: float = max(0.01, round(spot * 0.0005, 2))
        return [
            {
                "lvl": i + 1,
                "bid_sz": (5 - i) * 150,
                "bid": max(0.01, round(bid - i * step, 2)),
                "ask": round(ask + i * step, 2),
                "ask_sz": (5 - i) * 140,
            }
            for i in range(5)
        ]