"""
components/visualizations.py
============================
Interactive, botanical-themed Plotly charts for predictions, weather time-series,
fertilizer comparisons, product distributions, and statutory schemes.
All charts use genuine data from models, APIs, and project datasets without fabrication.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from utils.config import CONFIDENCE_THRESHOLD, THEME_COLORS

__all__ = [
    "plot_top_predictions",
    "plot_visual_observations_chart",
    "plot_severity_gauge",
    "plot_diagnostic_flow",
    "plot_weather_indicators",
    "plot_weather_forecast_timeseries",
    "plot_fertilizer_crop_comparison",
    "plot_product_registry_breakdown",
    "plot_scheme_land_limits",
]


def plot_top_predictions(top_predictions: List[Dict[str, Any]]) -> go.Figure:
    """Generate a clean horizontal bar chart of the model's top candidates."""
    if not top_predictions:
        return go.Figure()

    labels = [p.get("pretty_label") or p.get("label", "Class") for p in reversed(top_predictions)]
    scores = [p.get("confidence", 0.0) * 100 for p in reversed(top_predictions)]

    colors = []
    for score in scores:
        if score >= CONFIDENCE_THRESHOLD * 100:
            colors.append("#1B3D26")  # Deep sage
        elif score >= 40:
            colors.append("#4A7C59")  # Medium sage
        else:
            colors.append("#8FA382")  # Light sage

    fig = go.Figure(
        go.Bar(
            x=scores,
            y=labels,
            orientation="h",
            marker=dict(color=colors, cornerradius=6),
            text=[f"{s:.1f}%" for s in scores],
            textposition="auto",
            hovertemplate="<b>%{y}</b><br>Model Confidence: %{x:.2f}%<extra></extra>",
        )
    )

    # Add 70% threshold reference line
    fig.add_vline(
        x=CONFIDENCE_THRESHOLD * 100,
        line_width=2,
        line_dash="dash",
        line_color="#C0392B",
        annotation_text="70% Gate",
        annotation_position="top right",
        annotation_font=dict(size=11, color="#C0392B"),
    )

    fig.update_layout(
        title=dict(
            text="Top Disease Candidates & Probability Distribution",
            font=dict(family="Playfair Display, Georgia, serif", size=15, color="#1B3D26"),
        ),
        xaxis=dict(
            title="Model Softmax Probability (%)",
            range=[0, 100],
            showgrid=True,
            gridcolor="rgba(27,61,38,0.08)",
        ),
        yaxis=dict(showgrid=False),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        margin=dict(l=10, r=20, t=40, b=20),
        height=260,
    )
    return fig


def plot_weather_indicators(
    temperature: float,
    humidity: int,
    rainfall: float = 0.0,
    risk_level: str = "LOW",
) -> go.Figure:
    """Render a multi-metric agricultural weather indicator gauge chart."""
    fig = go.Figure()

    fig.add_trace(
        go.Indicator(
            mode="number+gauge",
            value=humidity,
            title={"text": "Relative Humidity (%)", "font": {"size": 13, "color": "#1B3D26"}},
            gauge={
                "axis": {"range": [0, 100]},
                "bar": {"color": "#0284C7" if humidity < 80 else "#D97706"},
                "steps": [
                    {"range": [0, 60], "color": "#F0F9FF"},
                    {"range": [60, 80], "color": "#E0F2FE"},
                    {"range": [80, 100], "color": "#FEF3C7"},
                ],
                "threshold": {
                    "line": {"color": "#DC2626", "width": 3},
                    "thickness": 0.75,
                    "value": 80,
                },
            },
            domain={"row": 0, "column": 0},
        )
    )

    fig.add_trace(
        go.Indicator(
            mode="number+gauge",
            value=temperature,
            number={"suffix": " °C"},
            title={"text": "Temperature (°C)", "font": {"size": 13, "color": "#1B3D26"}},
            gauge={
                "axis": {"range": [-10, 50]},
                "bar": {"color": "#16A34A" if temperature <= 32 else "#DC2626"},
                "steps": [
                    {"range": [-10, 15], "color": "#F1F5F9"},
                    {"range": [15, 30], "color": "#DCFCE7"},
                    {"range": [30, 50], "color": "#FEE2E2"},
                ],
                "threshold": {
                    "line": {"color": "#DC2626", "width": 3},
                    "thickness": 0.75,
                    "value": 35,
                },
            },
            domain={"row": 0, "column": 1},
        )
    )

    fig.update_layout(
        grid={"rows": 1, "columns": 2, "pattern": "independent"},
        paper_bgcolor="#FFFFFF",
        margin=dict(l=20, r=20, t=30, b=20),
        height=200,
    )
    return fig


