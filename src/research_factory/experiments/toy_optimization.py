"""Bounded, deterministic synthetic optimization experiment."""

from __future__ import annotations

import csv
import random
import time
from pathlib import Path
from typing import Any


def objective(x: float, y: float) -> float:
    return (x - 2.5) ** 2 + (y + 1.5) ** 2


def run(
    trials: int,
    seed: int,
    output_dir: Path,
    search_bounds: dict[str, list[float]] | None = None,
) -> dict[str, float]:
    if not 1 <= trials <= 2_000:
        raise ValueError("The toy experiment accepts between 1 and 2,000 evaluations.")
    output_dir.mkdir(parents=True, exist_ok=True)
    bounds = search_bounds or {"x": [-5.0, 5.0], "y": [-5.0, 5.0]}
    for axis in ("x", "y"):
        low, high = bounds[axis]
        if not -5.0 <= low < high <= 5.0:
            raise ValueError(f"Search bounds for {axis} must be ordered within [-5, 5].")
    generator = random.Random(seed)
    best: tuple[float, float, float] | None = None
    started = time.perf_counter()

    with (output_dir / "results.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["evaluation", "x", "y", "objective"])
        writer.writeheader()
        for evaluation in range(1, trials + 1):
            x = generator.uniform(*bounds["x"])
            y = generator.uniform(*bounds["y"])
            value = objective(x, y)
            writer.writerow(
                {
                    "evaluation": evaluation,
                    "x": f"{x:.12g}",
                    "y": f"{y:.12g}",
                    "objective": f"{value:.12g}",
                }
            )
            if best is None or value < best[0]:
                best = (value, x, y)

    assert best is not None
    return {
        "best_objective": float(best[0]),
        "best_x": float(best[1]),
        "best_y": float(best[2]),
        "evaluations": float(trials),
        "runtime_seconds": float(time.perf_counter() - started),
    }
