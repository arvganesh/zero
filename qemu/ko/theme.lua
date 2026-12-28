-- Adapt the pinned reader's common widgets at construction time. Leave the
-- keyboard, hit testing, translations and action callbacks to KOReader.
local function adapt(name, apply)
    package.preload[name] = function()
        local class = dofile("frontend/"..name..".lua")
        apply(class)
        return class
    end
end

adapt("ui/size", function(size)
    size.radius.window, size.radius.button = 32, 36
    size.border.window, size.border.inputtext = 2, 2
    size.padding.buttontable = 14
    size.padding.fullscreen = 54
end)

adapt("ui/widget/titlebar", function(bar)
    local font = require("ui/font")
    bar.title_face_fullscreen = font:getFace("NotoSerif-Regular.ttf", 26)
    bar.title_face_not_fullscreen = font:getFace("NotoSerif-Regular.ttf", 24)
    bar.title_h_padding = 40
    bar.bottom_line_color = require("ffi/blitbuffer").COLOR_GRAY_D
    bar.bottom_line_h_padding = 32
    local init = bar.init
    function bar:init()
        if self.fullscreen then
            self.align = "left"
            self.with_bottom_line = true
        end
        init(self)
    end
end)

adapt("ui/widget/inputdialog", function(dialog)
    local init = dialog.init
    function dialog:init()
        if not self.fullscreen then
            self.bottom_v_padding = 12
            self.input_margin = 16
        end
        -- Keep KOReader's direction, hit targets, search history and regex options.
        local row = self.buttons and self.buttons[1]
        if self.title == "Enter text to search for" and row and #row == 4 then
            self.title = "Search this book"
            row[2].text, row[3].text, row[4].text = "Find all", "Previous", "Next"
        end
        init(self)
    end
end)

adapt("ui/widget/buttontable", function(buttons)
    local init = buttons.init
    local bb = require("ffi/blitbuffer")
    function buttons:init()
        for _, row in ipairs(self.buttons) do
            for _, item in ipairs(row) do
                if item.text and not item.menu_style and not item.icon then
                    item.background = item.background or bb.COLOR_GRAY_E
                    item.no_vertical_sep = true
                    item.font_size = item.font_size or 18
                end
            end
        end
        init(self)
    end
end)

-- Shade the page only on the outgoing surface. KOReader can repaint just
-- a single button, so changing its live buffer would accumulate shading.
return function(bb)
    local ui = package.loaded["ui/uimanager"]
    local stack = ui and ui._window_stack
    if not stack then return end
    for i = #stack, 1, -1 do
        local widget = stack[i].widget
        if widget.covers_fullscreen then return end
        if widget.movable and not widget.invisible then
            local box = widget.movable.dimen
            if not box or not box.x or not box.y then return end
            local area = widget._input_widget and widget[1] and widget[1].dimen
            local h = area and area.h or bb.h
            local copy = bb:copy()
            copy:darkenRect(0, 0, bb.w, h, 0.40)
            -- Keep the shaded background visible around rounded corners.
            local frame = widget.movable[1]
            local r = math.min(frame and frame.radius or 0, math.floor(math.min(box.w, box.h)/2))
            local function strip(y, inset, height)
                local x = box.x + inset
                copy:blitFrom(bb, x, y, x, y, box.w - 2*inset, height)
            end
            strip(box.y + r, 0, box.h - 2*r)
            for dy = 0, r-1 do
                local inset = r - math.ceil(math.sqrt(r*r - (r-dy-0.5)^2))
                strip(box.y + dy, inset, 1)
                strip(box.y + box.h - dy - 1, inset, 1)
            end
            return copy
        end
    end
end
