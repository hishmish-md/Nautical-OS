-- Nautical OS — Hyprland 0.57.2+ Native Lua Configuration (Deep Space Minimal)
-- User-owned configuration: nautical-theme never overwrites this file.
-- Dynamic theme tokens are loaded safely from ~/.config/nautical/generated/hypr-theme.lua
-- with built-in Deep Space Minimal Twilight defaults so startup never fails before first-run generation.

-- Balanced Modern layout defaults (switch to Airy in 1 line: GAPS_IN = 12, GAPS_OUT = 16, ROUNDING = 16)
local GAPS_IN = 8
local GAPS_OUT = 10
local ROUNDING = 10

local home = os.getenv("HOME") or ""
local xdg_config = os.getenv("XDG_CONFIG_HOME")
if not xdg_config or xdg_config == "" then
    xdg_config = home .. "/.config"
end

-- Built-in Deep Space Minimal Twilight fallback tokens (overridden when generated hypr-theme.lua exists)
local theme = {
    name = "twilight",
    border_width = 2,
    gaps_in = GAPS_IN,
    gaps_out = GAPS_OUT,
    rounding = ROUNDING,
    blur_enabled = true,
    blur_size = 7,
    blur_passes = 3,
    active_opacity = 0.94,
    inactive_opacity = 0.85,
    animations_enabled = true,
    reduced_motion = false,
    middle_button_scroll = false,
    border_active = { colors = {"rgba(3b82f6eb)", "rgba(8ec5ffd9)"}, angle = 45 },
    border_inactive = "rgba(1e2b428c)",
    shadow = "rgba(04070d73)",
}

local theme_path = xdg_config .. "/nautical/generated/hypr-theme.lua"
local ok_theme, loaded_theme = pcall(dofile, theme_path)
if ok_theme and type(loaded_theme) == "table" then
    for k, v in pairs(loaded_theme) do
        theme[k] = v
    end
end

-- Installer-provided keyboard layout (falls back cleanly to US layout)
local ok, keyboard = pcall(dofile, "/etc/nautical/keyboard.lua")
if not ok or type(keyboard) ~= "table" then
    keyboard = { layout = "us", variant = "" }
end

local animations_active = theme.animations_enabled and (not theme.reduced_motion)

-----------------------
---- ENVIRONMENT ------
-----------------------
hl.env("XDG_CURRENT_DESKTOP", "Hyprland")
hl.env("XDG_SESSION_TYPE", "wayland")
hl.env("XDG_SESSION_DESKTOP", "Hyprland")

-- Wayland toolkit & HiDPI defaults
hl.env("GDK_BACKEND", "wayland,x11,*")
hl.env("GDK_SCALE", "1")
hl.env("QT_QPA_PLATFORM", "wayland;xcb")
hl.env("QT_QPA_PLATFORMTHEME", "qt6ct")
hl.env("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
hl.env("QT_WAYLAND_DISABLE_WINDOWDECORATION", "1")
hl.env("SDL_VIDEODRIVER", "wayland")
hl.env("CLUTTER_BACKEND", "wayland")
hl.env("MOZ_ENABLE_WAYLAND", "1")
hl.env("ELECTRON_OZONE_PLATFORM_HINT", "auto")
hl.env("OZONE_PLATFORM", "wayland")

-- Conditional NVIDIA VA-API / hardware video decode environment (BUG-02)
local function file_exists(path)
    local fh = io.open(path, "r")
    if fh then
        fh:close()
        return true
    end
    return false
end
local has_nvidia = file_exists("/dev/nvidia0") or file_exists("/sys/module/nvidia/version")
if has_nvidia and not file_exists(xdg_config .. "/nautical/disable-nvidia-vaapi") then
    hl.env("LIBVA_DRIVER_NAME", "nvidia")
    hl.env("NVD_BACKEND", "direct")
    hl.env("MOZ_DISABLE_RDD_SANDBOX", "1")
end

-- Cursor defaults
hl.env("XCURSOR_THEME", "Bibata-Modern-Ice")
hl.env("XCURSOR_SIZE", "24")
hl.env("HYPRCURSOR_THEME", "Bibata-Modern-Ice")
hl.env("HYPRCURSOR_SIZE", "24")

-----------------------
---- MONITORS ---------
-----------------------
-- Multi-monitor and HiDPI layout (POLISH-03):
-- 1) Load user-writable ~/.config/hypr/monitors.lua if it defines monitors.
-- 2) Otherwise parse ~/.config/hypr/monitors.conf written by nwg-displays.
-- 3) Fall back to automatic preferred layout only when neither defines rules.
local custom_monitors_loaded = false
local orig_hl_monitor = hl.monitor
local function tracking_monitor(spec)
    custom_monitors_loaded = true
    return orig_hl_monitor(spec)
