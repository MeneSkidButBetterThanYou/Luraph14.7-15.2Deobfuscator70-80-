-- Prints the environment layout a script sees (pairs() order of every
-- library, raw env keys, member-error formats) in roblox_layout.txt's format.
-- Run through the harness; tools/layout_check.py diffs it with Roblox.
local function order(t)
	local ks = {}
	if type(t) == "table" then
		for k in pairs(t) do ks[#ks + 1] = tostring(k) end
	end
	return table.concat(ks, ",")
end
local env = getfenv()
local out = {}
for _, lib in ipairs({ "utf8", "math", "debug", "task", "string", "table", "coroutine", "bit32", "buffer", "os", "vector" }) do
	out[#out + 1] = "lib " .. lib .. " " .. order(env[lib])
end
local raw = {}
for k in pairs(env) do raw[#raw + 1] = tostring(k) end
table.sort(raw)
out[#out + 1] = "env " .. table.concat(raw, ",")
local ok, mt = pcall(getmetatable, env)
out[#out + 1] = "envmt " .. ((type(mt) == "table") and "open" or "locked")
local absent = {}
for _, n in ipairs({ "Drawing" }) do if env[n] == nil then absent[#absent + 1] = n end end
out[#out + 1] = "absent " .. table.concat(absent, ",")
local function err(f) local okk, e = pcall(f) return okk and ("OK " .. tostring(e)) or tostring(e) end
local q, uq = {}, {}
local probes = {
	UDim = function() return UDim.new(1, 2).Foo end, Rect = function() return Rect.new().Foo end,
	Path2DControlPoint = function() return Path2DControlPoint.new(UDim2.new()).Foo end,
	UDim2 = function() return UDim2.new().Foo end, Vector3 = function() return Vector3.new().Foo end,
	Vector2 = function() return Vector2.new().Foo end, CFrame = function() return CFrame.new().Foo end,
	Color3 = function() return Color3.new().Foo end, Random = function() return Random.new().Foo end,
}
for _, n in ipairs({ "UDim", "Rect", "Path2DControlPoint", "UDim2", "Vector3", "Vector2", "CFrame", "Color3", "Random" }) do
	local e = err(probes[n])
	if string.find(e, "'Foo'", 1, true) then q[#q + 1] = n else uq[#uq + 1] = n end
end
out[#out + 1] = "quoted " .. table.concat(q, ",")
out[#out + 1] = "unquoted " .. table.concat(uq, ",")
print("LAYOUTPROBE\n" .. table.concat(out, "\n") .. "\nLAYOUTPROBE-END")