def plot_weather_forecast_timeseries(forecast_payload: Dict[str, Any]) -> go.Figure:
    """
    Render real 72-hour interactive Open-Meteo forecast curves:
    - Temperature (°C) on primary Y-axis
    - Relative Humidity (%) on secondary Y-axis
    - Precipitation (mm) bars on secondary overlay
    - Fungal infection risk threshold shading (Humidity > 80% & 20-30°C)
    """
    hourly = forecast_payload.get("hourly", {})
    times = hourly.get("time", [])
    temps = hourly.get("temperature_2m", [])
    hums = hourly.get("relative_humidity_2m", [])
    rains = hourly.get("precipitation", [])

    if not times:
        return go.Figure()

    # Format timestamps into readable labels (e.g. "Wed 14:00")
    df = pd.DataFrame({
        "time": pd.to_datetime(times),
        "temperature": temps,
        "humidity": hums,
        "rain": rains,
    })

    fig = make_subplots(specs=[[{"secondary_y": True}]])

    # Precipitation bars
    fig.add_trace(
        go.Bar(
            x=df["time"],
            y=df["rain"],
            name="Precipitation (mm)",
            marker_color="rgba(3, 105, 161, 0.4)",
            hovertemplate="%{x|%a %b %d, %H:%M}<br>Rainfall: %{y:.1f} mm<extra></extra>",
        ),
        secondary_y=True,
    )

    # Relative Humidity Line
    fig.add_trace(
        go.Scatter(
            x=df["time"],
            y=df["humidity"],
            name="Humidity (%)",
            line=dict(color="#0284C7", width=2, dash="dot"),
            hovertemplate="%{x|%a %b %d, %H:%M}<br>Humidity: %{y:.0f}%<extra></extra>",
        ),
        secondary_y=True,
    )

    # Temperature Line
    fig.add_trace(
        go.Scatter(
            x=df["time"],
            y=df["temperature"],
            name="Temperature (°C)",
            line=dict(color="#1B3D26", width=2.8),
            hovertemplate="%{x|%a %b %d, %H:%M}<br>Temperature: %{y:.1f} °C<extra></extra>",
        ),
        secondary_y=False,
    )

    # Add 80% humidity reference line (fungal spore risk threshold)
    fig.add_hline(
        y=80,
        line_width=1.5,
        line_dash="dash",
        line_color="#D97706",
        secondary_y=True,
        annotation_text="80% Fungal Risk Line",
        annotation_position="bottom right",
        annotation_font=dict(size=10, color="#D97706"),
    )

    fig.update_layout(
        title=dict(
            text="72-Hour Microclimate Forecast (Open-Meteo Real Readings)",
            font=dict(family="Playfair Display, Georgia, serif", size=16, color="#1B3D26"),
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        xaxis=dict(
            title="Observation Time (Date / Hour)",
            showgrid=True,
            gridcolor="rgba(27,61,38,0.06)",
        ),
        yaxis=dict(
            title="Temperature (°C)",
            showgrid=True,
            gridcolor="rgba(27,61,38,0.06)",
        ),
        yaxis2=dict(
            title="Humidity (%) / Rain (mm)",
            range=[0, 105],
            showgrid=False,
        ),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        margin=dict(l=10, r=10, t=50, b=20),
        height=340,
    )
    return fig


def plot_fertilizer_crop_comparison(crop_data: Dict[str, Any], crop_name: str) -> go.Figure:
    """
    Compare per-acre doses and indicative costs for the selected crop across
    different documented deficiencies (from data/fertilizer_data.json).
    """
    deficiencies = []
    dosages = []
    costs = []
    fertilizers = []

    for def_name, details in crop_data.items():
        if isinstance(details, dict) and "dosage_per_acre" in details:
            deficiencies.append(def_name)
            dose = float(details.get("dosage_per_acre", 0))
            cost_unit = float(details.get("cost_per_unit", 0))
            dosages.append(dose)
            costs.append(dose * cost_unit)
            fertilizers.append(details.get("fertilizer", def_name))

    if not deficiencies:
        return go.Figure()

    fig = go.Figure()

    fig.add_trace(
        go.Bar(
            x=deficiencies,
            y=dosages,
            name="Dosage per Acre (kg)",
            marker_color="#2D5A27",
            text=[f"{d:.0f} kg" for d in dosages],
            textposition="auto",
            customdata=fertilizers,
            hovertemplate="<b>%{x}</b><br>Fertilizer: %{customdata}<br>Dosage: %{y} kg/acre<extra></extra>",
        )
    )

    fig.add_trace(
        go.Bar(
            x=deficiencies,
            y=costs,
            name="Est. Cost per Acre (INR)",
            marker_color="#92400E",
            text=[f"₹{c:,.0f}" for c in costs],
            textposition="auto",
            hovertemplate="<b>%{x}</b><br>Est. Cost: ₹%{y:,.0f} / acre<extra></extra>",
        )
    )

    fig.update_layout(
        title=dict(
            text=f"Nutrient Rates & Estimated Costs for {crop_name} (Per Acre)",
            font=dict(family="Playfair Display, Georgia, serif", size=15, color="#1B3D26"),
        ),
        barmode="group",
        xaxis=dict(title="Nutrient / Deficiency Target"),
        yaxis=dict(title="Rate (kg) / Cost (INR)", showgrid=True, gridcolor="rgba(27,61,38,0.06)"),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=10, r=10, t=50, b=20),
        height=300,
    )
    return fig


