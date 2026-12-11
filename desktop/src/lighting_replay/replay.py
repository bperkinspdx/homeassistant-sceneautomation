"""Score lighting predictors by replaying past visits in the order they happened.

Usage: python -m lighting_replay.replay --visits <visits.parquet> [--warm-up-days 3]
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import pyarrow.parquet as pq

from .predictors import GROUPS, Predictor, Visit, clock, controller, label, nearest, previous

_ALL_INPUTS = tuple(name for names in GROUPS.values() for name in names)


def predictors() -> dict[str, Predictor]:
    """The yardsticks, the model with every input, and the model with each group of inputs left out."""
    found: dict[str, Predictor] = {
        "controller": controller,
        "clock only": clock,
        "previous visit": previous,
        "model": nearest(_ALL_INPUTS),
    }
    for group, names in GROUPS.items():
        found[f"model without {group}"] = nearest(tuple(name for name in _ALL_INPUTS if name not in names))
    return found


def replay(
    visits: list[Visit],
    candidates: dict[str, Predictor],
    warm_up: dt.timedelta,
    counts: Callable[[Visit], bool] = lambda visit: True,
) -> dict[str, dict[str, tuple[int, int]]]:
    """For each room and predictor, how many scored visits it got right out of how many.

    `counts` narrows which visits are scored; every visit is still learned from.

    Every prediction is made from the room's earlier visits only, so nothing is scored on data it
    learned from. Visits during the warm-up are learned from but not scored, and only visits where
    the current controller chose a level are scored, so every predictor answers the same questions.
    A detection while nobody was home is not a person, and someone walking into a room whose
    controller is stopped is not met with a choice, so neither is scored or learned from.
    """
    ordered = sorted(visits, key=lambda visit: visit["start"])
    scoring_starts = ordered[0]["start"] + warm_up if ordered else None
    earlier: dict[tuple, list[Visit]] = defaultdict(list)
    scores: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for visit in ordered:
        if visit["nobody_home"] or visit["stopped"]:
            continue
        seen = earlier[(visit["room"], visit["layout"])]
        if visit["entry_level"] is not None and visit["start"] >= scoring_starts and counts(visit):
            for name, predict in candidates.items():
                tally = scores[visit["room"]][name]
                tally[0] += predict(seen, visit) == label(visit)
                tally[1] += 1
        seen.append(visit)
    return {room: {name: (right, total) for name, (right, total) in by_name.items()} for room, by_name in scores.items()}


def report(scores: dict[str, dict[str, tuple[int, int]]], names: list[str]) -> str:
    rooms = sorted(scores)
    width = max(len(name) for name in names)
    lines = [f"{'':<{width}}  " + "  ".join(f"{room:>13}" for room in [*rooms, "all rooms"])]
    lines.append(f"{'visits scored':<{width}}  " + "  ".join(
        f"{count:>13}" for count in [*(scores[room][names[0]][1] for room in rooms), sum(scores[room][names[0]][1] for room in rooms)]
    ))
    for name in names:
        cells = [scores[room][name] for room in rooms]
        cells.append((sum(right for right, _ in cells), sum(total for _, total in cells)))
        lines.append(f"{name:<{width}}  " + "  ".join(f"{100 * right / total:>12.0f}%" if total else f"{'-':>13}" for right, total in cells))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--visits", type=Path, required=True, help="Parquet file of visits")
    parser.add_argument("--warm-up-days", type=float, default=3, help="days learned from before scoring starts")
    args = parser.parse_args(argv)

    candidates = predictors()
    visits = pq.read_table(args.visits).to_pylist()
    warm_up = dt.timedelta(days=args.warm_up_days)
    # Most arrivals are left as the controller lit them, so a score over all of them mostly measures
    # agreement with the controller. The arrivals someone changed are where a predictor is tested.
    for title, counts in (
        ("All scored arrivals", lambda visit: True),
        ("Arrivals whose lighting was changed during the stay", lambda visit: visit["corrected"]),
    ):
        scores = replay(visits, candidates, warm_up, counts)
        print(f"{title}\n{report(scores, list(candidates))}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
