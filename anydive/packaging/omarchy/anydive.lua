o.bind("SUPER + ALT + O", "Open AnyDive", "anydive")
o.bind("SUPER + ALT + ESCAPE", "Stop AnyDive", "anydive --stop")

hl.window_rule({
    name = "anydive-bar",
    match = { title = "^AnyDive$" },
    float = true,
    pin = true,
    move = { "monitor_w * 0.5 - window_w * 0.5", 40 },
})
hl.window_rule({
    name = "anydive-annotations",
    match = { title = "^AnyDive Overlay$" },
    float = true,
    no_focus = true,
    no_initial_focus = true,
    move = { 0, 0 },
    size = { "monitor_w", "monitor_h" },
})