def plot_product_registry_breakdown(products: List[Dict[str, Any]]) -> go.Figure:
    """
    Render a clean distribution chart of registered products in SQLite by product type.
    """
    if not products:
        return go.Figure()

    types = [p.get("product_type", "Other") for p in products]
    df = pd.Series(types).value_counts().reset_index()
    df.columns = ["product_type", "count"]

    fig = go.Figure(
        go.Pie(
            labels=df["product_type"],
            values=df["count"],
            hole=0.55,
            marker=dict(colors=["#1B3D26", "#2D5A27", "#4A7C59", "#789759", "#A6B96E", "#D9C99D"]),
            textinfo="label+value",
            hovertemplate="<b>%{label}</b><br>Registered Batches: %{value}<br>Share: %{percent}<extra></extra>",
        )
    )

    fig.update_layout(
        title=dict(
            text="Authentic Product Registry Composition (SQLite)",
            font=dict(family="Playfair Display, Georgia, serif", size=15, color="#1B3D26"),
        ),
        paper_bgcolor="#FFFFFF",
        margin=dict(l=10, r=10, t=40, b=10),
        height=260,
    )
    return fig


def plot_scheme_land_limits(schemes: List[Dict[str, Any]]) -> go.Figure:
    """
    Display maximum operational landholding eligibility limits across official schemes.
    """
    if not schemes:
        return go.Figure()

    names = []
    limits = []
    categories = []

    for s in schemes:
        max_land = s.get("land_size_max_acres")
        if max_land is not None and max_land > 0:
            names.append(s.get("name", "Scheme")[:22] + "...")
            limits.append(float(max_land))
            categories.append(s.get("category", "General"))

    if not names:
        return go.Figure()

    fig = go.Figure(
        go.Bar(
            x=limits,
            y=names,
            orientation="h",
            marker=dict(color="#4A7C59", cornerradius=6),
            text=[f"{lim:.0f} acres" for lim in limits],
            textposition="auto",
            customdata=categories,
            hovertemplate="<b>%{y}</b><br>Category: %{customdata}<br>Max Land Limit: %{x} acres<extra></extra>",
        )
    )

    fig.update_layout(
        title=dict(
            text="Statutory Farm-Size Limits Across Capped Central Schemes",
            font=dict(family="Playfair Display, Georgia, serif", size=15, color="#1B3D26"),
        ),
        xaxis=dict(title="Max Operational Landholding (Acres)", showgrid=True, gridcolor="rgba(27,61,38,0.06)"),
        yaxis=dict(showgrid=False),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        margin=dict(l=10, r=10, t=40, b=20),
        height=260,
    )
    return fig


def plot_visual_observations_chart(visual_signals: Dict[str, float]) -> Optional[go.Figure]:
    """
    Visualize directly measured visual appearance cues in the uploaded specimen
    (healthy green/produce tones vs. yellowing, dark/brown lesions, and pale patches).
    Returns None when insufficient non-zero signals exist.
    """
    if not visual_signals:
        return None

    items = [
        ("Healthy Green / Produce Tone", float(visual_signals.get("green_foliage", 0.0)) + float(visual_signals.get("fruit_tones", 0.0)), "#2D5A27"),
        ("Dark / Brown Lesion Marks", float(visual_signals.get("dark_lesions", 0.0)), "#B91C1C"),
        ("Yellowing / Chlorosis", float(visual_signals.get("yellowing", 0.0)), "#D97706"),
        ("Pale / Bleached Patches", float(visual_signals.get("pale_patches", 0.0)), "#6B7280"),
    ]
    non_zero = [(lbl, val, col) for lbl, val, col in items if val >= 0.01]
    if len(non_zero) < 2 and (not non_zero or non_zero[0][1] < 0.05):
        return None

    labels = [x[0] for x in reversed(non_zero)]
    # Normalize to a 0-100 relative visual index so users see comparative signal strength
    # without misinterpreting pixel proportions as clinical affected-area percentages.
    total = sum(x[1] for x in non_zero) or 1.0
    scores = [round((x[1] / total) * 100.0, 1) for x in reversed(non_zero)]
    colors = [x[2] for x in reversed(non_zero)]

    fig = go.Figure(
        go.Bar(
            x=scores,
            y=labels,
            orientation="h",
            marker=dict(color=colors, cornerradius=6),
            text=[f"{s:.0f} idx" for s in scores],
            textposition="auto",
            hovertemplate="<b>%{y}</b><br>Relative visual signal index: %{x:.1f}<extra></extra>",
        )
    )
    fig.update_layout(
        title=dict(
            text="Observed Visual Feature Balance (Image Cue Index)",
            font=dict(family="Playfair Display, Georgia, serif", size=14, color="#1B3D26"),
        ),
        xaxis=dict(
            title="Relative Visual Signal Index (not % crop area)",
            range=[0, 105],
            showgrid=True,
            gridcolor="rgba(27,61,38,0.08)",
        ),
        yaxis=dict(showgrid=False),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        margin=dict(l=10, r=15, t=38, b=25),
        height=230,
    )
    return fig


