"""The parameter demo's arithmetic and its SVG (#456).

Why this module exists: ``steps`` turns pages and ``mechanism`` advances
messages, so a math chapter ("拖滑杆看曲线怎么变") got no information from
either. A ``param`` demo is a different interaction: the slider *is* a
coefficient, and the curve, the vertex, the axis of symmetry, the discriminant
and the roots are all recomputed from it in the same frame.

Who computes what:

* the model only picks the **family** and the **parameter ranges** (it never
  supplies a vertex, a root or a discriminant — asking a language model for
  arithmetic is how a teaching page ends up teaching a wrong fact);
* :func:`quadratic_readings` is the single owner of the arithmetic here, and the
  frozen script's ``paramReadings`` is its byte-for-byte twin for the browser
  side (``tests/test_interactive_explainer.py`` runs both on the same inputs and
  compares the results, so the two implementations cannot drift silently);
* this module draws the **initial** SVG and the readout rows, so a page whose
  script is still loading already shows true numbers. The frozen script redraws
  the same geometry from the same data on every ``input`` event.

The palette below repeats ``THEME_VARIABLES`` for the same reason the mechanism
diagram does: SVG presentation attributes cannot read CSS custom properties.

No imports from :mod:`app.services.explainer_demo_templates`: the shell, the
frozen script and the frozen style live there and *it* calls into here, so the
dependency runs one way.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

#: Which readouts exist is the contract's fact; how they read is this module's.
from app.services.explainer_demo_contract import PARAM_READOUTS

#: The SVG canvas every param page uses. Geometry travels to the browser in the
#: data node (``geom``), so the script and this module cannot disagree about it.
PARAM_GEOMETRY = {"width": 720, "height": 380, "pad": 44}

#: The label a readout row shows. The value comes from :func:`readout_value`.
READOUT_LABELS = {
    "vertex": "顶点",
    "axis": "对称轴",
    "discriminant": "判别式",
    "roots": "根",
    "yIntercept": "y 轴交点",
}

_INK = "#18181b"
_MUTED = "#71717a"
_ACCENT = "#1d4ed8"
_GRID = "#e4e2dd"
_AXIS_OFFSET = "#b45309"

#: ``y = a(x−h)² + k`` is sampled at this many intervals. A parabola is smooth,
#: so the polyline only needs to be finer than the pixel grid.
_CURVE_SAMPLES = 96
_EPSILON = 1e-9


class _Plot:
    """Data coordinates → SVG pixels, for one domain on one canvas."""

    def __init__(self, domain: Mapping[str, float]) -> None:
        self.x_min = float(domain["xMin"])
        self.x_max = float(domain["xMax"])
        self.y_min = float(domain["yMin"])
        self.y_max = float(domain["yMax"])
        self.width = float(PARAM_GEOMETRY["width"])
        self.height = float(PARAM_GEOMETRY["height"])
        self.pad = float(PARAM_GEOMETRY["pad"])
        self._scale_x = (self.width - 2 * self.pad) / (self.x_max - self.x_min)
        self._scale_y = (self.height - 2 * self.pad) / (self.y_max - self.y_min)

    def px(self, x: float) -> float:
        return self.pad + (x - self.x_min) * self._scale_x

    def py(self, y: float) -> float:
        return self.pad + (self.y_max - y) * self._scale_y

    def has_origin_x(self) -> bool:
        return self.x_min <= 0 <= self.x_max

    def has_origin_y(self) -> bool:
        return self.y_min <= 0 <= self.y_max


# ---------------------------------------------------------------------------
# Arithmetic (the model never computes any of this)
# ---------------------------------------------------------------------------


def quadratic_readings(values: Mapping[str, Any]) -> dict[str, Any]:
    """Every quantity the page shows, from ``y = a(x−h)² + k``.

    Vertex form is what the sliders drive, so ``b``, ``c`` and ``Δ`` are derived
    from it: expanding gives ``y = ax² + (−2ah)x + (ah² + k)``, hence
    ``b = −2ah``, ``c = ah² + k`` and ``Δ = b² − 4ac = −4ak``. The expanded form
    is computed rather than asserted because that is the form a reader checks
    against their textbook, and because it makes the ``Δ`` shown here provably
    the one the quadratic formula uses.
    """
    a = float(values["a"])
    h = float(values["h"])
    k = float(values["k"])
    b = -2.0 * a * h
    c = a * h * h + k
    discriminant = b * b - 4.0 * a * c
    is_quadratic = abs(a) > _EPSILON

    roots: list[float] = []
    if is_quadratic and discriminant >= 0:
        root = math.sqrt(discriminant)
        roots = sorted([(-b - root) / (2.0 * a), (-b + root) / (2.0 * a)])
        if abs(roots[0] - roots[1]) <= _EPSILON:
            roots = [roots[0]]

    return {
        "a": a,
        "h": h,
        "k": k,
        "b": b,
        "c": c,
        "isQuadratic": is_quadratic,
        "vertex": [h, k],
        "axis": h,
        "discriminant": discriminant,
        "roots": roots,
        "yIntercept": [0.0, c],
    }


def format_number(value: float) -> str:
    """A reading as a person reads it: at most two decimals, no trailing zeros.

    Rounds half up, matching the frozen script's ``Math.round``: a tie that one
    side rounds up and the other rounds to even would make the same drag produce
    two different numbers on the two paths that draw it.
    """
    rounded = math.floor(float(value) * 100.0 + 0.5) / 100.0
    if abs(rounded) < _EPSILON:
        rounded = 0.0
    text = f"{rounded:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def format_point(pair: Any) -> str:
    return f"({format_number(pair[0])}, {format_number(pair[1])})"


def roots_text(readings: Mapping[str, Any]) -> str:
    """Two roots, one double root, no real root — or "not a quadratic"."""
    if not readings["isQuadratic"]:
        return "—"
    roots = readings["roots"]
    if len(roots) == 2:
        return f"x₁ = {format_number(roots[0])}, x₂ = {format_number(roots[1])}"
    if len(roots) == 1:
        return f"x = {format_number(roots[0])}（重根）"
    return "无实根（Δ < 0）"


def readout_value(key: str, readings: Mapping[str, Any]) -> str:
    """One readout row's value. ``a = 0`` is said out loud, never faked."""
    if key == "vertex":
        return format_point(readings["vertex"]) if readings["isQuadratic"] else "—"
    if key == "axis":
        return f"x = {format_number(readings['axis'])}" if readings["isQuadratic"] else "—"
    if key == "discriminant":
        value = format_number(readings["discriminant"])
        return f"Δ = {value}" if readings["isQuadratic"] else "—"
    if key == "roots":
        return roots_text(readings)
    return format_point(readings["yIntercept"])


