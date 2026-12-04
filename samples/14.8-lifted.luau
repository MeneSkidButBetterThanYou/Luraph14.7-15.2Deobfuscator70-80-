-- @unique.bobo tool https://discord.gg/jNwmQKfzPT

local args = ...

if args ~= nil then
	if type(args) ~= "string" then
		error("Invalid Premium key.", 0)
	elseif #args < 12 then
		error("Invalid Premium key.", 0)
	elseif #args > 256 then
		error("Invalid Premium key.", 0)
	end
end

local fn = (function()local n=buffer.create(256);do local M={0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};for j,x in ipairs(M)do local M=(j-1)*4;buffer.writeu32(n,M,x);end;end;local function M(j)local x=buffer.len(j);local P=-(x+9)%64;local w=x+1+P+8;local l=buffer.create(w);buffer.copy(l,0,j);buffer.writeu8(l,x,128);local j=x*8;for u=7,0,-1.0 do local i=j%256;buffer.writeu8(l,u+x+1+P,i);j=(j-i)/256;end;return l,w;end;local j=buffer.create(256);local function x(P,w)local l,u,i,p=0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a;local D,X,B,t=0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19;local I=j;local j=n;for n=0,w-1,64 do for w=0,60,4 do buffer.writeu32(I,w,bit32.byteswap(buffer.readu32(P,n+w)));end;for n=64,252,4 do local P=buffer.readu32(I,n-60);local w=bit32.bxor(bit32.rrotate(P,7),bit32.rrotate(P,18),bit32.rshift(P,3));local P=buffer.readu32(I,n-8);local K=bit32.bxor(bit32.rrotate(P,17),bit32.rrotate(P,19),bit32.rshift(P,10));local P,k=buffer.readu32(I,n-28),buffer.readu32(I,n-64);buffer.writeu32(I,n,(k+w+P+K));end;local n,P,w,K,k,q,G,y=l,u,i,p,D,X,B,t;for o=0,252,4 do local c=bit32.bxor(bit32.rrotate(D,6),bit32.rrotate(D,11),bit32.rrotate(D,25));local n2=bit32.bxor(bit32.band(D,X),bit32.band(bit32.bnot(D),B));local U=t+c+n2+buffer.readu32(j,o)+buffer.readu32(I,o);t,B,X,D,p=B,X,D,p+U,i;local j=bit32.bxor(bit32.rrotate(l,2),bit32.rrotate(l,13),bit32.rrotate(l,22));local I=bit32.bxor(bit32.band(l,u),bit32.band(l,i),bit32.band(u,i));i,u,l=u,l,U+j+I;end;l,u,i,p,D,X,B,t=bit32.bor(l+n,0),bit32.bor(u+P,0),bit32.bor(i+w,0),bit32.bor(p+K,0),bit32.bor(D+k,0),bit32.bor(X+q,0),bit32.bor(B+G,0),(bit32.bor(t+y,0));end;return l,u,i,p,D,X,B,t;end;local function n(j)local P,w=M(j);local M,j,l,u,i,p,D,X=x(P,w);local x=buffer.create(32);buffer.writeu32(x,0,bit32.byteswap(M));buffer.writeu32(x,4,bit32.byteswap(j));buffer.writeu32(x,8,bit32.byteswap(l));buffer.writeu32(x,12,bit32.byteswap(u));buffer.writeu32(x,16,bit32.byteswap(i));buffer.writeu32(x,20,bit32.byteswap(p));buffer.writeu32(x,24,bit32.byteswap(D));buffer.writeu32(x,28,bit32.byteswap(X));return string.format("\%08x%\048\x38x\x250\z \56x\z%0\x38x\0370\56\x78\x250\z8x\037\u{30}8x%\z 0\u{0038}\u{78}",M,j,l,u,i,p,D,X),x;end;return n;end)()
local str = "https://api.intertia.xyz/bootstrap/v1/public.json"

local function fn2(arg)
	if type(arg) == "string" then
		local text = fn(buffer.fromstring(arg))
		return type(text) == "string" and text:lower() or nil
	end
	return nil
end

local function fn3(text)
	return type(text) == "string" and #text <= 128 and text:match("^[A-Za-z0-9][A-Za-z0-9._%-]*$") and text or nil
end

local function fn4(tableValue, num, text)
	if type(tableValue) == "table" then
		if fn3(tableValue.release_id) then
			if type(tableValue.url) == "string" then
				if type(tableValue.bytes) == "number" then
					if tableValue.bytes % 1 == 0 then
						if not (tableValue.bytes < 1024) then
							if not (num < tableValue.bytes) then
								if type(tableValue.sha256) == "string" then
									if #tableValue.sha256 == 64 then
										if not tableValue.sha256:find("[^0-9a-f]") then
											local match, v = tableValue.url:match("^https://([%w%.%-]+)(/[^?#]*)$")

											if match then
												if v then
													local str2 = text == "runtime" and "/bootstrap/releases/" .. tableValue.release_id .. "/runtime.lua" or text == "free" and "/free/releases/" .. tableValue.release_id .. "/interium.ib1.lua" or text == "premium" and "/api/v3/premium/payload" or nil

													if match == (text == "premium" and "api.intertia.xyz" or "loader.intertia.xyz") then
														if v == str2 then
															return tableValue
														end
													end

													return nil
												end
											end

											return nil
										end
									end
								end
							end
						end
					end
				end
			end
		end
	end

	return nil
end