end

local monitors_lua_path = xdg_config .. "/hypr/monitors.lua"
if file_exists(monitors_lua_path) then
    hl.monitor = tracking_monitor
    pcall(dofile, monitors_lua_path)
    hl.monitor = orig_hl_monitor
end

if not custom_monitors_loaded then
    local monitors_conf = io.open(xdg_config .. "/hypr/monitors.conf", "r")
    if monitors_conf then
        for line in monitors_conf:lines() do
            local body = line:match("^%s*monitor%s*=%s*(.-)%s*$")
            if body and body ~= "" and not line:match("^%s*#") then
                local parts = {}
                for field in (body .. ","):gmatch("([^,]*),") do
                    table.insert(parts, field:match("^%s*(.-)%s*$"))
                end
                if parts[1] ~= "" then
                    if #parts >= 2 and (parts[2] == "disable" or parts[2] == "disabled") then
                        custom_monitors_loaded = true
                        orig_hl_monitor({
                            output = parts[1],
                            disabled = true,
                        })
                    elseif #parts >= 4 then
                        local raw_scale = parts[4] ~= "" and parts[4] or "auto"
                        local spec = {
                            output = parts[1],
                            mode = parts[2] ~= "" and parts[2] or "preferred",
                            position = parts[3] ~= "" and parts[3] or "auto",
                            scale = (raw_scale ~= "auto" and tonumber(raw_scale)) or raw_scale,
                        }
                        for i = 5, #parts - 1, 2 do
                            local key = parts[i]
                            local val = parts[i + 1]
                            if key == "transform" or key == "vrr" or key == "bitdepth" then
                                spec[key] = tonumber(val) or val
                            elseif key == "mirror" or key == "cm" then
                                spec[key] = val
                            end
                        end
                        custom_monitors_loaded = true
                        orig_hl_monitor(spec)
                    end
                end
            end
        end
        monitors_conf:close()
    end
end

if not custom_monitors_loaded then
    orig_hl_monitor({
        output = "",
        mode = "preferred",
        position = "auto",
        scale = "auto",
    })
end