def notice_text(readings: Mapping[str, Any]) -> str:
    """Why an ``a = 0`` page shows a straight line and no quadratic readouts."""
    if readings["isQuadratic"]:
        return ""
    return (
        f"a = 0：这不是二次函数，图像是一条水平直线 y = "
        f"{format_number(readings['k'])}。"
    )


def initial_values(demo: Mapping[str, Any]) -> dict[str, float]:
    """The parameter values a page opens with (the model's per-parameter default)."""
    return {param["id"]: float(param["value"]) for param in demo["params"]}


def readout_rows(demo: Mapping[str, Any], readings: Mapping[str, Any]) -> str:
    """The readout list, in the model's chosen order, already showing real numbers."""
    return "\n".join(
        f'<li><strong>{READOUT_LABELS[key]}</strong>'
        f'<span id="readout-{key}">{readout_value(key, readings)}</span></li>'
        for key in demo["readouts"]
    )


# ---------------------------------------------------------------------------
# SVG geometry (a pure function of the validated demo)
# ---------------------------------------------------------------------------


def _coord(value: float) -> str:
    return f"{value:.1f}"


def _nice_step(span: float) -> float:
    """A tick step of 1, 2 or 5 × 10ⁿ that keeps a 632 px axis readable."""
    if span <= 0:  # pragma: no cover - the domain contract requires xMin < xMax
        return 1.0
    raw = span / 8.0
    magnitude = 10.0 ** math.floor(math.log10(raw))
    for multiplier in (1.0, 2.0, 5.0, 10.0):
        if raw <= multiplier * magnitude:
            return multiplier * magnitude
    return 10.0 * magnitude  # pragma: no cover - the loop always returns


def _ticks(low: float, high: float, step: float) -> list[float]:
    first = math.ceil(low / step) * step
    ticks: list[float] = []
    value = first
    while value <= high + _EPSILON and len(ticks) < 40:
        ticks.append(0.0 if abs(value) < _EPSILON else value)
        value += step
    return ticks


