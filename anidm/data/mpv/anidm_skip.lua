-- Ani-dm Intro / Outro Skipper for mpv
-- Supports embedded MP4 chapters ("Intro"/"Opening"/"OP", "Outro"/"Ending"/"ED")
-- and explicit timestamps passed via --script-opts=anidm_skip-intro=START-END,...
--
-- Modes (via --script-opts=anidm_skip-mode=prompt|auto|off):
--   prompt (default): Shows a clickable + [Tab] on-screen "Skip Intro" / "Skip Outro" pill.
--   auto: Automatically seeks past the intro/outro once when entered.
--   off: Disabled.

local mp = require("mp")
local options = require("mp.options")

local opts = {
    mode = "prompt",
    intro = "",
    outro = "",
}
options.read_options(opts, "anidm_skip")

local segments = {}
local active_seg = nil
local skipped_ids = {}
local hover_pill = false
local click_bound = false
local overlay = mp.create_osd_overlay("ass-events")

local function parse_span(raw, seg_type, label)
    if not raw or raw == "" then
        return nil
    end
    local s, e = raw:match("^%s*([%d%.]+)%s*%-%s*([%d%.]+)%s*$")
    s, e = tonumber(s), tonumber(e)
    if s and e and e > s + 5 then
        return {
            id = seg_type .. ":" .. math.floor(s) .. "-" .. math.floor(e),
            kind = seg_type,
            label = label,
            start_time = s,
            end_time = e,
        }
    end
    return nil
end

local function classify_chapter(title)
    if not title then
        return nil, nil
    end
    local t = title:lower():gsub("^%s+", ""):gsub("%s+$", "")
    if t == "intro" or t == "opening" or t == "op"
        or t:match("^intro[%s%-%:%d]") or t:match("^opening[%s%-%:%d]") or t:match("^op[%s%-%:%d]") then
        return "intro", "Skip Intro"
    end
    if t == "outro" or t == "ending" or t == "ed" or t == "credits"
        or t:match("^outro[%s%-%:%d]") or t:match("^ending[%s%-%:%d]") or t:match("^ed[%s%-%:%d]") then
        return "outro", "Skip Outro"
    end
    return nil, nil
end

local function rebuild_segments()
    segments = {}
    local seen = {}

    local opt_intro = parse_span(opts.intro, "intro", "Skip Intro")
    if opt_intro then
        table.insert(segments, opt_intro)
        seen["intro"] = true
    end
    local opt_outro = parse_span(opts.outro, "outro", "Skip Outro")
    if opt_outro then
        table.insert(segments, opt_outro)
        seen["outro"] = true
    end

    local chapters = mp.get_property_native("chapter-list") or {}
    local duration = mp.get_property_number("duration") or 0
    for i, ch in ipairs(chapters) do
        local kind, label = classify_chapter(ch.title)
        if kind and not seen[kind] then
            local start_t = tonumber(ch.time) or 0
            local end_t = nil
            if chapters[i + 1] and chapters[i + 1].time then
                end_t = tonumber(chapters[i + 1].time)
            elseif duration > start_t then
                end_t = duration
            end
            if end_t and end_t > start_t + 5 then
                table.insert(segments, {
                    id = kind .. ":" .. math.floor(start_t) .. "-" .. math.floor(end_t),
                    kind = kind,
                    label = label,
                    start_time = start_t,
                    end_time = end_t,
                })
                seen[kind] = true
            end
        end
    end
end

local function set_click_bound(enable)
    if enable and not click_bound then
        mp.add_forced_key_binding("MBTN_LEFT", "anidm-skip-click", function()
            if active_seg then
                local target = active_seg.end_time
                local msg = active_seg.kind == "intro" and "Skipped Intro" or "Skipped Outro"
                skipped_ids[active_seg.id] = true
                active_seg = nil
                hover_pill = false
                set_click_bound(false)
                overlay.data = ""
                overlay:update()
                mp.set_property_number("time-pos", target)
                mp.osd_message(msg, 1.8)
            end
        end)
        click_bound = true
    elseif not enable and click_bound then
        mp.remove_key_binding("anidm-skip-click")
        click_bound = false
    end
end

local function hide_pill()
    hover_pill = false
    set_click_bound(false)
    overlay.data = ""
    overlay:update()
end

local function draw_pill(label, highlighted)
    local bg = highlighted and "&H2563EB&" or "&H1B1E2B&"
    local border = highlighted and "&H93C5FD&" or "&H5A8DEE&"
    -- Drawn as a crisp rounded-looking pill in bottom-right above mpv OSC
    local ass = string.format(
        "{\\an7\\pos(1010,565)\\p1\\bord1.5\\shad0\\1c%s\\3c%s\\1a&H18&\\3a&H28&}"
        .. "m 14 0 l 226 0 b 234 0 240 6 240 14 l 240 34 b 240 42 234 48 226 48 "
        .. "l 14 48 b 6 48 0 42 0 34 l 0 14 b 0 6 6 0 14 0{\\p0}\n"
        .. "{\\an5\\pos(1130,589)\\fnSans\\fs20\\b1\\bord0\\shad0\\1c&HFFFFFF&}"
        .. "%s  {\\fs15\\1c&HBFDBFE&}[Tab]",
        bg,
        border,
        label
    )
    overlay.res_x = 1280
    overlay.res_y = 720
    overlay.data = ass
    overlay:update()
end

local function do_skip()
    if not active_seg then
        return false
    end
    local target = active_seg.end_time
    local label = active_seg.kind == "intro" and "Skipped Intro" or "Skipped Outro"
    skipped_ids[active_seg.id] = true
    active_seg = nil
    hide_pill()
    mp.set_property_number("time-pos", target)
    mp.osd_message(label, 1.8)
    return true
end

local function on_mouse_pos(_, mpos)
    if not active_seg or not mpos then
        if hover_pill then
            hover_pill = false
            set_click_bound(false)
        end
        return
    end
    local ow, oh = mp.get_osd_size()
    if not ow or not oh or ow <= 0 or oh <= 0 then
        return
    end
    local x = (mpos.x / ow) * 1280
    local y = (mpos.y / oh) * 720
    local inside = (x >= 1005 and x <= 1255 and y >= 560 and y <= 618)
    if inside ~= hover_pill then
        hover_pill = inside
        set_click_bound(inside)
        draw_pill(active_seg.label, hover_pill)
    end
end

local function on_time_pos(_, pos)
    if opts.mode == "off" or not pos or #segments == 0 then
        if active_seg then
            active_seg = nil
            hide_pill()
        end
        return
    end

    local found = nil
    for _, seg in ipairs(segments) do
        if pos >= seg.start_time and pos < (seg.end_time - 1.5) then
            found = seg
            break
        end
    end

    if found then
        if opts.mode == "auto" and not skipped_ids[found.id] then
            active_seg = found
            do_skip()
            return
        end
        if active_seg ~= found then
            active_seg = found
            draw_pill(found.label, hover_pill)
        end
    elseif active_seg then
        active_seg = nil
        hide_pill()
    end
end

if opts.mode ~= "off" then
    mp.register_event("file-loaded", function()
        skipped_ids = {}
        active_seg = nil
        hide_pill()
        rebuild_segments()
    end)
    mp.observe_property("chapter-list", "native", rebuild_segments)
    mp.observe_property("time-pos", "number", on_time_pos)
    mp.observe_property("mouse-pos", "native", on_mouse_pos)
    mp.add_key_binding("TAB", "anidm-skip-segment", function()
        do_skip()
    end)
end
