-- Loaded before upstream reader.lua. Keep the SDL device's layout, gestures,
-- settings and renderer, replacing only scanout and the host event source.
local ffi = require("ffi")
ffi.cdef[[
int connect_room(unsigned);
unsigned focus(void);
unsigned sleeping(void);
unsigned request(void);
void begin_book(unsigned);
void finish_book(unsigned);
void processed(unsigned);
unsigned next_touch(void);
unsigned resume_value(unsigned);
void resume_anchor(char *);
void reading_page(unsigned, unsigned, unsigned, const char *, unsigned);
void reading_tools(unsigned, unsigned, unsigned, unsigned, unsigned, unsigned);
void reading_notes(const char *, unsigned);
void present(const void *, int, unsigned);
int usleep(unsigned);
]]
local port = ffi.load("/lib/mail.so")
local config = assert(io.open("/zero-focus", "r"))
assert(port.connect_room(config:read("*n")) == 0, "Zero shared window unavailable")
config:close()
local shade = dofile("theme.lua")
local focus = assert(loadfile("focus.lua"))(port)
local id
repeat
    ffi.C.usleep(20000)
    id = port.request()
until id > 0 and id <= 32
local tools = assert(loadfile("zero.lua"))(port)
local expected, resume_page, resume_font, resume_xp
local previous, previous_font, previous_total, previous_xp
local function select_book(next_id)
    id = next_id
    port.begin_book(id)
    tools.select_book(id)
    expected = "/books/"..id..".epub"
    previous, previous_font, previous_total, previous_xp = nil, nil, nil, nil
    resume_page, resume_font = port.resume_value(0), port.resume_value(1)
    local saved = ffi.new("char[257]")
    port.resume_anchor(saved)
    resume_xp = ffi.string(saved)
end
select_book(id)
arg[0], arg[1] = "reader.lua", expected