def plot_severity_gauge(severity_level: str) -> Optional[go.Figure]:
    """
    Render a clean qualitative severity indicator when severity can be measured.
    Returns None when severity is 'Unable to assess reliably' or undetermined.
    """
    mapping = {
        "No visible abnormalities detected": (12, "#166534", "No Visible Abnormalities"),
        "None (healthy)": (12, "#166534", "No Visible Abnormalities"),
        "Visible abnormalities detected": (36, "#4A7C59", "Visible Abnormalities"),
        "Low": (36, "#4A7C59", "Visible Abnormalities"),
        "Possible moderate damage": (62, "#D97706", "Moderate Damage"),
        "Moderate": (62, "#D97706", "Moderate Damage"),
        "Extensive visible damage": (88, "#B91C1C", "Extensive Damage"),
        "High": (88, "#B91C1C", "Extensive Damage"),
    }
    if severity_level not in mapping:
        return None

    val, bar_color, label = mapping[severity_level]
    fig = go.Figure(
        go.Indicator(
            mode="gauge",
            value=val,
            title={"text": f"Severity: {label}", "font": {"size": 14, "color": "#1B3D26"}},
            gauge={
                "axis": {"range": [0, 100], "tickvals": [13, 38, 63, 88], "ticktext": ["None", "Visible", "Moderate", "Extensive"]},
                "bar": {"color": bar_color, "thickness": 0.35},
                "bgcolor": "#F7F5EE",
                "steps": [
                    {"range": [0, 25], "color": "#ECFDF5"},
                    {"range": [25, 50], "color": "#F0FDF4"},
                    {"range": [50, 75], "color": "#FEF3C7"},
                    {"range": [75, 100], "color": "#FEE2E2"},
                ],
            },
        )
    )
    fig.update_layout(
        paper_bgcolor="#FFFFFF",
        margin=dict(l=15, r=15, t=42, b=10),
        height=210,
    )
    return fig


def plot_diagnostic_flow(flow_steps: List[Dict[str, str]]) -> Optional[go.Figure]:
    """Render a simple diagnostic flow diagram showing which stages ran for this assessment."""
    if not flow_steps:
        return None

    status_colors = {
        "Completed": "#1B3D26",
        "Applied": "#2D5A27",
        "Supported model assessment": "#1B3D26",
        "Preliminary visual assessment": "#D97706",
        "Preliminary assessment": "#D97706",
        "Outside Scope": "#D97706",
        "Low confidence": "#D97706",
        "Unable to identify reliably": "#D97706",
        "Disagreement": "#B91C1C",
        "More information needed": "#B91C1C",
        "Error": "#B91C1C",
    }

    xs = list(range(len(flow_steps)))
    ys = [1] * len(flow_steps)
    colors = [status_colors.get(step["status"], "#828479") for step in flow_steps]
    texts = [f"<b>{step['stage']}</b><br>{step['status']}" for step in flow_steps]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=ys,
            mode="lines+markers+text",
            line=dict(color="rgba(27,61,38,0.28)", width=3),
            marker=dict(size=24, color=colors, line=dict(width=2, color="#FFFFFF")),
            text=texts,
            textposition="bottom center",
            hoverinfo="text",
        )
    )
    fig.update_layout(
        title=dict(
            text="Assessment Flow Applied",
            font=dict(family="Playfair Display, Georgia, serif", size=14, color="#1B3D26"),
        ),
        xaxis=dict(visible=False, range=[-0.6, len(flow_steps) - 0.4]),
        yaxis=dict(visible=False, range=[0.35, 1.3]),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        margin=dict(l=10, r=10, t=36, b=10),
        height=175,
        showlegend=False,
    )
    return fig

