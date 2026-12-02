"""Render project figures from CSV data and validated declarative specifications."""

from __future__ import annotations

import csv
from collections import defaultdict
from math import isfinite, sqrt
from pathlib import Path
from statistics import fmean, stdev

from .role_contracts import ProjectFigure


def _number(value: str | None) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if isfinite(parsed) else None


def _points(spec: ProjectFigure, path: Path) -> dict:
    if spec.interval != "none" and not spec.replicate:
        raise ValueError("An uncertainty interval requires an independent replicate column.")
    if spec.kind == "scatter" and (spec.replicate or spec.interval != "none"):
        raise ValueError("Scatter charts show individual points. Use a line or bar chart for replicate summaries.")
    if len(set(spec.y)) != len(spec.y):
        raise ValueError("Choose distinct y columns.")
    filters = {item.column: item.value for item in spec.filters}
    if len(filters) != len(spec.filters):
        raise ValueError("Specify at most one filter per column.")
    fields = {spec.x, *spec.y, *filters, *filter(None, (spec.group, spec.replicate))}
    series = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not fields <= set(reader.fieldnames or ()):
            raise ValueError("Unknown CSV columns: " + ", ".join(sorted(fields - set(reader.fieldnames or ()))))
        for row in reader:
            if any(row[key] != value for key, value in filters.items()):
                continue
            x = row[spec.x]
            group = row[spec.group] if spec.group else None
            replicate = row[spec.replicate] if spec.replicate else None
            if not x or (spec.group and not group) or (spec.replicate and not replicate):
                continue
            if spec.kind != "bar":
                x = _number(x)
                if x is None:
                    raise ValueError("Line and scatter charts require a numeric x column.")
            for column in spec.y:
                if (y := _number(row[column])) is not None:
                    series[(group, column)].append((x, y, replicate))
    if not series:
        raise ValueError("The selected columns and filters produced no finite observations.")
    if len(series) > 12:
        raise ValueError("The figure has more than 12 series. Filter it to a smaller comparison.")
    return dict(series)


def _by_checkpoint(points: list, with_interval: bool) -> dict:
    from scipy.stats import t

    groups = defaultdict(lambda: defaultdict(list))
    for x, y, replicate in points:
        groups[x][replicate].append(y)
    estimates = {}
    for x, replicates in groups.items():
        means = [fmean(values) for values in replicates.values()]
        radius = None
        if with_interval and len(means) > 1:
            radius = float(t.ppf(0.975, len(means) - 1)) * stdev(means) / sqrt(len(means))
        estimates[x] = (fmean(means), radius)
    return estimates


def render_figure(spec: ProjectFigure, table_path: Path, output: Path, index: int) -> dict:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    points = _points(spec, table_path)
    fig = Figure(figsize=(8.4, 4.8), layout="constrained")
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.set(title=spec.title, xlabel=spec.x_label, ylabel=spec.y_label)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#dddddd", linewidth=0.6)
    labels = list(dict.fromkeys(x for data in points.values() for x, _, _ in data))
    if spec.kind == "bar" and len(labels) > 24:
        raise ValueError("The bar chart has more than 24 categories. Filter it or use a line chart.")
    categories = {label: i for i, label in enumerate(labels)}
    for i, ((group, column), series) in enumerate(points.items()):
        label = group if group and len(spec.y) == 1 else " · ".join(filter(None, (group, column)))
        if spec.kind == "scatter":
            x, y, _ = zip(*series, strict=True)
            ax.scatter(x, y, label=label, s=15, alpha=0.7)
            continue
        estimates = _by_checkpoint(series, spec.interval == "t95")
        x = list(estimates) if spec.kind == "bar" else sorted(estimates)
        y, radius = zip(*(estimates[step] for step in x), strict=True)
        error = [float("nan") if value is None else value for value in radius] if any(
            value is not None for value in radius
        ) else None
        if spec.kind == "line":
            ax.errorbar(x, y, yerr=error, label=label, marker="o", markersize=3, capsize=2)
        else:
            width = 0.8 / len(points)
            position = [categories[step] + (i - (len(points) - 1) / 2) * width for step in x]
            ax.bar(position, y, width, yerr=error, label=label, capsize=2)
    if spec.kind == "bar":
        ax.set_xticks(range(len(labels)), labels=labels, rotation=30 if len(labels) > 4 else 0)
    if len(points) > 1:
        ax.legend(loc="best", frameon=False, fontsize="small")

    figures = output / "figures"
    figures.mkdir(exist_ok=True)
    files = {}
    for extension in ("png", "pdf"):
        path = figures / f"figure-{index:02d}.{extension}"
        fig.savefig(path, dpi=200)
        files[extension] = path.relative_to(output).as_posix()
    return files
