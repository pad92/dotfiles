local tk = require("include.toolkit").load()

local uwsm = "uwsm app -- "
local font_name = tk.font_family or "DejaVu Sans"
local font_size = tk.font_size or 10
local cursor_theme = os.getenv("XCURSOR_THEME") or "Adwaita"
local cursor_size = tonumber(os.getenv("XCURSOR_SIZE")) or 24

-- Shell command that sets the cursor zoom to the jq expression applied to the
-- current zoom factor.
local function zoom_cmd(jq_expr)
  return "hyprctl eval \"hl.config({cursor={zoom_factor=$(hyprctl getoption cursor:zoom_factor -j | jq '"
    .. jq_expr
    .. "')}})\""
end

local config = {
  mainMod = "SUPER",

  apps = {
    term = uwsm .. (os.getenv("TERMINAL") or "alacritty"),
    editor = uwsm .. "vscodium",
    file = uwsm .. "luciole",
    browser = uwsm .. (os.getenv("BROWSER") or "firefox"),
    password_manager = uwsm .. "proton-pass",
    -- A second press closes the menu; another open rofi menu is closed first.
    -- Applications start through UWSM like the other launchers here, terminal
    -- ones (Terminal=true) in the default terminal (uwsm app -T).
    menu = "~/.bin/rofi-toggle.sh '^rofi -show drun ' rofi -show drun -theme ~/.config/rofi/launcher.rasi"
      .. " -run-command 'uwsm app -- {cmd}' -run-shell-command 'uwsm app -T -- {cmd}'",
  },

  visuals = {
    gaps_in = 2,
    gaps_out = 2,
    rounding = tk.rounding_large or 10,
    rounding_power = 2.5,
    border_size = 2,
    font = font_name,
    font_size = font_size + 2,
    cursor_theme = cursor_theme,
    cursor_size = cursor_size,
    blur = {
      enabled = true,
      size = 6,
      passes = 1,
      new_optimizations = true,
      ignore_opacity = false,
      xray = false,
    },
    shadow = {
      enabled = true,
      range = 12,
      offset = { 0, 2 },
      render_power = 3,
    },
  },

  layout = {
    active_layout = "dwindle",
    resize_on_border = true,
    dwindle = {
      preserve_split = true,
      smart_split = false,
      smart_resizing = false,
    },
  },

  input = {
    kb_layout = "us",
    kb_variant = "intl",
    follow_mouse = 1,
    numlock_by_default = true,
    sensitivity = 0,
    touchpad = {
      natural_scroll = false,
      tap_to_click = true,
      disable_while_typing = true,
      scroll_factor = 0.5,
      tap_and_drag = true,
      drag_lock = 0,
    },
    cursor = {
      no_hardware_cursors = false,
      enable_hyprcursor = true,
    },
    gestures = {
      workspace_swipe_distance = 500,
      workspace_swipe_invert = true,
      workspace_swipe_min_speed_to_force = 30,
      workspace_swipe_cancel_ratio = 0.5,
      workspace_swipe_create_new = true,
      workspace_swipe_forever = true,
    },
    device_overrides = {},
  },

  colors = {
    accent = tk.accent or "#83a598",
    background = tk.background or "#1d2021",
    foreground = tk.text or "#ebdbb2",
    active_border = tk.accent and (tk.accent .. "cc") or "#83a598cc",
    inactive_border = tk.alternate_base and (tk.alternate_base .. "cc") or "#928374cc",
    shadow = tk.background and (tk.background .. "20") or "#1d202120",
  },

  utils = {
    screenshot = 'grim -g "$(slurp -d)" - | swappy -f -',
    -- Toggles: the same binding starts and stops the recording.
    record_screen = "~/.bin/hypr-record.sh screen",
    record_window = "~/.bin/hypr-record.sh window",
    lock = "~/.bin/hyprlock-guard.sh hyprlock --quiet -c ~/.config/hypr/hyprlock.conf",
    -- wlogout fills its 3x2 grid column by column: lock, logout and reboot on
    -- the top row. The margins keep it centered instead of full screen.
    logout = "pkill -x wlogout || wlogout -p layer-shell -b 3 -T 280 -B 280 -L 360 -R 360",
    vol_mute = "swayosd-client --output-volume mute-toggle",
    mic_mute = "swayosd-client --input-volume mute-toggle",
    vol_up = "swayosd-client --output-volume raise",
    vol_down = "swayosd-client --output-volume lower",
    media_play_pause = "playerctl play-pause",
    media_next = "playerctl next",
    media_prev = "playerctl previous",
    bright_up = "swayosd-client --brightness raise",
    bright_down = "swayosd-client --brightness lower",
    caps_lock = "swayosd-client --caps-lock",
    wallpaper = "~/.bin/awww.sh",
    keybinds = "~/.bin/hypr-keybinds.sh",
    -- Critical notifications never expire, so they need a keyboard dismissal.
    -- The script dismisses the newest last, so a restore brings it back.
    notification_dismiss = "~/.bin/mako-dismiss-all.sh",
    notification_restore = "makoctl restore",
    -- Rofi's dmenu mode shows images as thumbnails.
    clipboard = "~/.bin/cliphist-rofi.sh",
    -- Lua parser disables `hyprctl keyword`, so push zoom via `hyprctl eval` + hl.config (partial merge).
    zoom_in = zoom_cmd(".float * 1.3"),
    zoom_out = zoom_cmd("if .float / 1.3 < 1 then 1 else .float / 1.3 end"),
    zoom_reset = 'hyprctl eval "hl.config({cursor={zoom_factor=1}})"',
  },

  notifications = {
    duration = 3000,
    font_size = font_size + 2,
  },

  autostart = {},

  theme = {
    { key = "org.gnome.desktop.interface icon-theme", value = "'" .. (tk.icon_theme or "Papirus-Dark") .. "'" },
    { key = "org.gnome.desktop.interface gtk-theme", value = "'" .. (tk.gtk_theme or "Materia-dark-compact") .. "'" },
    { key = "org.gnome.desktop.interface color-scheme", value = "'prefer-dark'" },
    { key = "org.gnome.desktop.interface cursor-theme", value = "'" .. cursor_theme .. "'" },
    { key = "org.gnome.desktop.interface cursor-size", value = tostring(cursor_size) },
    { key = "org.gnome.desktop.interface font-antialiasing", value = "'rgba'" },
    { key = "org.gnome.desktop.interface font-hinting", value = "'full'" },
    {
      key = "org.gnome.desktop.interface monospace-font-name",
      value = "'"
        .. (tk.font_family_monospace or "JetBrainsMono Nerd Font")
        .. " "
        .. (tk.small_font_size or 10)
        .. "'",
    },
    { key = "org.gnome.desktop.interface font-name", value = "'" .. font_name .. " " .. font_size .. "'" },
    { key = "org.gnome.desktop.interface document-font-name", value = "'" .. font_name .. " " .. font_size .. "'" },
  },
}

return config
