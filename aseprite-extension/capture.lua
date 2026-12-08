local captureName = "mcp-editor-capture.snapshot"
local maxSide = 2048
local maxPngBytes = 20 * 1024 * 1024

local function captureDocument(directory)
  local sprite = assert(app.sprite, "Open a document before capturing.")
  local frame = assert(app.frame, "Select a frame before capturing.")
  local layer = app.layer
  assert(sprite.width <= maxSide and sprite.height <= maxSide,
         "The capture can be at most 2048 pixels per side.")

  local header = json.encode({
    version = 1,
    document = app.fs.fileName(sprite.filename),
    width = sprite.width,
    height = sprite.height,
    frame = frame.frameNumber,
    frame_count = #sprite.frames,
    duration_ms = math.floor(frame.duration * 1000 + 0.5),
    layer = layer and layer.name or "",
    modified = sprite.isModified,
    captured_at_utc = os.date("!%Y-%m-%dT%H:%M:%SZ"),
  })
  assert(#header < 8192, "The capture metadata is too large.")

  -- Capture the composite directly from the active sprite in memory.
  local spec = ImageSpec(sprite.spec)
  spec.colorMode = ColorMode.RGB
  spec.transparentColor = 0
  local preview = Image(spec)
  preview:drawSprite(sprite, frame)
  local destination = app.fs.joinPath(directory, captureName)
  local suffix = string.format(".%x-%x", os.time(), math.random(0, 0x7fffffff))
  local pngPath = destination .. suffix .. ".png"
  local draft = destination .. suffix .. ".tmp"
  local ok, err = pcall(function()
    assert(preview:saveAs(pngPath), "Could not render the preview.")
    local source <close> = assert(io.open(pngPath, "rb"))
    local png = assert(source:read(maxPngBytes + 1))
    assert(#png <= maxPngBytes, "The PNG exceeds 20 MiB.")

    -- Store metadata and PNG together so the MCP reads one complete capture.
    local output <close> = assert(io.open(draft, "wb"))
    assert(output:write(header, "\n", png))
    assert(output:flush())
  end)
  os.remove(pngPath)
  if not ok then
    os.remove(draft)
    error(err, 0)
  end

  -- Aseprite's rename refuses to replace an existing file. Keep a rollback copy.
  local backup = destination .. suffix .. ".previous"
  local hadCapture = app.fs.isFile(destination)
  if hadCapture then
    ok, err = os.rename(destination, backup)
  end
  if ok then
    ok, err = os.rename(draft, destination)
    if not ok and hadCapture then
      os.rename(backup, destination)
    end
  end
  if not ok then
    os.remove(draft)
    error(err, 0)
  end
  if hadCapture then
    os.remove(backup)
  end
end

function init(plugin)
  plugin:newCommand{
    id = "AsepriteMcpCapture",
    title = "MCP: Capture Active Document",
    group = "file_scripts",
    onenabled = function() return app.sprite ~= nil end,
    onclick = function()
      local ok, err = pcall(captureDocument, app.fs.userConfigPath)
      if ok then
        app.alert("Capture ready. Ask the MCP to inspect it.")
      else
        app.alert("Could not capture the document.\n" .. tostring(err))
      end
    end,
  }
end

return captureDocument
