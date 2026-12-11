"""Score lighting predictors by replaying past decisions in the order they happened.

Usage: python -m lighting_replay.replay --decisions <decisions.parquet> [--warm-up-days 3]
"""

from __future__ import annotations

import argparse
import datetime as dt
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

import pyarrow.parquet as pq

from .predictors import GROUPS, Decision, Predictor, clock, controller, label, nearest, previous

_ALL_INPUTS = tuple(name for names in GROUPS.values() for name in names)
# Long enough to notice the lighting and reach a switch.
_TIME_TO_OBJECT = 300


def predictors() -> dict[str, Predictor]:
    """The yardsticks, the model with every input, and the model with each group of inputs left out."""
    found: dict[str, Predictor] = {
        "controller": controller,
        "clock only": clock,
        "previous decision": previous,
        "model": nearest(_ALL_INPUTS),
    }
    for group, names in GROUPS.items():
        found[f"model without {group}"] = nearest(tuple(name for name in _ALL_INPUTS if name not in names))
    return found


def replay(
    decisions: list[Decision],
    candidates: dict[str, Predictor],
    warm_up: dt.timedelta,
    counts: Callable[[Decision], bool] = lambda decision: True,
) -> dict[str, dict[str, tuple[int, int]]]:
    """For each room and predictor, how many scored arrivals it got right out of how many.

    Every prediction is made from the room's earlier decisions only, so nothing is scored on data it
    learned from. What is scored is an arrival at which the current controller applied a level, so
    every predictor answers the same questions; `counts` narrows that further. Arrivals during the
    warm-up are learned from but not scored.

    What is learned from is every decision at which somebody or the controller set the lighting, or
    which an occupant then corrected. Dimming the lights on the way out is about an empty room, and a
    detection while nobody was home is not a person, so neither teaches what an occupant wants.
    """
    ordered = sorted(decisions, key=lambda decision: decision["moment"])
    scoring_starts = ordered[0]["moment"] + warm_up if ordered else None
    earlier: dict[tuple, list[Decision]] = defaultdict(list)
    scores: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for decision in ordered:
        if decision["nobody_home"]:
            continue
        seen = earlier[(decision["room"], decision["layout"])]
        arrival = decision["kinds"] == "arrival" and decision["level"] is not None
        if arrival and decision["moment"] >= scoring_starts and counts(decision):
            for name, predict in candidates.items():
                tally = scores[decision["room"]][name]
                tally[0] += predict(seen, decision) == label(decision)
                tally[1] += 1
        if not decision["leaving"] and (decision["chosen_by"] != "nobody" or decision["corrected"]):
            seen.append(decision)
    return {room: {name: (right, total) for name, (right, total) in by_name.items()} for room, by_name in scores.items()}


def report(scores: dict[str, dict[str, tuple[int, int]]], names: list[str]) -> str:
    if not scores:
        return "nothing to score"
    rooms = sorted(scores)
    width = max(len(name) for name in names)
    lines = [f"{'':<{width}}  " + "  ".join(f"{room:>13}" for room in [*rooms, "all rooms"])]
    lines.append(f"{'arrivals scored':<{width}}  " + "  ".join(
        f"{count:>13}" for count in [*(scores[room][names[0]][1] for room in rooms), sum(scores[room][names[0]][1] for room in rooms)]
    ))
    for name in names:
        cells = [scores[room][name] for room in rooms]
        cells.append((sum(right for right, _ in cells), sum(total for _, total in cells)))
        lines.append(f"{name:<{width}}  " + "  ".join(f"{100 * right / total:>12.0f}%" if total else f"{'-':>13}" for right, total in cells))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--decisions", type=Path, required=True, help="Parquet file of decisions")
    parser.add_argument("--warm-up-days", type=float, default=3, help="days learned from before scoring starts")
    args = parser.parse_args(argv)

    candidates = predictors()
    decisions = pq.read_table(args.decisions).to_pylist()
    warm_up = dt.timedelta(days=args.warm_up_days)
    # Most arrivals are left as the controller lit them, so a score over all of them mostly measures
    # agreement with the controller. The arrivals an occupant corrected are where a predictor is
    # tested; the ones left alone long enough to have objected are the next best evidence.
    for title, counts in (
        ("All scored arrivals", lambda decision: True),
        ("Arrivals an occupant corrected", lambda decision: decision["corrected"]),
        (
            "Arrivals left alone for five minutes or more",
            lambda decision: not decision["corrected"] and decision["stood_s"] >= _TIME_TO_OBJECT,
        ),
    ):
        scores = replay(decisions, candidates, warm_up, counts)
        print(f"{title}\n{report(scores, list(candidates))}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
