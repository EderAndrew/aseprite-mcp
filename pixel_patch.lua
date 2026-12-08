local function report(result)
  print("ASEPRITE_MCP_PATCH " .. json.encode(result))
end

local requestFile = assert(io.open(app.params.request, "rb"))
local requestJson = requestFile:read("*a")
requestFile:close()
local request = json.decode(requestJson)

local sprite = app.open(app.params.filename)
if not sprite then
  report({ error = "Aseprite could not open the sprite." })
  return
end
if sprite.colorMode ~= ColorMode.RGB then
  report({ error = "Pixel patches currently require an RGB sprite." })
  return
end

local frame = request.frame
if frame > #sprite.frames then
  report({ error = "The frame is outside this sprite's timeline." })
  return
end

-- Match the depth-first order used by get_sprite_info, including groups.
local layers = {}
local function readLayers(source)
  for _, layer in ipairs(source) do
    layers[#layers + 1] = layer
    if layer.isGroup then
      readLayers(layer.layers)
    end
  end
end
readLayers(sprite.layers)

local layer = layers[request.layer]
if not layer or not layer.isImage or layer.isTilemap or layer.isReference or layer.isBackground then
  report({ error = "Choose a regular image layer." })
  return
end
local ancestor = layer
while ancestor and ancestor ~= sprite do
  if not ancestor.isEditable then
    report({ error = "The target layer or its parent group is locked." })
    return
  end
  ancestor = ancestor.parent
end

local cel = layer:cel(frame)
if not cel then
  report({ error = "The selected layer has no cel in this frame." })
  return
end

local celImage = cel.image
-- Replacing a shared image would edit its linked cels in other frames.
for _, otherCel in ipairs(sprite.cels) do
  if otherCel ~= cel and otherCel.image.id == celImage.id then
    report({ error = "The target cel is linked to another cel." })
    return
  end
end

local region = request.region
if region.x + region.width > sprite.width or region.y + region.height > sprite.height then
  report({ error = "The allowed region must fit inside the canvas." })
  return
end

local image = celImage:clone()
local position = cel.position
local changed = 0
for i = 1, #request.pixels do
  local pixel = request.pixels[i]
  local x = pixel.x - position.x
  local y = pixel.y - position.y
  if x < 0 or y < 0 or x >= image.width or y >= image.height then
    report({ error = "Every pixel edit must fit inside the existing cel." })
    return
  end
  local rgba = pixel.rgba
  local color = app.pixelColor.rgba(rgba[1], rgba[2], rgba[3], rgba[4])
  if image:getPixel(x, y) ~= color then
    image:drawPixel(x, y, color)
    changed = changed + 1
  end
end

cel.image = image
if not sprite:saveCopyAs(app.params.output) then
  report({ error = "Aseprite could not save the edited sprite copy." })
  return
end
report({ changed_pixels = changed })
