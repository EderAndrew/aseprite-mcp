local function report(result)
  print("ASEPRITE_MCP_SPRITE " .. json.encode(result))
end

local sprite = app.open(app.params.filename)
if not sprite then
  report({ error = "Aseprite could not open the sprite." })
  return
end

local colorModes = {
  [ColorMode.RGB] = "RGB",
  [ColorMode.GRAY] = "Grayscale",
  [ColorMode.INDEXED] = "Indexed",
}

local layers = {}

-- Keep the stack order and record nesting without repeating group names.
local function readLayers(source, depth)
  for _, layer in ipairs(source) do
    local kind = "image"
    local celCount = 0
    if layer.isGroup then
      kind = "group"
    else
      celCount = #layer.cels
      if layer.isTilemap then
        kind = "tilemap"
      elseif layer.isReference then
        kind = "reference"
      end
    end

    layers[#layers + 1] = {
      name = layer.name,
      kind = kind,
      depth = depth,
      visible = layer.isVisible,
      cel_count = celCount,
    }
    if layer.isGroup then
      readLayers(layer.layers, depth + 1)
    end
  end
end

readLayers(sprite.layers, 0)
local firstPalette = sprite.palettes[1]
report({
  width = sprite.width,
  height = sprite.height,
  color_mode = colorModes[sprite.colorMode] or "Unknown",
  frame_count = #sprite.frames,
  palette_entries = firstPalette and #firstPalette or 0,
  layers = layers,
})
