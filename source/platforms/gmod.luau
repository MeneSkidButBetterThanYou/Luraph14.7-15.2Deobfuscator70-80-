-- Garry's Mod (GLua) environment stubs (EXPERIMENTAL) for lifting Luraph-obfuscated GMod
-- addons. Luraph is the same obfuscator here as on Roblox/FiveM, so no new engine is needed;
-- this only stubs GMod's common Lua API so a harness run that touches those globals does not
-- crash, and so the lift names them. Globals are NOT meaningfully executed (offline decrypt/
-- trace only). Used via --cfg platform=gmod (harness prepends this to the prelude).
--
-- Prelude scope (set by envlog): G, genv, chain, raw (=R runtime), rawset, rprint.
local tgt = (chain and chain.execGenv) or genv or G
local function stub() end
-- table-shaped APIs: any member is a stub
local function stubtable()
  return raw.setmetatable({}, { __index = function() return stub end, __call = function() return stub end })
end
local tables = {
  "hook", "net", "surface", "draw", "render", "cam", "util", "ents", "player", "team",
  "concommand", "cvars", "timer", "file", "http", "sound", "gui", "input", "vgui",
  "mesh", "spawnmenu", "properties", "list", "language", "killicon", "numpad",
  "resource", "scripted_ents", "weapons", "effects", "halo", "umsg", "usermessage",
}
for _, n in raw.ipairs(tables) do
  if raw.rawget(tgt, n) == nil then rawset(tgt, n, stubtable()) end
end
-- function-shaped globals
local funcs = {
  "Vector", "Angle", "Color", "Material", "CreateConVar", "CreateClientConVar",
  "GetConVar", "LocalPlayer", "IsValid", "CurTime", "RealTime", "SysTime", "FrameTime",
  "RunConsoleCommand", "ScrW", "ScrH", "include", "AddCSLuaFile", "require", "SERVER",
  "CLIENT", "Entity", "Player", "EmitSound", "CreateSound", "NamedColor", "DrawText",
  "ClientsideModel", "RunString", "CompileString", "SortedPairs", "istable", "isfunction",
  "isstring", "isnumber", "isentity", "isvector", "isangle", "isbool", "tobool",
}
for _, n in raw.ipairs(funcs) do
  if raw.rawget(tgt, n) == nil then rawset(tgt, n, stub) end
end
-- constructors that return a plain table (so the script can read fields off them)
rawset(tgt, "Vector", function(x, y, z) return { x = x or 0, y = y or 0, z = z or 0 } end)
rawset(tgt, "Angle", function(p, y, r) return { p = p or 0, y = y or 0, r = r or 0 } end)
rawset(tgt, "Color", function(r, g, b, a) return { r = r or 0, g = g or 0, b = b or 0, a = a or 255 } end)
rprint("[platform] Garry's Mod (GLua) stubs injected (experimental)")
