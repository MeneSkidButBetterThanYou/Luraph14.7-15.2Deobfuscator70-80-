--!nocheck
--[[
	envlog.luau - dynamic deobfuscation runtime (fake Roblox/executor environment).

	The Luraph VM cannot be read statically in any useful way (its bytecode is
	encrypted and its interpreter is split into hundreds of flattened state
	machine fragments), but everything the protected script *does* has to go
	through the environment it runs in. This runtime executes the script against
	a fake Roblox environment made of logging proxies and reconstructs readable
	Luau from the observed operations.

	harness.build_harness prepends locals before this file, e.g.:
		__SOURCE  : string  - the protected script
		__CONFIG  : table   - options (see CFG below)
]]

local CFG = __CONFIG or {}
local MAX_STMTS = CFG.max_stmts or 250000
local MAX_BLOCK = CFG.max_block or 25000
local MAX_WAITS = CFG.max_waits or 50
local MAX_DEPTH = CFG.max_depth or 24
local TIME_BUDGET = CFG.time_budget or 30

-- untouched references to the real globals
local R = {
	type = type, typeof = typeof, tostring = tostring, tonumber = tonumber,
	pairs = pairs, ipairs = ipairs, next = next, select = select,
	rawget = rawget, rawset = rawset, rawequal = rawequal, rawlen = rawlen,
	setmetatable = setmetatable, getmetatable = getmetatable,
	pcall = pcall, xpcall = xpcall, error = error,
	getfenv = getfenv, setfenv = setfenv, loadstring = loadstring,
	newproxy = newproxy, print = print, clock = os.clock,
	unpack = table.unpack, insert = table.insert, concat = table.concat,
	remove = table.remove, fmt = string.format, rep = string.rep,
	gsub = string.gsub, match = string.match, byte = string.byte,
	sub = string.sub, find = string.find, sort = table.sort,
	floor = math.floor, huge = math.huge, max = math.max, min = math.min, dinfo = debug.info,
}
if CFG.ptrace_drop then
	-- research (Round 31): --cfg ptrace_drop=tag1,tag2 drops those trace lines
	-- ("[index]" ...) while the rest of the ptrace path still runs
	local drop, print0 = {}, R.print
	for t in string.gmatch(CFG.ptrace_drop, "[^,]+") do drop["[" .. t .. "]"] = true end
	R.print = function(tag, ...)
		if drop[tag] then return end
		return print0(tag, ...)
	end
end
local REAL_G = R.getfenv(0)
local HARNESS_SRC0 = debug.info(1, "s")
R.hex = function(s)
	local alphabet = "0123456789abcdef"
	local segments, segmentCount = {}, 0
	for first = 1, #s, 4096 do
		local out = {}
		local last = math.min(#s, first + 4095)
		for i = first, last do
			local byte = R.byte(s, i)
			out[i - first + 1] = R.sub(alphabet, byte // 16 + 1, byte // 16 + 1)
				.. R.sub(alphabet, byte % 16 + 1, byte % 16 + 1)
		end
		segmentCount += 1
		segments[segmentCount] = R.concat(out)
	end
	return R.concat(segments)
end
local function rememberCreateDiagnostic(label, size, callNumber, recovered)
	if not CFG.buffer_diag and not CFG.lenient_create then return end
	local kind = R.type(size)
	if not recovered and kind == "number" and size >= 0 and size % 1 == 0 and size <= 2147483647 then return end
	CFG._create_diag = { label = label, kind = kind, size = R.tostring(size), call = callNumber,
		stack = debug.traceback(nil, 3), recovered = not not recovered }
	if recovered then CFG._create_recovery_count = (CFG._create_recovery_count or 0) + 1 end
end

-- native mode: the harness runs inside Roblox itself (Studio). Pure engine
-- objects then get a real twin, so values the engine computes (Path2D curve
-- math, datatype arithmetic, ...) are bit-exact. Output is collected and
-- returned by the chunk instead of printed.
local NATIVE = CFG.native and R.typeof(REAL_G.game) == "Instance"
local OUTBUF = {}
if NATIVE then
	R.print = function(...)
		local t = table.pack(...)
		for i = 1, t.n do t[i] = R.tostring(t[i]) end
		R.insert(OUTBUF, R.concat(t, "\t", 1, t.n))
		-- debug traces can be huge: keep only the tail (print_tail lines)
		if CFG.print_tail and #OUTBUF > 2 * CFG.print_tail then
			OUTBUF = table.move(OUTBUF, #OUTBUF - CFG.print_tail + 1, #OUTBUF, 1, {})
		end
	end
end
local START = R.clock()
if CFG.ptrace_flush then
	do
		local p0, n = R.print, 0
		R.print = function(...)
			n += 1
			if n > R.tonumber(CFG.ptrace_flush) then return p0(R.concat({ R.tostring((...)) , R.tostring((R.select(2, ...))), R.tostring((R.select(3, ...))), R.tostring((R.select(4, ...))) }, "\t") .. "\t@" .. R.fmt("%.3f", R.clock()) .. "\n" .. R.rep(" ", 4096)) end
			return p0(...)
		end
	end
end

-- sentinels used to unwind the script
local LOOP = R.setmetatable({}, { __tostring = function() return "<envlog: loop truncated>" end })
local ABORT = R.setmetatable({}, { __tostring = function() return "<envlog: budget exhausted>" end })
-- --cfg main_direct: the script's main thread yielded (coroutine.yield at top level):
-- in Roblox it stays suspended; here the main chunk stops there
local MAINYIELD = R.setmetatable({}, { __tostring = function() return "<envlog: main thread yielded>" end })
local TAMPER = R.setmetatable({}, { __tostring = function() return "<envlog: anti-tamper suppressed>" end })
local ABORT_REASON = nil
local tamperCount = 0
local TRIGGER, noteTrigger = nil, nil

---------------------------------------------------------------------------
-- output model
--   block = { lines = { stmt... }, waits = {...} }
--   stmt  = { text = "tokenised text" }
--         | { call = "tokenised call", res = proxy }
--         | { header = "tokenised", block = block }
--   Proxies are embedded in text as \1<id>\2, captured functions as \3<id>\4
--   so names can be decided after the run (only values that are actually used
--   get a local).
---------------------------------------------------------------------------
local ROOT = { lines = {}, waits = {} }
local STACK = { ROOT }
local stmtCount = 0

-- proto attribution (for folding repeated helpers, see fold.py): every
-- statement records which script functions (Luraph protos) were on the Lua
-- stack when it was emitted, outermost first, as "pid:invocation,...".
-- pf: closure -> proto (filled where Luraph makes closures), pid: proto -> id,
-- plast: id -> number of its latest entry (tells invocations apart)
local CHAIN = { pf = nil, pid = nil, plast = nil, H = {} }
-- superclasses (besides Instance) of the classes the harness models exactly
ISA_SUPER = {
	DataModel = { ServiceProvider = true },
	Workspace = { WorldRoot = true, Model = true, PVInstance = true },
	Players = {}, Lighting = {}, ReplicatedStorage = {}, CoreGui = {}, StarterGui = {},
	LocalScript = { Script = true, BaseScript = true, LuaSourceContainer = true },
}
-- Round 39: the operand array of a lazy constant table without key 0: t[-2] (second 15.1
-- layout, t[-1] is the decoder cache) or t[-1] (third layout, the cache is t[-2]): the one
-- with the longer array part. --cfg no_opkey_pick=true: always t[-2].
function CHAIN.opArray(v)
	local k2 = R.rawget(v, -2)
	if CFG.no_opkey_pick then return k2 end
	local k1 = R.rawget(v, -1)
	if R.type(k1) == "table" and R.type(k2) == "table" then
		return R.rawlen(k1) > R.rawlen(k2) and k1 or k2
	end
	return k2
end
function CHAIN.get()
	local pf, pid, plast = CHAIN.pf, CHAIN.pid, CHAIN.plast
	local parts = {}
	local lvl = 3
	local inner = nil
	local lastid = nil
	while true do
		local f = debug.info(lvl, "f")
		if f == nil then break end
		local proto = pf[f]
		local id = proto and pid[proto]
		if id then
			if id == 1 and #parts > 0 then inner = parts[1] end
			-- Round 37: a proto that recurses (Luraph 15.1's VM does, 20,000 frames deep) put
			-- the same "id:invocation" on the chain once per frame: 160 kB of marker per
			-- statement, built by 20,000 front inserts, and a trace fold.py could not format.
			-- Frames of the same proto in a row are one entry (they all carry plast[id]).
			if id ~= lastid then
				R.insert(parts, 1, id .. ":" .. R.tostring(plast[id]))
				lastid = id
			end
		end
		lvl += 1
	end
	-- the function the first proto (the VM root) called last: the script's
	-- main function when Luraph's bootstrap and the script share one VM
	-- (not a bootstrap probe helper: after it ran, the root itself emits more)
	CHAIN.seen = CHAIN.seen or {}
	if inner and parts[1] == "1:" .. R.tostring(plast[1]) then
		local c = R.tonumber(R.match(inner, "^(%d+):"))
		CHAIN.rootCallee = c
		CHAIN.seen[c] = CHAIN.seen[c] or "ok"
	elseif #parts == 1 and R.match(parts[1], "^1:") then
		CHAIN.rootEmits = true
		for c in R.next, CHAIN.seen do CHAIN.seen[c] = "probe" end
	end
	return R.concat(parts, ",")
end

local function curBlock()
	return STACK[#STACK]
end

local abortHits = 0
local function checkBudget()
	-- a plugin's end hook running script code after the run (ironbrew1's
	-- capture pushes never-run protos through the VM's closure maker)
	if CHAIN.unlimited then return end
	if ABORT_REASON then
		-- the script's pcall swallowed the abort and it kept going (a loop
		-- around pcall): leave its thread by yielding (runInBlock / the main
		-- runner treat an ABORT yield as the abort)
		abortHits += 1
		if abortHits > 1 and coroutine.isyieldable() and coroutine.running() ~= CHAIN.mainThread then
			coroutine.yield(ABORT)
		end
		R.error(ABORT, 0)
	end
	if stmtCount > MAX_STMTS then
		ABORT_REASON = "statement limit reached"
		R.error(ABORT, 0)
	end
	local now = R.clock()
	if now - START > TIME_BUDGET then
		ABORT_REASON = "time budget exhausted"
		R.error(ABORT, 0)
	end
	-- Round 60 (--cfg run_mem_mb=N, default 3072): a script that allocates without end
	-- (maru.txt: the trace could not even be written, "not enough memory" in render)
	if stmtCount % 64 == 0 and gcinfo() > (CFG.run_mem_mb or 3072) * 1024 then
		ABORT_REASON = "memory limit reached (the script keeps allocating)"
		R.error(ABORT, 0)
	end
	-- heartbeat (harness.run_once): the pipe is block-buffered, so the padding
	-- pushes it out; a run without one for a while is stuck in pure script code
	if CFG.heartbeat and now - (CFG._hb or START) > CFG.heartbeat then
		CFG._hb = now
		R.print("\0HB\n" .. R.rep(" ", 16384))
	end
end

local function emit(stmt)
	checkBudget()
	if CHAIN.syncGenv and not CHAIN.syncing then CHAIN.syncGenv() end
	local b = curBlock()
	if b.stopped then
		b.stopped += 1
		if b.stopped > 200 then
			ABORT_REASON = "a stopped loop kept running (its error was caught by the script)"
			R.error(ABORT, 0)
		end
		R.error(LOOP, 0)
	end
	stmtCount += 1
	if CHAIN.pf then stmt.chain = CHAIN.get() end
	R.insert(b.lines, stmt)
	-- flat per-thread tape (see onWait): the loop detector must see through
	-- blocks that never closed (a `for` over a stand-in object left by `break`)
	for i = #STACK, 1, -1 do
		local rb = STACK[i]
		if rb.isRoot or i == 1 then
			rb.tape = rb.tape or {}
			R.insert(rb.tape, { stmt = stmt, block = b, depth = #STACK })
			break
		end
	end
	if #b.lines > MAX_BLOCK then
		R.insert(b.lines, { text = "-- [envlog] block truncated after " .. MAX_BLOCK .. " statements" })
		b.stopped = 0
		R.error(LOOP, 0)
	end
	return stmt
end

local function comment(s)
	return emit({ text = "-- " .. s })
end

---------------------------------------------------------------------------
-- proxies
---------------------------------------------------------------------------
local INFO = R.setmetatable({}, { __mode = "k" })
local BYID = {}
local nextId = 0
local PMT = {} -- shared metamethods, copied into each proxy's own metatable
local isMethodName, methodFn
local METHODP_REF

local function isP(v)
	return R.type(v) == "userdata" and INFO[v] ~= nil
end

local function newP(info)
	nextId += 1
	info.id = nextId
	info.children = {}
	info.props = {}
	local p = R.newproxy(true)
	local mt = R.getmetatable(p)
	for k, f in PMT do
		mt[k] = f
	end
	INFO[p] = info
	BYID[nextId] = p
	return p
end

local function tok(p)
	return "\1" .. INFO[p].id .. "\2"
end

local function isIdent(s)
	return R.type(s) == "string" and R.match(s, "^[%a_][%w_]*$") ~= nil and not ({
		["and"] = 1, ["break"] = 1, ["do"] = 1, ["else"] = 1, ["elseif"] = 1, ["end"] = 1,
		["false"] = 1, ["for"] = 1, ["function"] = 1, ["if"] = 1, ["in"] = 1, ["local"] = 1,
		["nil"] = 1, ["not"] = 1, ["or"] = 1, ["repeat"] = 1, ["return"] = 1, ["then"] = 1,
		["true"] = 1, ["until"] = 1, ["while"] = 1, ["continue"] = 1,
	})[s]
end

local function quote(s)
	local out = R.gsub(s, '[%c"\\\128-\255]', function(c)
		if c == "\n" then return "\\n" end
		if c == "\t" then return "\\t" end
		if c == "\r" then return "\\r" end
		if c == '"' then return '\\"' end
		if c == "\\" then return "\\\\" end
		local b = R.byte(c)
		if b >= 128 then return c end -- keep UTF-8 as-is
		-- Round 37: three digits. Byte 31 before "24NOADMIN" was written as a backslash, 31 and
		-- then the text, which reads back as byte 312 (a malformed escape), and one such string
		-- made the whole trace unparseable for the passes that format it.
		return R.fmt("\\%03d", b)
	end)
	return '"' .. out .. '"'
end

local function fmtNumber(n)
	if n ~= n then return "0/0" end
	if n == R.huge then return "math.huge" end
	if n == -R.huge then return "-math.huge" end
	if n == R.floor(n) and n > -1e15 and n < 1e15 then
		return R.fmt("%d", n)
	end
	local s = R.fmt("%.14g", n)
	if R.tonumber(s) ~= n then s = R.fmt("%.17g", n) end
	return s
end

local fmt -- forward
local genvTable -- forward
local genvMiss -- forward
local GENVNAME = R.setmetatable({}, { __mode = "k" }) -- getgenv()-style table -> label
local captureFunction -- forward
local FNAME = R.setmetatable({}, { __mode = "k" }) -- native-looking function -> source text
local CFUNCS = R.setmetatable({}, { __mode = "k" }) -- functions that must pass as C closures
local CNAME = R.setmetatable({}, { __mode = "k" }) -- their debug.info "n" names
local THREADP = R.setmetatable({}, { __mode = "k" }) -- spawned thread -> proxy used when printing it

-- getfenv(cfunction) returns the calling thread's globals in Roblox, but our
-- stand-ins for C functions are Lua closures whose environment is the harness.
-- So each one is handed out as a trampoline without globals whose environment
-- is set to the script's globals once they exist (same source as the harness,
-- so stack views still collapse it).
local MKTRAMP = R.loadstring("local impl = ... return function(...) return impl(...) end", "=" .. HARNESS_SRC0)
local TRAMPS = {}
local TRAMP_ENV = nil
local function tramp(impl)
	local t = MKTRAMP(impl)
	if TRAMP_ENV then R.setfenv(t, TRAMP_ENV) else R.insert(TRAMPS, t) end
	return t
end

local function keySuffix(k)
	if isIdent(k) then
		return "." .. k
	end
	return "[" .. fmt(k) .. "]"
end

local ENV -- forward

function fmt(v, depth, seen)
	local t = R.type(v)
	if t == "nil" then return "nil" end
	if t == "boolean" then return R.tostring(v) end
	if t == "number" then return fmtNumber(v) end
	if t == "string" then return quote(v) end
	if t == "userdata" then
		if INFO[v] then return tok(v) end
		return "nil --[[userdata]]"
	end
	if t == "function" then
		if FNAME[v] then return FNAME[v] end
		if METHODP_REF and METHODP_REF[v] then return tok(METHODP_REF[v]) end
		return captureFunction(v)
	end
	if t == "table" then
		if v == ENV then return "getfenv()" end
		if GENVNAME[v] then return GENVNAME[v] end
		depth = depth or 0
		seen = seen or {}
		if seen[v] then return "{ --[[cycle]] }" end
		if depth > 6 then return "{ --[[...]] }" end
		seen[v] = true
		local parts = {}
		local n = 0
		for i = 1, 1e9 do
			local x = R.rawget(v, i)
			if x == nil then break end
			n = i
			R.insert(parts, fmt(x, depth + 1, seen))
		end
		local keys = {}
		for k in R.next, v do
			if not (R.type(k) == "number" and k >= 1 and k <= n and k % 1 == 0) then
				R.insert(keys, k)
			end
		end
		-- hash order is lost; use the order people write: title first, callbacks last
		local function rank(k)
			local x = R.rawget(v, k)
			if R.type(x) == "function" then return 4 end
			if k == "Title" or k == "Name" or k == "Text" then return 1 end
			if k == "Desc" or k == "Description" or k == "Content" then return 2 end
			return 3
		end
		R.sort(keys, function(a, b)
			local ta, tb = R.type(a), R.type(b)
			if ta ~= tb then return ta < tb end
			if ta == "string" then
				local ra, rb = rank(a), rank(b)
				if ra ~= rb then return ra < rb end
				return a < b
			end
			if ta == "number" then return a < b end
			return false
		end)
		for _, k in keys do
			local key = isIdent(k) and k or ("[" .. fmt(k, depth + 1, seen) .. "]")
			local x = R.rawget(v, k)
			-- UI library callbacks also get a run with `false` (see captureFunction)
			if k == "Callback" and R.type(x) == "function" then CFG._cbtry = true end
			R.insert(parts, key .. " = " .. fmt(x, depth + 1, seen))
			CFG._cbtry = nil
		end
		seen[v] = nil
		if #parts == 0 then return "{}" end
		local flat = "{ " .. R.concat(parts, ", ") .. " }"
		if #flat <= 100 and not R.find(flat, "\3", 1, true) then return flat end
		local ind = R.rep("\t", depth + 1)
		return "{\n" .. ind .. R.concat(parts, ",\n" .. ind) .. "\n" .. R.rep("\t", depth) .. "}"
	end
	if t == "vector" then
		return "Vector3.new(" .. fmtNumber(v.x) .. ", " .. fmtNumber(v.y) .. ", " .. fmtNumber(v.z) .. ")"
	end
	if t == "buffer" then return "buffer.create(" .. buffer.len(v) .. ")" end
	if t == "thread" and THREADP[v] then return tok(THREADP[v]) end
	return "nil --[[" .. t .. "]]"
end

local function fmtArgs(...)
	local n = R.select("#", ...)
	local parts = {}
	for i = 1, n do
		parts[i] = fmt((R.select(i, ...)))
	end
	return R.concat(parts, ", ")
end

-- proxy constructors ------------------------------------------------------
local function globalP(name, tname)
	return newP({ kind = "name", name = name, tname = tname or "Instance" })
end

local function exprP(text, tname, hint)
	return newP({ kind = "expr", text = text, tname = tname or "Instance", hint = hint })
end

---------------------------------------------------------------------------
-- Roblox API data (gen_roblox.py): enums with values and, per class, which
-- names are methods, events and properties
---------------------------------------------------------------------------
local API = { enums = {}, classes = {} }
do
	local src = __ROBLOX or { enums = "", classes = "" }
	for ename, items in string.gmatch(src.enums, "([%w_]+):([^;]*)") do
		local e = { name = ename, items = {}, byName = {}, byValue = {} }
		for iname, v in string.gmatch(items, "([%w_]+)=(%-?%d+)") do
			local item = { Name = iname, Value = R.tonumber(v) }
			R.insert(e.items, item)
			e.byName[iname] = item
			if e.byValue[item.Value] == nil then e.byValue[item.Value] = item end
		end
		API.enums[ename] = e
	end
	for cname, super, fns, evs, props in string.gmatch(src.classes, "([%w_]+)<([%w_]*)|([^|]*)|([^|]*)|([^;]*)") do
		local c = { super = super ~= "" and super or nil, m = {}, e = {}, p = {} }
		for x in string.gmatch(fns, "[^,]+") do c.m[x] = true end
		for x in string.gmatch(evs, "[^,]+") do c.e[x] = true end
		for x in string.gmatch(props, "[^,]+") do
			local name, vt = R.match(x, "^([^:]+):?(.*)$")
			c.p[name] = vt ~= "" and vt or true
		end
		API.classes[cname] = c
	end
end

local function memberKind(cls, k)
	local guard = 0
	while cls and guard < 32 do
		guard += 1
		local c = API.classes[cls]
		if not c then return nil end
		if c.m[k] then return "method" end
		if c.e[k] then return "event" end
		if c.p[k] then return "prop" end
		cls = c.super
	end
	return nil
end

-- value type of a property ("float", "Vector3", ...) or nil
local function propType(cls, k)
	local guard = 0
	while cls and guard < 32 do
		guard += 1
		local c = API.classes[cls]
		if not c then return nil end
		local v = c.p[k]
		if v then return v ~= true and v or nil end
		cls = c.super
	end
	return nil
end

-- Unknown values must still behave like their type: Luau refuses to compare
-- a userdata with a number before looking at metamethods, so numeric
-- properties and datatype components are plain numbers (plausible defaults).
local NUMERIC_T = { float = true, double = true, int = true, int64 = true, int32 = true, int16 = true, number = true }
local NUM_DEFAULT = { Health = 100, MaxHealth = 100, WalkSpeed = 16, JumpPower = 50, JumpHeight = 7.2,
	HipHeight = 2, Gravity = 196.2, FieldOfView = 70, MaxSlopeAngle = 89, TimePosition = 0, Volume = 0.5,
	TimeLength = 1, Speed = 1, Brightness = 1, Range = 16, Size = 1 }
-- game ids are positive integers in a live server (scripts validate
-- `tostring(game.GameId):match("^[1-9][0-9]*$")`); --cfg game_id=/place_id=
-- pick the game a game-locked script expects
NUM_DEFAULT.GameId = R.tonumber(CFG.game_id) or 1
NUM_DEFAULT.PlaceId = R.tonumber(CFG.place_id) or 1818
NUM_DEFAULT.CreatorId = R.tonumber(CFG.creator_id) or 1
NUM_DEFAULT.PlaceVersion = 1
local DT_MEMBERS = {
	Vector3 = { X = "n", Y = "n", Z = "n", Magnitude = "n", Unit = "Vector3" },
	Vector2 = { X = "n", Y = "n", Magnitude = "n", Unit = "Vector2" },
	CFrame = { X = "n", Y = "n", Z = "n", Position = "Vector3", p = "Vector3", LookVector = "Vector3",
		RightVector = "Vector3", UpVector = "Vector3", XVector = "Vector3", YVector = "Vector3", ZVector = "Vector3",
		Rotation = "CFrame" },
	UDim2 = { X = "UDim", Y = "UDim", Width = "UDim", Height = "UDim" },
	UDim = { Scale = "n", Offset = "n" },
	Color3 = { R = "n", G = "n", B = "n" },
	NumberRange = { Min = "n", Max = "n" },
	Rect = { Width = "n", Height = "n", Min = "Vector2", Max = "Vector2" },
}

-- class of well-known properties / child names
local PROP_CLASS = {
	LocalPlayer = "Player", Character = "Model", CurrentCamera = "Camera", PlayerGui = "PlayerGui",
	Backpack = "Backpack", PrimaryPart = "Part", HumanoidRootPart = "Part", Head = "Part", Torso = "Part",
	UpperTorso = "MeshPart", LowerTorso = "MeshPart", PlayerScripts = "PlayerScripts", Terrain = "Terrain",
	leaderstats = "Folder", Animator = "Animator",
}

local function childClass(pi, key)
	if R.type(key) ~= "string" then return nil end
	if PROP_CLASS[key] then return PROP_CLASS[key] end
	if pi.className and memberKind(pi.className, key) == "prop" then return nil end
	if API.classes[key] and not API.enums[key] then return key end
	return nil
end

local function indexP(parent, key)
	local pi = INFO[parent]
	local c = pi.children[key]
	if c then return c end
	c = newP({ kind = "index", parent = parent, key = key,
		tname = pi.childT or "Instance",
		hint = R.type(key) == "string" and key or nil, ns = pi.ns,
		className = pi.tname == "Instance" and childClass(pi, key) or nil })
	pi.children[key] = c
	return c
end

-- Enum / EnumType / EnumItem objects with the real names and values
local enumRoot -- set once E.Enum exists
local function enumType(name)
	local c = INFO[enumRoot].children[name]
	if c then return c end
	c = indexP(enumRoot, name)
	INFO[c].tname = "Enum"
	INFO[c].enumName = name
	INFO[c].className = nil
	return c
end
local function enumItem(ename, iname)
	local et = enumType(ename)
	local c = INFO[et].children[iname]
	if c then return c end
	local item = API.enums[ename].byName[iname]
	c = indexP(et, iname)
	local info = INFO[c]
	info.tname = "EnumItem"
	info.enumName = ename
	info.className = nil
	info.props.Name = iname
	info.props.Value = item.Value
	info.props.EnumType = et
	return c
end

---------------------------------------------------------------------------
-- native twins (NATIVE only): proxy -> real engine value. Only pure objects
-- get one (datatypes, GUI instances, Path2D); services, remotes and the rest
-- of the game stay fake, so the script cannot reach the real place.
---------------------------------------------------------------------------
local REALV = R.setmetatable({}, { __mode = "k" })
-- raised by a datatypes.luau model for what it doesn't cover (stay symbolic)
CHAIN.DT_UNSUPPORTED = __ROBLOX and __ROBLOX.datatypes and __ROBLOX.datatypes.UNSUPPORTED
local NOREAL = R.setmetatable({}, { __tostring = function() return "<envlog: no native twin>" end })

local function unwrap(v, depth)
	if isP(v) then
		local r = REALV[v]
		if r == nil and NATIVE and INFO[v] and INFO[v].tname == "EnumItem" then
			-- Studio: the real enum item (e.g. CFrame:ToEulerAngles(Enum.RotationOrder.XYZ)
			-- used to fall back to a proxy result, so the script got no numbers)
			local info = INFO[v]
			local ok, e = R.pcall(function() return Enum[info.enumName][info.props.Name] end)
			if ok and e ~= nil then return e end
		end
		if r == nil then R.error(NOREAL, 0) end
		return r
	elseif R.type(v) == "table" and depth < 3 then
		local t = {}
		for k, x in R.pairs(v) do t[unwrap(k, depth + 1)] = unwrap(x, depth + 1) end
		return t
	elseif R.type(v) == "function" or R.type(v) == "thread" then
		R.error(NOREAL, 0) -- never hand script functions to the engine
	end
	return v
end
-- packed args -> packed real args, or nil if something has no twin
local function unwrapArgs(args)
	local ok, out = R.pcall(function()
		local o = { n = args.n }
		for i = 1, args.n do o[i] = unwrap(args[i], 0) end
		return o
	end)
	if ok then return out end
	if out ~= NOREAL then R.error(out, 0) end
	return nil
end
-- is `v` (proxy or plain value) available as a real value?
local function realOf(v)
	if isP(v) then return REALV[v], REALV[v] ~= nil end
	if R.type(v) == "table" or R.type(v) == "function" then return nil, false end
	return v, true
end

local PLAIN_T = { number = true, string = true, boolean = true, ["nil"] = true, vector = true }
local function nativeClass(inst)
	return inst:IsA("GuiBase") or inst:IsA("UIBase")
end
-- turn a real engine value into what the script should see; `text` is the
-- source expression that produced it. Returns (value, true) or (nil, false)
-- when the value cannot be represented (the caller falls back to a proxy).
local function wrapReal(r, text, hint, depth)
	local t = R.type(r)
	if PLAIN_T[t] then
		if CFG.dt_log then
			-- --cfg dt_log=true: every plain value an engine datatype hands the script
			-- (diff Studio against offline to find a datatype model that is off)
			CHAIN.dtLog = CHAIN.dtLog or {}
			R.insert(CHAIN.dtLog, R.tostring(text) .. "\t" .. (t == "number" and R.fmt("%.17g", r)
				or t == "vector" and R.fmt("%.17g,%.17g,%.17g", r.x, r.y, r.z) or R.tostring(r)))
		end
		return r, true
	end
	local tt = R.typeof(r)
	if tt == "userdata" and not NATIVE then tt = __ROBLOX.datatypes.typeOf(r) or tt end
	if tt == "EnumItem" then
		local ename = R.tostring(r.EnumType)
		if API.enums[ename] and API.enums[ename].byName[r.Name] then return enumItem(ename, r.Name), true end
		return nil, false
	end
	if tt == "Instance" or tt == "RBXScriptSignal" or tt == "RBXScriptConnection" or t == "function" or t == "thread" then
		return nil, false
	end
	if t == "table" then
		if (depth or 0) > 2 then return nil, false end
		local out = {}
		for k, x in R.pairs(r) do
			local w, ok = wrapReal(x, text .. "[" .. fmt(k) .. "]", hint, (depth or 0) + 1)
			if not ok then return nil, false end
			out[k] = w
		end
		return out, true
	end
	local p = exprP(text, tt, hint)
	REALV[p] = r
	return p, true
end
-- give a freshly made datatype proxy its twin: lib[k](...) or lib[k]
-- (offline: a datatypes.luau model value, when that type has a model)
local function attachReal(p, libName, k, call, ...)
	local lib
	if NATIVE then
		lib = REAL_G[libName]
	else
		lib = __ROBLOX and __ROBLOX.datatypes and __ROBLOX.datatypes[libName]
		if R.type(lib) ~= "table" then return end
	end
	if lib == nil then return end
	local u = unwrapArgs(table.pack(...))
	if not u then return end
	local ok, r = R.pcall(function()
		local f = lib[k]
		if call then return f(R.unpack(u, 1, u.n)) end
		return f
	end)
	if ok and r ~= nil and R.type(r) ~= "table" then REALV[p] = r end
end

---------------------------------------------------------------------------
-- Path2D replay cache: a Studio run records what the engine answered for
-- every Path2D method call; offline runs replay those answers (__P2D).
---------------------------------------------------------------------------
local P2D_LOG = {}
local P2D_MISS = false -- offline run needed a Path2D answer nobody recorded
local function p2dKey(name, args, sinfo)
	-- a script can build several curves: answers of the 2nd, 3rd... Path2D (in
	-- query order) get a "#n|" prefix so they do not replay the first curve's
	local parts = { name }
	if sinfo then
		if not sinfo.p2dIdx then
			CHAIN.p2dN = (CHAIN.p2dN or 0) + 1
			sinfo.p2dIdx = CHAIN.p2dN
		end
		if sinfo.p2dIdx > 1 then parts[1] = "#" .. sinfo.p2dIdx .. "|" .. name end
	end
	for i = 1, args.n do
		local a = args[i]
		parts[#parts + 1] = R.type(a) == "number" and R.fmt("%.17g", a) or R.tostring(R.typeof(a))
	end
	return R.concat(parts, "|")
end
local function p2dEncode(v)
	local t = R.typeof(v)
	if t == "number" then return R.fmt("n:%.17g", v) end
	if t == "UDim2" then return R.fmt("u:%.17g,%.17g,%.17g,%.17g", v.X.Scale, v.X.Offset, v.Y.Scale, v.Y.Offset) end
	if t == "Vector2" then return R.fmt("v:%.17g,%.17g", v.X, v.Y) end
	if t == "Rect" then return R.fmt("r:%.17g,%.17g,%.17g,%.17g", v.Min.X, v.Min.Y, v.Max.X, v.Max.Y) end
	if t == "nil" then return "z:" end
	return nil
end
local function p2dDecode(str, text)
	local kind, rest = R.match(str, "^(%a):(.*)$")
	if kind == "n" then return R.tonumber(rest) end
	if kind == "z" then return nil end
	local nums = {}
	for x in string.gmatch(rest, "[^,]+") do nums[#nums + 1] = R.tonumber(x) end
	if kind == "u" then
		local p = exprP(text, "UDim2", "position")
		local xs = exprP(text .. ".X", "UDim", "X")
		INFO[xs].props.Scale, INFO[xs].props.Offset = nums[1], nums[2]
		local ys = exprP(text .. ".Y", "UDim", "Y")
		INFO[ys].props.Scale, INFO[ys].props.Offset = nums[3], nums[4]
		INFO[p].props.X, INFO[p].props.Y = xs, ys
		INFO[p].props.Width, INFO[p].props.Height = xs, ys
		return p
	end
	if kind == "r" then
		local p = exprP(text, "Rect", "rect")
		local lo = exprP(text .. ".Min", "Vector2", "min")
		INFO[lo].props.X, INFO[lo].props.Y = nums[1], nums[2]
		local hi = exprP(text .. ".Max", "Vector2", "max")
		INFO[hi].props.X, INFO[hi].props.Y = nums[3], nums[4]
		INFO[p].props.Min, INFO[p].props.Max = lo, hi
		INFO[p].props.Width, INFO[p].props.Height = nums[3] - nums[1], nums[4] - nums[2]
		return p
	end
	if kind == "v" then
		local p = exprP(text, "Vector2", "vector")
		INFO[p].props.X, INFO[p].props.Y = nums[1], nums[2]
		INFO[p].props.Magnitude = math.sqrt(nums[1] * nums[1] + nums[2] * nums[2])
		return p
	end
	return nil
end

-- a call whose result gets a local only if the result is used later
local function callP(text, hint, tname, force)
	local p = newP({ kind = "call", tname = tname or "Instance", hint = hint })
	local st = emit({ call = text, res = p })
	INFO[p].stmt = st
	if force then INFO[p].forceVar = true end
	return p
end

---------------------------------------------------------------------------
-- callback capture
---------------------------------------------------------------------------
local FUNCS = {} -- function -> fid
local FREC = {} -- fid -> { params, block }
local nextFid = 0
local captureDepth = 0
local paramCounter = {}

local function paramName(base)
	paramCounter[base] = (paramCounter[base] or 0) + 1
	local n = paramCounter[base]
	return n == 1 and base or (base .. n)
end

local popTo -- forward

local lastThread = nil

-- Callbacks (task.spawn, event handlers, ...) run in a thread of their own, as
-- they do in Roblox; Luraph checks this by closing a thread it captured with
-- coroutine.running() inside a spawned function.
local function runInBlock(block, fn, ...)
	block.isRoot = true
	R.insert(STACK, block)
	local level = #STACK
	captureDepth += 1
	local th = R.type(fn) == "thread" and fn or coroutine.create(fn)
	lastThread = th
	local res = table.pack(coroutine.resume(th, ...))
	if res[1] and res[2] == ABORT and coroutine.status(th) == "suspended" then res = { false, ABORT, n = 2 } end
	captureDepth -= 1
	popTo(level - 1)
	if not res[1] then
		local err = res[2]
		if err == ABORT then
			R.insert(block.lines, { text = "-- [envlog] trace budget ran out here: " .. R.tostring(ABORT_REASON) })
			R.error(ABORT, 0)
		elseif err == TAMPER then
			if CFG.debug_tamper then R.print("[tamper-in-block]", debug.traceback()) end
			R.insert(block.lines, { text = "-- [envlog] Luraph integrity-check thread (anti-tamper) suppressed here" })
		elseif err ~= LOOP then
			R.insert(block.lines, { text = "-- [envlog] error: " .. R.gsub(R.tostring(err), "\n", " ") })
		end
	end
	return res
end

-- Runs `fn` with fresh parameter proxies and returns a token standing for
-- `function(params) <recorded body> end`.
local DEFERRED = {}
-- event handlers: recorded after the main script, never while it runs (Luraph
-- connects tamper responses to signals that must not fire, e.g.
-- game.DescendantRemoving; running those early looks like tampering)
local HANDLERS = {}

function captureFunction(fn, names, args, defer)
	local fid = FUNCS[fn]
	if fid and not defer then return "\3" .. fid .. "\4" end
	nextFid += 1
	fid = nextFid
	FUNCS[fn] = fid
	local rec = { params = {}, block = { lines = {}, waits = {} } }
	FREC[fid] = rec
	if captureDepth >= MAX_DEPTH then
		R.insert(rec.block.lines, { text = "-- [envlog] nesting too deep" })
		return "\3" .. fid .. "\4"
	end
	local callArgs = {}
	if args then
		callArgs = args
		rec.params = { "..." }
	else
		names = names or { "...", "..." }
		local vararg = names[1] == "..."
		for i, nm in names do
			local pn = vararg and paramName("arg") or paramName(nm)
			rec.params[i] = pn
			callArgs[i] = newP({ kind = "name", gen = true, name = pn, tname = "Instance" })
		end
	end
	if defer == "handler" then
		R.insert(HANDLERS, { rec = rec, fn = fn, args = callArgs, n = args and args.n or #callArgs })
		return "\3" .. fid .. "\4"
	end
	if defer then
		-- task.delay / task.defer: the thread exists now but only runs after the
		-- main script, and only if nothing cancelled it in the meantime
		local th = coroutine.create(fn)
		lastThread = th
		R.insert(DEFERRED, { rec = rec, thread = th, args = callArgs, n = args and args.n or #callArgs, due = defer })
		return "\3" .. fid .. "\4"
	end
	local tryAlt = CFG._cbtry and not args
	CFG._cbtry = nil
	local res = runInBlock(rec.block, fn, R.unpack(callArgs, 1, args and args.n or #callArgs))
	-- a UI callback (Toggle etc.) ran with a truthy stand-in; run it again with
	-- `false` so the "off" path is recorded too. Kept only if that run finishes
	-- cleanly (sliders, dropdowns ... fail on a boolean and are left as they were).
	if tryAlt and res[1] and #callArgs >= 1 then
		local alt = { lines = {}, waits = {} }
		local r2 = runInBlock(alt, fn, false, R.unpack(callArgs, 2, #callArgs))
		local clean = r2[1]
		for _, s in alt.lines do
			if s.text and R.find(s.text, "-- [envlog]", 1, true) then clean = false end
		end
		if clean then
			rec.alt = alt
			local pn = "state" -- each callback is its own scope
			INFO[callArgs[1]].name = pn
			rec.params[1] = pn
		end
	end
	return "\3" .. fid .. "\4"
end

local function runHandlers()
	local i = 1
	while i <= #HANDLERS do
		local h = HANDLERS[i]
		i += 1
		popTo(1)
		local ok, err = R.pcall(runInBlock, h.rec.block, h.fn, R.unpack(h.args, 1, h.n))
		if not ok and err == ABORT then return end
	end
end

local function runDeferred()
	while #DEFERRED > 0 do
		table.sort(DEFERRED, function(a, b) return a.due < b.due end)
		local d = R.remove(DEFERRED, 1)
		if coroutine.status(d.thread) == "suspended" then
			local ok, err = R.pcall(runInBlock, d.rec.block, d.thread, R.unpack(d.args, 1, d.n))
			if not ok and err == ABORT then return end
		else
			R.insert(d.rec.block.lines, { text = "-- [envlog] cancelled before it ran" })
		end
	end
end

-- --cfg wait_runs_deferred=true (research, Round 21): when the MAIN thread
-- yields (Signal:Wait(), task.wait()), Roblox runs the other threads that are
-- due before it comes back: task.defer callbacks, task.spawn threads past
-- their task.wait(0), short task.delay timers. Luraph 15.1 starts an
-- integrity thread that way and then waits on signals in the main thread, so
-- offline those threads ran only after the main script, i.e. never before the
-- payload decode. `horizon` is the latest `due` (relative time) to run now.
-- (a CHAIN field, not a local: the main chunk is at Luau's 200-locals limit)
CHAIN.runDeferredDue = function(horizon)
	if not CFG.wait_runs_deferred or #DEFERRED == 0 or CHAIN.deferRunning then return end
	CHAIN.deferRunning = true
	table.sort(DEFERRED, function(a, b) return a.due < b.due end)
	local i = 1
	while i <= #DEFERRED do
		local d = DEFERRED[i]
		if d.due <= horizon and d.thread ~= coroutine.running() then
			R.remove(DEFERRED, i)
			if coroutine.status(d.thread) == "suspended" then
				if CFG.wait_runs_log then R.print(string.char(0) .. "DEFRUN due=" .. R.tostring(d.due)) end
				local ok, err = R.pcall(runInBlock, d.rec.block, d.thread, R.unpack(d.args, 1, d.n))
				if not ok and err == ABORT then
					CHAIN.deferRunning = nil
					R.error(ABORT, 0)
				end
			else
				R.insert(d.rec.block.lines, { text = "-- [envlog] cancelled before it ran" })
			end
		else
			i += 1
		end
	end
	CHAIN.deferRunning = nil
end

---------------------------------------------------------------------------
-- open-ended blocks (for ... in pairs(proxy) do)
---------------------------------------------------------------------------
function popTo(level)
	while #STACK > level do
		local b = STACK[#STACK]
		STACK[#STACK] = nil
		if b.onClose then b.onClose() end
	end
end

-- structural signature of a stand-in value: how it was made, with the values
-- it was made from expanded (names stay names), so the n-th
-- `Character:GetChildren()` of a farm loop matches the first one
function CHAIN.valueSig(p, depth)
	local info = INFO[p]
	if not info then return "?" end
	depth = depth or 0
	if depth > 6 then return "#" end
	local text
	if info.kind == "name" then return "N:" .. R.tostring(info.name) end
	if info.kind == "index" then return CHAIN.valueSig(info.parent, depth + 1) .. "." .. R.tostring(info.key) end
	if info.kind == "call" then text = info.stmt and info.stmt.call
	elseif info.kind == "expr" then text = info.text end
	if R.type(text) ~= "string" then return "K:" .. R.tostring(info.kind) .. ":" .. R.tostring(info.id) end
	return (R.gsub(text, "\1(%d+)\2", function(id)
		local q = BYID[R.tonumber(id)]
		return "<" .. (q and CHAIN.valueSig(q, depth + 1) or "?") .. ">"
	end))
end

local function iterProxy(p, how)
	local state = 0
	local kp, vp
	local myBlock
	return function()
		state += 1
		if state == 1 then
			-- a loop the script left with `break` never asks for its next
			-- element, so its block stays open; when the same loop starts
			-- again (the next pass of an outer `while`), close the stale one
			-- first, or every pass nests one level deeper
			local sig = (how or "") .. "|" .. CHAIN.valueSig(p)
			for i = 2, #STACK do
				if STACK[i].iterSig == sig then
					popTo(i - 1)
					break
				end
			end
			local b = { lines = {}, waits = {}, iterSig = sig }
			myBlock = b
			kp = newP({ kind = "name", gen = true, name = paramName(how == "ipairs" and "i" or "k"), tname = "number" })
			vp = newP({ kind = "name", gen = true, name = paramName("v"), tname = "Instance" })
			local header = "for " .. tok(kp) .. ", " .. tok(vp) .. " in " ..
				(how and (how .. "(" .. tok(p) .. ")") or tok(p)) .. " do"
			emit({ header = header, block = b })
			R.insert(STACK, b)
			b.level = #STACK
			return kp, vp
		end
		-- second call: the loop body ran once, close the block (only if it is
		-- still open: a later pass may have closed it already)
		if state == 2 then
			for i = #STACK, 2, -1 do
				if STACK[i] == myBlock then
					popTo(i - 1)
					break
				end
			end
		end
		return nil
	end
end

---------------------------------------------------------------------------
-- loop detection for wait()
---------------------------------------------------------------------------
local function normalize(block, from, to, baseId, baseFid)
	local parts = {}
	for i = from, to do
		local s = block.lines[i]
		local text = s.text or s.call or s.header or ""
		text = R.gsub(text, "\1(%d+)\2", function(id)
			id = R.tonumber(id)
			return id >= baseId and ("\1r" .. (id - baseId) .. "\2") or nil
		end)
		text = R.gsub(text, "\3(%d+)\4", function(id)
			id = R.tonumber(id)
			return id >= baseFid and ("\3r" .. (id - baseFid) .. "\4") or nil
		end)
		parts[#parts + 1] = text
	end
	return R.concat(parts, "\n")
end

local function onWait()
	local b = curBlock()
	local w = b.waits
	R.insert(w, { line = #b.lines, id = nextId, fid = nextFid })
	local n = #w
	if n >= 3 then
		local a, m, c = w[n - 2], w[n - 1], w[n]
		local same = false
		if c.line - m.line == m.line - a.line then
			local s1 = normalize(b, a.line + 1, m.line, a.id, a.fid)
			local s2 = normalize(b, m.line + 1, c.line, m.id, m.fid)
			same = s1 == s2
			if same then
				for _ = m.line + 1, c.line do
					R.remove(b.lines)
				end
				b.repeats = (b.repeats or 0) + 1
				if b.repeats < (R.tonumber(CFG.loop_patience) or 1) then
					-- Round 39 (--cfg loop_patience=N): keep running; the pattern stays
					-- [a, m] with the ids of this wait, so the next round compares again
					m.id, m.fid = c.id, c.fid
					R.remove(w)
					return
				end
				R.insert(b.lines, { text = "-- [envlog] the statements above repeat forever (loop)" })
				b.stopped = 0
				R.error(LOOP, 0)
			end
		end
		if not same and b.repeats and b.repeats > 0 then
			-- the loop went on differently: it ended by itself
			R.insert(b.lines, m.line + 1, { text = "-- [envlog] the statements above ran " .. (b.repeats + 2) .. " times" })
			c.line += 1
			b.repeats = 0
		end
	end
	-- the same, on the thread's flat statement tape: catches loops whose
	-- repetitions end up nested in blocks that were never closed
	local root, rootLevel = nil, 1
	for i = #STACK, 1, -1 do
		if STACK[i].isRoot or i == 1 then root, rootLevel = STACK[i], i; break end
	end
	root.tape = root.tape or {}
	root.marks = root.marks or {}
	local marks = root.marks
	R.insert(marks, { pos = #root.tape, id = nextId, fid = nextFid, depth = #STACK, block = b })
	local nm = #marks
	-- period: waits per repetition (a loop body may wait more than once,
	-- `task.wait(0.1) ... task.wait(0.1)`); a repetition that is a sibling of
	-- the previous one (iterProxy closed the stale loop block) counts too
	for period = 1, 4 do
	if nm >= 2 * period + 1 then
		local m1, m2, m3 = marks[nm - 2 * period], marks[nm - period], marks[nm]
		local k = m2.pos - m1.pos
		if CFG.debug_loops then R.print("[loop marks]", period, m1.pos, m2.pos, m3.pos, m1.depth, m2.depth, m3.depth) end
		local deeper = m3.depth > m2.depth
		local sibling = false
		if not deeper and period > 1 and k > 0 and m3.pos - m2.pos == k then
			-- the repetition left its first block level (its loop blocks were
			-- closed and reopened): some statement in it sits shallower than
			-- both marks
			for i = m2.pos + 1, m3.pos do
				local e = root.tape[i]
				if e and e.depth and e.depth < m2.depth and e.depth < m3.depth then sibling = true; break end
			end
		end
		if k > 0 and m3.pos - m2.pos == k and (deeper or sibling) then
			local function seg(from, to, baseId, baseFid)
				-- proxies: named/indexed ones by their path (stable across
				-- repetitions even when first created in the first one), call
				-- results by order of appearance
				local order, n = {}, 0
				local function path(q, d)
					local qi = q and INFO[q]
					if not qi or d > 12 then return "?" end
					if qi.kind == "name" and not qi.gen then return qi.name or "?" end
					if qi.kind == "index" and qi.parent then return path(qi.parent, d + 1) .. "." .. R.tostring(qi.key) end
					if not order[q] then n += 1; order[q] = n end
					return "#" .. order[q]
				end
				local parts = {}
				for i = from, to do
					local st = root.tape[i].stmt
					local text = st.text or st.call or st.header or ""
					if st.res and isP(st.res) then text = text .. " ->" .. path(st.res, 0) end
					text = R.gsub(text, "\1(%d+)\2", function(id)
						return "\1" .. path(BYID[R.tonumber(id)], 0) .. "\2"
					end)
					text = R.gsub(text, "\3(%d+)\4", function(id)
						id = R.tonumber(id)
						return id >= baseFid and ("\3r" .. (id - baseFid) .. "\4") or nil
					end)
					parts[#parts + 1] = text
				end
				return R.concat(parts, "\n")
			end
			local sA, sB = seg(m1.pos + 1, m2.pos, m1.id, m1.fid), seg(m2.pos + 1, m3.pos, m2.id, m2.fid)
			if CFG.debug_loops and sA ~= sB then R.print("[loop A]\n" .. sA .. "\n[loop B]\n" .. sB) end
			if sA == sB then
				-- drop the second repetition (newest first: each is the last line of its block)
				for i = m3.pos, m2.pos + 1, -1 do
					local e = root.tape[i]
					if e.block.lines[#e.block.lines] == e.stmt then R.remove(e.block.lines) end
					root.tape[i] = nil
				end
				-- close whatever the first repetition left open
				local lowest = m1.depth
				if sibling then
					for i = m1.pos + 1, m2.pos do
						local e = root.tape[i]
						if e and e.depth and e.depth < lowest then lowest = e.depth end
					end
				end
				popTo(lowest)
				local home = curBlock()
				-- the wait that ended the first repetition belongs after those blocks
				local w = root.tape[m2.pos]
				if w and w.block ~= home and w.block.lines[#w.block.lines] == w.stmt then
					R.remove(w.block.lines)
					R.insert(home.lines, w.stmt)
				end
				R.insert(home.lines, { text = "-- [envlog] the statements above repeat forever (loop)" })
				home.stopped = 0
				R.error(LOOP, 0)
			end
		end
	end
	end
	if n > MAX_WAITS then
		R.insert(b.lines, { text = "-- [envlog] stopped after " .. MAX_WAITS .. " waits" })
		b.stopped = 0
		R.error(LOOP, 0)
	end
end

---------------------------------------------------------------------------
-- known API behaviour
---------------------------------------------------------------------------
local DATATYPES = {
	Vector3 = 1, Vector2 = 1, Vector3int16 = 1, Vector2int16 = 1, CFrame = 1, Color3 = 1,
	UDim = 1, UDim2 = 1, BrickColor = 1, TweenInfo = 1, NumberRange = 1, NumberSequence = 1,
	NumberSequenceKeypoint = 1, ColorSequence = 1, ColorSequenceKeypoint = 1, Ray = 1,
	Rect = 1, Region3 = 1, Region3int16 = 1, PhysicalProperties = 1, Font = 1,
	DateTime = 1, Axes = 1, Faces = 1, PathWaypoint = 1, SharedTable = 1, OverlapParams = 1,
	RaycastParams = 1, CatalogSearchParams = 1, DockWidgetPluginGuiInfo = 1, Path2DControlPoint = 1,
	Content = 1, SecurityCapabilities = 1, FloatCurveKey = 1, RotationCurveKey = 1, ValueCurveKey = 1,
	CFrameCurveKey = 1, UniqueId = 1,
}

local SIGNAL_PARAMS = {
	PlayerAdded = { "player" }, PlayerRemoving = { "player" },
	CharacterAdded = { "character" }, CharacterRemoving = { "character" }, CharacterAppearanceLoaded = { "character" },
	Touched = { "hit" }, TouchEnded = { "hit" },
	InputBegan = { "input", "gameProcessed" }, InputEnded = { "input", "gameProcessed" },
	InputChanged = { "input", "gameProcessed" },
	Heartbeat = { "deltaTime" }, RenderStepped = { "deltaTime" }, PreSimulation = { "deltaTime" },
	PostSimulation = { "deltaTime" }, PreRender = { "deltaTime" }, Stepped = { "time", "deltaTime" },
	ChildAdded = { "child" }, ChildRemoved = { "child" },
	DescendantAdded = { "descendant" }, DescendantRemoving = { "descendant" },
	Changed = { "value" }, HealthChanged = { "health" }, Chatted = { "message" },
	FocusLost = { "enterPressed", "inputObject" }, Triggered = { "player" },
	PromptTriggered = { "prompt", "player" }, PromptButtonHoldBegan = { "prompt", "player" },
	Idled = { "idleTime" }, MouseButton1Click = {}, MouseButton1Down = { "x", "y" },
	Activated = { "inputObject", "clickCount" }, Died = {}, Event = { "..." },
	OnClientEvent = { "..." }, OnClientInvoke = { "..." }, OnInvoke = { "..." },
	AncestryChanged = { "child", "parent" }, AttributeChanged = { "attribute" },
	StateChanged = { "old", "new" }, MoveToFinished = { "reached" }, Completed = { "playbackState" },
}

local CLASS_HINT = {
	GetChildren = "children", GetDescendants = "descendants", GetPlayers = "players",
	GetTouchingParts = "parts", GetPartsInPart = "parts", GetPartBoundsInBox = "parts",
	GetPartBoundsInRadius = "parts", GetTagged = "tagged", GetAttributes = "attributes",
	GetPlayingAnimationTracks = "tracks", GetConnectedParts = "parts", GetJoints = "joints",
	GetChildrenOfClass = "children",
}
-- names for results of other well-known methods (rendering only)
for k, v in {
	JSONEncode = "json", JSONDecode = "data", HttpGet = "response", HttpGetAsync = "response",
	GetAsync = "response", PostAsync = "response", RequestAsync = "response",
	Inverse = "inverse", ToWorldSpace = "cframe", ToObjectSpace = "cframe",
	Raycast = "raycastResult", GetMouse = "mouse", LoadAnimation = "track",
	InvokeServer = "response", Clone = "clone",
	GetPropertyChangedSignal = "changedSignal", GetAttribute = "attribute",
	GenerateGUID = "guid", UrlEncode = "encoded", Notify = "notification",
} do
	CLASS_HINT[k] = v
end
-- UI library objects: Window:Tab() -> Tab, Tab:Toggle() -> Toggle
for _, n in { "Window", "Tab", "Section", "Toggle", "Button", "Slider", "Dropdown", "Input",
	"Keybind", "Colorpicker", "Paragraph", "Dialog", "Label", "Textbox", "Divider", "Popup",
	"Code", "Group", "Page", "Category", "Checkbox", "ColorPicker", "TextBox" } do
	CLASS_HINT[n] = n
end

local serviceCache = {}
local GAMEP -- the game proxy (set once it exists)
local WORKSPACEP -- the workspace proxy
local urls = {}
local remotes = {}

local function methodName(info)
	if info.kind == "index" and R.type(info.key) == "string" then return info.key end
	return nil
end

local function remember(list, v)
	if not list[v] then
		list[v] = true
		R.insert(list, v)
	end
end

-- invoked for every call of a proxy
-- A small model of the instance tree for objects the script creates itself,
-- so FindFirstChild/GetChildren/Destroy behave like Roblox for them.
local function instName(p)
	local v = INFO[p].props.Name
	if R.type(v) == "string" then return v end
	return INFO[p].className or "Instance"
end
local function kidsOf(p)
	local info = INFO[p]
	info.kids = info.kids or {}
	return info.kids
end
local function setParent(child, parent)
	local ci = INFO[child]
	local old = ci.props.Parent
	if isP(old) then
		local list = kidsOf(old)
		for i = #list, 1, -1 do
			if list[i] == child then R.remove(list, i) end
		end
	end
	if isP(parent) then R.insert(kidsOf(parent), child) end
	ci.props.Parent = parent
	local rc = REALV[child]
	if rc ~= nil and R.typeof(rc) == "Instance" then
		local rp = isP(parent) and REALV[parent] or nil
		R.pcall(function() rc.Parent = (R.typeof(rp) == "Instance") and rp or nil end)
	end
end
local function findKid(p, name, recursive)
	for _, c in kidsOf(p) do
		if instName(c) == name then return c end
	end
	if recursive then
		for _, c in kidsOf(p) do
			local r = findKid(c, name, true)
			if r then return r end
		end
	end
	return nil
end
local function descendants(p, out)
	for _, c in kidsOf(p) do
		R.insert(out, c)
		descendants(c, out)
	end
	return out
end
local function destroyInst(p)
	local info = INFO[p]
	if info.destroyed then return end
	for _, c in table.clone(kidsOf(p)) do destroyInst(c) end
	if isP(info.props.Parent) then setParent(p, nil) end
	info.props.Parent = nil
	info.destroyed = true
	local r = REALV[p]
	if r ~= nil and R.typeof(r) == "Instance" then R.pcall(r.Destroy, r) end
end
local RUNSERVICE_BOOL = { IsStudio = false, IsServer = false, IsClient = true, IsRunning = true,
	IsRunMode = false, IsEdit = false }

local NO_NATIVE_METHOD = { Clone = 1, Destroy = 1, Remove = 1, GetChildren = 1, GetDescendants = 1,
	FindFirstChild = 1, WaitForChild = 1, FindFirstChildOfClass = 1, FindFirstChildWhichIsA = 1,
	FindFirstAncestor = 1, FindFirstAncestorOfClass = 1, FindFirstAncestorWhichIsA = 1, FindFirstDescendant = 1,
	ClearAllChildren = 1, IsA = 1, Connect = 1, Once = 1, Wait = 1, GetPropertyChangedSignal = 1,
	GetAttributeChangedSignal = 1, IsDescendantOf = 1, IsAncestorOf = 1, GetFullName = 1 }
---------------------------------------------------------------------------
-- Offline Path2D model (bit-exact float32 reproduction of the engine; see
-- research/path2d/README.md). Used when no recorded answer exists.
--   points: pixel = f32(f32(scale*W) + offset) in the parent Frame's size;
--   segment i: P0, [P0+right_i], [P3+left_{i+1}], P3 (handles that are 0 px
--   are left out: cubic / quadratic / linear); power basis, Horner in f32.
--   GetLength: per segment, adaptive bisection in t: chord a, half chords
--   b = |p0-pm| + |pm-p1|; b - a < 1e-5 -> b, else recurse; summed as a
--   tree; segment lengths summed in order.
--   ArcLength variants: s = f32(t*L), segment by cumulative lengths (first
--   with s <= end), local u = s'/len for lines. Curves: CHAIN.p2d.arcU.
---------------------------------------------------------------------------
do
	local FB = buffer.create(4)
	local function f32(x)
		buffer.writef32(FB, 0, x)
		return buffer.readf32(FB, 0)
	end
	local M = {}
	CHAIN.p2d = M
	M.f32 = f32

	local function num(x)
		if R.type(x) == "number" then return x end
		return 0
	end
	-- UDim2 proxy -> {sx, ox, sy, oy}
	function M.udim2(p)
		if not isP(p) then return nil end
		local inf = INFO[p]
		local c = inf.ctor
		if c and c.ns == "UDim2" then
			local a = c.args
			if c.fn == "new" then
				if isP(a[1]) or isP(a[2]) then
					local x, y = INFO[a[1]] and INFO[a[1]].ctor, INFO[a[2]] and INFO[a[2]].ctor
					return { x and num(x.args[1]) or 0, x and num(x.args[2]) or 0, y and num(y.args[1]) or 0,
						y and num(y.args[2]) or 0 }
				end
				return { num(a[1]), num(a[2]), num(a[3]), num(a[4]) }
			elseif c.fn == "fromScale" then
				return { num(a[1]), 0, num(a[2]), 0 }
			elseif c.fn == "fromOffset" then
				return { 0, num(a[1]), 0, num(a[2]) }
			end
			return nil
		end
		local X, Y = inf.props and inf.props.X, inf.props and inf.props.Y
		if isP(X) and isP(Y) then
			local xp, yp = INFO[X].props, INFO[Y].props
			return { num(xp.Scale), num(xp.Offset), num(yp.Scale), num(yp.Offset) }
		end
		return nil
	end
	-- the Frame a Path2D sits in: absolute size from offset-only sizes
	function M.frameSize(path)
		-- --cfg p2d_frame=W,H (research): pretend the Frame has this absolute size
		if CFG.p2d_frame then
			local w, h = R.match(R.tostring(CFG.p2d_frame), "^([%d%.%-]+),([%d%.%-]+)$")
			if w then return R.tonumber(w), R.tonumber(h) end
		end
		local parent = INFO[path].props and INFO[path].props.Parent
		if not isP(parent) then return nil end
		local sz = INFO[parent].props and INFO[parent].props.Size
		local u = sz and M.udim2(sz)
		if not u then return nil end
		if u[1] ~= 0 or u[3] ~= 0 then return nil end -- would need the viewport size
		return u[2], u[4]
	end
	local function resolve(u, W, H)
		-- Round 30: UDim.Scale is a float32 in the engine (Studio 0.746: curve 1 min Y differs by 1 ulp otherwise)
		return f32(f32(f32(u[1]) * W) + u[2]), f32(f32(f32(u[3]) * H) + u[4])
	end
	-- control point proxies -> list of segments {x0,y0, x1,y1, ...} (pixels)
	function M.segments(cps, W, H)
		local pts = {}
		for i, cp in R.ipairs(cps) do
			local c = isP(cp) and INFO[cp].ctor
			if not c or c.ns ~= "Path2DControlPoint" then return nil end
			local zero = { 0, 0, 0, 0 }
			local pos = c.args.n >= 1 and M.udim2(c.args[1]) or zero
			local left = c.args.n >= 2 and M.udim2(c.args[2]) or zero
			local right = c.args.n >= 3 and M.udim2(c.args[3]) or zero
			if not pos or not left or not right then return nil end
			local px, py = resolve(pos, W, H)
			local lx, ly = resolve(left, W, H)
			local rx, ry = resolve(right, W, H)
			pts[i] = { px, py, lx, ly, rx, ry }
		end
		local segs = {}
		for i = 1, #pts - 1 do
			local a, b = pts[i], pts[i + 1]
			local s = { a[1], a[2] }
			-- --cfg p2d_nodegree=true (research, Round 26): never drop a zero handle
			-- (every segment a cubic with the anchor repeated) instead of the
			-- cubic/quadratic/linear reduction
			if a[5] ~= 0 or a[6] ~= 0 or CFG.p2d_nodegree then
				R.insert(s, f32(a[1] + a[5])); R.insert(s, f32(a[2] + a[6]))
			end
			if b[3] ~= 0 or b[4] ~= 0 or CFG.p2d_nodegree then
				R.insert(s, f32(b[1] + b[3])); R.insert(s, f32(b[2] + b[4]))
			end
			R.insert(s, b[1]); R.insert(s, b[2])
			segs[i] = M.coeffs(s)
		end
		return segs
	end
	-- power basis coefficients (f32, same association as the engine)
	function M.coeffs(s)
		local n = #s // 2
		local x0, y0 = s[1], s[2]
		-- xe/ye: the end anchor (Round 30: GetBoundingRect uses the anchors, not B(1))
		local c = { n = n, x0 = x0, y0 = y0, xe = s[#s - 1], ye = s[#s] }
		if n == 2 then
			c.c1x, c.c1y = f32(s[3] - x0), f32(s[4] - y0)
		elseif n == 3 then
			local x1, y1, x2, y2 = s[3], s[4], s[5], s[6]
			c.c1x, c.c1y = f32(f32(x1 - x0) * 2), f32(f32(y1 - y0) * 2)
			c.c2x, c.c2y = f32(f32(x0 - f32(x1 * 2)) + x2), f32(f32(y0 - f32(y1 * 2)) + y2)
		else
			local x1, y1, x2, y2, x3, y3 = s[3], s[4], s[5], s[6], s[7], s[8]
			c.c1x, c.c1y = f32(f32(x1 - x0) * 3), f32(f32(y1 - y0) * 3)
			c.c2x = f32(f32(f32(x0 - f32(x1 * 2)) + x2) * 3)
			c.c2y = f32(f32(f32(y0 - f32(y1 * 2)) + y2) * 3)
			c.c3x = f32(f32(f32(x3 - x0) + f32(x1 * 3)) - f32(x2 * 3))
			c.c3y = f32(f32(f32(y3 - y0) + f32(y1 * 3)) - f32(y2 * 3))
		end
		return c
	end
	function M.eval(c, u)
		if c.n == 2 then
			return f32(c.x0 + f32(c.c1x * u)), f32(c.y0 + f32(c.c1y * u))
		elseif c.n == 3 then
			return f32(c.x0 + f32(f32(c.c1x + f32(c.c2x * u)) * u)), f32(c.y0 + f32(f32(c.c1y + f32(c.c2y * u)) * u))
		end
		local ix, iy = f32(c.c2x + f32(c.c3x * u)), f32(c.c2y + f32(c.c3y * u))
		return f32(c.x0 + f32(f32(c.c1x + f32(ix * u)) * u)), f32(c.y0 + f32(f32(c.c1y + f32(iy * u)) * u))
	end
	function M.tangent(c, u)
		if c.n == 2 then return c.c1x, c.c1y end
		if c.n == 3 then
			local k = f32(u * 2)
			return f32(c.c1x + f32(c.c2x * k)), f32(c.c1y + f32(c.c2y * k))
		end
		local k = f32(3 * u)
		return f32(c.c1x + f32(u * f32(f32(c.c2x * 2) + f32(c.c3x * k)))),
			f32(c.c1y + f32(u * f32(f32(c.c2y * 2) + f32(c.c3y * k))))
	end
	local function dist(ax, ay, bx, by)
		local dx, dy = f32(bx - ax), f32(by - ay)
		return f32(math.sqrt(f32(f32(dx * dx) + f32(dy * dy))))
	end
	M.dist = dist
	local TOL = f32(1e-5)
	-- B(u) - P0 (the length routine leaves out the P0 term: other rounding)
	function M.eval0(c, u)
		if c.n == 2 then
			return f32(c.c1x * u), f32(c.c1y * u)
		elseif c.n == 3 then
			return f32(f32(c.c1x + f32(c.c2x * u)) * u), f32(f32(c.c1y + f32(c.c2y * u)) * u)
		end
		local ix, iy = f32(c.c2x + f32(c.c3x * u)), f32(c.c2y + f32(c.c3y * u))
		return f32(f32(c.c1x + f32(ix * u)) * u), f32(f32(c.c1y + f32(iy * u)) * u)
	end
	function M.seglen(c)
		local function rec(t0, t1, x0, y0, x1, y1, depth)
			local tm = f32(f32(t0 + t1) * 0.5)
			local xm, ym = M.eval0(c, tm)
			local a = dist(x0, y0, x1, y1)
			local b = f32(dist(x0, y0, xm, ym) + dist(xm, ym, x1, y1))
			if depth >= 30 or f32(b - a) < TOL then return b end
			return f32(rec(t0, tm, x0, y0, xm, ym, depth + 1) + rec(tm, t1, xm, ym, x1, y1, depth + 1))
		end
		local x0, y0 = M.eval0(c, 0)
		local x1, y1 = M.eval0(c, 1)
		return rec(0, 1, x0, y0, x1, y1, 0)
	end
	-- arc length s (pixels, from the segment start) -> u: the engine integrates
	-- du/ds = 1/|B'(u)| with 32 classic RK4 steps (k = h/|B'|), in f32, with
	-- its own derivative form (2*c2 and 3*c3 precomputed)
	local SIXTH = f32(1 / 6)
	function M.arcU(c, s)
		local d2x, d2y = f32(c.c2x * 2), f32(c.c2y * 2)
		local d3x, d3y
		if c.n == 4 then d3x, d3y = f32(c.c3x * 3), f32(c.c3y * 3) end
		local function inv(u)
			local dx, dy
			if c.n == 3 then
				dx, dy = f32(c.c1x + f32(d2x * u)), f32(c.c1y + f32(d2y * u))
			else
				dx = f32(c.c1x + f32(u * f32(d2x + f32(u * d3x))))
				dy = f32(c.c1y + f32(u * f32(d2y + f32(u * d3y))))
			end
			return math.sqrt(f32(f32(dx * dx) + f32(dy * dy)))
		end
		local h = f32(s / 32)
		local u = 0
		for _ = 1, 32 do
			local k1 = f32(h / f32(inv(u)))
			local k2 = f32(h / f32(inv(f32(u + f32(k1 * 0.5)))))
			local k3 = f32(h / f32(inv(f32(u + f32(k2 * 0.5)))))
			local k4 = f32(h / f32(inv(f32(u + k3))))
			u = f32(u + f32(f32(f32(k1 + f32(2 * f32(k2 + k3))) + k4) * SIXTH))
		end
		return u
	end
	function M.length(segs)
		local t = 0
		for _, c in R.ipairs(segs) do
			c.len = c.len or M.seglen(c)
			t = f32(t + c.len)
		end
		return t
	end
	-- t in [0,1] -> segment, local u (GetPositionOnCurve / GetTangentOnCurve)
	function M.locate(segs, t)
		t = f32(t)
		if t < 0 then t = 0 elseif t > 1 then t = 1 end
		local n = #segs
		local x = f32(t * n)
		local k = math.min(math.floor(x), n - 1)
		-- --cfg p2d_knot_prev=true (research, Round 26): a t exactly on a knot
		-- evaluates the previous segment at u = 1
		if CFG.p2d_knot_prev and k > 0 and x == k then return segs[k], 1 end
		return segs[k + 1], f32(x - k)
	end
	-- arc-length fraction -> segment, local u (nil when the curve model is unknown)
	function M.locateArc(segs, t)
		t = f32(t)
		if t < 0 then t = 0 elseif t > 1 then t = 1 end
		local L = M.length(segs)
		local s = f32(t * L)
		-- the engine walks the segments subtracting each length from s
		for _, c in R.ipairs(segs) do
			if s <= c.len then
				if c.n == 2 then return c, f32(s / c.len) end
				return c, M.arcU(c, s)
			end
			s = f32(s - c.len)
		end
		return segs[1], 0
	end
	-- the engine's answer as a replay-cache record (p2dEncode format), or nil
	function M.answer(path, name, t)
		local inf = INFO[path]
		local segs = inf.p2dSegs
		if not segs then return nil end
		local W, H = inf.p2dW, inf.p2dH
		if name == "GetLength" then
			return R.fmt("n:%.17g", M.length(segs))
		end
		if name == "GetBoundingRect" then
			-- the exact extent of the curve (end points and the zeros of B'(u)
			-- per axis), in pixels of the Frame, plus the padding below
			local x0, y0, x1, y1 = math.huge, math.huge, -math.huge, -math.huge
			local function add(c, u)
				local x, y = M.eval(c, u)
				x0, y0, x1, y1 = math.min(x0, x), math.min(y0, y), math.max(x1, x), math.max(y1, y)
			end
			local function roots(c, a1, a2, a3)
				-- d/du of a1 u + a2 u^2 + a3 u^3 = a1 + 2 a2 u + 3 a3 u^2
				local A, B, C = 3 * (a3 or 0), 2 * (a2 or 0), a1 or 0
				if math.abs(A) < 1e-12 then
					if math.abs(B) > 1e-12 then
						local u = -C / B
						if u > 0 and u < 1 then add(c, u) end
					end
					return
				end
				local d = B * B - 4 * A * C
				if d < 0 then return end
				for _, sg in { -1, 1 } do
					local u = (-B + sg * math.sqrt(d)) / (2 * A)
					if u > 0 and u < 1 then add(c, u) end
				end
			end
			local function addPt(x, y)
				x0, y0, x1, y1 = math.min(x0, x), math.min(y0, y), math.max(x1, x), math.max(y1, y)
			end
			for _, c in R.ipairs(segs) do
				-- Round 30 (Studio 0.746): the end points are the anchors themselves;
				-- B(1) through the power basis is one float32 step off on 2153b779
				addPt(c.x0, c.y0)
				addPt(c.xe, c.ye)
				if c.n >= 3 then
					roots(c, c.c1x, c.c2x, c.c3x)
					roots(c, c.c1y, c.c2y, c.c3y)
				end
			end
			-- Studio pads the extent by 1 pixel on every side (checked on 15.1 curve 1;
			-- probably the default 1px stroke Thickness)
			return R.fmt("r:%.17g,%.17g,%.17g,%.17g", f32(x0 - 1), f32(y0 - 1), f32(x1 + 1), f32(y1 + 1))
		end
		if R.type(t) ~= "number" then return nil end
		local c, u
		if name == "GetPositionOnCurve" or name == "GetTangentOnCurve" then
			c, u = M.locate(segs, t)
		elseif name == "GetPositionOnCurveArcLength" or name == "GetTangentOnCurveArcLength" then
			c, u = M.locateArc(segs, t)
		end
		if not c then return nil end
		if R.find(name, "Position", 1, true) then
			local x, y = M.eval(c, u)
			return R.fmt("u:%.17g,0,%.17g,0", f32(x / W), f32(y / H))
		end
		local x, y = M.tangent(c, u)
		return R.fmt("v:%.17g,%.17g", x, y)
	end
end

local function onCall(p, ...)
	checkBudget()
	local info = INFO[p]
	if CFG.ptrace then
		local a2 = R.select(2, ...)
		R.print("[call]", info.name or info.hint or info.key, R.select("#", ...), R.type(a2) == "string" and a2 or "")
	end
	local n = R.select("#", ...)
	local first = ...
	local name = methodName(info)
	-- Round 63: deprecated lowercase aliases still work in Roblox (signal:connect / :wait,
	-- connection:disconnect)
	if (name == "connect" or name == "wait" or name == "disconnect") and info.parent ~= nil
		and INFO[info.parent] then
		local tn = INFO[info.parent].tname
		if tn == "RBXScriptSignal" or tn == "RBXScriptConnection" then
			name = name == "connect" and "Connect" or name == "wait" and "Wait" or "Disconnect"
		end
	end
	local isMethod = info.kind == "index" and n >= 1 and first == info.parent and isP(first)
	local calleeText
	local args
	if isMethod then
		calleeText = tok(info.parent) .. ":" .. (isIdent(name) and name or "__call")
		args = table.pack(R.select(2, ...))
	else
		calleeText = tok(p)
		args = table.pack(...)
	end
	local a1 = args[1]

	-- --cfg falsy=a,b: calls of these names return false (explore other branches)
	if CFG.falsy and R.type(name) == "string" and R.find("," .. CFG.falsy .. ",", "," .. name .. ",", 1, true) then
		emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ") --> false" })
		return false
	end

	-- datatype constructors are pure: keep them inline
	if info.ns and DATATYPES[info.ns] then
		local dp = exprP(calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")", info.ns)
		-- constructor arguments (the offline Path2D model reads UDim2 / control points)
		INFO[dp].ctor = { ns = info.ns, fn = name, args = args }
		return dp
	end

	-- event connections: record the handler body
	if name == "Connect" or name == "Once" or name == "ConnectParallel" then
		local sig = INFO[info.parent]
		local sigName = sig and methodName(sig)
		if CFG.input_text ~= nil then
			-- simulate user input: text boxes hold this text when handlers run
			for _, bp in R.pairs(BYID) do
				local bi = INFO[bp]
				if bi.created and bi.className == "TextBox" and bi.props.Text ~= CFG.input_text then
					bi.props.Text = CFG.input_text
					local rb = REALV[bp]
					if rb ~= nil then R.pcall(function() rb.Text = CFG.input_text end) end
				end
			end
		end
		local fnTok = R.type(a1) == "function" and captureFunction(a1, SIGNAL_PARAMS[sigName] or { "..." }, nil, "handler") or fmt(a1)
		local conn = callP(calleeText .. "(" .. fnTok .. ")", "connection", "RBXScriptConnection")
		INFO[conn].props.Connected = true
		return conn
	end
	if name == "Wait" and isMethod then
		-- frame signals return numbers (Script42 checks typeof(Heartbeat:Wait()))
		local sp = SIGNAL_PARAMS[methodName(INFO[info.parent])]
		if sp and (sp[1] == "deltaTime" or sp[2] == "deltaTime") then
			emit({ text = calleeText .. "()" })
			onWait()
			if sp[2] == "deltaTime" then return 1, 1 / 60 end
			return 1 / 60
		end
		callP(calleeText .. "()", "result")
		local r = BYID[nextId]
		-- --cfg wait_yields: in a coroutine the script made itself, Wait suspends
		-- it like the engine does (15.1 checks coroutine.wrap(game.ChildAdded.Wait)
		-- does not return); the thread is resumed with the result at the end
		if CFG.wait_yields and captureDepth == 0 and coroutine.running() ~= CHAIN.mainThread
			and coroutine.isyieldable() then
			if CFG.end_diag then R.print("\0WAITYIELD " .. calleeText .. " runner=" .. R.tostring(coroutine.running() == CHAIN.runner) .. "\n" .. R.rep(" ", 4096)) end
			onWait()
			R.insert(DEFERRED, { rec = { params = {}, block = { lines = {}, waits = {} } }, thread = coroutine.running(),
				args = { r }, n = 1, due = 1e6 })
			return coroutine.yield()
		end
		onWait() -- a yield: lets the loop detector see signal-driven loops
		-- the main thread yields here in Roblox: threads that are due run first
		if CFG.wait_runs_log then
			R.print(string.char(0) .. "WAITPT depth=" .. R.tostring(captureDepth) .. " deferred=" .. R.tostring(#DEFERRED)
				.. " main=" .. R.tostring(coroutine.running() == CHAIN.mainThread))
		end
		if CFG.wait_runs_deferred and captureDepth == 0 then CHAIN.runDeferredDue(CFG.wait_runs_horizon or 2) end
		return r
	end

	if name == "GetService" or name == "FindService" then
		local svc = a1
		if R.type(svc) == "string" and serviceCache[svc] then
			return serviceCache[svc]
		end
		-- unknown names: Roblox errors (GetService) / returns nil (FindService);
		-- Script42 checks GetService("RunsServices") and spins if it succeeds
		if R.type(svc) == "string" and not API.classes[svc] then
			if name == "FindService" then return nil end
			R.error(R.fmt("'%s' is not a valid Service name", svc), 0)
		end
		local r = callP(calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")", R.type(svc) == "string" and svc or "service", "Instance", true)
		if R.type(svc) == "string" and API.classes[svc] then
			INFO[r].className = svc
			INFO[r].props.Name = svc
			INFO[r].props.ClassName = svc
			INFO[r].props.Parent = GAMEP
		end
		if R.type(svc) == "string" then serviceCache[svc] = r end
		return r
	end

	-- secrets don't exist on a client (Script42's key system matches this message)
	if name == "GetSecret" and isMethod then
		emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ") -- errors" })
		R.error("Can't find secret with given key", 0)
	end

	-- teleport settings are a real key/value store (Script42 reads back what it set)
	if (name == "SetTeleportSetting" or name == "GetTeleportSetting") and isMethod then
		local store = INFO[info.parent].tpSettings or {}
		INFO[info.parent].tpSettings = store
		if name == "SetTeleportSetting" then
			emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
			if args[1] ~= nil then store[args[1]] = args[2] end
			return
		end
		return args[1] ~= nil and store[args[1]] or nil
	end

	local self = isMethod and info.parent or nil
	local sinfo = self and INFO[self]
	if sinfo and R.type(a1) == "string" then
		-- Round 39: attributes that were set are remembered
		if name == "SetAttribute" then
			sinfo.attrs = sinfo.attrs or {}
			sinfo.attrs[a1] = args[2]
			emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
			return
		elseif name == "GetAttribute" and sinfo.attrs and sinfo.attrs[a1] ~= nil then
			emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
			return sinfo.attrs[a1]
		end
	end
	if sinfo and R.type(CFG.nil_attrs) == "string" and name == "GetAttribute" and R.type(a1) == "string"
		and R.find("," .. CFG.nil_attrs .. ",", "," .. a1 .. ",", 1, true) then
		-- --cfg nil_attrs=a,b: these attributes are not set (GetAttribute -> nil, as in Roblox)
		emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
		return nil
	end
	if sinfo and R.type(CFG.nil_kids) == "string" and R.type(a1) == "string"
		and (name == "FindFirstChild" or name == "FindFirstChildOfClass" or name == "FindFirstChildWhichIsA")
		and R.find("," .. CFG.nil_kids .. ",", "," .. a1 .. ",", 1, true) then
		-- --cfg nil_kids=a,b: no child of these names / classes exists (FindFirstChild -> nil, as
		-- in Roblox; the default answer for an unknown child is a stand-in object)
		emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
		return nil
	end
	if sinfo and sinfo.tname == "RBXScriptConnection" and name == "Disconnect" then
		emit({ text = calleeText .. "()" })
		sinfo.props.Connected = false
		return
	end
	if sinfo and sinfo.tname == "Enum" and sinfo.enumName then
		local e = API.enums[sinfo.enumName]
		if name == "GetEnumItems" then
			local list = {}
			for _, it in e.items do R.insert(list, enumItem(sinfo.enumName, it.Name)) end
			return list
		elseif name == "FromName" then
			return (R.type(a1) == "string" and e.byName[a1]) and enumItem(sinfo.enumName, a1) or nil
		elseif name == "FromValue" then
			local it = e.byValue[a1]
			return it and enumItem(sinfo.enumName, it.Name) or nil
		end
	end
	if sinfo and sinfo.tname == "EnumItem" and name == "IsA" then
		return a1 == sinfo.enumName
	end
	if self and RUNSERVICE_BOOL[name] ~= nil then
		return RUNSERVICE_BOOL[name]
	end
	-- Luraph 14.9 environment checks: workspace:GetFullName() == "Workspace",
	-- #HttpService:GenerateGUID(false) == 36 (cfg no_env149=1 = old answers)
	if self and not CFG.no_env149 and sinfo then
		if name == "GetFullName" then
			local parts, cur, ok = {}, self, true
			for _ = 1, 64 do
				local ci = INFO[cur]
				if not ci or ci.nilParent or ci.className == "DataModel" then break end
				local nm = ci.props and ci.props.Name
				if R.type(nm) ~= "string" then ok = false break end
				R.insert(parts, 1, nm)
				cur = ci.props.Parent
				if not isP(cur) then ok = cur == nil break end
			end
			if ok and #parts > 0 then
				emit({ text = calleeText .. "()" })
				return R.concat(parts, ".")
			end
		elseif name == "GenerateGUID" and sinfo.className == "HttpService" then
			emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
			CHAIN.guidN = (CHAIN.guidN or 0) + 1
			local h = R.fmt("%08X%04X%04X%04X%012X", 0x1F3A5C7E + CHAIN.guidN, 0x4B2D, 0x4000 + CHAIN.guidN % 4096,
				0x8000 + (CHAIN.guidN * 7919) % 16384, 0x5E6F70818293 + CHAIN.guidN)
			local g = h:sub(1, 8) .. "-" .. h:sub(9, 12) .. "-" .. h:sub(13, 16) .. "-" .. h:sub(17, 20) .. "-" .. h:sub(21, 32)
			if a1 == nil or a1 == true then g = "{" .. g .. "}" end
			return g
		end
	end
	if sinfo and (sinfo.created or sinfo.kids) then
		if name == "GetChildren" then
			emit({ text = calleeText .. "()" })
			return table.clone(kidsOf(self))
		elseif name == "GetDescendants" then
			emit({ text = calleeText .. "()" })
			return descendants(self, {})
		elseif (name == "FindFirstChild" or name == "WaitForChild") and R.type(a1) == "string" then
			local found = findKid(self, a1, name == "FindFirstChild" and args[2] == true)
			if found or sinfo.created then
				emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
				return found
			end
		elseif name == "Destroy" then
			emit({ text = calleeText .. "()" })
			destroyInst(self)
			return
		elseif name == "ClearAllChildren" then
			emit({ text = calleeText .. "()" })
			for _, c in table.clone(kidsOf(self)) do destroyInst(c) end
			return
		elseif name == "IsA" and sinfo.created then
			return a1 == sinfo.className or a1 == "Instance" or (a1 == "GuiObject" and sinfo.className == "Frame")
				or (a1 == "BasePart" and (sinfo.className == "Part" or sinfo.className == "MeshPart"))
		end
	end
	-- game, workspace and services have a known class: answer IsA exactly
	-- (JNKIE's PC-R01 check: game:IsA("DataModel") and not game:IsA("Folder"))
	if name == "IsA" and sinfo and sinfo.props and R.type(sinfo.props.ClassName) == "string" and R.type(a1) == "string" then
		local cn = sinfo.props.ClassName
		if a1 == cn or a1 == "Instance" then return true end
		local sup = ISA_SUPER[cn]
		return sup ~= nil and sup[a1] == true
	end
	-- the parent chains of game, workspace, services and created instances are
	-- known: answer from them (JNKIE's PC-R02 check), else assume true
	if (name == "IsDescendantOf" or name == "IsAncestorOf") and isP(a1) then
		local function under(p, target)
			local cur = p
			for _ = 1, 200 do
				local inf = INFO[cur]
				if not inf or not inf.props then return nil end
				local par = inf.props.Parent
				if par == nil then
					if inf.nilParent or cur == GAMEP then return false end
					return nil
				end
				if par == target then return true end
				cur = par
			end
			return nil
		end
		local r
		if name == "IsDescendantOf" then r = under(self, a1) else r = under(a1, self) end
		if r == false and not CFG.strict_descendant then
			-- Round 45 (samplefirst: `Character:IsDescendantOf(workspace.Characters)`): an object
			-- of the game (not one the script made) whose stand-in parent is an ancestor of the
			-- folder asked about: games keep such objects in sub-folders, so this is not known
			local lo, hi = self, a1
			if name == "IsAncestorOf" then lo, hi = a1, self end
			local li = INFO[lo]
			if li and not li.created and li.props and isP(li.props.Parent) and under(hi, li.props.Parent) == true then
				r = nil
			end
		end
		if r ~= nil then return r end
	end
	if name == "IsA" or name == "IsDescendantOf" or name == "IsAncestorOf" then
		return true
	end
	if name == "GetLogHistory" then
		-- nothing was printed: a stand-in entry makes HTTP-spy checks
		-- (`entry.message:lower():find("http")`) fire
		return {}
	end

	if name == "HttpGet" or name == "HttpGetAsync" or name == "HttpPost" or name == "HttpPostAsync"
		or name == "GetAsync" or name == "PostAsync" or name == "RequestAsync" then
		if R.type(a1) == "string" then remember(urls, a1) end
		return callP(calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")", "response", "string")
	end

	if name == "FireServer" or name == "InvokeServer" or name == "Fire" or name == "Invoke" then
		remember(remotes, info.parent)
	end

	-- offline: replay recorded Path2D answers
	if not NATIVE and sinfo and sinfo.className == "Path2D" and name == "SetControlPoints" then
		-- the offline model needs the curve (and the parent Frame's size now)
		sinfo.p2dSegs = nil
		sinfo.p2dPoints = R.type(a1) == "table" and not isP(a1) and table.clone(a1) or nil
		sinfo.p2dSet = true
		local W, H = CHAIN.p2d.frameSize(self)
		if CFG.p2d_debug then
			local par = sinfo.props and sinfo.props.Parent
			local sz = isP(par) and INFO[par].props and INFO[par].props.Size
			R.print("P2DDBG W,H", W, H, "a1", R.type(a1), isP(a1), "parent", isP(par), "size", isP(sz),
				isP(sz) and R.tostring(INFO[sz].ctor and INFO[sz].ctor.fn), isP(sz) and INFO[sz].text)
		end
		if W and R.type(a1) == "table" and not isP(a1) then
			local ok, segs = R.pcall(CHAIN.p2d.segments, a1, W, H)
			if CFG.p2d_debug then R.print("P2DDBG segments", ok, R.tostring(segs)) end
			if ok and segs and #segs > 0 then
				sinfo.p2dSegs, sinfo.p2dW, sinfo.p2dH = segs, W, H
			end
		end
	end
	-- engine answers that need no curve (Studio): the point list (a fresh
	-- table each call), the fixed maximum, and curve queries on a Path2D
	-- without a parent raise an error
	if not NATIVE and sinfo and sinfo.className == "Path2D" and sinfo.created then
		if name == "GetMaxControlPoints" then
			emit({ text = calleeText .. "()" })
			return 100
		elseif name == "GetControlPoint" and sinfo.p2dPoints and R.type(a1) == "number"
			and sinfo.p2dPoints[a1] ~= nil then
			-- Luraph 15.1 reads a point back after SetControlPoints
			emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
			return sinfo.p2dPoints[a1]
		elseif (name == "UpdateControlPoint" or name == "InsertControlPoint" or name == "RemoveControlPoint")
			and sinfo.p2dPoints and R.type(a1) == "number" and a1 % 1 == 0 then
			-- edits of the point list: the offline model follows them
			local pts, n = sinfo.p2dPoints, #sinfo.p2dPoints
			local ok = (name == "InsertControlPoint" and a1 >= 1 and a1 <= n + 1 and isP(args[2]))
				or (name == "UpdateControlPoint" and a1 >= 1 and a1 <= n and isP(args[2]))
				or (name == "RemoveControlPoint" and a1 >= 1 and a1 <= n)
			if ok then
				emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
				if name == "InsertControlPoint" then
					R.insert(pts, a1, args[2])
				elseif name == "UpdateControlPoint" then
					pts[a1] = args[2]
				else
					R.remove(pts, a1)
				end
				sinfo.p2dSegs = nil
				local W, H = CHAIN.p2d.frameSize(self)
				if W then
					local sok, segs = R.pcall(CHAIN.p2d.segments, pts, W, H)
					if sok and segs and #segs > 0 then
						sinfo.p2dSegs, sinfo.p2dW, sinfo.p2dH = segs, W, H
					end
				end
				return
			end
		elseif name == "GetControlPoints" and (sinfo.p2dPoints or not sinfo.p2dSet) then
			emit({ text = calleeText .. "()" })
			return table.clone(sinfo.p2dPoints or {})
		elseif (name == "GetLength" or name == "GetBoundingRect" or (R.type(name) == "string"
			and R.find(name, "OnCurve", 1, true))) and not isP(sinfo.props.Parent) then
			emit({ text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")" })
			R.error("Attempting to use Path2D with invalid parent", 0)
		end
	end
	if not NATIVE and sinfo and sinfo.className == "Path2D" and R.type(name) == "string" and name ~= "SetControlPoints" then
		local rec = __P2D and __P2D[p2dKey(name, args, sinfo)]
		-- "?": Studio returned a type the recorder could not encode; use the model
		if rec and R.find(rec, "?", 1, true) then rec = nil end
		if rec and CFG.p2d_check then
			-- --cfg p2d_check=true: compare the offline model with recorded answers
			local ok, r = R.pcall(CHAIN.p2d.answer, self, name, args[1])
			R.print("\0P2DCHECK " .. p2dKey(name, args, sinfo) .. "\t" .. R.tostring(rec) .. "\t" .. R.tostring(ok and r)
				.. "\t" .. ((ok and r == rec) and "same" or "DIFF"))
		end
		if not rec and not CFG.p2d_nomodel then
			local ok, r = R.pcall(CHAIN.p2d.answer, self, name, args[1])
			if ok and r then
				rec = r
				R.insert(P2D_LOG, p2dKey(name, args, sinfo) .. "\t" .. r .. "\tmodel")
			end
		end
		if not rec then P2D_MISS = true end
		if rec and CFG.p2d_override then
			-- --cfg p2d_override="KEY=>REC;KEY=>REC" (research): replace answers
			for pair in string.gmatch(CFG.p2d_override, "[^;]+") do
				local k, v = R.match(pair, "^(.-)=>(.*)$")
				if k and R.find(p2dKey(name, args, sinfo), k, 1, true) then rec = v end
			end
		end
		if rec and CFG.p2d_perturb and R.find(p2dKey(name, args, sinfo), CFG.p2d_perturb, 1, true) then
			-- --cfg p2d_perturb=KEY (research): nudge one answer to see what the script keys with it
			rec = string.gsub(rec, "%-?[%d%.]+e?%-?%d*", function(x)
				local v = R.tonumber(x)
				return v and v ~= 0 and R.fmt("%.17g", v * (1 + 1e-6)) or x
			end)
		end
		if rec then
			local text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")"
			local vals = {}
			local n = 0
			for field in string.gmatch(rec, "[^\t]+") do
				n += 1
				vals[n] = p2dDecode(field, text)
			end
			if n == 1 and isP(vals[1]) then
				local cp = callP(text, R.match(name, "^Get(%u%w*)$") or "result", INFO[vals[1]].tname)
				INFO[cp].props = INFO[vals[1]].props
				return cp
			end
			emit({ text = text })
			return R.unpack(vals, 1, n)
		end
	end

	-- engine objects with a native twin (offline: a datatype model): run the real method
	if self and REALV[self] ~= nil and R.type(name) == "string" and not NO_NATIVE_METHOD[name] then
		local r = REALV[self]
		local isInst = R.typeof(r) == "Instance"
		local u
		if not NATIVE and name == "ToEulerAngles" and isP(args[1]) and INFO[args[1]].tname == "EnumItem"
			and REALV[args[1]] == nil then
			-- offline CFrame model: the RotationOrder item by name
			u = { INFO[args[1]].props.Name, n = 1 }
		else
			u = unwrapArgs(args)
		end
		if u then
			local res = table.pack(R.pcall(function() return r[name](r, R.unpack(u, 1, u.n)) end))
			if not res[1] then
				if not isInst and res[2] ~= CHAIN.DT_UNSUPPORTED then R.error(res[2], 0) end
			else
				local text = calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")"
				local hint0 = R.match(name, "^Get(%u%w*)$") or "result"
				hint0 = R.gsub(hint0, "^%u", string.lower)
				if isInst and r.ClassName == "Path2D" then
					local enc = {}
					for i = 2, res.n do enc[#enc + 1] = p2dEncode(res[i]) or "?" end
					R.insert(P2D_LOG, p2dKey(name, args, sinfo) .. "\t" .. R.concat(enc, "\t"))
				end
				local outv, good = {}, true
				for i = 2, res.n do
					local w, ok = wrapReal(res[i], text, hint0)
					if not ok then good = false break end
					outv[i - 1] = w
				end
				if good then
					-- datatype methods are pure: the result is an expression, no statement
					if not isInst then return R.unpack(outv, 1, res.n - 1) end
					if res.n == 2 and isP(outv[1]) then
						-- keep a local for datatype results
						local cp = callP(text, hint0, INFO[outv[1]].tname)
						REALV[cp] = res[2]
						return cp
					end
					emit({ text = text })
					return R.unpack(outv, 1, res.n - 1)
				end
			end
		end
	end

	local hint
	if name == "FindFirstChild" or name == "WaitForChild" or name == "FindFirstChildOfClass"
		or name == "FindFirstChildWhichIsA" or name == "FindFirstAncestor" or name == "FindFirstAncestorOfClass"
		or name == "FindFirstAncestorWhichIsA" or name == "FindFirstDescendant" then
		hint = R.type(a1) == "string" and a1 or "child"
	elseif name == "new" and info.parent and INFO[info.parent].kind == "name" and INFO[info.parent].name == "Instance" then
		hint = R.type(a1) == "string" and a1 or "instance"
	elseif name and CLASS_HINT[name] then
		hint = CLASS_HINT[name]
	elseif name == "Clone" then
		hint = "clone"
	elseif name == "Create" and isMethod and INFO[info.parent].className == "TweenService" then
		hint = "tween"
	elseif name then
		hint = R.match(name, "^Get(%u%w*)$") or R.match(name, "^Find(%u%w*)$")
		local made = R.match(name, "^Create(%u%w*)$") or R.match(name, "^New(%u%w*)$")
			or R.match(name, "^Add(%u%w*)$") or R.match(name, "^Make(%u%w*)$")
		if hint then
			hint = R.gsub(hint, "^%u", string.lower)
		else
			hint = made or "result" -- CreateWindow -> Window
		end
	else
		hint = "result"
	end
	return callP(calleeText .. "(" .. fmtArgs(R.unpack(args, 1, args.n)) .. ")", hint)
end

-- values that are certainly not numbers/strings in Roblox: arithmetic on
-- them raises the same error the engine would (Luraph relies on that)
local OPAQUE = { EnumItem = 1, Enum = 1, Enums = 1, RBXScriptSignal = 1, RBXScriptConnection = 1 }
local function opaqueType(v)
	if not isP(v) then return nil end
	local info = INFO[v]
	if OPAQUE[info.tname] then return info.tname end
	if info.created or (info.className and info.kind ~= "call" or info.kind == "name" and info.className) then
		return "Instance"
	end
	return nil
end
local function luaTypeName(v)
	return opaqueType(v) or R.typeof(v)
end
local function arithError(opname, a, b)
	if opaqueType(a) or opaqueType(b) then
		R.error(R.fmt("attempt to perform arithmetic (%s) on %s and %s", opname, luaTypeName(a), luaTypeName(b)), 3)
	end
end
local ARITH = {
	["+"] = function(a, b) return a + b end, ["-"] = function(a, b) return a - b end,
	["*"] = function(a, b) return a * b end, ["/"] = function(a, b) return a / b end,
	["//"] = function(a, b) return a // b end, ["%"] = function(a, b) return a % b end,
	["^"] = function(a, b) return a ^ b end,
}
local OPNAMES = { ["+"] = "add", ["-"] = "sub", ["*"] = "mul", ["/"] = "div", ["//"] = "idiv", ["%"] = "mod", ["^"] = "pow" }
local function binop(op, tname)
	return function(a, b)
		if CFG.ptrace then R.print("[arith]", op, isP(a) and (INFO[a].name or INFO[a].hint) or R.tostring(a), isP(b) and (INFO[b].name or INFO[b].hint) or R.tostring(b)) end
		arithError(OPNAMES[op], a, b)
		local ra, oka = realOf(a)
		local rb, okb = realOf(b)
		if oka and okb then
			-- (offline both twins are models: anything they refuse stays symbolic)
			local ok, r = R.pcall(ARITH[op], ra, rb)
			if not ok and NATIVE then R.error(r, 2) end
			if ok then
				local w, good = wrapReal(r, "(" .. fmt(a) .. " " .. op .. " " .. fmt(b) .. ")", nil)
				if good then return w end
			end
		end
		return exprP("(" .. fmt(a) .. " " .. op .. " " .. fmt(b) .. ")", tname or (isP(a) and INFO[a].tname) or (isP(b) and INFO[b].tname) or "number")
	end
end

-- Methods (inst:FindFirstChild, signal:Connect, ...) are real functions in
-- Roblox; Luraph inspects some with debug.info, so hand out native-looking
-- functions that route to the call logger.
local METHOD_PREFIX = { "Get", "Find", "Wait", "Is", "Clone", "Destroy", "Connect", "Once", "Fire", "Invoke",
	"Set", "Clear", "Remove", "Add", "Load", "Play", "Stop", "Pause", "Resume", "Adjust", "Move", "Pivot",
	"Apply", "Take", "Kick", "Teleport", "Emit", "Create", "Raycast", "Blockcast", "Spherecast", "Shapecast",
	"Http", "Request", "JSON", "Generate", "Compute", "Change", "Equip", "Unequip", "Preload", "Bind", "Unbind",
	"Disconnect", "Activate", "Deactivate", "Update", "Serialize", "Break", "Reset", "Scale", "To", "Lerp",
	"Navigate", "Render", "Open", "Close", "Enable", "Disable", "Insert", "Show", "Hide", "Tween", "Capture",
	"Post", "Publish", "Subscribe", "Increment", "Decrement", "Save", "Read", "Write", "Check", "Can", "Has",
	"Prompt", "Send", "Kill", "Spawn", "Transform", "Invert", "Reverse", "Clamp", "Sample", "Evaluate",
	"Batch", "Sync", "Query", "Register", "Unregister", "Rebuild", "Refresh", "Cancel", "Dump", "Test", "From" }
local METHOD_EXACT = { connect = 1, wait = 1, disconnect = 1, Wait = 1, Connect = 1, Once = 1, ConnectParallel = 1,
	Disconnect = 1, Destroy = 1, Clone = 1, Remove = 1, ClearAllChildren = 1, Kick = 1, Play = 1, Stop = 1,
	findFirstChild = 1, children = 1, getChildren = 1, clone = 1, destroy = 1, remove = 1, isA = 1 }
local methodCache = R.setmetatable({}, { __mode = "k" })
local METHODP = R.setmetatable({}, { __mode = "k" }) -- method function -> index proxy
METHODP_REF = METHODP
function isMethodName(k)
	if R.type(k) ~= "string" then return false end
	if METHOD_EXACT[k] then return true end
	for _, pre in METHOD_PREFIX do
		if R.sub(k, 1, #pre) == pre and R.match(R.sub(k, #pre + 1, #pre + 1), "^%u$") then
			return true
		end
	end
	return false
end
-- In Roblox a method is one C function shared by every object of a type
-- (workspace.FindFirstChild == game.FindFirstChild); Luraph compares them.
local SHARED_METHODS = {}
local SIGNAL_T = { RBXScriptSignal = true, RBXScriptConnection = true }
function methodFn(p, k)
	local want = INFO[p].tname
	if SIGNAL_T[want] then
		-- Roblox builds a new closure on every index of a signal/connection
		-- method (s.Connect ~= s.Connect) and checks self like a C function
		local ip = indexP(p, k)
		local f = function(...)
			local self = ...
			if R.select("#", ...) == 0 then
				R.error(R.fmt("missing argument #1 to '%s' (%s expected)", k, want), 0)
			end
			if not (isP(self) and INFO[self].tname == want) then
				R.error(R.fmt("invalid argument #1 to '%s' (%s expected, got %s)", k, want, luaTypeName(self)), 0)
			end
			return PMT.__call(indexP(self, k), ...)
		end
		CFUNCS[f] = true
		CNAME[f] = k
		METHODP[f] = ip
		return f
	end
	local ck = R.tostring(INFO[p].tname) .. "|" .. R.tostring(k)
	local f = SHARED_METHODS[ck]
	if f then return f end
	local ip = indexP(p, k)
	-- Round 30 (Studio 0.746): an Instance method called with a datatype,
	-- enum or signal value as self errors exactly like a non-proxy self (the
	-- 15.1 shell calls Folder.FindFirstChildOfClass with a UDim as self)
	local instMethod = want == "Instance"
	f = function(...)
		local self = ...
		local tn = isP(self) and INFO[self].tname
		if not isP(self) or (instMethod and (DATATYPES[tn] or SIGNAL_T[tn] or tn == "Enum" or tn == "EnumItem"
			or tn == "Enums" or tn == "number" or tn == "string" or tn == "boolean" or tn == "thread")) then
			R.error("Expected ':' not '.' calling member function " .. k, 0)
		end
		return PMT.__call(indexP(self, k), ...)
	end
	CFUNCS[f] = true
	CNAME[f] = k
	METHODP[f] = ip
	SHARED_METHODS[ck] = f
	return f
end

local SIGNAL_MEMBERS = {
	RBXScriptSignal = { Connect = "method", ConnectParallel = "method", Once = "method", Wait = "method",
		connect = "method", wait = "method" },
	RBXScriptConnection = { Connected = "prop", Disconnect = "method", disconnect = "method" },
}
local function derivedPosition(p, info, k)
	local ok, r = R.pcall(function()
		if k == "WorldPosition" then
			local par = info.props.Parent
			local pos = info.props.Position
			if R.type(pos) ~= "vector" then return nil end
			if par == nil or not INFO[par] then return pos end
			local cf = INFO[par].props.CFrame
			local rcf = cf ~= nil and REALV[cf]
			if not rcf then return nil end
			local w = rcf:PointToWorldSpace(pos)
			return R.type(w) == "vector" and w or nil
		end
		local cf = info.props.CFrame
		local rcf = cf ~= nil and REALV[cf]
		if not rcf then return nil end
		local w = rcf.Position
		return R.type(w) == "vector" and w or nil
	end)
	if ok then return r end
	return nil
end
-- Offline GUI layout model (Luraph 14.9 builds a ScreenGui > Frame tree with
-- UIPadding / UISizeConstraint / UIScale and checks AbsolutePosition /
-- AbsoluteSize; a wrong answer sends it into an endless loop).
--   size  = f32(scale * parentContent) + offset * parentUIScale, clamped by a
--           UISizeConstraint, times the object's own UIScale
--   pos   = see the Round 44 notes at `layout` below (a rotated ancestor DOES move its
--           descendants; --cfg gui_old=true is the model before Round 44)
--   UIPadding on the parent shrinks its content box (scale part of the
--   parent's size). A LayerCollector (ScreenGui...) is the root: origin 0,0;
--   size --cfg gui_viewport=W,H when it sits in a PlayerGui/CoreGui, else 0,0.
-- --cfg no_guilayout=1 turns it off (old: AbsoluteSize/AbsolutePosition were
-- symbolic with 0 components).
---------------------------------------------------------------------------
local guiLayoutValue
do
local GUI_DEFAULT_SIZE = { TextLabel = { 200, 50 }, TextButton = { 200, 50 }, TextBox = { 200, 50 } }
local function classIs(cls, base)
	local guard = 0
	while cls and guard < 32 do
		guard += 1
		if cls == base then return true end
		local c = API.classes[cls]
		if not c then return false end
		cls = c.super
	end
	return false
end
function guiLayoutValue(p, k)
	local M = CHAIN.p2d
	if not M or not __ROBLOX or not __ROBLOX.datatypes then return nil end
	local f32 = M.f32
	local function num(x) return R.type(x) == "number" and x or 0 end
	local function udim(u)
		if not isP(u) then return nil end
		local c = INFO[u].ctor
		if c and c.ns == "UDim" then return num(c.args[1]), num(c.args[2]) end
		local pr = INFO[u].props
		if pr and (R.type(pr.Scale) == "number" or R.type(pr.Offset) == "number") then
			return num(pr.Scale), num(pr.Offset)
		end
		return nil
	end
	local function vec2(v, dx, dy)
		if not isP(v) then return dx, dy end
		local c = INFO[v].ctor
		if c and c.ns == "Vector2" and c.fn == "new" then return num(c.args[1]), num(c.args[2]) end
		local r = REALV[v]
		if r ~= nil then
			local ok, x, y = R.pcall(function() return r.X, r.Y end)
			if ok and R.type(x) == "number" and R.type(y) == "number" then return x, y end
		end
		return dx, dy
	end
	local function kidOf(q, cls)
		for _, c in kidsOf(q) do
			if INFO[c] and INFO[c].className == cls and not INFO[c].destroyed then return c end
		end
		return nil
	end
	local function rootSize(q)
		local cur, guard = INFO[q].props.Parent, 0
		while isP(cur) and guard < 64 do
			guard += 1
			local cn = INFO[cur].className
			if cn == "PlayerGui" or cn == "CoreGui" or cn == "StarterGui" then
				local w, h = R.match(R.tostring(CFG.gui_viewport or "1920,1080"), "^([%d%.]+),([%d%.]+)$")
				return R.tonumber(w) or 0, R.tonumber(h) or 0
			end
			cur = INFO[cur].props.Parent
		end
		return 0, 0
	end
	-- Round 44 (measured in Roblox Studio, bit for bit on the trees Luraph builds):
	--  * everything is float32;
	--  * UIPadding larger than the object turns the content box round (origin = the far
	--    edge, size = the absolute value);
	--  * corner = ((parent corner + content origin) + scale * content) + offset * scale so
	--    far, then - anchor * size; the engine keeps the CENTRE: position = centre - size / 2;
	--  * a rotated ancestor moves its descendants: an object's rotation matrix is its parent's
	--    matrix times its own rotation, multiplied out in float32 (cos / sin pairs, not the
	--    cos / sin of the summed angle); a child's rendered centre = the parent's rendered
	--    centre + the parent's matrix * (child centre - parent centre in the unrotated layout);
	--  * the angle is not reduced modulo 360; radians, cos and sin are float32, and the
	--    engine's cosf / sinf are one step off the correctly rounded value at a few angles
	--    (whole degrees 1..16000 measured: TRIGFIX).
	local TRIGFIX = {}
	for a_, dc, ds in string.gmatch("210:0:1 315:1:0 941:0:1 1028:1:0 1036:0:1 1039:0:1 1198:1:0 1938:0:1 3195:1:0 3372:1:0 "
		.. "3556:0:1 3643:0:1 4004:0:1 4634:1:0 4809:1:0 5083:0:1 5735:0:1 5985:0:1 6347:1:0 6706:1:0 6969:0:-1 7248:1:0 "
		.. "7252:1:0 7336:0:1 7508:1:0 7693:1:0 8418:0:1 10128:1:0 10485:1:0 10757:0:1 11214:1:0 11920:0:1 12194:0:-1 "
		.. "12829:1:0 13011:1:0 13099:0:1 13275:0:1 13367:1:0 13369:1:0 13639:0:1 13808:1:0 13909:1:0 14084:0:1 14085:0:1 "
		.. "14179:0:1 14449:1:0 14625:0:1 14714:1:0 14989:1:0 15262:0:1 15344:0:1 15525:1:0 15529:1:0",
		"(%d+):(%-?%d+):(%-?%d+)") do
		TRIGFIX[R.tonumber(a_)] = { R.tonumber(dc), R.tonumber(ds) }
	end
	local TB = buffer.create(4)
	local function bump(v, n)
		if n == 0 then return v end
		buffer.writef32(TB, 0, math.abs(v))
		buffer.writei32(TB, 0, buffer.readi32(TB, 0) + n)
		local r = buffer.readf32(TB, 0)
		return v < 0 and -r or r
	end
	local function trig(deg)
		local rad = f32(f32(deg) * f32(math.pi / 180))
		local c, s = f32(math.cos(rad)), f32(math.sin(rad))
		if deg % 1 == 0 then
			local fx = TRIGFIX[math.abs(deg)]
			if fx then c, s = bump(c, fx[1]), bump(s, fx[2]) end
		end
		return c, s
	end
	local ROOT = { lx = 0, ly = 0, lcx = 0, lcy = 0, w = 0, h = 0, cum = 1, rcx = 0, rcy = 0, c = 1, s = 0, rot = 0,
		x = 0, y = 0, gui = false }
	local function layout(q, depth)
		if depth > 64 or not isP(q) or not INFO[q] then return ROOT end
		local info = INFO[q]
		local cls = info.className
		if not cls or not classIs(cls, "GuiObject") then
			if cls and classIs(cls, "LayerCollector") then
				local w, h = rootSize(q)
				return { lx = 0, ly = 0, lcx = f32(w * 0.5), lcy = f32(h * 0.5), w = w, h = h, cum = 1,
					rcx = f32(w * 0.5), rcy = f32(h * 0.5), c = 1, s = 0, rot = 0, x = 0, y = 0, gui = false }
			end
			return ROOT
		end
		local par = info.props.Parent
		local P = layout(par, depth + 1)
		local pw, ph, pcum = P.w, P.h, P.cum
		-- the parent's content box (UIPadding), relative to the parent's corner
		local ox, oy, cw, ch = 0, 0, pw, ph
		local pad = P.gui and kidOf(par, "UIPadding")
		if pad then
			local pp = INFO[pad].props
			local function padOf(name, ref)
				local s, o = udim(pp[name])
				if not s then return 0 end
				return f32(f32(s * ref) + o * pcum)
			end
			local pl, pr, pt, pb = padOf("PaddingLeft", pw), padOf("PaddingRight", pw), padOf("PaddingTop", ph), padOf("PaddingBottom", ph)
			ox, oy = pl, pt
			cw, ch = f32(pw - pl - pr), f32(ph - pt - pb)
			if not CFG.gui_old then
				if cw < 0 then ox, cw = f32(ox + cw), -cw end
				if ch < 0 then oy, ch = f32(oy + ch), -ch end
			end
		end
		local d = GUI_DEFAULT_SIZE[cls] or { 100, 100 }
		local sz = info.props.Size and M.udim2(info.props.Size) or { 0, d[1], 0, d[2] }
		local ps = info.props.Position and M.udim2(info.props.Position) or { 0, 0, 0, 0 }
		local w = f32(f32(sz[1] * cw) + sz[2] * pcum)
		local h = f32(f32(sz[3] * ch) + sz[4] * pcum)
		local con = kidOf(q, "UISizeConstraint")
		if con then
			local cp = INFO[con].props
			local mnx, mny = vec2(cp.MinSize, 0, 0)
			local mxx, mxy = vec2(cp.MaxSize, R.huge, R.huge)
			w = R.max(R.min(w, mxx * pcum), mnx * pcum)
			h = R.max(R.min(h, mxy * pcum), mny * pcum)
		end
		local us = kidOf(q, "UIScale")
		local S = 1
		if us then
			local s = INFO[us].props.Scale
			if R.type(s) == "number" then S = s end
		end
		w, h = f32(w * S), f32(h * S)
		local ax, ay = vec2(info.props.AnchorPoint, 0, 0)
		local own = num(info.props.Rotation)
		if CFG.gui_old then
			-- (the model before Round 44: no rotation, no centre, signed content box)
			local x = f32(f32(P.lx + ox + f32(ps[1] * cw)) + ps[2] * pcum)
			local y = f32(f32(P.ly + oy + f32(ps[3] * ch)) + ps[4] * pcum)
			x, y = f32(x - f32(ax * w)), f32(y - f32(ay * h))
			return { lx = x, ly = y, lcx = x, lcy = y, w = w, h = h, cum = pcum * S, rcx = x, rcy = y, c = 1, s = 0,
				rot = P.rot + own, x = x, y = y, gui = true }
		end
		local function corner(pp, o, sc, c, off, a, size)
			local xa = f32(f32(f32(pp + o) + f32(sc * c)) + f32(off * pcum))
			return f32(xa - f32(a * size))
		end
		local ux, uy = corner(P.lx, ox, ps[1], cw, ps[2], ax, w), corner(P.ly, oy, ps[3], ch, ps[4], ay, h)
		local hw, hh = f32(w * 0.5), f32(h * 0.5)
		local lcx, lcy = f32(ux + hw), f32(uy + hh)
		local cx, cy = lcx, lcy
		if P.gui then
			if P.c == 1 and P.s == 0 then
				if P.lcx ~= P.rcx or P.lcy ~= P.rcy then
					cx, cy = f32(P.rcx + f32(lcx - P.lcx)), f32(P.rcy + f32(lcy - P.lcy))
				end
			else
				local rx, ry = f32(lcx - P.lcx), f32(lcy - P.lcy)
				cx = f32(P.rcx + f32(f32(rx * P.c) - f32(ry * P.s)))
				cy = f32(P.rcy + f32(f32(rx * P.s) + f32(ry * P.c)))
			end
		end
		local c, s = P.c, P.s
		if own ~= 0 then
			local oc, os_ = trig(own)
			if c == 1 and s == 0 then
				c, s = oc, os_
			else
				c, s = f32(f32(c * oc) - f32(s * os_)), f32(f32(s * oc) + f32(c * os_))
			end
		end
		return { lx = f32(lcx - hw), ly = f32(lcy - hh), lcx = lcx, lcy = lcy, w = w, h = h, cum = pcum * S,
			rcx = cx, rcy = cy, c = c, s = s, rot = P.rot + own, x = f32(cx - hw), y = f32(cy - hh), gui = true }
	end
	local ok, rec = R.pcall(layout, p, 0)
	if not ok or R.type(rec) ~= "table" then
		if CFG.gui_log then R.print("\0GUI", tok(p), k, "error", R.tostring(rec)) end
		return nil
	end
	local x, y, w, h, rot = rec.x, rec.y, rec.w, rec.h, rec.rot
	-- --cfg gui_log=true: print what the model answered (compare with Studio: output/round44b)
	if CFG.gui_log then R.print("\0GUI", tok(p), k, R.fmt("%.17g %.17g %.17g %.17g %s", x, y, w, h, R.tostring(rot))) end
	if k == "AbsoluteRotation" then return rot end
	local lib = __ROBLOX.datatypes.Vector2
	local v
	if k == "AbsoluteSize" then v = lib.new(w, h) else v = lib.new(x, y) end
	local r, good = wrapReal(v, tok(p) .. keySuffix(k), k)
	if good then return r end
	return nil
end
end
PMT.__index = function(p, k)
	local info = INFO[p]
	if CFG.trace or CFG.ptrace then R.print("[index]", info.name or info.hint, k) end
	if k == "Parent" and (info.nilParent or info.created) then return info.props.Parent end
	-- unknown objects: a Parent chain ends at workspace -> game -> nil after a
	-- few levels, like a real hierarchy (scripts walk up until workspace/nil)
	if k == "Parent" and info.props.Parent == nil and info.tname == "Instance" and p ~= WORKSPACEP then
		local depth, q = 0, p
		while q and INFO[q] and INFO[q].key == "Parent" do
			depth += 1
			q = INFO[q].parent
		end
		if depth >= 3 then return WORKSPACEP end
	end
	if SIGNAL_MEMBERS[info.tname] then
		local m = SIGNAL_MEMBERS[info.tname][k]
		if m == "method" then return methodFn(p, k) end
		if m == nil then
			R.error(R.fmt("%s is not a valid member of %s", R.tostring(k), info.tname), 0)
		end
	end
	local v = info.props[k]
	if v ~= nil then return v end
	-- derived geometry: Attachment.WorldPosition = Parent.CFrame * Position,
	-- BasePart.Position = CFrame.Position (scripts probe the engine's math)
	if (k == "WorldPosition" or k == "Position") and info.tname == "Instance" then
		local d = derivedPosition(p, info, k)
		if d ~= nil then return d end
	end
	if (k == "AbsoluteSize" or k == "AbsolutePosition" or k == "AbsoluteRotation") and not NATIVE
		and not CFG.no_guilayout and info.className and info.tname == "Instance" then
		local g = guiLayoutValue(p, k)
		if g ~= nil then return g end
	end
	local rv = REALV[p]
	if rv ~= nil and R.type(k) == "string" then
		local isInst = R.typeof(rv) == "Instance"
		local ok, x = R.pcall(function() return rv[k] end)
		if not ok then
			if not isInst and x ~= CHAIN.DT_UNSUPPORTED then R.error(x, 2) end
		elseif R.type(x) ~= "function" then
			local w, good = wrapReal(x, tok(p) .. keySuffix(k), k)
			if good then return w end
		end
	end
	if info.genv then
		return nil
	end
	if info.tname == "Enums" and R.type(k) == "string" and API.enums[k] then
		return enumType(k)
	end
	if info.tname == "Enum" and info.enumName then
		local e = API.enums[info.enumName]
		if e and e.byName[k] then return enumItem(info.enumName, k) end
		if k == "GetEnumItems" or k == "FromName" or k == "FromValue" then return methodFn(p, k) end
	end
	if info.tname == "EnumItem" and k == "IsA" then
		return methodFn(p, k)
	end
	-- Faces / Axes: boolean members from the constructor's NormalId / Axis items
	-- (Script42 checks Faces.new(Front, Left).Front and spins on a wrong answer)
	if (info.tname == "Faces" or info.tname == "Axes") and info.ctor and R.type(k) == "string" then
		local axisOf = { Right = "X", Left = "X", Top = "Y", Bottom = "Y", Back = "Z", Front = "Z" }
		local isFaces = info.tname == "Faces"
		local want = isFaces and (axisOf[k] and k) or (axisOf[k] or ((k == "X" or k == "Y" or k == "Z") and k))
		if want then
			local a = info.ctor.args
			for i = 1, a.n do
				local ai = isP(a[i]) and INFO[a[i]]
				if ai and ai.tname == "EnumItem" then
					local n = ai.props.Name
					if isFaces then
						if ai.enumName == "NormalId" and n == want then return true end
					elseif (ai.enumName == "NormalId" and axisOf[n] == want) or (ai.enumName == "Axis" and n == want) then
						return true
					end
				end
			end
			return false
		end
	end
	local dm = DT_MEMBERS[info.tname]
	if dm and R.type(k) == "string" and dm[k] and REALV[p] == nil then
		if dm[k] == "n" then return 0 end
		local c = indexP(p, k)
		INFO[c].tname = dm[k]
		INFO[c].className = nil
		return c
	end
	local cls = info.className
	if cls and API.classes[cls] and R.type(k) == "string" then
		local kind = memberKind(cls, k)
		if kind == "method" then return methodFn(p, k) end
		if kind == "event" then
			-- like Roblox: a new signal object per index, equal under ==
			local c = newP({ kind = "index", parent = p, key = k, tname = "RBXScriptSignal", hint = k,
				sigKey = info.id .. "." .. k })
			return c
		end
		if kind == "prop" then
			local vt = propType(cls, k)
			if k == "JobId" and cls == "DataModel" and not CFG.proxy_jobid then
				-- Round 61 (maru.txt): a live server's JobId is a plain GUID string; as a proxy,
				-- the script's hash over it grew one concatenation text per byte (out of memory)
				return R.tostring(CFG.job_id or "6f0c2a7e-3b9d-4c51-8e2a-91d4b7c0f3a6")
			end
			if vt and NUMERIC_T[vt] then
				if (k == "DistributedGameTime" or k == "ElapsedTime") and not CFG.no_env149 then
					-- game time moves on (Luraph 14.9 checks it grew across task.wait)
					local now = (CHAIN.sclock or os.clock)()
					CHAIN.t0clock = CHAIN.t0clock or (now - 1)
					return now - CHAIN.t0clock
				end
				return NUM_DEFAULT[k] or 0
			end
			local c = indexP(p, k)
			if vt and DT_MEMBERS[vt] then
				INFO[c].tname = vt
				INFO[c].className = nil
			elseif vt == "bool" then
				INFO[c].tname = "boolean"
				INFO[c].className = nil
			elseif vt == "string" then
				INFO[c].tname = "string"
				INFO[c].className = nil
			end
			return c
		end
	end
	if isMethodName(k) and info.tname ~= "table" then
		return methodFn(p, k)
	end
	return indexP(p, k)
end
PMT.__newindex = function(p, k, v)
	local info = INFO[p]
	if CFG.ptrace then R.print("[newindex]", info.name or info.hint, k, R.typeof(v)) end
	if k == "Parent" and info.destroyed then
		R.error(R.fmt("The Parent property of %s is locked, current parent: NULL, new parent %s",
			instName(p), isP(v) and instName(v) or "NULL"), 0)
	end
	emit({ text = tok(p) .. keySuffix(k) .. " = " .. fmt(v) })
	local rv = REALV[p]
	-- (offline twins are datatype models: an assignment is only recorded, as before)
	if NATIVE and rv ~= nil and k ~= "Parent" and R.type(k) == "string" then
		local u = unwrapArgs(table.pack(v))
		if u then
			local ok, err = R.pcall(function() rv[k] = u[1] end)
			if not ok then R.error(err, 2) end
		end
	end
	if k == "Parent" and (v == nil or isP(v)) then
		setParent(p, v)
	else
		info.props[k] = v
	end
end
PMT.__call = onCall
-- research (--cfg pert_log=true / pert_n=K): count every plain value (number,
-- string, boolean) a proxy read or call hands the script; pert_n changes the
-- K-th one (number +1 or *1.001, string .. "x", boolean flipped) to find the
-- answers the decryption keys are built from
if CFG.pert_n or CFG.pert_log or CFG.pert_set then
	do
		local cnt = 0
		local function pert(tag, k, ...)
			local r = table.pack(...)
			for i = 1, r.n do
				local v = r[i]
				local t = R.type(v)
				if t == "number" or t == "string" or t == "boolean" then
					cnt += 1
					if CFG.pert_log then
						CHAIN.pertLog = CHAIN.pertLog or {}
						R.insert(CHAIN.pertLog, cnt .. "\t" .. tag .. "\t" .. R.tostring(k) .. "#" .. i .. "\t" .. t .. "\t"
							.. R.gsub(string.sub(R.tostring(v), 1, 60), "[%c]", "?"))
					end
					local hit = cnt == CFG.pert_n
					if not hit and CFG.pert_set then
						-- --cfg pert_set="a-b,c,..." (bisecting groups)
						for lo, hi in string.gmatch(R.tostring(CFG.pert_set), "(%d+)%-?(%d*)") do
							lo = R.tonumber(lo); hi = R.tonumber(hi) or lo
							if cnt >= lo and cnt <= hi then hit = true break end
						end
					end
					if hit then
						if t == "number" then
							if CFG.pert_add then r[i] = v + R.tonumber(CFG.pert_add)
							else r[i] = (v == 0) and 1 or ((v % 1 == 0) and v + 1 or v * 1.001) end
						elseif t == "string" then
							r[i] = v .. "x"
						else
							r[i] = not v
						end
					end
				end
			end
			return R.unpack(r, 1, r.n)
		end
		CHAIN.pertv = pert
		local idx0, call0 = PMT.__index, PMT.__call
		PMT.__index = function(p, k) return pert("idx", k, idx0(p, k)) end
		PMT.__call = function(p, ...)
			local i = INFO[p]
			return pert("call", i and (i.name or i.hint or i.key), call0(p, ...))
		end
	end
end
-- research (--cfg cdepth_log=true): how many C levels (pcall nesting) are left
-- when the script touches a stand-in object; the harness's own metamethod
-- work needs a few more levels than Roblox's C functions
if CFG.cdepth_log then
	do
		local function left()
			local n = 0
			local function r() n += 1; R.pcall(r) end
			R.pcall(r)
			return n
		end
		CHAIN.cleft = left
		local idx0, call0, nidx0 = PMT.__index, PMT.__call, PMT.__newindex
		local function note(kind, p, k)
			local n = left()
			if n < (R.tonumber(CFG.cdepth_log) or 30) then
				local i = INFO[p]
				R.print("\0CDEPTH", n, kind, i and R.tostring(i.name or i.hint or i.tname) or "?", R.tostring(k))
			end
		end
		PMT.__index = function(p, k) note("idx", p, k) return idx0(p, k) end
		PMT.__newindex = function(p, k, v) note("nidx", p, k) return nidx0(p, k, v) end
		PMT.__call = function(p, ...) note("call", p, "") return call0(p, ...) end
	end
end
PMT.__tostring = function(p)
	if REALV[p] ~= nil then return R.tostring(REALV[p]) end
	return "<" .. (INFO[p].hint or "proxy") .. ">"
end
PMT.__concat = function(a, b)
	if opaqueType(a) or opaqueType(b) then
		R.error(R.fmt("attempt to concatenate %s with %s", luaTypeName(a), luaTypeName(b)), 2)
	end
	return exprP(fmt(a) .. " .. " .. fmt(b), "string")
end
PMT.__add = binop("+")
PMT.__sub = binop("-")
PMT.__mul = binop("*")
PMT.__div = binop("/")
PMT.__idiv = binop("//")
PMT.__mod = binop("%")
PMT.__pow = binop("^")
PMT.__unm = function(a)
	if opaqueType(a) then
		R.error(R.fmt("attempt to perform arithmetic (unm) on %s", luaTypeName(a)), 2)
	end
	if REALV[a] ~= nil then
		local ok, r = R.pcall(function() return -REALV[a] end)
		if not ok and NATIVE then R.error(r, 2) end
		if ok then
			local w, good = wrapReal(r, "(-" .. fmt(a) .. ")", nil)
			if good then return w end
		end
	end
	return exprP("(-" .. fmt(a) .. ")", INFO[a].tname)
end
PMT.__len = function(p)
	return 1
end
PMT.__eq = function(a, b)
	if CFG.ptrace then R.print("[eq]", INFO[a] and (INFO[a].name or INFO[a].hint), INFO[b] and (INFO[b].name or INFO[b].hint)) end
	local ra, rb = REALV[a], REALV[b]
	if ra ~= nil and rb ~= nil then
		if CFG.dt_log then
			CHAIN.dtLog = CHAIN.dtLog or {}
			R.insert(CHAIN.dtLog, fmt(a) .. " == " .. fmt(b) .. "\t" .. R.tostring(ra == rb))
		end
		return ra == rb
	end
	local ia, ib = INFO[a], INFO[b]
	if ia and ib and ia.sigKey and ia.sigKey == ib.sigKey then return true end
	return R.rawequal(a, b)
end
PMT.__lt = function(a, b)
	comment("condition: " .. fmt(a) .. " < " .. fmt(b) .. "  (assumed true)")
	return true
end
PMT.__le = function(a, b)
	comment("condition: " .. fmt(a) .. " <= " .. fmt(b) .. "  (assumed false)")
	return false
end
PMT.__iter = function(p)
	return iterProxy(p, nil)
end
PMT.__metatable = "The metatable is locked"

---------------------------------------------------------------------------
-- the fake environment
---------------------------------------------------------------------------
local function anyProxy(...)
	local n = R.select("#", ...)
	if n <= 3 then
		for i = 1, n do
			if isP((R.select(i, ...))) then return true end
		end
		return false
	end
	-- many arguments (string.char(unpack(t)) in Luraph's decompressor): one
	-- pack instead of select(i, ...) per argument, which is quadratic
	local t = { ... }
	for i = 1, n do
		local v = t[i]
		if R.type(v) == "userdata" and INFO[v] ~= nil then return true end
	end
	return false
end

-- wraps a library so calls involving proxies become expressions
-- --cfg depth_log=true (research): per-function nesting depth and call counts
CHAIN.depthMax, CHAIN.depthCur, CHAIN.depthCalls = {}, {}, {}
CHAIN.depthCall = function(label, f, ...)
	-- (no pcall here: a C frame per level would change the C-stack probes)
	local cur = (CHAIN.depthCur[label] or 0) + 1
	CHAIN.depthCur[label] = cur
	CHAIN.depthCalls[label] = (CHAIN.depthCalls[label] or 0) + 1
	if cur > (CHAIN.depthMax[label] or 0) then CHAIN.depthMax[label] = cur end
	local r = table.pack(f(...))
	CHAIN.depthCur[label] = cur - 1
	return R.unpack(r, 1, r.n)
end
-- Round 26: a table rebuilt like C's luaL_register (presized constructor,
-- fields set in `order`; keys not listed follow in pairs() order). Luraph
-- 15.1 hashes library member names in pairs() order, which depends on it.
CHAIN.reorder = function(t, order)
	local keys, seen = {}, {}
	for nm in string.gmatch(order, "[^,]+") do
		if R.rawget(t, nm) ~= nil and not seen[nm] then seen[nm] = true; R.insert(keys, nm) end
	end
	for k in R.pairs(t) do
		if not seen[k] then seen[k] = true; R.insert(keys, k) end
	end
	local parts = {}
	for i, k in R.ipairs(keys) do parts[i] = "[" .. R.fmt("%q", R.tostring(k)) .. "]=v[" .. i .. "]" end
	local vals = {}
	for i, k in R.ipairs(keys) do vals[i] = R.rawget(t, k) end
	local f = R.loadstring("local v=...;return {" .. R.concat(parts, ",") .. "}")
	return f(vals)
end
-- Round 33 (--cfg exec_env=true): the Real executor's global tables, "name:type" in
-- pairs() order (t) and an insertion order that reproduces that order (i)
CHAIN.EXEC_ENV = {
	l1t = "cleartpqueue:function,IY_LOADED:boolean,rconsolehide:function,mouse_scroll:function,clonefunction:function,clear_teleport_queue:function,cansignalreplicate:function,mouse2_release:function,isluaclosure:function,debug:table,consolecreate:function,queue_on_teleport:function,getexecutorname:function,lz4decompress:function,get_script_bytecode:function,del_file:function,append_file_async:function,getcurrentactor:function,is_exploit_function:function,crypt:table,console_show:function,getrenv:function,get_hwid:function,isexecutorfunction:function,toclipboard:function,newcclosure:function,queue_on_tp:function,request:function,is_c_closure:function,compare_function:function,list_files:function,shared:table,make_folder:function,LineDynamic:table,key_click:function,is_lclosure:function,lz4_decompress:function,isexecutorclosure:function,clone_ref:function,clear_draw_cache:function,is_executor_function:function,isfile:function,getproto:function,saveplace:function,is_newcclosure:function,isrbxactive:function,getdeletedactors:function,make_readonly:function,getstack:function,get_actor_from_thread:function,gethiddengui:function,RakNet:table,get_tenv:function,is_readonly:function,console_clear:function,is_network_owner:function,mousemoveabs:function,dofileasync:function,base64decode:function,mouse1click:function,getregistry:function,consoleshow:function,get_comm_channel:function,compare_functions:function,makereadonly:function,CFrameRotationType:table,rconsoleerr:function,isvalidlevel:function,gettenv:function,restorefunction:function,check_caller:function,get_hidden_gui:function,getactorstates:function,setstack:function,HttpGet:function,readfileasync:function,getscriptglobals:function,mouse1_release:function,sethiddenproperty:function,writefile:function,base64_encode:function,getconstant:function,filtergc:function,write_syn_asset:function,getscriptclosure:function,PointOffset:table,getthreadcaps:function,get_metafield:function,get_reg:function,writecustomasset:function,comparefunction:function,set_stack_hidden:function,getscriptfromthread:function,get_hidden_ui:function,get_deleted_actors:function,getcallbackvalue:function,setrenderproperty:function,info:function,websocket:table,base64:table,setconstant:function,gethiddenprops:function,clone_reference:function,getinstances:function,getconstants:function,firetouchinterest:function,getallthreads:function,get_actor_from_state:function,get_namecall_method:function,write_file_async:function,get_hidden_properties:function,is_our_closure:function,Drawing:table,getsignalargumentsinfo:function,get_custom_asset:function,getidentity:function,getrenderproperty:function,run_on_thread:function,Point3D:table,get_thread_identity:function,key_release:function,consoleprint:function,set_thread_context:function,getmenv:function,setthreadcaps:function,firetouchtransmitter:function,run_on_actor:function,writefileasync:function,get_pid:function,getfflagtype:function,get_actor_states:function,newlclosure:function,set_thread_identity:function,read_file_async:function,setthreadidentity:function,load_file:function,is_our_thread:function,isourthread:function,delfolder:function,console_warn:function,keyrelease:function,get_script_from_thread:function,__mcp_hb:table,makewritable:function,getscripthash:function,getmetafield:function,has_metafield:function,hasmetafield:function,is_cclosure:function,isexploitfunction:function,set_hidden_stack:function,base64_decode:function,get_all_threads:function,mouse2click:function,get_hui:function,fireproximityprompt:function,is_folder:function,set_namecall_method:function,mouse2_click:function,islclosure:function,get_thread_context:function,getstateenv:function,getnamecallmethod:function,get_script_globals:function,set_untouched:function,setuntouched:function,restore_closure:function,get_current_actor:function,lz4compress:function,is_untouched:function,isstackhidden:function,getscriptbytecode:function,detour_function:function,console_destroy:function,get_gc_objects:function,isuntouched:function,get_script_closure:function,setrawmetatable:function,get_raw_metatable:function,setfpscap:function,setstackhidden:function,replicate_signal:function,savefiledialog:function,is_executor_closure:function,getrawmetatable:function,set_render_property:function,fireclickdetector:function,make_writeable:function,makewriteable:function,sethiddenstack:function,set_readonly:function,setreadonly:function,isreadonly:function,rconsoleshow:function,get_connections:function,consolename:function,getconnections:function,set_fps_cap:function,fire_proximity_prompt:function,get_signal_whitelist:function,getactorfromstate:function,runonactor:function,can_signal_replicate:function,console_input:function,PointInstance:table,makefolder:function,read_file:function,isluau:function,set_hidden_property:function,set_rbx_clipboard:function,get_actors:function,detourfunction:function,Signal:table,isscriptable:function,raknet:table,firesignal:function,replicatesignal:function,rconsolesettitle:function,hookmetamethod:function,decompile:function,isnewcclosure:function,checkparallel:function,get_script_thread:function,consoledestroy:function,getscriptthread:function,get_script_function:function,getscriptfunction:function,isgameactive:function,get_hidden_property:function,set_raw_metatable:function,http:table,getrunningscripts:function,getcommchannel:function,setthreadcontext:function,writesynasset:function,getsenv:function,get_scripts:function,get_signal_arguments:function,openfolderdialog:function,get_instances:function,get_signal_arguments_info:function,get_running_scripts:function,fire_touch_interest:function,isparallel:function,get_menv:function,getthreadcontext:function,isfunctionhooked:function,getloadedmodules:function,mouse1_click:function,getsignalarguments:function,getcallingscript:function,cloneref:function,loadstring:function,get_process_identifier:function,is_rbx_active:function,is_luau:function,save_instance:function,del_folder:function,gethiddenui:function,getprotos:function,mouse1_press:function,DecompilerOptions:table,setclipboard:function,hookfunction:function,check_parallel:function,getexecutorversion:function,write_file:function,mouse2release:function,get_simulation_radius:function,getsimulationradius:function,http_request:function,console_info:function,rconsoleinfo:function,hook_meta_method:function,queueonteleport:function,rconsolename:function,consolewrite:function,getrendersteppedlist:function,has_metatable:function,getupvalue:function,gethiddenproperties:function,consolehide:function,getproperties:function,gethiddenproperty:function,consolesettitle:function,setidentity:function,appendfileasync:function,setscriptable:function,set_clipboard:function,consoleinfo:function,HttpPost:function,setupvalue:function,isfolder:function,console_print:function,is_scriptable:function,isfunchooked:function,identifyexecutor:function,setrbxclipboard:function,fire_signal:function,getscripts:function,fire_click_detector:function,new_cclosure:function,SaveInstanceOptions:table,dumpstring:function,setfflag:function,getfflag:function,keypress:function,set_scriptable:function,get_state_env:function,message_box:function,getupvalues:function,hook_metamethod:function,rconsoleclear:function,getpid:function,gethwid:function,consoleerr:function,is_game_active:function,getprocessidentifier:function,getfunctionhash:function,messagebox:function,consoleclear:function,clear_tp_queue:function,getinfo:function,consolewarn:function,is_function_hooked:function,console_create:function,loadfile:function,write_custom_asset:function,set_simulation_radius:function,PointMouse:userdata,queueontp:function,get_fps_cap:function,clonefunc:function,getfpscap:function,get_executor_version:function,get_executor_name:function,getactors:function,identify_executor:function,openfiledialog:function,clearteleportqueue:function,checkcaller:function,lz4:table,rconsoledestroy:function,GetObjects:function,HttpPostAsync:function,new_c_closure:function,restore_function:function,console_hide:function,cleardrawcache:function,setsimulationradius:function,isnetworkowner:function,getcallbackmember:function,get_gc:function,hook_function:function,filter_gc:function,WebSocket:table,get_nil_instances:function,getnilinstances:function,saveinstance:function,restorefunc:function,checkclosure:function,load_file_async:function,cache:table,mousescroll:function,_G:table,getsignalwhitelist:function,Point2D:table,compareinstances:function,mousemoverel:function,replace_closure:function,delfile:function,mouse_move_abs:function,mouse2_press:function,readfile:function,getsynasset:function,gethui:function,setnamecallmethod:function,is_l_closure:function,hasmetatable:function,mouse1release:function,DecompilerFormatter:table,mouse1press:function,getthreadidentity:function,do_file_async:function,is_valid_level:function,base64encode:function,getcustomasset:function,replaceclosure:function,hookfunc:function,keytap:function,runonthread:function,get_calling_script:function,is_render_obj:function,rconsoleprint:function,iswindowactive:function,keyclick:function,save_place:function,get_script_hash:function,restore_func:function,consoleinput:function,openfilesdialog:function,get_senv:function,get_syn_asset:function,get_loaded_modules:function,isourclosure:function,is_hidden_stack:function,is_newc_closure:function,listfiles:function,is_file:function,check_closure:function,is_stack_hidden:function,getactorthreads:function,createcommchannel:function,validlevel:function,console_err:function,get_actor_threads:function,rconsolewarn:function,create_comm_channel:function,mouse2press:function,restoreclosure:function,new_l_closure:function,loadfileasync:function,do_file:function,mouse_move_rel:function,iscclosure:function,get_render_stepped_list:function,appendfile:function,get_callback_value:function,console_name:function,key_press:function,new_lclosure:function,lz4_compress:function,is_func_hooked:function,ishiddenstack:function,compare_instances:function,clonereference:function,getgc:function,is_parallel:function,comparefunctions:function,rconsolewrite:function,getgenv:function,hook_func:function,get_properties:function,is_new_c_closure:function,rconsoleinput:function,get_render_property:function,getreg:function,getactorfromthread:function,isrenderobj:function,clearqueueonteleport:function,dofile:function,get_function_hash:function,rconsolecreate:function,HttpGetAsync:function,append_file:function",
	l1i = "cleartpqueue,IY_LOADED,rconsolehide,mouse_scroll,clonefunction,clear_teleport_queue,cansignalreplicate,mouse2_release,isluaclosure,debug,consolecreate,queue_on_teleport,getexecutorname,lz4decompress,get_script_bytecode,del_file,append_file_async,getcurrentactor,is_exploit_function,crypt,console_show,getrenv,get_hwid,isexecutorfunction,toclipboard,newcclosure,queue_on_tp,request,is_c_closure,compare_function,list_files,shared,make_folder,LineDynamic,key_click,is_lclosure,lz4_decompress,isexecutorclosure,clone_ref,clear_draw_cache,is_executor_function,isfile,getproto,saveplace,is_newcclosure,isrbxactive,getdeletedactors,make_readonly,getstack,get_actor_from_thread,gethiddengui,RakNet,get_tenv,is_readonly,console_clear,is_network_owner,mousemoveabs,dofileasync,base64decode,mouse1click,getregistry,consoleshow,get_comm_channel,compare_functions,makereadonly,CFrameRotationType,rconsoleerr,isvalidlevel,gettenv,restorefunction,check_caller,get_hidden_gui,getactorstates,setstack,HttpGet,readfileasync,getscriptglobals,mouse1_release,sethiddenproperty,writefile,base64_encode,getconstant,filtergc,write_syn_asset,getscriptclosure,PointOffset,getthreadcaps,get_reg,writecustomasset,comparefunction,set_stack_hidden,getscriptfromthread,get_hidden_ui,get_deleted_actors,setrenderproperty,info,base64,setconstant,clone_reference,getinstances,getconstants,firetouchinterest,get_actor_from_state,write_file_async,get_hidden_properties,is_our_closure,Drawing,getsignalargumentsinfo,getrenderproperty,run_on_thread,Point3D,consoleprint,firetouchtransmitter,run_on_actor,writefileasync,get_pid,get_actor_states,newlclosure,read_file_async,load_file,delfolder,console_warn,keyrelease,__mcp_hb,makewritable,getscripthash,is_cclosure,isexploitfunction,set_hidden_stack,base64_decode,get_all_threads,get_hui,fireproximityprompt,is_folder,islclosure,get_thread_context,getstateenv,get_script_globals,restore_closure,get_current_actor,lz4compress,isstackhidden,getscriptbytecode,detour_function,console_destroy,get_gc_objects,setfpscap,setstackhidden,replicate_signal,savefiledialog,is_executor_closure,set_render_property,fireclickdetector,sethiddenstack,rconsoleshow,consolename,set_fps_cap,fire_proximity_prompt,runonactor,console_input,PointInstance,makefolder,read_file,set_hidden_property,detourfunction,isscriptable,raknet,rconsolesettitle,hookmetamethod,isnewcclosure,checkparallel,consoledestroy,isgameactive,get_hidden_property,set_raw_metatable,http,getcommchannel,setthreadcontext,get_signal_arguments,get_instances,get_signal_arguments_info,fire_touch_interest,isparallel,get_menv,getthreadcontext,isfunctionhooked,mouse1_click,getsignalarguments,cloneref,get_process_identifier,is_luau,del_folder,getprotos,hookfunction,check_parallel,getexecutorversion,write_file,mouse2release,console_info,rconsoleinfo,hook_meta_method,queueonteleport,rconsolename,consolewrite,has_metatable,getupvalue,consolesettitle,setidentity,appendfileasync,set_clipboard,consoleinfo,HttpPost,setupvalue,isfolder,console_print,isfunchooked,identifyexecutor,setrbxclipboard,fire_signal,getscripts,fire_click_detector,new_cclosure,SaveInstanceOptions,dumpstring,keypress,set_scriptable,get_state_env,getupvalues,hook_metamethod,rconsoleclear,consoleerr,is_game_active,getfunctionhash,messagebox,getinfo,consolewarn,is_function_hooked,console_create,loadfile,write_custom_asset,set_simulation_radius,PointMouse,clonefunc,getactors,openfiledialog,clearteleportqueue,checkcaller,lz4,rconsoledestroy,new_c_closure,restore_function,setsimulationradius,hook_function,filter_gc,WebSocket,saveinstance,restorefunc,checkclosure,cache,_G,getsignalwhitelist,Point2D,compareinstances,replace_closure,delfile,readfile,getsynasset,gethui,setnamecallmethod,is_l_closure,hasmetatable,DecompilerFormatter,getthreadidentity,do_file_async,getcustomasset,replaceclosure,hookfunc,runonthread,get_calling_script,is_render_obj,keyclick,save_place,get_script_hash,consoleinput,get_senv,get_loaded_modules,check_closure,getactorthreads,createcommchannel,console_err,rconsolewarn,mouse2press,restoreclosure,mouse_move_rel,get_render_stepped_list,appendfile,get_callback_value,console_name,key_press,lz4_compress,is_func_hooked,ishiddenstack,clonereference,comparefunctions,get_properties,rconsoleinput,getreg,clearqueueonteleport,dofile,get_function_hash,HttpGetAsync,append_file,rconsolecreate,isrenderobj,getactorfromthread,get_render_property,is_new_c_closure,hook_func,getgenv,rconsolewrite,is_parallel,getgc,compare_instances,new_lclosure,iscclosure,do_file,loadfileasync,new_l_closure,create_comm_channel,get_actor_threads,validlevel,is_stack_hidden,is_file,listfiles,is_newc_closure,is_hidden_stack,isourclosure,get_syn_asset,openfilesdialog,restore_func,iswindowactive,rconsoleprint,keytap,base64encode,is_valid_level,mouse1press,mouse1release,mouse2_press,mouse_move_abs,mousemoverel,mousescroll,load_file_async,getnilinstances,get_nil_instances,get_gc,getcallbackmember,isnetworkowner,cleardrawcache,console_hide,HttpPostAsync,GetObjects,identify_executor,get_executor_name,get_executor_version,getfpscap,get_fps_cap,queueontp,clear_tp_queue,consoleclear,getprocessidentifier,gethwid,getpid,message_box,getfflag,setfflag,is_scriptable,setscriptable,gethiddenproperty,getproperties,consolehide,gethiddenproperties,getrendersteppedlist,http_request,getsimulationradius,get_simulation_radius,setclipboard,DecompilerOptions,mouse1_press,gethiddenui,save_instance,is_rbx_active,loadstring,getcallingscript,getloadedmodules,get_running_scripts,openfolderdialog,get_scripts,getsenv,writesynasset,getrunningscripts,getscriptfunction,get_script_function,getscriptthread,get_script_thread,decompile,replicatesignal,firesignal,Signal,get_actors,set_rbx_clipboard,isluau,can_signal_replicate,getactorfromstate,get_signal_whitelist,getconnections,get_connections,isreadonly,setreadonly,set_readonly,makewriteable,make_writeable,getrawmetatable,get_raw_metatable,setrawmetatable,get_script_closure,isuntouched,is_untouched,setuntouched,set_untouched,getnamecallmethod,mouse2_click,set_namecall_method,mouse2click,hasmetafield,has_metafield,getmetafield,get_script_from_thread,isourthread,is_our_thread,setthreadidentity,set_thread_identity,getfflagtype,setthreadcaps,getmenv,set_thread_context,key_release,get_thread_identity,getidentity,get_custom_asset,get_namecall_method,getallthreads,gethiddenprops,websocket,getcallbackvalue,get_metafield",
	l2t = "DockWidgetPluginGuiInfo:table,warn:function,tostring:function,gcinfo:function,InstanceHandle:table,os:table,tick:function,task:table,getfenv:function,userdata: 0xb70dc36fe54c6cbc:function,debug:table,NumberSequence:table,assert:function,rawlen:function,tonumber:function,Color3:table,Enum:userdata,Delay:function,OverlapParams:table,Path2DControlPoint:table,SecurityCapabilities:table,AdReward:table,userdata: 0x32f8964a529df670:function,ypcall:function,vector:table,RotationCurveKey:table,loadstring:function,version:function,coroutine:table,Stats:function,NumberRange:table,buffer:table,PhysicalProperties:table,stats:function,Workspace:userdata,PluginManager:function,UserSettings:function,settings:function,Ray:table,NumberSequenceKeypoint:table,Version:function,Vector2:table,printidentity:function,Game:userdata,Content:table,spawn:function,FloatCurveKey:table,string:table,xpcall:function,WebViewParams:table,delay:function,Wait:function,print:function,wait:function,ElapsedTime:function,elapsedTime:function,RaycastParams:table,unpack:function,TweenInfo:table,time:function,require:function,Vector3:table,UDim2:table,Vector3int16:table,setmetatable:function,next:function,ValueCurveKey:table,User:table,Font:table,ipairs:function,CatalogSearchParams:table,DateTime:table,rawequal:function,Region3int16:table,collectgarbage:function,game:userdata,getmetatable:function,Spawn:function,PluginDrag:table,Region3:table,utf8:table,Random:table,CellId:table,rawset:function,PathWaypoint:table,CFrame:table,_VERSION:string,UDim:table,workspace:userdata,table:table,math:table,bit32:table,pcall:function,pairs:function,ColorSequenceKeypoint:table,type:function,typeof:function,SharedTable:table,select:function,Vector2int16:table,ColorSequence:table,rawget:function,newproxy:function,Rect:table,BrickColor:table,setfenv:function,Instance:table,Axes:table,error:function,Faces:table",
	l2i = "DockWidgetPluginGuiInfo,warn,tostring,gcinfo,InstanceHandle,os,tick,task,getfenv,debug,NumberSequence,assert,rawlen,tonumber,Color3,Enum,Delay,OverlapParams,Path2DControlPoint,SecurityCapabilities,AdReward,RotationCurveKey,coroutine,NumberRange,buffer,PhysicalProperties,PluginManager,Ray,NumberSequenceKeypoint,Version,Vector2,Game,Content,spawn,string,xpcall,WebViewParams,print,RaycastParams,unpack,TweenInfo,require,Vector3,Vector3int16,setmetatable,User,ipairs,rawequal,Region3int16,collectgarbage,game,getmetatable,Spawn,Region3,utf8,rawset,PathWaypoint,workspace,math,pcall,type,SharedTable,select,rawget,Rect,BrickColor,setfenv,Axes,error,Faces,Instance,newproxy,ColorSequence,Vector2int16,typeof,ColorSequenceKeypoint,pairs,bit32,table,UDim,_VERSION,CFrame,CellId,Random,PluginDrag,DateTime,CatalogSearchParams,Font,ValueCurveKey,next,UDim2,time,elapsedTime,ElapsedTime,wait,Wait,delay,FloatCurveKey,printidentity,settings,UserSettings,Workspace,stats,Stats,version,loadstring,vector,ypcall,userdata: 0x32f8964a529df670,userdata: 0xb70dc36fe54c6cbc",
	debug_insert = "getprotos,dumpheap,dumprefs,validlevel,isvalidlevel,resetmemorycategory,getregistry,getupvalues,dumpcodesize,getconstant,setmemorycategory,info,setconstant,tracerefs,getinfo,getproto,setupvalue,setstack,loadmodule,getconstants,getupvalue,profilebegin,profileend,traceback,getreg,getmemorycategory,getstack",
}
if CFG.exec_env then
	-- (its debug library: the executor's extra members, in its pairs() order)
	if CFG.debug_exec == nil then CFG.debug_exec = true end
	if CFG.debug_insert == nil then CFG.debug_insert = CHAIN.EXEC_ENV.debug_insert end
end
-- Round 26: hook names a source refers to (they are handed over as locals)
CHAIN.hookNames = function(src)
	local seen, names = {}, {}
	for nm in string.gmatch(src, "__[%u][%w_]*") do
		if not seen[nm] and R.rawget(CHAIN.H, nm) ~= nil then
			seen[nm] = true
			R.insert(names, nm)
		end
	end
	return names
end
local function wrapLib(libName, lib, tname)
	-- (a clone keeps the native table's pairs() order: Luraph hashes it)
	local out = CFG.lib_rebuild and {} or table.clone(lib)
	for k, f in R.pairs(lib) do
		if R.type(f) == "function" then
			local label = libName .. "." .. k
			out[k] = function(...)
				if anyProxy(...) then
					return exprP(label .. "(" .. fmtArgs(...) .. ")", tname)
				end
				return f(...)
			end
			-- --cfg byte_log=true (research, Round 26): every whole-string
			-- string.byte(s, 1, -1) (what the shell's FNV-1a hashes), "\0BYTELOG"
			if CFG.byte_log and libName == "string" and k == "byte" then
				local inner0 = out[k]
				out[k] = function(...)
					local s0, i0, j0 = ...
					if R.type(s0) == "string" and i0 == 1 and j0 == -1 then
						CHAIN.byteLog = CHAIN.byteLog or {}
						if #CHAIN.byteLog < 400 then
							R.insert(CHAIN.byteLog, R.tostring(CHAIN.H.__EX and CHAIN.H.__EX.n or -1) .. "\t" .. R.tostring(#s0) .. "\t" .. R.gsub(string.sub(s0, 1, 160), "[%c\128-\255]", function(c) return R.fmt("\\x%02x", string.byte(c)) end))
						end
					end
					return inner0(...)
				end
			end
			-- --cfg depth_log=true (research, Round 26): how deep the script nests
			-- each library function (recursion-limit probes), "\0DEPTH" lines
			if CFG.depth_log then
				local inner = out[k]
				out[k] = function(...)
					return CHAIN.depthCall(label, inner, ...)
				end
			end
		else
			out[k] = f
		end
	end
	return out
end

-- getgenv()/_G/shared are plain tables in executors (scripts rawget/rawset
-- and iterate them), so they are real tables here too. First assignments of
-- a key are logged through a metatable that getmetatable() does not reveal.
function genvTable(label)
	local t = {}
	GENVNAME[t] = label
	local shadow = {}
	CHAIN.genvShadow = CHAIN.genvShadow or {}
	CHAIN.genvShadow[t] = shadow
	return R.setmetatable(t, {
		__index = function(self, k)
			return genvMiss(self, label, shadow, k)
		end,
		__newindex = function(self, k, v)
			emit({ text = label .. keySuffix(k) .. " = " .. fmt(v) })
			R.rawset(self, k, v)
			shadow[k] = v
		end,
	})
end

-- User settings tables (`getgenv().Settings = { ["FPS Limit"] = 60, ... }`)
-- are created by the user's loader before the script runs, so a fresh state
-- has none and the script stops at its first `Settings["FPS Limit"]`. A miss
-- is remembered; when the run then fails with "attempt to index nil", the
-- driver re-runs with that key in CFG.auto_settings, which makes it a
-- settings table: every option the script reads is a named proxy (truthy,
-- so feature code runs and gets captured). Only keys that failed this way
-- are filled in, so `if getgenv().Loaded then return end` checks still see nil.
local AUTO_SETTINGS = {}
if R.type(CFG.auto_settings) == "string" then
	for k in string.gmatch(CFG.auto_settings, "([^\31]+)") do AUTO_SETTINGS[k] = true end
end
local function settingsTable(label)
	local t = {}
	return R.setmetatable(t, {
		__index = function(self, key)
			if R.type(key) ~= "string" and R.type(key) ~= "number" then return nil end
			local p = globalP(label .. keySuffix(key), "function")
			R.rawset(self, key, p)
			return p
		end,
	})
end
function genvMiss(self, label, shadow, k)
	if R.type(k) ~= "string" then return nil end
	if #k >= 12 and R.match(k, "^_*%x+$") and R.find(k, "%d") then return nil end
	if AUTO_SETTINGS[k] then
		local v = settingsTable(label .. keySuffix(k))
		R.rawset(self, k, v)
		shadow[k] = v       -- setup, not a write of the script
		return v
	end
	CHAIN.lastGenvMiss = k
	return nil
end
-- writes to keys that already exist bypass __newindex: before the next
-- statement is emitted, log every value that changed since (nothing
-- observable happened in between, so the order is kept)
CHAIN.syncGenv = function()
	CHAIN.syncing = true
	for t, shadow in R.next, CHAIN.genvShadow do
		local label = GENVNAME[t]
		for k, v in R.next, t do
			if not R.rawequal(shadow[k], v) then
				shadow[k] = v
				emit({ text = label .. keySuffix(k) .. " = " .. fmt(v) })
			end
		end
		for k in R.next, shadow do
			if R.rawget(t, k) == nil then
				shadow[k] = nil
				emit({ text = label .. keySuffix(k) .. " = nil" })
			end
		end
	end
	CHAIN.syncing = false
end

ENV = {}
local E = ENV
local RandomMT = {}
local RANDOM_STATE -- Random object -> generator state (set below)
local GENV = genvTable("getgenv()")
local collected = {}

-- plain Lua libraries
E.string = CFG.raw_libs and string or wrapLib("string", string, "string")
E.math = CFG.raw_libs and math or wrapLib("math", math, "number")
if CFG.buffer_diag or CFG.lenient_create then
	-- Clone the library so the diagnostic never mutates Luau's real table library.
	local t = table.clone(table)
	local create = t.create
	local createCalls = 0
	t.create = function(size, ...)
		createCalls += 1
		local sizeType = R.type(size)
		local invalid = sizeType ~= "number" or size ~= size or size == R.huge or size == -R.huge
			or size < 0 or size % 1 ~= 0 or size > 2147483647
		if CFG.buffer_diag then rememberCreateDiagnostic("table.create", size, createCalls) end
		if CFG.lenient_create and invalid then
			rememberCreateDiagnostic("table.create", size, createCalls, true)
			return {}
		end
		return create(size, ...)
	end
	E.table = t
else
	E.table = table
end
E.bit32 = bit32
E.coroutine = coroutine
-- Unicode NFC/NFD (tables generated by gen_unicode.py). Luraph feeds random
-- Hangul/Latin strings to utf8.nfcnormalize/nfdnormalize and checks results.
local UNorm = (function()
	local U = __UNICODE or { decomp = "", ccc = "", comp = "" }
	local decomp, ccc, comp = {}, {}, {}
	for k, v in string.gmatch(U.decomp, "(%x+):([%x,]+)") do
		local list = {}
		for x in string.gmatch(v, "%x+") do R.insert(list, R.tonumber(x, 16)) end
		decomp[R.tonumber(k, 16)] = list
	end
	for k, v in string.gmatch(U.ccc, "(%x+):(%x+)") do
		ccc[R.tonumber(k, 16)] = R.tonumber(v, 16)
	end
	for a, b, c in string.gmatch(U.comp, "(%x+),(%x+):(%x+)") do
		comp[R.tonumber(a, 16) * 0x110000 + R.tonumber(b, 16)] = R.tonumber(c, 16)
	end
	local SBase, LBase, VBase, TBase = 0xAC00, 0x1100, 0x1161, 0x11A7
	local LCount, VCount, TCount = 19, 21, 28
	local NCount = VCount * TCount
	local SCount = LCount * NCount

	local function decompose(s)
		local out = {}
		for _, cp in utf8.codes(s) do
			local si = cp - SBase
			if si >= 0 and si < SCount then
				R.insert(out, LBase + si // NCount)
				R.insert(out, VBase + (si % NCount) // TCount)
				local t = si % TCount
				if t ~= 0 then R.insert(out, TBase + t) end
			elseif decomp[cp] then
				for _, x in decomp[cp] do R.insert(out, x) end
			else
				R.insert(out, cp)
			end
		end
		-- canonical ordering: stable sort of each run of combining marks
		local i = 1
		while i <= #out do
			if (ccc[out[i]] or 0) > 0 then
				local j = i
				while j + 1 <= #out and (ccc[out[j + 1]] or 0) > 0 do j += 1 end
				for a = i + 1, j do
					local x = out[a]
					local cx = ccc[x]
					local b = a - 1
					while b >= i and ccc[out[b]] > cx do
						out[b + 1] = out[b]
						b -= 1
					end
					out[b + 1] = x
				end
				i = j + 1
			else
				i += 1
			end
		end
		return out
	end

	local function compose(cps)
		local out = {}
		local starter = nil -- index into out
		local lastClass = -1
		for _, cp in cps do
			local c = ccc[cp] or 0
			local done = false
			if starter then
				local s = out[starter]
				-- Hangul L+V and LV+T
				local li, vi = s - LBase, cp - VBase
				if li >= 0 and li < LCount and vi >= 0 and vi < VCount and starter == #out then
					out[starter] = SBase + (li * VCount + vi) * TCount
					done = true
				else
					local si, ti = s - SBase, cp - TBase
					if si >= 0 and si < SCount and si % TCount == 0 and ti > 0 and ti < TCount and starter == #out then
						out[starter] = s + ti
						done = true
					end
				end
				if not done and (lastClass < c or (lastClass == 0 and starter == #out)) then
					local p = comp[s * 0x110000 + cp]
					if p and (starter == #out or lastClass < c) then
						out[starter] = p
						done = true
					end
				end
			end
			if not done then
				R.insert(out, cp)
				if c == 0 then
					starter = #out
					lastClass = 0
				else
					lastClass = c
				end
			end
		end
		return out
	end

	local function pack(cps)
		local parts = {}
		for i, cp in cps do parts[i] = utf8.char(cp) end
		return R.concat(parts)
	end
	return {
		nfd = function(s) return pack(decompose(s)) end,
		nfc = function(s) return pack(compose(decompose(s))) end,
	}
end)()

-- Roblox's utf8 library has three functions the standalone runtime lacks;
-- Luraph fingerprints the key set of this table
E.utf8 = (function()
	local t
	if CFG.lib_rebuild then
		t = {}
		for k, v in R.pairs(utf8) do t[k] = v end
	else
		t = table.clone(utf8)
	end
	local extra = {}
	extra.graphemes = function(s, i, j)
		local list = {}
		for p, c in utf8.codes(s) do R.insert(list, { p, p + #utf8.char(c) - 1 }) end
		local n = 0
		return function()
			n += 1
			local g = list[n]
			if g then return g[1], g[2] end
		end
	end
	extra.nfcnormalize = function(s) return UNorm.nfc(s) end
	extra.nfdnormalize = function(s) return UNorm.nfd(s) end
	-- --cfg utf8_extra_order=a,b,c (research): the order Roblox adds its
	-- three utf8 functions decides the table's pairs() order
	for nm in string.gmatch(CFG.utf8_extra_order or "graphemes,nfcnormalize,nfdnormalize", "[^,]+") do
		t[nm] = extra[nm]
	end
	return t
end)()
E.vector = vector
E.os = { clock = os.clock, time = os.time, date = os.date, difftime = os.difftime }
-- --cfg clock_scale=0.01: the script sees time pass slower (timing anti-debug checks:
-- this VM runs instrumented, far slower than a Roblox client)
if CFG.wait_clock and not CFG.clock_scale then
	-- Round 39: waits move the script's clock (see doWait)
	local function wclock() return os.clock() + (CHAIN.vclock or 0) end
	E.os.clock = wclock
	CHAIN.H.__sclock = wclock
	CHAIN.sclock = wclock
end
if CFG.clock_scale then
	local scale, t0 = R.tonumber(CFG.clock_scale), os.clock()
	local base = R.tonumber(CFG.clock_base) or 0
	local function sclock() return base + t0 + (os.clock() - t0) * scale end
	E.os.clock = sclock
	CHAIN.H.__sclock = sclock
	CHAIN.sclock = sclock
end
E.debug = debug
E.buffer = (function()
	local b = {}
	-- exactly Roblox's buffer library (a newer local Luau has extra functions,
	-- and Luraph fingerprints library contents)
	local ROBLOX_BUFFER = {}
	for n in string.gmatch("copy,create,fill,fromstring,len,readbits,readf32,readf64,readi16,readi32,readi8,"
		.. "readstring,readu16,readu32,readu8,tostring,writebits,writef32,writef64,writei16,writei32,writei8,"
		.. "writestring,writeu16,writeu32,writeu8", "[^,]+") do ROBLOX_BUFFER[n] = true end
	for k, f in R.pairs(buffer) do
		if ROBLOX_BUFFER[k] then b[k] = f end
	end
	-- Opt-in diagnostic for VM failures caused by an invalid allocation size.
	-- This wrapper can affect function-identity probes, so leave it disabled by default.
	if CFG.buffer_diag or CFG.lenient_create then
		local create = b.create
		local createCalls = 0
		b.create = function(size)
			createCalls += 1
			local sizeType = R.type(size)
			local invalid = sizeType ~= "number" or size ~= size or size == R.huge or size == -R.huge
				or size < 0 or size % 1 ~= 0 or size > 2147483647
			if CFG.buffer_diag then rememberCreateDiagnostic("buffer.create", size, createCalls) end
			if CFG.lenient_create and invalid then
				rememberCreateDiagnostic("buffer.create", size, createCalls, true)
				return create(0)
			end
			return create(size)
		end
	end
	-- Explicit, bounded capture for investigations that need the bytes passed
	-- to buffer.fromstring and the Lua stack that produced them. This changes
	-- function identity and stack observations, so it is disabled by default.
	local fromStringLog, fromStringCalls, fromStringBytes, fromStringOmitted = {}, 0, 0, 0
	local fromStringLimits
	local fromStringState = { log = fromStringLog, calls = 0, bytes = 0, omitted = 0 }
	CFG._buffer_fromstring_state = fromStringState
	if CFG.buffer_fromstring_trace then
		local function limit(value, fallback, ceiling)
			if R.type(value) ~= "number" then value = fallback end
			return R.max(1, math.min(ceiling, math.floor(value)))
		end
		fromStringLimits = {
			calls = limit(CFG.buffer_fromstring_max_calls, 128, 512),
			value_bytes = limit(CFG.buffer_fromstring_value_bytes, 524288, 2097152),
			total_bytes = limit(CFG.buffer_fromstring_total_bytes, 1048576, 8388608),
		}
		fromStringState.limits = fromStringLimits
		local original = b.fromstring
		b.fromstring = function(value)
			fromStringCalls += 1
			fromStringState.calls = fromStringCalls
			if #fromStringLog < fromStringLimits.calls then
				local valueType = R.type(value)
				local captured, truncated, inputBytes = "", false, 0
				if valueType == "string" then
					inputBytes = #value
					local count = math.min(#value, fromStringLimits.value_bytes,
						math.max(0, fromStringLimits.total_bytes - fromStringBytes))
					captured = R.sub(value, 1, count)
					fromStringBytes += #captured
					fromStringState.bytes = fromStringBytes
					truncated = #captured < #value
				end
				local stack = ""
				local ok, result = R.pcall(debug.traceback, nil, 2)
				if ok then stack = R.tostring(result) end
				local item = { call = fromStringCalls, kind = valueType,
					bytes = captured, input_bytes = inputBytes, stack = stack, truncated = truncated }
				R.insert(fromStringLog, item)
				-- Pipe-backed Luau stdout is block-buffered. Emit a bounded live
				-- record plus the existing heartbeat pad so a timeout still leaves
				-- evidence in the host process's partial stdout buffer.
				R.print("\0FROMSTRING-LIVE " .. R.tostring(item.call) .. "\t" .. item.kind .. "\t" ..
					(item.truncated and "1" or "0") .. "\t" .. R.tostring(item.input_bytes) .. "\t" ..
					R.hex(item.bytes) .. "\t" .. R.hex(item.stack))
				R.print("\0HB")
				R.print(R.rep(" ", 16384))
			else
				fromStringOmitted += 1
				fromStringState.omitted = fromStringOmitted
			end
			return original(value)
		end
	end
	-- Luraph's tamper response scribbles single bytes (value & 255) over its
	-- bytecode buffer at random offsets and then spins forever. The legitimate
	-- decoder writes full 32-bit words sequentially, so small scattered writes
	-- are logged together with the bytes they overwrite. Once the pattern is
	-- certain, every logged write is undone and the thread running the routine
	-- is killed, leaving the bytecode intact for the rest of the script.
	-- Luraph 15.1 scribbles 16-bit words instead (writei16/writeu16 of
	-- large values, truncated by the engine) at offsets that step by a small
	-- random amount modulo the buffer size: tracked the same way, without the
	-- value test (only the count of scattered writes in a row).
	local SCRIBBLE = {
		{ names = { "writei32", "writeu32" }, width = 4, small = true },
		{ names = { "writei16", "writeu16" }, width = 2, small = false },
	}
	for _, kind in SCRIBBLE do
		local lastOff = -1
		local undo = {}
		local width, small = kind.width, kind.small
		local read = width == 4 and buffer.readu32 or buffer.readu16
		local write = width == 4 and buffer.writeu32 or buffer.writeu16
		for _, nm in kind.names do
			local orig = buffer[nm]
			b[nm] = function(...)
				local buf, off, v = ...
				if R.select("#", ...) < 3 or R.type(buf) ~= "buffer" or R.type(off) ~= "number" then
					-- argument errors exactly as the real function words them, at the caller
					local ok, m = R.pcall(orig, ...)
					if not ok then
						local rest, h = CHAIN.cstrip(R.tostring(m))
						R.error(rest, h and 2 or 0)
					end
					return m
				end
				local cand = (not small or (R.type(v) == "number" and v >= 0 and v < 256))
					and R.type(off) == "number" and off ~= lastOff + width
					and R.type(buf) == "buffer" and buffer.len(buf) > 4096
				if tamperCount > 0 and cand then
					-- the routine survived our error (caught by the script): keep it harmless
					R.error(TAMPER, 0)
				end
				if cand and off >= 0 and off + width <= buffer.len(buf) then
					R.insert(undo, { buf, off, read(buf, off) })
					if #undo >= (CFG.tamper_limit or 64) then
						for i = #undo, 1, -1 do
							local u = undo[i]
							write(u[1], u[2], u[3])
						end
						table.clear(undo)
						tamperCount += 1
						if not TRIGGER then noteTrigger() end
						if (CFG.oplog or CFG.inline_probe) and CHAIN.H.__OPDUMP then CHAIN.H.__OPDUMP() end
						R.error(TAMPER, 0)
					end
				elseif #undo > 0 and off == lastOff + width then
					table.clear(undo)
				end
				lastOff = R.type(off) == "number" and off or -1
				return orig(buf, off, v)
			end
		end
	end
	if not CFG.dump_strings then return b end
	b.readstring = function(buf, off, len)
		local s = buffer.readstring(buf, off, len)
		R.insert(collected, s)
		return s
	end
	b.tostring = function(buf)
		local s = buffer.tostring(buf)
		R.insert(collected, s)
		return s
	end
	return b
end)()

for _, k in { "assert", "error", "next", "rawget", "rawset", "rawequal", "rawlen", "select", "setmetatable",
	"getmetatable", "unpack", "newproxy", "gcinfo", "_VERSION" } do
	E[k] = REAL_G[k]
end
if CFG.gc_log then
	E.gcinfo = function(...) local v = gcinfo(...) R.print("\0GCINFO", v) return v end
end

-- Wrappers forward `...` untouched: Luraph calls them with missing or bad
-- arguments and compares the resulting errors with the real functions'.
E.type = function(...)
	local v = ...
	if isP(v) then
		local t = INFO[v].tname
		if t == "string" or t == "number" or t == "table" or t == "boolean" then return t end
		return "userdata"
	end
	return R.type(...)
end
E.typeof = function(...)
	local v = ...
	if CFG.ptrace then R.print("[typeof]", isP(v) and (INFO[v].name or INFO[v].hint) or R.typeof(v)) end
	if isP(v) then
		local t = INFO[v].tname
		if t == "table" then return "table" end
		return t or "Instance"
	end
	if RANDOM_STATE and RANDOM_STATE[v] then return "Random" end
	local t = R.typeof(...)
	if t == "vector" then return "Vector3" end -- Vector3 is the native vector type
	return t
end
if CHAIN.pertv then
	do
		local typeof0 = E.typeof
		E.typeof = function(...) return CHAIN.pertv("typeof", "", typeof0(...)) end
	end
end
E.tostring = function(...)
	local v = ...
	if CFG.ptrace then R.print("[tostring]", isP(v) and (INFO[v].name or INFO[v].hint) or R.typeof(v), R.type(v) == "function" and (R.tostring(CNAME[v] or FNAME[v]) .. " " .. R.tostring(v) .. " " .. R.tostring(R.dinfo(v, "s"))) or "") end
	if isP(v) then
		local info = INFO[v]
		if info.tname == "EnumItem" then return "Enum." .. info.enumName .. "." .. info.props.Name end
		if info.tname == "Enum" then return info.enumName end
		if info.tname == "Enums" then return "Enums" end
		if REALV[v] ~= nil then return R.tostring(REALV[v]) end
		-- tostring(instance) is its Name
		if R.type(info.props.Name) == "string" and (info.className or opaqueType(v) == "Instance") then return info.props.Name end
		return exprP("tostring(" .. tok(v) .. ")", "string")
	end
	if CFG.addr64 then
		-- Round 31 (research): Roblox prints scrambled 64-bit addresses
		-- ("function: 0x524727be053939c3"), stand-alone Luau real ones with
		-- leading zeros; a stable per-object scramble of the real address
		local s = R.tostring(...)
		local pre, hex = R.match(s, "^(%a+: 0x)(%x+)$")
		if pre then
			local cache = CHAIN.addr64 or R.setmetatable({}, { __mode = "k" })
			CHAIN.addr64 = cache
			local o = cache[v]
			if not o then
				local h1, h2 = 0x9e3779b1, 0x85ebca77
				for i = 1, #hex do
					local b = R.byte(hex, i)
					h1 = bit32.bxor(h1 * 31 + b, h2) % 4294967296
					h2 = (bit32.lrotate(h2, 5) + h1 * 7 + b) % 4294967296
				end
				o = pre .. R.fmt("%08x%08x", bit32.bor(h1, 0x10000000), h2)
				cache[v] = o
			end
			return o
		end
		return s
	end
	return R.tostring(...)
end
if CFG.native_tostring then
	-- Round 31 (research): the script gets the engine's own C tostring (Luraph
	-- 15.1 builds check tostring is pristine: hooking it in a real executor
	-- trips the same anti-tamper response); stand-in objects answer through
	-- their __tostring with the model's text (an unknown string becomes its hint)
	local model = E.tostring
	PMT.__tostring = function(p)
		local r = model(p)
		if R.type(r) ~= "string" then r = "<" .. (INFO[p].hint or "proxy") .. ">" end
		return r
	end
	E.tostring = R.tostring
end
E.tonumber = function(...)
	local v = ...
	if isP(v) then return exprP("tonumber(" .. tok(v) .. ")", "number") end
	return R.tonumber(...)
end
-- next() called directly on a stand-in object: it behaves as an empty table
E.next = function(...)
	local t = ...
	if isP(t) then
		if R.select("#", ...) < 1 then R.error("missing argument #1 to 'next' (table expected)", 0) end
		return nil
	end
	return R.next(...)
end
E.pairs = function(...)
	local t = ...
	if isP(t) then return iterProxy(t, "pairs"), t, nil end
	local f, s0, c0 = R.pairs(...)
	if f == R.next then f = E.next end
	return f, s0, c0
end
E.ipairs = function(...)
	local t = ...
	if isP(t) then return iterProxy(t, "ipairs"), t, 0 end
	return R.ipairs(...)
end
-- The real pcall/xpcall: Luraph looks at the call stack from inside a
-- protected call (debug.info(3, "f") must be the xpcall it holds), so these
-- cannot be wrapped. Our stop signals may therefore be swallowed by a script
-- pcall; they are re-raised on the next opportunity instead (see STICKY).
E.pcall = R.pcall
E.ypcall = R.pcall -- Roblox's deprecated alias (same function)
E.xpcall = R.xpcall
if CFG.depth_log_pcall then
	-- (research, --cfg depth_log_pcall=true) count pcall/xpcall/coroutine nesting too; the wrappers add
	-- frames, so the measured maxima are indicative, not exact
	E.pcall = function(...) return CHAIN.depthCall("pcall", R.pcall, ...) end
	E.ypcall = E.pcall
	E.xpcall = function(...) return CHAIN.depthCall("xpcall", R.xpcall, ...) end
	local co = table.clone(coroutine)
	co.resume = function(...) return CHAIN.depthCall("coroutine.resume", coroutine.resume, ...) end
	co.wrap = function(fn) local w = coroutine.wrap(fn) return function(...) return CHAIN.depthCall("coroutine.wrap", w, ...) end end
	E.coroutine = co
end
if CFG.pcall_log then
	-- research (--cfg pcall_log=true): print the message of every failed
	-- pcall/xpcall the script makes. The wrappers add a stack frame, which
	-- Luraph's depth probes notice, so this changes the run: research only.
	E.pcall = function(...)
		local r = table.pack(R.pcall(...))
		if not r[1] then R.print("\0PCALLERR	" .. R.tostring(r[2])) end
		return R.unpack(r, 1, r.n)
	end
	E.ypcall = E.pcall
	E.xpcall = function(f, h, ...)
		local r = table.pack(R.xpcall(f, h, ...))
		if not r[1] then R.print("\0XPCALLERR	" .. R.tostring(r[2])) end
		return R.unpack(r, 1, r.n)
	end
end
-- the real getfenv: the script runs in a thread whose globals are ENV (see the
-- runner below), so getfenv(0)/getfenv() already return ENV. A Lua wrapper here
-- would add a stack frame on every VM call, which Luraph notices through the
-- position in its stack-overflow probe's error message.
E.getfenv = R.getfenv
E.setfenv = function(...)
	local x, env = ...
	if R.select("#", ...) < 2 or R.type(env) ~= "table" or (R.type(x) ~= "number" and R.type(x) ~= "function") then
		-- argument errors exactly as the real function reports them
		local ok, m = R.pcall(R.setfenv, ...)
		if not ok then R.error(R.tostring(m), 2) end
		return m
	end
	if R.type(x) == "number" then
		return R.setfenv(x == 0 and 0 or x + 1, env)
	end
	-- a C function's environment cannot be changed; Luraph tests exactly this
	if CFUNCS[x] or isP(x) or (R.type(x) == "function" and debug.info(x, "s") == HARNESS_SRC0) then
		R.error("'setfenv' cannot change environment of given object", 2)
	end
	return R.setfenv(x, env)
end
E.print = function(...)
	emit({ text = "print(" .. fmtArgs(...) .. ")" })
end
E.warn = function(...)
	emit({ text = "warn(" .. fmtArgs(...) .. ")" })
end
-- Layered scripts loadstring further VM chunks. Big ones are reported to the
-- driver, which instruments them like the main script and passes the result
-- back in __CHUNKS for the next run (keyed by length and a cheap hash).
local NEWCHUNKS = {}
local function srcKey(src)
	local h = 0
	for i = 1, #src, 4096 do
		local bytes = { R.byte(src, i, math.min(i + 4095, #src)) }
		for _, b in bytes do h = (h * 31 + b) % 2147483648 end
	end
	return #src .. "_" .. h
end
E.loadstring = function(src, chunkname)
	if isP(src) then
		return exprP("loadstring(" .. tok(src) .. ")", "function")
	end
	local patched = nil
	if R.type(src) == "string" and #src >= 4096 then
		local key = srcKey(src)
		patched = __CHUNKS and __CHUNKS[key]
		if not patched and not NEWCHUNKS[key] then
			-- Round 61: hex now, while memory is there (a chunk that then allocates
			-- without end left no room for it at the end of the run: maru.txt)
			NEWCHUNKS[key] = R.hex(src)
			R.insert(NEWCHUNKS, key)
		end
		-- spin watchdog (see CHAIN.H.__SPIN): a chunk the driver never saw (the run
		-- that would report it hung) gets its dispatch heads patched here
		if CFG.spin and not (patched and R.find(patched, "__SPIN.n", 1, true)) then
			local nsp
			patched, nsp = R.gsub(patched or src, "while true do [%w_, ]-=[%a_][%w_]*%[[%a_][%w_]*%];",
				"%0__SPIN.n=__SPIN.n+1;if __SPIN.n>=__SPIN.step then __SPIN.f()end;")
			-- the script's own loops that Luraph compiled to plain state
			-- machines (`while true do if R<=3 then ...`): same counter, so a
			-- pure-code spin there ends the run too (v15.0 loaders)
			local nsm
			patched, nsm = R.gsub(patched, "while true do if ",
				"while true do __SPIN.n=__SPIN.n+1;if __SPIN.n>=__SPIN.step then __SPIN.f()end;if ")
			nsp += nsm
			-- (and `while flag do if x<=16 then ...`)
			patched, nsm = R.gsub(patched, "(while [%a_][%w_]* do )if ",
				"%1__SPIN.n=__SPIN.n+1;if __SPIN.n>=__SPIN.step then __SPIN.f()end;if ")
			nsp += nsm
			-- stall retry (harness.py): `repeat` loops too (Luraph 14.9's inner
			-- VM chunk spins in a repeat-until state machine)
			if CFG.spin_repeat then
				patched, nsm = R.gsub(patched, "repeat ", "repeat __SPIN.n=__SPIN.n+1;if __SPIN.n>=__SPIN.step then __SPIN.f()end;")
				nsp += nsm
			end
			if CFG.spin_for then
				patched, nsm = R.gsub(patched, "(for [%a_][%w_]*[=,][^;]- do )",
					"%1__SPIN.n=__SPIN.n+1;if __SPIN.n>=__SPIN.step then __SPIN.f()end;")
				nsp += nsm
			end
			if CFG.spin_dbg then
				R.print("\0SPINSRC " .. R.hex(src) .. "\n" .. R.rep(" ", 4096))
				R.print("\0SPINDBG", nsp, #src)
				for m in string.gmatch(src, "while true do.-;") do R.print("\0SPINHEAD", string.sub(m, 1, 80)) end
			end
		end
	end
	if CFG.end_diag then R.print("\0LOADSTRING name=" .. R.tostring(chunkname) .. " type=" .. R.type(chunkname) .. " len=" .. R.tostring(R.type(src) == "string" and #src) .. "\n" .. R.rep(" ", 4096)) end
	local code = patched or src
	local hn =(not CFG.global_hooks) and patched and CHAIN.hookNames(code) or {}
	local f, err
	if #hn > 0 then
		-- the chunk's hooks as locals (Round 26; same wrapper as the dumper's)
		local vals, n = {}, #hn
		for i, nm in R.ipairs(hn) do vals[i] = R.rawget(CHAIN.H, nm) end
		local f0, err0 = R.loadstring("local " .. R.concat(hn, ",") .. "=...;return function(...) " .. code .. "\nend", chunkname)
		if not f0 then return nil, err0 end
		R.setfenv(f0, ENV)
		f = f0(R.unpack(vals, 1, n))
	else
		f, err = R.loadstring(code, chunkname)
		if not f then return nil, err end
	end
	if CHAIN.execGenv then
		-- Round 33 (exec_env): a chunk's own empty table straight over the executor globals
		R.setfenv(f, R.setmetatable({}, { __index = CHAIN.execGenv }))
	elseif CFG.ls_freshenv then
		-- Round 32 (executor): the chunk's own empty globals table, reads fall through
		R.setfenv(f, R.setmetatable({}, { __index = ENV }))
	else
		R.setfenv(f, ENV)
	end
	comment("loadstring() of " .. #src .. " bytes: " .. quote(R.sub(src, 1, 200)))
	return f
end
E.require = function(m)
	return callP("require(" .. fmt(m) .. ")", "module")
end

-- task scheduling: run everything immediately, recording the body
local function spawnLike(label, fn, ...)
	if R.type(fn) == "function" then
		local args = table.pack(...)
		lastThread = nil
		local okc, tokf = R.pcall(captureFunction, fn, nil, args)
		if not okc then
			-- the budget ran out inside the new thread: keep what it recorded
			local fid = FUNCS[fn]
			if fid then
				local p = newP({ kind = "call", tname = "thread", hint = "thread" })
				local st = { call = label .. "(" .. fid .. ")", res = p }
				INFO[p].stmt = st
				R.insert(curBlock().lines, st)
			end
			R.error(tokf, 0)
		end
		local th = lastThread
		local p = callP(label .. "(" .. tokf .. (args.n > 0 and (", " .. fmtArgs(...)) or "") .. ")", "thread", "thread")
		if th then
			THREADP[th] = p
			return th
		end
		return p
	end
	return callP(label .. "(" .. fmtArgs(fn, ...) .. ")", "thread", "thread")
end
local doWait
do
local WAITSEQ = 0 -- keeps yielded waits in order
-- wait() / task.wait() that is itself the body of a coroutine
-- (`coroutine.resume(coroutine.create(wait))`, Luraph 15.1 then expects
-- coroutine.status == "suspended"): no script frame on this thread's stack
local function waitIsBody()
	local co = coroutine.running()
	if co == CHAIN.mainThread or not coroutine.isyieldable() then return false end
	for lvl = 1, 64 do
		local src = R.dinfo(lvl, "s")
		if src == nil then return true end
		if src ~= HARNESS_SRC0 and src ~= "[C]" then return false end
	end
	return false
end
function doWait(label, t, one)
	emit({ text = label .. "(" .. (t ~= nil and fmt(t) or "") .. ")" })
	onWait()
	local dt = (R.type(t) == "number" and t) or 0.03
	if CFG.wait_clock then CHAIN.vclock = (CHAIN.vclock or 0) + R.max(dt, 0.03) end
	if waitIsBody() then
		-- the engine suspends the thread and resumes it later with the elapsed time
		R.insert(DEFERRED, { rec = { params = {}, block = { lines = {}, waits = {} } }, thread = coroutine.running(),
			args = { dt, R.clock() }, n = one and 1 or 2, due = 1 + dt })
		return coroutine.yield()
	end
	-- --cfg wait_yields (Luraph 15.1): a wait in a spawned thread yields like
	-- in Roblox (the spawner goes on first); the thread continues later, in the
	-- same recorded function body (15.1 starts its integrity thread with
	-- task.spawn(function() task.wait(0) ... end) and needs the main code to
	-- run before the rest of it)
	if CFG.wait_yields and captureDepth > 0 and coroutine.running() ~= CHAIN.mainThread
		and coroutine.isyieldable() then
		local root
		for i = #STACK, 1, -1 do
			if STACK[i].isRoot then root = STACK[i]; break end
		end
		if root then
			WAITSEQ += 1
			R.insert(DEFERRED, { rec = { params = {}, block = root }, thread = coroutine.running(),
				args = { dt, R.clock() }, n = one and 1 or 2, due = 0.25 + dt + WAITSEQ * 1e-6, waited = true })
			return coroutine.yield()
		end
	end
	-- the main thread yields here in Roblox: threads that are due run first
	if CFG.wait_runs_deferred and captureDepth == 0 then CHAIN.runDeferredDue(1 + dt + 0.5) end
	if one then return dt end
	return dt, R.clock()
end
end
-- Errors are raised exactly like luaL_typeerror in a C function would
-- (no position prefix); Luraph calls these with bad arguments on purpose.
local function typeName(n, ...)
	if R.select("#", ...) < n then return "no value" end
	return R.typeof((R.select(n, ...)))
end
local function argError(n, fname, expected, ...)
	R.error(R.fmt("invalid argument #%d to '%s' (%s expected, got %s)", n, fname, expected, typeName(n, ...)), 0)
end
local function checkRoutine(n, fname, ...)
	local v = R.select(n, ...)
	local t = R.type(v)
	if R.select("#", ...) < n or (t ~= "function" and t ~= "thread") then
		R.error(R.fmt("invalid argument #%d to '%s' (function or thread expected)", n, fname), 0)
	end
	return v
end
local function checkNumber(n, fname, ...)
	local v = R.select(n, ...)
	if R.select("#", ...) >= n and v ~= nil and R.type(v) ~= "number" then
		if R.tonumber(v) then return R.tonumber(v) end
		argError(n, fname, "number", ...)
	end
	return v
end

local function scheduleLater(label, delayArg, due, fn, ...)
	if R.type(fn) == "thread" then
		-- resuming an existing thread later: record it and resume it at the end
		local th = fn
		local args = table.pack(...)
		R.insert(DEFERRED, { rec = { params = {}, block = { lines = {}, waits = {} } }, thread = th,
			args = args, n = args.n, due = due })
		emit({ text = label .. "(" .. (delayArg and (fmt(delayArg) .. ", ") or "") .. fmt(th) .. ")" })
		return th
	end
	local args = table.pack(...)
	lastThread = nil
	local tokf = captureFunction(fn, nil, args, due)
	local th = lastThread
	local p = callP(label .. "(" .. (delayArg ~= nil and (fmt(delayArg) .. ", ") or "") .. tokf
		.. (args.n > 0 and (", " .. fmtArgs(...)) or "") .. ")", "thread", "thread")
	if th then THREADP[th] = p; return th end
	return p
end

E.task = {
	spawn = function(...)
		local fn = checkRoutine(1, "spawn", ...)
		if R.type(fn) == "thread" then
			emit({ text = "task.spawn(" .. fmt(fn) .. ")" })
			coroutine.resume(fn, R.select(2, ...))
			return fn
		end
		return spawnLike("task.spawn", ...)
	end,
	defer = function(...)
		checkRoutine(1, "defer", ...)
		return scheduleLater("task.defer", nil, 0.5, ...)
	end,
	delay = function(...)
		local t = checkNumber(1, "delay", ...)
		checkRoutine(2, "delay", ...)
		return scheduleLater("task.delay", t or 0, 1 + (t or 0), R.select(2, ...))
	end,
	wait = function(...)
		local t = checkNumber(1, "wait", ...)
		return doWait("task.wait", t, true)
	end,
	cancel = function(...)
		local th = R.select(1, ...)
		if R.select("#", ...) < 1 then R.error("missing argument #1 to 'cancel' (thread expected)", 0) end
		if R.type(th) ~= "thread" then
			argError(1, "cancel", "thread", ...)
		end
		emit({ text = "task.cancel(" .. fmt(th) .. ")" })
		if coroutine.status(th) == "suspended" then coroutine.close(th) end
	end,
	synchronize = function() end,
	desynchronize = function() end,
}
E.wait = function(t) return doWait("wait", t) end
E.spawn = function(fn) return spawnLike("spawn", fn) end
E.delay = function(t, fn)
	return E.task.delay(t, fn)
end
do
	-- Round 31c: tick() is local time since the epoch (os.time() is UTC)
	local t0, c0 = os.time(), os.clock()
	local utc = os.date("!*t", t0)
	utc.isdst = false
	local tz = t0 - os.time(utc)
	E.tick = function() return t0 + tz + ((CHAIN.H.__sclock or os.clock)() - c0) end
end
E.time = function() return (CHAIN.H.__sclock or os.clock)() end
E.elapsedTime = E.time
E.getgenv = function() return GENV end
-- getrenv(): Roblox's own globals (libraries, game, datatypes), no executor
-- functions; one table, built on first use (Script42 reads getrenv().math.random)
do
	local renv
	E.getrenv = function()
		if renv then return renv end
		renv = {}
		for n in string.gmatch("assert,error,getmetatable,setmetatable,ipairs,pairs,next,pcall,xpcall,print,"
			.. "select,tonumber,tostring,type,typeof,unpack,rawequal,rawget,rawset,rawlen,gcinfo,newproxy,"
			.. "collectgarbage,getfenv,setfenv,require,_G,_VERSION,string,math,table,os,debug,bit32,coroutine,"
			.. "utf8,buffer,vector,game,Game,workspace,Workspace,script,plugin,shared,settings,UserSettings,"
			.. "tick,time,wait,delay,spawn,elapsedTime,ElapsedTime,warn,task,Enum,Instance,stats,Stats,version,"
			.. "Random,Vector3", "[^,]+") do
			renv[n] = R.rawget(E, n)
		end
		for n in DATATYPES do renv[n] = R.rawget(E, n) end
		return renv
	end
end
E._G = genvTable("_G")
E.shared = genvTable("shared")
E.game = globalP("game")
INFO[E.game].className = "DataModel"
E.Game = E.game
E.workspace = globalP("workspace")
INFO[E.workspace].className = "Workspace"
E.Workspace = E.workspace
-- identity properties Luraph checks (game.Parent == nil, type(game.Name), ...)
INFO[E.game].nilParent = true
INFO[E.game].props.Name = CFG.place_name or "Game"
INFO[E.game].props.ClassName = "DataModel"
INFO[E.workspace].props.Name = "Workspace"
INFO[E.workspace].props.ClassName = "Workspace"
INFO[E.workspace].props.Parent = E.game
serviceCache.Workspace = E.workspace
GAMEP = E.game
WORKSPACEP = E.workspace
E.script = globalP("script")
INFO[E.script].className = "LocalScript"
E.plugin = nil

-- Roblox library globals are frozen tables of C functions, not userdata
local NS_CONSTANTS = { zero = 1, one = 1, xAxis = 1, yAxis = 1, zAxis = 1, identity = 1 }
local NS_MEMBERS = {
	Vector3 = { "new", "zero", "one", "xAxis", "yAxis", "zAxis", "FromNormalId", "FromAxis", "fromNormalId", "fromAxis" },
	Vector2 = { "new", "zero", "one", "xAxis", "yAxis" },
	CFrame = { "new", "fromEulerAnglesXYZ", "fromEulerAnglesYXZ", "Angles", "fromOrientation", "fromAxisAngle",
		"fromMatrix", "lookAt", "lookAlong", "identity", "fromEulerAngles", "fromRotationBetweenVectors" },
	Color3 = { "new", "fromRGB", "fromHSV", "fromHex", "toHSV" },
	UDim2 = { "new", "fromScale", "fromOffset" },
	Font = { "new", "fromEnum", "fromName", "fromId" },
	DateTime = { "now", "fromUnixTimestamp", "fromUnixTimestampMillis", "fromUniversalTime", "fromLocalTime", "fromIsoDate" },
	BrickColor = { "new", "random", "palette", "White", "Gray", "DarkGray", "Black", "Red", "Yellow", "Green", "Blue" },
	SharedTable = { "new", "clone", "cloneAndFreeze", "increment", "isFrozen", "size", "update" },
}
local function nativeFn(label, f)
	f = tramp(f)
	CFUNCS[f] = true
	CNAME[f] = R.match(label, "([%w_]+)$")
	FNAME[f] = label
	return f
end
local function namespace(name, fields)
	local t = fields or {}
	for k, v in R.pairs(t) do
		if R.type(v) == "function" then nativeFn(name .. "." .. k, v) end
	end
	local function member(k)
		if NS_CONSTANTS[k] or R.match(k, "^%u") and name == "BrickColor" and k ~= "new" then
			local p = exprP(name .. "." .. k .. (NS_CONSTANTS[k] and "" or "()"), name)
			attachReal(p, name, k, not NS_CONSTANTS[k])
			return p
		end
		return nativeFn(name .. "." .. k, function(...)
			if name == "CFrame" and k == "new" then
				-- Round 31c (executor): CFrame.new(nil) / (1) / (1, 2) / ("a") raise
				-- "invalid argument #n to 'new' (Vector3 expected, got T)"; 4 arguments
				-- "Invalid number of arguments: 4"
				local n = R.select("#", ...)
				if n == 1 or n == 2 then
					for i = 1, n do
						local v = R.select(i, ...)
						local tn = E.typeof(v)
						if tn ~= "Vector3" then
							R.error(R.fmt("invalid argument #%d to 'new' (Vector3 expected, got %s)", i, tn), 0)
						end
					end
				elseif n ~= 0 and n ~= 3 and n ~= 7 and n ~= 12 then
					R.error("Invalid number of arguments: " .. n, 0)
				end
			end
			if name == "CFrame" and k == "fromEulerAngles" and R.select("#", ...) >= 4 then
				-- Round 30 (Studio 0.746): the order must be a RotationOrder EnumItem; a
				-- number/string/boolean (the 15.1 shell passes 28) raises this error
				local o = R.select(4, ...)
				if o ~= nil then
					if not (isP(o) and INFO[o].tname == "EnumItem") then
						R.error("Invalid value for enum 'RotationOrder'", 0)
					end
					local et = INFO[o].props and INFO[o].props.EnumType
					local en = et ~= nil and isP(et) and INFO[et].name or nil
					if R.type(en) == "string" and en ~= "RotationOrder" then
						R.error("Invalid type '" .. en .. "' for enum 'RotationOrder'", 0)
					end
				end
			end
			local p = exprP(name .. "." .. k .. "(" .. fmtArgs(...) .. ")", name)
			if CFG.ptrace then R.print("[ctor]", INFO[p].text) end
			INFO[p].ctor = { ns = name, fn = k, args = table.pack(...) }
			local o4 = name == "CFrame" and k == "fromEulerAngles" and not NATIVE and R.select(4, ...)
			if o4 and isP(o4) and REALV[o4] == nil and INFO[o4].props then
				-- Round 30c: offline model takes the RotationOrder item by name
				local a1, a2, a3 = ...
				attachReal(p, name, k, true, a1, a2, a3, INFO[o4].props.Name)
			else
				attachReal(p, name, k, true, ...)
			end
			return p
		end)
	end
	for _, k in NS_MEMBERS[name] or { "new" } do
		if R.rawget(t, k) == nil then t[k] = member(k) end
	end
	return table.freeze(t)
end
-- constructors that reject a call without arguments in Roblox: {arg type}
local REQUIRED_ARG = {
	Path2DControlPoint = "UDim2", NumberSequenceKeypoint = "number", ColorSequenceKeypoint = "number",
	NumberSequence = "number", ColorSequence = "Color3", Ray = "Vector3", Region3 = "Vector3",
	PathWaypoint = "Vector3", Font = "string",
}
for name in DATATYPES do
	if name ~= "Vector3" then
		local fields = nil
		if REQUIRED_ARG[name] then
			local want = REQUIRED_ARG[name]
			fields = {
				new = function(...)
					if R.select("#", ...) < 1 or (...) == nil then
						R.error(R.fmt("invalid argument #1 to 'new' (%s expected, got %s)", want,
							R.select("#", ...) < 1 and "no value" or "nil"), 0)
					end
					local p = exprP(name .. ".new(" .. fmtArgs(...) .. ")", name)
					if CFG.ptrace then R.print("[ctor]", INFO[p].text) end
					INFO[p].ctor = { ns = name, fn = "new", args = table.pack(...) }
					attachReal(p, name, "new", true, ...)
					return p
				end,
			}
		end
		E[name] = namespace(name, fields)
	end
end
-- In Roblox, Vector3 *is* the native Luau vector type; Luraph checks this.
local function vec(x, y, z)
	return vector.create(R.tonumber(x) or 0, R.tonumber(y) or 0, R.tonumber(z) or 0)
end
local enumArgVec
do
local AXIS_VEC = { [0] = { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }
local NORMAL_VEC = { [0] = { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 }, { -1, 0, 0 }, { 0, -1, 0 }, { 0, 0, -1 } }
function enumArgVec(fname, ename, ...)
	local tbl = ename == "Axis" and AXIS_VEC or NORMAL_VEC
	local a = ...
	local val
	if isP(a) and INFO[a].tname == "EnumItem" and INFO[a].enumName == ename then
		val = INFO[a].props.Value
	elseif R.type(a) == "number" then
		val = a
	elseif R.type(a) == "string" and API.enums[ename] and API.enums[ename].byName[a] then
		val = API.enums[ename].byName[a].Value
	end
	local v = val and tbl[val]
	if not v then
		local got = R.select("#", ...) < 1 and "no value"
			or (isP(a) and (INFO[a].tname or "userdata")) or R.typeof(a)
		R.error(R.fmt("invalid argument #1 to '%s' (%s expected, got %s)", fname, ename, got), 0)
	end
	return v
end
end
E.Vector3 = namespace("Vector3", {
	new = function(x, y, z)
		if isP(x) or isP(y) or isP(z) then
			return exprP("Vector3.new(" .. fmtArgs(x, y, z) .. ")", "Vector3")
		end
		return vec(x, y, z)
	end,
	-- real vectors for Enum.Axis / Enum.NormalId (an item, its value or name);
	-- anything else errors like the engine does (Luraph calls them with nil)
	FromAxis = function(...)
		local v = enumArgVec("FromAxis", "Axis", ...)
		return vec(v[1], v[2], v[3])
	end,
	FromNormalId = function(...)
		local v = enumArgVec("FromNormalId", "NormalId", ...)
		return vec(v[1], v[2], v[3])
	end,
	zero = vector.zero or vec(0, 0, 0),
	one = vector.one or vec(1, 1, 1),
	xAxis = vec(1, 0, 0),
	yAxis = vec(0, 1, 0),
	zAxis = vec(0, 0, 1),
})
E.Instance = namespace("Instance", {
	new = function(...)
		local className, parent = ...
		if R.select("#", ...) < 1 then R.error("missing argument #1 to 'new' (string expected)", 0) end
		if R.type(className) == "number" then className = R.tostring(className) end
		if R.type(className) ~= "string" then
			R.error(R.fmt("invalid argument #1 to 'new' (string expected, got %s)", R.typeof(className)), 0)
		end
		if API and API.classes and next(API.classes) ~= nil and not API.classes[className] then
			R.error(R.fmt('Unable to create an Instance of type "%s"', className), 0)
		end
		local p
		if R.select("#", ...) >= 2 then
			p = callP("Instance.new(" .. fmtArgs(className, parent) .. ")", className)
		else
			p = callP("Instance.new(" .. fmt(className) .. ")", className)
		end
		local info = INFO[p]
		info.created = true
		info.className = className
		info.kids = {}
		info.props.Name = className
		info.props.ClassName = className
		if NATIVE then
			local ok, inst = R.pcall(REAL_G.Instance.new, className)
			if ok then
				if nativeClass(inst) then REALV[p] = inst else inst:Destroy() end
			end
		end
		if isP(parent) then setParent(p, parent) end
		return p
	end,
	fromExisting = function(obj)
		return callP("Instance.fromExisting(" .. fmt(obj) .. ")", "clone")
	end,
})

-- Random must actually work: the VM itself may draw numbers from it
RandomMT.__index = RandomMT
RandomMT.__metatable = "The metatable is locked"
RandomMT.__type = "Random"
do
-- Roblox's Random, bit-exact (verified against Studio): PCG32 XSH-RR with
-- stream increment 105, pcg32_srandom-style seeding. The 64-bit state is kept
-- as two 32-bit halves and multiplied in 16-bit limbs (exact in doubles).
local band, bor, bxor, lsh, rsh, rrot = bit32.band, bit32.bor, bit32.bxor, bit32.lshift, bit32.rshift, bit32.rrotate
local MUL = { 0x7F2D, 0x4C95, 0xF42D, 0x5851 } -- 6364136223846793005, low limb first
local function pcgStep(st)
	local h, l = st.h, st.l
	local a = { band(l, 0xFFFF), rsh(l, 16), band(h, 0xFFFF), rsh(h, 16) }
	local r0 = a[1] * MUL[1]
	local r1 = a[1] * MUL[2] + a[2] * MUL[1] + R.floor(r0 / 65536)
	local r2 = a[1] * MUL[3] + a[2] * MUL[2] + a[3] * MUL[1] + R.floor(r1 / 65536)
	local r3 = a[1] * MUL[4] + a[2] * MUL[3] + a[3] * MUL[2] + a[4] * MUL[1] + R.floor(r2 / 65536)
	local nl = (r0 % 65536) + (r1 % 65536) * 65536 + 105
	local carry = nl >= 4294967296 and 1 or 0
	st.l = nl % 4294967296
	st.h = ((r2 % 65536) + (r3 % 65536) * 65536 + carry) % 4294967296
end
local function nextWord(st)
	local h, l = st.h, st.l
	pcgStep(st)
	local xh = bxor(h, rsh(h, 18))
	local xl = bxor(l, bor(rsh(l, 18), lsh(h, 14)))
	return rrot(bor(rsh(xl, 27), lsh(xh, 5)), rsh(h, 27))
end
local function seedState(st, seed)
	local hi, lo = 0, 0
	if seed ~= seed then
		hi = 0x80000000 -- NaN converts to INT64_MIN
	elseif R.type(seed) == "number" and seed > -9007199254740992 and seed < 9007199254740992 then
		local v = R.floor(seed)
		local m = v < 0 and -v or v
		hi, lo = R.floor(m / 4294967296), m % 4294967296
		if v < 0 then -- two's complement
			lo = (4294967296 - lo) % 4294967296
			hi = (4294967295 - hi + (lo == 0 and 1 or 0)) % 4294967296
		end
	end
	st.h, st.l = 0, 0
	pcgStep(st)
	local nl = st.l + lo
	st.l = nl % 4294967296
	st.h = (st.h + hi + (nl >= 4294967296 and 1 or 0)) % 4294967296
	pcgStep(st)
end
local f32buf = buffer.create(4)
local function f32(x)
	buffer.writef32(f32buf, 0, x)
	return buffer.readf32(f32buf, 0)
end
-- Random objects are userdata like in Roblox: typeof "Random", tostring
-- "Random", locked metatable, == compares state, a fresh method closure per
-- index, and the engine's exact argument errors. (Error levels count the
-- trampoline: impl -> trampoline -> caller.)
local RSTATE = R.setmetatable({}, { __mode = "k" })
-- (w * range) >> 32 without losing bits
local function scaleWord(w, range)
	local a = R.floor(w / 65536) * range
	local b = (w % 65536) * range
	return R.floor((a + R.floor(b / 65536)) / 65536)
end
local function rtype(v)
	if RSTATE[v] then return "Random" end
	if isP(v) then return INFO[v].tname end
	return R.typeof(v)
end
local function numArg(v, i, fname)
	if v == nil then
		R.error(R.fmt("missing argument #%d%s (number expected)", i, fname and (" to '" .. fname .. "'") or ""), 5)
	end
	local n = R.tonumber(v)
	if R.type(v) ~= "number" and not (R.type(v) == "string" and n) then
		R.error(R.fmt("invalid argument #%d%s (number expected, got %s)", i, fname and (" to '" .. fname .. "'") or "", rtype(v)), 5)
	end
	return n
end
local RMETHODS = {}
local makeRandom
function RMETHODS.NextNumber(st, n, a, b)
	if n ~= 0 and n ~= 2 then R.error("Random:NextNumber requires 0 or 2 arguments", 4) end
	if n == 2 then a, b = numArg(a, 2), numArg(b, 3) end
	local lo = nextWord(st)
	local hi = nextWord(st)
	local u = hi * 2 ^ -32 + lo * 2 ^ -64
	if n == 0 then return u end
	if a > b then a, b = b, a end
	return a + (b - a) * u
end
function RMETHODS.NextInteger(st, n, a, b)
	a, b = numArg(a, 2), numArg(b, 3)
	a, b = R.floor(a), R.floor(b)
	if a > b then a, b = b, a end
	local range = b - a + 1
	if range <= 4294967294 then
		return a + scaleWord(nextWord(st), range)
	end
	-- wide ranges: exact high 64 bits of u64 * range (16-bit limbs)
	local lo = nextWord(st)
	local hi = nextWord(st)
	local x = { lo % 65536, R.floor(lo / 65536), hi % 65536, R.floor(hi / 65536) }
	local y, rr = {}, range % 18446744073709551616
	for i = 1, 4 do y[i] = rr % 65536; rr = R.floor(rr / 65536) end
	local limbs = {}
	for k = 1, 8 do limbs[k] = 0 end
	for i = 1, 4 do
		for j = 1, 4 do limbs[i + j - 1] += x[i] * y[j] end
	end
	for k = 1, 7 do
		limbs[k + 1] += R.floor(limbs[k] / 65536)
		limbs[k] %= 65536
	end
	return a + ((limbs[8] * 65536 + limbs[7]) * 65536 + limbs[6]) * 65536 + limbs[5]
end
function RMETHODS.NextUnitVector(st)
	local lo = nextWord(st)
	local hi = nextWord(st)
	local z = f32(f32(2 * f32(hi * 2 ^ -32)) - 1)
	local r = f32(math.sqrt(f32(1 - f32(z * z))))
	local th = f32(f32(2 * math.pi) * f32(lo * 2 ^ -32))
	return E.Vector3.new(f32(r * f32(math.cos(th))), f32(r * f32(math.sin(th))), z)
end
function RMETHODS.Shuffle(st, n, t)
	if R.type(t) ~= "table" then
		R.error(R.fmt("invalid argument #2 (table expected, got %s)", t == nil and "nil" or rtype(t)), 4)
	end
	if table.isfrozen(t) then R.error("attempt to modify a readonly table", 0) end
	for i = #t, 2, -1 do
		local j = 1 + scaleWord(nextWord(st), i)
		t[i], t[j] = t[j], t[i]
	end
end
function RMETHODS.Clone(st)
	return makeRandom({ h = st.h, l = st.l })
end
local R_INDEX, R_EQ, R_TOSTRING, R_NEWINDEX
R_INDEX = function(self, k)
	if R.type(k) ~= "string" then
		R.error(R.fmt("invalid argument #2 (string expected, got %s)", rtype(k)), 2)
	end
	local m = RMETHODS[k]
	if not m then R.error(k .. " is not a valid member of Random", 0) end
	local f = tramp(function(...)
		local nargs = R.select("#", ...)
		local obj = ...
		if nargs == 0 then R.error(R.fmt("missing argument #1 to '%s' (Random expected)", k), 3) end
		local st = RSTATE[obj]
		if not st then R.error(R.fmt("invalid argument #1 to '%s' (Random expected, got %s)", k, rtype(obj)), 3) end
		return m(st, nargs - 1, R.select(2, ...))
	end)
	CFUNCS[f] = true
	CNAME[f] = k
	return f
end
R_NEWINDEX = function(_, k) R.error(R.tostring(k) .. " is not a valid member of Random", 0) end
R_EQ = function(a, b)
	local x, y = RSTATE[a], RSTATE[b]
	return x ~= nil and y ~= nil and x.h == y.h and x.l == y.l
end
R_TOSTRING = function() return "Random" end
function makeRandom(st)
	local p = R.newproxy(true)
	local mt = R.getmetatable(p)
	mt.__index = R_INDEX
	mt.__newindex = R_NEWINDEX
	mt.__eq = R_EQ
	mt.__tostring = R_TOSTRING
	mt.__type = "Random"
	mt.__metatable = "The metatable is locked"
	RSTATE[p] = st
	return p
end
RANDOM_STATE = RSTATE
local function newRandom(...)
	local seed = ...
	if seed == nil then
		seed = R.floor(os.clock() * 1e6)
	else
		local n = R.tonumber(seed)
		if R.type(seed) ~= "number" and not (R.type(seed) == "string" and n) then
			R.error(R.fmt("invalid argument #1 to 'new' (number expected, got %s)", rtype(seed)), 3)
		end
		seed = n
	end
	local st = { h = 0, l = 0 }
	seedState(st, seed)
	return makeRandom(st)
end
E.Random = table.freeze({ new = nativeFn("Random.new", newRandom) })
if NATIVE and not CFG.fake_random then E.Random = REAL_G.Random end
if CFG.random_probe then
	local inner = E.Random
	E.Random = R.setmetatable({}, { __index = function(_, k) R.print("[Random.index]", R.tostring(k)); return inner[k] end,
		__iter = function() R.print("[Random.iter]"); return R.next, inner end })
end
end
-- Vector3 members on the native vector type. Roblox's engine gives vectors a
-- metatable with Magnitude, Unit, Dot, Cross, ...; stock luau.exe freezes an
-- x/y/z-only one, so bin/luau.exe is built by build_luau.py with it writable
-- (on a stock build this is skipped and `v:Dot(w)` fails). Messages and
-- behaviour match Studio: "Foo is not a valid member of Vector3", a fresh
-- [C] closure per method index, locked metatable, float32 results.
-- (X/Y/Z/x/y/z never get here: the VM reads them before the metatable.)
do
	local VMT = R.getmetatable(vector.create(0, 0, 0))
	if not NATIVE and R.type(VMT) == "table" and not table.isfrozen(VMT) then
		local vdot, vcross, vmag, vnorm, vlerp, vangle = vector.dot, vector.cross, vector.magnitude,
			vector.normalize, vector.lerp, vector.angle
		local fbuf = buffer.create(4)
		local function f32(x)
			buffer.writef32(fbuf, 0, x)
			return buffer.readf32(fbuf, 0)
		end
		local function vtype(v)
			if R.type(v) == "vector" then return "Vector3" end
			if v == nil then return "nil" end
			if isP(v) then return INFO[v].tname end
			return R.typeof(v)
		end
		local function isVec(v) return R.type(v) == "vector" end
		local function isVecP(v) return isP(v) and INFO[v].tname == "Vector3" end
		-- method k: arity check + impl(self, n, ...); errors are raised at
		-- level 5 (check -> method -> impl -> trampoline -> caller)
		local function vecArg(v, i, n)
			if isVec(v) then return v end
			if i > n then R.error(R.fmt("missing argument #%d (Vector3 expected)", i), 5) end
			R.error(R.fmt("invalid argument #%d (Vector3 expected, got %s)", i, vtype(v)), 5)
		end
		local function numArg(v, i, n)
			local x = R.tonumber(v)
			if R.type(v) == "number" or (R.type(v) == "string" and x) then return x end
			if i > n then R.error(R.fmt("missing argument #%d (number expected)", i), 5) end
			R.error(R.fmt("invalid argument #%d (number expected, got %s)", i, vtype(v)), 5)
		end
		local function fuzzy(a, n, b, eps)
			b = vecArg(b, 2, n)
			eps = R.type(eps) == "number" and eps or 1e-5
			for _, c in { "x", "y", "z" } do
				local x, y = a[c], b[c]
				local m = math.max(1, math.abs(x), math.abs(y))
				if not (math.abs(x - y) <= eps * m) then return false end
			end
			return true
		end
		local function minmax(f)
			return function(a, n, ...)
				local args = { ... }
				if n < 2 then vecArg(nil, 2, n) end
				for i = 1, n - 1 do vecArg(args[i], i + 1, n) end
				return f(a, ...)
			end
		end
		local VMETHODS = {
			Dot = function(a, n, b) return vdot(a, vecArg(b, 2, n)) end,
			Cross = function(a, n, b) return vcross(a, vecArg(b, 2, n)) end,
			Lerp = function(a, n, b, t) return vlerp(a, vecArg(b, 2, n), numArg(t, 3, n)) end,
			FuzzyEq = fuzzy,
			Angle = function(a, n, b, axis)
				b = vecArg(b, 2, n)
				if axis ~= nil then return f32(vangle(a, b, vecArg(axis, 3, n))) end
				return f32(vangle(a, b))
			end,
			Abs = function(a) return vector.abs(a) end,
			Floor = function(a) return vector.floor(a) end,
			Ceil = function(a) return vector.ceil(a) end,
			Sign = function(a) return vector.sign(a) end,
			Max = minmax(vector.max),
			Min = minmax(vector.min),
		}
		VMETHODS.lerp = VMETHODS.Lerp
		VMETHODS.isClose = fuzzy
		local VPROPS = {
			Magnitude = vmag, magnitude = vmag, Unit = vnorm, unit = vnorm,
			X = function(v) return v.x end, Y = function(v) return v.y end, Z = function(v) return v.z end,
		}
		VPROPS.x, VPROPS.y, VPROPS.z = VPROPS.X, VPROPS.Y, VPROPS.Z
		VMT.__index = function(self, k)
			if R.type(k) ~= "string" then
				R.error(R.fmt("invalid argument #2 (string expected, got %s)", vtype(k)), 2)
			end
			local prop = VPROPS[k]
			if prop then return prop(self) end
			local m = VMETHODS[k]
			if not m then R.error(k .. " is not a valid member of Vector3", 0) end
			local f = tramp(function(...)
				local n = R.select("#", ...)
				local obj = ...
				if not isVec(obj) then
					if n == 0 then R.error(R.fmt("missing argument #1 to '%s' (Vector3 expected)", k), 3) end
					R.error(R.fmt("invalid argument #1 to '%s' (Vector3 expected, got %s)", k, vtype(obj)), 3)
				end
				-- a symbolic Vector3 argument: let the proxy build the call's expression
				for i = 2, n do
					if isVecP((R.select(i, ...))) then
						local sp = exprP(fmt(obj), "Vector3")
						return sp[k](sp, R.select(2, ...))
					end
				end
				return m(obj, n, R.select(2, ...))
			end)
			CFUNCS[f] = true
			CNAME[f] = k
			return f
		end
		VMT.__newindex = function(_, k)
			if VPROPS[k] then R.error(R.tostring(k) .. " cannot be assigned to", 0) end
			R.error(R.tostring(k) .. " is not a valid member of Vector3", 0)
		end
		VMT.__metatable = "The metatable is locked"
		table.freeze(VMT)
	elseif not NATIVE then
		-- a stock Luau build (frozen vector metatable): Vector3 members cannot be
		-- installed, v.Unit / v:Dot() fail and Luraph 15.x traps in its CFrame
		-- check. harness.py turns this marker into a warning.
		R.print(string.char(0) .. "STOCKLUAU")
	end
end
E.Enum = newP({ kind = "name", name = "Enum", tname = "Enums" })
enumRoot = E.Enum

---------------------------------------------------------------------------
-- executor API + anti-tamper camouflage
-- Luraph probes the environment (identifyexecutor, iscclosure(print), ...)
-- and silently spins forever when something looks off, so every function we
-- hand out must look like a native C function.
---------------------------------------------------------------------------
local function markC(tbl, seen)
	seen = seen or {}
	if seen[tbl] then return end
	seen[tbl] = true
	for k, v in R.pairs(tbl) do
		if R.type(v) == "function" then
			CFUNCS[v] = true
			if CNAME[v] == nil and R.type(k) == "string" then CNAME[v] = k end
		elseif R.type(v) == "table" and v ~= ENV then
			markC(v, seen)
		end
	end
end
local function isC(f)
	if CFUNCS[f] then return true end
	return R.type(f) == "function" and debug.info(f, "s") == "[C]"
end

local EXECUTOR = CFG.executor or "Wave"
-- --cfg st_trace=N: instrumented sources call __STT(...); the last N calls are
-- printed when the run ends ("[st] ..." lines), with per-state counts
do
	local ring, n, counts = {}, 0, {}
	local function show(v)
		if R.type(v) == "table" and not isP(v) then
			return "{" .. R.tostring(v[1]) .. "," .. R.tostring(v[2]) .. "," .. R.tostring(v[3]) .. "," ..
				R.tostring(v[4]) .. "," .. R.tostring(v[5]) .. "}"
		end
		local t = R.type(v)
		if t == "string" then return "s" .. #v end
		if t == "function" or t == "buffer" or t == "thread" then return t end
		return R.tostring(v)
	end
	CHAIN.H.__STT = function(...)
		if not CFG.st_trace then return end
		n += 1
		local t = table.pack(...)
		counts[t[1]] = (counts[t[1]] or 0) + 1
		local N = R.tonumber(CFG.st_trace)
		local parts = {}
		for i = 1, t.n do parts[i] = show(t[i]) end
		ring[(n - 1) % N + 1] = R.concat(parts, " ")
	end
	CHAIN.endHooks = CHAIN.endHooks or {}
	R.insert(CHAIN.endHooks, function()
		if not CFG.st_trace then return "" end
		local N = R.tonumber(CFG.st_trace)
		local out = { "[st] total " .. n }
		for k, c in R.pairs(counts) do R.insert(out, "[stc] " .. R.tostring(k) .. " " .. c) end
		for i = R.max(1, n - N + 1), n do R.insert(out, "[st] " .. ring[(i - 1) % N + 1]) end
		return R.concat(out, "\n")
	end)
end
E.identifyexecutor = function()
	comment("identifyexecutor() -> " .. quote(EXECUTOR))
	return EXECUTOR, "1.0.0"
end
E.getexecutorname = function(...) return E.identifyexecutor(...) end
E.iscclosure = function(f)
	if CFG.trace or CFG.ptrace then R.print("[iscclosure]", f, isC(f)) end
	if isP(f) then return true end
	return isC(f)
end
E.islclosure = function(f)
	if CFG.trace or CFG.ptrace then R.print("[islclosure]", f, isC(f)) end
	if isP(f) then return false end
	return R.type(f) == "function" and not isC(f)
end
E.isexecutorclosure = function(f) return false end
E.checkclosure = function(...) return E.isexecutorclosure(...) end
E.newcclosure = function(f)
	CFUNCS[f] = true
	return f
end
E.newlclosure = function(f) return f end
-- a new function object with the same behaviour (scripts check clone ~= f)
E.clonefunction = function(f)
	if R.type(f) ~= "function" then R.error("invalid argument #1 to 'clonefunction' (function expected)", 2) end
	local g = function(...) return f(...) end
	if isC(f) then CFUNCS[g] = true; CNAME[g] = CNAME[f] end
	return g
end
E.checkcaller = function() return true end
-- hook checks (a truthy stand-in would make scripts run their LPH_CRASH spin)
-- but true for a function the script hooked itself (Script42 hooks print, checks)
do
	local hooked = R.setmetatable({}, { __mode = "k" })
	E.isfunctionhooked = function(f) return hooked[f] == true end
	E.restorefunction = function(f) hooked[f] = nil end
	E.hookfunction = function(target, repl)
		emit({ text = "hookfunction(" .. fmt(target) .. ", " .. fmt(repl) .. ")" })
		if R.type(target) == "function" then hooked[target] = true end
		return target
	end
end
E.ishooked = function(...) return E.isfunctionhooked(...) end
E.replaceclosure = function(...) return E.hookfunction(...) end
E.hookmetamethod = function(obj, method, repl)
	emit({ text = "hookmetamethod(" .. fmt(obj) .. ", " .. fmt(method) .. ", " .. fmt(repl) .. ")" })
	return function(...) return nil end
end
E.getnamecallmethod = function() return "FireServer" end
E.setreadonly = function() end
E.makewritable = function() end
E.makereadonly = function() end
E.isreadonly = function(t) return table.isfrozen(t) end
E.setclipboard = function(s) emit({ text = "setclipboard(" .. fmt(s) .. ")" }) end
E.toclipboard = function(...) return E.setclipboard(...) end
E.fireproximityprompt = function(...) emit({ text = "fireproximityprompt(" .. fmtArgs(...) .. ")" }) end
E.firetouchinterest = function(...) emit({ text = "firetouchinterest(" .. fmtArgs(...) .. ")" }) end
E.fireclickdetector = function(...) emit({ text = "fireclickdetector(" .. fmtArgs(...) .. ")" }) end
-- Round 33: files and folders the script created exist afterwards (anti-emulation
-- checks write a file and test isfile/readfile/delfile on it). Anything the
-- script did not create keeps the old answers (no file; readfile = unknown text).
do -- (a block: the main chunk is at its 200-local limit)
local VFS = { files = {}, folders = {} }
CHAIN.VFS = VFS
local function vfsKey(p)
	if R.type(p) ~= "string" then return nil end
	local k = R.gsub(p, "\\", "/")
	k = R.gsub(k, "/+", "/")
	k = R.gsub(k, "^%./", "")
	k = R.gsub(k, "/$", "")
	return string.lower(k)
end
local function vfsParents(k)
	-- writing a/b/c.txt makes a and a/b folders the script can see
	local pos = 1
	while true do
		local i = R.find(k, "/", pos, true)
		if not i then break end
		VFS.folders[string.sub(k, 1, i - 1)] = true
		pos = i + 1
	end
end
E.isfile = function(p)
	local k = vfsKey(p)
	local have = k ~= nil and VFS.files[k] ~= nil
	comment("isfile(" .. fmt(p) .. ") -> " .. R.tostring(have))
	return have
end
E.isfolder = function(p)
	local k = vfsKey(p)
	local have = k ~= nil and VFS.folders[k] == true
	comment("isfolder(" .. fmt(p) .. ") -> " .. R.tostring(have))
	return have
end
E.readfile = function(p)
	local k = vfsKey(p)
	if k and VFS.files[k] ~= nil then
		comment("readfile(" .. fmt(p) .. ") -> the " .. #VFS.files[k].data .. " bytes written above")
		return VFS.files[k].data
	end
	-- Round 63: a file the script never wrote does not exist on a fresh executor, and
	-- readfile raises (scripts test for their settings file with pcall(readfile, name)).
	-- --cfg readfile_unknown=1 = old answer (unknown text).
	if not CFG.readfile_unknown then
		comment("readfile(" .. fmt(p) .. ") -> error: no such file")
		error("readfile: file does not exist", 2)
	end
	return callP("readfile(" .. fmt(p) .. ")", "contents", "string")
end
E.writefile = function(p, c)
	emit({ text = "writefile(" .. fmt(p) .. ", " .. fmt(c) .. ")" })
	local k = vfsKey(p)
	if k and (R.type(c) == "string" or R.type(c) == "number") then
		VFS.files[k] = { path = p, data = R.tostring(c) }
		vfsParents(k)
	elseif k then
		VFS.files[k] = nil    -- unknown contents: back to "unknown text"
	end
end
E.appendfile = function(p, c)
	emit({ text = "appendfile(" .. fmt(p) .. ", " .. fmt(c) .. ")" })
	local k = vfsKey(p)
	if k and (R.type(c) == "string" or R.type(c) == "number") then
		local f = VFS.files[k]
		VFS.files[k] = { path = p, data = (f and f.data or "") .. R.tostring(c) }
		vfsParents(k)
	end
end
E.makefolder = function(p)
	emit({ text = "makefolder(" .. fmt(p) .. ")" })
	local k = vfsKey(p)
	if k then VFS.folders[k] = true; vfsParents(k) end
end
E.delfile = function(p)
	emit({ text = "delfile(" .. fmt(p) .. ")" })
	local k = vfsKey(p)
	if k then VFS.files[k] = nil end
end
E.delfolder = function(p)
	emit({ text = "delfolder(" .. fmt(p) .. ")" })
	local k = vfsKey(p)
	if not k then return end
	VFS.folders[k] = nil
	local pre = k .. "/"
	for name in R.pairs(VFS.files) do
		if string.sub(name, 1, #pre) == pre then VFS.files[name] = nil end
	end
	for name in R.pairs(VFS.folders) do
		if string.sub(name, 1, #pre) == pre then VFS.folders[name] = nil end
	end
end
E.listfiles = function(p)
	local k = vfsKey(p)
	local out = {}
	if not k then return out end
	local pre = k == "" and "" or (k .. "/")
	local function direct(name) return string.sub(name, 1, #pre) == pre and not R.find(name, "/", #pre + 1, true) and name ~= k end
	for name, f in R.pairs(VFS.files) do
		if direct(name) then R.insert(out, f.path) end
	end
	for name in R.pairs(VFS.folders) do
		if direct(name) then R.insert(out, name) end
	end
	table.sort(out)
	return out
end
end
E.getconnections = function(sig) return {} end
E.gethui = function() return callP("gethui()", "hui") end
E.cloneref = function(x) return x end
E.compareinstances = function(a, b) return a == b end
E.getcustomasset = function(p) return "rbxasset://" .. R.tostring(p) end
E.queue_on_teleport = function(s) emit({ text = "queue_on_teleport(" .. fmt(s) .. ")" }) end
E.queueonteleport = function(...) return E.queue_on_teleport(...) end
local function httpRequest(label)
	return function(...)
		local opts = ...
		if CFG.ptrace then R.print("[request]", label, R.type(opts), R.type(opts) == "table" and R.type(R.rawget(opts, "Url")) or nil) end
		-- a C function: bad arguments raise a typed error (Script42 calls request()
		-- 197 coroutines deep and checks the message for "C stack overflow")
		if R.type(opts) ~= "table" then
			argError(1, R.match(label, "([%w_]+)$"), "table", ...)
		end
		-- executors reject a request without a valid http(s) URL (JNKIE's
		-- "Request compatibility" probe calls request{Url = ""} under pcall)
		-- (raw reads: a C implementation never runs the options' metamethods,
		-- which JNKIE's probe uses to spot Lua request hooks)
		local url = R.rawget(opts, "Url")
		if R.type(url) ~= "string" or not R.match(url, "^[Hh][Tt][Tt][Pp][Ss]?://[^%s/]+") then
			R.error("Invalid URL", 0)
		end
		if R.type(opts.Url) == "string" then remember(urls, opts.Url) end
		local resp = callP(label .. "(" .. fmt(opts) .. ")", "response", "table")
		-- key-system prechecks (JNKIE: /luascripts/precheck/) answer a bare
		-- positive integer; a proxy Body sends the script into its PC-DENIED
		-- branch, so give it a concrete answer (--cfg http_body=... overrides)
		local body = CFG.http_body
		if body == nil and R.match(url, "/precheck/") then body = "1" end
		if body ~= nil then
			return { Success = true, StatusCode = 200, StatusMessage = "OK",
				Headers = { ["content-type"] = "text/plain" }, Cookies = {}, Body = R.tostring(body) }
		end
		return resp
	end
end
E.request = httpRequest("request")
E.http_request = httpRequest("http_request")
E.http = { request = httpRequest("http.request") }
do
local RAWMT = R.setmetatable({}, { __mode = "k" })
-- A locked metatable (__metatable set) can't be replaced in plain Luau, but
-- executors' setrawmetatable can. Such tables get a forwarding metatable of
-- the harness instead: its metamethods look up the table's current real one
-- (RAWMT), so setrawmetatable only has to swap that (JNKIE's PC-E02).
local FWD = R.setmetatable({}, { __mode = "k" })   -- table -> forwarding metatable
local FWD_KEYS = { "__call", "__tostring", "__len", "__eq", "__lt", "__le", "__concat", "__unm",
	"__add", "__sub", "__mul", "__div", "__idiv", "__mod", "__pow", "__iter" }
local function fwdFill(t, fw, mt)
	for _, k in FWD_KEYS do
		if R.rawget(mt, k) ~= nil then
			fw[k] = function(a, ...)
				local h = R.rawget(RAWMT[t] or {}, k)
				if h == nil then R.error("attempt to perform '" .. k .. "' on a table value", 2) end
				return h(a, ...)
			end
		else
			fw[k] = nil
		end
	end
	fw.__metatable = R.rawget(mt, "__metatable")
	fw.__mode = R.rawget(mt, "__mode")
end
local function fwdMake(t, mt)
	local fw = {}
	fw.__index = function(self, k)
		local h = R.rawget(RAWMT[t] or {}, "__index")
		if h == nil then return nil end
		if R.type(h) == "function" then return h(self, k) end
		return h[k]
	end
	fw.__newindex = function(self, k, v)
		local h = R.rawget(RAWMT[t] or {}, "__newindex")
		if h == nil then R.rawset(self, k, v) return end
		if R.type(h) == "function" then return h(self, k, v) end
		h[k] = v
	end
	fwdFill(t, fw, mt)
	FWD[t] = fw
	return fw
end
-- every Instance shares one locked metatable in Roblox (JNKIE's PC-E01
-- compares getrawmetatable(game) with getrawmetatable(workspace))
local PROXY_RAWMT = {
	__index = function() end, __newindex = function() end, __namecall = function() end,
	__tostring = function() end, __eq = function() end, __metatable = "The metatable is locked",
}
for _, f in R.pairs(PROXY_RAWMT) do if R.type(f) == "function" then CFUNCS[f] = true end end
-- the real metatable of tables the script locked with __metatable (Luau's
-- getmetatable returns the __metatable field; getrawmetatable must not)
E.getrawmetatable = function(x)
	if CFG.ptrace then R.print("[getrawmetatable]", R.type(x), isP(x), MTX and MTX.RAWMT[x] ~= nil) end
	if GENVNAME[x] then return nil end
	if isP(x) then return PROXY_RAWMT end
	local mt = RAWMT[x]
	if mt ~= nil then return mt end
	return R.getmetatable(x)
end
E.setrawmetatable = function(x, mt)
	if CFG.ptrace then R.print("[setrawmetatable]", R.type(x), isP(x), R.type(mt), FWD[x] ~= nil) end
	if R.type(x) ~= "table" or isP(x) then return x end
	local fw = FWD[x]
	if fw then
		-- a forwarding metatable (trackedSetmetatable): switch what it forwards to
		if R.type(mt) == "table" then fwdFill(x, fw, mt) else fwdFill(x, fw, {}) end
		RAWMT[x] = mt
		return x
	end
	local cur = R.getmetatable(x)
	local locked = cur ~= nil and not (R.type(cur) == "table" and R.rawget(cur, "__metatable") == nil)
	if locked then
		-- locked before the harness could track it: only getmetatable /
		-- getrawmetatable report the new one
		RAWMT[x] = mt
		return x
	end
	if R.type(mt) == "table" and R.rawget(mt, "__metatable") ~= nil then
		R.setmetatable(x, fwdMake(x, mt))
		RAWMT[x] = mt
	else
		R.setmetatable(x, mt)
		RAWMT[x] = nil
	end
	return x
end
local function trackedSetmetatable(...)
	local t, mt = ...
	if R.select("#", ...) < 2 then return R.setmetatable(...) end
	if CFG.ptrace and R.type(mt) == "table" and R.rawget(mt, "__metatable") ~= nil then R.print("[setmetatable-locked]", R.type(t), R.getmetatable(t) == nil) end
	if R.type(t) == "table" and R.type(mt) == "table" and R.rawget(mt, "__metatable") ~= nil
		and R.getmetatable(t) == nil and not CFG.no_fwdmt then
		local r = R.setmetatable(t, fwdMake(t, mt))
		RAWMT[t] = mt
		return r
	end
	local r = R.setmetatable(t, mt)
	if RAWMT[t] ~= nil and R.type(t) == "table" then RAWMT[t] = nil end
	return r
end
-- what getmetatable reports for a table whose metatable setrawmetatable replaced
function RAWMT_VISIBLE(x)
	local mt = MTX.RAWMT[x]
	if mt == nil then return R.getmetatable(x) end
	local f = R.rawget(mt, "__metatable")
	if f ~= nil then return f end
	return mt
end
-- (globals: the harness chunk is at its 200-local limit)
MTX = { RAWMT = RAWMT, set = trackedSetmetatable }
end
E.getgc = function() return {} end
E.getreg = function() return {} end
-- Round 33 (Samplenew15.1): a client always has scripts; `#getscripts() == 0`
-- is an emulator check there. The same made-up instances on every call.
CHAIN.scriptList = function(fname, class, n)
	CHAIN.scriptLists = CHAIN.scriptLists or {}
	local have = CHAIN.scriptLists[fname]
	if not have then
		have = {}
		for i = 1, n do
			have[i] = exprP(fname .. "()[" .. i .. "]", "Instance", class)
			INFO[have[i]].className = class
		end
		CHAIN.scriptLists[fname] = have
		comment(fname .. "() -> " .. n .. " made-up " .. class .. " instances")
	end
	return table.clone(have)
end
E.getloadedmodules = function() return CHAIN.scriptList("getloadedmodules", "ModuleScript", 4) end
E.getrunningscripts = function() return CHAIN.scriptList("getrunningscripts", "LocalScript", 4) end
E.getscripts = function() return CHAIN.scriptList("getscripts", "LocalScript", 6) end
E.getinstances = function() return {} end
E.getnilinstances = function() return {} end
E.getscriptclosure = function() return function() end end
E.getsenv = function() return {} end
E.getcallingscript = function() return E.script end
E.getthreadidentity = function() return 8 end
E.getidentity = function(...) return E.getthreadidentity(...) end
E.getthreadcontext = function(...) return E.getthreadidentity(...) end
E.setthreadidentity = function() end
E.setidentity = function() end
E.lz4compress = function(s) return s end
E.lz4decompress = function(s) return s end
-- real SHA-256 (verified against NIST vectors) so FlowAuth-style "sealed-transport"
-- crypto checks (crypt.sha256 / crypt.hash) pass. Wrapped in an IIFE so its locals
-- stay in their own scope (envlog's main chunk is near Luau's 200-local limit).
E.crypt = (function()
local __SHA_K = {
	0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
	0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
	0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
	0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
	0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
	0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
	0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
	0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2,
}
local function __u32be(n)
	return string.char(bit32.band(bit32.rshift(n,24),255), bit32.band(bit32.rshift(n,16),255), bit32.band(bit32.rshift(n,8),255), bit32.band(n,255))
end
local function __sha256(message)
	if R.type(message) ~= "string" then message = R.tostring(message) end
	local bnd,bor,bxr,bnt,rsh,lsh,rrt = bit32.band,bit32.bor,bit32.bxor,bit32.bnot,bit32.rshift,bit32.lshift,bit32.rrotate
	local h0,h1,h2,h3,h4,h5,h6,h7 = 0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19
	local len = #message
	local msg = message .. "\128"
	while (#msg % 64) ~= 56 do msg = msg .. "\0" end
	local bitlen = len * 8
	msg = msg .. __u32be(math.floor(bitlen / 4294967296)) .. __u32be(bitlen % 4294967296)
	for i = 1, #msg, 64 do
		local w = {}
		for j = 0, 15 do
			local a,b,c,d = string.byte(msg, i + j*4, i + j*4 + 3)
			w[j] = bor(lsh(a,24), lsh(b,16), lsh(c,8), d)
		end
		for j = 16, 63 do
			local x, y = w[j-15], w[j-2]
			local s0 = bxr(rrt(x,7), rrt(x,18), rsh(x,3))
			local s1 = bxr(rrt(y,17), rrt(y,19), rsh(y,10))
			w[j] = bnd(w[j-16] + s0 + w[j-7] + s1, 0xffffffff)
		end
		local a,b,c,d,e,f,g,h = h0,h1,h2,h3,h4,h5,h6,h7
		for j = 0, 63 do
			local S1 = bxr(rrt(e,6), rrt(e,11), rrt(e,25))
			local ch = bxr(bnd(e,f), bnd(bnt(e),g))
			local t1 = bnd(h + S1 + ch + __SHA_K[j+1] + w[j], 0xffffffff)
			local S0 = bxr(rrt(a,2), rrt(a,13), rrt(a,22))
			local maj = bxr(bnd(a,b), bnd(a,c), bnd(b,c))
			local t2 = bnd(S0 + maj, 0xffffffff)
			h=g; g=f; f=e; e=bnd(d+t1,0xffffffff); d=c; c=b; b=a; a=bnd(t1+t2,0xffffffff)
		end
		h0=bnd(h0+a,0xffffffff); h1=bnd(h1+b,0xffffffff); h2=bnd(h2+c,0xffffffff); h3=bnd(h3+d,0xffffffff)
		h4=bnd(h4+e,0xffffffff); h5=bnd(h5+f,0xffffffff); h6=bnd(h6+g,0xffffffff); h7=bnd(h7+h,0xffffffff)
	end
	return string.format("%08x%08x%08x%08x%08x%08x%08x%08x", h0,h1,h2,h3,h4,h5,h6,h7)
end
local function __crypthash(data, algo)
	if R.type(algo) == "string" then
		local a = string.gsub(string.lower(algo), "[^%w]", "")
		if a == "sha256" then return __sha256(data) end
		return nil
	end
	return __sha256(data)
end
local __B = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
local function __b64enc(data)
	if R.type(data) ~= "string" then data = R.tostring(data) end
	return ((string.gsub(data, '.', function(x)
		local r, by = '', string.byte(x)
		for i = 8, 1, -1 do r = r .. (by % 2^i - by % 2^(i-1) > 0 and '1' or '0') end
		return r
	end) .. '0000'):gsub('%d%d%d?%d?%d?%d?', function(x)
		if #x < 6 then return '' end
		local v = 0
		for i = 1, 6 do v = v + (string.sub(x,i,i) == '1' and 2^(6-i) or 0) end
		return string.sub(__B, v+1, v+1)
	end) .. ({'','==','='})[#data % 3 + 1])
end
local function __b64dec(data)
	if R.type(data) ~= "string" then data = R.tostring(data) end
	data = string.gsub(data, '[^'..__B..'=]', '')
	return (string.gsub(data, '.', function(x)
		if x == '=' then return '' end
		local r, f = '', (string.find(__B, x, 1, true) - 1)
		for i = 6, 1, -1 do r = r .. (f % 2^i - f % 2^(i-1) > 0 and '1' or '0') end
		return r
	end):gsub('%d%d%d?%d?%d?%d?%d?%d?', function(x)
		if #x ~= 8 then return '' end
		local v = 0
		for i = 1, 8 do v = v + (string.sub(x,i,i) == '1' and 2^(8-i) or 0) end
		return string.char(v)
	end))
end
local c = { base64encode = __b64enc, base64decode = __b64dec,
	base64_encode = __b64enc, base64_decode = __b64dec,
	sha256 = __sha256, hash = __crypthash, hashstring = __crypthash, digest = __crypthash }
c.base64 = { encode = __b64enc, decode = __b64dec }
c.SHA256 = __sha256
c["sha-256"] = __sha256
c["SHA-256"] = __sha256
return c
end)()
E.crypto = E.crypt
E.base64_encode = E.crypt.base64encode
E.base64_decode = E.crypt.base64decode
E.Drawing = { new = function(kind) return callP("Drawing.new(" .. fmt(kind) .. ")", R.type(kind) == "string" and kind or "drawing") end }
E.isrbxactive = function() return true end
-- Round 33 (Samplenew15.1): executor members its environment checks look for
E.gethwid = function()
	comment("gethwid() -> a made-up hardware id")
	return "6f1d0c8a4b7e4f2e9a3c5d1b8e7f6a2c0d9b4e3f1a8c7d6e5b4a3f2e1d0c9b8a"
end
E.WebSocket = {
	connect = function(url)
		return callP("WebSocket.connect(" .. fmt(url) .. ")", "socket")
	end,
}
E.isgameactive = function(...) return E.isrbxactive(...) end

-- debug.info must not reveal our Lua wrappers
local realInfo = debug.info
local HARNESS_SRC = realInfo(1, "s")
local fakeDebug
if CFG.lib_rebuild then
	fakeDebug = {}
	for k, v in R.pairs(debug) do fakeDebug[k] = v end
else
	-- (a clone keeps the native pairs() order: Luraph hashes it, Round 26)
	fakeDebug = table.clone(debug)
end

local function isHarness(f)
	return R.type(f) == "function" and realInfo(f, "s") == HARNESS_SRC
end

-- The stack as the script would see it in Roblox: every run of harness frames
-- (plus the C functions they call) collapses into the one public function the
-- script actually called, which then looks like a C function.
local function visibleStack(th, from)
	local frames = {}
	local lvl = from
	while true do
		local f
		if th then f = realInfo(th, lvl, "f") else f = realInfo(lvl, "f") end
		if f == nil then
			-- level exists but has no function? stop when the level is out of range
			local src
			if th then src = realInfo(th, lvl, "s") else src = realInfo(lvl, "s") end
			if src == nil then break end
		end
		R.insert(frames, { f = f, lvl = lvl })
		lvl += 1
		-- --cfg main_direct: nothing is below the main chunk in Roblox (the
		-- engine resumes the script thread from C); here the harness is
		if f ~= nil and f == CHAIN.mainChunk then break end
	end
	local out = {}
	local i = 1
	while i <= #frames do
		local fr = frames[i]
		local harness = isHarness(fr.f)
		if not harness and realInfo(fr.f or print, "s") == "[C]" then
			-- a C function called from harness code is an implementation detail
			local j = i
			while j <= #frames and not isHarness(frames[j].f) and realInfo(frames[j].f or print, "s") == "[C]" do
				j += 1
			end
			if j <= #frames and isHarness(frames[j].f) then
				i = j
				harness = true
				fr = frames[i]
			end
		end
		if harness then
			-- skip to the outermost harness frame of this run
			while i + 1 <= #frames and isHarness(frames[i + 1].f) do
				i += 1
			end
			R.insert(out, { f = frames[i].f, fake = true, lvl = frames[i].lvl })
		else
			R.insert(out, { f = fr.f, lvl = fr.lvl })
		end
		i += 1
	end
	return out
end

local function fakeFields(f, opts)
	local out = {}
	for ch in string.gmatch(opts, ".") do
		if ch == "s" then R.insert(out, "[C]")
		elseif ch == "l" then R.insert(out, -1)
		elseif ch == "n" then R.insert(out, CNAME[f] or "")
		elseif ch == "a" then R.insert(out, 0); R.insert(out, true)
		elseif ch == "f" then R.insert(out, f) end
	end
	return R.unpack(out)
end

local info0
fakeDebug.info = function(a, b, c)
	if CFG.ptrace then
		local r = table.pack(info0(a, b, c, 1))
		local t = {}
		for i = 1, r.n do t[i] = R.tostring(r[i]) end
		R.print("[debug.info]", R.type(a) == "function" and (CNAME[a] or FNAME[a] or R.tostring(a)) or R.tostring(a), b, c, "->", R.concat(t, ", ", 1, r.n))
		return R.unpack(r, 1, r.n)
	end
	if CHAIN.pertv then return CHAIN.pertv("dbg:" .. R.tostring(b), R.type(a) == "function" and (CNAME[a] or "lua") or a, info0(a, b, c, 1)) end
	return info0(a, b, c, 1)
end
CFUNCS[fakeDebug.info] = true
CNAME[fakeDebug.info] = "info"
-- Round 31 (--cfg cfix): argument errors of the real debug.info re-raised at
-- the script's position (a C function's luaL_where), not the harness line
CHAIN.rinfo = function(...)
	if not CFG.cfix then return realInfo(...) end
	local r = table.pack(R.pcall(realInfo, ...))
	if not r[1] then
		local m = r[2]
		if R.type(m) == "string" and CHAIN.cstrip then
			local rest, h = CHAIN.cstrip(m)
			-- level 4: rinfo -> info0 -> debug.info -> its caller
			if h then R.error(rest, 4) end
		end
		R.error(m, 0)
	end
	return R.unpack(r, 2, r.n)
end
function info0(a, b, c, extra)
	if R.type(a) == "function" then
		if CFUNCS[a] or isHarness(a) then return fakeFields(a, b) end
		return CHAIN.rinfo(a, b)
	end
	local th, level, opts = nil, a, b
	if R.type(a) == "thread" then th, level, opts = a, b, c end
	if R.type(level) ~= "number" then
		if CFG.debug_stack and isP(a) then R.print("[debug.info on proxy]", INFO[a].kind, INFO[a].key, INFO[a].hint) end
		return CHAIN.rinfo(a, b, c)
	end
	-- level 1 is our caller: real level 2 from here (or 1 for another thread)
	local stack = visibleStack(th, th and 0 or 3 + (extra or 0))
	local fr = stack[th and level + 1 or level]
	if CFG.debug_stack then
		local parts = {}
		for i, x in stack do
			parts[i] = (x.fake and "*" or "") .. R.tostring(CNAME[x.f] or x.f) .. "@" .. R.tostring(realInfo(x.f or print, "s"))
			if i > 6 then break end
		end
		local raw = {}
		for l = 2, 9 do
			local f = realInfo(l, "f")
			raw[#raw + 1] = R.tostring(CNAME[f] or f) .. "@" .. R.tostring(realInfo(l, "s"))
		end
		R.print("[stack] level", level, opts, "->", R.concat(parts, " | "), "\n   raw:", R.concat(raw, " | "))
	end
	if level == 0 and not th then
		return fakeFields(fakeDebug.info, opts)
	end
	if CFG.deep_stack and level > 100 then
		-- research (--cfg deep_stack=true): the shape of the stack a deep-level debug.info sees
		local function nm(x)
			if not x then return "-" end
			local src = realInfo(x.f or print, "s")
			return (x.fake and "*" or "") .. R.tostring(CNAME[x.f] or FNAME[x.f] or (src == "[C]" and "C?" or R.tostring(x.f))) 
		end
		local n, fake = #stack, 0
		for _, x in stack do if x.fake then fake += 1 end end
		local top, around, bottom = {}, {}, {}
		for i = 1, R.min(14, n) do top[#top + 1] = nm(stack[i]) end
		for i = level - 4, level + 4 do around[#around + 1] = i .. "=" .. nm(stack[i]) end
		for i = R.max(1, n - 13), n do bottom[#bottom + 1] = nm(stack[i]) end
		local rawn = 0
		while realInfo(rawn + 1, "s") ~= nil do rawn += 1 end
		R.print("[deep-stack] level " .. level .. " visible frames " .. n .. " (fake " .. fake .. "), raw frames " .. rawn)
		R.print("   top: " .. R.concat(top, " | "))
		R.print("   around: " .. R.concat(around, " | "))
		R.print("   bottom: " .. R.concat(bottom, " | "))
	end
	-- Round 39: a level beyond the stack gives NO values in Luau (db_info returns 0), not one nil:
	-- `select("#", debug.info(15786, "slnaf"))` is 0 (VampGPO2's shell asks exactly that)
	if not fr then return end
	-- research (--cfg deep_info=none): a deep level answers as if the stack ended before it
	if CFG.deep_info == "none" and level > 100 then return end
	if fr.fake then return fakeFields(fr.f, opts) end
	if th then return realInfo(th, fr.lvl, opts) end
	-- fr.lvl was counted from inside visibleStack, one frame deeper than here
	return realInfo(fr.lvl - 1, opts)
end

fakeDebug.traceback = function(a, b, c)
	local tb = debug.traceback(a, b, c)
	if R.type(tb) ~= "string" then return tb end
	local keep = {}
	for line in string.gmatch(tb, "[^\n]+") do
		if not R.find(line, HARNESS_SRC, 1, true) then R.insert(keep, line) end
	end
	-- Luau's traceback ends with a newline (Roblox too); keep it
	local s = R.concat(keep, "\n")
	if string.sub(tb, -1) == "\n" and s ~= "" then s ..= "\n" end
	return s
end
-- functions every Roblox script sees in debug (not in the stand-alone Luau)
do
	local memcat = "Default"
	local ADD = {}
	ADD.profilebegin = function(label)
		if R.type(label) ~= "string" then R.error("invalid argument #1 to 'profilebegin' (string expected, got " .. R.typeof(label) .. ")", 2) end
	end
	ADD.profileend = function() end
	ADD.setmemorycategory = function(tag)
		if R.type(tag) ~= "string" then R.error("invalid argument #1 to 'setmemorycategory' (string expected, got " .. R.typeof(tag) .. ")", 2) end
		local old = memcat
		memcat = tag
		return old
	end
	ADD.resetmemorycategory = function() memcat = "Default" end
	ADD.getmemorycategory = function() return memcat end
	-- (Studio's command bar also lists these; --cfg debug_extra=true adds them)
	for _, nm in R.ipairs({ "dumpcodesize", "dumpheap", "dumprefs", "loadmodule", "tracerefs" }) do
		ADD[nm] = function() R.error("debug." .. nm .. " is not enabled", 2) end
	end
	-- --cfg debug_add_order=a,b,... (research, Round 26): the order Roblox adds
	-- its debug functions decides the table's pairs() order (Luraph hashes it)
	local order = CFG.debug_add_order or ((CFG.debug_extra ~= false)
		and "profilebegin,profileend,setmemorycategory,resetmemorycategory,getmemorycategory,dumpcodesize,dumpheap,dumprefs,loadmodule,tracerefs"
		or "profilebegin,profileend,setmemorycategory,resetmemorycategory,getmemorycategory")
	for nm in string.gmatch(order, "[^,]+") do
		if fakeDebug[nm] == nil and ADD[nm] then fakeDebug[nm] = ADD[nm] end
	end
	if CFG.debug_exec then
		-- Round 32: an executor's debug library has more members, and 15.1 hashes
		-- the names it gets from pairs(debug) (samplesecond, Real: 27 keys)
		local X = {}
		X.getupvalues = function(f) return {} end
		X.getupvalue = function(f, i) return nil end
		X.setupvalue = function(f, i, v) end
		X.getconstants = function(f) return {} end
		X.getconstant = function(f, i) return nil end
		X.setconstant = function(f, i, v) end
		X.getprotos = function(f) return {} end
		X.getproto = function(f, i, active) return nil end
		X.getstack = function(level, i) return nil end
		X.setstack = function(level, i, v) end
		X.getinfo = function(f)
			-- through the same model as debug.info (harness stand-ins report as C
			-- functions; a numeric level counts from getinfo's caller). Scripts
			-- check getinfo(builtin).func/name/currentline/nups/is_vararg.
			local src, line, name, nparams, va, fn = info0(f, "slnaf", nil, 1)
			if src == nil then return nil end
			local isC = line == -1
			return { source = isC and "=[C]" or ("@" .. src), short_src = src, currentline = line,
				linedefined = line, lastlinedefined = line, name = name, numparams = nparams, nparams = nparams,
				is_vararg = va and 1 or 0, isvararg = va, nups = 0, func = R.type(f) == "function" and f or fn,
				what = isC and "C" or "Lua" }
		end
		X.getreg = function() return {} end
		X.getregistry = X.getreg
		X.isvalidlevel = function(level) return R.type(level) == "number" and R.dinfo(level + 1, "f") ~= nil end
		X.validlevel = X.isvalidlevel
		for nm, f in R.pairs(X) do
			if fakeDebug[nm] == nil then
				fakeDebug[nm] = f
				CFUNCS[f] = true
				CNAME[f] = nm
			end
		end
	end
end
E.debug = fakeDebug
-- --cfg <lib>_insert=a,b,... (research, Round 26): rebuild a library table in
-- that insertion order (task_insert, debug_insert, utf8_insert, math_insert)
for _, lib in R.ipairs({ "task", "debug", "utf8", "math", "string", "table", "coroutine", "bit32", "buffer", "os" }) do
	local ord = CFG[lib .. "_insert"]
	if ord and R.type(E[lib]) == "table" then
		CHAIN.deferReorder = CHAIN.deferReorder or {}
		R.insert(CHAIN.deferReorder, { lib, ord })
	end
end

E.getmetatable = function(...)
	if GENVNAME[(...)] then return nil end
	if R.type((...)) == "table" and MTX.RAWMT[(...)] ~= nil then return RAWMT_VISIBLE((...)) end
	return R.getmetatable(...)
end
CFUNCS[E.getmetatable] = true
CNAME[E.getmetatable] = "getmetatable"
if CFG.rawmt ~= false then
	E.setmetatable = MTX.set
	CFUNCS[E.setmetatable] = true
	CNAME[E.setmetatable] = "setmetatable"
end

if CFG.oplog then
	local ring, pos, N = {}, 0, CFG.oplog
	CHAIN.H.__OPLOG = function(loop, op, pc)
		pos += 1
		ring[pos % N] = loop .. " op=" .. op .. " pc=" .. pc
	end
	CHAIN.H.__SEEN = {}
	do
		local co = {}
		for k, f in R.pairs(coroutine) do
			co[k] = function(...)
				local res = table.pack(f(...))
				local a = {}
				for i = 1, R.select("#", ...) do a[i] = CHAIN.H.__NAME((R.select(i, ...))) end
				local r = {}
				for i = 1, res.n do r[i] = CHAIN.H.__NAME(res[i]) end
				pos += 1
				ring[pos % N] = "CO coroutine." .. k .. "(" .. R.concat(a, ", ") .. ") -> " .. R.concat(r, ", ")
				return R.unpack(res, 1, res.n)
			end
		end
		E.coroutine = co
	end
	local PIDS, npid = {}, 0
	CHAIN.H.__OPL = function(loop, op, pc, proto)
		local id = PIDS[proto]
		if not id then
			npid += 1
			id = npid
			PIDS[proto] = id
			pos += 1
			ring[pos % N] = "NEWPROTO P" .. id .. " " .. R.tostring(proto)
		end
		pos += 1
		ring[pos % N] = "P" .. id .. " L" .. loop .. " op" .. op .. " pc" .. pc
	end
	CHAIN.H.__OPV = function(v, pc)
		pos += 1
		ring[pos % N] = "  = " .. CHAIN.H.__NAME(v)
	end
	local names = nil
	CHAIN.H.__NAME = function(v)
		if not names then
			names = {}
			for k, x in R.pairs(E) do
				if R.type(x) == "function" then names[x] = k
				elseif R.type(x) == "table" and x ~= ENV then
					for k2, y in R.pairs(x) do
						if R.type(y) == "function" then names[y] = k .. "." .. R.tostring(k2) end
					end
				end
			end
		end
		if names[v] then return names[v] end
		local t = R.type(v)
		if t == "string" then return R.fmt("%q", R.sub(v, 1, 80)) end
		if isP(v) then return "<proxy " .. R.tostring(INFO[v].name or INFO[v].hint) .. ">" end
		return R.tostring(v)
	end
	CHAIN.H.__DUMP = function(label, t, depth)
		depth = depth or 0
		local function d(v, lvl)
			if R.type(v) ~= "table" or lvl > 2 then return CHAIN.H.__NAME(v) end
			local parts = {}
			for k, x in R.pairs(v) do
				R.insert(parts, "[" .. CHAIN.H.__NAME(k) .. "]=" .. d(x, lvl + 1))
				if #parts > 80 then break end
			end
			return "{" .. R.concat(parts, ", ") .. "}"
		end
		R.print("[dump]", label, d(t, 0))
	end
	CHAIN.H.__OPDUMP = function()
		for i = R.max(1, pos - N + 1), pos do
			R.print(ring[i % N])
		end
	end
end

if CFG.flip_probe then
	CHAIN.H.__P = { n = 0 }
end

if CFG.inline_probe then
	CHAIN.H.__R = table.create(1e6)
	CHAIN.H.__P = { n = 0 }
	CHAIN.H.__OPDUMP = function()
		local names = {}
		for k, x in R.pairs(E) do
			if R.type(x) == "function" then names[x] = k
			elseif R.type(x) == "table" and x ~= ENV then
				for k2, y in R.pairs(x) do
					if R.type(y) == "function" then names[y] = k .. "." .. R.tostring(k2) end
				end
			end
		end
		local function nm(v)
			if names[v] then return names[v] end
			if R.type(v) == "string" then return R.fmt("%q", R.sub(v, 1, 80)) end
			if isP(v) then
				local chain, q, guard = {}, v, 0
				while q and guard < 12 do
					guard += 1
					local qi = INFO[q]
					R.insert(chain, 1, R.tostring(qi.name or qi.key or qi.hint or qi.kind))
					q = qi.parent
				end
				return "<proxy " .. R.concat(chain, ".") .. ">"
			end
			return R.tostring(v)
		end
		local rr = CHAIN.H.__R
		for i = R.max(1, #rr - (CFG.dump_last or 1500000)), #rr do
			local e = rr[i]
			if R.type(e) == "number" then
				local pc = e % 65536
				local rest = (e - pc) / 65536
				local op = rest % 256
				rest = (rest - op) / 256
				local loop = rest % 16
				local pid = (rest - loop) / 16
				R.print("P" .. pid .. " L" .. loop .. " op" .. op .. " pc" .. pc)
			else
				R.print("  = " .. nm(e[1]))
			end
		end
	end
end

if CFG.co_log then
	local co = {}
	for k, f in R.pairs(coroutine) do co[k] = f end
	co.resume = function(...)
		local res = table.pack(coroutine.resume(...))
		R.print("[co.resume]", R.unpack(res, 1, res.n))
		return R.unpack(res, 1, res.n)
	end
	for _, nm in R.ipairs({ "close", "status", "wrap", "create", "running", "isyieldable" }) do
		local f0 = co[nm]
		co[nm] = function(...)
			local res = table.pack(f0(...))
			R.print("[co." .. nm .. "]", R.tostring((...)), "->", R.unpack(res, 1, res.n))
			return R.unpack(res, 1, res.n)
		end
	end
	E.coroutine = co
end

-- entry hooks inserted by deob.py (see patch_entries)
CHAIN.H.__PID = { n = 0 }
CHAIN.H.__ENT = { n = 0 }
CHAIN.H.__SKIPP = {}
CHAIN.H.__PF = R.setmetatable({}, { __mode = "k" })
-- Luraph 15.1: closure-making function -> its proto (a CLOSURE operand)
CHAIN.H.__PM = R.setmetatable({}, { __mode = "k" })
CHAIN.H.__PLAST = {}
if CFG.fold ~= false then
	CHAIN.pf, CHAIN.pid, CHAIN.plast = CHAIN.H.__PF, CHAIN.H.__PID, CHAIN.H.__PLAST
end
for _, pid in CFG.skip_protos or {} do CHAIN.H.__SKIPP[pid] = true end
if CFG.end_diag and CFG.skip_protos and #CFG.skip_protos > 0 then
	-- (perturbs the run: a metamethod call on every proto entry; never on run 1)
	-- research (Round 31): report each entry of a skipped (anti-tamper) proto
	local real = CHAIN.H.__SKIPP
	CHAIN.H.__SKIPP = R.setmetatable({}, { __index = function(_, k)
		if real[k] then R.print("\0SKIPHIT " .. R.tostring(k) .. " stmts=" .. R.tostring(stmtCount) .. "\n" .. R.rep(" ", 4096)) end
		return real[k]
	end })
end
-- spin watchdog (--cfg spin=N): a plugin's rerun after a timeout patches its
-- VM dispatch loop heads with table operations only (`__SPIN.n` counts steps,
-- `__SPIN.f()` runs every SPIN_STEP of them). N checks in a row without a new
-- statement or proxy mean pure VM code spinning forever (a tamper response,
-- or a wait for remote code that is never fetched): the run ends like a
-- budget abort and keeps the trace so far.
if CFG.spin then
	local sw = { n = 0, step = 1048576 }
	local idle, lastS, lastId = 0, -1, -1
	sw.f = function()
		sw.n = 0
		-- VM steps are progress for harness.run_once's stall check (this
		-- watchdog decides when they stop being progress)
		if CFG.heartbeat and R.clock() - (CFG._hb or START) > CFG.heartbeat then
			CFG._hb = R.clock()
			R.print("\0HB\n" .. R.rep(" ", 16384))
		end
		if stmtCount ~= lastS or nextId ~= lastId then
			idle, lastS, lastId = 0, stmtCount, nextId
			return
		end
		if CHAIN.decodeUntil then
			-- a requested constant is being decoded (dumpProtos): time limit only
			if R.clock() > CHAIN.decodeUntil then
				ABORT_REASON = "constant decode took too long"
				R.error(ABORT, 0)
			end
			-- (a decode at a wrong key can allocate without bound: Luraph's
			-- decoder loop building a string from garbage lengths)
			if CHAIN.decodeMem and gcinfo() > CHAIN.decodeMem then
				ABORT_REASON = "constant decode used too much memory"
				R.error(ABORT, 0)
			end
			return
		end
		idle += 1
		if idle >= CFG.spin then
			-- the script's main function may spin before it emits anything
			-- (a game-id gate, a wait for remote code): record the proto the
			-- bootstrap root is running now, so the lifter starts there
			-- (not when the root runs script code itself, like JNKIE's checks:
			-- its callee is then a helper, e.g. a payload decoder)
			if CHAIN.pf and not ABORT_REASON then
				local before = CHAIN.rootCallee
				R.pcall(CHAIN.get)
				if CHAIN.rootEmits and CFG.root_emits ~= false then CHAIN.rootCallee = before end
			end
			if CFG.spin_chain and not ABORT_REASON then
				-- research (--cfg spin_chain=true): the VM functions on the stack when the run is
				-- given up as an endless loop, innermost last ("capture number:invocation")
				local parts, lvl, last = {}, 2, nil
				while true do
					local f = realInfo(lvl, "f")
					if f == nil and realInfo(lvl, "s") == nil then break end
					local proto = f and CHAIN.pf and CHAIN.pf[f]
					local id = proto and CHAIN.pid[proto]
					if id and id ~= last then
						R.insert(parts, 1, R.tostring(id) .. ":" .. R.tostring(CHAIN.plast[id]))
						last = id
					end
					lvl += 1
				end
				R.print("[spin-chain] " .. R.concat(parts, " > ") .. " (stack depth " .. (lvl - 2) .. ")")
			end
			if CFG.spin_trap ~= false and not TRIGGER and not ABORT_REASON and CHAIN.pf and CHAIN.pid then
				-- Round 40b: the VM function that spins, when another VM function called it: a
				-- tamper response that never returns (VampGPO2: it overwrites the caller's
				-- instruction arrays while it loops). Reported like a trap, so the driver runs
				-- the script again with that function returning at once.
				local lvl, innermost, outer = 2, nil, nil
				while true do
					local f = realInfo(lvl, "f")
					if f == nil and realInfo(lvl, "s") == nil then break end
					local proto = f and CHAIN.pf[f]
					local id = proto and CHAIN.pid[proto]
					if id then
						innermost = innermost or id
						outer = id
					end
					lvl += 1
				end
				if innermost and innermost ~= outer then TRIGGER = innermost end
			end
			ABORT_REASON = ABORT_REASON or "endless loop in the script's own code (no environment access)"
			checkBudget()
		end
	end
	CHAIN.H.__SPIN = sw
end
-- devirtualizer capture (deob.py --devirt): __PA[proto] holds the maker-level
-- values each VM closure uses, recorded once per proto (see patch_entries).
-- CHAIN.dumpProtos() serializes everything reachable from them as one JSON
-- line: {"protos": {pid: {name: value}}, "tables": {id: {...}}, ...}
CHAIN.H.__PA = CFG.devirt and { n = 0 } or false
-- Round 21: opcode array -> {pc = true} for every instruction the run
-- executed (driver.patch_exec); dumped as "executed"
-- m: entries in the ordered record; ml (--cfg exec_seq_minlen=N): only opcode arrays of >= N slots
-- are recorded in order (big: array -> passes); si: the global iteration number of each entry
CHAIN.H.__EX = {n = 0, m = 0, N = 400000, ml = R.tonumber(CFG.exec_seq_minlen) or 0, mx = R.tonumber(CFG.exec_seq_maxlen) or math.huge, from = R.tonumber(CFG.exec_seq_from) or 0, big = R.setmetatable({}, { __mode = "k" }),
	sa = {}, sp = {}, so = {}, si = {}, rw = {}, ww = {},
	sx = {}, pa = false, pp = 0,	-- Round 41: array -> {pc = the pc that followed it} (0: several); previous array / pc
	xh = 0, xb = R.tonumber(CFG.exec_hash_block) or 0, xs = {},
	rsA = R.tonumber(CFG.exec_resync_at) or -1, rsB = R.tonumber(CFG.exec_resync_to) or 0,
	rsK = R.floor((R.tonumber(CFG.exec_resync_to) or 0) / R.max(1, R.tonumber(CFG.exec_hash_block) or 1))}   -- n: dispatch iterations (VM instructions); sa/sp: the first N (array, pc) in order; xs: block hashes (Round 24)
CHAIN.H.__PK = {}     -- proto -> its first closure (maker hook; see CHAIN callPath)
if CHAIN.H.__PA then
	-- Copy of each proto's number arrays (instructions, operands) when its
	-- first closure is made (`__PA[proto]={}` in the maker runs this
	-- __newindex). The script's own LPH_CRASH() scrambles the arrays of the
	-- proto it runs in; the dump puts the copy back (CHAIN.unscramble).
	local orig = R.setmetatable({}, { __mode = "k" })
	CHAIN.paOrig = orig
	-- One level deeper: VM-wide tables a proto's fields point to (Script42:
	-- `n = {..., [5] = byte buffer, [6] = offsets}`, shared by every proto
	-- of the VM, decrypted region by region by an instruction that then
	-- turns itself into a no-op). Copied when first seen, i.e. untouched.
	local nested = R.setmetatable({}, { __mode = "k" })     -- table/buffer -> copy
	local lazyKeys = R.setmetatable({}, { __mode = "k" })   -- lazy constant table -> keys at creation
	local holders = R.setmetatable({}, { __mode = "k" })    -- proto -> {field key = table holding such data}
	local function numCopy(arr)
		local c, n = {}, 0
		for i, x in R.next, arr do
			if R.type(x) == "number" then c[i] = x; n += 1 end
		end
		return n > 0 and c or nil
	end
	local function snapNested(proto, w)
		if nested[w] == nil then
			if R.type(w) == "buffer" then
				local b = buffer.create(buffer.len(w))
				buffer.copy(b, 0, w)
				nested[w] = b
			else
				nested[w] = numCopy(w) or false
			end
		end
		return nested[w]
	end
	local snapProto
	local pendingSnaps = {}
	R.setmetatable(CHAIN.H.__PA, { __newindex = function(t, proto, v)
		R.rawset(t, proto, v)
		if R.type(proto) ~= "table" then return end
		-- v14.9 makes closures deep inside its stack-overflow probe: the copy
		-- itself can overflow there, and an error thrown into the VM changes
		-- what it decodes. Errors are caught; that proto is copied at the next
		-- maker hook instead (cfg pa_snap_raise=1 = old: error goes to the VM).
		if CFG.pa_snap_raise then return snapProto(proto) end
		local ok = R.pcall(snapProto, proto)
		if not ok then
			pendingSnaps[#pendingSnaps + 1] = proto
		elseif #pendingSnaps > 0 then
			local left = {}
			for _, p in R.ipairs(pendingSnaps) do
				if not R.pcall(snapProto, p) then left[#left + 1] = p end
			end
			pendingSnaps = left
		end
	end })
	snapProto = function(proto)
		local copy = {}
		for key, arr in R.next, proto do
			if R.type(arr) == "table" and arr ~= proto and not copy[arr] then
				local c = numCopy(arr)
				if arr ~= E and R.getmetatable(arr) ~= nil and lazyKeys[arr] == nil then
					-- lazy constants (decoded into the table on first use from the
					-- instruction's operand): the keys it had before any ran
					local keys = {}
					for k in R.next, arr do keys[k] = true end
					lazyKeys[arr] = keys
					c = c or {}
				end
				if c then
					copy[arr] = c
				elseif arr ~= E and R.getmetatable(arr) == nil then
					-- no numbers of its own: a VM-wide table (see `nested`)
					for _, w in R.next, arr do
						if (R.type(w) == "table" and w ~= proto and w ~= arr and w ~= E and R.getmetatable(w) == nil)
							or R.type(w) == "buffer" then
							if snapNested(proto, w) then
								holders[proto] = holders[proto] or {}
								holders[proto][key] = arr
							end
						end
					end
				end
			end
		end
		orig[proto] = copy
	end
	-- Constants decoded after creation belong to the decoded operands the
	-- restore undoes (the scramble garbled the operands, so which values
	-- they were is lost; each instruction decodes once, though): the dump
	-- lists their keys (CHAIN.lazyLate[t] = {key = true}, "late") and the
	-- devirtualizer uses them for the operand it decodes itself.
	CHAIN.lazyLate = R.setmetatable({}, { __mode = "k" })
	local function restore(copy)
		for arr, c in R.next, copy do
			local keys = lazyKeys[arr]
			if keys and not CHAIN.lazyLate[arr] then
				local late = {}
				for k in R.next, arr do
					if not keys[k] then late[k] = true end
				end
				CHAIN.lazyLate[arr] = late
			end
			for i, x in R.next, c do R.rawset(arr, i, x) end
		end
	end
	-- Scrambled = every entry of every number array of the proto changed, or
	-- 90% of them, mostly to random 32-bit words (a scramble leaves a few entries
	-- equal by chance, Script42: 37 of 31792). In-place decryption only
	-- rewrites instructions that ran, to small opcodes and operands.
	CHAIN.unscramble = function()
		local fixed = 0
		local done, ran, size = {}, {}, {}
		for proto, copy in R.next, orig do
			local arrays, all = 0, true
			size[proto] = 0
			for arr, c in R.next, copy do
				if not lazyKeys[arr] then   -- constants: never scrambled
					local n, same, huge = 0, 0, 0
					for i, x in R.next, c do
						n += 1
						local y = R.rawget(arr, i)
						if y == x then
							same += 1
						elseif R.type(y) == "number" and (y >= 16777216 or y <= -16777216) then
							huge += 1
						end
					end
					if same < n then ran[proto] = true end
					if n > size[proto] then size[proto] = n end
					if n >= 2 then arrays += 1 end
					-- random words, not decoded operands (a function that ran to
					-- the end has nearly all of its instructions decoded)
					if same > 0 and (same > n * 0.1 or huge < (n - same) * 0.8) then all = false end
				end
			end
			if all and arrays >= 2 then
				restore(copy)
				fixed += 1
				done[proto] = true
			end
		end
		-- VM-wide data (a table held by a proto field: Script42's buffer and
		-- offsets, decrypted region by region by an op that then turns into a
		-- no-op) that changed at run time no longer matches restored protos.
		-- If the restored protos are most of the VM's code that ran (Script42:
		-- the scramble hit the main function), the whole VM goes back to how
		-- it was before it ran, which the lifter emulates; otherwise each
		-- restored proto gets its own copy with the data as it was, and the live
		-- protos keep the decrypted data they rely on (fetched.lua: a
		-- 20-instruction function scrambled, LPH_JIT code decoded at run time).
		local users = {}
		for proto, hs in R.next, holders do
			for key, arr in R.next, hs do
				users[arr] = users[arr] or {}
				users[arr][proto] = key
			end
		end
		for arr, set in R.next, users do
			local restored, live = 0, 0
			for p in R.next, set do
				if done[p] then restored += size[p] or 0 elseif ran[p] then live += size[p] or 0 end
			end
			if restored > 0 then
				local whole = restored >= live
				local view = nil
				for k, w in R.next, arr do
					local snap = nested[w]
					local changed = false
					if R.type(w) == "buffer" and snap then
						changed = buffer.tostring(w) ~= buffer.tostring(snap)
					elseif R.type(w) == "table" and snap then
						for i, x in R.next, snap do
							if R.rawget(w, i) ~= x then changed = true break end
						end
					end
					if changed and whole then
						if R.type(w) == "buffer" then
							buffer.copy(w, 0, snap)
						else
							for i, x in R.next, snap do R.rawset(w, i, x) end
						end
					elseif changed then
						local pristine
						if R.type(w) == "buffer" then
							pristine = buffer.create(buffer.len(snap))
							buffer.copy(pristine, 0, snap)
						else
							pristine = {}
							for i, x in R.next, w do pristine[i] = x end
							for i, x in R.next, snap do pristine[i] = x end
						end
						if not view then
							view = {}
							for k2, w2 in R.next, arr do view[k2] = w2 end
						end
						view[k] = pristine
					end
				end
				for p, key in R.next, set do
					if whole and ran[p] and not done[p] and orig[p] then
						restore(orig[p])
						done[p] = true
						fixed += 1
					elseif view and done[p] then
						R.rawset(p, key, view)
					end
				end
			end
		end
		return fixed
	end
end
do
	local LIBS = { "string", "table", "math", "bit32", "buffer", "coroutine", "utf8", "os", "debug", "task", "vector" }
	CHAIN.dumpProtos = function()
		local PA = CHAIN.H.__PA
		if not PA then return nil end
		CHAIN.unscrambled = CHAIN.unscramble()
		local fname = {}
		for k, v in R.next, E do
			if R.type(v) == "function" and R.type(k) == "string" then fname[v] = fname[v] or k end
		end
		for _, lib in R.ipairs(LIBS) do
			local t = R.rawget(E, lib)
			if R.type(t) == "table" then
				for k, v in R.next, t do
					if R.type(v) == "function" then fname[v] = fname[v] or (lib .. "." .. R.tostring(k)) end
				end
			end
		end
		-- Roblox datatype constructors (Vector3.new, CFrame.new, ...): a
		-- deserializer keeps them in its VM tables
		for name, t in R.next, CFG.dt_names ~= false and E or {} do
			if R.type(name) == "string" and R.match(name, "^%u%w*$") and R.type(t) == "table" then
				for k, v in R.next, t do
					if R.type(v) == "function" and R.type(k) == "string" then
						fname[v] = fname[v] or (name .. "." .. k)
					end
				end
			end
		end
		-- Round 34: with exec_env the script's globals are the executor's chain (CHAIN.execGenv
		-- -> CHAIN.execRenv), not E: a constant holding one of those functions (getgenv, isfile,
		-- crypt.base64encode, ...) had no name and reached the lifter as an anonymous function
		-- ("Lua function lfN (not bound to the VM source)"). --cfg exec_fnames=false = old.
		if CFG.exec_fnames ~= false then
			for _, env in R.ipairs({ CHAIN.execGenv or false, CHAIN.execRenv or false }) do
				if R.type(env) == "table" then
					for k, v in R.next, env do
						if R.type(k) == "string" then
							if R.type(v) == "function" then
								fname[v] = fname[v] or k
							elseif R.type(v) == "table" and R.match(k, "^[%a_][%w_]*$") and R.getmetatable(v) == nil then
								for k2, v2 in R.next, v do
									if R.type(v2) == "function" and R.type(k2) == "string" and R.match(k2, "^[%a_][%w_]*$") then
										fname[v2] = fname[v2] or (k .. "." .. k2)
									end
								end
							end
						end
					end
				end
			end
		end
		local stop = { [E] = "ENV" }
		for _, lib in R.ipairs(LIBS) do
			local t = R.rawget(E, lib)
			if R.type(t) == "table" then stop[t] = lib end
		end
		local ids, queue, fids = {}, {}, {}
		local nfid = 0
		local function hex(s)
			return (R.gsub(s, ".", function(c) return R.fmt("%02x", R.byte(c)) end))
		end
		local function num(x)
			if x ~= x then return '{"num":"nan"}' end
			if x == R.huge then return '{"num":"inf"}' end
			if x == -R.huge then return '{"num":"-inf"}' end
			if x == 0 and 1 / x < 0 then return '{"num":"-0"}' end
			if x == R.floor(x) and x > -2 ^ 53 and x < 2 ^ 53 then return R.fmt("%d", x) end
			return R.fmt("%.17g", x)
		end
		local function enc(v)
			local t = R.type(v)
			if v == nil then return "null"
			elseif t == "boolean" then return v and "true" or "false"
			elseif t == "number" then return num(v)
			elseif t == "string" then return '{"s":"' .. hex(v) .. '"}'
			elseif t == "function" then
				if fname[v] then return '{"f":"' .. fname[v] .. '"}' end
				if not fids[v] then nfid += 1; fids[v] = nfid end
				-- a VM closure: its proto (the devirtualizer lifts it as a closure)
				local pf = R.rawget(CHAIN.H.__PF, v)
				if R.type(pf) == "table" then
					return '{"lf":' .. fids[v] .. ',"pf":' .. enc(pf) .. '}'
				end
				local pm = R.rawget(CHAIN.H.__PM, v)
				if R.type(pm) == "table" then
					return '{"lf":' .. fids[v] .. ',"pm":' .. enc(pm) .. '}'
				end
				if CFG.lf_debug then
					local na, va = debug.info(v, "a")
					R.print("LFDBG", fids[v], debug.info(v, "l"), na, va, debug.info(v, "n"))
				end
				return '{"lf":' .. fids[v] .. '}'
			elseif t == "table" then
				if stop[v] then return '{"g":"' .. stop[v] .. '"}' end
				if not ids[v] then
					R.insert(queue, v)
					ids[v] = #queue
				end
				return '{"t":' .. ids[v] .. "}"
			elseif R.typeof(v) == "buffer" then
				return '{"b":"' .. hex(buffer.tostring(v)) .. '"}'
			elseif t == "vector" then
				return '{"vec":[' .. num(v.x) .. "," .. num(v.y) .. "," .. num(v.z) .. "]}"
			end
			-- engine values (proxies, datatypes): how the trace would write them
			local ok, src = R.pcall(function() return CHAIN.exprOf and CHAIN.exprOf(v) end)
			if not ok or R.type(src) ~= "string" then
				ok, src = R.pcall(R.tostring, v)
			end
			return '{"u":"' .. R.typeof(v) .. '","src":"' .. (ok and R.type(src) == "string" and hex(src) or "") .. '"}'
		end
		-- constants are decoded lazily by an __index metamethod on the proto's
		-- arrays, so code that never ran has none in the raw arrays. The
		-- devirtualizer asks for the slots it needs (CFG.force_req, paths like
		-- "12,U,57" = captured value U of the proto with capture number 12,
		-- index 57; longer paths walk into child protos). Indexing them runs
		-- Luraph's own decoder; this happens after the trace is rendered.
		local forced = {}
		local fstats = { calls = 0, got = 0, t0 = R.clock() }
		CHAIN.forceStats = fstats
		local byseq = {}
		for proto, cap in R.next, PA do
			if R.type(cap) == "table" and cap.__seq then
				byseq[cap.__seq] = R.setmetatable({ self = proto }, { __index = cap })
			end
		end
		-- Decoding on request runs Luraph's own code, which decrypts shared VM
		-- state in place as a side effect (string offsets, bytes). Snapshot
		-- everything reachable from the protos now and restore it before the
		-- dump: only the requested constants may stay (re-inserted below),
		-- or the next lifting round would decrypt those bytes a second time.
		local snapTabs, snapBufs = {}, {}
		if R.type(CFG.force_req) == "string" then
			local q = {}
			for proto, cap in R.next, PA do
				if R.type(cap) == "table" then
					R.insert(q, cap)
					R.insert(q, proto)
				end
			end
			local qi = 1
			while qi <= #q do
				local t = q[qi]
				qi += 1
				if not snapTabs[t] and not stop[t] then
					local copy = {}
					for k, v in R.next, t do
						copy[k] = v
						if R.type(v) == "table" then
							R.insert(q, v)
						elseif R.typeof(v) == "buffer" and not snapBufs[v] then
							snapBufs[v] = buffer.tostring(v)
						end
					end
					snapTabs[t] = copy
				end
			end
		end
		-- string constants the lifter decrypted in place (code that never ran
		-- here): patch the VM buffers while decoding, restore before the dump
		local function applyBufs(bufs)
		local bufRestore = {}
		if R.type(bufs) == "string" then
			for spec in string.gmatch(bufs, "[^;]+") do
				local head = string.match(spec, "^[^/]+")
				local v, si = nil, 0
				for st in string.gmatch(head, "[^,]+") do
					local k = R.tonumber(st) or st
					si += 1
					if si == 1 then v = byseq[k]
					elseif si == 2 and R.type(v) == "table" then v = v[k]
					elseif R.type(v) == "table" then v = R.rawget(v, k)
					else v = nil end
				end
				if R.type(v) == "table" then
					for k, val in string.gmatch(spec, "/=(%-?%d+):([^/]+)") do
						k = R.tonumber(k)
						R.insert(bufRestore, { v, k, R.rawget(v, k), true })
						R.rawset(v, k, R.tonumber(val))
						fstats.bufs = (fstats.bufs or 0) + 1
					end
				elseif R.typeof(v) == "buffer" then
					for off, hx in string.gmatch(spec, "/(%d+):(%x+)") do
						off = R.tonumber(off)
						local n = #hx // 2
						if off + n <= buffer.len(v) then
							R.insert(bufRestore, { v, off, buffer.readstring(v, off, n) })
							fstats.bufs = (fstats.bufs or 0) + 1
							for j = 0, n - 1 do
								buffer.writeu8(v, off + j, R.tonumber(string.sub(hx, 2 * j + 1, 2 * j + 2), 16))
							end
						end
					end
				end
			end
		end
		return bufRestore
		end
		local function revertBufs(bufRestore)
			for i = #bufRestore, 1, -1 do
				local r = bufRestore[i]
				if r[4] then R.rawset(r[1], r[2], r[3]) else buffer.writestring(r[1], r[2], r[3]) end
			end
		end
		local bufRestore = applyBufs(CFG.force_buf)
		-- a path walks from a captured proto: "seq,name,key,...". A step
		-- "slot@v" decodes that lazy slot as if its key-0 operand were v
		-- (the lifter decrypted that instruction; the arrays here are still
		-- encrypted). Such results are not cached in the arrays; a path
		-- through such a step reports its value in fstats.over.
		-- decoding a child proto decrypts its data in place: a second decode
		-- of the same slot would read garbage, so results are shared per prefix
		-- Decoding runs Luraph's decoder, a pure-VM loop: a long constant (a
		-- 200 KB loadstring source) takes more steps than the spin watchdog
		-- allows code without environment access. While decoding, the watchdog
		-- applies a time limit instead (CHAIN.decodeUntil), and an abort
		-- (watchdog, budget) only fails this request, not the later ones.
		local function decodeStart(f, ...)
			CHAIN.decodeUntil = R.clock() + (CFG.decode_limit or 10)
			CHAIN.decodeMem = gcinfo() + (CFG.decode_mem_mb or 384) * 1024
			return f(...)
		end
		local abortBefore
		local function decodeGuard(ok, ...)
			if not ok then
				-- Round 34: why the decode failed (reported with live answers)
				fstats.lastErr = "err=" .. string.sub(R.tostring((...)), 1, 90) .. " abort=" .. R.tostring(ABORT_REASON)
			end
			CHAIN.decodeUntil = nil
			CHAIN.decodeMem = nil
			ABORT_REASON = abortBefore
			-- a slot decoded at a wrong key can come out as a huge garbage
			-- string: dropped (dumping it would exhaust memory)
			local y = ...
			local limit = (CFG.decode_max_kb or 8192) * 1024
			if ok and (R.type(y) == "string" and #y > limit
				or R.typeof(y) == "buffer" and buffer.len(y) > limit) then
				ok = false
			end
			-- (a failed decode can leave hundreds of MB of garbage behind)
			-- Round 42b: only when the heap has grown since the last full collection (it ran
			-- after every decode of a harness that is above 256 MB anyway: 0.3 s per constant)
			local heap = gcinfo()
			if heap > 262144 and (CFG.decode_gc_always or heap > (CHAIN.gcBase or 0) + (ok and 65536 or 8192)) then
				collectgarbage("collect")
				CHAIN.gcBase = gcinfo()
			end
			if not ok then return false, "decode failed" end
			return ok, ...
		end
		local function slot(v, k) return v[k] end
		local function decodeSlot(v, k)
			abortBefore = ABORT_REASON
			return decodeGuard(R.pcall(decodeStart, slot, v, k))
		end
		local function decodePath(path, derivedCache, forced)
			local steps, ovs, toks = {}, {}, {}
			for st in string.gmatch(path, "[^,]+") do
				R.insert(toks, st)
				local a, ov = string.match(st, "^(%-?%d+)@(%-?[%d%.e]+)$")
				if a then
					ovs[#steps + 1] = R.tonumber(ov)
					st = a
				end
				R.insert(steps, R.tonumber(st) or st)
			end
			local derived = false
			local v = byseq[steps[1]]
			local prefix = toks[1]
			for si = 2, #steps do
				prefix ..= "," .. toks[si]
				if R.type(v) ~= "table" then v = nil break end
				local k = steps[si]
				local x
				if si == 2 then
					x = v[k]
				elseif ovs[si] ~= nil and derivedCache[prefix] ~= nil then
					derived = true
					x = derivedCache[prefix] or nil
				elseif ovs[si] ~= nil then
					-- Luraph's decoder caches into the array: restore the slot afterwards
					fstats.calls += 1
					derived = true
					local k0 = R.rawget(v, 0)
					-- (second 15.1 layout: the operand array is t[-2], t[-1] the decoder cache)
					if R.type(k0) ~= "table" then k0 = CHAIN.opArray(v) end
					local old = R.rawget(v, k)
					local saved
					if R.type(k0) == "table" then
						saved = R.rawget(k0, k)
						R.rawset(k0, k, ovs[si])
					end
					R.rawset(v, k, nil)
					local ok, y = decodeSlot(v, k)
					R.rawset(v, k, old)
					if R.type(k0) == "table" then R.rawset(k0, k, saved) end
					if ok then x = y end
					derivedCache[prefix] = x == nil and false or x
					if CFG.force_debug then
						R.print("FORCEDBG", path, si, R.type(k0), R.tostring(saved), R.tostring(ok), R.tostring(y),
							R.tostring(R.getmetatable(v) ~= nil))
					end
				else
					x = R.rawget(v, k)
					if x == nil and not derived and forced[v] then
						x = forced[v][k]
					end
					if x == nil then
						fstats.calls += 1
						local ok, y = decodeSlot(v, k)
						if CFG.force_debug and not ok then
							R.print("FORCEDBG", path, si, R.tostring(y))
						end
						if not ok or y == nil then
							-- Round 34: what a failed plain decode saw (reported with live answers)
							local k0 = R.rawget(v, 0)
							if R.type(k0) ~= "table" then k0 = CHAIN.opArray(v) end
							fstats.last = "plain ok=" .. R.tostring(ok) .. " operand=" .. R.tostring(R.type(k0) == "table" and R.rawget(k0, k) or "?")
								.. " mt=" .. R.tostring(R.getmetatable(v) ~= nil) .. " y=" .. string.sub(R.tostring(y), 1, 60)
						end
						if ok and y ~= nil then
							x = y
							if not derived then
								forced[v] = forced[v] or {}
								forced[v][k] = y
								fstats.got += 1
							end
						end
					end
				end
				v = x
			end
			return v, derived
		end
		-- "!<proto path, ~ for ,>!<args, / separated>": call a closure of that
		-- proto (it has no upvalues) with constant arguments; "F" is a fresh
		-- table standing for the caller's register frame. -> the entries the
		-- call wrote into it (LPH_ENCSTR-style decryptors store the string in
		-- a caller register). Nil when it fails or returns values.
		local function callPath(path, derivedCache, forced)
			local pp, as = string.match(path, "^!([^!]*)!(.*)$")
			local proto = pp and decodePath((string.gsub(pp, "~", ",")), derivedCache, forced)
			local f = R.type(proto) == "table" and R.rawget(CHAIN.H.__PK, proto)
			if R.type(f) ~= "function" then return nil end
			local args, n, frame = {}, 0, nil
			for a in string.gmatch(as, "[^/]+") do
				n += 1
				local c, rest = string.sub(a, 1, 1), string.sub(a, 2)
				if c == "n" then args[n] = R.tonumber(rest)
				elseif c == "s" then
					args[n] = (R.gsub(rest, "%x%x", function(h) return string.char(R.tonumber(h, 16)) end))
				elseif c == "t" then args[n] = true
				elseif c == "f" then args[n] = false
				elseif c == "F" then frame = frame or {}; args[n] = frame
				elseif c == "z" then args[n] = nil
				elseif c == "a" or c == "b" then
					-- (oracle) a list of the string's characters / bytes
					local str = (R.gsub(rest, "%x%x", function(h) return string.char(R.tonumber(h, 16)) end))
					local l = {}
					for i = 1, #str do l[i] = c == "a" and string.sub(str, i, i) or string.byte(str, i) end
					args[n] = l
				elseif c == "R" then n -= 1; frame = false
				elseif c == "V" then n -= 1; frame = "V"
				end
			end
			if frame == "V" then
				-- Round 43: the call's one string result (LPH_ENCSTR as a plain call), run
				-- under the decode guard like the frame form
				fstats.calls += 1
				abortBefore = ABORT_REASON
				local res = table.pack(decodeGuard(R.pcall(decodeStart, f, R.unpack(args, 1, n))))
				if not res[1] or res.n ~= 2 or R.type(res[2]) ~= "string" then return nil end
				fstats.got += 1
				return {res[2]}
			end
			if frame == false then
				-- research oracle (DEOB_ORACLE): the call's return values
				local res = table.pack(R.pcall(f, R.unpack(args, 1, n)))
				local out = {ok = res[1], n = res.n - 1}
				for i = 2, res.n do
					local v = res[i]
					local t = R.type(v)
					out[i - 1] = (t == "string" or t == "number" or t == "boolean") and v or R.tostring(v)
				end
				return out
			end
			if not frame then return nil end
			fstats.calls += 1
			abortBefore = ABORT_REASON
			local res = table.pack(decodeGuard(R.pcall(decodeStart, f, R.unpack(args, 1, n))))
			if not res[1] or res.n > 1 then return nil end
			local out = {}
			for k, v in R.next, frame do
				local t = R.type(v)
				if R.type(k) == "number" and (t == "string" or t == "number" or t == "boolean") then out[k] = v end
			end
			fstats.got += 1
			return out
		end
		local function decodeAny(path, derivedCache, forced)
			if string.sub(path, 1, 1) == "!" then
				return callPath(path, derivedCache, forced), true
			end
			return decodePath(path, derivedCache, forced)
		end
		if R.type(CFG.force_req) == "string" then
			local derivedCache = {}
			for path in string.gmatch(CFG.force_req, "[^;]+") do
				local v, derived = decodeAny(path, derivedCache, forced)
				if derived then
					fstats.over = fstats.over or {}
					R.insert(fstats.over, path .. "=" .. (v ~= nil and enc(v) or "null"))
				end
			end
		end
		revertBufs(bufRestore)
		local function restoreSnap()
			for t, copy in R.next, snapTabs do
				R.pcall(function()      -- (a frozen table cannot have changed)
					local extra = {}
					for k in R.next, t do
						if copy[k] == nil then R.insert(extra, k) end
					end
					for _, k in R.ipairs(extra) do R.rawset(t, k, nil) end
					for k, v in R.next, copy do R.rawset(t, k, v) end
				end)
			end
			for b, s in R.next, snapBufs do
				buffer.writestring(b, 0, s)
			end
		end
		restoreSnap()
		-- the requested constants themselves stay decoded
		for t, kv in R.next, forced do
			for k, v in R.next, kv do R.rawset(t, k, v) end
		end
		local out = {}
		local protos = {}
		for proto, cap in R.next, PA do
			if R.type(proto) ~= "table" then continue end
			local pid = CHAIN.H.__PID[proto]
			local fields = {}
			for k, v in R.next, cap do
				R.insert(fields, '"' .. R.tostring(k) .. '":' .. enc(v))
			end
			local self = enc(proto)
			-- a proto whose capture is still empty must not leave a trailing comma
			R.insert(protos, '"' .. (pid and R.tostring(pid) or ("t" .. ids[proto])) .. '":{"self":' .. self
				.. (#fields > 0 and ("," .. R.concat(fields, ",")) or "") .. "}")
		end
		-- a lazy table's decoder (its __index metamethod, shared by every
		-- table of one constant pool): the devirtualizer reuses a constant
		-- decoded for operand v by any table with the same decoder
		local function mtIndex(t)
			local mt = R.getmetatable(t)
			local f = R.type(mt) == "table" and R.rawget(mt, "__index") or nil
			return R.type(f) == "function" and enc(f) or "null"
		end
		-- every table reachable from the protos (operand arrays, constants, child protos)
		local function tableJson(i, t, forced)
			local view = {}
			for k, v in R.next, t do view[k] = v end
			if forced[t] then
				for k, v in R.next, forced[t] do view[k] = v end
			end
			local maxn, cnt = 0, 0
			for k in R.next, view do
				if R.type(k) == "number" and k >= 1 and k == R.floor(k) and k < 2 ^ 31 then
					cnt += 1
					if k > maxn then maxn = k end
				end
			end
			local dense = maxn > 0 and cnt * 2 >= maxn
			local parts, kv = {}, {}
			if dense then
				for j = 1, maxn do parts[j] = enc(view[j]) end
			end
			for k, v in R.next, view do
				if not (dense and R.type(k) == "number" and k >= 1 and k <= maxn and k == R.floor(k)) then
					R.insert(kv, "[" .. enc(k) .. "," .. enc(v) .. "]")
				end
			end
			local lateKeys = CHAIN.lazyLate and CHAIN.lazyLate[t]
			local late = ""
			if lateKeys then
				local e = {}
				for k in R.next, lateKeys do R.insert(e, enc(k)) end
				late = ',"late":[' .. R.concat(e, ",") .. "]"
			end
			return '"' .. i .. '":{"arr":[' .. R.concat(parts, ",") .. '],"kv":[' .. R.concat(kv, ",") .. "]" .. late
				.. (R.getmetatable(t) ~= nil and (',"mt":true,"mtf":' .. mtIndex(t) .. "}") or "}")
		end
		local tabs = {}
		local i = 1
		while i <= #queue do
			tabs[i] = tableJson(i, queue[i], forced)
			i += 1
		end
		local pidmap = {}
		for proto, pid in R.next, CHAIN.H.__PID do
			if R.type(proto) == "table" and ids[proto] then R.insert(pidmap, '"' .. ids[proto] .. '":' .. pid) end
		end
		-- Round 21: slots of the instruction arrays that the run itself rewrote
		-- (in-place XOR decryptors of 15.1: executed once, then marked as done).
		-- The dump holds the decrypted words; the lifter must not run those
		-- decryptors again over them (it would XOR a second time), so it keeps
		-- these slots as dumped: "runtime_decoded": {table id: [index, ...]}.
		local rdec = {}
		if CFG.runtime_decoded ~= false then
			-- never lose the dump over this: any error here leaves the list empty
			local okr, errr = R.pcall(function()
				for proto, copy in R.next, CHAIN.paOrig do
					if R.type(copy) == "table" then
						for arr, c in R.next, copy do
							if R.type(c) == "table" and R.type(arr) == "table" and ids[arr] and not lazyKeys[arr] then
								local idx = {}
								for i, x in R.next, c do
									if R.type(i) == "number" and R.rawget(arr, i) ~= x then R.insert(idx, R.tostring(i)) end
								end
								if #idx > 0 then R.insert(rdec, '"' .. ids[arr] .. '":[' .. R.concat(idx, ",") .. "]") end
							end
						end
					end
				end
			end)
			if not okr then
				rdec = {}
				R.print(string.char(0) .. "RDECERR " .. R.tostring(errr))
			end
		end
		-- Round 21: pcs the run executed, per opcode array (driver.patch_exec)
		local exec = {}
		local okx, errx = R.pcall(function()
			for arr, set in R.next, CHAIN.H.__EX do
				if R.type(arr) == "table" and ids[arr] and R.type(set) == "table" then
					local pcs = {}
					for pc in R.next, set do
						if R.type(pc) == "number" then R.insert(pcs, R.tostring(pc)) end
					end
					if #pcs > 0 then R.insert(exec, '"' .. ids[arr] .. '":[' .. R.concat(pcs, ",") .. "]") end
				end
			end
		end)
		-- Round 41: where the run went after each instruction (driver.patch_exec: __EX.sx)
		CHAIN.rsucc = {}
		do
			R.pcall(function()
				for arr, m in R.next, CHAIN.H.__EX.sx or {} do
					if R.type(arr) == "table" and ids[arr] and R.type(m) == "table" then
						local ps = {}
						for pc, nx in R.next, m do
							if R.type(pc) == "number" and R.type(nx) == "number" then
								R.insert(ps, R.tostring(pc))
								R.insert(ps, R.tostring(nx))
							end
						end
						if #ps > 0 then R.insert(CHAIN.rsucc, '"' .. ids[arr] .. '":[' .. R.concat(ps, ",") .. "]") end
					end
				end
			end)
		end
		if not okx then
			exec = {}
			R.print(string.char(0) .. "EXECERR " .. R.tostring(errx))
		end
		-- Round 22: registers (DEOB_REG_WATCH) and operand words (DEOB_WORD_WATCH)
		-- watched at dispatch iterations (driver.patch_exec)
		local function rowsJson(rows)
			local out = {}
			for _, row in R.next, rows do
				local cells = {}
				for i = 1, row.n or #row do
					local v = row[i]
					local tv = R.type(v)
					local sv
					if tv == "table" then sv = "table#" .. R.tostring(ids[v] or "?")
					elseif tv == "function" then
						-- (Round 32: name harness / library functions, and where a Lua one is defined)
						local src, ln, nm = R.dinfo(v, "sln")
						sv = "function:" .. R.tostring(v) .. " " .. R.tostring(CNAME[v] or FNAME[v] or nm or "") .. " " .. R.tostring(src) .. ":" .. R.tostring(ln)
					elseif tv == "string" then sv = "s:" .. v
					else sv = tv .. ":" .. R.tostring(v) end
					sv = R.gsub(sv, "[%c\"\\]", function(c) return R.fmt("\\u%04x", R.byte(c)) end)
					R.insert(cells, '"' .. sv .. '"')
				end
				R.insert(out, "[" .. R.concat(cells, ",") .. "]")
			end
			return out
		end
		local rwl, wwl = {}, {}
		R.pcall(function()
			rwl = rowsJson(CHAIN.H.__EX.rw)
			wwl = rowsJson(CHAIN.H.__EX.ww)
		end)
		-- Round 22: the first executed (array id, pc) pairs in order (static-stepper divergence search)
		local eseq = {}
		R.pcall(function()
			local sa, sp = CHAIN.H.__EX.sa, CHAIN.H.__EX.sp
			-- entries: [array id, pc, opcode, global iteration number]
			for i = 1, R.min(CHAIN.H.__EX.m or 0, CHAIN.H.__EX.N or 0) do
				local a = sa[i]
				R.insert(eseq, "[" .. R.tostring(ids[a] or -(R.type(a) == "table" and #a or 0)) .. "," .. R.tostring(sp[i]) .. "," .. R.tostring(CHAIN.H.__EX.so[i])
					.. "," .. R.tostring(CHAIN.H.__EX.si[i]) .. "]")
			end
		end)
		local overs = {}
		for _, o in R.ipairs(fstats.over or {}) do
			local path, val = string.match(o, "^([^=]+)=(.*)$")
			R.insert(overs, '["' .. path .. '",' .. val .. "]")
		end
		-- long-lived harness (CHAIN.serve): the next request must start from
		-- the state the script left, like a fresh run, so the re-inserted
		-- constants go too
		if CFG.serve then
			restoreSnap()
			-- live constant requests until the next dump (devirt Dump.fetch):
			-- decoded like force_req, answered with the values and only the
			-- tables this dump does not have (their ids continue its ids). The
			-- decoders' side effects stay until the next dump, which first
			-- restores this snapshot (CHAIN.fetchEnd), as within one dump call.
			-- the patches stay applied for the session: bufs "=" (no change) or
			-- "+<more>" (added to the applied ones), else a full set
			local sessDerived, sessForced, sessBufs = {}, {}, {}
			local sessSpecs, fetchRecovers = {}, 0
			-- a new reader of the same dump (the final lift after the last
			-- constant round) marks its first request with "*": that answer
			-- carries every table made since the dump (ids are stable), later
			-- ones only the tables made since the previous answer
			local dumpEnd, sentEnd = #queue, #queue
			-- Round 34: protos whose maker first ran while a request was decoded (the closure
			-- instruction's lazy constant is the child's maker; decoding it runs the maker,
			-- whose capture lands in __PA): reported with the answer, as a dump would list
			-- them, and reachable by later requests through their capture number
			local sentProtos, dumpProtoSet = {}, {}
			for proto in R.next, PA do sentProtos[proto] = true; dumpProtoSet[proto] = true end
			CHAIN.fetch = function(req, bufs)
				local t0 = R.clock()
				-- Round 34f: captures made after the request machinery was set up (the script
				-- keeps running in the long-lived harness: 36 on samplesecond) are in the dump
				-- the lifter got but were not in byseq: every request on them answered nil
				-- (`out.unanswered.txt`: 22 of the 28 unanswered requests). --cfg late_caps=false = old.
				if CFG.late_caps ~= false then
					for proto, cap in R.next, PA do
						if R.type(proto) == "table" and R.type(cap) == "table" and cap.__seq
							and byseq[cap.__seq] == nil then
							byseq[cap.__seq] = R.setmetatable({ self = proto }, { __index = cap })
						end
					end
				end
				CHAIN.fetchEnd = function()
					revertBufs(sessBufs)
					restoreSnap()
				end
				if string.sub(bufs, 1, 1) == "+" then
					-- more patches: on top of the applied ones (reverted in reverse)
					for _, r in R.ipairs(applyBufs(string.sub(bufs, 2))) do R.insert(sessBufs, r) end
					R.insert(sessSpecs, string.sub(bufs, 2))
				elseif bufs ~= "=" then
					revertBufs(sessBufs)
					sessBufs = applyBufs(bufs)
					sessSpecs = { bufs }
				end
				local vals = {}
				local start = sentEnd + 1
				if string.sub(req, 1, 1) == "*" then
					req = string.sub(req, 2)
					start = dumpEnd + 1
					sentProtos = {}
					for proto in R.next, dumpProtoSet do sentProtos[proto] = true end
				end
				local fetchErrs = {}
				for path in string.gmatch(req, "[^;]+") do
					local ok, v = R.pcall(decodeAny, path, sessDerived, sessForced)
					if (not ok or v == nil) and CFG.fetch_recover ~= false then
						-- Round 34: a request for an operand the lifter got from a junk path runs
						-- Luraph's decoder on garbage; it returns nothing but leaves the shared
						-- constant state changed, and every later decode then failed ("buffer
						-- access out of bounds": samplesecond lost 749 of 1,467 live constants to
						-- one such request). The state goes back to the dump's snapshot and the
						-- lifter's patches are applied again (--cfg fetch_recover=false = old).
						restoreSnap()
						sessBufs = {}
						for _, spec in R.ipairs(sessSpecs) do
							for _, r in R.ipairs(applyBufs(spec)) do R.insert(sessBufs, r) end
						end
						fetchRecovers += 1
					end
					if not ok or v == nil then
						-- Round 34: why a request got no answer (the lifter logs it: DEVIRT_FETCH_LOG)
						local why = ok and ("nil; " .. R.tostring(fstats.lastErr) .. "; " .. R.tostring(fstats.last)) or R.tostring(v)
						fstats.last = nil
						fstats.lastErr = nil
						R.insert(fetchErrs, '"' .. (R.gsub(string.sub(why, 1, 160), ".", function(c)
							local b = R.byte(c)
							if b < 32 or b > 126 or b == 34 or b == 92 then return R.fmt("\\u%04x", b) end
							return nil
						end)) .. '"')
					end
					-- Round 34: the echoed path is a JSON string: a quote, backslash or byte outside
					-- printable ASCII goes out as \\u00XX (one code point per byte, latin-1 on the
					-- Python side); raw, one such name made the whole answer unparsable
					local jpath = R.gsub(path, ".", function(c)
						local b = R.byte(c)
						if b < 32 or b > 126 or b == 34 or b == 92 then return R.fmt("\\u%04x", b) end
						return nil
					end)
					R.insert(vals, '["' .. jpath .. '",' .. (ok and v ~= nil and enc(v) or "null") .. "]")
				end
				local newProtos = {}
				if CFG.fetch_protos ~= false then
					for proto, cap in R.next, PA do
						if R.type(proto) == "table" and R.type(cap) == "table" and not sentProtos[proto] then
							sentProtos[proto] = true
							if cap.__seq then
								byseq[cap.__seq] = R.setmetatable({ self = proto }, { __index = cap })
							end
							local fields = {}
							for k, v in R.next, cap do
								R.insert(fields, '"' .. R.tostring(k) .. '":' .. enc(v))
							end
							local self = enc(proto)
							R.insert(newProtos, '"t' .. ids[proto] .. '":{"self":' .. self
								.. (#fields > 0 and ("," .. R.concat(fields, ",")) or "") .. "}")
						end
					end
				end
				local parts = {}
				local j = start
				while j <= #queue do
					R.insert(parts, tableJson(j, queue[j], sessForced))
					j += 1
				end
				sentEnd = #queue
				return '{"t":' .. R.fmt("%.4f", R.clock() - t0) .. ',"recovers":' .. fetchRecovers .. ',"errs":[' .. R.concat(fetchErrs, ",") .. '],"values":[' .. R.concat(vals, ",") .. '],"protos":{'
					.. R.concat(newProtos, ",") .. '},"tables":{' .. R.concat(parts, ",") .. "}}"
			end
		end
		local xhl = {}
		for i, h in R.ipairs(CHAIN.H.__EX.xs or {}) do xhl[i] = R.tostring(h) end
		return '{"root_callee":' .. R.tostring(CHAIN.seen and CHAIN.seen[CHAIN.rootCallee] == "ok" and CHAIN.rootCallee or "null") .. ',"overrides":[' .. R.concat(overs, ",") .. '],"protos":{' .. R.concat(protos, ",") .. '},"tables":{' .. R.concat(tabs, ",") ..
			'},"runtime_decoded":{' .. R.concat(rdec, ",") .. '},"executed":{' .. R.concat(exec, ",")
			.. '},"run_succ":{' .. R.concat(CHAIN.rsucc or {}, ",") .. '},"executed_count":' .. R.tostring(CHAIN.H.__EX.n or 0) .. ',"exec_hash_block":' .. R.tostring(CHAIN.H.__EX.xb or 0)
			.. ',"exec_hashes":[' .. R.concat(xhl, ",") .. '],"captured_protos":' .. R.tostring(CHAIN.H.__PA and CHAIN.H.__PA.n or 0)
			.. ',"entered_protos":' .. R.tostring(CHAIN.H.__PID and CHAIN.H.__PID.n or 0) .. ',"executed_seq":[' .. R.concat(eseq, ",") .. '],"reg_watch":[' .. R.concat(rwl, ",") .. '],"executed_words":[' .. R.concat(wwl, ",") .. '],"pid_of_table":{' .. R.concat(pidmap, ",") .. "}}"
	end
end
function noteTrigger()
	-- the last entered function is the corruption routine, the one before it
	-- is the trap function that called it
	local ent = CHAIN.H.__ENT
	local routine = ent[ent.n % 64]
	if CFG.ptrace or CFG.trig_log then R.print("[TRIGAT]", "stmts=" .. R.tostring(stmtCount), "routine=" .. R.tostring(routine)) end
	for i = ent.n - 1, R.max(1, ent.n - 63), -1 do
		local q = ent[i % 64]
		if q ~= routine then
			TRIGGER = q
			return
		end
	end
end


-- C functions report their own argument errors at their caller's position
-- (luaL_where(L, 1)): "Script:3: missing argument #1" when the script calls
-- them, no prefix at all when pcall/xpcall calls them directly. A harness Lua
-- wrapper would put the harness position there instead; Luraph xpcalls the
-- library functions and reads the messages. cfix runs the wrapper under
-- pcall and re-raises such errors one level up (the wrapper's caller).
do
	local _, probe = R.pcall(function() R.error("\1", 1) end)
	local HPRE = R.match(R.tostring(probe), "^(.-):%d+: \1$")
	local function strip(m)
		if HPRE and string.sub(m, 1, #HPRE) == HPRE then
			local rest = R.match(string.sub(m, #HPRE + 1), "^:%d+: (.*)$")
			if rest then return rest, true end
		end
		return m, false
	end
	local function pass(ok, ...)
		if ok then return ... end
		local m = ...
		if R.type(m) ~= "string" then R.error(m, 0) end
		local rest, harness = strip(m)
		-- not positioned at a harness line: a script callback's error or one
		-- the VM raises without a position ("attempt to modify a readonly
		-- table", "invalid key to 'next'"): unchanged
		if not harness then R.error(m, 0) end
		-- level 3: pass -> wrapper -> the wrapper's caller
		R.error(rest, 3)
	end
	CHAIN.cfix = function(f)
		local g = function(...) return pass(R.pcall(f, ...)) end
		CFUNCS[g] = CFUNCS[f]
		CNAME[g] = CNAME[f]
		return g
	end
	CHAIN.cstrip = strip
	if CFG.cfix then
		for _, k in { "type", "typeof", "tostring", "tonumber", "next", "pairs", "ipairs", "getmetatable", "setmetatable" } do
			if R.type(E[k]) == "function" and CFG.cfix ~= "libs" and not R.find("," .. R.tostring(CFG.cfix_skip) .. ",", "," .. k .. ",", 1, true) then E[k] = CHAIN.cfix(E[k]) end
		end
		for _, lib in (CFG.cfix == "base" and {} or { "string", "math" }) do
			local t = E[lib]
			for k, f in R.pairs(t) do
				if R.type(f) == "function" and debug.info(f, "s") ~= "[C]" then
					if k == "gsub" then
						-- callbacks may recurse through gsub: no extra C frame then
						t[k] = function(...)
							if R.select("#", ...) >= 3 and R.type((R.select(3, ...))) == "function" then return f(...) end
							return pass(R.pcall(f, ...))
						end
					else
						t[k] = CHAIN.cfix(f)
					end
				end
			end
		end
	end
end
markC(E)
CFUNCS[E.debug.info] = true

-- anything else resolves to a named proxy so executor APIs etc. show up
local unknownGlobals = {}
R.setmetatable(ENV, {
	__index = function(_, k)
		if R.type(k) ~= "string" then return nil end
		-- a hash-like name (`_54776ae771af02794d46e80d`) is an obfuscator's
		-- run-once/cache key, never an API: nil, as in a fresh Roblox state
		if #k >= 12 and R.match(k, "^_*%x+$") and R.find(k, "%d") then return nil end
		if CFG.ptrace then R.print("[unknown-global]", k) end
		if CFG.nil_globals or (CFG.nil_global and R.find("," .. R.tostring(CFG.nil_global) .. ",", "," .. k .. ",", 1, true)) then
			remember(unknownGlobals, k)
			return nil
		end
		local p = globalP(k, "function")
		remember(unknownGlobals, k)
		R.rawset(ENV, k, p)
		return p
	end,
})

-- trace mode: log every global read/write the script performs
local traceWrap
local traceCache = {}
local TRACE_NAMES = {}
local function argStr(...)
	local t = {}
	for i = 1, R.select("#", ...) do
		local v = R.select(i, ...)
		t[i] = isP(v) and ("<" .. R.tostring(INFO[v].name or INFO[v].hint) .. ">") or R.tostring(v)
		if TRACE_NAMES[v] then t[i] = "<" .. TRACE_NAMES[v] .. ">" end
		if R.type(v) == "string" then t[i] = R.fmt("%q", R.sub(v, 1, 60)) end
	end
	return R.concat(t, ", ")
end
function traceWrap(label, v)
	if R.type(v) == "function" then
		if traceCache[v] then return traceCache[v] end
		local w = function(...)
			R.print("[call]", label .. "(" .. argStr(...) .. ")")
			local res = table.pack(v(...))
			R.print("   ->", argStr(R.unpack(res, 1, res.n)))
			return R.unpack(res, 1, res.n)
		end
		CFUNCS[w] = CFUNCS[v]
		FNAME[w] = FNAME[v]
		traceCache[v] = w
		return w
	elseif R.type(v) == "table" and v ~= ENV and not traceCache[v] then
		local proxyT = R.setmetatable({}, {
			__index = function(_, k) return traceWrap(label .. "." .. R.tostring(k), v[k]) end,
			__newindex = v,
			__iter = function() return R.next, v end,
		})
		traceCache[v] = proxyT
		return proxyT
	elseif traceCache[v] then
		return traceCache[v]
	end
	return v
end

-- Like a Roblox script environment, what getfenv() hands out is a nearly
-- empty table whose metatable falls through to the globals; Luraph walks it.
if CFG.exec_env then
	-- Round 33: the Real executor's globals chain. getfenv() is an empty table whose
	-- metatable falls through to the executor globals, and those fall through to
	-- Roblox's globals, which have no metatable. 15.1 payloads walk the chain,
	-- count each level's keys and hash every name (samplesecond: key schedule).
	-- Names and pairs() order as read in Real; a name the harness has no value
	-- for gets a stub of the right type, a harness name Real lacks is not there.
	local GLOBALS = ENV
	local D = CHAIN.EXEC_ENV
	local skip = {}
	for nm in string.gmatch(CFG.exec_env_skip or "IY_LOADED,__mcp_hb", "[^,]+") do skip[nm] = true end
	local made, dropped = {}, {}
	local function level(target, insert)
		local types, vals, parts, n, extra = {}, {}, {}, 0, {}
		for nm, tp in string.gmatch(target, "([^,]+):(%a+)") do types[nm] = tp end
		local function stub(nm, tp)
			R.insert(made, nm)
			if tp == "function" then
				-- (Round 34f, research: --cfg stub_log=true names every executor function the
				-- script calls that the harness only has an empty stand-in for)
				local f = CFG.stub_log and function() R.print("[stub-call] " .. nm) end or function() end
				CFUNCS[f] = true
				CNAME[f] = nm
				return f
			elseif tp == "table" then return {}
			elseif tp == "userdata" then return R.newproxy(false)
			elseif tp == "string" then return ""
			end
			return true
		end
		for nm in string.gmatch(insert, "[^,]+") do
			if string.sub(nm, 1, 10) == "userdata: " then
				R.insert(extra, nm)      -- (Roblox keeps two functions under userdata keys)
			elseif not skip[nm] then
				local v = R.rawget(GLOBALS, nm)
				if v == nil then v = stub(nm, types[nm]) end
				n += 1
				vals[n] = v
				parts[n] = "[" .. R.fmt("%q", nm) .. "]=v[" .. n .. "]"
			end
		end
		local t = R.loadstring("local v=...;return {" .. R.concat(parts, ",") .. "}")(vals)
		-- (Roblox's table also holds functions under userdata keys, more of them after every
		-- execution; their place in pairs() follows their addresses, so a run with them
		-- is not repeatable: none unless --cfg exec_env_udkeys=true)
		if CFG.exec_env_udkeys then
			for _, nm in R.ipairs(extra) do t[R.newproxy(false)] = stub(nm, "function") end
		end
		return t, types
	end
	local renv, t2 = level(D.l2t, D.l2i)
	local genv, t1 = level(D.l1t, D.l1i)
	R.setmetatable(genv, { __index = renv })
	for k in R.pairs(GLOBALS) do
		if R.type(k) == "string" and not t1[k] and not t2[k] then R.insert(dropped, k) end
	end
	if CFG.exec_env_log then
		table.sort(made); table.sort(dropped)
		R.print("[exec_env] stubs: " .. R.concat(made, ","))
		R.print("[exec_env] not in Real: " .. R.concat(dropped, ","))
	end
	CHAIN.execGenv = genv
	CHAIN.execRenv = renv
	ENV = R.setmetatable({}, { __index = genv })
elseif not CFG.flat_env then
	local GLOBALS = ENV
	ENV = R.setmetatable({ script = GLOBALS.script }, { __index = CFG.getlog and function(_, k)
		R.print("[get]", k, CFG.getlog == "mem" and gcinfo() or "")
		return GLOBALS[k]
	end or GLOBALS })
end

-- probe mode: log global reads and calls of the non-hot functions only
if CFG.probe then
	local BACK = ENV
	TRACE_NAMES[BACK] = "ENV"
	for k, v in R.pairs(BACK) do
		if R.type(v) == "table" or R.type(v) == "function" then TRACE_NAMES[v] = R.tostring(k) end
	end
	local HOT = { buffer = true, bit32 = true, table = true, string = true, math = true, coroutine = true,
		unpack = true, setmetatable = true, select = true }
	ENV = R.setmetatable({}, {
		__index = function(_, k)
			local v = BACK[k]
			R.print("[get]", k, R.type(v))
			if HOT[k] then return v end
			local w = traceWrap(k, v)
			if w ~= v and R.type(w) ~= "nil" then TRACE_NAMES[w] = R.tostring(k) end
			return w
		end,
		__newindex = function(_, k, v)
			R.print("[set]", k, R.type(v))
			BACK[k] = v
		end,
	})
end

if CFG.trace then
	local BACK = ENV
	TRACE_NAMES[BACK] = "ENV"
	for k, v in R.pairs(BACK) do
		if R.type(v) == "table" or R.type(v) == "function" then TRACE_NAMES[v] = R.tostring(k) end
	end
	ENV = R.setmetatable({}, {
		__metatable = nil,
		__index = function(_, k)
			local v = BACK[k]
			R.print("[get]", k, R.type(v))
			local w = traceWrap(k, v)
			if w ~= v and R.type(w) ~= "nil" then TRACE_NAMES[w] = R.tostring(k) end
			return w
		end,
		__newindex = function(_, k, v)
			R.print("[set]", k, R.type(v))
			BACK[k] = v
		end,
	})
end

---------------------------------------------------------------------------
-- rendering
---------------------------------------------------------------------------
local present = {}
local used = {}
local names = {}
local nameCount = {}

local function sanitize(h)
	h = R.tostring(h or "v")
	h = R.gsub(h, "[^%w_]", "")
	if h == "" or R.match(h, "^%d") then h = "v" .. h end
	if not isIdent(h) then h = h .. "_" end
	return h
end

local function uniqueName(h)
	h = sanitize(h)
	nameCount[h] = (nameCount[h] or 0) + 1
	return nameCount[h] == 1 and h or (h .. nameCount[h])
end

local function scanBlock(block, fn)
	for _, s in block.lines do
		fn(s)
		if s.block then scanBlock(s.block, fn) end
	end
end

local markText
local function markProxy(id)
	local p = BYID[id]
	if not p then return end
	local info = INFO[p]
	if used[id] then return end
	used[id] = true
	if info.parent then markProxy(INFO[info.parent].id) end
	if info.text then markText(info.text) end
	if info.kind == "call" and info.stmt and present[info.stmt] then
		markText(info.stmt.call)
	end
end
function markText(text)
	-- Round 61 (maru.txt): a huge text (a script's crash string) made render run out of memory
	if #text > 1048576 then
		CHAIN.markBig = (CHAIN.markBig or 0) + 1
		if CHAIN.markBig <= 3 then R.print("\0BIGTEXT " .. #text .. " " .. R.sub(text, 1, 120)) end
		return
	end
	for id in string.gmatch(text, "\1(%d+)\2") do
		markProxy(R.tonumber(id))
	end
	for fid in string.gmatch(text, "\3(%d+)\4") do
		local rec = FREC[R.tonumber(fid)]
		if rec and not rec.marked then
			rec.marked = true
			local function mark(s)
				if s.text then markText(s.text) end
				if s.call then markText(s.call) end
				if s.header then markText(s.header) end
			end
			scanBlock(rec.block, mark)
			if rec.alt then scanBlock(rec.alt, mark) end
		end
	end
end

local exprOf
local resolve

CHAIN.exprOf = function(p) return exprOf(p) end
function exprOf(p)
	local info = INFO[p]
	if info.kind == "name" then return info.name end
	if info.kind == "index" then
		-- Round 37: a key that is itself an object (`connections[instance]`) is a marker inside
		-- the suffix; it was left unresolved, as two control characters around a number.
		return exprOf(info.parent) .. resolve(keySuffix(info.key), info.indent or 0)
	end
	if info.kind == "expr" then return resolve(info.text, info.indent or 0) end
	if info.kind == "call" then
		if info.var then return info.var end
		return resolve(info.stmt.call, info.indent or 0)
	end
	return "nil"
end

local renderBlock

function resolve(text, ind)
	text = R.gsub(text, "\1(%d+)\2", function(id)
		local p = BYID[R.tonumber(id)]
		if not p then return "nil" end
		INFO[p].indent = ind
		return exprOf(p)
	end)
	local src = text
	text = R.gsub(text, "()\3(%d+)\4", function(pos, fid)
		local rec = FREC[R.tonumber(fid)]
		if CFG.phase_log then
			CHAIN.fidRenders = CHAIN.fidRenders or {}
			CHAIN.fidRenders[fid] = (CHAIN.fidRenders[fid] or 0) + 1
		end
		-- a function inside a multi-line table sits deeper than the statement
		local k = 0
		local ls = 1
		for i = pos - 1, 1, -1 do
			if R.byte(src, i) == 10 then ls = i + 1 break end
		end
		if ls > 1 then
			while R.byte(src, ls + k) == 9 do k += 1 end
		end
		local lines = { "function(" .. R.concat(rec.params, ", ") .. ")" }
		if rec.alt then
			-- two runs (truthy / false): shared lines stay outside the if
			local a, b = {}, {}
			local was = CHAIN.markers
			CHAIN.markers = false
			renderBlock(rec.block, ind + k + 1, a)
			renderBlock(rec.alt, ind + k + 1, b)
			CHAIN.markers = was
			local pad = R.rep("\t", ind + k + 1)
			local function starts(t, i) -- a statement starts on line i (or the block ends)
				local l = t[i]
				return l == nil or (R.sub(l, 1, #pad) == pad and R.byte(l, #pad + 1) ~= 9
					and not R.match(l, "^%s*[%)}]") and not R.match(l, "^%s*end%f[%W]")
					and not R.match(l, "^%s*else"))
			end
			local p = 0
			local common = 0
			while a[common + 1] ~= nil and a[common + 1] == b[common + 1] do
				common += 1
				if starts(a, common + 1) and starts(b, common + 1) then p = common end
			end
			local s = 0
			common = 0
			while common < #a - p and common < #b - p and a[#a - common] == b[#b - common] do
				common += 1
				if starts(a, #a - common + 1) and starts(b, #b - common + 1) then s = common end
			end
			for i = 1, p do R.insert(lines, a[i]) end
			local st = rec.params[1]
			local function shifted(t)
				local out = {}
				for i = p + 1, #t - s do R.insert(out, "\t" .. (R.gsub(t[i], "\n", "\n\t"))) end
				return out
			end
			local sa, sb = shifted(a), shifted(b)
			if #sa > 0 then
				R.insert(lines, pad .. "if " .. st .. " then")
				for _, l in sa do R.insert(lines, l) end
				if #sb > 0 then
					R.insert(lines, pad .. "else")
					for _, l in sb do R.insert(lines, l) end
				end
				R.insert(lines, pad .. "end")
			elseif #sb > 0 then
				R.insert(lines, pad .. "if not " .. st .. " then")
				for _, l in sb do R.insert(lines, l) end
				R.insert(lines, pad .. "end")
			end
			for i = #a - s + 1, #a do R.insert(lines, a[i]) end
		else
			renderBlock(rec.block, ind + k + 1, lines)
		end
		R.insert(lines, R.rep("\t", ind + k) .. "end")
		return R.concat(lines, "\n")
	end)
	return text
end

-- statement markers for fold.py: "--@<lines> <chain>" before each statement
-- (<lines> = how many output lines the statement takes)
function renderBlock(block, ind, out)
	local pad = R.rep("\t", ind)
	for _, s in block.lines do
		-- a big trace renders for a while: keep harness.run_once's stall
		-- watchdog fed (CFG.heartbeat is switched off before the output)
		CHAIN.rn = (CHAIN.rn or 0) + 1
		if CHAIN.rn % 256 == 0 and CFG.heartbeat and R.clock() - (CFG._hb or START) > CFG.heartbeat then
			CFG._hb = R.clock()
			R.print("\0HB\n" .. R.rep(" ", 16384))
		end
		local mark = CHAIN.markers and #out + 1
		if mark then R.insert(out, false) end
		if s.header then
			R.insert(out, pad .. resolve(s.header, ind))
			renderBlock(s.block, ind + 1, out)
			R.insert(out, pad .. "end")
		elseif s.call then
			local p = s.res
			local info = p and INFO[p]
			if info and info.var then
				R.insert(out, pad .. "local " .. info.var .. " = " .. resolve(s.call, ind))
			else
				R.insert(out, pad .. resolve(s.call, ind))
			end
		else
			R.insert(out, pad .. resolve(s.text, ind))
		end
		if mark then
			local n = 0
			for i = mark + 1, #out do
				n += 1
				for _ in string.gmatch(out[i], "\n") do n += 1 end
			end
			out[mark] = pad .. "--@" .. n .. " " .. (s.chain or "")
		end
	end
end

local function render()
	CHAIN.markers = CFG.fold ~= false and CHAIN.pf ~= nil
	-- which call statements survived into the output
	local function collect(block)
		for _, s in block.lines do
			if s.call then present[s] = true end
			if s.block then collect(s.block) end
		end
	end
	collect(ROOT)
	for _, rec in FREC do
		collect(rec.block)
		if rec.alt then collect(rec.alt) end
	end
	-- mark everything referenced from the output
	scanBlock(ROOT, function(s)
		if s.text then markText(s.text) end
		if s.call then markText(s.call) end
		if s.header then markText(s.header) end
	end)
	-- give locals to results that are referenced (in creation order)
	for id = 1, nextId do
		local p = BYID[id]
		local info = p ~= nil and INFO[p] or nil
		if info and info.kind == "call" and info.stmt and present[info.stmt] and (used[id] or info.forceVar) then
			info.var = uniqueName(info.hint)
		end
	end
	local out = {}
	renderBlock(ROOT, 0, out)
	return R.concat(out, "\n")
end

---------------------------------------------------------------------------
-- run
---------------------------------------------------------------------------
TRAMP_ENV = ENV
-- (in a function: the loop's own locals would push the top-level chunk past
-- Studio's 200-local limit; tools/check_studio_locals.py checks this)
;(function() for _, t in TRAMPS do R.setfenv(t, ENV) end end)()
-- the run section is a function so its locals get a fresh register frame:
-- the top-level chunk is at the 200-local limit (Studio enforces it; the
-- offline luau build does not, so run tools/check_studio_locals.py after
-- adding top-level locals)
local function runMain()
if not CFG.lib_rebuild then
	-- Round 27: Roblox's pairs() order of the libraries Luraph 15.1 hashes
	-- (roblox_layout.txt); each string is an insertion order whose presized
	-- table iterates in Roblox's order
	if R.type(E.coroutine) == "table" and R.rawget(E.coroutine, "finally") == nil then
		local co = table.clone(E.coroutine)
		co.finally = function(...) return ... end
		E.coroutine = co
	end
	local ROBLOX_INSERT = {
		task = "defer,delay,spawn,desynchronize,synchronize,cancel,wait",
		debug = "resetmemorycategory,profileend,dumpheap,traceback,getmemorycategory,dumpcodesize,setmemorycategory,profilebegin,info,dumprefs,loadmodule,tracerefs",
		coroutine = "resume,finally,close,wrap,create,running,yield,status,isyieldable",
	}
	for lib, ord in R.pairs(ROBLOX_INSERT) do
		if R.type(E[lib]) == "table" and not CFG[lib .. "_insert"] then E[lib] = CHAIN.reorder(E[lib], ord) end
	end
end
for _, rq in R.ipairs(CHAIN.deferReorder or {}) do
	if R.type(E[rq[1]]) == "table" then E[rq[1]] = CHAIN.reorder(E[rq[1]], rq[2]) end
end
if CHAIN.execGenv then
	-- (exec_env: the reordered libraries are new tables; the chain must hold those)
	for _, lib in R.ipairs({ "task", "debug", "coroutine", "utf8", "math", "string", "table", "bit32", "buffer", "os" }) do
		for _, lvl in R.ipairs({ CHAIN.execGenv, CHAIN.execRenv }) do
			if R.rawget(lvl, lib) ~= nil and R.type(E[lib]) == "table" then R.rawset(lvl, lib, E[lib]) end
		end
	end
end
local SRC_ = __SOURCE
if not CFG.global_hooks then
	-- (on line 1: every line number of the script stays the same)
	local names = CHAIN.hookNames(SRC_)
	if #names > 0 then
		local vals, n = {}, #names
		for i, nm in R.ipairs(names) do vals[i] = R.rawget(CHAIN.H, nm) end
		-- (exec_env: the globals behind E are not in the script's chain; its own table is)
		local HT = CHAIN.execGenv and ENV or E
		R.rawset(HT, "__DEOBH", function()
			R.rawset(HT, "__DEOBH", nil)
			return R.unpack(vals, 1, n)
		end)
		SRC_ = "local " .. R.concat(names, ",") .. "=__DEOBH();" .. SRC_
	end
end
-- Round 56 (--cfg chunk_name=FlowAuth): the name the script was compiled under where it came
-- from (a loader that calls loadstring(text, "=FlowAuth")); scripts test their own chunk name
local chunk, cerr = R.loadstring(SRC_, "=" .. (R.type(CFG.chunk_name) == "string" and CFG.chunk_name or "Script"))
local status
if not chunk then
	status = "compile error: " .. R.tostring(cerr)
else
	if CFG.prelude then
		-- --cfg prelude=CODE: runs first (not traced); G = _G, genv = getgenv(),
		-- e.g. "rawset(G, 'webhook', 'x')" for scripts that read settings,
		-- "setprop(game, 'PlaceId', 1)" for properties of engine objects
		local pf = R.loadstring(CFG.prelude, "=prelude")
		R.setfenv(pf, { G = E._G, genv = GENV, rawset = R.rawset, shared = E.shared, game = E.game, env = E, rprint = R.print, raw = R, chain = CHAIN,
			setprop = function(p, k, v) INFO[p].props[k] = v end })
		pf()
		-- the prelude's own writes are setup, not script behaviour
		for t, shadow in R.next, CHAIN.genvShadow or {} do
			for k, v in R.next, t do shadow[k] = v end
		end
	end
	if CFG.plugin_rt then
		-- --cfg plugin_rt=CODE (set by a plugin, e.g. ironbrew1's capture.luau):
		-- harness-side code that runs before the script, gets the runtime's
		-- tables and may add CHAIN.endHooks (their output goes into the result block)
		local pf, perr = R.loadstring(CFG.plugin_rt, "=plugin_rt")
		if not pf then R.error("plugin runtime: " .. R.tostring(perr)) end
		pf({ E = E, CHAIN = CHAIN, R = R, CFG = CFG, isP = isP, INFO = INFO })
	end
	if CFG.main_direct then
		-- the main chunk runs on the harness thread: a top-level yield must not
		-- leave it (it would end the whole run)
		-- (a clone of the current table keeps Roblox's pairs() order, Round 27)
		local co = table.clone(E.coroutine)
		local yield = tramp(function(...)
			if coroutine.running() == CHAIN.mainThread then R.error(MAINYIELD, 0) end
			return coroutine.yield(...)
		end)
		CFUNCS[yield] = true
		CNAME[yield] = "yield"
		FNAME[yield] = "coroutine.yield"
		co.yield = yield
		E.coroutine = co
	end
	-- Roblox's libraries are frozen (Script42 checks isreadonly(math))
	for _, lib in { "string", "math", "table", "os", "debug", "buffer", "utf8", "task", "bit32", "coroutine", "vector" } do
		local t = R.rawget(E, lib)
		-- (an executor's debug table is its own, extended and not frozen: --cfg debug_unfrozen)
		if R.type(t) == "table" and not table.isfrozen(t) and not (lib == "debug" and CFG.debug_unfrozen) then table.freeze(t) end
	end
	if CFG.list_fake then
		-- research: which globals / library members are harness functions
		for k, v in R.pairs(E) do
			if R.type(v) == "function" and isHarness(v) then R.print("\0FAKEFN " .. R.tostring(k)) end
			if R.type(v) == "table" and not isP(v) then
				for k2, v2 in R.pairs(v) do
					if R.type(v2) == "function" and isHarness(v2) then R.print("\0FAKEFN " .. R.tostring(k) .. "." .. R.tostring(k2)) end
				end
			end
		end
	end
	if CFG.roblox_only then
		-- research: a plain Roblox state has none of the executor APIs
		for w in string.gmatch("Drawing makefolder clonefunction setrawmetatable hookmetamethod getexecutorname getrawmetatable isgameactive getrenv toclipboard newcclosure request isfunctionhooked cloneref isexecutorclosure hookfunction isfile isrbxactive setidentity ishooked makereadonly getnilinstances restorefunction setclipboard isreadonly getscriptclosure getconnections checkcaller setreadonly getinstances checkclosure firetouchinterest queueonteleport compareinstances delfile readfile base64_encode lz4decompress isfolder getthreadidentity setthreadidentity newlclosure getthreadcontext getidentity getcallingscript getgenv getsenv getscripts getrunningscripts getloadedmodules getreg base64_decode fireproximityprompt http_request queue_on_teleport islclosure getcustomasset gethui listfiles fireclickdetector writefile lz4compress appendfile getgc makewritable getnamecallmethod replaceclosure iscclosure identifyexecutor", "%S+") do
			-- (Round 26: also along the __index chain - the names live in
			-- the globals table behind getfenv()'s wrapper, so clearing
			-- only the wrapper left every executor API visible)
			local t, guard = ENV, 0
			while R.type(t) == "table" and guard < 8 do
				R.rawset(t, w, nil)
				local mt = R.getmetatable(t)
				t = R.type(mt) == "table" and R.rawget(mt, "__index") or nil
				guard += 1
			end
			R.rawset(E, w, nil)
		end
		CFG.nil_globals = true
	end
	if CFG.roblox_only and CFG.roblox_env ~= false then
		-- Round 27: a Roblox Script's getfenv() holds exactly _G, script and
		-- shared, and its metatable is locked (roblox_layout.txt)
		if R.rawget(ENV, "_G") == nil then R.rawset(ENV, "_G", E._G) end
		if R.rawget(ENV, "shared") == nil then R.rawset(ENV, "shared", E.shared) end
		local emt = R.getmetatable(ENV)
		if R.type(emt) == "table" and R.rawget(emt, "__metatable") == nil then
			R.rawset(emt, "__metatable", "The metatable is locked")
		end
	end
	R.setfenv(chunk, ENV)
	local handler = function(e)
		if e == LOOP or e == ABORT or e == TAMPER or e == MAINYIELD then return e end
		local diag = (CFG.buffer_diag or CFG.lenient_create) and CFG._create_diag
		local detail = diag and ("\n[buffer_diag] last suspicious " .. diag.label .. " call #" .. diag.call ..
			" received " .. diag.kind .. " size " .. diag.size .. "\n" .. diag.stack) or ""
		return R.tostring(e) .. detail .. "\n" .. debug.traceback()
	end
	-- Roblox runs scripts in their own thread; here that thread's globals are ENV
	local runner = coroutine.create(function()
		R.setfenv(0, ENV)
		if CFG.lua_pad then
			-- research (Round 32): N extra Lua frames below the main chunk
			-- (15.1's deep-recursion probe is keyed on the call depth left)
			local function pad(n)
				if n <= 0 then return R.xpcall(chunk, handler) end
				local r = table.pack(pad(n - 1))
				return R.unpack(r, 1, r.n)
			end
			return pad(R.tonumber(CFG.lua_pad) or 0)
		end
		return R.xpcall(chunk, handler)
	end)
	CHAIN.runner = runner
	local rs
	if CFG.main_direct then
		-- --cfg main_direct (set for Luraph 15.1): run the main chunk on the
		-- harness's own thread. Roblox resumes a script thread from C, one C
		-- call level shallower than a coroutine resumed from here; 15.1 nests
		-- coroutine.wrap 198 deep and needs that last level (its pcall must
		-- succeed). The harness never yields this thread (ABORT just errors),
		-- and a script's top-level coroutine.yield ends the main chunk.
		CHAIN.mainThread = coroutine.running()
		CHAIN.mainChunk = chunk
		R.setfenv(0, ENV)
		local res = table.pack(R.xpcall(chunk, handler))
		R.setfenv(0, REAL_G)
		CHAIN.mainThread = nil
		if not res[1] and res[2] == MAINYIELD then
			rs = { true, n = 1 }
			CHAIN.mainYielded = true
		else
			rs = table.pack(true, R.unpack(res, 1, res.n))
		end
	else
		rs = table.pack(coroutine.resume(runner))
	end
	if rs[1] and rs[2] == ABORT and coroutine.status(runner) == "suspended" then rs = { false, ABORT, n = 2 } end
	R.pcall(CHAIN.syncGenv)
	local runnerSuspended = not CFG.main_direct and coroutine.status(runner) == "suspended"
	if CFG.end_diag then
		-- research (--cfg end_diag=true, Round 31): how the main chunk ended
		R.print("\0ENDDIAG status=" .. coroutine.status(runner) .. " rs1=" .. R.tostring(rs[1]) .. " rs2=" .. R.tostring(rs[2])
			.. " deferred=" .. #DEFERRED .. "\n" .. R.tostring(debug.traceback(runner)) .. "\n" .. R.rep(" ", 4096))
	end
	local mainOk = rs[1] and rs[2] ~= false or (rs[1] and runnerSuspended) or CHAIN.mainYielded
	local r2 = coroutine.create(function()
		R.setfenv(0, ENV)
		if mainOk then runDeferred() end
		runHandlers()
	end)
	if CFG.phase_log then R.print("\0PHASE main-end " .. R.fmt("%.2f", R.clock() - START) .. " stmts=" .. stmtCount .. "\n" .. R.rep(" ", 4096)) end
	coroutine.resume(r2)
	if CFG.phase_log then R.print("\0PHASE handlers-end " .. R.fmt("%.2f", R.clock() - START) .. " stmts=" .. stmtCount .. "\n" .. R.rep(" ", 4096)) end
	local ok, err
	if not rs[1] then
		ok, err = false, rs[2]
	elseif runnerSuspended or CHAIN.mainYielded then
		ok, err = true, nil
	else
		ok, err = rs[2], rs[3]
	end
	popTo(1)
	if CFG.inline_probe and not ok and err ~= TAMPER and CHAIN.H.__OPDUMP then
		CFG.dump_last = CFG.dump_err or 3000
		CHAIN.H.__OPDUMP()
	end
	if ok then
		status = CHAIN.mainYielded and "finished (main thread yielded at top level; Roblox would resume it later)" or "finished"
	elseif err == LOOP then
		status = "stopped in an endless loop (truncated)"
	elseif err == ABORT then
		status = "aborted: " .. R.tostring(ABORT_REASON)
	elseif err == TAMPER then
		status = "Luraph anti-tamper triggered in the main thread (run stopped)"
	else
		status = "script error: " .. R.tostring(err)
		if CHAIN.lastGenvMiss and R.find(R.tostring(err), "attempt to index nil", 1, true) then
			CHAIN.genvMissFailed = CHAIN.lastGenvMiss
		end
	end
end

if CFG.phase_log then R.print("\0PHASE render-start " .. R.fmt("%.2f", R.clock() - START) .. " stmts=" .. stmtCount .. " status=" .. R.tostring(status) .. "\n" .. R.rep(" ", 4096)) end
-- Round 60: a script that ran the heap to its limit leaves it full of garbage; an allocation
-- failure does not collect, so the trace could not be written ("not enough memory" in render)
collectgarbage("collect")
-- Round 61 (maru.txt): the run status goes out before the trace, and a trace that cannot be
-- rendered (heap still full) no longer takes the prototype dump down with it
R.print("\0RUNSTATUS " .. R.tostring(status) .. "\n" .. R.rep(" ", 4096))
local body
do
	local rok, rres = R.pcall(render)
	if rok then
		body = rres
	else
		collectgarbage("collect")
		body = "-- run status: " .. R.tostring(status) .. "\n-- (the trace could not be rendered: " .. R.tostring(rres) .. ")\n"
	end
end
if CFG.phase_log and CHAIN.fidRenders then
	local n, tot, top = 0, 0, {}
	for fid, c in CHAIN.fidRenders do n += 1; tot += c; R.insert(top, { fid, c }) end
	table.sort(top, function(a, b) return a[2] > b[2] end)
	local t = {}
	for i = 1, math.min(10, #top) do t[i] = top[i][1] .. "x" .. top[i][2] .. "(" .. #FREC[R.tonumber(top[i][1])].block.lines .. ")" end
	R.print("\0PHASE fids=" .. n .. " renders=" .. tot .. " top=" .. R.concat(t, " "))
end
if CFG.phase_log then R.print("\0PHASE render-end " .. R.fmt("%.2f", R.clock() - START) .. "\n" .. R.rep(" ", 4096)) end
local header = {}
R.insert(header, "-- run status: " .. R.gsub(status, "\n", "\n--   "))
R.insert(header, R.fmt("-- %d statements recorded in %.2fs", stmtCount, R.clock() - START))
if #urls > 0 then
	R.insert(header, "-- HTTP was not contacted; response values are symbolic harness proxies")
	R.insert(header, "-- URLs requested:")
	for _, u in R.ipairs(urls) do R.insert(header, "--   " .. u) end
end
if #remotes > 0 then
	R.insert(header, "-- remotes fired/invoked:")
	for _, rp in R.ipairs(remotes) do R.insert(header, "--   " .. exprOf(rp)) end
end
if #unknownGlobals > 0 then
	R.insert(header, "-- non-standard globals touched: " .. R.concat(unknownGlobals, ", "))
end
if (CFG._create_recovery_count or 0) > 0 then
	local diag = CFG._create_diag
	R.insert(header, R.fmt("-- [create_recovery] substituted %d invalid create request(s) with empty values; last %s size %s at call %d",
		CFG._create_recovery_count, diag.label, diag.size, diag.call))
end

CFG.heartbeat = nil     -- nothing may land inside the output block
R.print("\0ENVLOG-BEGIN")
if CFG.buffer_fromstring_trace then
	local state = CFG._buffer_fromstring_state
	for _, item in R.ipairs(state.log) do
		R.print("\0FROMSTRING " .. R.tostring(item.call) .. "\t" .. item.kind .. "\t" ..
			(item.truncated and "1" or "0") .. "\t" .. R.tostring(item.input_bytes) .. "\t" ..
			R.hex(item.bytes) .. "\t" .. R.hex(item.stack))
	end
	local limits = state.limits
	R.print("\0FROMSTRING-SUMMARY calls=" .. R.tostring(state.calls) ..
		" saved=" .. R.tostring(#state.log) .. " omitted=" .. R.tostring(state.omitted) ..
		" bytes=" .. R.tostring(state.bytes) .. " max_calls=" .. R.tostring(limits.calls) ..
		" max_value_bytes=" .. R.tostring(limits.value_bytes) ..
		" max_total_bytes=" .. R.tostring(limits.total_bytes))
end
if R.rawget(CHAIN.H, "__TR") or R.rawget(E, "__TR") then
	-- research/optrace.py: ring of executed (loop, pc, op) entries
	local tr = R.rawget(CHAIN.H, "__TR") or R.rawget(E, "__TR")
	local N = tr.N
	-- an entry can be a table of raw values (probes that record registers):
	-- rendered here, so the probe itself needs no calls
	local LIBN = {}
	for _, ln in R.ipairs({ "string", "table", "math", "bit32", "buffer", "utf8", "vector", "coroutine", "debug" }) do
		local lib = R.rawget(E, ln)
		if R.type(lib) == "table" then
			for k, f in R.pairs(lib) do
				if R.type(f) == "function" then LIBN[f] = ln .. "." .. R.tostring(k) end
			end
		end
	end
	local function desc(v)
		local t = R.type(v)
		if t == "function" and LIBN[v] then return "fn:" .. LIBN[v] end
		if t == "string" then return R.fmt("%q", R.sub(v, 1, 60)) .. (#v > 60 and ("..#" .. #v) or "") end
		if t == "function" then return "fn:" .. R.tostring(FNAME[v] or CNAME[v] or v) end
		if isP(v) then return "P:" .. R.tostring(INFO[v].name or INFO[v].hint or INFO[v].text) end
		if t == "table" then return "tbl#" .. R.tostring(#v) end
		if t == "buffer" then return "buf#" .. R.tostring(buffer.len(v)) end
		return R.tostring(v)
	end
	for i = R.max(1, tr.total - N + 1), tr.total do
		local e = tr[(i - 1) % N + 1]
		if R.type(e) == "table" then
			local parts = {}
			for j = 1, (e.n or #e) do parts[j] = desc(e[j]) end
			e = R.concat(parts, " | ")
		end
		R.print("\0TR " .. R.tostring(e))
	end
end
if TRIGGER then R.print("\0TRIGGER " .. TRIGGER) end
if CHAIN.genvMissFailed then R.print("\0GENVMISS " .. CHAIN.genvMissFailed) end
for _, line in R.ipairs(P2D_LOG) do R.print("\0P2D " .. line) end
if P2D_MISS then R.print("\0P2DMISS") end
for _, line in R.ipairs(CHAIN.dtLog or {}) do R.print("\0DT " .. line) end
for _, line in R.ipairs(CHAIN.pertLog or {}) do R.print("\0PERT " .. line) end
for _, line in R.ipairs(CHAIN.byteLog or {}) do R.print("\0BYTELOG " .. line) end
if CFG.depth_log then
	for label, mx in R.pairs(CHAIN.depthMax) do R.print("\0DEPTH " .. label .. "	" .. R.tostring(mx) .. "	" .. R.tostring(CHAIN.depthCalls[label])) end
end
for _, hook in R.ipairs(CHAIN.endHooks or {}) do
	local ok, text = R.pcall(hook)
	R.print(ok and text or ("\0HOOKERR " .. R.tostring(text)))
end
if CFG.devirt then
	local ok, js = R.pcall(CHAIN.dumpProtos)
	local fs = CHAIN.forceStats
	if fs then
		R.print(R.fmt("\0FORCE calls=%d decoded=%d in %.1fs, %d buffer patches", fs.calls, fs.got,
			R.clock() - fs.t0, fs.bufs or 0))
	end
	if (CHAIN.unscrambled or 0) > 0 then R.print("\0UNSCRAMBLED " .. CHAIN.unscrambled) end
	R.print("\0PROTOS " .. (ok and js or ("error: " .. R.tostring(js))))
end
for _, key in R.ipairs(NEWCHUNKS) do
	R.print("\0CHUNK " .. key)
	R.print(NEWCHUNKS[key])
end
R.print(R.concat(header, "\n"))
R.print("")
R.print(body)
if CFG.dump_strings then
	R.print("\0ENVLOG-STRINGS")
	local seen = {}
	for _, s in collected do
		if not seen[s] then
			seen[s] = true
			R.print(quote(s))
		end
	end
end
R.print("\0ENVLOG-END")
if CFG.serve then R.print(SERVE_PAD) end
if NATIVE then
	for _, p in R.pairs(BYID) do
		local r = REALV[p]
		if r ~= nil and R.typeof(r) == "Instance" then R.pcall(r.Destroy, r) end
	end
	return R.concat(OUTBUF, "\n")
end
end
-- --cfg serve (deob.py HarnessServer): a long-lived harness for the constant
-- rounds. The file is require()d from luau.exe's REPL, which reads requests
-- from stdin: it returns CHAIN.serve; `__S("", "", "start")` runs the script
-- once, later calls only repeat the dump for new force_req/force_buf. stdout to a
-- pipe is block-buffered and Luau cannot flush it: SERVE_PAD fills the buffer.
if CFG.serve then
	SERVE_PAD = R.rep(" ", 16384)
	CHAIN.serve = function(req, buf, mode)
		if mode == "start" then
			-- the run itself, from a REPL statement of its own: inside require()
			-- (a C function) the script would start a few C calls deeper than
			-- in a plain run, and a coroutine inherits that depth (Script42
			-- nests 197 coroutine.wrap calls, which then hit "C stack overflow")
			runMain()
			return
		end
		if mode == "fetch" then
			R.print("\0ENVLOG-BEGIN")
			local ok, js = R.pcall(function() return CHAIN.fetch(req, buf) end)
			R.print("\0FETCH " .. (ok and js or ("error: " .. R.tostring(js))))
			R.print("\0ENVLOG-END")
			R.print(SERVE_PAD)
			return
		end
		if CHAIN.fetchEnd then
			CHAIN.fetchEnd()
			CHAIN.fetchEnd = nil
		end
		CHAIN.fetch = nil
		CFG.force_req, CFG.force_buf = req, buf
		R.print("\0ENVLOG-BEGIN")
		local ok, js = R.pcall(CHAIN.dumpProtos)
		local fs = CHAIN.forceStats
		if fs then
			R.print(R.fmt("\0FORCE calls=%d decoded=%d in %.1fs, %d buffer patches", fs.calls, fs.got,
				R.clock() - fs.t0, fs.bufs or 0))
		end
		R.print("\0PROTOS " .. (ok and js or ("error: " .. R.tostring(js))))
		R.print("\0ENVLOG-END")
		R.print(SERVE_PAD)
	end
	return CHAIN.serve
end
return runMain()
