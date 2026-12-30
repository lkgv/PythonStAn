"""Score independently labeled call-edge or type-prediction review CSVs."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path


class ReviewLabel(StrEnum):
    """Supported reviewer judgments for an individual sampled prediction."""

    FEASIBLE = "feasible"
    FALSE_POSITIVE = "false positive"
    UNCLEAR = "unclear"


@dataclass(frozen=True, slots=True)
class ReviewPrecision:
    """Feasible fraction among decisive judgments, with counts for audit."""

    feasible: int
    false_positive: int
    unclear: int
    observed_precision: float | None


@dataclass(frozen=True, slots=True)
class ReviewSummary:
    """Precision, agreement, and denominators for a set of reviewed candidates."""

    cards: int
    reviewer_a: ReviewPrecision
    reviewer_b: ReviewPrecision
    jointly_labeled: int
    jointly_decisive: int
    agreed_decisive: ReviewPrecision
    observed_agreement: float | None
    cohen_kappa: float | None


def _label(raw: str | None) -> ReviewLabel | None:
    text = " ".join((raw or "").casefold().split())
    if text in ("", "unreviewed"):
        return None
    return ReviewLabel(text)


def _precision(labels: Counter[ReviewLabel]) -> ReviewPrecision:
    feasible = labels[ReviewLabel.FEASIBLE]
    false_positive = labels[ReviewLabel.FALSE_POSITIVE]
    decisive = feasible + false_positive
    return ReviewPrecision(
        feasible,
        false_positive,
        labels[ReviewLabel.UNCLEAR],
        feasible / decisive if decisive else None,
    )


def score_reviews(rows: Iterable[tuple[str | None, str | None]]) -> ReviewSummary:
    """Score independent labels, using Unclear for agreement and excluding it from precision.

    Precision uses each reviewer's decisive labels or the jointly agreed decisive labels.
    Agreement and kappa use all cards with two supplied labels. Null values describe
    empty denominators or kappa with no variation in the paired judgments.
    """
    all_a: Counter[ReviewLabel] = Counter()
    all_b: Counter[ReviewLabel] = Counter()
    paired_a: Counter[ReviewLabel] = Counter()
    paired_b: Counter[ReviewLabel] = Counter()
    agreed: Counter[ReviewLabel] = Counter()
    cards = pairs = decisive_pairs = agreements = 0
    for raw_a, raw_b in rows:
        a, b = _label(raw_a), _label(raw_b)
        cards += 1
        if a is not None:
            all_a[a] += 1
        if b is not None:
            all_b[b] += 1
        if a is None or b is None:
            continue
        pairs += 1
        paired_a[a] += 1
        paired_b[b] += 1
        decisive = a is not ReviewLabel.UNCLEAR and b is not ReviewLabel.UNCLEAR
        decisive_pairs += int(decisive)
        if a is b:
            agreements += 1
            if decisive:
                agreed[a] += 1
    chance_numerator = sum(paired_a[label] * paired_b[label] for label in ReviewLabel)
    denominator = pairs**2 - chance_numerator
    kappa = (agreements * pairs - chance_numerator) / denominator if denominator else None
    return ReviewSummary(
        cards,
        _precision(all_a),
        _precision(all_b),
        pairs,
        decisive_pairs,
        _precision(agreed),
        agreements / pairs if pairs else None,
        kappa,
    )


def score_review_csv(path: Path) -> ReviewSummary:
    """Read reviewer A/B columns from either call-edge or type-prediction sheets."""
    with path.open(newline="", encoding="utf-8-sig") as stream:
        rows = csv.DictReader(stream)
        if not rows.fieldnames:
            return score_reviews(())
        headers = {name.strip().casefold().replace(" ", "_"): name for name in rows.fieldnames}
        if "reviewer_a" not in headers or "reviewer_b" not in headers:
            raise ValueError("CSV requires reviewer_a and reviewer_b columns")
        return score_reviews(
            (row.get(headers["reviewer_a"]), row.get(headers["reviewer_b"])) for row in rows
        )


def main() -> int:
    """Print a JSON score report with explicit null values for undefined metrics."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review_csv", type=Path)
    args = parser.parse_args()
    summary = score_review_csv(args.review_csv)
    print(json.dumps(asdict(summary), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
