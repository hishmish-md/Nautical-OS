-- nautical-managed: true
-- Default pre-seeded Light theme table for Hyprland 0.57.2+ hyprland.lua

return {
    name = "light",
    border_width = 2,
    gaps_in = 6,
    gaps_out = 12,
    rounding = 12,
    blur_enabled = true,
    blur_size = 7,
    blur_passes = 3,
    active_opacity = 0.96,
    inactive_opacity = 0.90,
    animations_enabled = true,
    reduced_motion = false,
    border_active = { colors = {"rgba(2563ebeb)", "rgba(0ea5e9d9)"}, angle = 45 },
    border_inactive = "rgba(cbd5e18c)",
    shadow = "rgba(0f172a29)",
    wallpaper = "~/.cache/nautical/wallpaper-light.png",
}