-----------------------
---- CORE CONFIG ------
-----------------------
hl.config({
    general = {
        border_size = theme.border_width,
        gaps_in = GAPS_IN,
        gaps_out = GAPS_OUT,
        ["col.active_border"] = theme.border_active,
        ["col.inactive_border"] = theme.border_inactive,
        layout = "dwindle",
        resize_on_border = true,
        extend_border_grab_area = 12,
        allow_tearing = false,
    },

    decoration = {
        rounding = ROUNDING,
        rounding_power = 2,
        active_opacity = theme.active_opacity,
        inactive_opacity = theme.inactive_opacity,
        fullscreen_opacity = 1.00,
        dim_inactive = false,
        blur = {
            enabled = theme.blur_enabled,
            size = theme.blur_size,
            passes = theme.blur_passes,
            new_optimizations = true,
            ignore_opacity = true,
            xray = false,
            vibrancy = 0.20,
            noise = 0.010,
            contrast = 0.96,
            brightness = 0.98,
        },
        shadow = {
            enabled = true,
            range = 20,
            render_power = 3,
            offset = "0 6",
            color = theme.shadow,
        },
    },

    input = {
        kb_layout = keyboard.layout or "us",
        kb_variant = keyboard.variant or "",
        kb_model = keyboard.model or "",
        kb_options = keyboard.options or "",
        kb_rules = keyboard.rules or "",
        follow_mouse = 1,
        sensitivity = 0,
        accel_profile = "flat",
        repeat_rate = 35,
        repeat_delay = 240,
        scroll_method = theme.middle_button_scroll and "on_button_down" or nil,
        scroll_button = theme.middle_button_scroll and 274 or nil,
        touchpad = {
            natural_scroll = true,
            tap_to_click = true,
            drag_lock = false,
            disable_while_typing = true,
            scroll_factor = 0.85,
        },
    },

    dwindle = {
        preserve_split = true,
        smart_split = false,
        force_split = 2,
    },

    master = {
        new_status = "master",
        mfact = 0.55,
    },

    misc = {
        force_default_wallpaper = 0,
        disable_hyprland_logo = true,
        disable_splash_rendering = true,
        mouse_move_enables_dpms = true,
        key_press_enables_dpms = true,
        vrr = 1,
        enable_swallow = false,
        focus_on_activate = true,
    },

    -- NVIDIA-friendly cursor setting: 2 auto-disables hardware cursors on NVIDIA only
    cursor = {
        no_hardware_cursors = 2,
    },

    xwayland = {
        force_zero_scaling = true,
    },

    animations = {
        enabled = animations_active,
    },
})

-----------------------
---- ANIMATIONS -------
-----------------------
-- Snappy zero-bounce curves (strictly y <= 1.0, zero overshoot)
hl.curve("seaBreeze", {
    type = "bezier",
    points = { { 0.18, 1.0 }, { 0.32, 1.0 } },
})

hl.curve("tideOut", {
    type = "bezier",
    points = { { 0.16, 1.0 }, { 0.30, 1.0 } },
})

hl.curve("calmSnap", {
    type = "bezier",
    points = { { 0.25, 0.92 }, { 0.35, 1.0 } },
})

hl.animation({ leaf = "windows", enabled = true, speed = 3.5, bezier = "seaBreeze", style = "popin 90%" })
hl.animation({ leaf = "windowsOut", enabled = true, speed = 3.0, bezier = "tideOut", style = "popin 92%" })
hl.animation({ leaf = "border", enabled = true, speed = 4.0, bezier = "calmSnap" })
hl.animation({ leaf = "borderangle", enabled = true, speed = 24, bezier = "calmSnap", style = "once" })
hl.animation({ leaf = "fade", enabled = true, speed = 3.0, bezier = "calmSnap" })
hl.animation({ leaf = "workspaces", enabled = true, speed = 3.5, bezier = "seaBreeze", style = "slide" })
hl.animation({ leaf = "specialWorkspace", enabled = true, speed = 3.5, bezier = "seaBreeze", style = "slidevert" })
hl.animation({ leaf = "layers", enabled = true, speed = 2.8, bezier = "tideOut", style = "fade" })

-----------------------
---- LAYER RULES ------
-----------------------
for _, ns in ipairs({
    "waybar",
    "swaync-control-center",
    "swaync-notification-window",
    "launcher",
}) do
    hl.layer_rule({
        name = "nautical-blur-" .. ns,
        match = { namespace = "^" .. ns .. "$" },
        blur = theme.blur_enabled,
        ignore_alpha = 0.0,
    })
end

-----------------------
---- WINDOW RULES -----
-----------------------
-- Nautical GTK App IDs:
--   org.nautical.Sidebar   -> floating, edge-right margin 12, width 408, height 90%
--   org.nautical.Float     -> floating, centered, 610x460
--   org.nautical.Assistant -> normal tiled window (intentionally no float override)

