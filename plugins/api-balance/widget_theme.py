"""Semantic colors shared by the Pillow drawing and native Tk controls."""

from PIL import ImageColor

TRANSPARENT = "#010203"
INK = "bg"
PANEL = "surface"
PANEL_2 = "field"
BORDER = "border"
TEXT = "text-primary"
MUTED = "text-secondary"
DIM = "text-tertiary"
CORAL = "accent"
ACCENT_PANEL = "accent-panel"
ON_ACCENT = "accent-fg"
MINT = "success"
GOLD = "warning"
BAD = "alert"
CHART_BASE = "chart-base"
CHART_ACTIVE = "chart-active"
CHART_OUTLINE = "chart-outline"
DISTRIBUTION_SECONDARY = "distribution-secondary"
DISTRIBUTION_TERTIARY = "distribution-tertiary"
SWITCH_KNOB = "switch-knob"
TEXTURE = "texture"
LENS = "lens"

CARD_BORDER = 0.5
PALETTES = {
    "light": {
        INK: "#F6F7F9", PANEL: "#FFFFFF", PANEL_2: "#F1F3F6", BORDER: "#E7EAEE",
        TEXT: "#1D2937", MUTED: "#4B5B6E", DIM: "#576578",
        CORAL: "#B83F25", ACCENT_PANEL: "#FBE9E3", ON_ACCENT: "#FFFFFF",
        LENS: "#315FE8",
        CHART_BASE: "#7F8C9C", CHART_ACTIVE: "#E2623F",
        BAD: "#B3261E", MINT: "#2E7D52", GOLD: "#795312", SWITCH_KNOB: "#FFFFFF",
        TEXTURE: (77, 92, 112, 12),
    },
    "dark": {
        INK: "#0F1012", PANEL: "#18191C", PANEL_2: "#202226", BORDER: "#2B2D33",
        TEXT: "#F2F5F8", MUTED: "#B0BCCA", DIM: "#94A3B4",
        CORAL: "#FF8362", ACCENT_PANEL: "#362722", ON_ACCENT: "#27150F",
        LENS: "#8BA6FF",
        CHART_BASE: "#596575", CHART_ACTIVE: "#FF9C80",
        BAD: "#FF6B6B", MINT: "#5FD39A", GOLD: "#F3CA7D", SWITCH_KNOB: "#FFFFFF",
        TEXTURE: (170, 194, 221, 12),
    },
}


def _blend(foreground, background, opacity):
    return tuple(round(front * opacity + back * (1 - opacity))
                 for front, back in zip(ImageColor.getrgb(foreground), ImageColor.getrgb(background)))


for colors in PALETTES.values():
    colors[CHART_OUTLINE] = _blend(colors[CHART_BASE], colors[INK], 0.6)
    colors[DISTRIBUTION_SECONDARY] = _blend(colors[CORAL], colors[PANEL_2], 0.6)
    colors[DISTRIBUTION_TERTIARY] = _blend(colors[CORAL], colors[PANEL_2], 0.3)
