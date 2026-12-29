-- Expand {{meta:key}} placeholders with the document's metadata.
-- Used for body text (iasp-semantics.lua) and for title-page text
-- (titlepage_notice.lua). Call metadata.capture_document_meta first.

local meta_value = require("iasp.metadata").meta_value

local M = {}

-- Str handler. A placeholder whose key is missing or empty stays as written.
function M.expand(str)
  if not str or str.t ~= "Str" then
    return nil
  end

  local changed = false
  local text = str.text
  text = text:gsub("({{%s*meta:([%w_%.-]+)%s*}})", function(full, key)
    local value = meta_value(key)
    if value and value ~= "" then
      changed = true
      return value
    end
    return full
  end)

  if changed then
    str.text = text
    return str
  end

  return nil
end

return M