local function fn5(tableValue)
	if type(tableValue) == "table" then
		if tableValue.version == 1 then
			if tableValue.contract == "ethos-ui-v1" then
				if fn3(tableValue.release_id) then
					if tableValue.release_id:match("^ethos%-ui%-%d%d%d%d%d%d%d%d%-%x%x%x%x%x%x%x%x%x%x%x%x$") then
						if type(tableValue.sha256) == "string" then
							if #tableValue.sha256 == 64 then
								if not tableValue.sha256:find("[^0-9a-f]") then
									local releaseId = tableValue.release_id
									local sha256 = tableValue.sha256

									if releaseId:sub(-12) == sha256:sub(1, 12) then
										if type(tableValue.bytes) == "number" then
											if tableValue.bytes % 1 == 0 then
												if not (tableValue.bytes < 16384) then
													if not (tableValue.bytes > 2097152) then
														if tableValue.url == "https://loader.intertia.xyz/ui/releases/" .. tableValue.release_id .. "/library.lua" then
															return tableValue
														end
													end
												end
											end
										end
									end
								end
							end
						end
					end
				end
			end
		end
	end

	return nil
end

local function fn6(arg)
	if arg.ui_mode ~= "embedded" then
		return arg.ui_mode == "external" and fn5(arg.ui) ~= nil
	end
	return arg.ui == nil
end

local genv = type(getgenv) == "function" and getgenv() or _G
local interiumUniversalLoaderV1 = rawget(genv, "_interiumUniversalLoaderV1")

if type(interiumUniversalLoaderV1) ~= "table" then
	interiumUniversalLoaderV1 = { generation = 0 }
end

interiumUniversalLoaderV1.generation = (tonumber(interiumUniversalLoaderV1.generation) or 0) + 1
local generation = interiumUniversalLoaderV1.generation
genv._interiumUniversalLoaderV1 = interiumUniversalLoaderV1

local function fn7()
	return rawget(genv, "_interiumUniversalLoaderV1") == interiumUniversalLoaderV1 and interiumUniversalLoaderV1.generation == generation
end

local ok, list = pcall(game.HttpGet, game, str)

if not ok then
	args = nil
	error("Interium could not verify the public release.", 0)
elseif type(list) ~= "string" then
	args = nil
	error("Interium could not verify the public release.", 0)
elseif #list == 0 then
	args = nil
	error("Interium could not verify the public release.", 0)
elseif #list > 131072 then
	args = nil
	error("Interium could not verify the public release.", 0)
elseif not fn7() then
	args = nil
	error("Interium could not verify the public release.", 0)
end

local HttpService = game:GetService("HttpService")
local ok2, result = pcall(HttpService.JSONDecode, HttpService, list)
local now = os.time()

if not ok2 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif type(result) ~= "table" then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.version ~= 1 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.contract ~= "interium-public-metadata-v1" then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif type(result.sequence) ~= "number" then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.sequence % 1 ~= 0 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.sequence < 1 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.sequence > 9007199254740991 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif type(result.issued_at) ~= "number" then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif type(result.expires_at) ~= "number" then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.issued_at % 1 ~= 0 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.expires_at % 1 ~= 0 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.expires_at <= result.issued_at then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif result.expires_at - result.issued_at > 2592000 then
	args = nil
	error("Interium received invalid release metadata.", 0)
elseif not (now + 300 < result.issued_at) then
	if not (result.expires_at < now - 300) then
		if type(result.free) ~= "table" then
			args = nil
			error("Interium received invalid release metadata.", 0)
		elseif type(result.premium) ~= "table" then
			args = nil
			error("Interium received invalid release metadata.", 0)
		end
	else
		args = nil
		error("Interium received invalid release metadata.", 0)
	end
else
	args = nil
	error("Interium received invalid release metadata.", 0)
end

local v = fn4(result.runtime, 2097152, "runtime")

if not v then
	args = nil
	error("Interium rejected the release contents.", 0)
elseif not fn4(result.free.payload, 33554432, "free") then
	args = nil
	error("Interium rejected the release contents.", 0)
elseif not fn4(result.premium.payload, 33554432, "premium") then
	args = nil
	error("Interium rejected the release contents.", 0)
elseif not fn6(result.free) then
	args = nil
	error("Interium rejected the release contents.", 0)
elseif not fn6(result.premium) then
	args = nil
	error("Interium rejected the release contents.", 0)
end

if type(isfile) == "function" then
	if type(readfile) == "function" then
		local ok3, num = pcall(function()
			return isfile("Interium/bootstrap-sequence.txt") and tonumber(readfile("Interium/bootstrap-sequence.txt"))
		end)

		if ok3 then
			if num then
				if result.sequence < num then
					args = nil
					error("Interium rejected an older release.", 0)
				end
			end
		end
	end
end

local ok3, result2 = pcall(game.HttpGet, game, v.url)

if not ok3 then
	args = nil
	error("Interium could not verify the delivery runtime.", 0)
elseif type(result2) ~= "string" then
	args = nil
	error("Interium could not verify the delivery runtime.", 0)
elseif #result2 ~= v.bytes then
	args = nil
	error("Interium could not verify the delivery runtime.", 0)
else
	local sha256 = v.sha256

	if fn2(result2) ~= sha256 then
		args = nil
		error("Interium could not verify the delivery runtime.", 0)
	elseif not fn7() then
		args = nil
		error("Interium could not verify the delivery runtime.", 0)
	end
end

local chunk = loadstring(result2, "Interium/UniversalRuntime")

if type(chunk) ~= "function" then
	args = nil
	error("Interium could not compile the delivery runtime.", 0)
end

if type(writefile) == "function" then
	if type(makefolder) == "function" then
		pcall(makefolder, "Interium")
	end

	pcall(writefile, "Interium/bootstrap-sequence.txt", tostring(result.sequence))
end

local ok4, result3 = pcall(chunk, { contract = "interium-runtime-context-v1", release = result, sha256 = fn2 }, args)

if not ok4 then
	error("Interium could not start. " .. tostring(result3), 0)
end
