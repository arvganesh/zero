-- One-based screen pages. Zero means no further chapter in the book.
local page, next_start, total = ...
if page < 1 or total < page then return -1 end
if page == total then return -2 end
local last = total
if page < next_start and next_start <= total then
    last = next_start - 1
end
return last - page