hl.window_rule({
    name = "nautical-sidebar",
    match = { class = "^org\\.nautical\\.Sidebar$" },
    float = true,
    pin = true,
    size = "408 90%",
    move = { "(monitor_w - window_w) - 12", "(monitor_h - window_h) * 0.5" },
    opacity = "1.0 override 0.98 override",
})

hl.window_rule({
    name = "nautical-float",
    match = { class = "^org\\.nautical\\.Float$" },
    float = true,
    center = true,
    size = "610 460",
    opacity = "1.0 override 0.98 override",
})

hl.window_rule({
    name = "nautical-settings",
    match = { class = "^org\\.nautical\\.Settings$" },
    float = true,
    center = true,
    -- The GTK window uses the current monitor's available work area.
})

-- Keep the complete display editor above the floating Control Center.
-- A tiled half-screen at 1280x800 clips its Apply button.
hl.window_rule({
    name = "nautical-displays",
    match = { class = "^nwg-displays$" },
    float = true,
    center = true,
    size = "94% 88%",
})

-- Standard utility dialogs
hl.window_rule({
    name = "pavucontrol-float",
    match = { class = "^(org\\.pulseaudio\\.pavucontrol|pavucontrol)$" },
    float = true,
    center = true,
})

hl.window_rule({
    name = "utility-dialogs-float",
    match = { class = "^(nm-connection-editor|blueman-manager|qt6ct|xdg-desktop-portal-gtk)$" },
    float = true,
    center = true,
})

hl.window_rule({
    name = "thunar-dialogs-float",
    match = { class = "^thunar$", title = "^(File Operation Progress|Rename .*)$" },
    float = true,
    center = true,
})

hl.window_rule({
    name = "suppress-maximize",
    match = { class = ".*" },
    suppress_event = "maximize",
})

-----------------------
---- KEYBINDINGS ------
-----------------------
local mod = "SUPER"

-- Core applications
hl.bind(mod .. " + Return", hl.dsp.exec_cmd("kitty"))
hl.bind("CTRL + ALT + T", hl.dsp.exec_cmd("kitty"))
hl.bind(mod .. " + Space", hl.dsp.exec_cmd("fuzzel"))
hl.bind(mod .. " + D", hl.dsp.exec_cmd("fuzzel"))
hl.bind(mod .. " + E", hl.dsp.exec_cmd("thunar"))
-- Request a normal close so applications can prompt to save pending changes.
hl.bind(mod .. " + C", hl.dsp.window.close())
hl.bind(mod .. " + L", hl.dsp.exec_cmd("hyprlock"))
hl.bind(mod .. " + Escape", hl.dsp.exec_cmd("nautical-power-menu"))
hl.bind(mod .. " + Slash", hl.dsp.exec_cmd("nautical-shortcuts"))
hl.bind(mod .. " + F1", hl.dsp.exec_cmd("nautical-shortcuts"))

-- Desktop utilities
hl.bind(mod .. " + N", hl.dsp.exec_cmd("swaync-client -t -sw"))
hl.bind(mod .. " + V", hl.dsp.exec_cmd("nautical-clipboard"))
hl.bind(mod .. " + T", hl.dsp.exec_cmd("nautical-theme toggle"))

-- Nautical Control Center & UI integration (graceful when optional binaries are absent)
hl.bind(mod .. " + Comma", hl.dsp.exec_cmd("nautical-settings"))
hl.bind(mod .. " + A", hl.dsp.exec_cmd("nautical-launch-ui"))
hl.bind(mod .. " + S", hl.dsp.exec_cmd("nautical-launch-ui --sidebar"))
hl.bind(mod .. " + SHIFT + Space", hl.dsp.exec_cmd("nautical-launch-ui --float"))
hl.bind(mod .. " + SHIFT + Comma", hl.dsp.exec_cmd("nautical-launch-ui --settings"))
hl.bind(mod .. " + SHIFT + D", hl.dsp.exec_cmd("nautical-launch-ui --diagnostics"))
hl.bind(mod .. " + SHIFT + A", hl.dsp.exec_cmd("nautical-launch-ui --voice"))

