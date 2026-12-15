"""Nautical Settings palettes. Keep GTK rules local to the settings window."""

from string import Template

LIGHT = {
    "base": "#f5f8fc", "surface": "#ffffff", "edge": "#dce6f1", "focus": "#345f99",
    "ink": "#192d48", "muted": "#536882", "hover": "#edf3fb", "tint": "#e3edf9",
    "badge": "#345f99", "contrast": "#ffffff", "danger": "#a63937", "danger_bg": "#fcece9",
    "track": "#9aaec4", "knob": "#ffffff", "off": "#627991",
}

TWILIGHT = {
    "base": "#0e1c30", "surface": "#152a43", "edge": "#315070", "focus": "#a7c8fb",
    "ink": "#edf4ff", "muted": "#b1c5de", "hover": "#203956", "tint": "#234369",
    "badge": "#a7c8fb", "contrast": "#0c2038", "danger": "#ffbeae", "danger_bg": "#483341",
    "track": "#526e8c", "knob": "#f4f8ff", "off": "#9fb6d1",
}

RULES = Template("""
window.nautical-settings {
    background: $base;
    color: $ink;
    font: 14px "Inter", "Adwaita Sans", "Cantarell", sans-serif;
    border-color: $edge;
    box-shadow: 0 0 0 1px $edge;
}
.nautical-settings headerbar {
    min-height: 46px;
    padding: 0 9px;
    background: $surface;
    color: $ink;
    border-bottom: 1px solid $edge;
    box-shadow: none;
}
.nautical-settings headerbar windowcontrols button {
    min-width: 18px; min-height: 18px;
    background: transparent; border: none; box-shadow: none; padding: 0;
}
.nautical-settings headerbar windowcontrols button:hover { background: $hover; }
.nautical-settings button {
    min-height: 19px; min-width: 18px;
    padding: 7px 12px;
    background: $surface; color: $ink; border: 1px solid $edge;
    border-radius: 10px; box-shadow: none; text-shadow: none;
    font-weight: 550;
}
.nautical-settings button:hover {background: $hover; border-color: $focus;}
.nautical-settings button:checked {background: $tint; color: $focus; border-color: $focus; font-weight: 650;}
.nautical-settings button:disabled {background: $base; color: $off; border-color: $edge; opacity: 1;}
.nautical-settings button:focus-visible, .nautical-settings switch:focus-visible,
.nautical-settings entry.search:focus-within, .nautical-settings searchentry:focus-within,
.nautical-settings spinbutton:focus-within {
    outline: 2px solid $focus; outline-offset: 2px;
}
.nautical-settings button.flat {background: transparent; border-color: transparent; color: $muted;}
.nautical-settings button.flat:hover {background: $hover; color: $ink;}
.nautical-settings button.compact {padding: 6px 9px;}
.nautical-settings button.clear-history {color: $danger;}
.nautical-settings button.clear-history:hover {background: $danger_bg; border-color: $danger;}
.nautical-settings button.clear-history:disabled {color: $off;}
.nautical-settings .sidebar {background: $surface; border-right: 1px solid $edge; padding: 14px 12px;}
.nautical-settings .sidebar button {
    padding: 10px; color: $ink; background: transparent; border-color: transparent; font-weight: 480;
}
.nautical-settings .sidebar button image {color: $muted;}
.nautical-settings .sidebar button:hover {background: $hover;}
.nautical-settings .sidebar button:checked {background: $tint; color: $badge; font-weight: 650;}
.nautical-settings .sidebar button:checked image {color: $badge;}
.nautical-settings .section {font-size: 11px; font-weight: 700; letter-spacing: 1.1px; color: $muted; margin: 12px 10px 4px;}
.nautical-settings .session {font-size: 13px; color: $muted; margin: 8px 7px;}
.nautical-settings expander title {color: $muted; font-size: 13px; font-weight: 560;}
.nautical-settings .title {font-size: 25px; font-weight: 720; letter-spacing: -0.65px; color: $ink;}
.nautical-settings .heading {font-size: 16px; font-weight: 665; color: $ink;}
.nautical-settings .bold {font-size: 14px; font-weight: 610; color: $ink;}
.nautical-settings .muted {font-size: 13px; font-weight: 430; color: $muted;}
.nautical-settings .notice {font-size: 13px; font-weight: 505; color: $ink; background: $tint; padding: 10px 16px;}
.nautical-settings .notice.problem {color: $danger; background: $danger_bg;}
.nautical-settings .card {
    padding: 16px 17px; border-radius: 15px; background: $surface;
    color: $ink; border: 1px solid $edge; box-shadow: 0 2px 5px rgba(20,43,76,0.025);
}
.nautical-settings separator {min-height: 1px; background: $edge; border: none;}
.nautical-settings .badge {background: $tint; color: $badge; border-radius: 9px; padding: 7px;}
.nautical-settings .summary {color: $muted; background: $hover; border-radius: 10px; padding: 11px; font-size: 13px;}
.nautical-settings .keycap {
    color: $badge; background: $tint; border-radius: 7px; padding: 6px 9px; font-size: 12px;
    font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; font-weight: 600;
}
.nautical-settings .theme-choice {padding: 10px;}
.nautical-settings .theme-choice .swatch {min-width: 25px; min-height: 25px; border-radius: 8px;}
.nautical-settings .theme-choice .light {
    background: linear-gradient(to bottom, #4886ce, #f9d5c9 65%, #6896b9 66%, #31588f);
}
.nautical-settings .theme-choice .twilight {
    background: linear-gradient(to bottom, #112442, #827ba8 65%, #425782 66%, #1a3256);
}
.nautical-settings switch {background: $track; border: 1px solid transparent; box-shadow: none; color: $contrast;}
.nautical-settings switch:checked {background: $focus; color: $contrast;}
.nautical-settings switch slider {background: $knob; border: none; box-shadow: 0 1px 3px rgba(0,0,0,0.1);}
.nautical-settings switch:disabled {opacity: 0.45;}
.nautical-settings entry.search, .nautical-settings searchentry {
    background: $surface; color: $ink; caret-color: $ink; border: 1px solid $edge;
    min-height: 37px; border-radius: 10px; padding: 1px 10px; box-shadow: none;
}
.nautical-settings entry.search text, .nautical-settings entry.search image,
.nautical-settings searchentry text, .nautical-settings searchentry image {color: $ink;}
.nautical-settings entry.search placeholder, .nautical-settings searchentry placeholder {color: $muted;}
.nautical-settings entry.search selection, .nautical-settings searchentry selection {background: $focus; color: $contrast;}
.nautical-settings spinbutton {
    background: $surface; color: $ink; border: 1px solid $edge;
    border-radius: 10px; min-height: 32px; box-shadow: none;
}
.nautical-settings spinbutton text {color: $ink; caret-color: $ink; padding: 2px 6px;}
.nautical-settings spinbutton button {
    background: transparent; border: none; border-radius: 8px;
    padding: 4px 7px; min-width: 24px; color: $ink;
}
.nautical-settings spinbutton button:hover {background: $hover; color: $focus;}
.nautical-settings spinbutton:disabled {background: $base; color: $off; opacity: 0.6;}
.nautical-settings .time-sep {font-size: 15px; font-weight: 700; color: $muted; padding: 0 2px;}
.nautical-settings scrollbar {background: $base;}
.nautical-settings scrollbar slider {background: $muted;}
""")


def stylesheet(theme: str, reduced_motion: bool) -> str:
    text = RULES.substitute(TWILIGHT if theme == "twilight" else LIGHT)
    if reduced_motion:
        text += ".nautical-settings * {animation-duration: 0s; transition-duration: 0s;}"
    return text
