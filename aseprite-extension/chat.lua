local endpoint = "ws://127.0.0.1:49712"
local maxSide = 512
local replyLines = 12
local maxLine = 60
local panel
local socket
local connected = false
local pending = false
local creationTarget
local heldCreation

local function captureFrame()
  local sprite = assert(app.sprite, "Abra um documento para anexar o frame ativo.")
  local frame = assert(app.frame, "Selecione um frame antes de enviar.")
  assert(sprite.width <= maxSide and sprite.height <= maxSide,
         "A captura aceita até 512 pixels por lado.")
  local spec = ImageSpec(sprite.spec)
  spec.colorMode = ColorMode.RGB
  spec.transparentColor = 0
  local image = Image(spec)
  image:drawSprite(sprite, frame)

  local bytes = image.bytes
  local stride = image.rowStride
  local widthBytes = image.width * 4
  if stride ~= widthBytes then
    local rows = {}
    for y = 0, image.height - 1 do
      local first = y * stride + 1
      rows[#rows + 1] = bytes:sub(first, first + widthBytes - 1)
    end
    bytes = table.concat(rows)
  end
  return {
    source_path = sprite.filename,
    modified = sprite.isModified,
    width = sprite.width,
    height = sprite.height,
    frame = frame.frameNumber,
    frame_count = #sprite.frames,
  }, bytes
end

local function captureCreationTarget()
  local sprite = assert(app.sprite, "Abra um sprite para desenhar.")
  local layer = assert(app.layer, "Selecione a camada onde deseja desenhar.")
  local frame = assert(app.frame, "Selecione o frame onde deseja desenhar.")
  assert(sprite.colorMode == ColorMode.RGB, "A criação neste teste requer um sprite em modo RGB.")
  assert(layer.isImage and not layer.isBackground and not layer.isTilemap and not layer.isReference,
         "Selecione uma camada de imagem comum.")
  local parent = layer
  while parent and parent ~= sprite do
    assert(parent.isEditable and parent.isVisible, "Selecione uma camada visível e desbloqueada.")
    parent = parent.parent
  end
  local cel = layer:cel(frame)
  assert(not cel or cel.image:isEmpty(), "A camada selecionada precisa estar vazia neste frame.")
  local history = sprite.undoHistory
  return {
    sprite = sprite, layer = layer, frame = frame.frameNumber,
    width = sprite.width, height = sprite.height, frameCount = #sprite.frames,
    undo = history.undoSteps, redo = history.redoSteps,
  }
end

local function creationImage(response)
  assert(type(response.width) == "number" and type(response.height) == "number")
  assert(response.width >= 1 and response.width <= 32 and response.width % 1 == 0)
  assert(response.height >= 1 and response.height <= 32 and response.height % 1 == 0)
  assert(#response.palette >= 1 and #response.palette <= 15)
  assert(#response.rows == response.height)
  local colors = {}
  for index = 1, #response.palette do
    local hex = response.palette[index]
    assert(type(hex) == "string" and hex:match("^#%x%x%x%x%x%x$"))
    colors[index] = app.pixelColor.rgba(
      tonumber(hex:sub(2, 3), 16), tonumber(hex:sub(4, 5), 16),
      tonumber(hex:sub(6, 7), 16), 255)
  end
  local image = Image(response.width, response.height, ColorMode.RGB)
  for y = 1, #response.rows do
    local row = response.rows[y]
    assert(type(row) == "string" and #row == response.width)
    for x = 1, #row do
      local symbol = row:sub(x, x)
      if symbol ~= "." then
        local color = assert(colors[tonumber(symbol, 16)])
        image:drawPixel(x - 1, y - 1, color)
      end
    end
  end
  assert(not image:isEmpty())
  return image
end

local function applyCreation(target, image)
  local current = captureCreationTarget()
  for _, field in ipairs({"sprite", "layer", "frame", "width", "height", "frameCount", "undo", "redo"}) do
    assert(current[field] == target[field], "O documento ou a seleção mudou desde o envio.")
  end
  assert(image.width <= current.width and image.height <= current.height,
         "O desenho não cabe no canvas selecionado.")
  local x = math.floor((current.width - image.width) / 2)
  local y = math.floor((current.height - image.height) / 2)
  local layer, sprite, frame = current.layer, current.sprite, current.frame
  app.transaction("Chat do Artista - Criar sprite", function()
    local previous = layer:cel(frame)
    if previous then
      previous.image = image
      previous.position = Point(x, y)
    else
      sprite:newCel(layer, frame, image, Point(x, y))
    end
  end)
  app.refresh()
  return ("Criei um sprite de %d × %d px em “%s”, frame %d, na posição (%d, %d).")
    :format(image.width, image.height, layer.name, frame, x, y)
end

local function setStatus(text)
  if not panel then return end
  panel:modify{ id = "status", text = text }
  panel:modify{ id = "send", enabled = connected and not pending }
  panel:modify{ id = "connect", enabled = socket == nil }
  panel:modify{ id = "token", enabled = socket == nil }
end

local function disconnect()
  local previous = socket
  socket = nil
  connected = false
  pending = false
  creationTarget = nil
  if previous then previous:close() end
end

local function displayReply(text)
  local lines = {}
  local line = ""
  for word in text:gmatch("%S+") do
    local size = utf8.len(word) or #word
    if line ~= "" and (utf8.len(line) or #line) + 1 + size > maxLine then
      lines[#lines + 1] = line
      line = ""
    end
    line = line == "" and word or line .. " " .. word
  end
  if line ~= "" then lines[#lines + 1] = line end

  for index = 1, replyLines do
    panel:modify{ id = "reply" .. index, text = lines[index] or "", visible = lines[index] ~= nil }
  end
end

local function showDraft(draft)
  heldCreation = draft
  for _, id in ipairs({"preview", "apply", "discard"}) do
    panel:modify{ id = id, visible = draft ~= nil }
  end
  panel:repaint()
end

local function applyDraft()
  if pending or not heldCreation then return end
  local ok, result = pcall(function()
    return applyCreation(captureCreationTarget(), heldCreation.image)
  end)
  if ok then
    showDraft(nil)
    displayReply(result)
    setStatus("Desenho aplicado no editor.")
  else
    displayReply(result)
  end
end

local function receiveCreation(response)
  local target = creationTarget
  creationTarget = nil
  pending = false
  if not target then
    setStatus("Não há um pedido de criação ativo.")
    return
  end
  local ok, image = pcall(creationImage, response)
  if not ok then
    setStatus("Os pixels recebidos são inválidos. Tente novamente.")
    return
  end
  local applied, result = pcall(applyCreation, target, image)
  if applied then
    displayReply(result)
    setStatus("Desenho aplicado no editor.")
  else
    showDraft({ image = image })
    displayReply("O desenho está em prévia. Selecione uma camada vazia e escolha Aplicar ou Descartar.")
    setStatus("Resultado aguardando sua decisão.")
  end
end

local function connect()
  local token = panel.data.token:match("^%s*(.-)%s*$")
  if token == "" then
    setStatus("Cole o código mostrado no terminal do Chat do Artista.")
    return
  end

  local client
  client = WebSocket{
    url = endpoint,
    deflate = false,
    onreceive = function(kind, data)
      if client ~= socket or not panel then return end
      if kind == WebSocketMessageType.OPEN then
        client:sendText(token)
      elseif kind == WebSocketMessageType.TEXT then
        -- Aseprite's JSON decoder returns a table-like object.
        local ok, response, responseType = pcall(function()
          local message = json.decode(data)
          return message, message.type
        end)
        if ok and responseType == "ready" then
          connected = true
          panel:modify{ id = "token", text = "" }
          setStatus("Conectado.")
          panel:modify{ id = "question", focus = true }
        elseif ok and responseType == "creation" then
          receiveCreation(response)
        elseif ok and (responseType == "answer" or responseType == "error") and type(response.text) == "string" then
          creationTarget = nil
          pending = false
          displayReply(response.text)
          setStatus(responseType == "answer" and "Resposta recebida." or "A pergunta não foi concluída.")
        else
          disconnect()
          setStatus("Resposta inválida. Reconecte o painel.")
        end
      elseif kind == WebSocketMessageType.CLOSE or kind == WebSocketMessageType.ERROR then
        disconnect()
        setStatus("Confira o código e se o serviço Python está aberto.")
      end
    end,
  }
  socket = client
  setStatus("Conectando ao serviço local…")
  local ok = pcall(function() client:connect() end)
  if not ok then
    disconnect()
    setStatus("Não consegui conectar ao serviço local.")
  end
end

local function sendQuestion()
  if not connected or pending then return end
  local question = panel.data.question:match("^%s*(.-)%s*$")
  if question == "" then
    setStatus("Escreva uma pergunta.")
    return
  end

  local header = {}
  local bytes
  if panel.data.mode == "Criar na camada vazia" then
    if heldCreation then
      setStatus("Aplique ou descarte a prévia antes de pedir outro desenho.")
      return
    end
    local ok, target = pcall(captureCreationTarget)
    if not ok then
      setStatus(target)
      return
    end
    creationTarget = target
    header = { type = "create", width = target.width, height = target.height }
  elseif panel.data.attach then
    local ok, context, rgba = pcall(captureFrame)
    if not ok then
      setStatus(context)
      return
    end
    header, bytes = context, rgba
  end
  header.type = header.type or "question"
  header.question = question
  pending = true
  setStatus("Consultando o Codex…")
  local ok = pcall(function()
    if bytes then
      socket:sendBinary(json.encode(header), "\n", bytes)
    else
      socket:sendText(json.encode(header))
    end
  end)
  if not ok then
    disconnect()
    setStatus("Não consegui enviar a pergunta. Reconecte o painel.")
  end
end

local function openChat()
  if panel then
    panel:close()
  end
  panel = Dialog{
    title = "Chat do Artista",
    resizeable = true,
    onclose = function()
      disconnect()
      heldCreation = nil
      panel = nil
    end,
  }
  panel:entry{ id = "token", label = "Código local", text = "", focus = true }
  panel:button{ id = "connect", text = "Conectar", onclick = connect }
  panel:newrow()
  panel:entry{ id = "question", label = "Pergunta", text = "" }
  panel:combobox{
    id = "mode", label = "Modo", option = "Analisar",
    options = { "Analisar", "Criar na camada vazia" },
    onchange = function()
      panel:modify{ id = "attach", visible = panel.data.mode == "Analisar" }
    end,
  }
  panel:newrow()
  panel:check{
    id = "attach", text = "Enviar frame ativo e vizinhos salvos ao Codex",
    selected = false,
  }
  panel:newrow()
  panel:button{ id = "send", text = "Enviar", enabled = false, onclick = sendQuestion }
  panel:newrow()
  panel:label{ id = "status", text = "Use o código mostrado no terminal do Chat do Artista." }
  for index = 1, replyLines do
    panel:newrow{ always = true }
    panel:label{ id = "reply" .. index, text = "", visible = false }
  end
  panel:newrow()
  panel:canvas{
    id = "preview", width = 96, height = 96, visible = false,
    onpaint = function(event)
      if heldCreation then
        local image = heldCreation.image
        event.context:drawImage(image, 0, 0, image.width, image.height,
                                0, 0, image.width * 3, image.height * 3)
      end
    end,
  }
  panel:newrow()
  panel:button{ id = "apply", text = "Aplicar à camada vazia", visible = false, onclick = applyDraft }
  panel:button{ id = "discard", text = "Descartar prévia", visible = false, onclick = function()
    showDraft(nil)
    displayReply("")
    setStatus("Prévia descartada.")
  end }
  panel:show{ wait = false, autoscrollbars = true }
end

function init(plugin)
  plugin:newCommand{
    id = "AsepriteMcpArtistChat",
    title = "MCP: Chat do Artista",
    group = "file_scripts",
    onclick = openChat,
  }
end

function exit(plugin)
  if panel then panel:close() end
end

return captureFrame, captureCreationTarget, creationImage, applyCreation