-- Screenshots
hl.bind(mod .. " + SHIFT + S", hl.dsp.exec_cmd("nautical-screenshot region"))
hl.bind("Print", hl.dsp.exec_cmd("nautical-screenshot region"))
hl.bind("SHIFT + Print", hl.dsp.exec_cmd("nautical-screenshot screen"))
hl.bind(mod .. " + Print", hl.dsp.exec_cmd("nautical-screenshot window"))

-- Window state & tiling
hl.bind(mod .. " + F", hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" }))
hl.bind(mod .. " + SHIFT + F", hl.dsp.window.float({ action = "toggle" }))
hl.bind(mod .. " + P", hl.dsp.window.pseudo({ action = "toggle" }))
hl.bind(mod .. " + B", hl.dsp.layout("togglesplit"))

-- Focus navigation (Arrows + Alt+HJKL)
hl.bind(mod .. " + Left", hl.dsp.focus({ direction = "left" }))
hl.bind(mod .. " + Right", hl.dsp.focus({ direction = "right" }))
hl.bind(mod .. " + Up", hl.dsp.focus({ direction = "up" }))
hl.bind(mod .. " + Down", hl.dsp.focus({ direction = "down" }))

hl.bind(mod .. " + ALT + H", hl.dsp.focus({ direction = "left" }))
hl.bind(mod .. " + ALT + L", hl.dsp.focus({ direction = "right" }))
hl.bind(mod .. " + ALT + K", hl.dsp.focus({ direction = "up" }))
hl.bind(mod .. " + ALT + J", hl.dsp.focus({ direction = "down" }))

-- Move windows
hl.bind(mod .. " + SHIFT + Left", hl.dsp.window.move({ direction = "left" }))
hl.bind(mod .. " + SHIFT + Right", hl.dsp.window.move({ direction = "right" }))
hl.bind(mod .. " + SHIFT + Up", hl.dsp.window.move({ direction = "up" }))
hl.bind(mod .. " + SHIFT + Down", hl.dsp.window.move({ direction = "down" }))

-- Resize windows (repeating)
hl.bind(mod .. " + CTRL + Left", hl.dsp.window.resize({ x = -40, y = 0, relative = true }), { repeating = true })
hl.bind(mod .. " + CTRL + Right", hl.dsp.window.resize({ x = 40, y = 0, relative = true }), { repeating = true })
hl.bind(mod .. " + CTRL + Up", hl.dsp.window.resize({ x = 0, y = -40, relative = true }), { repeating = true })
hl.bind(mod .. " + CTRL + Down", hl.dsp.window.resize({ x = 0, y = 40, relative = true }), { repeating = true })

-- Workspaces 1-9
for i = 1, 9 do
    hl.bind(mod .. " + " .. i, hl.dsp.focus({ workspace = i }))
    hl.bind(mod .. " + SHIFT + " .. i, hl.dsp.window.move({ workspace = i }))
end

-- Workspace cycling & scratchpad
hl.bind(mod .. " + Tab", hl.dsp.focus({ workspace = "e+1" }))
hl.bind(mod .. " + SHIFT + Tab", hl.dsp.focus({ workspace = "e-1" }))
hl.bind(mod .. " + mouse_down", hl.dsp.focus({ workspace = "e+1" }))
hl.bind(mod .. " + mouse_up", hl.dsp.focus({ workspace = "e-1" }))
hl.bind(mod .. " + Grave", hl.dsp.workspace.toggle_special("scratchpad"))
hl.bind(mod .. " + SHIFT + Grave", hl.dsp.window.move({ workspace = "special:scratchpad" }))

-- Mouse drag / resize
hl.bind(mod .. " + mouse:272", hl.dsp.window.drag(), { mouse = true })
hl.bind(mod .. " + mouse:273", hl.dsp.window.resize(), { mouse = true })

-- Media, volume (PipeWire wpctl), brightness, and lock
hl.bind(
    "XF86AudioRaiseVolume",
    hl.dsp.exec_cmd("wpctl set-volume -l 1.25 @DEFAULT_AUDIO_SINK@ 5%+"),
    { locked = true, repeating = true }
)
hl.bind(
    "XF86AudioLowerVolume",
    hl.dsp.exec_cmd("wpctl set-volume -l 1.25 @DEFAULT_AUDIO_SINK@ 5%-"),
    { locked = true, repeating = true }
)
hl.bind("XF86AudioMute", hl.dsp.exec_cmd("wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"), { locked = true })
hl.bind("XF86AudioMicMute", hl.dsp.exec_cmd("wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle && pkill -RTMIN+9 waybar || true"), { locked = true })

hl.bind("XF86MonBrightnessUp", hl.dsp.exec_cmd("brightnessctl set 5%+"), { locked = true, repeating = true })
hl.bind("XF86MonBrightnessDown", hl.dsp.exec_cmd("brightnessctl set 5%-"), { locked = true, repeating = true })

hl.bind("XF86AudioPlay", hl.dsp.exec_cmd("playerctl play-pause"), { locked = true })
hl.bind("XF86AudioNext", hl.dsp.exec_cmd("playerctl next"), { locked = true })
hl.bind("XF86AudioPrev", hl.dsp.exec_cmd("playerctl previous"), { locked = true })
hl.bind("XF86ScreenSaver", hl.dsp.exec_cmd("hyprlock"), { locked = true })

-----------------------
---- AUTOSTART --------
-----------------------
hl.on("hyprland.start", function()
    -- Publish Wayland/NVIDIA env vars and run first-boot init synchronously before
    -- launching systemd user services (swaync.service requires ConditionEnvironment=WAYLAND_DISPLAY
    -- and exclusively owns org.freedesktop.Notifications).
    hl.exec_cmd(table.concat({
        "dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE XDG_SESSION_DESKTOP HYPRLAND_INSTANCE_SIGNATURE QT_QPA_PLATFORM MOZ_ENABLE_WAYLAND LIBVA_DRIVER_NAME NVD_BACKEND MOZ_DISABLE_RDD_SANDBOX",
        "systemctl --user import-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE XDG_SESSION_DESKTOP HYPRLAND_INSTANCE_SIGNATURE QT_QPA_PLATFORM MOZ_ENABLE_WAYLAND LIBVA_DRIVER_NAME NVD_BACKEND MOZ_DISABLE_RDD_SANDBOX",
        "nautical-session-init",
        -- A software-rendered guest can start hyprpolkitagent but fail to draw
        -- its authentication prompt. Select a single agent before any request.
        "if systemd-detect-virt --vm --quiet; then systemctl --user start --no-block nautical-vm-polkit.service; else systemctl --user start --no-block hyprpolkitagent.service; fi",
        "systemctl --user start --no-block swaync.service",
        "( (if grep -qwF 'nautical.snapshot=1' /proc/cmdline; then notify-send -u critical 'Temporary recovery session' 'System changes disappear on reboot. Home files persist. Restart to return to your installed system.'; fi) & )",
        "(waybar >/dev/null 2>&1 &)",
        "(hypridle >/dev/null 2>&1 &)",
        "(nautical-clipboard-service sync >/dev/null 2>&1 &)",
        "(nautical-launch-ui --welcome-once >/dev/null 2>&1 &)",
    }, "; "))
end)

-- User-writable local overrides (BUG-03)
pcall(dofile, xdg_config .. "/hypr/user.lua")
