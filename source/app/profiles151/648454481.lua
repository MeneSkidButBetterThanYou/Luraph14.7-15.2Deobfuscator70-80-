-- Round 39: the state a Grand Piece Online client is in once the game has loaded, as far as the
-- scripts ask for it before they start (found by reading where each offline run waits).
local lp = game:GetService("Players").LocalPlayer
local loaded = env.Instance.new("BoolValue")
loaded.Name = "Loaded"
loaded.Value = true
loaded.Parent = lp
lp:SetAttribute("inventoryVerified", true)
-- the game's own scripts set _G.loadingFinished when the loading screen is gone
local okr, renv = raw.pcall(env.getrenv)
if okr and raw.type(renv) == "table" and raw.type(raw.rawget(renv, "_G")) == "table" then
	raw.rawset(raw.rawget(renv, "_G"), "loadingFinished", true)
else
	rprint("[prelude] getrenv()._G is not a table here: " .. raw.tostring(okr) .. " " .. raw.type(renv))
end