def curve_path(readings: Mapping[str, Any], domain: Mapping[str, float]) -> str:
    """The sampled parabola as one ``path`` — the same samples the script draws."""
    plot = _Plot(domain)
    a = readings["a"]
    h = readings["h"]
    k = readings["k"]
    span = plot.x_max - plot.x_min
    points: list[str] = []
    for index in range(_CURVE_SAMPLES + 1):
        x = plot.x_min + span * index / _CURVE_SAMPLES
        y = a * (x - h) * (x - h) + k
        points.append(f"{_coord(plot.px(x))},{_coord(plot.py(y))}")
    return "M " + " L ".join(points)


def _grid_markup(plot: _Plot) -> str:
    parts: list[str] = []
    x_step = _nice_step(plot.x_max - plot.x_min)
    y_step = _nice_step(plot.y_max - plot.y_min)
    x_label_y = plot.py(0) + 15 if plot.has_origin_y() else plot.height - plot.pad + 16
    y_label_x = plot.px(0) - 8 if plot.has_origin_x() else plot.pad - 8

    for tick in _ticks(plot.x_min, plot.x_max, x_step):
        x = _coord(plot.px(tick))
        parts.append(
            f'<line x1="{x}" y1="{_coord(plot.pad)}" x2="{x}" '
            f'y2="{_coord(plot.height - plot.pad)}" stroke="{_GRID}" '
            f'stroke-width="1"></line>'
        )
        if abs(tick) > _EPSILON:
            parts.append(
                f'<text x="{x}" y="{_coord(x_label_y)}" font-size="11" '
                f'fill="{_MUTED}" text-anchor="middle">{format_number(tick)}</text>'
            )

    for tick in _ticks(plot.y_min, plot.y_max, y_step):
        y = _coord(plot.py(tick))
        parts.append(
            f'<line x1="{_coord(plot.pad)}" y1="{y}" '
            f'x2="{_coord(plot.width - plot.pad)}" y2="{y}" stroke="{_GRID}" '
            f'stroke-width="1"></line>'
        )
        if abs(tick) > _EPSILON:
            parts.append(
                f'<text x="{_coord(y_label_x)}" y="{_coord(plot.py(tick) + 4)}" '
                f'font-size="11" fill="{_MUTED}" text-anchor="end">'
                f"{format_number(tick)}</text>"
            )

    # The two axes themselves, darker than the grid.
    if plot.has_origin_y():
        y0 = _coord(plot.py(0))
        parts.append(
            f'<line x1="{_coord(plot.pad)}" y1="{y0}" '
            f'x2="{_coord(plot.width - plot.pad)}" y2="{y0}" '
            f'stroke="{_INK}" stroke-width="1.5"></line>'
        )
        parts.append(
            f'<text x="{_coord(plot.width - plot.pad + 4)}" y="{_coord(plot.py(0) - 6)}" '
            f'font-size="12" fill="{_INK}">x</text>'
        )
    if plot.has_origin_x():
        x0 = _coord(plot.px(0))
        parts.append(
            f'<line x1="{x0}" y1="{_coord(plot.pad)}" x2="{x0}" '
            f'y2="{_coord(plot.height - plot.pad)}" stroke="{_INK}" '
            f'stroke-width="1.5"></line>'
        )
        parts.append(
            f'<text x="{_coord(plot.px(0) + 6)}" y="{_coord(plot.pad - 6)}" '
            f'font-size="12" fill="{_INK}">y</text>'
        )
    return "\n".join(parts)


def _symmetry_markup(plot: _Plot, readings: Mapping[str, Any]) -> str:
    """The dashed ``x = h`` line, drawn behind the curve."""
    hidden = "" if readings["isQuadratic"] else ' visibility="hidden"'
    x = _coord(plot.px(readings["axis"]))
    label_x = plot.px(readings["axis"]) + 6
    anchor = "start"
    if label_x > plot.width - plot.pad - 60:
        label_x = plot.px(readings["axis"]) - 6
        anchor = "end"
    axis_label = f"x = {format_number(readings['axis'])}"
    return (
        f'<g id="param-symmetry"{hidden}>'
        f'<line id="param-symmetry-line" x1="{x}" y1="{_coord(plot.pad)}" '
        f'x2="{x}" y2="{_coord(plot.height - plot.pad)}" stroke="{_AXIS_OFFSET}" '
        f'stroke-width="1.5" stroke-dasharray="6 4"></line>'
        f'<text id="param-symmetry-label" x="{_coord(label_x)}" '
        f'y="{_coord(plot.pad + 14)}" font-size="12" fill="{_AXIS_OFFSET}" '
        f'text-anchor="{anchor}">{axis_label}</text>'
        "</g>"
    )


