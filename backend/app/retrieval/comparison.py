"""Plan bounded filing coverage independently of the model's follow-up searches."""

import re
from dataclasses import dataclass

from app.issuers import COVERED_TICKERS, asks_for_full_group, covered_tickers
from app.periods import explicit_years
from app.retrieval.models import FusedChunk


@dataclass(frozen=True)
class Comparison:
    tickers: frozenset[str]
    years: tuple[int, ...]
    over_time: bool

    @property
    def balance_candidates(self) -> bool:
        # Adjacent years often share one comparative table. Keep its supporting
        # rows together, and preserve global scores for small issuer-only lists.
        if len(self.tickers) == 1 and len(self.years) == 2:
            return self.years[1] - self.years[0] > 1
        return self.over_time or self.tickers == COVERED_TICKERS

    @property
    def passage_limit(self) -> int:
        # Cover both endpoints before spending context on intermediate years.
        return min(
            10,
            max(
                5, len(self.tickers) * (len(self.years) or (2 if self.over_time else 1))
            ),
        )

    def select(self, ranked: list[FusedChunk], limit: int) -> list[FusedChunk]:
        """Take one hit per issuer per round, retaining rank order in the result."""
        groups: dict[str, dict[int, int]] = {}
        for index, hit in enumerate(ranked):
            chunk = hit.chunk
            if chunk.ticker in self.tickers:
                groups.setdefault(chunk.ticker, {}).setdefault(chunk.fiscal_year, index)

        rounds: list[list[int]] = []
        for by_year in groups.values():
            if self.years:
                picks = [by_year[y] for y in self.years if y in by_year]
            else:
                picks = list(by_year.values())
                if len(self.tickers) > 1:
                    picks = picks[: 2 if self.over_time else 1]
            for turn, index in enumerate(picks):
                if turn == len(rounds):
                    rounds.append([])
                rounds[turn].append(index)

        reserved = [i for turn in rounds for i in sorted(turn)]
        selected = set(reserved[:limit])
        for i in range(len(ranked)):
            if len(selected) >= limit:
                break
            selected.add(i)
        return [ranked[i] for i in sorted(selected)]


def comparison_scope(
    query: str, ticker: str | None, fiscal_year: int | None
) -> Comparison | None:
    tickers = (
        frozenset([ticker.upper()])
        if ticker
        else (
            COVERED_TICKERS
            if asks_for_full_group(query)
            else frozenset(covered_tickers(query))
        )
    )
    if not tickers:
        return None
    years = sorted(explicit_years(query)) if fiscal_year is None else []
    over_time = fiscal_year is None and bool(
        re.search(
            r"\b(?:over time|across (?:the )?available (?:10-ks|filings))\b",
            query,
            re.IGNORECASE,
        )
    )
    if len(years) >= 2:
        first, last = years[0], years[-1]
        if re.search(
            r"\d\s*(?:[-–—]|through|to)\s*(?:FY\s*|fiscal\s+)?\d", query, re.IGNORECASE
        ):
            years = list(range(first + 1, last))
        else:
            years = years[1:-1]
        if (len(years) + 2) * len(tickers) > 10:
            years = []
        return Comparison(tickers, (first, last, *years), True)
    if len(tickers) > 1 or over_time:
        return Comparison(tickers, (), over_time)
    return None
