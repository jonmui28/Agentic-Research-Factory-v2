"""Bounded local Ackley benchmark with uniform and differential-evolution search."""

from __future__ import annotations

import csv
import math
import random
import time
from pathlib import Path


GLOBAL_BOUNDS = {"x": [-5.0, 5.0], "y": [-5.0, 5.0]}


def objective(x: float, y: float) -> float:
    """Two-dimensional Ackley function, with its global minimum at the origin."""
    first = -20.0 * math.exp(-0.2 * math.sqrt(0.5 * (x * x + y * y)))
    second = -math.exp(0.5 * (math.cos(2.0 * math.pi * x) + math.cos(2.0 * math.pi * y)))
    return first + second + math.e + 20.0


def _reflect(value: float, low: float, high: float) -> float:
    """Reflect a proposed coordinate into bounds without accumulating at an edge."""
    width = high - low
    offset = (value - low) % (2.0 * width)
    if offset > width:
        offset = 2.0 * width - offset
    return low + offset


def run(
    trials: int,
    seed: int,
    output_dir: Path,
    search_bounds: dict[str, list[float]] | None = None,
    algorithm: str = "uniform_random",
) -> dict[str, float]:
    if not 1 <= trials <= 2_000:
        raise ValueError("The Ackley experiment accepts between 1 and 2,000 evaluations.")
    if algorithm not in {"uniform_random", "differential_evolution"}:
        raise ValueError(f"Unsupported Ackley search algorithm: {algorithm}.")
    if algorithm == "differential_evolution" and trials < 4:
        raise ValueError("Differential evolution requires at least 4 evaluations.")

    bounds = search_bounds or GLOBAL_BOUNDS
    normalized: dict[str, tuple[float, float]] = {}
    for axis in ("x", "y"):
        low, high = (float(value) for value in bounds[axis])
        if not -5.0 <= low < high <= 5.0:
            raise ValueError(f"Search bounds for {axis} must be ordered within [-5, 5].")
        normalized[axis] = (low, high)

    output_dir.mkdir(parents=True, exist_ok=True)
    generator = random.Random(seed)
    best: tuple[float, float, float] | None = None
    started = time.perf_counter()

    with (output_dir / "results.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file, fieldnames=["evaluation", "x", "y", "objective", "algorithm"]
        )
        writer.writeheader()

        def evaluate(x: float, y: float, number: int) -> tuple[float, float, float]:
            nonlocal best
            value = objective(x, y)
            writer.writerow(
                {
                    "evaluation": number,
                    "x": f"{x:.12g}",
                    "y": f"{y:.12g}",
                    "objective": f"{value:.12g}",
                    "algorithm": algorithm,
                }
            )
            candidate = (value, x, y)
            if best is None or value < best[0]:
                best = candidate
            return candidate

        evaluation = 0
        if algorithm == "uniform_random":
            for evaluation in range(1, trials + 1):
                x = generator.uniform(*normalized["x"])
                y = generator.uniform(*normalized["y"])
                evaluate(x, y, evaluation)
        else:
            population_size = min(20, max(4, trials // 10), trials)
            population: list[tuple[float, float, float]] = []
            for evaluation in range(1, population_size + 1):
                x = generator.uniform(*normalized["x"])
                y = generator.uniform(*normalized["y"])
                population.append(evaluate(x, y, evaluation))

            while evaluation < trials:
                for target_index, target in enumerate(population):
                    if evaluation >= trials:
                        break
                    choices = [index for index in range(population_size) if index != target_index]
                    first, second, third = generator.sample(choices, 3)
                    donor = [
                        population[first][axis + 1]
                        + 0.8
                        * (population[second][axis + 1] - population[third][axis + 1])
                        for axis in range(2)
                    ]
                    target_coordinates = [target[1], target[2]]
                    forced_axis = generator.randrange(2)
                    trial_point = [
                        _reflect(donor[axis], *normalized[("x", "y")[axis]])
                        if axis == forced_axis or generator.random() < 0.8
                        else target_coordinates[axis]
                        for axis in range(2)
                    ]
                    evaluation += 1
                    candidate = evaluate(trial_point[0], trial_point[1], evaluation)
                    if candidate[0] < target[0]:
                        population[target_index] = candidate

    assert best is not None
    return {
        "best_objective": float(best[0]),
        "best_x": float(best[1]),
        "best_y": float(best[2]),
        "distance_to_optimum": float(math.hypot(best[1], best[2])),
        "evaluations": float(trials),
        "runtime_seconds": float(time.perf_counter() - started),
    }