def _curve_markup(readings: Mapping[str, Any], domain: Mapping[str, float]) -> str:
    """The parabola. A ``path`` cannot carry ``visibility``; its group does.

    ``a = 0`` draws nothing: the page says "not a quadratic" instead of drawing a
    line that a reader would take for the quadratic it is not.
    """
    hidden = "" if readings["isQuadratic"] else ' visibility="hidden"'
    return (
        f'<g id="param-curve-group"{hidden}>'
        f'<path id="param-curve" d="{curve_path(readings, domain)}" fill="none" '
        f'stroke="{_ACCENT}" stroke-width="2"></path>'
        "</g>"
    )


def _vertex_markup(plot: _Plot, readings: Mapping[str, Any]) -> str:
    """A filled dot plus its coordinates — the thing a reader looks for first."""
    x = plot.px(readings["vertex"][0])
    y = plot.py(readings["vertex"][1])
    label = f"顶点 {format_point(readings['vertex'])}"
    label_x = x + 9
    anchor = "start"
    if label_x > plot.width - plot.pad - 70:
        label_x = x - 9
        anchor = "end"
    hidden = "" if readings["isQuadratic"] else ' visibility="hidden"'
    return (
        f'<g id="param-vertex-group"{hidden}>'
        f'<rect id="param-vertex" x="{_coord(x - 4)}" y="{_coord(y - 4)}" '
        'width="8" height="8" rx="4" fill="#1d4ed8"></rect>'
        f'<text id="param-vertex-label" x="{_coord(label_x)}" '
        f'y="{_coord(y - 9)}" font-size="12" fill="{_INK}" '
        f'text-anchor="{anchor}">{label}</text>'
        "</g>"
    )


def _roots_markup(plot: _Plot, readings: Mapping[str, Any]) -> str:
    """Where the parabola crosses ``y = 0``; nothing to draw when it does not."""
    roots = readings["roots"]
    visible = "visible" if len(roots) == 2 else "hidden"
    parts = [f'<g id="param-roots" visibility="{visible}">']
    for index in (0, 1):
        if index < len(roots):
            x = plot.px(roots[index])
            y = plot.py(0)
            label = f"x = {format_number(roots[index])}"
            parts.append(
                f'<rect id="param-root-{index + 1}" x="{_coord(x - 3.5)}" '
                f'y="{_coord(y - 3.5)}" width="7" height="7" rx="3.5" '
                f'fill="{_AXIS_OFFSET}"></rect>'
                f'<text id="param-root-{index + 1}-label" x="{_coord(x)}" '
                f'y="{_coord(y + 18)}" font-size="11" fill="{_AXIS_OFFSET}" '
                f'text-anchor="middle">{label}</text>'
            )
        else:
            # A placeholder keeps the DOM shape stable when Δ becomes negative
            # and later positive again: the script only moves and reveals it.
            parts.append(
                f'<rect id="param-root-{index + 1}" x="0" y="0" width="7" '
                f'height="7" rx="3.5" fill="{_AXIS_OFFSET}"></rect>'
                f'<text id="param-root-{index + 1}-label" x="0" y="0" '
                f'font-size="11" fill="{_AXIS_OFFSET}" text-anchor="middle"></text>'
            )
    parts.append("</g>")
    return "".join(parts)


def build_param_svg(demo: Mapping[str, Any], readings: Mapping[str, Any]) -> str:
    """The whole picture for the *initial* parameter values.

    Everything here is redrawn by the frozen script on the first ``input``
    event; drawing it server-side as well means the first paint (and the HTML a
    test reads) already carries true numbers instead of placeholders.
    """
    domain = demo["domain"]
    plot = _Plot(domain)
    return "\n".join(
        (
            _grid_markup(plot),
            _symmetry_markup(plot, readings),
            _curve_markup(readings, domain),
            _vertex_markup(plot, readings),
            _roots_markup(plot, readings),
        )
    )


__all__ = [
    "PARAM_GEOMETRY",
    "PARAM_READOUTS",
    "READOUT_LABELS",
    "build_param_svg",
    "curve_path",
    "format_number",
    "format_point",
    "initial_values",
    "notice_text",
    "quadratic_readings",
    "readout_rows",
    "readout_value",
    "roots_text",
]
