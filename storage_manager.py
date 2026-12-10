"""Appends snapshot rows to a CSV file."""

import csv
from pathlib import Path
from typing import Any


class StorageError(Exception):
    """Raised when writing to the CSV file fails."""


class CsvStorage:
    """Append-only CSV writer for market snapshots."""

    def __init__(self, file_path: str = "snapshots.csv") -> None:
        """Point storage at the target CSV path."""
        self._path: Path = Path(file_path)

    @property
    def path(self) -> Path:
        """Path to the CSV file."""
        return self._path

    def save(self, row: dict[str, Any]) -> Path:
        """Append a snapshot row, writing headers first if the file is new or empty."""
        write_header: bool = not self._path.exists() or self._path.stat().st_size == 0
        cols: list[str] = ["time", "symbol", "company", "price", "high_52w", "low_52w", "atm_iv", "expiry"]
        try:
            with self._path.open("a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=cols)
                if write_header:
                    writer.writeheader()
                writer.writerow({c: row.get(c, "") for c in cols})
            return self._path
        except OSError as exc:
            raise StorageError(f"Cannot write {self._path}: {exc}") from exc