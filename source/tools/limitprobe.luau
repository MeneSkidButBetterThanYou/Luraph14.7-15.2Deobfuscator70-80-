-- Limits probe: paste into a Script (Play mode, ServerScriptService) and a
-- LocalScript (StarterPlayerScripts); also runs offline: bin/luau tools/limitprobe.luau
local out = {}
local function p(k, v) out[#out + 1] = k .. "=" .. tostring(v) end
local function bsearch(test, lo, hi) -- largest n in [lo,hi] with test(n) true
	while lo < hi do
		local mid = (lo + hi + 1) // 2
		if test(mid) then lo = mid else hi = mid - 1 end
	end
	return lo
end
-- coroutine.wrap nesting
do
	local max = 0
	local function nest(n) max = n return coroutine.wrap(nest)(n + 1) end
	local ok, e = pcall(nest, 1)
	p("wrapnest.max", max) p("wrapnest.errlen", #tostring(e)) p("wrapnest.errtail", string.sub(tostring(e), -30))
end
do
	local max = 0
	local function nest(n) max = n local co = coroutine.create(nest) local ok, e = coroutine.resume(co, n + 1) if not ok then error(e, 0) end end
	local ok, e = pcall(nest, 1)
	p("resumenest.max", max) p("resumenest.err", e)
end
-- pcall nesting
do
	local d = 0
	local function pn(n) d = n local ok, e = pcall(pn, n + 1) if not ok and n == d - 0 then end return e end
	local e = pn(1)
	p("pcallnest.max", d)
end
do
	local d, msg = 0, nil
	local function pn(n) d = n local ok, e = pcall(pn, n + 1) if not ok and msg == nil then msg = e end end
	pn(1)
	p("pcallnest.firsterr", msg)
end
-- plain Lua recursion
do
	local d = 0
	local function r(n) d = n return 1 + r(n + 1) end
	local ok, e = pcall(r, 1)
	p("luarec.max", d) p("luarec.err", e)
end
do
	local d = 0
	local function r(n, a, b, c, e, f, g, h) d = n return 1 + r(n + 1, a, b, c, e, f, g, h) end
	pcall(r, 1)
	p("luarec8.max", d)
end
-- C recursion via string.gsub callback / table.sort comparator / tostring metamethod
do
	local d = 0
	local function g(n) d = n string.gsub("a", "a", function() g(n + 1) end) end
	local ok, e = pcall(g, 1)
	p("gsubrec.max", d) p("gsubrec.err", e)
end
do
	local d = 0
	local mt = {}
	mt.__index = function(t, k) d = k return setmetatable({}, mt)[k + 1] end
	local ok, e = pcall(function() return setmetatable({}, mt)[1] end)
	p("indexrec.max", d) p("indexrec.err", e)
end
-- unpack / select limits
p("unpack.max", bsearch(function(n) return (pcall(table.unpack, {}, 1, n)) end, 1, 1000000))
p("select.max", bsearch(function(n) local t = table.create(n, 1) return (pcall(function() return select("#", table.unpack(t)) end)) end, 1, 1000000))
p("table.create.max.ok", (pcall(table.create, 2 ^ 26)))
p("table.create.err", select(2, pcall(table.create, 2 ^ 31)))
p("buffer.create.err", select(2, pcall(buffer.create, 2 ^ 31)))
-- error message formats
p("err.call nil", select(2, pcall(function() local x x() end)))
p("err.index nil", select(2, pcall(function() local x return x.y end)))
p("err.arith", select(2, pcall(function() return {} + 1 end)))
p("err.concat", select(2, pcall(function() return {} .. "" end)))
p("err.compare", select(2, pcall(function() return {} < {} end)))
p("err.resume dead", select(2, coroutine.resume(coroutine.create(function() end)) and coroutine.resume((function() local c = coroutine.create(function() end) coroutine.resume(c) return c end)())))
p("isyieldable", coroutine.isyieldable())
p("running.main", select(2, coroutine.running()))
p("debug.info(1,s)", debug.info(1, "s"))
p("debug.info(1,l)", debug.info(1, "l"))
p("debug.info(2,s)", debug.info(2, "s"))
p("debug.info(2,f)", type((debug.info(2, "f"))))
p("debug.info(3,f)", type((debug.info(3, "f"))))
p("stackdepth", bsearch(function(n) return debug.info(n, "f") ~= nil end, 1, 300))
p("stackdepth.wrap", coroutine.wrap(function() return bsearch(function(n) return debug.info(n, "f") ~= nil end, 1, 300) end)())
p("traceback", (string.gsub(debug.traceback(), "\n", " | ")))
p("gcinfo>0", gcinfo() > 0)
print("LIMITPROBE-BEGIN\n" .. table.concat(out, "\n") .. "\nLIMITPROBE-END")
