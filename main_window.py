from pathlib import Path
from typing import Any
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
import pyqtgraph as pg

from market_client import MarketClient, MarketError
from market_models import BaseTracker, OptionRow, StockTracker, TIMEFRAMES
from storage_manager import CsvStorage, StorageError


class MainWindow(QMainWindow):
    """Main window for viewing live quotes, charts, options, and order book depth."""

    def __init__(self) -> None:
        """Set up state, build the UI, wire signals, and kick off initial load."""
        super().__init__()
        self._client = MarketClient()
        self._storage = CsvStorage("snapshots.csv")
        self._tracker: StockTracker | None = None
        self._tf: str = "1D"
        self._xs: list[float] = []
        self._ys: list[float] = []
        self._tf_btns: dict[str, QPushButton] = {}

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)

        self.setWindowTitle("Stock & Options Tracker")
        self.resize(1280, 860)
        self._build_ui()
        self._connect_signals()
        # Run _start after the event loop starts so the window appears right away.
        QTimer.singleShot(0, self._start)

    def _build_ui(self) -> None:
        """Lay out the controls, summary cards, chart, tables, and status bar."""
        root = QWidget(self)
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)

        top = QHBoxLayout()
        self._sym_edit = QLineEdit("AAPL")
        self._sym_edit.setMaximumWidth(130)
        self._clear_sym_btn = QPushButton("Clear")
        self._sec_edit = QLineEdit("15")
        self._sec_edit.setMaximumWidth(80)
        self._start_btn = QPushButton("Start / Update")
        self._pause_btn = QPushButton("Pause")
        self._pause_btn.setEnabled(False)
        self._reset_btn = QPushButton("Reset / Clear")

        for w in (
            QLabel("Ticker:"),
            self._sym_edit,
            self._clear_sym_btn,
            QLabel("Sec:"),
            self._sec_edit,
            self._start_btn,
            self._pause_btn,
            self._reset_btn,
        ):
            top.addWidget(w)
        top.addStretch()
        layout.addLayout(top)

        box_info = QGroupBox("Company & Market Info")
        grid = QGridLayout(box_info)
        self._company_lbl = QLabel("Company: --")
        self._price_lbl = QLabel("Price: --")
        self._high_lbl = QLabel("52W High: --")
        self._low_lbl = QLabel("52W Low: --")
        self._iv_lbl = QLabel("ATM IV: --")
        self._exp_lbl = QLabel("Expiry: --")
        grid.addWidget(self._company_lbl, 0, 0, 1, 2)
        grid.addWidget(self._price_lbl, 0, 2)
        grid.addWidget(self._high_lbl, 1, 0)
        grid.addWidget(self._low_lbl, 1, 1)
        grid.addWidget(self._iv_lbl, 1, 2)
        grid.addWidget(self._exp_lbl, 2, 0, 1, 3)
        layout.addWidget(box_info)

        box_chart = QGroupBox("Price Chart")
        chart_layout = QVBoxLayout(box_chart)
        tf_bar = QHBoxLayout()
        tf_bar.addWidget(QLabel("Range:"))
        for tf in TIMEFRAMES:
            btn = QPushButton(tf)
            btn.setCheckable(True)
            btn.setChecked(tf == self._tf)
            self._tf_btns[tf] = btn
            tf_bar.addWidget(btn)
        tf_bar.addStretch()
        chart_layout.addLayout(tf_bar)

        pg.setConfigOptions(antialias=True)
        self._plot = pg.PlotWidget()
        self._plot.setMinimumHeight(290)
        self._plot.setBackground("w")
        self._plot.showGrid(x=True, y=True, alpha=0.3)
        self._curve = self._plot.plot([], [], pen=pg.mkPen("#1f77b4", width=2), symbol="o", symbolSize=5)
        chart_layout.addWidget(self._plot)
        layout.addWidget(box_chart, stretch=3)

        tables = QHBoxLayout()
        self._opt_table = QTableWidget(0, 7)
        self._opt_table.setHorizontalHeaderLabels(["Side", "State", "Strike", "Last", "Bid/Ask", "IV %", "OI"])
        self._opt_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        self._depth_table = QTableWidget(0, 5)
        self._depth_table.setHorizontalHeaderLabels(["Lvl", "Bid Sz", "Bid", "Ask", "Ask Sz"])
        self._depth_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        tables.addWidget(self._opt_table, stretch=3)
        tables.addWidget(self._depth_table, stretch=2)
        layout.addLayout(tables, stretch=2)

        self._status = QLabel("Ready. (Depth is estimated around bid/ask when true L2 is unavailable.)")
        layout.addWidget(self._status)

    def _connect_signals(self) -> None:
        """Hook up buttons, inputs, and timeframe toggles."""
        self._clear_sym_btn.clicked.connect(self._clear_symbol)
        self._start_btn.clicked.connect(self._start)
        self._pause_btn.clicked.connect(self._pause)
        self._reset_btn.clicked.connect(self._reset)
        self._sym_edit.returnPressed.connect(self._start)
        for tf, btn in self._tf_btns.items():
            # Pass tf by default arg so all buttons don't capture the last loop value.
            btn.clicked.connect(lambda _c=False, t=tf: self._change_tf(t))

    def _clear_symbol(self) -> None:
        """Wipe the ticker box and focus it so typing a new symbol is quick."""
        self._sym_edit.clear()
        self._sym_edit.setFocus()

    def _change_tf(self, tf: str) -> None:
        """Switch timeframe and pull fresh history for the active ticker."""
        self._tf = BaseTracker.check_timeframe(tf)
        for name, btn in self._tf_btns.items():
            btn.setChecked(name == self._tf)
        if self._tracker:
            self._load_history(self._tracker.symbol, self._tf)

    def _load_history(self, symbol: str, tf: str) -> None:
        """Fetch historical prices and update the chart and x-axis labels."""
        try:
            prices, labels = self._client.get_history(symbol, tf)
            self._ys = prices
            self._xs = [float(i + 1) for i in range(len(prices))]
            # Keep around 8 axis labels so timestamps don't overlap.
            step: int = max(1, len(labels) // 8)
            ticks = [(self._xs[i], labels[i]) for i in range(0, len(labels), step)]
            if labels and (not ticks or ticks[-1][0] != self._xs[-1]):
                ticks.append((self._xs[-1], labels[-1]))
            self._plot.getAxis("bottom").setTicks([ticks])
            self._plot.setTitle(f"{symbol} ({tf})")
            self._curve.setData(self._xs, self._ys)
        except MarketError as exc:
            self._status.setText(str(exc))

    def _start(self) -> None:
        """Check inputs, load history, do a first poll, and start the timer."""
        try:
            symbol: str = BaseTracker.check_symbol(self._sym_edit.text())
            sec: int = BaseTracker.check_interval(self._sec_edit.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Input Error", str(exc))
            return

        self._sym_edit.setText(symbol)
        self._tracker = StockTracker(symbol)
        self._load_history(symbol, self._tf)
        self._refresh()
        self._timer.start(sec * 1000)
        self._start_btn.setEnabled(False)
        self._pause_btn.setEnabled(True)

    def _pause(self) -> None:
        """Pause automatic polling."""
        self._timer.stop()
        self._start_btn.setEnabled(True)
        self._pause_btn.setEnabled(False)
        self._status.setText("Paused.")

    def _refresh(self) -> None:
        """Pull the latest snapshot, refresh the UI and chart, and log to CSV."""
        if not self._tracker:
            return
        try:
            snap: dict[str, Any] = self._client.get_snapshot(self._tracker.symbol)
            opts: list[OptionRow] = snap["options"]
            self._tracker.update(
                company=snap["company"],
                price=snap["price"],
                high_52w=snap["high_52w"],
                low_52w=snap["low_52w"],
                atm_iv=snap["atm_iv"],
                options=opts,
            )

            self._company_lbl.setText(f"Company: {self._tracker.company} ({self._tracker.symbol})")
            self._price_lbl.setText(f"Price: ${self._tracker.price:.2f}")
            self._high_lbl.setText(f"52W High: ${self._tracker.high_52w:.2f}")
            self._low_lbl.setText(f"52W Low: ${self._tracker.low_52w:.2f}")
            self._iv_lbl.setText(f"ATM IV: {self._tracker.atm_iv:.1f}%" if self._tracker.atm_iv > 0 else "ATM IV: N/A")
            self._exp_lbl.setText(f"Expiry: {snap['expiry']}")
            self._plot.setTitle(f"{self._tracker.company} ({self._tracker.symbol}) - {self._tf}")

            self._xs.append((self._xs[-1] + 1.0) if self._xs else 1.0)
            self._ys.append(self._tracker.price)
            self._curve.setData(self._xs, self._ys)

            self._fill_table(
                self._opt_table,
                [
                    [o.side, o.state, f"${o.strike:.2f}", f"${o.last:.2f}", f"${o.bid:.2f}/${o.ask:.2f}", f"{o.iv_pct:.1f}%" if o.iv_pct > 0 else "N/A", f"{o.oi:,}"]
                    for o in opts
                ],
            )
            self._fill_table(
                self._depth_table,
                [
                    [str(d["lvl"]), f"{int(d['bid_sz']):,}", f"${float(d['bid']):.2f}", f"${float(d['ask']):.2f}", f"{int(d['ask_sz']):,}"]
                    for d in snap["depth"]
                ],
            )

            saved: Path = self._storage.save(snap)
            self._status.setText(f"{self._tracker.symbol} @ {snap['time']} -> {saved.name}")
        except (MarketError, StorageError, ValueError) as exc:
            self._pause()
            QMessageBox.warning(self, "Error", str(exc))

    @staticmethod
    def _fill_table(table: QTableWidget, rows: list[list[str]]) -> None:
        """Replace table rows with formatted string values."""
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                table.setItem(r, c, QTableWidgetItem(val))

    def _reset(self) -> None:
        """Stop polling and clear all fields, chart data, and tables."""
        self._pause()
        self._tracker = None
        self._xs.clear()
        self._ys.clear()
        self._curve.setData([], [])
        self._plot.setTitle("")
        self._plot.getAxis("bottom").setTicks([])
        self._sym_edit.clear()
        self._sec_edit.setText("15")
        self._company_lbl.setText("Company: --")
        self._price_lbl.setText("Price: --")
        self._high_lbl.setText("52W High: --")
        self._low_lbl.setText("52W Low: --")
        self._iv_lbl.setText("ATM IV: --")
        self._exp_lbl.setText("Expiry: --")
        self._opt_table.setRowCount(0)
        self._depth_table.setRowCount(0)
        self._status.setText("Reset.")