"""
What the assistant covers: the NASDAQ technology companies and the fiscal years of the
annual reports (10-K) it can answer about.

The scope gate (`app.rag.refusals.check_scope`) uses it to refuse, before any retrieval,
requests that name a ticker or a year outside the corpus. The company list is the CSV
`scripts/tech_companies.csv`, with columns `folder,ticker,group,company,aliases`.
docs/rag-refusals.md explains the gates.

This module imports only the standard library, so offline evaluation scripts can use it
without the API's dependencies.

Owner: RAG pipeline role.
"""

import csv
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

# Fiscal years of the reports in the corpus: 2016 to 2022, both included.
DEFAULT_COVERED_YEARS = range(2016, 2023)


@dataclass(frozen=True, slots=True)
class Coverage:
    """The tickers and fiscal years the assistant answers about.

    Tickers are stored stripped and upper-case, without blanks, so `covers_ticker` ignores
    case and surrounding whitespace. An empty ticker set or an empty year set raises
    `ValueError`: a gate with nothing covered would refuse every question.

    `reports` holds the fiscal years each company has a report for, by ticker. `years` is
    the range of the whole corpus, and most companies have only part of it. `reports` may
    be empty or miss a ticker: `has_report` then answers True, because nothing is known.
    """

    tickers: frozenset[str]
    years: frozenset[int]
    reports: Mapping[str, frozenset[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        tickers = frozenset(ticker.strip().upper() for ticker in self.tickers if ticker.strip())
        if not tickers:
            raise ValueError("coverage needs at least one ticker")
        if not self.years:
            raise ValueError("coverage needs at least one year")
        # The dataclass is frozen, so the normalised set is stored with `object.__setattr__`.
        object.__setattr__(self, "tickers", tickers)
        reports = {
            ticker.strip().upper(): frozenset(years) for ticker, years in self.reports.items()
        }
        object.__setattr__(self, "reports", reports)

    @classmethod
    def from_csv(
        cls,
        path: Path,
        years: Iterable[int] = DEFAULT_COVERED_YEARS,
        reports: Mapping[str, Iterable[int]] | None = None,
    ) -> Self:
        """Read the `ticker` column of a CSV shaped like `scripts/tech_companies.csv`.

        `reports` gives the fiscal years each ticker has a report for, when they are known.
        """
        with path.open(newline="", encoding="utf-8") as file:
            tickers = frozenset(row["ticker"] for row in csv.DictReader(file))
        by_ticker = {ticker: frozenset(found) for ticker, found in (reports or {}).items()}
        return cls(tickers=tickers, years=frozenset(years), reports=by_ticker)

    def covers_ticker(self, ticker: str) -> bool:
        """Whether `ticker` is covered; ignores case and surrounding whitespace."""
        return ticker.strip().upper() in self.tickers

    def covers_year(self, year: int) -> bool:
        """Whether the annual reports of fiscal year `year` are covered."""
        return year in self.years

    def has_report(self, ticker: str, year: int) -> bool:
        """Whether the company has a report of fiscal year `year`; True when it is not known."""
        years = self.reports.get(ticker.strip().upper())
        return years is None or year in years

    @property
    def min_year(self) -> int:
        """The earliest covered fiscal year."""
        return min(self.years)

    @property
    def max_year(self) -> int:
        """The latest covered fiscal year."""
        return max(self.years)
