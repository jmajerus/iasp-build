-- titlepage_notice.lua
-- Helper filter used by build_book.py to render one metadata value as a
-- standalone fragment (LaTeX for PDF, HTML for EPUB, Markdown for includes).
-- The document body is replaced with the value; an empty body means "none".
--
-- The builder picks the value with `iasp-fragment-source`:
--
-- titlepage-notice (default)
--   titlepage-notice: <Markdown>   render this text
--   titlepage-notice: rights       reuse the `rights` value
--   titlepage-notice: true         same as `rights`
--   titlepage-rights: true         same as `rights` (when titlepage-notice is absent)
--   With `iasp-titlepage-notice-target: epub`, a notice that is only the
--   `rights` value renders empty: pandoc's EPUB title page already prints it.
--
-- ai-disclosure
--   ai-disclosure:
--     statement: <Markdown>
--     placement: copyright | titlepage | none   (default none)
--   `iasp-fragment-placement` selects which placement to render: the
--   statement renders only if its placement matches, or always with "any".
--   A bare `ai-disclosure: <Markdown>` is a statement with placement none.
--   Without a statement, `iasp-ai-credit-line` (the provenance credit line,
--   passed by the builder) is rendered at the configured placement.
--
-- {{meta:key}} placeholders are expanded as they are in body text.

local utils = pandoc.utils
local path = pandoc.path

local script_dir = (PANDOC_SCRIPT_FILE and path.directory(PANDOC_SCRIPT_FILE)) or "."
package.path = package.path .. ";" .. script_dir .. "/?.lua;" .. script_dir .. "/?/init.lua"

local metadata = require("iasp.metadata")
local placeholders = require("iasp.placeholders")

local function trim(value)
  return (tostring(value):gsub("^%s+", ""):gsub("%s+$", ""))
end

local function is_true(node)
  if node == nil then
    return false
  end
  if utils.type(node) == "boolean" then
    return node
  end
  local lowered = trim(utils.stringify(node)):lower()
  return lowered == "true" or lowered == "yes" or lowered == "on" or lowered == "1"
end

local function to_blocks(node)
  if node == nil then
    return nil
  end
  -- pandoc 3 exposes YAML Markdown values as Inlines/Blocks; older
  -- versions use MetaInlines/MetaBlocks tables. Keep the AST either way so
  -- links and formatting survive.
  local kind = utils.type(node)
  local tag = type(node) == "table" and node.t or nil
  if kind == "Blocks" or tag == "MetaBlocks" then
    return pandoc.Blocks(node)
  elseif kind == "Inlines" or tag == "MetaInlines" then
    return pandoc.Blocks({ pandoc.Plain(pandoc.Inlines(node)) })
  elseif kind == "string" or tag == "MetaString" then
    if tag == "MetaString" then
      node = node.text
    end
    return pandoc.read(node, "markdown").blocks
  end
  local text = trim(utils.stringify(node))
  if text == "" then
    return nil
  end
  return pandoc.read(text, "markdown").blocks
end

-- Returns (value, from_rights)
local function resolve(meta)
  local notice = meta["titlepage-notice"]
  if notice ~= nil then
    if utils.type(notice) == "boolean" then
      if notice then
        return meta["rights"], true
      end
      return nil, false
    end
    local text = trim(utils.stringify(notice)):lower()
    if text == "" or text == "false" or text == "no" or text == "off" then
      return nil, false
    end
    if text == "rights" or text == "true" or text == "yes" then
      return meta["rights"], true
    end
    return notice, false
  end
  if is_true(meta["titlepage-rights"]) then
    return meta["rights"], true
  end
  return nil, false
end

local AI_PLACEMENTS = { copyright = true, titlepage = true, none = true }

-- Returns (statement, placement) for the ai-disclosure key, or nil.
local function resolve_ai_disclosure(meta)
  local node = meta["ai-disclosure"]
  if node == nil then
    return nil, nil
  end
  local kind = utils.type(node)
  if kind == "Inlines" or kind == "Blocks" or kind == "string" then
    return node, "none"
  end
  if type(node) ~= "table" then
    return nil, nil
  end
  local statement = node["statement"]
  if statement == nil or trim(utils.stringify(statement)) == "" then
    -- Without a statement, fall back to the provenance credit line that
    -- build_book.py computes and passes as `iasp-ai-credit-line`.
    statement = meta["iasp-ai-credit-line"]
    if statement == nil or trim(utils.stringify(statement)) == "" then
      return nil, nil
    end
  end
  local placement = "none"
  if node["placement"] ~= nil then
    placement = trim(utils.stringify(node["placement"])):lower()
  end
  if not AI_PLACEMENTS[placement] then
    io.stderr:write(
      "[ai-disclosure] WARNING: unknown placement '" .. placement
        .. "' (use copyright, titlepage or none); the statement is not printed.\n"
    )
    placement = "none"
  end
  return statement, placement
end

local function render_ai_disclosure(meta)
  local statement, placement = resolve_ai_disclosure(meta)
  if statement == nil then
    return nil
  end
  local wanted = trim(utils.stringify(meta["iasp-fragment-placement"] or "any")):lower()
  if wanted ~= "any" and wanted ~= placement then
    return nil
  end
  return to_blocks(statement)
end

-- The document that prints as the fragment; no blocks means "none".
local function fragment(blocks, meta)
  metadata.capture_document_meta(meta)
  local wrapper = pandoc.walk_block(pandoc.Div(blocks or {}), { Str = placeholders.expand })
  return pandoc.Pandoc(wrapper.content, meta)
end

function Pandoc(doc)
  local source = trim(utils.stringify(doc.meta["iasp-fragment-source"] or "")):lower()
  if source == "ai-disclosure" then
    return fragment(render_ai_disclosure(doc.meta), doc.meta)
  end

  local value, from_rights = resolve(doc.meta)
  local target = trim(utils.stringify(doc.meta["iasp-titlepage-notice-target"] or "")):lower()
  local blocks = nil
  if value ~= nil and not (from_rights and target == "epub") then
    blocks = to_blocks(value)
  end
  return fragment(blocks, doc.meta)
end
