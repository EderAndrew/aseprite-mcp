local function report(result)
  print("ASEPRITE_MCP_TIMELINE " .. json.encode(result))
end

local sprite = app.open(app.params.filename)
if not sprite then
  report({ error = "Aseprite could not open the sprite." })
  return
end

local frames = {}
for _, frame in ipairs(sprite.frames) do
  frames[#frames + 1] = {
    frame = frame.frameNumber,
    -- Lua exposes seconds. Round to the nearest millisecond to avoid float artifacts.
    duration_ms = math.floor(frame.duration * 1000 + 0.5),
  }
end

local directions = {
  [AniDir.FORWARD] = "forward",
  [AniDir.REVERSE] = "reverse",
  [AniDir.PING_PONG] = "ping_pong",
}
if AniDir.PING_PONG_REVERSE ~= nil then
  directions[AniDir.PING_PONG_REVERSE] = "ping_pong_reverse"
end

local tags = {}
for _, tag in ipairs(sprite.tags) do
  tags[#tags + 1] = {
    name = tag.name,
    from_frame = tag.fromFrame.frameNumber,
    to_frame = tag.toFrame.frameNumber,
    direction = directions[tag.aniDir] or "unknown",
    repeats = tag.repeats,
  }
end

report({ frames = frames, tags = tags })
