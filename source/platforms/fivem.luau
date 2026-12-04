-- FiveM / CitizenFX environment stubs (EXPERIMENTAL) for lifting Luraph-obfuscated
-- FiveM resources. Luraph is the same obfuscator on every platform, so the lifter needs
-- no new engine for FiveM; this only provides the platform's common globals as stubs so a
-- harness run that touches them does not crash on a nil call, and so the lift names them.
-- The natives are NOT meaningfully executed; this is for the offline decrypt/trace only.
-- Used via --cfg platform=fivem (harness prepends this to the prelude).
--
-- Prelude scope (set by envlog): G, genv, chain, raw (=R runtime), rawset, rprint.
local tgt = (chain and chain.execGenv) or genv or G
local function stub() end
local function set(name)
  if raw.rawget(tgt, name) == nil then rawset(tgt, name, stub) end
end
-- vector constructors (FiveM has them as globals)
rawset(tgt, "vector2", function(x, y) return { x = x, y = y } end)
rawset(tgt, "vector3", function(x, y, z) return { x = x, y = y, z = z } end)
rawset(tgt, "vector4", function(x, y, z, w) return { x = x, y = y, z = z, w = w } end)
rawset(tgt, "quat", function() return {} end)
-- Citizen table
rawset(tgt, "Citizen", {
  CreateThread = stub, CreateThreadNow = stub, Wait = stub, SetTimeout = stub,
  InvokeNative = stub, Trace = stub, Await = stub, SubmitBoundaryStart = stub,
})
-- exports: callable table that yields a stub for any resource/export
rawset(tgt, "exports", raw.setmetatable({}, {
  __index = function() return stub end,
  __call = function() return stub end,
}))
-- common global natives / helpers (only when the harness env lacks them)
local names = {
  "CreateThread", "Wait", "SetTimeout", "RegisterNetEvent", "AddEventHandler",
  "RemoveEventHandler", "TriggerEvent", "TriggerServerEvent", "TriggerClientEvent",
  "TriggerLatentServerEvent", "GetHashKey", "GetCurrentResourceName", "GetInvokingResource",
  "GetPlayerPed", "PlayerPedId", "PlayerId", "GetPlayers", "GetEntityCoords", "SetEntityCoords",
  "RequestModel", "HasModelLoaded", "PerformHttpRequest", "RegisterCommand", "RegisterKeyMapping",
  "IsControlPressed", "IsControlJustPressed", "DisableControlAction", "GetGameTimer",
  "SendNUIMessage", "RegisterNUICallback", "SetNuiFocus", "IsDuplicityVersion",
}
for _, n in raw.ipairs(names) do set(n) end
rprint("[platform] FiveM/CitizenFX stubs injected (experimental)")
