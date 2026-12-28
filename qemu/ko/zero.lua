-- Bridge the quick settings to KOReader's own document modules. Only the
-- selected EPUB's data is handed to KOReader. No host sidecar is executed.
local port = ...
local ffi = require("ffi")
ffi.cdef[[
void save_word(const char *, unsigned, const char *, unsigned, unsigned);
unsigned word_location(unsigned, char *);
]]
local path
local faces = {"Noto Serif", "Noto Sans", "FreeSerif", "Droid Sans Mono"}
local dirty = false
-- This SDL framebuffer only receives touch packets. Do not advertise
-- hardware shortcuts or suppress the on-screen keyboard.
package.preload["device/sdl/device"] = function()
    local device = dofile("frontend/device/sdl/device.lua")
    local function no() return false end
    device.hasKeyboard, device.hasKeys, device.hasDPad = no, no, no
    return device
end

local module = "apps/reader/modules/readerannotation"
package.preload[module] = function()
    local M = dofile("frontend/"..module..".lua")
    local read = M.onReadSettings
    function M:onReadSettings(config)
        -- A word and a passage use the same selection menu.
        G_reader_settings:makeTrue("highlight_action_on_single_word")
        local file = io.open(path, "r")
        if file then
            local data = require("rapidjson").decode(file:read("*a"))
            file:close()
            config:saveSetting("copt_line_spacing", data.spacing)
            config:saveSetting("copt_h_page_margins", {data.left, data.right})
            config:saveSetting("copt_font_base_weight", data.weight)
            config:saveSetting("font_face", data.face)
            config:saveSetting("annotations", data.annotations)
            config:makeTrue("annotations_externally_modified")
            -- Subsequent opens in this VM use KOReader's own newer settings.
            os.remove(path)
        end
        return read(self, config)
    end
    local modified = M.onAnnotationsModified
    function M:onAnnotationsModified(items)
        dirty = true
        return modified(self, items)
    end
    return M
end

local keys = {"page", "pos0", "pos1", "datetime", "datetime_updated", "text",
              "note", "chapter", "drawer", "color", "text_edited", "pageno"}
local last, last_page, last_top
local function select_book(id)
    path = "/books/"..id..".zero.json"
    last, last_page, last_top, dirty = nil, nil, nil, false
end

local function update(reader, top)
    local font = reader.font
    local c = font.configurable
    local page = reader.rolling.current_page
    local marks = reader.annotation.annotations
    if not marks then return end
    if not last then
        -- Only present actions available in the offline service.
        local buttons = reader.highlight._highlight_buttons
        local dict = os.getenv("STARDICT_DATA_DIR")
        for key in pairs(buttons) do
            if key ~= "01_select" and key ~= "02_highlight" and key ~= "04_add_note"
                and key ~= "12_search" and key ~= "11_follow_link"
                and not (dict and (key == "06_dictionary" or key == "03_copy")) then
                reader.highlight:removeFromHighlightDialog(key)
            end
        end
        reader.highlight:addToHighlightDialog("09_save_word", function(this)
            local sel = this.selected_text
            local term = require("util").cleanupSelectedText(sel.text)
                :gsub("^%p+", ""):gsub("%p+$", "")
            local xp = type(sel.pos0) == "string" and sel.pos0 or ""
            return {
                text = "Save word",
                enabled = #term > 0 and #term <= 64 and not term:find("[%s%c]"),
                callback = function()
                    port.save_word(term, #term, xp, #xp, reader.rolling.current_page)
                    this:onClose()
                end,
            }
        end)
    end
    local left, right = unpack(c.h_page_margins)
    local reflow = not last or last.face ~= font.font_face or last.spacing ~= c.line_spacing
        or last.left ~= left or last.right ~= right or last.weight ~= c.font_base_weight
        or last.size ~= c.font_size
    -- A note edit or deletion via Saved may not issue AnnotationsModified.
    -- Check the saved fields when leaving a dialog, never on idle polls.
    if last and not dirty then
        dirty = #marks ~= #last.annotations
        if top ~= last_top and not dirty then
            for i, item in ipairs(marks) do
                local old = last.annotations[i]
                if item.note ~= old.note or item.text ~= old.text or item.page ~= old.page
                    or item.color ~= old.color or item.drawer ~= old.drawer then
                    dirty = true
                    break
                end
            end
        end
    end
    last_top = top
    if not dirty and not reflow and last_page == page then return end
    last_page = page
    local face = 0
    for i, name in ipairs(faces) do if font.font_face == name then face = i end end
    local marked = reader.bookmark:isPageBookmarked() and 1 or 0
    port.reading_tools(c.line_spacing, left, c.font_base_weight * 4 + 12, face, #marks, marked)
    if not dirty and not reflow then return end
    reader.annotation:updatePageNumbers(reflow)
    local json = require("rapidjson")
    local rows = json.array()
    for i, item in ipairs(marks) do
        local row = {}
        for _, key in ipairs(keys) do row[key] = item[key] end
        rows[i] = row
    end
    local next_state = {annotations=rows, face=font.font_face,
        spacing=c.line_spacing, left=left, right=right, weight=c.font_base_weight}
    if dirty or last then
        local data = json.encode(next_state)
        port.reading_notes(data, #data)
    end
    next_state.size = c.font_size
    last, dirty = next_state, false
end

local function control(reader, cmd)
    if cmd == 15 then reader.search:onShowFulltextSearchInput()
    elseif cmd == 16 or cmd == 17 then
        local name = cmd == 16 and "ShowBookMap" or "ShowPageBrowser"
        reader:handleEvent(require("ui/event"):new(name))
    elseif cmd >= 101 and cmd <= 104 then reader.font:onSetFont(faces[cmd-100])
    elseif cmd >= 280 and cmd <= 360 then reader.font:onSetLineSpace(cmd-200)
    elseif cmd >= 400 and cmd <= 480 then
        local margins = {cmd-400, cmd-400}
        reader.typeset.configurable.h_page_margins = margins
        reader.typeset:onSetPageHorizMargins(margins)
    elseif cmd >= 500 and cmd <= 534 then reader.font:onSetFontBaseWeight((cmd-512)/4)
    elseif cmd >= 1024 and cmd < 1072 then
        local xp = ffi.new("char[257]")
        local page = port.word_location(cmd - 1024, xp)
        if page == 0 then return end
        local doc = reader.document
        local total = doc:getPageCount()
        if xp[0] ~= 0 then
            local ok, pos = pcall(doc.getPageFromXPointer, doc, ffi.string(xp))
            if ok and pos and pos >= 1 and pos <= total then page = pos end
        end
        reader.rolling:onGotoPage(math.min(page, total))
    end
end
return {control=control, update=update, select_book=select_book}