local function report(reader)
    local rolling, doc = reader.rolling, reader.document
    local font = math.floor(reader.font.configurable.font_size + 0.5)
    local total = doc:getPageCount()
    if resume_font > 0 then
        local size = resume_font
        resume_font = 0
        if font ~= size then
            reader.font:onSetFontSize(size)
            return true
        end
    end
    if resume_page > 0 then
        local page = math.min(resume_page, total)
        resume_page = 0
        if #resume_xp > 0 then
            local ok, pos = pcall(doc.getPageFromXPointer, doc, resume_xp)
            if ok and pos and pos >= 1 and pos <= total then page = pos end
        end
        if page ~= rolling.current_page then
            rolling:onGotoPage(page)
            return true
        end
    end
    local page = rolling.current_page
    local xp = rolling.xpointer or doc:getXPointer() or ""
    if page ~= previous or font ~= previous_font or total ~= previous_total or xp ~= previous_xp then
        port.reading_page(page, total, font, xp, #xp)
        previous, previous_font, previous_total, previous_xp = page, font, total, xp
    end
end

-- The ring carries typed commands below bit 31, contact packets above it.
local function control(reader, cmd)
    local rolling = reader.rolling
    if cmd == 1 then rolling:onGotoViewRel(-1)
    elseif cmd == 2 then rolling:onGotoViewRel(1)
    elseif cmd == 3 then rolling:onGotoPrevChapter()
    elseif cmd == 4 then rolling:onGotoNextChapter()
    elseif cmd == 5 then reader.toc:onShowToc()
    elseif cmd == 6 then reader.bookmark:onToggleBookmark()
    elseif cmd == 7 then reader.bookmark:onShowBookmark()
    elseif cmd == 8 then reader.menu:onShowMenu()
    elseif cmd == 9 then reader.font:onChangeSize(-2)
    elseif cmd == 10 then reader.font:onChangeSize(2)
    elseif cmd > 65536 and cmd <= 131071 then
        rolling:onGotoPage(math.min(cmd - 65536, reader.document:getPageCount()))
    else tools.control(reader, cmd)
    end
end

local chapter = assert(loadfile("inklab_chapter.lua"))
local function chapter_left()
    local module = package.loaded["apps/reader/readerui"]
    local reader = module and module.instance
    local page = reader and reader.rolling and reader.rolling.current_page
    if not page or not reader.toc or not reader.document then return -1 end
    return chapter(page, reader.toc:getNextChapter(page) or 0, reader.document:getPageCount())
end

package.preload["ffi/framebuffer_SDL3"] = function()
    local fb = dofile("ffi/framebuffer_SDL3.lua")
    local sdl = require("ffi/SDL3")
    local open = sdl.open
    sdl.open = function() return open(1272,focus.height(),0,0) end
    function fb:_render(bb)
        assert(bb.stride == 1272 and (bb.h == 1600 or bb.h == 1696), "unexpected SDL buffer")
        -- Startup and shutdown frames can arrive with only part of ReaderUI.
        local ok, left = pcall(chapter_left)
        local overlay = shade(bb)
        port.present((overlay or bb).data, ok and left or -1, bb.h)
        if overlay then overlay:free() end
    end
    local wait = sdl.waitForEvent
    function sdl.waitForEvent(sec, usec)
        -- On the single-process board model only the Zero CPU can sleep
        -- indefinitely. Park the other reader here until input resumes.
        while port.sleeping() ~= 0 do ffi.C.usleep(100000) end
        local module = package.loaded["apps/reader/readerui"]
        local reader = module and module.instance
        local next_id = port.request()
        if next_id ~= id and reader and reader.document then
            -- Reuse LuaJIT, loaded fonts and the SDL display across books.
            -- The new page is hidden until that edition publishes a location.
            if next_id > 0 and next_id <= 32 then
                select_book(next_id)
                reader:switchDocument(expected, true)
            else
                reader:onClose(false)
                require("ui/uimanager"):quit()
            end
            return false, ffi.C.ETIME
        end
        local device = package.loaded["device"]
        local document = reader and reader.document
        if document and document.file ~= expected then
            -- A file selected through KOReader is not the Zero shelf edition.
            -- Never checkpoint it under this book's id.
            require("ui/uimanager"):quit()
            return false, ffi.C.ETIME
        end
        local active = document and reader.rolling and reader.rolling.current_page
        local top = require("ui/uimanager"):getTopmostVisibleWidget()
        -- Zero consumes the launching tap in its own task. Once the new
        -- book owns the surface there are no stale touches to discard.
        -- Only release the initial document inhibit, never a later dialog.
        if active and not previous and top == reader and device and device.input
                and device.input._abs_ev_handler then
            device.input:inhibitInputUntil(false)
        end
        local ready = active and device
                and device.input and not device.input._abs_ev_handler
                and top == reader
        if active and reader.annotation and reader.typeset then tools.update(reader, top) end
        -- A restore can schedule work while entering the wait function.
        -- Yield to the renderer before waiting on the old event deadline.
        if ready and focus.update(reader, device.screen, sdl) then return false, ffi.C.ETIME end
        if ready and report(reader) then return false, ffi.C.ETIME end
        port.processed(ready and 1 or 0)
        local raw = port.next_touch()
        if raw == 0 then
            -- ETIME means KOReader can fire a pending hold or double-tap
            -- timer. A short mailbox poll by itself is not a gesture deadline.
            local time = require("ui/time")
            local us = sec and sec * 1000000 + usec or 20000
            local deadline = time.now() + time.us(us)
            local flags = port.focus()
            if ready and reader.zeroFocus ~= flags then return false, ffi.C.ETIME end
            repeat
                local ok, events = wait(0, math.min(us, 15000))
                if ok or events ~= ffi.C.ETIME then return ok, events end
                raw = port.next_touch()
                if raw ~= 0 then break end
                us = time.to_us(deadline - time.now())
            until us <= 0 or port.request() ~= id or port.focus() ~= flags or port.sleeping() ~= 0
            if raw == 0 then return false, ffi.C.ETIME end
        end
        if raw < 0x80000000 then
            -- Reflow temporarily inhibits native touch. Already queued Zero
            -- typography changes must still be applied in order.
            local typography = raw == 9 or raw == 10 or (raw >= 100 and raw < 600)
            if ready or (active and typography) then control(reader, raw) end
            return false, ffi.C.ETIME
        end
        local flag = bit.band(bit.rshift(raw,24),3)
        if flag == 3 then
            -- A cancelled contact has no valid end position. Converting it
            -- into a release at (0,0) can fire a swipe or leave a hold timer.
            if device and device.input then device.input:resetState() end
            return false, ffi.C.ETIME
        end
        local ts = ffi.new("struct timespec")
        ffi.C.clock_gettime(ffi.C.CLOCK_MONOTONIC_COARSE, ts)
        local now = {sec=tonumber(ts.tv_sec), usec=math.floor(tonumber(ts.tv_nsec)/1000)}
        local events = {}
        local function emit(t,c,v)
            events[#events+1] = {type=t,code=c,value=v,time=now}
        end
        emit(3,47,0) -- ABS_MT_SLOT
        if flag ~= 2 then emit(3,57,flag == 0 and 0 or -1) end
        emit(3,53,bit.band(raw,4095))
        emit(3,54,bit.band(bit.rshift(raw,12),4095))
        emit(0,0,0)
        return true, events
    end
    return fb
end
local exit = os.exit
os.exit = function(...)
    port.finish_book(id)
    return exit(...)
end
local ok, err = pcall(dofile,"reader.lua")
port.finish_book(id)
if not ok then error(err) end
