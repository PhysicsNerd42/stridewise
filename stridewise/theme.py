"""Colours and status icons shared by the charts, the SVG tiles, and the templates."""

STATUS = {"good": "#0ca30c", "warning": "#fab219", "serious": "#ec835a", "critical": "#d03b3b", "info": "#2a78d6"}
ICON = {"good": "✓", "warning": "!", "serious": "▲", "critical": "✕", "info": "→"}
ACCENT = "#3987e5"
MUTED = "#8f8e86"

# chart series colours
C = {"blue": "#2a78d6", "orange": "#eb6834", "aqua": "#1baf7a", "yellow": "#eda100",
     "magenta": "#e87ba4", "green": "#008300", "violet": "#6250d6", "red": "#e34948"}
# Daniels zones E to R, light to dark blue
RAMP = ["#b7d3f6", "#86b6ef", "#5598e7", "#2a78d6", "#1c5cab", "#104281"]
ZONE_COLORS = RAMP[:5]

SIGNAL_COLOR = {"sleep_resp": "#6250d6", "rhr": "#e34948", "sleep_hr": "#eb6834", "hrv": "#1baf7a",
                "sleep_stress": "#eda100", "sleep_spo2": "#2a78d6", "bb_max": "#008300"}

