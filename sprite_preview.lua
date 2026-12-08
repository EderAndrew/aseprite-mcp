local function report(result)
  print("ASEPRITE_MCP_PREVIEW " .. json.encode(result))
end

local sprite = app.open(app.params.filename)
if not sprite then
  report({ error = "Aseprite could not open the sprite." })
  return
end

local frame = tonumber(app.params.frame)
if frame > #sprite.frames then
  report({ error = "Frame is out of range. This sprite has " .. #sprite.frames .. " frame(s)." })
  return
end

local scale = tonumber(app.params.scale)
local width = sprite.width * scale
local height = sprite.height * scale
if width > 2048 or height > 2048 then
  report({ error = "The preview exceeds 2048 pixels per side. Use a smaller scale." })
  return
end

-- Render into a separate RGB image so Aseprite resolves the frame's colors.
local spec = ImageSpec(sprite.spec)
spec.colorMode = ColorMode.RGB
spec.transparentColor = 0
local preview = Image(spec)
preview:drawSprite(sprite, frame)
if scale > 1 then
  -- Image:resize defaults to nearest neighbor.
  preview:resize(width, height)
end

if not preview:saveAs(app.params.output) then
  report({ error = "Aseprite could not save the temporary PNG preview." })
  return
end

report({ width = width, height = height })
