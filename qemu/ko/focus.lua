-- Zero owns three pairs of bits. Only remap page turns, so KOReader
-- still resolves links, text selection, menus and dialogs normally.
local port = ...
local function height()
    return port.focus() % 4 == 0 and 1600 or 1696
end

local function gestures(reader, flags)
    local taps = math.floor(flags / 4) % 4
    local swipes = math.floor(flags / 16) % 4
    -- Keep KOReader's normal screen zones, including their proportions.
    local view = reader.view
    if not view.zeroTapZones then
        view.zeroTapZones = view.getTapZones
        function view:getTapZones()
            local next_zone, prev_zone = self:zeroTapZones()
            if self.zeroLeft then
                next_zone.ratio_x = 1 - next_zone.ratio_x - next_zone.ratio_w
                prev_zone.ratio_x = 1 - prev_zone.ratio_x - prev_zone.ratio_w
            end
            return next_zone, prev_zone
        end
    end
    view.zeroLeft = taps == 1
    G_reader_settings:saveSetting("page_turns_disable_tap", taps == 2)
    G_reader_settings:saveSetting("page_turns_disable_swipe", swipes == 2)
    local rolling = reader.rolling
    if not rolling.zeroSwipe then
        rolling.zeroSwipe = rolling.onSwipe
        function rolling:onSwipe(arg, ges)
            if self.zeroReverse and (ges.direction == "west" or ges.direction == "east") then
                ges = setmetatable({direction = ges.direction == "east" and "west" or "east"}, {__index=ges})
            end
            return self:zeroSwipe(arg, ges)
        end
    end
    rolling.zeroReverse = swipes == 1
    rolling:setupTouchZones()
end

local function update(reader, screen, sdl)
    local flags = port.focus()
    local old = reader.zeroFocus
    if old == flags then return end
    reader.zeroFocus = flags
    if not old or math.floor(old/4) ~= math.floor(flags/4) then
        gestures(reader, flags)
    end
    local h = height()
    local resize = screen:getHeight() ~= h
    if resize then
        -- Same notifications as KOReader's SDL resize handler. The dummy
        -- video driver has no real window or texture to resize.
        screen:_newBB(1272, h)
        screen.bb:fill(require("ffi/blitbuffer").COLOR_WHITE)
        screen.screen_size.h = h
        sdl.h, sdl.win_h = h, h
    end
    local footer = reader.view.footer
    local changed = false
    if h == 1696 and not footer.zeroSaved then
        footer.zeroSaved = {mode=footer.mode, reclaim=footer.reclaim_height}
        -- The footer settings table is shared across books. Keep changes
        -- on this document's instance instead of locking future footers.
        footer.TapFooter = function() end
        footer.reclaim_height = true
        footer:applyFooterMode(footer.mode_list.off)
        changed = true
    elseif h == 1600 and footer.zeroSaved then
        local saved = footer.zeroSaved
        footer.TapFooter = nil
        footer.reclaim_height = saved.reclaim
        footer:applyFooterMode(saved.mode)
        footer.zeroSaved = nil
        changed = true
    end
    if changed then
        reader.typeset:onSetPageMargins(reader.typeset.unscaled_margins)
        footer:onUpdateFooter(true)
    end
    if resize then
        local ui, Event = require("ui/uimanager"), require("ui/event")
        local size = screen:getSize()
        ui:broadcastEvent(Event:new("SetDimensions", size))
        ui:broadcastEvent(Event:new("ScreenResize", size))
        ui:setDirty(reader, "full")
    end
    return changed or resize
end
return {height=height, update=update}
