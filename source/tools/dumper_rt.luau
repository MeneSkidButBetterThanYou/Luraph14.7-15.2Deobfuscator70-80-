-- deob dumper runtime (tools/make_dumper.py). Minified onto line 1 of the
-- dump build, so every line number of the protected script stays the same.
-- No globals are created: the capture tables are locals of the main chunk
-- (upvalues of the instrumented VM code). Ported from envlog.luau (__PA
-- capture, CHAIN.unscramble, CHAIN.dumpProtos) without any of its fakes.
-- __CFG__ / __INST__ / __GLOBALS__ are filled in by make_dumper.py.
-- NOTE: this file is minified token by token: no long strings, no newlines in
-- strings, every statement must be valid when joined with spaces.
local __PID, __ENT, __SKIPP, __PF, __PM, __PLAST, __PA, __PK, __SPIN, __LS = (function(CFG, INST, GL)
	local R = {
		type = type, typeof = typeof, tostring = tostring, tonumber = tonumber,
		next = next, ipairs = ipairs, select = select, rawget = rawget, rawset = rawset,
		setmetatable = setmetatable, getmetatable = getmetatable, pcall = pcall, error = error,
		print = print, warn = warn, clock = os.clock, insert = table.insert, concat = table.concat,
		fmt = string.format, gsub = string.gsub, match = string.match, sub = string.sub,
		byte = string.byte, char = string.char, find = string.find, gmatch = string.gmatch, rep = string.rep,
		floor = math.floor, huge = math.huge, max = math.max, unpack = table.unpack, pack = table.pack,
		loadstring = loadstring, gcinfo = gcinfo, buffer = buffer, task = task, delay = delay,
		writefile = writefile, setclipboard = setclipboard or toclipboard, getfenv = getfenv,
		getgenv = getgenv, getrenv = getrenv, sort = table.sort, xpcall = xpcall, traceback = debug.traceback,
	}
	if CFG.sink == "test" then
		-- offline tests (tools/run_dumper_offline.py): the harness's real
		-- builtins instead of the fake ones the script sees (its proxies
		-- pretend to be numbers/strings to type())
		local g = R.getgenv and R.getgenv()
		local raw = R.type(g) == "table" and R.rawget(g, "__DEOB_TEST_RAW")
		if R.type(raw) == "table" then
			for k, v in R.next, raw do
				if R[k] ~= nil and k ~= "print" and k ~= "loadstring" and k ~= "getfenv" and k ~= "pcall" and k ~= "xpcall" then R[k] = v end
			end
		end
	end
	local buffer = R.buffer
	local PID, ENT, SKIPP, PLAST = { n = 0 }, { n = 0 }, {}, {}
	local PF = R.setmetatable({}, { __mode = "k" })
	local PM = R.setmetatable({}, { __mode = "k" })
	local PA = { n = 0 }
	local PK = {}
	local ABORT = R.setmetatable({}, { __tostring = function() return "deob dumper: decode aborted" end })
	local ST = { decodeUntil = nil, decodeMem = nil, t0 = R.clock(), chunks = {}, inst = {}, nchunks = 0, notes = {} }
	-- spin hook (patch_spin): a cheap counter in the VM dispatch loops. Used
	-- only to stop a constant decode that runs away (garbage operand).
	local SPIN = { n = 0, step = CFG.spin_step or 1048576,
		-- Round 24 execution trace (cfg exec_hash=true): block hashes of (pc, array length)
		-- every exec_hash_block iterations and an exact window from exec_seq_from (exec_seq_n entries)
		xn = 0, xh = 0, xm = 0, xs = {}, xw = {}, rw = {}, xb = CFG.exec_hash_block or 1000,
		ex = {}, sx = {},	-- Round 46 (cfg exec_pcs=true): executed pcs / successors per opcode array
		xf = CFG.exec_seq_from or 0, xN = CFG.exec_seq_n or 0,
		-- Round 34g (cfg exec_stop=N): every VM thread raises once N dispatch iterations have
		-- run, so a comparison run ends behind the stretch that is compared and the script's
		-- application code never starts
		xstop = CFG.exec_stop or 1e300, xe = R.error, xerr = "deob dumper: stopped (exec_stop)" }
	SPIN.f = function()
		SPIN.n = 0
		if ST.decodeUntil then
			if R.clock() > ST.decodeUntil then R.error(ABORT, 0) end
			if ST.decodeMem and R.gcinfo() > ST.decodeMem then R.error(ABORT, 0) end
		end
	end
	local function note(s)
		R.insert(ST.notes, s)
	end
	local function say(s)
		if CFG.verbose ~= false then R.pcall(R.print, "[deob dumper] " .. s .. R.fmt(" (t=%.1fs)", R.clock() - ST.t0)) end
	end
	-- loadstring'd Luraph chunks: known ones (INST, from an earlier dump or the
	-- offline discovery run) run instrumented; unknown big ones are recorded
	local function srcKey(src)
		local h = 0
		for i = 1, #src, 4096 do
			local bytes = { R.byte(src, i, math.min(i + 4095, #src)) }
			for _, b in bytes do h = (h * 31 + b) % 2147483648 end
		end
		return #src .. "_" .. h
	end
	local LS = R.loadstring
	if CFG.chunks ~= false and R.type(LS) == "function" then
		LS = function(src, ...)
			if R.type(src) == "string" and #src > 20000 then
				local key = srcKey(src)
				local inst = INST[key]
				if inst then
					local mk = R.loadstring(inst, ...)
					if mk then
						ST.chunks[key] = src
						ST.inst[key] = true
						return mk(__RT_TUPLE__)
					end
					note("instrumented chunk " .. key .. " did not compile")
				elseif not ST.chunks[key] and R.find(src, "setmetatable", 1, true) and ST.nchunks < (CFG.max_chunks or 8) then
					ST.chunks[key] = src
					ST.nchunks += 1
				end
			end
			return R.loadstring(src, ...)
		end
	end
	-- copy of each proto's number arrays when its first closure is made (the
	-- script's own LPH_CRASH() scrambles them; the dump puts them back)
	local orig = R.setmetatable({}, { __mode = "k" })
	local nested = R.setmetatable({}, { __mode = "k" })
	local lazyKeys = R.setmetatable({}, { __mode = "k" })
	local holders = R.setmetatable({}, { __mode = "k" })
	local lazyLate = R.setmetatable({}, { __mode = "k" })
	local function numCopy(arr)
		local c, n = {}, 0
		for i, x in R.next, arr do
			if R.type(x) == "number" then c[i] = x; n += 1 end
		end
		return n > 0 and c or nil
	end
	local function snapNested(proto, w)
		if nested[w] == nil then
			if R.typeof(w) == "buffer" then
				local b = buffer.create(buffer.len(w))
				buffer.copy(b, 0, w)
				nested[w] = b
			else
				nested[w] = numCopy(w) or false
			end
		end
		return nested[w]
	end
	R.setmetatable(PA, { __newindex = function(t, proto, v)
		R.rawset(t, proto, v)
		if R.type(proto) ~= "table" then return end
		local copy = {}
		for key, arr in R.next, proto do
			if R.type(arr) == "table" and arr ~= proto and not copy[arr] then
				local c = numCopy(arr)
				if R.getmetatable(arr) ~= nil and lazyKeys[arr] == nil then
					local keys = {}
					for k in R.next, arr do keys[k] = true end
					lazyKeys[arr] = keys
					c = c or {}
				end
				if c then
					copy[arr] = c
				elseif R.getmetatable(arr) == nil then
					for _, w in R.next, arr do
						if (R.type(w) == "table" and w ~= proto and w ~= arr and R.getmetatable(w) == nil)
							or R.typeof(w) == "buffer" then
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
	end })
	local function restore(copy)
		for arr, c in R.next, copy do
			local keys = lazyKeys[arr]
			if keys and not lazyLate[arr] then
				local late = {}
				for k in R.next, arr do
					if not keys[k] then late[k] = true end
				end
				lazyLate[arr] = late
			end
			for i, x in R.next, c do R.rawset(arr, i, x) end
		end
	end
	local function unscramble()
		local fixed = 0
		local done, ran, size = {}, {}, {}
		for proto, copy in R.next, orig do
			local arrays, all = 0, true
			size[proto] = 0
			for arr, c in R.next, copy do
				if not lazyKeys[arr] then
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
					if same > 0 and (same > n * 0.1 or huge < (n - same) * 0.8) then all = false end
				end
			end
			if all and arrays >= 2 then
				restore(copy)
				fixed += 1
				done[proto] = true
			end
		end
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
					if R.typeof(w) == "buffer" and snap then
						changed = buffer.tostring(w) ~= buffer.tostring(snap)
					elseif R.type(w) == "table" and snap then
						for i, x in R.next, snap do
							if R.rawget(w, i) ~= x then changed = true break end
						end
					end
					if changed and whole then
						if R.typeof(w) == "buffer" then
							buffer.copy(w, 0, snap)
						else
							for i, x in R.next, snap do R.rawset(w, i, x) end
						end
					elseif changed then
						local pristine
						if R.typeof(w) == "buffer" then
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
	-- cooperative yields while dumping (Studio's script timeout; a frozen client)
	local lastYield = R.clock()
	local function maybeYield()
		local ms = CFG.yield_ms or 250
		if ms > 0 and R.clock() - lastYield > ms / 1000 and R.task and R.task.wait then
			R.pcall(R.task.wait)
			lastYield = R.clock()
		end
	end
	local HEXD = {}
	for i = 0, 255 do HEXD[R.char(i)] = R.fmt("%02x", i) end
	local function hex(s)
		return (R.gsub(s, ".", HEXD))
	end
	local function unhex(s)
		return (R.gsub(s, "%x%x", function(h) return R.char(R.tonumber(h, 16)) end))
	end
	-- an expression for an engine value (Instance path, datatype constructor)
	local function exprOf(v)
		local ty = R.typeof(v)
		if ty == "Instance" then
			local parts = {}
			local cur = v
			while cur ~= nil and R.typeof(cur) == "Instance" do
				local par = cur.Parent
				if par == nil then
					if cur == game then R.insert(parts, 1, "game") else R.insert(parts, 1, "nil --[[" .. cur.ClassName .. "]]") end
					break
				end
				if par == game then
					R.insert(parts, 1, ":GetService(" .. R.fmt("%q", cur.ClassName) .. ")")
				elseif R.match(cur.Name, "^[%a_][%w_]*$") then
					R.insert(parts, 1, "." .. cur.Name)
				else
					R.insert(parts, 1, "[" .. R.fmt("%q", cur.Name) .. "]")
				end
				cur = par
			end
			return R.concat(parts)
		elseif ty == "EnumItem" or ty == "Enum" or ty == "Enums" then
			return R.tostring(v)
		elseif ty == "BrickColor" then
			return "BrickColor.new(" .. R.fmt("%q", R.tostring(v)) .. ")"
		elseif ty == "Vector3" or ty == "Vector2" or ty == "Color3" or ty == "CFrame" or ty == "UDim" or ty == "UDim2"
			or ty == "Vector3int16" or ty == "Vector2int16" or ty == "NumberRange" then
			return ty .. ".new(" .. R.gsub(R.tostring(v), "[{}]", "") .. ")"
		end
		return R.tostring(v)
	end
	local LIBS = { "string", "table", "math", "bit32", "buffer", "coroutine", "utf8", "os", "debug", "task", "vector" }
	local function dumpProtos(extraReq)
		local fname, stop = {}, {}
		for k, v in R.next, GL.fns do
			if R.type(v) == "function" then fname[v] = fname[v] or k end
		end
		for _, lib in R.ipairs(LIBS) do
			local t = GL.libs[lib]
			if R.type(t) == "table" then
				stop[t] = lib
				for k, v in R.next, t do
					if R.type(v) == "function" then fname[v] = fname[v] or (lib .. "." .. R.tostring(k)) end
				end
			end
		end
		for name, t in R.next, GL.dts do
			if R.type(t) == "table" then
				for k, v in R.next, t do
					if R.type(v) == "function" and R.type(k) == "string" then fname[v] = fname[v] or (name .. "." .. k) end
				end
			end
		end
		-- the script's environment (Luraph's VM keeps it in its tables)
		if R.getfenv then
			R.pcall(function() stop[R.getfenv(0)] = "ENV" end)
			R.pcall(function() stop[R.getfenv(2)] = "ENV" end)
		end
		R.pcall(function() if R.getgenv then stop[R.getgenv()] = "ENV" end end)
		R.pcall(function() if R.getrenv then stop[R.getrenv()] = "ENV" end end)
		if R.type(GL.G) == "table" then stop[GL.G] = "ENV" end
		say("dumping " .. R.tostring(PA.n or 0) .. " functions captured so far...")
		local unscrambled = unscramble()
		local ids, queue, fids = {}, {}, {}
		local nfid = 0
		local function num(x)
			if x ~= x then return '{"num":"nan"}' end
			if x == R.huge then return '{"num":"inf"}' end
			if x == -R.huge then return '{"num":"-inf"}' end
			if x == 0 and 1 / x < 0 then return '{"num":"-0"}' end
			if x == R.floor(x) and x > -2 ^ 53 and x < 2 ^ 53 then return R.fmt("%d", x) end
			return R.fmt("%.17g", x)
		end
		local enc
		enc = function(v)
			local t = R.type(v)
			if v == nil then return "null"
			elseif t == "boolean" then return v and "true" or "false"
			elseif t == "number" then return num(v)
			elseif t == "string" then return '{"s":"' .. hex(v) .. '"}'
			elseif t == "function" then
				if fname[v] then return '{"f":"' .. fname[v] .. '"}' end
				if not fids[v] then nfid += 1; fids[v] = nfid end
				local pf = R.rawget(PF, v)
				if R.type(pf) == "table" then return '{"lf":' .. fids[v] .. ',"pf":' .. enc(pf) .. '}' end
				local pm = R.rawget(PM, v)
				if R.type(pm) == "table" then return '{"lf":' .. fids[v] .. ',"pm":' .. enc(pm) .. '}' end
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
			local ok, src = R.pcall(exprOf, v)
			if not ok or R.type(src) ~= "string" then ok, src = R.pcall(R.tostring, v) end
			return '{"u":"' .. R.typeof(v) .. '","src":"' .. (ok and R.type(src) == "string" and hex(src) or "") .. '"}'
		end
		local forced = {}
		local fstats = { calls = 0, got = 0, oracle = 0, ofail = 0 }
		local byseq = {}
		for proto, cap in R.next, PA do
			if R.type(cap) == "table" and cap.__seq then
				byseq[cap.__seq] = R.setmetatable({ self = proto }, { __index = cap })
			end
		end
		local reqs = CFG.force_req
		if R.type(extraReq) == "string" then reqs = (reqs and (reqs .. ";") or "") .. extraReq end
		local decoding = R.type(reqs) == "string" or CFG.oracle == true
		-- snapshot of everything reachable from the protos (decoding runs
		-- Luraph's own code, which decrypts shared VM state in place)
		local snapTabs, snapBufs = {}, {}
		local lazyList = {}
		if decoding then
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
				if qi % 512 == 0 then maybeYield() end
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
					if R.getmetatable(t) ~= nil then R.insert(lazyList, t) end
				end
			end
		end
		local function applyBufs(bufs)
			local bufRestore = {}
			if R.type(bufs) ~= "string" then return bufRestore end
			for spec in R.gmatch(bufs, "[^;]+") do
				local head = R.match(spec, "^[^/]+")
				local v, si = nil, 0
				for st in R.gmatch(head, "[^,]+") do
					local k = R.tonumber(st) or st
					si += 1
					if si == 1 then v = byseq[k]
					elseif si == 2 and R.type(v) == "table" then v = v[k]
					elseif R.type(v) == "table" then v = R.rawget(v, k)
					else v = nil end
				end
				if R.type(v) == "table" then
					for k, val in R.gmatch(spec, "/=(%-?%d+):([^/]+)") do
						k = R.tonumber(k)
						R.insert(bufRestore, { v, k, R.rawget(v, k), true })
						R.rawset(v, k, R.tonumber(val))
					end
				elseif R.typeof(v) == "buffer" then
					for off, hx in R.gmatch(spec, "/(%d+):(%x+)") do
						off = R.tonumber(off)
						local n = #hx // 2
						if off + n <= buffer.len(v) then
							R.insert(bufRestore, { v, off, buffer.readstring(v, off, n) })
							for j = 0, n - 1 do
								buffer.writeu8(v, off + j, R.tonumber(R.sub(hx, 2 * j + 1, 2 * j + 2), 16))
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
		local function decodeStart(f, ...)
			ST.decodeUntil = R.clock() + (CFG.decode_limit or 2)
			ST.decodeMem = R.gcinfo() + (CFG.decode_mem_mb or 256) * 1024
			SPIN.step = CFG.decode_spin_step or 65536
			return f(...)
		end
		local function decodeGuard(ok, ...)
			ST.decodeUntil = nil
			ST.decodeMem = nil
			SPIN.step = CFG.spin_step or 1048576
			local y = ...
			local limit = (CFG.decode_max_kb or 4096) * 1024
			if ok and (R.type(y) == "string" and #y > limit or R.typeof(y) == "buffer" and buffer.len(y) > limit) then
				ok = false
			end
			if not ok then
				if CFG.decode_debug and (ST.dbg or 0) < 5 then
					ST.dbg = (ST.dbg or 0) + 1
					note("decode error: " .. R.tostring(y))
				end
				return false, "decode failed"
			end
			return ok, ...
		end
		local function slot(v, k) return v[k] end
		local function decodeSlot(v, k)
			maybeYield()
			return decodeGuard(R.pcall(decodeStart, slot, v, k))
		end
		-- decode lazy slot k of table v as if its operand (v[0][k]) were ov
		local function decodeAt(v, k, ov)
			local k0 = R.rawget(v, 0)
			-- (second 15.1 layout: the operand array is t[-2], t[-1] the decoder cache)
			if R.type(k0) ~= "table" then k0 = R.rawget(v, -2) end
			local old = R.rawget(v, k)
			local saved
			if R.type(k0) == "table" then
				saved = R.rawget(k0, k)
				R.rawset(k0, k, ov)
			end
			R.rawset(v, k, nil)
			local ok, y = decodeSlot(v, k)
			R.rawset(v, k, old)
			if R.type(k0) == "table" then R.rawset(k0, k, saved) end
			return ok, y
		end
		local overs = {}
		local function decodePath(path, derivedCache)
			local steps, ovs, toks = {}, {}, {}
			for st in R.gmatch(path, "[^,]+") do
				R.insert(toks, st)
				local a, ov = R.match(st, "^(%-?%d+)@(%-?[%d%.e]+)$")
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
					fstats.calls += 1
					derived = true
					local ok, y = decodeAt(v, k, ovs[si])
					if ok then x = y end
					derivedCache[prefix] = x == nil and false or x
				else
					x = R.rawget(v, k)
					if x == nil and not derived and forced[v] then x = forced[v][k] end
					if x == nil then
						fstats.calls += 1
						local ok, y = decodeSlot(v, k)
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
		local function callPath(path, derivedCache)
			local pp, as = R.match(path, "^!([^!]*)!(.*)$")
			local proto = pp and decodePath((R.gsub(pp, "~", ",")), derivedCache)
			local f = R.type(proto) == "table" and R.rawget(PK, proto)
			if R.type(f) ~= "function" then return nil end
			local args, n, frame = {}, 0, nil
			for a in R.gmatch(as, "[^/]+") do
				n += 1
				local c, rest = R.sub(a, 1, 1), R.sub(a, 2)
				if c == "n" then args[n] = R.tonumber(rest)
				elseif c == "s" then args[n] = unhex(rest)
				elseif c == "t" then args[n] = true
				elseif c == "f" then args[n] = false
				elseif c == "F" then frame = frame or {}; args[n] = frame
				end
			end
			if not frame then return nil end
			fstats.calls += 1
			maybeYield()
			local res = R.pack(decodeGuard(R.pcall(decodeStart, f, R.unpack(args, 1, n))))
			if not res[1] or res.n > 1 then return nil end
			local out = {}
			for k, v in R.next, frame do
				local t = R.type(v)
				if R.type(k) == "number" and (t == "string" or t == "number" or t == "boolean") then out[k] = v end
			end
			fstats.got += 1
			return out
		end
		local overVals = {}
		if R.type(reqs) == "string" then
			local derivedCache = {}
			for path in R.gmatch(reqs, "[^;]+") do
				local ok, v, derived
				if R.sub(path, 1, 1) == "!" then
					ok, v = R.pcall(callPath, path, derivedCache)
					derived = true
				else
					ok, v, derived = R.pcall(decodePath, path, derivedCache)
				end
				if ok and derived then R.insert(overVals, { path, v }) end
			end
		end
		-- the oracle: Luraph's lazy constant decoder (the __index metamethod
		-- shared by the constant tables of one VM) depends on the operand it
		-- decodes from. Decode every operand value 0..N once per decoder, so
		-- the offline lifter has the constants of code that never ran (the
		-- live harness answers these on request; a real-Roblox dump cannot).
		local oracle = {}
		if CFG.oracle == true then
			local byDec, decOrder = {}, {}
			for _, t in R.ipairs(lazyList) do
				local mt = R.getmetatable(t)
				local f = R.type(mt) == "table" and R.rawget(mt, "__index") or nil
				local k0 = R.rawget(t, 0)
				if R.type(f) == "function" and R.type(k0) == "table" then
					local d = byDec[f]
					if not d then
						d = { f = f, tabs = {}, maxv = -1 }
						byDec[f] = d
						R.insert(decOrder, d)
					end
					R.insert(d.tabs, t)
					local cap = CFG.oracle_cap or 65535
					for _, x in R.next, k0 do
						if R.type(x) == "number" and x == R.floor(x) and x >= 0 and x <= cap and x > d.maxv then d.maxv = x end
					end
				end
			end
			local t0 = R.clock()
			local budget = CFG.oracle_seconds or 120
			for _, d in R.ipairs(decOrder) do
				-- a representative slot: a table of this decoder and a key whose operand is a number
				local rep, rk = nil, nil
				for _, t in R.ipairs(d.tabs) do
					local k0 = R.rawget(t, 0)
					for k, x in R.next, k0 do
						if R.type(k) == "number" and R.type(x) == "number" and k >= 1 then rep, rk = t, k break end
					end
					if rep then break end
				end
				local maxv = d.maxv
				if CFG.oracle_max and maxv > CFG.oracle_max then maxv = CFG.oracle_max end
				local vals = {}
				local fails = 0
				if rep then
					for v = CFG.oracle_min or 0, maxv do
						if R.clock() - t0 > budget then note("oracle time budget reached at v=" .. v) break end
						local ok, y = decodeAt(rep, rk, v)
						if ok and y ~= nil then
							vals[v] = y
							fstats.oracle += 1
							fails = 0
						else
							fstats.ofail += 1
							fails += 1
						end
					end
				end
				R.insert(oracle, { d.f, vals })
			end
			fstats.oracle_s = R.clock() - t0
		end
		revertBufs(bufRestore)
		for t, copy in R.next, snapTabs do
			R.pcall(function()
				local extra = {}
				for k in R.next, t do
					if copy[k] == nil then R.insert(extra, k) end
				end
				for _, k in R.ipairs(extra) do R.rawset(t, k, nil) end
				for k, v in R.next, copy do R.rawset(t, k, v) end
			end)
		end
		for b, s in R.next, snapBufs do buffer.writestring(b, 0, s) end
		for t, kv in R.next, forced do
			for k, v in R.next, kv do R.rawset(t, k, v) end
		end
		-- serialize
		local protos = {}
		for proto, cap in R.next, PA do
			if R.type(proto) == "table" then
				local pid = PID[proto]
				local fields = {}
				for k, v in R.next, cap do
					R.insert(fields, '"' .. R.tostring(k) .. '":' .. enc(v))
				end
				local self = enc(proto)
				maybeYield()
				R.insert(protos, '"' .. (pid and R.tostring(pid) or ("t" .. ids[proto])) .. '":{"self":' .. self .. "," .. R.concat(fields, ",") .. "}")
			end
		end
		local function mtIndex(t)
			local mt = R.getmetatable(t)
			local f = R.type(mt) == "table" and R.rawget(mt, "__index") or nil
			return R.type(f) == "function" and enc(f) or "null"
		end
		for _, o in R.ipairs(overVals) do
			R.insert(overs, '["' .. o[1] .. '",' .. (o[2] ~= nil and enc(o[2]) or "null") .. "]")
		end
		local oparts = {}
		for _, o in R.ipairs(oracle) do
			local e = {}
			local keys = {}
			for v in R.next, o[2] do R.insert(keys, v) end
			R.sort(keys)
			for _, v in R.ipairs(keys) do R.insert(e, "[" .. num(v) .. "," .. enc(o[2][v]) .. "]") end
			R.insert(oparts, '{"dec":' .. enc(o[1]) .. ',"vals":[' .. R.concat(e, ",") .. "]}")
		end
		local function tableJson(i, t)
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
			local lateKeys = lazyLate[t]
			local late = ""
			if lateKeys then
				local e = {}
				for k in R.next, lateKeys do R.insert(e, enc(k)) end
				late = ',"late":[' .. R.concat(e, ",") .. "]"
			end
			return '"' .. i .. '":{"arr":[' .. R.concat(parts, ",") .. '],"kv":[' .. R.concat(kv, ",") .. "]" .. late
				.. (R.getmetatable(t) ~= nil and (',"mt":true,"mtf":' .. mtIndex(t) .. "}") or "}")
		end
		-- Round 71: encode the root chunk's entry varargs (the `(...)` it is called with =
		-- the entry registers) BEFORE draining the table queue, so the tables they reference
		-- get serialized too. Previously this ran AFTER the drain, so those tables got ids but
		-- no contents (r5 stayed nil). enc() queues any new tables; the drain below writes them.
		local entryJson = "null"
		if ENT.e ~= nil then
			local ev = {}
			for j = 1, #ENT.e do R.insert(ev, enc(ENT.e[j])) end
			entryJson = '{"pid":1,"varargs":[' .. R.concat(ev, ",") .. "]}"
		end
		say("writing " .. #queue .. " tables...")
		local tabs = {}
		local i = 1
		while i <= #queue do
			tabs[i] = tableJson(i, queue[i])
			i += 1
			if i % 256 == 0 then maybeYield() end
		end
		local pidmap = {}
		for proto, pid in R.next, PID do
			if R.type(proto) == "table" and ids[proto] then R.insert(pidmap, '"' .. ids[proto] .. '":' .. pid) end
		end
		local chunks = {}
		for key, src in R.next, ST.chunks do
			if R.type(src) == "string" then R.insert(chunks, '"' .. key .. '":"' .. hex(src) .. '"') end
		end
		local inst = {}
		for key in R.next, ST.inst do R.insert(inst, '"' .. key .. '"') end
		local notes = {}
		for _, s in R.ipairs(ST.notes) do R.insert(notes, '{"s":"' .. hex(s) .. '"}') end
		local meta = '{"format":"deob-dumper-v1","build":"' .. (CFG.build or "") .. '","seconds":' .. num(R.clock() - ST.t0)
			.. ',"protos":' .. num(PA.n or 0) .. ',"unscrambled":' .. num(unscrambled)
			.. ',"decode_calls":' .. num(fstats.calls) .. ',"decoded":' .. num(fstats.got)
			.. ',"oracle_values":' .. num(fstats.oracle) .. ',"oracle_failed":' .. num(fstats.ofail)
			.. ',"oracle_seconds":' .. num(fstats.oracle_s or 0)
			.. ',"force_req":' .. enc(CFG.force_req or "") .. ',"ent_n":' .. num(ENT.n or 0) .. ',"ent_ring":[' .. (function() local e = {} for j = R.max(1, ENT.n - 63), ENT.n do R.insert(e, num(ENT[j % 64] or 0)) end return R.concat(e, ",") end)() .. ']' .. ',"executor":' .. enc(GL.executor) .. ',"notes":[' .. R.concat(notes, ",") .. ']}'
		local xhl, xwl = {}, {}
		-- Round 33: DEOB_DUMP_WATCH rows, cells as "type:value" like the offline reg_watch
		local rwl = {}
		for i, row in R.ipairs(SPIN.rw or {}) do
			local cells = {}
			for j = 1, row.n or #row do
				local v = row[j]
				local tv = R.type(v)
				cells[j] = enc(tv == "string" and ("s:" .. v) or (tv .. ":" .. R.tostring(v)))
			end
			rwl[i] = "[" .. R.concat(cells, ",") .. "]"
		end
		for i, h in R.ipairs(SPIN.xs or {}) do xhl[i] = num(h) end
		for i, e in R.ipairs(SPIN.xw or {}) do
			xwl[i] = "[" .. num(e[1]) .. "," .. num(e[2]) .. "," .. (R.type(e[3]) == "number" and num(e[3]) or "-1") .. "," .. num(e[4]) .. "]"
		end
		-- Round 46: executed pcs and successors, by the id the opcode array has in this dump
		local exl, sxl = {}, {}
		for arr, set in R.next, SPIN.ex do
			if R.type(arr) == "table" and ids[arr] and R.type(set) == "table" then
				local pcs = {}
				for pc in R.next, set do
					if R.type(pc) == "number" then R.insert(pcs, num(pc)) end
				end
				if #pcs > 0 then R.insert(exl, '"' .. ids[arr] .. '":[' .. R.concat(pcs, ",") .. "]") end
			end
		end
		for arr, m in R.next, SPIN.sx do
			if R.type(arr) == "table" and ids[arr] and R.type(m) == "table" then
				local ps = {}
				for pc, nx in R.next, m do
					if R.type(pc) == "number" and R.type(nx) == "number" then
						R.insert(ps, num(pc))
						R.insert(ps, num(nx))
					end
				end
				if #ps > 0 then R.insert(sxl, '"' .. ids[arr] .. '":[' .. R.concat(ps, ",") .. "]") end
			end
		end
		-- Round 69/71: entry varargs computed above (before the table drain) as entryJson.
		return '{"root_callee":null,"dumper":' .. meta .. ',"entry":' .. entryJson .. ',"overrides":[' .. R.concat(overs, ",") .. '],"oracle":[' .. R.concat(oparts, ",")
			.. '],"chunks":{' .. R.concat(chunks, ",") .. '},"chunks_instrumented":[' .. R.concat(inst, ",")
			.. '],"exec_hash_block":' .. num(SPIN.xb or 0) .. ',"exec_hashes":[' .. R.concat(xhl, ",") .. '],"executed_seq":[' .. R.concat(xwl, ",")
			.. '],"reg_watch":[' .. R.concat(rwl, ",")
			.. '],"executed_count":' .. num(SPIN.xn or 0)
			.. ',"executed":{' .. R.concat(exl, ",") .. '},"run_succ":{' .. R.concat(sxl, ",") .. '}'
			.. ',"protos":{' .. R.concat(protos, ",") .. '},"tables":{' .. R.concat(tabs, ",") ..
			'},"pid_of_table":{' .. R.concat(pidmap, ",") .. "}}"
	end
	-- output: writefile (executor), else Output chunks + setclipboard (Studio)
	local function output(js)
		local name = CFG.out_name or "dump.protos.json"
		if CFG.sink == "test" then
			local sink = GL.testsink and GL.testsink()
			if R.type(sink) == "function" then
				local n = R.floor((#js + 65535) / 65536)
				for i = 1, n do sink("\0DEOBDUMP " .. i .. "/" .. n .. " " .. R.sub(js, (i - 1) * 65536 + 1, i * 65536)) end
				return
			end
		end
		if CFG.writefile ~= false and R.type(R.writefile) == "function" then
			local ok, err = R.pcall(R.writefile, name, js)
			if ok then
				say("wrote " .. name .. " (" .. #js .. " bytes). Send this file back.")
				return
			end
			R.warn("[deob dumper] writefile failed: " .. R.tostring(err) .. "; printing the dump instead")
		end
		local size = CFG.chunk_size or 190000
		local n = R.floor((#js + size - 1) / size)
		local sum = 0
		for i = 1, #js, 4096 do
			local bytes = { R.byte(js, i, math.min(i + 4095, #js)) }
			for _, b in bytes do sum = (sum * 31 + b) % 2147483648 end
		end
		R.print("DEOBDUMP-BEGIN " .. name .. " parts=" .. n .. " bytes=" .. #js .. " sum=" .. sum)
		for i = 1, n do
			R.print("DEOBDUMP " .. i .. "/" .. n .. " " .. R.sub(js, (i - 1) * size + 1, i * size))
			if i % 8 == 0 then maybeYield() end
		end
		R.print("DEOBDUMP-END " .. name)
		if CFG.clipboard ~= false and R.type(R.setclipboard) == "function" then
			if R.pcall(R.setclipboard, js) then R.print("[deob dumper] the dump is also on the clipboard") end
		end
	end
	-- Round 34g (cfg exec_only=true): the execution trace alone (block hashes, window, watch
	-- rows), no protos and no tables: a small file for tools/exec_divergence.py
	local function dumpExec()
		local function num(x)
			if x == R.floor(x) and x > -2 ^ 53 and x < 2 ^ 53 then return R.fmt("%d", x) end
			return R.fmt("%.17g", x)
		end
		local function enc(v)
			return '{"s":"' .. hex(R.tostring(v)) .. '"}'
		end
		local xhl, xwl, rwl = {}, {}, {}
		for i, h in R.ipairs(SPIN.xs or {}) do xhl[i] = num(h) end
		for i, e in R.ipairs(SPIN.xw or {}) do
			xwl[i] = "[" .. num(e[1]) .. "," .. num(e[2]) .. "," .. (R.type(e[3]) == "number" and num(e[3]) or "-1") .. "," .. num(e[4]) .. "]"
		end
		for i, row in R.ipairs(SPIN.rw or {}) do
			local cells = {}
			for j = 1, row.n or #row do
				local v = row[j]
				local tv = R.type(v)
				cells[j] = enc(tv == "string" and ("s:" .. v) or (tv .. ":" .. R.tostring(v)))
			end
			rwl[i] = "[" .. R.concat(cells, ",") .. "]"
		end
		return '{"root_callee":null,"dumper":{"format":"deob-dumper-v1","build":"' .. (CFG.build or "") .. '","exec_only":true,"seconds":'
			.. num(R.clock() - ST.t0) .. ',"protos":' .. num(PA.n or 0) .. ',"ent_n":' .. num(ENT.n or 0)
			.. '},"overrides":[],"exec_hash_block":' .. num(SPIN.xb or 0) .. ',"exec_hashes":[' .. R.concat(xhl, ",")
			.. '],"executed_seq":[' .. R.concat(xwl, ",") .. '],"reg_watch":[' .. R.concat(rwl, ",")
			.. '],"executed_count":' .. num(SPIN.xn or 0) .. ',"protos":{},"tables":{},"pid_of_table":{}}'
	end
	local dumped = 0
	local function doDump()
		dumped += 1
		local ok, js = R.xpcall(CFG.exec_only and dumpExec or dumpProtos, function(e) return R.tostring(e) .. "\n" .. R.tostring(R.traceback and R.traceback() or "") end)
		if not ok then
			js = '{"error":{"s":"' .. hex(R.tostring(js)) .. '"},"dumper":{"format":"deob-dumper-v1","build":"' .. (CFG.build or "") .. '"},"protos":{},"tables":{},"pid_of_table":{}}'
		end
		local ok2, err = R.pcall(output, js)
		if not ok2 then R.warn("[deob dumper] output failed: " .. R.tostring(err)) end
	end
	if CFG.exec_stop then
		-- (the first thread that reaches exec_stop writes the dump there and then, so the trace
		-- ends exactly at the stop; the timed dump below stays as a fallback)
		local raised = false
		SPIN.xe = function(msg, lvl)
			if not raised then
				raised = true
				say("exec_stop reached: writing the trace")
				R.pcall(doDump)
			end
			R.error(msg, lvl)
		end
	end
	local after = CFG.dump_after or 10
	say("loaded; first dump in " .. R.tostring(after) .. "s")
	if CFG.heartbeat_s and (R.task and R.task.delay) then
		local function hb()
			say("alive, functions captured: " .. R.tostring(PA.n or 0) .. ", VM calls: " .. R.tostring(ENT.n or 0)
				.. ", last function: " .. R.tostring(ENT[(ENT.n or 0) % 64]))
			R.task.delay(CFG.heartbeat_s, hb)
		end
		R.task.delay(CFG.heartbeat_s, hb)
	end
	if CFG.dump ~= false then
		local sched = (R.task and R.task.delay) or R.delay
		if sched then
			sched(after, doDump)
		else
			note("no task.delay: dump at exit is not available")
		end
		local again = CFG.dump_again
		if R.type(again) == "number" and again > 0 and sched then
			local function rep()
				doDump()
				if dumped < (CFG.dump_max or 10) then sched(again, rep) end
			end
			sched(after + again, rep)
		end
	end
	return PID, ENT, SKIPP, PF, PM, PLAST, PA, PK, SPIN, LS
end)(__CFG__, __INST__, __GLOBALS__);
