"""Charts for the admin, drawn on the server: weekly lines and stacked bars as plain SVG (`week_chart`), and
simple bars as HTML (`bars`), by the macros in templates/_charts.html.

The SVG's viewBox is 10 units wide per week and 100 high, stretched to the page width; the top
value sits at TOP, so the highest week never touches the edge. Weeks are Mondays (YYYY-MM-DD),
as app.reach.per_week and app.costs.per_week_by_role give them; a week without data counts 0.
"""

from datetime import date, timedelta

TOP = 92  # the highest value's height, of 100


def mondays(weeks) -> list[str]:
    """Every Monday from the first to the last of `weeks`, so a quiet week shows as 0, not as a gap."""
    if not weeks:
        return []
    first, last = date.fromisoformat(min(weeks)), date.fromisoformat(max(weeks))
    return [(first + timedelta(weeks=n)).isoformat() for n in range((last - first).days // 7 + 1)]


def week_chart(by_week: dict[str, dict], series: list[tuple[str, str]], *, stacked: bool = False,
               money: bool = False) -> dict | None:
    """A chart of `series` ([(key, label)]) per week: lines on one scale, or stacked bars.

    Returns None without any week. Each series gets `points` (the polyline) or `bars` (x, y, height)
    and each week a tooltip with every series' value.
    """
    weeks = mondays(list(by_week))
    if not weeks:
        return None
    value = lambda week, key: by_week.get(week, {}).get(key, 0) or 0  # noqa: E731
    if stacked:
        top = max(sum(value(w, k) for k, _ in series) for w in weeks)
    else:
        top = max(value(w, k) for w in weeks for k, _ in series)
    scale = TOP / top if top else 0
    fmt = (lambda v: f"${v:,.2f}") if money else (lambda v: f"{v:,}")  # noqa: E731

    drawn = []
    base = [0.0] * len(weeks)
    for n, (key, label) in enumerate(series, start=1):
        values = [value(w, key) for w in weeks]
        line = {"key": key, "label": label, "n": n, "total": sum(values)}
        if stacked:
            line["bars"] = [{"x": i * 10 + 2, "y": round(100 - (base[i] + v) * scale, 2), "height": round(v * scale, 2)}
                            for i, v in enumerate(values) if v]
            base = [b + v for b, v in zip(base, values)]
        else:
            ys = [round(100 - v * scale, 2) for v in values]
            # One week alone is a short dash: a polyline of one point draws nothing.
            line["points"] = (f"2,{ys[0]} 8,{ys[0]}" if len(ys) == 1
                              else " ".join(f"{i * 10 + 5},{y}" for i, y in enumerate(ys)))
        drawn.append(line)
    tips = [{"x": i * 10, "text": f"Week of {w}: " + ", ".join(f"{label} {fmt(value(w, key))}" for key, label in series)}
            for i, w in enumerate(weeks)]
    label = lambda week: date.fromisoformat(week).strftime("%d %b %Y")  # noqa: E731
    return {"weeks": weeks, "first": label(weeks[0]), "last": label(weeks[-1]), "width": len(weeks) * 10, "series": drawn, "tips": tips, "top": fmt(top),
            "stacked": stacked}


def bars(values: list[tuple[str, str, float]], *, money: bool = False) -> dict:
    """Bars of one series, for the `bar_chart` and `part_bars` macros: [(label, tooltip, value)] in order.

    Each bar gets its value as text and its length in percent of the longest (which is TOP).
    """
    fmt = (lambda v: f"${v:,.2f}") if money else (lambda v: f"{v:,}")  # noqa: E731
    top = max((v for _, _, v in values), default=0)
    return {"total": fmt(sum(v for _, _, v in values)),
            "bars": [{"label": label, "title": f"{tip}: {fmt(v)}", "text": fmt(v),
                      "size": round(TOP * v / top, 1) if top else 0} for label, tip, v in values]}
