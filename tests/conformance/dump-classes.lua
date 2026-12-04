-- Runs after iasp-semantics.lua and writes each div's and heading's classes, outer before inner, as JSON lines on
-- stderr. Used by test_iasp_conformance.py to see what the filter leaves for each element.
local function visit(blocks)
  for _, block in ipairs(blocks) do
    if block.t == "Div" or block.t == "Header" then
      io.stderr:write(pandoc.json.encode({
        element = block.t == "Div" and "div" or "heading",
        classes = { table.unpack(block.classes) },
      }) .. "\n")
    end
    if block.content and block.t == "Div" then
      visit(block.content)
    end
  end
end

function Pandoc(doc)
  visit(doc.blocks)
end
