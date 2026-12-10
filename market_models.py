"""Data models, input checks, and option moneyness helpers."""

from dataclasses import dataclass
import re

TIMEFRAMES: tuple[str, ...] = ("1D", "1W", "1M", "1Y")
TICKER_RE: re.Pattern[str] = re.compile(r"^[A-Z]{1,5}([.-][A-Z]{1,2})?$")


@dataclass
class OptionRow:
    """Single option row displayed in the options table."""

    side: str
    state: str
    strike: float
    last: float
    bid: float
    ask: float
    iv_pct: float
    oi: int


class BaseTracker:
    """Base tracker holding a validated symbol and spot price."""

    def __init__(self, symbol: str, price: float = 0.0) -> None:
        """Set up symbol and starting price."""
        self._symbol: str = self.check_symbol(symbol)
        self._price: float = 0.0
        self.set_price(price)

    @property
    def symbol(self) -> str:
        """Uppercase ticker symbol."""
        return self._symbol

    @property
    def price(self) -> float:
        """Current spot price."""
        return self._price

    def set_price(self, price: float) -> None:
        """Validate and store a non-negative price."""
        # Reject booleans explicitly since bool is a subclass of int in Python.
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price < 0:
            raise ValueError("Price must be a non-negative number.")
        self._price = float(price)

    @staticmethod
    def check_symbol(raw: str) -> str:
        """Clean up and validate a ticker symbol."""
        sym: str = raw.strip().upper()
        if not TICKER_RE.match(sym):
            raise ValueError("Enter a valid ticker symbol (e.g., AAPL).")
        return sym

    @staticmethod
    def check_interval(raw: str) -> int:
        """Check that the refresh interval is an integer between 5 and 3600 seconds."""
        try:
            sec: int = int(raw.strip())
        except ValueError as exc:
            raise ValueError("Interval must be a whole number.") from exc
        if not 5 <= sec <= 3600:
            raise ValueError("Interval must be between 5 and 3600 seconds.")
        return sec

    @staticmethod
    def check_timeframe(tf: str) -> str:
        """Check that timeframe is one of 1D, 1W, 1M, or 1Y."""
        cleaned: str = tf.strip().upper()
        if cleaned not in TIMEFRAMES:
            raise ValueError("Timeframe must be 1D, 1W, 1M, or 1Y.")
        return cleaned


class StockTracker(BaseTracker):
    """Tracks company details, 52-week bounds, ATM IV, and option rows."""

    def __init__(self, symbol: str) -> None:
        """Initialize stock metadata and options list."""
        super().__init__(symbol=symbol)
        self._company: str = symbol
        self._high_52w: float = 0.0
        self._low_52w: float = 0.0
        self._atm_iv: float = 0.0
        self._options: list[OptionRow] = []

    @property
    def company(self) -> str:
        """Company name."""
        return self._company

    @property
    def high_52w(self) -> float:
        """52-week high price."""
        return self._high_52w

    @property
    def low_52w(self) -> float:
        """52-week low price."""
        return self._low_52w

    @property
    def atm_iv(self) -> float:
        """Average ATM implied volatility in percent."""
        return self._atm_iv

    @property
    def options(self) -> list[OptionRow]:
        """Copy of tracked option rows."""
        return list(self._options)

    def update(
        self,
        company: str,
        price: float,
        high_52w: float,
        low_52w: float,
        atm_iv: float,
        options: list[OptionRow],
    ) -> None:
        """Update all tracked stock and option fields at once."""
        self._company = company.strip() or self._symbol
        self.set_price(price)
        self._high_52w = float(high_52w)
        self._low_52w = float(low_52w)
        self._atm_iv = float(atm_iv)
        self._options = list(options)

    @staticmethod
    def moneyness(side: str, strike: float, spot: float) -> str:
        """Label a strike as ATM, ITM, or OTM relative to spot."""
        if spot <= 0:
            return "N/A"
        # Treat strikes within 1.5% of spot as at-the-money.
        if abs(strike - spot) / spot <= 0.015:
            return "ATM"
        if side == "CALL":
            return "ITM" if strike < spot else "OTM"
        return "ITM" if strike > spot else "OTM"