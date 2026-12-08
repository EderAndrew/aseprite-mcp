local info = {
  -- app.version is an Aseprite Version object, so convert it to text for JSON.
  aseprite_version = tostring(app.version),
  lua_api_version = app.apiVersion,
}

print("ASEPRITE_MCP_DOCTOR " .. json.encode(info))
