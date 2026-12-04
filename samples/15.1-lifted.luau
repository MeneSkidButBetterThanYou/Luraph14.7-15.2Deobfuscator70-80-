-- @unique.bobo tool https://discord.gg/jNwmQKfzPT

local str = "https://api.sixsense.lol/v1/library/sixsense-uilib/"
local tbl = { ["library.lua"] = true, ["addons/ThemeManager.lua"] = true }
local tbl2 = {}
local v = game:GetService("HttpService"):GenerateGUID(false)

local function fn(libraryPath, arg)
	local str2 = str .. libraryPath
	local str3

	if tbl[libraryPath] then
		local str4 = "&v=" .. v
		str3 = str2 .. "?game_id=" .. tostring(game.PlaceId) .. str4
	else
		str3 = str2
	end

	local function fn2()
		return game:HttpGet(str3)
	end

	local ok, list = pcall(fn2)
	if ok and type(list) == "string" and #list > 0 then
		return list
	end
	local request_

	if syn then
		request_ = syn.request

		if not request_ then
			if http then
				request_ = http.request or http_request or request or fluxus and fluxus.request
			else
				request_ = http_request or request or fluxus and fluxus.request
			end
		end
	elseif http then
		request_ = http.request or http_request or request or fluxus and fluxus.request
	else
		request_ = http_request or request or fluxus and fluxus.request
	end

	if type(request_) ~= "function" then
		assert(ok and type(list) == "string" and #list > 0, "[sixsense] Production library fetch failed: " .. arg)
		return list
	end
	local v2 = request_({ Url = str3, Method = "GET" })
	assert(type(v2) == "table", "[sixsense] Invalid library response: " .. arg)

	if v2.StatusCode == 403 then
		local genv

		if getgenv then
			genv = getgenv() or {}
		else
			genv = {}
		end

		local sixsenseKey = genv.SIXSENSE_KEY or _G.SIXSENSE_KEY
		local list2 = genv.SIXSENSE_HWID or _G.SIXSENSE_HWID
		local flag = type(sixsenseKey) == "string"

		if flag then
			flag = #sixsenseKey > 0
		end

		assert(flag, "[sixsense] Protected UI library requires the official key loader")

		if type(list2) ~= "string" then
			local RbxAnalyticsService = game:GetService("RbxAnalyticsService")
			list2 = RbxAnalyticsService:GetClientId()
		elseif #list2 < 8 then
			list2 = game:GetService("RbxAnalyticsService"):GetClientId()
		end

		local HttpService = game:GetService("HttpService")
		local localPlayer = game:GetService("Players").LocalPlayer

		local tbl3 = {
			Url = "https://api.sixsense.lol/v1/validate",
			Method = "POST",
			Headers = { ["Content-Type"] = "application/json" },
		}

		local jsonEncode = HttpService.JSONEncode

		local tbl4 = {
			key = sixsenseKey,
			hwid = list2,
			game_id = game.PlaceId,
			place_id = game.PlaceId,
			player_id = localPlayer.UserId,
			player_name = localPlayer.Name,
		}

		local executor

		if type(identifyexecutor) ~= "function" then
			executor = "unknown"
		else
			executor = identifyexecutor() or "unknown"
		end

		tbl4.executor = executor
		tbl4.library_group = "sixsense-uilib"
		tbl4.library_path = libraryPath
		tbl3.Body = jsonEncode(HttpService, tbl4)
		local v3 = request_(tbl3)
		assert(type(v3) == "table" and v3.StatusCode == 200, "[sixsense] UI library key validation denied: " .. arg)
		local data = HttpService:JSONDecode(v3.Body)
		assert(data.success == true and type(data.script_token) == "string" and #data.script_token == 43 and data.script_token:match("^[A-Za-z0-9_-]+$"), "[sixsense] Invalid library authorization: " .. arg)
		local str4

		if str3:find("?", 1, true) then
			str4 = "&st="
		else
			str4 = "?st="
		end

		v2 = request_({ Url = str3 .. str4 .. data.script_token, Method = "GET" })
	end

	assert(type(v2) == "table" and v2.StatusCode == 200 and type(v2.Body) == "string" and #v2.Body > 0, "[sixsense] Production library fetch failed: " .. arg)
	local body = v2.Body
	return body
end

local tbl3 = {
	LoadModule = function(arg)
		assert(tbl[arg], "[sixsense] Unsupported production UI module: " .. tostring(arg))
		if tbl2[arg] ~= nil then
			return tbl2[arg]
		end
		local chunk, v2 = loadstring(fn(arg, arg), "@production/6sense-uilib/" .. arg)
		assert(chunk, "[sixsense] Production UI compile failed for " .. arg .. ": " .. tostring(v2))
		local v3 = chunk()
		assert(v3 ~= nil, "[sixsense] Production UI module returned nil: " .. arg)
		tbl2[arg] = v3
		return v3
	end,
}

local function fn2(num, tableValue)
	local tbl4, tbl5, fn3, HttpService, localPlayer, tbl6, fn4, fn5, fn6, fn7
	local fn8, n, fn9, str2, fn10, fn11, fn12, fn13, fn14, fn15
	local instance, list, fn16, fn17, fn18, fn19, v2, flag, flag2, flag3
	local fn20, fn21, text

	do
		local n2 = num + 3896166748
		local n3 = n2 % 4294967296 - n2 % 4294967296 % 1

		tbl4 = {
			API_URL = "https://api.sixsense.lol/v1",
			SCRIPT_NAME = "sixsense",
			VERSION = "3.2.0",
			DISCORD = "https://discord.gg/sixsense",
			DEBUG = false,
			SECURITY_ENABLED = true,
			HMAC_STRICT = false,
			REQUIRE_SIGNATURE = true,
			VALIDATE_STRUCTURE = true,
			ANTI_REPLAY_ENABLED = true,
			REPLAY_WINDOW = 300,
			ENCODE_REQUEST = true,
			HEARTBEAT_ENABLED = true,
			HEARTBEAT_INTERVAL = 180,
			KICK_CHECK_INTERVAL = 8,
			FOLDER_NAME = "sixsense",
			CONFIG_FILE = "config.json",
		}

		local tableValue2

		if type(tableValue) ~= "table" then
			tableValue2 = nil
		else
			tableValue2 = tableValue
		end

		local fn22 = SIXSENSE_NO_VIRTUALIZE or function(arg)
			return arg
		end

		tbl5 = {}
		local now = os.clock()
		tbl5._startTime = now
		tbl5._step = 0
		tbl5._totalSteps = 7
		tbl5._barWidth = 20
		tbl5._progress = 0
		tbl5._message = "starting..."
		tbl5._scriptName = "sixsense"
		tbl5._spinnerFrames = { "-", "\\", "|", "/" }
		tbl5._spinnerIndex = 1

		local fn23 = cloneref or clonereference or function(arg)
			return arg
		end

		local done5 = false
		local v3 = fn23(game:GetService("CoreGui"))
		local v4 = fn23(game:GetService("LogService"))
		local v5 = fn23(game:GetService("RunService"))
		local tbl7

		if getgenv then
			local genv = getgenv()

			if genv then
				tbl7 = genv
				done5 = true
			end
		end

		if not done5 then
			tbl7 = {}
		end

		if not tbl7._sixsense_console_message_counter then
			tbl7._sixsense_console_message_counter = 3000
		end

		local fn24 = (function(LPH_UP1, LPH_UP2, LPH_UP3, LPH_UP4, LPH_UP5, LPH_UP6) return function(Q,b,W)local m={};m.image=b or"";m.color=W or Color3.fromRGB(255,255,255);m.message=tostring(Q or"");m.timestamp=os.date("%H:%M:%S");m.guid= LPH_UP1 ();pcall(print,m.guid);m.index= LPH_UP2 (m.guid);local Q=0;m.connection= LPH_UP3 (function()if not(m.index)then Q+=1;m.index= LPH_UP2 (m.guid);if not(m.index)then if Q>=30 then m.connection:Disconnect();end;return;end;end;if not( LPH_UP4 ())then return;end;local Q=m.consoleUi;if(if Q then not m.consoleUi.Parent else not Q)or not m.consoleUi:IsDescendantOf( LPH_UP5 )then m.consoleUi= LPH_UP6 ;end;Q=m.consoleUi.MainView.ClientLog:FindFirstChild(tostring(m.index));if not Q then return;end;local I,_=Q:FindFirstChild("msg"),Q:FindFirstChild("image");if I then if not(_)then return;end;else return;end;I.Text=m.timestamp.." -- "..m.message;I.TextColor3=m.color;I.TextWrapped=true;_.Image=m.image;if m.brandLibrary then if m.image==m.brandLibrary:GetLogo()then if m.brandImageLabel~=_ then m.brandImageLabel=_;m.brandLibrary:AddToRegistry(_,{ImageColor3="AccentColor"});end;_.ImageColor3=m.brandLibrary.Scheme.AccentColor;else _.ImageColor3=m.color;end;else _.ImageColor3=m.color;end;end);m.update_message=function(Q,I,_)if typeof(Q)=="string"then m.message=Q;end;if typeof(I)=="string"then m.image=I;end;if typeof(_)=="Color3"then m.color=_;end;end;return m;end end)((function(LPH_UP1, LPH_UP2, LPH_UP3) return function() LPH_UP1 = LPH_UP2 +1;local Q=tostring( LPH_UP3 );return Q..tostring(tick());end end)(tbl7._sixsense_console_message_counter, tbl7._sixsense_console_message_counter, tbl7._sixsense_console_message_counter), (function(LPH_UP1) return function(Q)local _,K=pcall(function()return  LPH_UP1 :GetLogHistory();end);if _ and type(K)=="table"then for I,_ in ipairs(K)do if tostring(_.message)==tostring(Q)then return I+1;end;end;end;return nil;end end)(v4), v5.RenderStepped.Connect, (function(LPH_UP1) return function()local Q= LPH_UP1 :FindFirstChild("DevConsoleMaster");if not(Q)then return false;end;local I=Q:FindFirstChild("DevConsoleWindow");if not(I)then return false;end;Q=I:FindFirstChild("DevConsoleUI");if not Q then return false;end;return Q:FindFirstChild("MainView")and Q.MainView:FindFirstChild("ClientLog");end end)(v3), v3, v3.DevConsoleMaster.DevConsoleWindow.DevConsoleUI)
		tbl5._buildBar = function(Q)local I=math.floor(Q._progress/100*Q._barWidth);local _,K=I>0 and string.rep("=",I-1)..">"..string.rep(".",Q._barWidth-I)or string.rep(".",Q._barWidth),Q._spinnerFrames[Q._spinnerIndex];Q._spinnerIndex=Q._spinnerIndex%#Q._spinnerFrames+1;return string.format("%s [%s]: [%s] (%d%%) - %s",K,Q._scriptName,_,Q._progress,Q._message);end
		tbl5._paint = function(Q,I,_)if Q._printState then Q._printState.update_message(Q:_buildBar(),_ or"",I or Color3.fromRGB(34,255,50));end;end
		tbl5.log = function(Q,I,_,K)Q._step=math.min(Q._step+1,Q._totalSteps);Q._progress=math.min(math.floor(Q._step/Q._totalSteps*85),85);Q._message=(_ or I or"loading..."):lower();if K then Q:_paint(Color3.fromRGB(255,50,50),"");else Q:_paint(Color3.fromRGB(34,255,50),"");end;end
		tbl5.error = function(Q,I,_)Q._message=(_ or I or"error"):lower();Q:_paint(Color3.fromRGB(255,50,50),"");end
		tbl5.done = (function(LPH_UP1) return function(Q,_)Q._progress=100;Q._message=(_ or"loader complete"):lower();_=os.clock()-Q._startTime;local K=string.format("[%s]: success - authenticated in %.2fs",Q._scriptName,_);if Q._printState then _= LPH_UP1 ;Q._printState.brandLibrary=_ and type(_.GetLogo)=="function"and _ or nil;Q._printState.update_message(K,Q._printState.brandLibrary and Q._printState.brandLibrary:GetLogo()or"",Color3.fromRGB(51,255,85));end;end end)(tbl7.Library)
		tbl5._printState = fn24(string.format("- [%s]: [%s] (0%%) - starting...", tbl5._scriptName, string.rep(".", tbl5._barWidth)), "", Color3.new(1, 1, 1))
		tbl5:log("init", "sixsense v" .. tbl4.VERSION .. " starting")
		local flag4 = false
		local list2 = {}
		local list3 = {}

		local function fn25()
			if restorefunction and type(restorefunction) == "function" then
				pcall(restorefunction, loadstring)
				pcall(restorefunction, identifyexecutor)
				return
			end
		end

		pcall(fn25)
		local flag5 = false

		pcall(function()
			if identifyexecutor and type(identifyexecutor) == "function" then
				local text2 = identifyexecutor()
				if text2 == "Solara" then
					flag5 = true
					return
				end

				if text2 == "Wave" then
					flag5 = true
					return
				end

				if text2 == "Xeno" then
					flag5 = true
					return
				end
			end
		end)

		local function fn26()
			if getgenv then
				local genv = getgenv()
				local tbl8 = {}

				for k, v6 in pairs({
					getgenv_dump_flags = {
						"_DUMP_ACTIVE",
						"_DUMPER_RUNNING",
						"DUMPER_ENABLED",
						"SCRIPT_DUMPER",
						"_SIXSENSE_DUMP",
						"_DUMP_LOGS",
						"_DUMPER",
						"_HOOK_ACTIVE",
						"__HOOKED",
						"_INTERCEPT",
						"CrackerTest",
						"ExtremeDumper",
						"UltimateDumper",
						"_HOOKED_FUNCTIONS",
						"_DEBUG",
					},
					getgenv_spy_flags = {
						"HttpSpy",
						"SimpleSpy",
						"RemoteSpy",
						"httpSpy",
						"HTTPSPY",
						"SIMPLESPY",
						"REMOTESPY",
						"HttpLogger",
						"httplogger",
						"NetworkLogger",
						"networklogger",
						"_httpspy",
						"_simplespy",
						"spy_enabled",
						"spy",
						"_SPY_ACTIVE",
					},
					getgenv_tool_flags = { "DeX", "dex_explorer", "InfiniteYield", "__saveinstance_loaded" },
					getgenv_env_flags = {
						"ENV_LOGGING",
						"DEOBFUSCATE",
						"DEOBF",
						"DEBUG_ENV",
						"TRACE_CALLS",
						"LOADSTRING_LOG",
						"HTTP_LOG",
						"_ENV_LOG",
						"LOG_ENV",
						"UNPACK",
						"DECRYPT",
						"DECODE",
						"CALL_LOG",
						"FUNC_LOG",
						"LS_INTERCEPT",
						"REQUEST_LOG",
					},
					getgenv_analysis_flags = {
						"SANDBOX_MODE",
						"ANALYSIS_MODE",
						"STATIC_ANALYSIS",
						"DYNAMIC_ANALYSIS",
						"EMULATOR",
						"VM_DETECT",
						"VIRTUALIZED",
						"INSTRUMENTED",
						"r2_deobf",
						"auto_deobf",
						"script_analysis",
						"bytecode_dump",
						"opcode_log",
						"instruction_trace",
						"execution_trace",
						"runtime_dump",
					},
					getgenv_metatable_flags = {
						"GETFENV_HOOKED",
						"SETFENV_HOOKED",
						"ENV_MODIFIED",
						"FENV_INTERCEPT",
						"MT_HOOK",
						"METATABLE_LOG",
						"__index_hooked",
						"__newindex_hooked",
						"__call_hooked",
					},
				}) do
					for _, v7 in ipairs(v6) do
						if rawget(genv, v7) then
							flag4 = true
							table.insert(list2, v7)

							if not tbl8[k] then
								table.insert(list3, k)
								tbl8[k] = true
							end
						end
					end
				end

				return
			end
		end

		pcall(fn26)

		pcall(function()
			local tbl8 = {}

			for k, v6 in pairs({
				g_dump_flags = { "_DUMP_ACTIVE", "_DUMPER", "SCRIPT_DUMPER", "DUMPER_ENABLED" },
				g_spy_flags = { "HttpSpy", "SimpleSpy", "RemoteSpy" },
				g_env_flags = { "ENV_LOGGING", "DEOBFUSCATE" },
			}) do
				for _, v7 in ipairs(v6) do
					if rawget({}, v7) then
						flag4 = true
						table.insert(list2, "_G." .. v7)

						if not tbl8[k] then
							table.insert(list3, k)
							tbl8[k] = true
						end
					end
				end
			end
		end)

		pcall(function()
			if getgenv and getgenv().hookfunction then
				local flag6 = type(getgenv().hookfunction) == "function"
			end

			local chunk = loadstring("return function() return 24680 end")

			if type(chunk) ~= "function" then
				flag4 = true
				table.insert(list3, "hook_loadstring")
				return
			end

			local fn27 = chunk()
			if type(fn27) == "function" and fn27() == 24680 then
				return
			end
			flag4 = true
			table.insert(list3, "hook_loadstring_return")
		end)

		pcall(function()
			if type(game) ~= "userdata" then
				flag4 = true
				table.insert(list3, "env_tampering")
				return
			end

			if type(game.GetService) ~= "function" then
				flag4 = true
				table.insert(list3, "env_tampering")
				return
			end

			if type(game.HttpGet) ~= "function" then
				flag4 = true
				table.insert(list3, "env_tampering")
				return
			end

			if type(loadstring) ~= "function" then
				flag4 = true
				table.insert(list3, "function_integrity")
				return
			end

			if bit32 then
				if type(bit32.bxor) ~= "function" then
					flag4 = true
					table.insert(list3, "hook_bit32")
					return
				end

				return
			end
		end)

		pcall(function()
			local CoreGui = game:GetService("CoreGui")

			for _, v6 in ipairs({
				"HttpSpy",
				"SimpleSpy",
				"RemoteSpy",
				"Dex",
				"DEX",
				"InfiniteYield",
				"NetworkLog",
				"Cobalt",
				"cobalt",
				"COBALT",
				"CobaltUI",
				"CobaltMain",
			}) do
				if CoreGui:FindFirstChild(v6) then
					flag4 = true
					table.insert(list3, "spy_gui")
					table.insert(list2, "GUI:" .. v6)

					local function fn27()
						CoreGui:FindFirstChild(v6):Destroy()
					end

					pcall(fn27)
				end
			end

			for _, child in ipairs(CoreGui:GetChildren()) do
				local str3 = child.Name:lower()
				if not str3:find("spy") and not str3:find("dump") and not str3:find("sniff") and not str3:find("intercept") and not str3:find("httpsp") and not str3:find("logger") and not str3:find("cobalt") and not str3:find("remote.mon") and not str3:find("network.mon") then
					continue
				end
				flag4 = true
				table.insert(list3, "spy_gui_scan")
				table.insert(list2, "GUI:" .. child.Name)

				local function fn27()
					child:Destroy()
				end

				pcall(fn27)
			end
		end)

		pcall(function()
			for _, v6 in ipairs({
				"HttpSpy",
				"SimpleSpy",
				"RemoteSpy",
				"httpSpy",
				"spy_enabled",
				"NetworkLogger",
				"_httpspy",
				"_simplespy",
				"HttpLogger",
				"httplogger",
				"Cobalt",
				"cobalt",
				"CobaltAPI",
				"cobaltAPI",
				"CobaltPlugin",
				"CobaltPlugins",
				"CobaltMonitor",
				"CobaltIntercept",
			}) do
				if rawget({}, v6) ~= nil then
					flag4 = true
					table.insert(list3, "spy_global")
					table.insert(list2, "_G." .. v6)
				end

				if type({}) == "table" and rawget({}, v6) ~= nil then
					flag4 = true
					table.insert(list3, "spy_shared")
					table.insert(list2, "shared." .. v6)
				end
			end
		end)

		pcall(function()
			local localPlayer2 = game:GetService("Players").LocalPlayer

			if localPlayer2 then
				local playerGui = localPlayer2:FindFirstChild("PlayerGui")

				if playerGui then
					for _, child in ipairs(playerGui:GetChildren()) do
						local str3 = child.Name:lower()
						if not str3:find("spy") and not str3:find("dump") and not str3:find("logger") then
							continue
						end
						flag4 = true
						table.insert(list3, "spy_playergui")
						table.insert(list2, "PGui:" .. child.Name)

						pcall(function()
							child:Destroy()
						end)
					end

					return
				end
			end
		end)

		pcall(function()
			local list4 = {}

			local list5 = {
				"Cobalt",
				"cobalt",
				"COBALT",
				"CobaltUI",
				"cobalt_ui",
				"CobaltMain",
				"NetworkMonitor",
				"RemoteMonitor",
				"cobalt-main",
				"cobalt_container",
			}

			local CoreGui = game:GetService("CoreGui")
			local playerGui = game:GetService("Players").LocalPlayer and game:GetService("Players").LocalPlayer:FindFirstChild("PlayerGui")
			local v6 = table.pack(game:GetService("CoreGui"):FindFirstChild("RobloxGui"))
			local list6 = { CoreGui, playerGui, table.unpack(v6, 1, v6.n) }

			if gethui then
				local ok, result = pcall(gethui)

				if ok and result then
					table.insert(list6, result)
				end
			end

			for _, instance2 in ipairs(list6) do
				if instance2 and instance2:IsA("Instance") then
					local v7, v8, v9 = ipairs(list5)
					local v10, v11, v12 = t_2()

					if v10 then
						local gui = v12
						local instance3 = instance2
						local findFirstChild = instance2.FindFirstChild

						while true do
							local instance4 = findFirstChild(instance3, gui)

							if instance4 then
								flag4 = true
								table.insert(list4, "gui:" .. gui)

								pcall(function()
									instance4:Destroy()
								end)
							end

							local v13, v14, v15 = t_2()

							if v13 then
								gui = v15
								instance3 = instance2
								findFirstChild = instance2.FindFirstChild
								continue
							end

							break
						end
					end

					for _, child in ipairs(instance2:GetChildren()) do
						local str3 = child.Name:lower()
						if not str3:find("cobalt") and not str3:find("remote.monitor") and not str3:find("network.intercept") then
							continue
						end
						flag4 = true
						table.insert(list4, "gui_scan:" .. child.Name)

						local function fn27()
							child:Destroy()
						end

						pcall(fn27)
					end
				end
			end

			local v7, v8, v9 = ipairs({
				"Cobalt",
				"cobalt",
				"COBALT",
				"CobaltAPI",
				"cobalt_api",
				"cobaltAPI",
				"CobaltPlugin",
				"cobalt_plugin",
				"CobaltPlugins",
				"cobalt_plugins",
				"CobaltUI",
				"cobalt_ui",
				"CobaltNetwork",
				"cobalt_network",
				"CobaltMonitor",
				"cobalt_monitor",
				"CobaltIntercept",
				"cobalt_intercept",
				"CobaltLog",
				"cobalt_log",
				"CobaltHook",
				"cobalt_hook",
				"CobaltInitialized",
				"CobaltAutoExecuted",
				"COBALT_LATEST_URL",
				"_Cobalt",
				"_cobalt",
				"__Cobalt",
				"__cobalt",
				"wax",
			})

			for _, v10 in v7, v8, v9 do
				if rawget({}, v10) ~= nil then
					flag4 = true
					table.insert(list4, "_G." .. v10)
				end

				if getgenv and rawget(getgenv(), v10) ~= nil then
					flag4 = true
					table.insert(list4, "getgenv." .. v10)
				end

				if type({}) == "table" and rawget({}, v10) ~= nil then
					flag4 = true
					table.insert(list4, "shared." .. v10)
				end
			end

			local function fn27()
				local v10 = getmetatable(game)

				if v10 then
					if v10.__index and type(v10.__index) == "function" and debug and debug.info then
						local ok, text2 = pcall(debug.info, v10.__index, "s")

						if ok and text2 and type(text2) == "string" then
							local str3 = text2:lower()

							if not str3:find("%[c%]") and not str3:find("builtin") and not str3:find("native") then
								local remoteEvent = Instance.new("RemoteEvent")

								if remoteEvent.FireServer ~= remoteEvent.FireServer then
									if not flag5 then
										flag4 = true
									end

									table.insert(list4, "mt_index_remote_hook")
								end

								table.insert(list4, "mt_index_lua_source:" .. tostring(text2):sub(1, 40))
							end
						end
					end

					if v10.__newindex and type(v10.__newindex) == "function" and debug and debug.info then
						local ok, text2 = pcall(debug.info, v10.__newindex, "s")

						if ok and text2 and type(text2) == "string" then
							local str3 = text2:lower()

							if not str3:find("%[c%]") and not str3:find("builtin") and not str3:find("native") then
								table.insert(list4, "mt_newindex_lua_source")
							end
						end

						return
					end
				end
			end

			pcall(fn27)

			pcall(function()
				if debug then
					if debug.info then
						local remoteEvent = Instance.new("RemoteEvent")
						local fireServer = remoteEvent.FireServer

						if fireServer and type(fireServer) == "function" then
							local ok, text2 = pcall(debug.info, fireServer, "s")

							if ok and text2 and type(text2) == "string" then
								local str3 = text2:lower()

								if not str3:find("%[c%]") and not str3:find("builtin") and not str3:find("native") then
									if remoteEvent.FireServer ~= remoteEvent.FireServer then
										if not flag5 then
											flag4 = true
										end

										table.insert(list4, "fireserver_wrapped")
									else
										table.insert(list4, "fireserver_lua_source")
									end
								end
							end
						end

						local remoteFunction = Instance.new("RemoteFunction")
						local invokeServer = remoteFunction.InvokeServer

						if invokeServer and type(invokeServer) == "function" then
							local ok, text2 = pcall(debug.info, invokeServer, "s")

							if ok and text2 and type(text2) == "string" then
								local str3 = text2:lower()

								if not str3:find("%[c%]") and not str3:find("builtin") and not str3:find("native") then
									if remoteFunction.InvokeServer ~= remoteFunction.InvokeServer then
										if not flag5 then
											flag4 = true
										end

										table.insert(list4, "invokeserver_wrapped")
										return
									end

									table.insert(list4, "invokeserver_lua_source")
									return
								end
							end
						end

						return
					end

					return
				end
			end)

			local function fn28()
				if debug then
					if debug.info then
						local v10 = getmetatable(game)

						if v10 and v10.__namecall and type(v10.__namecall) == "function" then
							local ok, text2 = pcall(debug.info, v10.__namecall, "s")

							if ok and text2 and type(text2) == "string" then
								local str3 = text2:lower()
								if not str3:find("%[c%]") and not str3:find("builtin") and not str3:find("native") then
									table.insert(list4, "namecall_lua_source")
									return
								end
							end
						end

						return
					end

					return
				end
			end

			pcall(fn28)

			pcall(function()
				if isfile and readfile then
					for _, v10 in ipairs({
						"cobalt_log.txt",
						"cobalt_logs.txt",
						"cobalt_dump.txt",
						"CobaltLog.txt",
						"CobaltLogs.txt",
						"remote_log.txt",
						"remote_logs.txt",
						"network_log.txt",
						"network_logs.txt",
						"intercept_log.txt",
						"intercept_logs.txt",
					}) do
						local ok, result = pcall(isfile, v10)

						if ok and result then
							flag4 = true
							table.insert(list4, "logfile:" .. v10)
						end
					end

					return
				end
			end)

			local function fn29()
				if restorefunction then
					if type(restorefunction) ~= "function" then
						return
					end

					if not flag5 then
						local remoteEvent = Instance.new("RemoteEvent")
						local fireServer = remoteEvent.FireServer

						if pcall(restorefunction, remoteEvent.FireServer) then
							if fireServer ~= remoteEvent.FireServer then
								flag4 = true
								table.insert(list4, "fireserver_hooked_restorable")
								return
							end

							return
						end
					end

					return
				end
			end

			pcall(fn29)

			if #list4 > 0 then
				for _, v10 in ipairs(list4) do
					table.insert(list2, v10)
				end

				local flag6 = false

				for _, v10 in ipairs(list3) do
					if v10 == "cobalt_spy" then
						flag6 = true
						break
					end
				end

				if not flag6 then
					table.insert(list3, "cobalt_spy")
					return
				end
			end
		end)

		local flag6 = false

		pcall(function()
			if debug and debug.getupvalue then
				local v6, v7 = debug.getupvalue(loadstring, 1)

				if v6 ~= nil or v7 ~= nil then
					table.insert(list3, "loadstring_upvalue_hook")
				end
			end

			if debug and debug.info then
				local text2 = debug.info(loadstring, "s")

				if text2 and type(text2) == "string" then
					local str3 = text2:lower()

					if not str3:find("%[C%]") and not str3:find("builtin") and not str3:find("native") and #text2 > 3 then
						local flag7 = false

						local function fn27()
							local chunk = loadstring("return function() return 97531 end")
							local text3 = type(chunk)

							if text3 == "function" then
								local fn28 = chunk()
								if type(fn28) == "function" and fn28() == 97531 then
									flag7 = true
									return
								end
							end
						end

						pcall(fn27)

						if not flag7 then
							flag4 = true
							table.insert(list3, "loadstring_lua_source")
						else
							flag6 = true
						end
					end
				end
			end

			local value = rawget({}, "loadstring")

			if value then
				if loadstring ~= value then
					flag4 = true
					table.insert(list3, "loadstring_replaced")
					return
				end

				return
			end
		end)

		pcall(function()
			if debug then
				if debug.getinfo then
					if flag5 then
						return
					end
					local ok, result = pcall(debug.getinfo, debug.getinfo)

					if ok and result then
						if result.what ~= "C" then
							flag4 = true
							table.insert(list3, "getinfo_self_hooked")
							return
						end

						return
					end

					return
				end

				return
			end
		end)

		pcall(function()
			if clonefunction then
				if type(clonefunction) ~= "function" then
					return
				end
				local ok, result = pcall(clonefunction, print)
				if ok and type(result) == "function" then
					return
				end
				flag4 = true
				table.insert(list3, "clonefunction_broken")
				return
			end
		end)

		pcall(function()
			if hookfunction then
				if type(hookfunction) ~= "function" then
					return
				end

				if restorefunction then
					if type(restorefunction) ~= "function" then
						return
					end

					local function fn27()
						return 91827
					end

					if pcall(hookfunction, fn27, function()
						return 91827 + 1
					end) and fn27() == 91828 then
						pcall(restorefunction, fn27)
						if fn27() == 91827 then
							return
						end

						if not flag5 then
							flag4 = true
							table.insert(list3, "restorefn_broken")
							return
						end
					end

					return
				end

				return
			end
		end)

		pcall(function()
			if identifyexecutor then
				if type(identifyexecutor) ~= "function" then
					return
				end

				if flag5 then
					return
				end

				if debug and debug.getinfo then
					local ok, result = pcall(debug.getinfo, identifyexecutor)

					if ok and result then
						if result.what ~= "C" then
							flag4 = true
							table.insert(list3, "identifyexecutor_hooked")
							return
						end

						return
					end
				end

				return
			end
		end)

		pcall(function()
			if getfenv then
				local ok, tbl8 = pcall(getfenv, 0)

				if ok and type(tbl8) == "table" then
					local v6 = getmetatable(tbl8)

					if v6 and v6.__index and type(v6.__index) == "function" then
						local ok2, result = pcall(v6.__index, tbl8, "loadstring")

						if ok2 then
							if result == nil then
								return
							end

							if result ~= loadstring then
								flag4 = true
								table.insert(list3, "env_metatable_hook")
								return
							end
						end
					end

					return
				end

				table.insert(list3, "getfenv_tampered")
				return
			end
		end)

		pcall(function()
			if debug then
				if debug.gethook and debug.gethook() then
					pcall(function()
						debug.sethook(nil)
					end)

					flag4 = true
					table.insert(list3, "debug_hook_active")
					return
				end

				return
			end
		end)

		pcall(function()
			local text2 = string.char(65, 66, 67)

			if text2 ~= "ABC" then
				flag4 = true

				if text2 ~= "ABC" then
					table.insert(list3, "string_char_hooked")
				end
			end

			string.byte("A")

			if table.concat({ "A", "B", "C" }) ~= "ABC" then
				flag4 = true
				table.insert(list3, "table_concat_hooked")
				return
			end
		end)

		if flag4 then
			pcall(function()
				local HttpService2 = game:GetService("HttpService")
				local hwid

				local function fn27()
					if gethwid then
						hwid = gethwid()
					end

					if not hwid and getexecutorhwid then
						hwid = getexecutorhwid()
					end

					if not hwid and syn and syn.hwid then
						hwid = syn.hwid
					end

					if not hwid and KRNL_HWID then
						hwid = KRNL_HWID
					end

					if not hwid then
						local ok, result = pcall(function()
							return game:GetService("RbxAnalyticsService"):GetClientId()
						end)

						if ok and result then
							hwid = result
							return
						end
					end
				end

				pcall(fn27)
				local str3 = "unknown"

				local function fn28()
					if identifyexecutor then
						str3 = identifyexecutor()
						return
					end

					if getexecutorname then
						str3 = getexecutorname()
						return
					end

					if syn then
						str3 = "Synapse"
						return
					end

					if KRNL_LOADED then
						str3 = "KRNL"
						return
					end

					if fluxus then
						str3 = "Fluxus"
						return
					end
				end

				pcall(fn28)
				local userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId

				local json = HttpService2:JSONEncode({
					hwid = hwid,
					pid = userId,
					pn = game.Players.LocalPlayer and game.Players.LocalPlayer.Name,
					gid = game.PlaceId,
					exec = str3,
					dm = list3,
					fl = list2,
					ts = os.time(),
				})

				local request_

				if syn then
					request_ = syn.request

					if request_ then
						if request_ then
							request_({
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
								Body = json,
							})

							return
						end
					elseif http then
						request_ = http.request

						if request_ then
							if request_ then
								request_({
									Url = tbl4.API_URL .. "/report/crack",
									Method = "POST",
									Headers = { ["Content-Type"] = "application/json" },
									Body = json,
								})

								return
							end
						else
							request_ = http_request

							if request_ then
								if request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = json,
									})

									return
								end
							else
								request_ = request

								if request_ then
									if request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = json,
										})

										return
									end
								else
									request_ = fluxus

									if request_ then
										request_ = fluxus.request

										if request_ then
											request_({
												Url = tbl4.API_URL .. "/report/crack",
												Method = "POST",
												Headers = { ["Content-Type"] = "application/json" },
												Body = json,
											})

											return
										end
									elseif request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = json,
										})

										return
									end
								end
							end
						end
					else
						request_ = http_request

						if request_ then
							if request_ then
								request_({
									Url = tbl4.API_URL .. "/report/crack",
									Method = "POST",
									Headers = { ["Content-Type"] = "application/json" },
									Body = json,
								})

								return
							end
						else
							request_ = request

							if request_ then
								if request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = json,
									})

									return
								end
							else
								request_ = fluxus

								if request_ then
									request_ = fluxus.request

									if request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = json,
										})

										return
									end
								elseif request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = json,
									})

									return
								end
							end
						end
					end
				elseif http then
					request_ = http.request

					if request_ then
						if request_ then
							request_({
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
								Body = json,
							})

							return
						end
					else
						request_ = http_request

						if request_ then
							if request_ then
								request_({
									Url = tbl4.API_URL .. "/report/crack",
									Method = "POST",
									Headers = { ["Content-Type"] = "application/json" },
									Body = json,
								})

								return
							end
						else
							request_ = request

							if request_ then
								if request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = json,
									})

									return
								end
							else
								request_ = fluxus

								if request_ then
									request_ = fluxus.request

									if request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = json,
										})

										return
									end
								elseif request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = json,
									})

									return
								end
							end
						end
					end
				else
					request_ = http_request

					if request_ then
						if request_ then
							request_({
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
								Body = json,
							})

							return
						end
					else
						request_ = request

						if request_ then
							if request_ then
								request_({
									Url = tbl4.API_URL .. "/report/crack",
									Method = "POST",
									Headers = { ["Content-Type"] = "application/json" },
									Body = json,
								})

								return
							end
						else
							request_ = fluxus

							if request_ then
								request_ = fluxus.request

								if request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = json,
									})

									return
								end
							elseif request_ then
								request_({
									Url = tbl4.API_URL .. "/report/crack",
									Method = "POST",
									Headers = { ["Content-Type"] = "application/json" },
									Body = json,
								})

								return
							end
						end
					end
				end
			end)

			warn("[SixSense] Environment check failed. Aborting.")
			return
		end

		tbl5:log("security", "environment checks passed")

		fn3 = function(callback)
			local tbl8 = {}

			local function fn27(tableValue3)
				if type(tableValue3) == "table" and not tbl8[tableValue3] then
					tbl8[tableValue3] = true
					callback(tableValue3)
					return
				end
			end

			fn27({}, 345038200)

			if getgenv then
				local ok, result = pcall(getgenv)

				if ok then
					fn27(result, 345038200)
				end
			end

			fn27({}, 345038200)
		end

		local flag7 = false

		fn3(function(arg)
			if arg.SIXSENSE_LOADED ~= true then
				if arg.SIXSENSE_LOADER_ACTIVE ~= true then
					return
				end
				flag7 = true
				return
			end

			flag7 = true
		end)

		if flag7 then
			tbl5:error("already-loaded", "sixsense already loaded, rejoin before executing again")
			error("[sixsense] already loaded, rejoin before executing again", 0)
		end

		fn3(function(arg)
			arg.SIXSENSE_LOADER_ACTIVE = true
		end)

		HttpService = game:GetService("HttpService")
		local Players = game:GetService("Players")
		localPlayer = Players.LocalPlayer
		local MarketplaceService = game:GetService("MarketplaceService")

		tbl6 = {
			E001 = "E001",
			E002 = "E002",
			E003 = "E003",
			E004 = "E004",
			E101 = "E101",
			E102 = "E102",
			E103 = "E103",
			E104 = "E104",
			E105 = "E105",
			E201 = "E201",
			E202 = "E202",
			E203 = "E203",
			E204 = "E204",
			E205 = "E205",
			E206 = "E206",
			E207 = "E207",
			E208 = "E208",
			E209 = "E209",
			E210 = "E210",
			E501 = "E501",
			E301 = "E301",
			E302 = "E302",
			E303 = "E303",
			E304 = "E304",
			E401 = "E401",
			E402 = "E402",
			E403 = "E403",
		}

		local tbl8 = {
			KEY_NOT_FOUND = tbl6.E201,
			KEY_INVALID = tbl6.E201,
			INVALID_KEY = tbl6.E201,
			KEY_DOES_NOT_EXIST = tbl6.E201,
			KEY_EXPIRED = tbl6.E202,
			EXPIRED = tbl6.E202,
		}

		tbl8.KEY_IS_EXPIRED = tbl6.E202
		local e203 = tbl6.E203
		local n4 = now % 4294967296 - now % 4294967296 % 1
		local n5 = bit32.band(n4, 4294967295)
		local n6 = bit32.band(n5, 65535)
		local n7 = bit32.band(15686 * n6 + bit32.lshift(bit32.band(15686 * bit32.rshift(n5, 16) + 50590 * n6, 65535), 16), 4294967295)
		local n8 = n7 % 4294967296 - n7 % 4294967296 % 1
		local n9 = bit32.band(bit32.bnot(n4), 4294967295)
		local n10 = bit32.band(n9, 65535)
		local n11 = bit32.band(15686 * n10 + bit32.lshift(bit32.band(15686 * bit32.rshift(n9, 16) + 50590 * n10, 65535), 16), 4294967295)
		local n12 = 3890016461 + n3 + n8 + n11 % 4294967296 - n11 % 4294967296 % 1
		local n13 = n12 % 4294967296 - n12 % 4294967296 % 1
		tbl8.KEY_NOT_REDEEMED = e203
		tbl8.NOT_REDEEMED = tbl6.E203
		tbl8.NEED_REDEEM = tbl6.E203
		tbl8.REDEEM_REQUIRED = tbl6.E203
		tbl8.HWID_MISMATCH = tbl6.E204
		tbl8.HWID_CONFLICT = tbl6.E204
		tbl8.DEVICE_MISMATCH = tbl6.E204
		tbl8.WRONG_DEVICE = tbl6.E204
		tbl8.ALREADY_BOUND = tbl6.E204
		tbl8.KEY_BANNED = tbl6.E205
		tbl8.BANNED = tbl6.E205
		tbl8.KEY_DISABLED = tbl6.E205
		tbl8.BLACKLISTED = tbl6.E205
		tbl8.USER_BANNED = tbl6.E205
		tbl8.HWID_BANNED = tbl6.E205
		tbl8.IP_BANNED = tbl6.E205
		tbl8.ROBLOX_BANNED = tbl6.E205
		tbl8.DEVICE_BANNED = tbl6.E205
		tbl8.GAME_NOT_SUPPORTED = tbl6.E206
		local n14 = n13 + 80151396
		local n15 = n14 % 4294967296 - n14 % 4294967296 % 1
		tbl8.UNSUPPORTED_GAME = tbl6.E206
		tbl8.GAME_NOT_ALLOWED = tbl6.E206
		tbl8.GAME_LOCKED = tbl6.E207
		tbl8.KEY_GAME_LOCKED = tbl6.E207
		tbl8.GAME_MISMATCH = tbl6.E207
		tbl8.RESELLER_SUSPENDED = tbl6.E208
		tbl8.KEY_DEACTIVATED = tbl6.E209
		tbl8.DEACTIVATED = tbl6.E209
		tbl8.ORIGIN_NOT_ALLOWED = tbl6.E210
		tbl8.MAINTENANCE = tbl6.E501
		tbl8.UNDER_MAINTENANCE = tbl6.E501
		tbl8.INVALID_REQUEST = tbl6.E003
		tbl8.BAD_REQUEST = tbl6.E003
		tbl8.MISSING_FIELDS = tbl6.E003
		tbl8.RATE_LIMITED = tbl6.E004
		tbl8.TOO_MANY_REQUESTS = tbl6.E004

		local function fn27(tableValue3)
			local message = type(tableValue3) == "table" and (tableValue3.message or tableValue3.reason)
			if type(message) ~= "string" then
				return nil
			end
			local match, v6, text2 = message:match("^(%[[%a%-]+%]) code (0x%x%x%x%x%x%x%x%x)(.*)$")

			if match ~= "[auto-banned]" then
				if match == "[banned]" then
					if text2 == "" then
						return match .. " code " .. v6 .. "\nIf you think this was a mistake, open a ticket on Discord."
					end

					if text2:match("^%s") then
						return match .. " code " .. v6 .. "\nIf you think this was a mistake, open a ticket on Discord."
					end
				end

				return nil
			elseif text2 ~= "" then
				if text2:match("^%s") then
					return match .. " code " .. v6 .. "\nIf you think this was a mistake, open a ticket on Discord."
				end
				return nil
			end

			return match .. " code " .. v6 .. "\nIf you think this was a mistake, open a ticket on Discord."
		end

		fn4 = function(arg)
			if fn27(arg) then
				return tbl6.E205
			end
			local v6 = tbl8[arg.error]
			if v6 then
				return v6
			end
			return tbl6.E201
		end

		fn5 = function(arg)
			return {
				Title = "User Banned",
				Description = fn27(arg) or "You are banned from using SixSense.\nIf you think this was a mistake, open a ticket on Discord.",
				Time = 20,
			}
		end

		local list4 = {}

		local function fn28(arg)
			if arg then
				for _, v6 in ipairs(list4) do
					if v6 ~= arg then
						continue
					end
					return true
				end

				return false
			end

			return false
		end

		local function fn29(arg)
			if arg then
				table.insert(list4, arg)

				while 100 < #list4 do
					table.remove(list4, 1)
				end

				return
			end
		end

		local httpGet

		if not rawget({}, "request") and not rawget({}, "http_request") and not (rawget({}, "syn") and rawget({}, "syn").request) and not (rawget({}, "http") and rawget({}, "http").request) and rawget({}, "fluxus") then
			local request_ = rawget({}, "fluxus").request
		end

		pcall(function()
			httpGet = game.HttpGet
		end)

		local function fn30(text2)
			if text2 then
				if type(text2) ~= "string" then
					return nil
				end
				local str3 = text2:gsub("%s+", "")
				if #str3 == 64 and str3:match("^[0-9a-fA-F]+$") then
					return str3:lower()
				end
				local list5, str4

				if not (#str3 >= 43) then
					if #str3 == 32 and not str3:match("^[0-9a-fA-F]+$") then
						list5 = {}

						for i = 1, 32 do
							list5[i] = string.format("%02x", string.byte(str3, i))
						end

						return table.concat(list5)
					end

					if #str3 > 64 and str3:match("^[0-9a-fA-F]+$") then
						str4 = str3:sub(1, 64)
						return str4:lower()
					end
					return str3:lower()
				end

				if #str3 <= 48 then
					local v6

					local function fn31()
						if crypt and base64_decode then
							v6 = base64_decode(str3)
							return
						end
					end

					pcall(fn31)
					local list6

					if not v6 then
						local function fn32()
						end

						pcall(fn32)

						if v6 then
							if #v6 ~= 32 then
								if #str3 == 32 and not str3:match("^[0-9a-fA-F]+$") then
									list5 = {}

									for i = 1, 32 do
										list5[i] = string.format("%02x", string.byte(str3, i))
									end

									return table.concat(list5)
								end

								if #str3 > 64 and str3:match("^[0-9a-fA-F]+$") then
									str4 = str3:sub(1, 64)
									return str4:lower()
								end
								return str3:lower()
							end

							list6 = {}

							for i = 1, #v6 do
								list6[i] = string.format("%02x", string.byte(v6, i))
							end

							return table.concat(list6)
						end

						if #str3 == 32 and not str3:match("^[0-9a-fA-F]+$") then
							list5 = {}

							for i = 1, 32 do
								list5[i] = string.format("%02x", string.byte(str3, i))
							end

							return table.concat(list5)
						end

						if #str3 > 64 and str3:match("^[0-9a-fA-F]+$") then
							str4 = str3:sub(1, 64)
							return str4:lower()
						end
						return str3:lower()
					end

					if v6 then
						if #v6 ~= 32 then
							if #str3 == 32 and not str3:match("^[0-9a-fA-F]+$") then
								list5 = {}

								for i = 1, 32 do
									list5[i] = string.format("%02x", string.byte(str3, i))
								end

								return table.concat(list5)
							end

							if #str3 > 64 and str3:match("^[0-9a-fA-F]+$") then
								str4 = str3:sub(1, 64)
								return str4:lower()
							end
							return str3:lower()
						end

						list6 = {}

						for i = 1, #v6 do
							list6[i] = string.format("%02x", string.byte(v6, i))
						end

						return table.concat(list6)
					end

					if #str3 == 32 and not str3:match("^[0-9a-fA-F]+$") then
						list5 = {}

						for i = 1, 32 do
							list5[i] = string.format("%02x", string.byte(str3, i))
						end

						return table.concat(list5)
					end

					if #str3 > 64 and str3:match("^[0-9a-fA-F]+$") then
						str4 = str3:sub(1, 64)
						return str4:lower()
					end
					return str3:lower()
				end

				if #str3 == 32 and not str3:match("^[0-9a-fA-F]+$") then
					list5 = {}

					for i = 1, 32 do
						list5[i] = string.format("%02x", string.byte(str3, i))
					end

					return table.concat(list5)
				end

				if #str3 > 64 and str3:match("^[0-9a-fA-F]+$") then
					return str3:sub(1, 64):lower()
				end
				return str3:lower()
			end

			return nil
		end

		fn22(function(list5, arg)
			local list6 = {}
			local v6

			if type(crypt) ~= "table" then
				v6 = nil
			else
				v6 = crypt or nil
			end

			local v7, n16, fn31, n17, n18, n19, n20, fn32, n21, fn33

			if type(syn) ~= "table" then
				v7 = nil

				if v6 then
					if type(v6.hmac) == "function" then
						n16 = #list6 + 1

						fn31 = function(arg2, arg3)
							return v6.hmac(arg2, arg3, "sha256")
						end

						list6[n16] = fn31
						n17 = #list6 + 1

						list6[n17] = function(arg2, arg3)
							return v6.hmac("sha256", arg2, arg3)
						end

						n18 = #list6 + 1

						list6[n18] = function(arg2, arg3)
							return v6.hmac(arg3, arg2, "sha256")
						end

						n19 = #list6 + 1

						list6[n19] = function(arg2, arg3)
							return v6.hmac(arg3, arg2)
						end

						if v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
							n20 = #list6 + 1

							fn32 = function(arg2, arg3)
								return v7.crypt.hmac("sha256", arg2, arg3)
							end

							list6[n20] = fn32
							n21 = #list6 + 1

							fn33 = function(arg2, arg3)
								local hmac = v7.crypt.hmac
								return hmac(arg2, arg3, "sha256")
							end

							list6[n21] = fn33
						end
					elseif v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
						n20 = #list6 + 1

						fn32 = function(arg2, arg3)
							return v7.crypt.hmac("sha256", arg2, arg3)
						end

						list6[n20] = fn32
						n21 = #list6 + 1

						fn33 = function(arg2, arg3)
							local hmac = v7.crypt.hmac
							return hmac(arg2, arg3, "sha256")
						end

						list6[n21] = fn33
					end
				elseif v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
					n20 = #list6 + 1

					fn32 = function(arg2, arg3)
						return v7.crypt.hmac("sha256", arg2, arg3)
					end

					list6[n20] = fn32
					n21 = #list6 + 1

					fn33 = function(arg2, arg3)
						local hmac = v7.crypt.hmac
						return hmac(arg2, arg3, "sha256")
					end

					list6[n21] = fn33
				end
			else
				if syn then
					v7 = syn

					if v6 then
						if type(v6.hmac) == "function" then
							n16 = #list6 + 1

							fn31 = function(arg2, arg3)
								return v6.hmac(arg2, arg3, "sha256")
							end

							list6[n16] = fn31
							n17 = #list6 + 1

							list6[n17] = function(arg2, arg3)
								return v6.hmac("sha256", arg2, arg3)
							end

							n18 = #list6 + 1

							list6[n18] = function(arg2, arg3)
								return v6.hmac(arg3, arg2, "sha256")
							end

							n19 = #list6 + 1

							list6[n19] = function(arg2, arg3)
								return v6.hmac(arg3, arg2)
							end

							if v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
								n20 = #list6 + 1

								fn32 = function(arg2, arg3)
									return v7.crypt.hmac("sha256", arg2, arg3)
								end

								list6[n20] = fn32
								n21 = #list6 + 1

								fn33 = function(arg2, arg3)
									local hmac = v7.crypt.hmac
									return hmac(arg2, arg3, "sha256")
								end

								list6[n21] = fn33
							end
						elseif v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
							n20 = #list6 + 1

							fn32 = function(arg2, arg3)
								return v7.crypt.hmac("sha256", arg2, arg3)
							end

							list6[n20] = fn32
							n21 = #list6 + 1

							fn33 = function(arg2, arg3)
								local hmac = v7.crypt.hmac
								return hmac(arg2, arg3, "sha256")
							end

							list6[n21] = fn33
						end
					elseif v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
						n20 = #list6 + 1

						fn32 = function(arg2, arg3)
							return v7.crypt.hmac("sha256", arg2, arg3)
						end

						list6[n20] = fn32
						n21 = #list6 + 1

						fn33 = function(arg2, arg3)
							local hmac = v7.crypt.hmac
							return hmac(arg2, arg3, "sha256")
						end

						list6[n21] = fn33
					end
				else
					v7 = nil

					if v6 then
						if type(v6.hmac) == "function" then
							n16 = #list6 + 1

							fn31 = function(arg2, arg3)
								return v6.hmac(arg2, arg3, "sha256")
							end

							list6[n16] = fn31

							list6[#list6 + 1] = function(arg2, arg3)
								return v6.hmac("sha256", arg2, arg3)
							end

							list6[#list6 + 1] = function(arg2, arg3)
								return v6.hmac(arg3, arg2, "sha256")
							end

							list6[#list6 + 1] = function(arg2, arg3)
								return v6.hmac(arg3, arg2)
							end

							if v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
								n20 = #list6 + 1

								fn32 = function(arg2, arg3)
									return v7.crypt.hmac("sha256", arg2, arg3)
								end

								list6[n20] = fn32
								n21 = #list6 + 1

								fn33 = function(arg2, arg3)
									local hmac = v7.crypt.hmac
									return hmac(arg2, arg3, "sha256")
								end

								list6[n21] = fn33
							end
						elseif v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
							n20 = #list6 + 1

							fn32 = function(arg2, arg3)
								return v7.crypt.hmac("sha256", arg2, arg3)
							end

							list6[n20] = fn32
							n21 = #list6 + 1

							fn33 = function(arg2, arg3)
								local hmac = v7.crypt.hmac
								return hmac(arg2, arg3, "sha256")
							end

							list6[n21] = fn33
						end
					elseif v7 and type(v7.crypt) == "table" and type(v7.crypt.hmac) == "function" then
						n20 = #list6 + 1

						fn32 = function(arg2, arg3)
							return v7.crypt.hmac("sha256", arg2, arg3)
						end

						list6[n20] = fn32
						n21 = #list6 + 1

						fn33 = function(arg2, arg3)
							local hmac = v7.crypt.hmac
							return hmac(arg2, arg3, "sha256")
						end

						list6[n21] = fn33
					end
				end
			end

			for _, v8 in ipairs(list6) do
				local ok, result = pcall(v8, "The quick brown fox jumps over the lazy dog", "key")

				if ok then
					if fn30(result) ~= "f7bc83f430538424b13298e6aa6fb143ef4d59a14946175997479dbc2d1a3cd8" then
						continue
					end
					local ok2, result2 = pcall(v8, arg, list5)
					if ok2 then
						return fn30(result2)
					end
				end
			end

			local list7 = {}

			if v6 then
				local n22, n23, n24

				if type(v6.hash) ~= "function" then
					if v7 and type(v7.crypt) == "table" and type(v7.crypt.hash) == "function" then
						n22 = #list7 + 1

						list7[n22] = function(arg2)
							return v7.crypt.hash(arg2, "sha256")
						end

						n23 = #list7 + 1

						list7[n23] = function(arg2)
							return v7.crypt.hash("sha256", arg2)
						end

						n24 = #list7 + 1

						list7[n24] = function(arg2)
							return v7.crypt.hash(arg2)
						end
					end
				else
					list7[#list7 + 1] = function(arg2)
						return v6.hash(arg2, "sha256")
					end

					local n25 = #list7 + 1

					local function fn34(arg2)
						return v6.hash("sha256", arg2)
					end

					list7[n25] = fn34

					list7[#list7 + 1] = function(arg2)
						return v6.hash(arg2)
					end

					if v7 and type(v7.crypt) == "table" and type(v7.crypt.hash) == "function" then
						n22 = #list7 + 1

						list7[n22] = function(arg2)
							return v7.crypt.hash(arg2, "sha256")
						end

						n23 = #list7 + 1

						list7[n23] = function(arg2)
							return v7.crypt.hash("sha256", arg2)
						end

						n24 = #list7 + 1

						list7[n24] = function(arg2)
							return v7.crypt.hash(arg2)
						end
					end
				end
			elseif v7 and type(v7.crypt) == "table" and type(v7.crypt.hash) == "function" then
				list7[#list7 + 1] = function(arg2)
					return v7.crypt.hash(arg2, "sha256")
				end

				list7[#list7 + 1] = function(arg2)
					return v7.crypt.hash("sha256", arg2)
				end

				list7[#list7 + 1] = function(arg2)
					return v7.crypt.hash(arg2)
				end
			end

			local fn34

			for _, v8 in ipairs(list7) do
				local ok, result = pcall(v8, "abc")
				if ok and fn30(result) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad" then
					fn34 = v8
					break
				end
			end

			if fn34 then
				local ok, list8 = pcall(function()
					local list8 = list5

					if #list5 > 64 then
						local text2 = fn30(fn34(list5))
						list8 = ""

						for i = 1, #text2, 2 do
							list8 ..= string.char(tonumber(text2:sub(i, i + 1), 16))
						end
					end

					if #list8 < 64 then
						list8 ..= string.rep("\0", 64 - #list8)
					end

					local str3 = ""
					local str4 = ""

					for i = 1, 64 do
						local n22 = string.byte(list8, i) or 0
						str3 ..= string.char(bit32.bxor(n22, 54))
						str4 ..= string.char(bit32.bxor(n22, 92))
					end

					local text2 = fn30(fn34(str3 .. arg))
					local str5 = ""

					for i = 1, #text2, 2 do
						str5 ..= string.char(tonumber(text2:sub(i, i + 1), 16))
					end

					return fn30(fn34(str4 .. str5)):lower()
				end)

				if ok and list8 and type(list8) == "string" and #list8 == 64 then
					return list8
				end
			end

			return nil
		end)

		fn6 = fn22(function(tableValue3, arg)
			if tableValue3 then
				if type(tableValue3) ~= "table" then
					return false, "Invalid response structure"
				end

				local ok, result = pcall(function()
					return game:GetService("HttpService"):JSONDecode(arg)
				end)

				if ok then
					if type(result) ~= "table" then
						return false, tbl6.E003, "invalid_json"
					end
					return true, "Server grant response"
				end

				return false, tbl6.E003, "invalid_json"
			end

			return false, "Invalid response structure"
		end)

		fn7 = function(text2)
			if text2 and type(text2) == "string" then
				if #text2 ~= 0 then
					local ok, list5 = pcall(function()
						local gsub = text2:gsub("-", "+"):gsub("_", "/")

						while #gsub % 4 ~= 0 do
							gsub ..= "="
						end

						local v6
						local n16, tbl9, n17, n18, list5, n19, list6, list7, fn31, ok, result, gsub2, gsub3, fn32, v7, v8, gsub4, fn33

						if crypt then
							v6 = nil

							if base64_decode then
								local function fn34()
									return base64_decode(gsub)
								end

								local ok2, result2 = pcall(fn34)
								v6 = nil

								if ok2 then
									v6 = nil
									v6 = result2 or v6
								end

								if v6 then
									if not (#v6 < 5) then
										n16 = #v6
										tbl9 = {}

										for i = 1, n16 do
											tbl9[i] = 0
										end

										for i = 0, n16 - 1 do
											n17 = i + 1
											n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
											tbl9[n17] = n18
										end

										list5 = {}

										for i = 5, n16 do
											n19 = #list5 + 1
											list5[n19] = tbl9[i]
										end

										list6 = {}

										for i = 1, #"sixsense_url_key_2026" do
											list6[i] = string.byte("sixsense_url_key_2026", i)
										end

										list7 = {}

										for i = 1, #list5 do
											list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
										end

										return table.concat(list7)
									end

									return nil
								end

								if gsub then
									if gsub.decode then
										fn31 = function()
											local decode = gsub.decode
											return decode(gsub)
										end

										ok, result = pcall(fn31)

										if ok then
											v6 = result or v6
										end

										if v6 then
											if not (#v6 < 5) then
												n16 = #v6
												tbl9 = {}

												for i = 1, n16 do
													tbl9[i] = 0
												end

												for i = 0, n16 - 1 do
													n17 = i + 1
													n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
													tbl9[n17] = n18
												end

												list5 = {}

												for i = 5, n16 do
													n19 = #list5 + 1
													list5[n19] = tbl9[i]
												end

												list6 = {}

												for i = 1, #"sixsense_url_key_2026" do
													list6[i] = string.byte("sixsense_url_key_2026", i)
												end

												list7 = {}

												for i = 1, #list5 do
													list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
												end

												return table.concat(list7)
											end

											return nil
										end

										gsub2 = gsub
										gsub = string.gsub
										gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
										gsub3 = gsub.gsub

										fn32 = function(text3)
											if text3 == "=" then
												return ""
											end
											local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
											local str3 = ""

											for i = 6, 1, -1 do
												local str4

												if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
													str4 = "1"
												else
													str4 = "0"
												end

												str3 ..= str4
											end

											return str3
										end

										v7 = gsub3(gsub, ".", fn32)
										v8 = v7
										gsub4 = v7.gsub

										fn33 = function(text3)
											if #text3 ~= 8 then
												return ""
											end
											local n20 = 0

											for i = 1, 8 do
												local n21

												if text3:sub(i, i) == "1" then
													n21 = 2 ^ (8 - i)
												else
													n21 = 0
												end

												n20 += n21
											end

											return string.char(n20)
										end

										v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

										if v6 then
											if not (#v6 < 5) then
												n16 = #v6
												tbl9 = {}

												for i = 1, n16 do
													tbl9[i] = 0
												end

												for i = 0, n16 - 1 do
													n17 = i + 1
													n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
													tbl9[n17] = n18
												end

												list5 = {}

												for i = 5, n16 do
													n19 = #list5 + 1
													list5[n19] = tbl9[i]
												end

												list6 = {}

												for i = 1, #"sixsense_url_key_2026" do
													list6[i] = string.byte("sixsense_url_key_2026", i)
												end

												list7 = {}

												for i = 1, #list5 do
													list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
												end

												return table.concat(list7)
											end

											return nil
										end

										return nil
									end

									gsub2 = gsub
									gsub = string.gsub
									gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
									gsub3 = gsub.gsub

									fn32 = function(text3)
										if text3 == "=" then
											return ""
										end
										local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
										local str3 = ""

										for i = 6, 1, -1 do
											local str4

											if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
												str4 = "1"
											else
												str4 = "0"
											end

											str3 ..= str4
										end

										return str3
									end

									v7 = gsub3(gsub, ".", fn32)
									v8 = v7
									gsub4 = v7.gsub

									fn33 = function(text3)
										if #text3 ~= 8 then
											return ""
										end
										local n20 = 0

										for i = 1, 8 do
											local n21

											if text3:sub(i, i) == "1" then
												n21 = 2 ^ (8 - i)
											else
												n21 = 0
											end

											n20 += n21
										end

										return string.char(n20)
									end

									v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

									if v6 then
										if not (#v6 < 5) then
											n16 = #v6
											tbl9 = {}

											for i = 1, n16 do
												tbl9[i] = 0
											end

											for i = 0, n16 - 1 do
												n17 = i + 1
												n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
												tbl9[n17] = n18
											end

											list5 = {}

											for i = 5, n16 do
												n19 = #list5 + 1
												list5[n19] = tbl9[i]
											end

											list6 = {}

											for i = 1, #"sixsense_url_key_2026" do
												list6[i] = string.byte("sixsense_url_key_2026", i)
											end

											list7 = {}

											for i = 1, #list5 do
												list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
											end

											return table.concat(list7)
										end

										return nil
									end

									return nil
								end

								gsub2 = gsub
								gsub = string.gsub
								gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
								gsub3 = gsub.gsub

								fn32 = function(text3)
									if text3 == "=" then
										return ""
									end
									local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
									local str3 = ""

									for i = 6, 1, -1 do
										local str4

										if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
											str4 = "1"
										else
											str4 = "0"
										end

										str3 ..= str4
									end

									return str3
								end

								v7 = gsub3(gsub, ".", fn32)
								v8 = v7
								gsub4 = v7.gsub

								fn33 = function(text3)
									if #text3 ~= 8 then
										return ""
									end
									local n20 = 0

									for i = 1, 8 do
										local n21

										if text3:sub(i, i) == "1" then
											n21 = 2 ^ (8 - i)
										else
											n21 = 0
										end

										n20 += n21
									end

									return string.char(n20)
								end

								v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

								if v6 then
									if not (#v6 < 5) then
										n16 = #v6
										tbl9 = {}

										for i = 1, n16 do
											tbl9[i] = 0
										end

										for i = 0, n16 - 1 do
											n17 = i + 1
											n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
											tbl9[n17] = n18
										end

										list5 = {}

										for i = 5, n16 do
											n19 = #list5 + 1
											list5[n19] = tbl9[i]
										end

										list6 = {}

										for i = 1, #"sixsense_url_key_2026" do
											list6[i] = string.byte("sixsense_url_key_2026", i)
										end

										list7 = {}

										for i = 1, #list5 do
											list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
										end

										return table.concat(list7)
									end

									return nil
								end

								return nil
							end

							if v6 then
								if not (#v6 < 5) then
									n16 = #v6
									tbl9 = {}

									for i = 1, n16 do
										tbl9[i] = 0
									end

									for i = 0, n16 - 1 do
										n17 = i + 1
										n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
										tbl9[n17] = n18
									end

									list5 = {}

									for i = 5, n16 do
										n19 = #list5 + 1
										list5[n19] = tbl9[i]
									end

									list6 = {}

									for i = 1, #"sixsense_url_key_2026" do
										list6[i] = string.byte("sixsense_url_key_2026", i)
									end

									list7 = {}

									for i = 1, #list5 do
										list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
									end

									return table.concat(list7)
								end

								return nil
							end

							if gsub then
								if gsub.decode then
									fn31 = function()
										local decode = gsub.decode
										return decode(gsub)
									end

									ok, result = pcall(fn31)

									if ok then
										v6 = result or v6
									end

									if v6 then
										if not (#v6 < 5) then
											n16 = #v6
											tbl9 = {}

											for i = 1, n16 do
												tbl9[i] = 0
											end

											for i = 0, n16 - 1 do
												n17 = i + 1
												n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
												tbl9[n17] = n18
											end

											list5 = {}

											for i = 5, n16 do
												n19 = #list5 + 1
												list5[n19] = tbl9[i]
											end

											list6 = {}

											for i = 1, #"sixsense_url_key_2026" do
												list6[i] = string.byte("sixsense_url_key_2026", i)
											end

											list7 = {}

											for i = 1, #list5 do
												list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
											end

											return table.concat(list7)
										end

										return nil
									end

									gsub2 = gsub
									gsub = string.gsub
									gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
									gsub3 = gsub.gsub

									fn32 = function(text3)
										if text3 == "=" then
											return ""
										end
										local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
										local str3 = ""

										for i = 6, 1, -1 do
											local str4

											if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
												str4 = "1"
											else
												str4 = "0"
											end

											str3 ..= str4
										end

										return str3
									end

									v7 = gsub3(gsub, ".", fn32)
									v8 = v7
									gsub4 = v7.gsub

									fn33 = function(text3)
										if #text3 ~= 8 then
											return ""
										end
										local n20 = 0

										for i = 1, 8 do
											local n21

											if text3:sub(i, i) == "1" then
												n21 = 2 ^ (8 - i)
											else
												n21 = 0
											end

											n20 += n21
										end

										return string.char(n20)
									end

									v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

									if v6 then
										if not (#v6 < 5) then
											n16 = #v6
											tbl9 = {}

											for i = 1, n16 do
												tbl9[i] = 0
											end

											for i = 0, n16 - 1 do
												n17 = i + 1
												n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
												tbl9[n17] = n18
											end

											list5 = {}

											for i = 5, n16 do
												n19 = #list5 + 1
												list5[n19] = tbl9[i]
											end

											list6 = {}

											for i = 1, #"sixsense_url_key_2026" do
												list6[i] = string.byte("sixsense_url_key_2026", i)
											end

											list7 = {}

											for i = 1, #list5 do
												list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
											end

											return table.concat(list7)
										end

										return nil
									end

									return nil
								end

								gsub2 = gsub
								gsub = string.gsub
								gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
								gsub3 = gsub.gsub

								fn32 = function(text3)
									if text3 == "=" then
										return ""
									end
									local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
									local str3 = ""

									for i = 6, 1, -1 do
										local str4

										if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
											str4 = "1"
										else
											str4 = "0"
										end

										str3 ..= str4
									end

									return str3
								end

								v7 = gsub3(gsub, ".", fn32)
								v8 = v7
								gsub4 = v7.gsub

								fn33 = function(text3)
									if #text3 ~= 8 then
										return ""
									end
									local n20 = 0

									for i = 1, 8 do
										local n21

										if text3:sub(i, i) == "1" then
											n21 = 2 ^ (8 - i)
										else
											n21 = 0
										end

										n20 += n21
									end

									return string.char(n20)
								end

								v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

								if v6 then
									if not (#v6 < 5) then
										n16 = #v6
										tbl9 = {}

										for i = 1, n16 do
											tbl9[i] = 0
										end

										for i = 0, n16 - 1 do
											n17 = i + 1
											n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
											tbl9[n17] = n18
										end

										list5 = {}

										for i = 5, n16 do
											n19 = #list5 + 1
											list5[n19] = tbl9[i]
										end

										list6 = {}

										for i = 1, #"sixsense_url_key_2026" do
											list6[i] = string.byte("sixsense_url_key_2026", i)
										end

										list7 = {}

										for i = 1, #list5 do
											list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
										end

										return table.concat(list7)
									end

									return nil
								end

								return nil
							end

							gsub2 = gsub
							gsub = string.gsub
							gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
							gsub3 = gsub.gsub

							fn32 = function(text3)
								if text3 == "=" then
									return ""
								end
								local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
								local str3 = ""

								for i = 6, 1, -1 do
									local str4

									if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
										str4 = "1"
									else
										str4 = "0"
									end

									str3 ..= str4
								end

								return str3
							end

							v7 = gsub3(gsub, ".", fn32)
							v8 = v7
							gsub4 = v7.gsub

							fn33 = function(text3)
								if #text3 ~= 8 then
									return ""
								end
								local n20 = 0

								for i = 1, 8 do
									local n21

									if text3:sub(i, i) == "1" then
										n21 = 2 ^ (8 - i)
									else
										n21 = 0
									end

									n20 += n21
								end

								return string.char(n20)
							end

							v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

							if v6 then
								if not (#v6 < 5) then
									n16 = #v6
									tbl9 = {}

									for i = 1, n16 do
										tbl9[i] = 0
									end

									for i = 0, n16 - 1 do
										n17 = i + 1
										n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
										tbl9[n17] = n18
									end

									list5 = {}

									for i = 5, n16 do
										n19 = #list5 + 1
										list5[n19] = tbl9[i]
									end

									list6 = {}

									for i = 1, #"sixsense_url_key_2026" do
										list6[i] = string.byte("sixsense_url_key_2026", i)
									end

									list7 = {}

									for i = 1, #list5 do
										list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
									end

									return table.concat(list7)
								end

								return nil
							end

							return nil
						end

						if v6 then
							if not (#v6 < 5) then
								n16 = #v6
								tbl9 = {}

								for i = 1, n16 do
									tbl9[i] = 0
								end

								for i = 0, n16 - 1 do
									n17 = i + 1
									n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
									tbl9[n17] = n18
								end

								list5 = {}

								for i = 5, n16 do
									n19 = #list5 + 1
									list5[n19] = tbl9[i]
								end

								list6 = {}

								for i = 1, #"sixsense_url_key_2026" do
									list6[i] = string.byte("sixsense_url_key_2026", i)
								end

								list7 = {}

								for i = 1, #list5 do
									list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
								end

								return table.concat(list7)
							end

							return nil
						end

						if gsub then
							if gsub.decode then
								fn31 = function()
									local decode = gsub.decode
									return decode(gsub)
								end

								ok, result = pcall(fn31)

								if ok then
									v6 = result or v6
								end

								if v6 then
									if not (#v6 < 5) then
										n16 = #v6
										tbl9 = {}

										for i = 1, n16 do
											tbl9[i] = 0
										end

										for i = 0, n16 - 1 do
											n17 = i + 1
											n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
											tbl9[n17] = n18
										end

										list5 = {}

										for i = 5, n16 do
											n19 = #list5 + 1
											list5[n19] = tbl9[i]
										end

										list6 = {}

										for i = 1, #"sixsense_url_key_2026" do
											list6[i] = string.byte("sixsense_url_key_2026", i)
										end

										list7 = {}

										for i = 1, #list5 do
											list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
										end

										return table.concat(list7)
									end

									return nil
								end

								gsub2 = gsub
								gsub = string.gsub
								gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
								gsub3 = gsub.gsub

								fn32 = function(text3)
									if text3 == "=" then
										return ""
									end
									local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
									local str3 = ""

									for i = 6, 1, -1 do
										local str4

										if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
											str4 = "1"
										else
											str4 = "0"
										end

										str3 ..= str4
									end

									return str3
								end

								v7 = gsub3(gsub, ".", fn32)
								v8 = v7
								gsub4 = v7.gsub

								fn33 = function(text3)
									if #text3 ~= 8 then
										return ""
									end
									local n20 = 0

									for i = 1, 8 do
										local n21

										if text3:sub(i, i) == "1" then
											n21 = 2 ^ (8 - i)
										else
											n21 = 0
										end

										n20 += n21
									end

									return string.char(n20)
								end

								v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

								if v6 then
									if not (#v6 < 5) then
										n16 = #v6
										tbl9 = {}

										for i = 1, n16 do
											tbl9[i] = 0
										end

										for i = 0, n16 - 1 do
											n17 = i + 1
											n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
											tbl9[n17] = n18
										end

										list5 = {}

										for i = 5, n16 do
											n19 = #list5 + 1
											list5[n19] = tbl9[i]
										end

										list6 = {}

										for i = 1, #"sixsense_url_key_2026" do
											list6[i] = string.byte("sixsense_url_key_2026", i)
										end

										list7 = {}

										for i = 1, #list5 do
											list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
										end

										return table.concat(list7)
									end

									return nil
								end

								return nil
							end

							gsub2 = gsub
							gsub = string.gsub
							gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
							gsub3 = gsub.gsub

							fn32 = function(text3)
								if text3 == "=" then
									return ""
								end
								local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
								local str3 = ""

								for i = 6, 1, -1 do
									local str4

									if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
										str4 = "1"
									else
										str4 = "0"
									end

									str3 ..= str4
								end

								return str3
							end

							v7 = gsub3(gsub, ".", fn32)
							v8 = v7
							gsub4 = v7.gsub

							fn33 = function(text3)
								if #text3 ~= 8 then
									return ""
								end
								local n20 = 0

								for i = 1, 8 do
									local n21

									if text3:sub(i, i) == "1" then
										n21 = 2 ^ (8 - i)
									else
										n21 = 0
									end

									n20 += n21
								end

								return string.char(n20)
							end

							v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

							if v6 then
								if not (#v6 < 5) then
									n16 = #v6
									tbl9 = {}

									for i = 1, n16 do
										tbl9[i] = 0
									end

									for i = 0, n16 - 1 do
										n17 = i + 1
										n18 = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
										tbl9[n17] = n18
									end

									list5 = {}

									for i = 5, n16 do
										n19 = #list5 + 1
										list5[n19] = tbl9[i]
									end

									list6 = {}

									for i = 1, #"sixsense_url_key_2026" do
										list6[i] = string.byte("sixsense_url_key_2026", i)
									end

									list7 = {}

									for i = 1, #list5 do
										list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
									end

									return table.concat(list7)
								end

								return nil
							end

							return nil
						end

						gsub2 = gsub
						gsub = string.gsub
						gsub = gsub(gsub2, "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")
						gsub3 = gsub.gsub

						fn32 = function(text3)
							if text3 == "=" then
								return ""
							end
							local n20 = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(text3) - 1
							local str3 = ""

							for i = 6, 1, -1 do
								local str4

								if n20 % 2 ^ i - n20 % 2 ^ (i - 1) > 0 then
									str4 = "1"
								else
									str4 = "0"
								end

								str3 ..= str4
							end

							return str3
						end

						v7 = gsub3(gsub, ".", fn32)
						v8 = v7
						gsub4 = v7.gsub

						fn33 = function(text3)
							if #text3 ~= 8 then
								return ""
							end
							local n20 = 0

							for i = 1, 8 do
								local n21

								if text3:sub(i, i) == "1" then
									n21 = 2 ^ (8 - i)
								else
									n21 = 0
								end

								n20 += n21
							end

							return string.char(n20)
						end

						v6 = gsub4(v8, "%d%d%d?%d?%d?%d?%d?%d?", fn33)

						if v6 then
							if not (#v6 < 5) then
								n16 = #v6
								tbl9 = {}

								for i = 1, n16 do
									tbl9[i] = 0
								end

								for i = 0, n16 - 1 do
									tbl9[i + 1] = string.byte(v6, (i * 71 + 3) % n16 + 1) or 0
								end

								list5 = {}

								for i = 5, n16 do
									list5[#list5 + 1] = tbl9[i]
								end

								list6 = {}

								for i = 1, #"sixsense_url_key_2026" do
									list6[i] = string.byte("sixsense_url_key_2026", i)
								end

								list7 = {}

								for i = 1, #list5 do
									list7[i] = string.char(bit32.bxor(list5[i], list6[(i - 1) % #list6 + 1]))
								end

								return table.concat(list7)
							end

							return nil
						end

						return nil
					end)

					if ok and list5 and #list5 > 0 then
						return list5
					end
					return nil
				end

				return nil
			end

			return nil
		end

		fn8 = function(text2)
			if text2 and type(text2) == "string" then
				if tbl4.ENCODE_REQUEST then
					local text3

					if crypt then
						text3 = nil

						if base64_encode then
							local ok, result = pcall(function()
								return base64_encode(text2)
							end)

							text3 = nil

							if ok then
								text3 = nil

								if result then
									text3 = result
								elseif not text3 then
								end
							elseif not text3 then
							end
						elseif not text3 then
						end
					elseif not text3 then
					end

					if not text3 then
						local ok, result = pcall(function()
							return (text2:gsub(".", function(text4)
								local num2 = text4:byte()
								local str3 = ""

								for i = 8, 1, -1 do
									local str4

									if num2 % 2 ^ i - num2 % 2 ^ (i - 1) > 0 then
										str4 = "1"
									else
										str4 = "0"
									end

									str3 ..= str4
								end

								return str3
							end) .. "0000"):gsub("%d%d%d?%d?%d?%d?", function(text4)
								if not (#text4 < 6) then
									local n16 = 0

									for i = 1, 6 do
										local n17

										if text4:sub(i, i) == "1" then
											n17 = 2 ^ (6 - i)
										else
											n17 = 0
										end

										n16 += n17
									end

									return ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):sub(n16 + 1, n16 + 1)
								end

								return ""
							end) .. ({ "", "==", "=" })[#text2 % 3 + 1]
						end)

						if ok then
							text3 = result or text3
						end

						if not text3 then
							return text2
						end
					end

					return string.reverse(text3)
				end

				return text2
			end

			return text2
		end

		local flag8 = false
		local connection
		local v6

		local function fn31()
			local request_ = request

			if not request_ then
				if syn then
					request_ = syn.request

					if not request_ then
						if http then
							request_ = http.request

							if not request_ then
								request_ = http_request

								if not request_ then
									request_ = fluxus
									if request_ then
										return fluxus.request
									end
								end
							end
						else
							request_ = http_request

							if not request_ then
								request_ = fluxus
								if request_ then
									return fluxus.request
								end
							end
						end
					end
				elseif http then
					request_ = http.request

					if not request_ then
						request_ = http_request

						if not request_ then
							request_ = fluxus
							if request_ then
								return fluxus.request
							end
						end
					end
				else
					request_ = http_request

					if not request_ then
						request_ = fluxus
						if request_ then
							return fluxus.request
						end
					end
				end
			end

			return request_
		end

		local function fn32(arg, arg2, executor)
			if tbl4.HEARTBEAT_ENABLED then
				if flag8 then
					return
				end
				local fn33 = fn31()

				if not fn33 then
					if tbl4.DEBUG then
						warn("[sixsense] Heartbeat disabled - no HTTP request function")
						return
					end
					return
				end

				flag8 = true
				v6 = arg

				if tbl4.DEBUG then
					print("[sixsense] Heartbeat started - interval: " .. tbl4.HEARTBEAT_INTERVAL .. "s")
				end

				local function fn34(arg3)
					local sixsenseKickReason = tostring(arg3 or "Session terminated by admin")

					if getgenv then
						getgenv().SIXSENSE_KICKED = true
						getgenv().SIXSENSE_KICK_REASON = sixsenseKickReason
					end

					flag8 = false

					pcall(function()
						local localPlayer2 = localPlayer

						if localPlayer then
							if localPlayer2 then
								localPlayer2:Kick(sixsenseKickReason)
								return
							end
						else
							localPlayer2 = Players.LocalPlayer
							if localPlayer2 then
								localPlayer2:Kick(sixsenseKickReason)
								return
							end
						end
					end)

					if tbl4.DEBUG then
						warn("[sixsense] Kicked by admin: " .. sixsenseKickReason)
						return
					end
				end

				local function fn35(arg3)
					if not arg3 then
						return
					end

					pcall(function()
						local text2 = arg3.Body
						local text3, data

						if text2 then
							text3 = type(text2)

							if text3 == "string" then
								if text2 == "" then
									return
								end
								data = HttpService:JSONDecode(text2)

								if data then
									if data.kick == 1 then
										fn34(data.reason)
										return
									end

									if data.kick == true then
										fn34(data.reason)
										return
									end
								end
							end
						else
							text2 = arg3.body

							if text2 then
								text3 = type(text2)

								if text3 == "string" then
									if text2 == "" then
										return
									end
									data = HttpService:JSONDecode(text2)

									if data then
										if data.kick == 1 then
											fn34(data.reason)
											return
										end

										if data.kick == true then
											fn34(data.reason)
											return
										end
									end
								end
							else
								text2 = arg3.Text

								if text2 then
									text3 = type(text2)

									if text3 == "string" then
										if text2 == "" then
											return
										end
										data = HttpService:JSONDecode(text2)

										if data then
											if data.kick == 1 then
												fn34(data.reason)
												return
											end

											if data.kick == true then
												fn34(data.reason)
												return
											end
										end
									end
								else
									text2 = arg3.text

									if text2 then
										text3 = type(text2)

										if text3 == "string" then
											if text2 == "" then
												return
											end
											data = HttpService:JSONDecode(text2)

											if data then
												if data.kick == 1 then
													fn34(data.reason)
													return
												end

												if data.kick == true then
													fn34(data.reason)
													return
												end
											end
										end
									else
										text2 = arg3.Content

										if text2 then
											text3 = type(text2)

											if text3 == "string" then
												if text2 == "" then
													return
												end
												data = HttpService:JSONDecode(text2)

												if data then
													if data.kick == 1 then
														fn34(data.reason)
														return
													end

													if data.kick == true then
														fn34(data.reason)
														return
													end
												end
											end
										else
											text2 = arg3.content

											if text2 and type(text2) == "string" then
												if text2 == "" then
													return
												end
												data = HttpService:JSONDecode(text2)

												if data then
													if data.kick == 1 then
														fn34(data.reason)
														return
													end

													if data.kick == true then
														fn34(data.reason)
														return
													end
												end
											end
										end
									end
								end
							end
						end
					end)
				end

				local function fn36()
					local v7, ok, result

					ok, result = pcall(function()
						local tbl9 = {
							Url = tbl4.API_URL .. "/heartbeat",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json", ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION },
						}

						local HttpService2 = HttpService
						local jsonEncode = HttpService.JSONEncode
						local tbl10 = { key = v6, hwid = fn8(arg2), game_id = game.PlaceId }
						local name

						if localPlayer then
							name = localPlayer.Name or "Unknown"
						else
							name = "Unknown"
						end

						tbl10.player_name = name
						tbl10.executor = executor
						local enc

						if tbl4.ENCODE_REQUEST then
							enc = 1
						else
							enc = nil
						end

						tbl10._enc = enc
						tbl9.Body = jsonEncode(HttpService2, tbl10)
						v7 = fn33(tbl9)
					end)

					if ok then
						fn35(v7)
					end

					if tbl4.DEBUG then
						if ok then
							print("[sixsense] Heartbeat sent successfully")
							return
						end
						warn("[sixsense] Heartbeat error: " .. tostring(result))
						return
					end
				end

				local function fn37()
					local v7

					local ok = pcall(function()
						local tbl9 = {
							Url = tbl4.API_URL .. "/session/check",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json", ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION },
						}

						local HttpService2 = HttpService
						local jsonEncode = HttpService.JSONEncode
						local tbl10 = { key = v6, wait = true, hwid = fn8(arg2), game_id = game.PlaceId }
						local name

						if localPlayer then
							name = localPlayer.Name or "Unknown"
						else
							name = "Unknown"
						end

						tbl10.player_name = name
						tbl10.executor = executor
						local enc

						if tbl4.ENCODE_REQUEST then
							enc = 1
						else
							enc = nil
						end

						tbl10._enc = enc
						tbl9.Body = jsonEncode(HttpService2, tbl10)
						v7 = fn33(tbl9)
					end)

					fn35(v7)
					if ok then
						return v7 ~= nil
					end
					return ok
				end

				task.spawn(function()
					fn36()
				end)

				task.spawn(function()
					while flag8 do
						task.wait(tbl4.HEARTBEAT_INTERVAL)
						if flag8 then
							fn36()
							continue
						end
						break
					end

					if tbl4.DEBUG then
						print("[sixsense] Heartbeat loop ended")
						return
					end
				end)

				task.spawn(function()
					while flag8 do
						local v7 = fn37()

						if flag8 then
							if v7 then
								task.wait(0.1)
							else
								task.wait(tbl4.KICK_CHECK_INTERVAL)
							end

							continue
						end

						break
					end
				end)

				local function fn38()
					if v6 then
						pcall(function()
							fn33({
								Url = tbl4.API_URL .. "/heartbeat",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json", ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION },
								Body = HttpService:JSONEncode({ key = v6, action = "goodbye" }),
							})
						end)

						if tbl4.DEBUG then
							print("[sixsense] Goodbye signal sent")
							return
						end
						return
					end
				end

				pcall(function()
					connection = Players.PlayerRemoving:Connect(function(player)
						if player == localPlayer then
							flag8 = false
							fn38()
							if tbl4.DEBUG then
								print("[sixsense] Heartbeat stopped - player leaving")
								return
							end
						end
					end)
				end)

				pcall(function()
					game:BindToClose(function()
						flag8 = false
						fn38()
					end)
				end)

				return
			end
		end

		local function fn33()
			flag8 = false

			if connection then
				pcall(function()
					connection:Disconnect()
				end)

				connection = nil
				return
			end
		end

		local tbl9 = { taskWait = task.wait, taskSpawn = task.spawn }
		local info = debug and debug.info
		local done3 = false
		tbl9.debugInfo = info
		tbl9.getmetatable = getmetatable
		tbl9.pcall = pcall
		tbl9.rawget = rawget
		tbl9.rawset = rawset
		local n16 = n15 + 734837327
		n = n16 % 4294967296 - n16 % 4294967296 % 1
		tbl9.type = type
		tbl9.tostring = tostring
		tbl9.ipairs = ipairs
		tbl9.tableInsert = table.insert
		tbl9.stringFind = string.find
		tbl9.stringLower = string.lower
		tbl9.stringSub = string.sub
		tbl9.mathRandom = math.random
		tbl9.osTime = os.time
		tbl9.Instance = Instance

		pcall(function()
			local v7 = getmetatable(game)

			if v7 then
				if v7.__index and type(v7.__index) == "function" then
					tbl9.mtIndexFn = v7.__index
				end

				if v7.__namecall and type(v7.__namecall) == "function" then
					tbl9.mtNamecallFn = v7.__namecall
					return
				end
			end
		end)

		pcall(function()
			tbl9.fireServerFn = Instance.new("RemoteEvent").FireServer
		end)

		setmetatable(tbl9, {
			__newindex = function()
			end,
			__metatable = "[sixsense baseline]",
		})

		local tbl10 = {
			_running = true,
			_reported = false,
			_alive = 0,
			_lastAlive = os.time(),
			_detections = 0,
			_confirmCount = 0,
		}

		local taskWait = tbl9.taskWait
		local taskSpawn = tbl9.taskSpawn
		local debugInfo = tbl9.debugInfo
		local getmetatable_ = tbl9.getmetatable
		local pcall_ = tbl9.pcall
		local rawget_ = tbl9.rawget
		local rawset_ = tbl9.rawset
		local type_ = tbl9.type
		local tostring_ = tbl9.tostring
		local ipairs_ = tbl9.ipairs
		local tableInsert = tbl9.tableInsert
		local stringFind = tbl9.stringFind
		local stringLower = tbl9.stringLower
		local stringSub = tbl9.stringSub
		local mathRandom = tbl9.mathRandom
		local osTime = tbl9.osTime
		local instance2 = tbl9.Instance
		local flag9 = false

		pcall_(function()
			if identifyexecutor and type_(identifyexecutor) == "function" then
				local v7 = identifyexecutor()

				if v7 and type_(v7) == "string" then
					local v8 = stringLower(v7)
					if stringFind(v8, "solara") then
						flag9 = true
						return
					end

					if stringFind(v8, "wave") then
						flag9 = true
						return
					end

					if stringFind(v8, "xeno") then
						flag9 = true
						return
					end

					if stringFind(v8, "potassium") then
						flag9 = true
						return
					end
				end
			end
		end)

		tbl10.reportSpy = function(dm, fl)
			if tbl10._reported then
				return
			end
			tbl10._reported = true

			pcall_(function()
				local HttpService2 = game:GetService("HttpService")
				local request_, tbl11, HttpService3, jsonEncode, tbl12, sixsenseHwid, userId, name, exec

				if syn then
					request_ = syn.request

					if request_ then
						tbl11 = {
							Url = tbl4.API_URL .. "/report/crack",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json" },
						}

						HttpService3 = HttpService2
						jsonEncode = HttpService2.JSONEncode
						tbl12 = {}

						if getgenv then
							sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
						else
							sixsenseHwid = _G.SIXSENSE_HWID or ""
						end

						tbl12.hwid = sixsenseHwid
						userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						tbl12.pid = userId
						name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						tbl12.pn = name
						tbl12.gid = game.PlaceId

						if identifyexecutor then
							exec = identifyexecutor() or "unknown"
						else
							exec = "unknown"
							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					if http then
						request_ = http.request

						if request_ then
							tbl11 = {
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
							}

							HttpService3 = HttpService2
							jsonEncode = HttpService2.JSONEncode
							tbl12 = {}

							if getgenv then
								sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
							else
								sixsenseHwid = _G.SIXSENSE_HWID or ""
							end

							tbl12.hwid = sixsenseHwid
							userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
							tbl12.pid = userId
							name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
							tbl12.pn = name
							tbl12.gid = game.PlaceId

							if identifyexecutor then
								exec = identifyexecutor() or "unknown"
							else
								exec = "unknown"
								tbl12.exec = exec
								tbl12.dm = dm
								tbl12.fl = fl
								tbl12.ts = osTime()
								tbl12.source = "runtime_watchdog_v2"
								tbl11.Body = jsonEncode(HttpService3, tbl12)
								request_(tbl11)
								return
							end

							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						request_ = http_request

						if request_ then
							tbl11 = {
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
							}

							HttpService3 = HttpService2
							jsonEncode = HttpService2.JSONEncode
							tbl12 = {}

							if getgenv then
								sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
							else
								sixsenseHwid = _G.SIXSENSE_HWID or ""
							end

							tbl12.hwid = sixsenseHwid
							userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
							tbl12.pid = userId
							name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
							tbl12.pn = name
							tbl12.gid = game.PlaceId

							if identifyexecutor then
								exec = identifyexecutor() or "unknown"
							else
								exec = "unknown"
								tbl12.exec = exec
								tbl12.dm = dm
								tbl12.fl = fl
								tbl12.ts = osTime()
								tbl12.source = "runtime_watchdog_v2"
								tbl11.Body = jsonEncode(HttpService3, tbl12)
								request_(tbl11)
								return
							end

							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						request_ = request

						if request_ then
							tbl11 = {
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
							}

							HttpService3 = HttpService2
							jsonEncode = HttpService2.JSONEncode
							tbl12 = {}

							if getgenv then
								sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
							else
								sixsenseHwid = _G.SIXSENSE_HWID or ""
							end

							tbl12.hwid = sixsenseHwid
							userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
							tbl12.pid = userId
							name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
							tbl12.pn = name
							tbl12.gid = game.PlaceId

							if identifyexecutor then
								exec = identifyexecutor() or "unknown"
							else
								exec = "unknown"
								tbl12.exec = exec
								tbl12.dm = dm
								tbl12.fl = fl
								tbl12.ts = osTime()
								tbl12.source = "runtime_watchdog_v2"
								tbl11.Body = jsonEncode(HttpService3, tbl12)
								request_(tbl11)
								return
							end

							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						if fluxus then
							request_ = fluxus.request

							if request_ then
								tbl11 = {
									Url = tbl4.API_URL .. "/report/crack",
									Method = "POST",
									Headers = { ["Content-Type"] = "application/json" },
								}

								HttpService3 = HttpService2
								jsonEncode = HttpService2.JSONEncode
								tbl12 = {}

								if getgenv then
									sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
								else
									sixsenseHwid = _G.SIXSENSE_HWID or ""
								end

								tbl12.hwid = sixsenseHwid
								userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
								tbl12.pid = userId
								name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
								tbl12.pn = name
								tbl12.gid = game.PlaceId

								if identifyexecutor then
									exec = identifyexecutor() or "unknown"
								else
									exec = "unknown"
									tbl12.exec = exec
									tbl12.dm = dm
									tbl12.fl = fl
									tbl12.ts = osTime()
									tbl12.source = "runtime_watchdog_v2"
									tbl11.Body = jsonEncode(HttpService3, tbl12)
									request_(tbl11)
									return
								end

								tbl12.exec = exec
								tbl12.dm = dm
								tbl12.fl = fl
								tbl12.ts = osTime()
								tbl12.source = "runtime_watchdog_v2"
								tbl11.Body = jsonEncode(HttpService3, tbl12)
								request_(tbl11)
								return
							end
						end

						return
					end

					request_ = http_request

					if request_ then
						tbl11 = {
							Url = tbl4.API_URL .. "/report/crack",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json" },
						}

						HttpService3 = HttpService2
						jsonEncode = HttpService2.JSONEncode
						tbl12 = {}

						if getgenv then
							sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
						else
							sixsenseHwid = _G.SIXSENSE_HWID or ""
						end

						tbl12.hwid = sixsenseHwid
						userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						tbl12.pid = userId
						name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						tbl12.pn = name
						tbl12.gid = game.PlaceId

						if identifyexecutor then
							exec = identifyexecutor() or "unknown"
						else
							exec = "unknown"
							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					request_ = request

					if request_ then
						tbl11 = {
							Url = tbl4.API_URL .. "/report/crack",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json" },
						}

						HttpService3 = HttpService2
						jsonEncode = HttpService2.JSONEncode
						tbl12 = {}

						if getgenv then
							sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
						else
							sixsenseHwid = _G.SIXSENSE_HWID or ""
						end

						tbl12.hwid = sixsenseHwid
						userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						tbl12.pid = userId
						name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						tbl12.pn = name
						tbl12.gid = game.PlaceId

						if identifyexecutor then
							exec = identifyexecutor() or "unknown"
						else
							exec = "unknown"
							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					if fluxus then
						request_ = fluxus.request

						if request_ then
							tbl11 = {
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
							}

							HttpService3 = HttpService2
							jsonEncode = HttpService2.JSONEncode
							tbl12 = {}

							if getgenv then
								sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
							else
								sixsenseHwid = _G.SIXSENSE_HWID or ""
							end

							tbl12.hwid = sixsenseHwid
							userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
							tbl12.pid = userId
							name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
							tbl12.pn = name
							tbl12.gid = game.PlaceId

							if identifyexecutor then
								exec = identifyexecutor() or "unknown"
							else
								exec = "unknown"
								tbl12.exec = exec
								tbl12.dm = dm
								tbl12.fl = fl
								tbl12.ts = osTime()
								tbl12.source = "runtime_watchdog_v2"
								tbl11.Body = jsonEncode(HttpService3, tbl12)
								request_(tbl11)
								return
							end

							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end
					end

					return
				end

				if http then
					request_ = http.request

					if request_ then
						tbl11 = {
							Url = tbl4.API_URL .. "/report/crack",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json" },
						}

						HttpService3 = HttpService2
						jsonEncode = HttpService2.JSONEncode
						tbl12 = {}

						if getgenv then
							sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
						else
							sixsenseHwid = _G.SIXSENSE_HWID or ""
						end

						tbl12.hwid = sixsenseHwid
						userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						tbl12.pid = userId
						name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						tbl12.pn = name
						tbl12.gid = game.PlaceId

						if identifyexecutor then
							exec = identifyexecutor() or "unknown"
						else
							exec = "unknown"
							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					request_ = http_request

					if request_ then
						tbl11 = {
							Url = tbl4.API_URL .. "/report/crack",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json" },
						}

						HttpService3 = HttpService2
						jsonEncode = HttpService2.JSONEncode
						tbl12 = {}

						if getgenv then
							sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
						else
							sixsenseHwid = _G.SIXSENSE_HWID or ""
						end

						tbl12.hwid = sixsenseHwid
						userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						tbl12.pid = userId
						name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						tbl12.pn = name
						tbl12.gid = game.PlaceId

						if identifyexecutor then
							exec = identifyexecutor() or "unknown"
						else
							exec = "unknown"
							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					request_ = request

					if request_ then
						tbl11 = {
							Url = tbl4.API_URL .. "/report/crack",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json" },
						}

						HttpService3 = HttpService2
						jsonEncode = HttpService2.JSONEncode
						tbl12 = {}

						if getgenv then
							sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
						else
							sixsenseHwid = _G.SIXSENSE_HWID or ""
						end

						tbl12.hwid = sixsenseHwid
						userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						tbl12.pid = userId
						name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						tbl12.pn = name
						tbl12.gid = game.PlaceId

						if identifyexecutor then
							exec = identifyexecutor() or "unknown"
						else
							exec = "unknown"
							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					if fluxus then
						request_ = fluxus.request

						if request_ then
							tbl11 = {
								Url = tbl4.API_URL .. "/report/crack",
								Method = "POST",
								Headers = { ["Content-Type"] = "application/json" },
							}

							HttpService3 = HttpService2
							jsonEncode = HttpService2.JSONEncode
							tbl12 = {}

							if getgenv then
								sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
							else
								sixsenseHwid = _G.SIXSENSE_HWID or ""
							end

							tbl12.hwid = sixsenseHwid
							userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
							tbl12.pid = userId
							name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
							tbl12.pn = name
							tbl12.gid = game.PlaceId

							if identifyexecutor then
								exec = identifyexecutor() or "unknown"
							else
								exec = "unknown"
								tbl12.exec = exec
								tbl12.dm = dm
								tbl12.fl = fl
								tbl12.ts = osTime()
								tbl12.source = "runtime_watchdog_v2"
								tbl11.Body = jsonEncode(HttpService3, tbl12)
								request_(tbl11)
								return
							end

							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end
					end

					return
				end

				request_ = http_request

				if request_ then
					tbl11 = {
						Url = tbl4.API_URL .. "/report/crack",
						Method = "POST",
						Headers = { ["Content-Type"] = "application/json" },
					}

					HttpService3 = HttpService2
					jsonEncode = HttpService2.JSONEncode
					tbl12 = {}

					if getgenv then
						sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
					else
						sixsenseHwid = _G.SIXSENSE_HWID or ""
					end

					tbl12.hwid = sixsenseHwid
					userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
					tbl12.pid = userId
					name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
					tbl12.pn = name
					tbl12.gid = game.PlaceId

					if identifyexecutor then
						exec = identifyexecutor() or "unknown"
					else
						exec = "unknown"
						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					tbl12.exec = exec
					tbl12.dm = dm
					tbl12.fl = fl
					tbl12.ts = osTime()
					tbl12.source = "runtime_watchdog_v2"
					tbl11.Body = jsonEncode(HttpService3, tbl12)
					request_(tbl11)
					return
				end

				request_ = request

				if request_ then
					tbl11 = {
						Url = tbl4.API_URL .. "/report/crack",
						Method = "POST",
						Headers = { ["Content-Type"] = "application/json" },
					}

					HttpService3 = HttpService2
					jsonEncode = HttpService2.JSONEncode
					tbl12 = {}

					if getgenv then
						sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
					else
						sixsenseHwid = _G.SIXSENSE_HWID or ""
					end

					tbl12.hwid = sixsenseHwid
					userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
					tbl12.pid = userId
					name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
					tbl12.pn = name
					tbl12.gid = game.PlaceId

					if identifyexecutor then
						exec = identifyexecutor() or "unknown"
					else
						exec = "unknown"
						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end

					tbl12.exec = exec
					tbl12.dm = dm
					tbl12.fl = fl
					tbl12.ts = osTime()
					tbl12.source = "runtime_watchdog_v2"
					tbl11.Body = jsonEncode(HttpService3, tbl12)
					request_(tbl11)
					return
				end

				if fluxus then
					request_ = fluxus.request

					if request_ then
						tbl11 = {
							Url = tbl4.API_URL .. "/report/crack",
							Method = "POST",
							Headers = { ["Content-Type"] = "application/json" },
						}

						HttpService3 = HttpService2
						jsonEncode = HttpService2.JSONEncode
						tbl12 = {}

						if getgenv then
							sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
						else
							sixsenseHwid = _G.SIXSENSE_HWID or ""
						end

						tbl12.hwid = sixsenseHwid
						tbl12.pid = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						tbl12.pn = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						tbl12.gid = game.PlaceId

						if identifyexecutor then
							exec = identifyexecutor() or "unknown"
						else
							exec = "unknown"
							tbl12.exec = exec
							tbl12.dm = dm
							tbl12.fl = fl
							tbl12.ts = osTime()
							tbl12.source = "runtime_watchdog_v2"
							tbl11.Body = jsonEncode(HttpService3, tbl12)
							request_(tbl11)
							return
						end

						tbl12.exec = exec
						tbl12.dm = dm
						tbl12.fl = fl
						tbl12.ts = osTime()
						tbl12.source = "runtime_watchdog_v2"
						tbl11.Body = jsonEncode(HttpService3, tbl12)
						request_(tbl11)
						return
					end
				end
			end)

			pcall_(function()
				local HttpService2 = game:GetService("HttpService")
				local jsonEncode = HttpService2.JSONEncode
				local sixsenseHwid

				if getgenv then
					sixsenseHwid = getgenv().SIXSENSE_HWID or _G.SIXSENSE_HWID or ""
				else
					sixsenseHwid = _G.SIXSENSE_HWID or ""
				end

				local tbl11 = {
					hwid = sixsenseHwid,
					pid = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId,
					pn = game.Players.LocalPlayer and game.Players.LocalPlayer.Name,
					gid = game.PlaceId,
				}

				local exec

				if identifyexecutor then
					exec = identifyexecutor() or "unknown"
				else
					exec = "unknown"
					tbl11.exec = exec
					tbl11.dm = dm
					tbl11.fl = fl
					tbl11.ts = osTime()
					tbl11.source = "runtime_watchdog_v2_backup"
					HttpService2:PostAsync(tbl4.API_URL .. "/report/crack", jsonEncode(HttpService2, tbl11), Enum.HttpContentType.ApplicationJson, false)
					return
				end

				tbl11.exec = exec
				tbl11.dm = dm
				tbl11.fl = fl
				tbl11.ts = osTime()
				tbl11.source = "runtime_watchdog_v2_backup"
				HttpService2:PostAsync(tbl4.API_URL .. "/report/crack", jsonEncode(HttpService2, tbl11), Enum.HttpContentType.ApplicationJson, false)
			end)
		end

		tbl10.disableAllFeatures = function()
			pcall_(function()
				local gameFeatureState = rawget_({}, "GameFeatureState")

				if gameFeatureState then
					rawset_(gameFeatureState, "AutoParryEnabled", false)
					rawset_(gameFeatureState, "AutoWiggleEnabled", false)
					rawset_(gameFeatureState, "AutoAttackEnabled", false)
					rawset_(gameFeatureState, "AutoBreakEnabled", false)
					rawset_(gameFeatureState, "AutoBasicAttackEnabled", false)
					rawset_(gameFeatureState, "DoubleTapEnabled", false)
					rawset_(gameFeatureState, "SpearAimbotEnabled", false)
					rawset_(gameFeatureState, "AutoDropPalletEnabled", false)
					rawset_(gameFeatureState, "NoPalletStunEnabled", false)
					rawset_(gameFeatureState, "AntiBlindEnabled", false)
					rawset_(gameFeatureState, "FakeKnockEnabled", false)
					rawset_(gameFeatureState, "SurvivorNoSlowdownEnabled", false)
					rawset_(gameFeatureState, "KillerNoSlowdownEnabled", false)
					rawset_(gameFeatureState, "SkipCutsceneEnabled", false)
					return
				end
			end)
		end

		tbl10.checkAntiTamper = function()
			local tbl11 = {}
			local flag10 = false

			pcall_(function()
				if task.wait ~= taskWait then
					flag10 = true
					tableInsert(tbl11, "tamper_taskwait_swapped")
				end

				if task.spawn ~= taskSpawn then
					flag10 = true
					tableInsert(tbl11, "tamper_taskspawn_swapped")
				end

				if debug then
					if debug.info ~= debugInfo then
						flag10 = true
						tableInsert(tbl11, "tamper_debuginfo_swapped")
						return
					end

					return
				end
			end)

			if not flag9 and debugInfo then
				pcall_(function()
					local v7, list5 = pcall_(debugInfo, task.wait, "s")

					if v7 and list5 and type_(list5) == "string" then
						local v8 = stringLower(list5)

						if not stringFind(v8, "%[c%]") and not stringFind(v8, "builtin") and not stringFind(v8, "native") and #list5 > 3 then
							flag10 = true
							tableInsert(tbl11, "tamper_taskwait_lua:" .. stringSub(tostring_(list5), 1, 30))
							return
						end
					end
				end)
			end

			return flag10, tbl11
		end

		tbl10.checkMetatable = function()
			local tbl11 = {}
			local flag10 = false

			pcall_(function()
				if debugInfo then
					local v7 = getmetatable_(game)

					if v7 then
						if v7.__index and type_(v7.__index) == "function" and tbl9.mtIndexFn and v7.__index ~= tbl9.mtIndexFn then
							if not flag9 then
								flag10 = true
							end

							tableInsert(tbl11, "mt_index_fn_changed")
						end

						if v7.__namecall and type_(v7.__namecall) == "function" and tbl9.mtNamecallFn and v7.__namecall ~= tbl9.mtNamecallFn then
							if not flag9 then
								flag10 = true
							end

							tableInsert(tbl11, "mt_namecall_fn_changed")
						end

						if not flag9 and v7.__newindex and type_(v7.__newindex) == "function" then
							local v8, list5 = pcall_(debugInfo, v7.__newindex, "s")

							if v8 and list5 and type_(list5) == "string" then
								local v9 = stringLower(list5)

								if not stringFind(v9, "%[c%]") and not stringFind(v9, "builtin") and not stringFind(v9, "native") and #list5 > 3 then
									flag10 = true
									tableInsert(tbl11, "mt_newindex_hook:" .. stringSub(tostring_(list5), 1, 30))
									return
								end
							end
						end

						return
					end

					return
				end
			end)

			return flag10, tbl11
		end

		tbl10.checkFireServer = function()
			local tbl11 = {}
			local flag10 = false

			pcall_(function()
				if debugInfo then
					local RemoteEvent = instance2.new("RemoteEvent")
					local fireServer = RemoteEvent.FireServer

					if fireServer ~= RemoteEvent.FireServer then
						if not flag9 then
							flag10 = true
						end

						tableInsert(tbl11, "fireserver_wrap_identity")
						return
					end

					if tbl9.fireServerFn then
						if fireServer ~= tbl9.fireServerFn then
							if not flag9 then
								flag10 = true
							end

							tableInsert(tbl11, "fireserver_fn_changed")
							return
						end

						return
					end

					return
				end
			end)

			return flag10, tbl11
		end

		tbl10.checkSpyGUI = function()
			local tbl11 = {}
			local flag10 = false

			pcall_(function()
				local tbl12 = { game:GetService("CoreGui"), game.Players.LocalPlayer and game.Players.LocalPlayer:FindFirstChild("PlayerGui") }

				if gethui then
					local v7, v8 = pcall_(gethui)

					if v7 and v8 then
						tableInsert(tbl12, v8)
					end
				end

				for _, instance3 in ipairs_(tbl12) do
					if instance3 then
						for _, child in ipairs_(instance3:GetChildren()) do
							local v7 = stringLower(child.Name)
							if not stringFind(v7, "cobalt") and not stringFind(v7, "simplespy") and not stringFind(v7, "httpspy") and not stringFind(v7, "remotespy") and not stringFind(v7, "remote.mon") and not stringFind(v7, "network.intercept") and not stringFind(v7, "remote.logger") then
								continue
							end
							flag10 = true
							tableInsert(tbl11, "gui_spy:" .. child.Name)

							local function fn34()
								child:Destroy()
							end

							pcall_(fn34)
						end
					end
				end
			end)

			return flag10, tbl11
		end

		tbl10.checkSpyGlobals = function()
			local tbl11 = {}
			local flag10 = false

			pcall_(function()
				local tbl12 = {
					"Cobalt",
					"cobalt",
					"CobaltAPI",
					"CobaltPlugin",
					"CobaltPlugins",
					"CobaltMonitor",
					"CobaltIntercept",
					"CobaltUI",
					"CobaltMain",
					"CobaltInitialized",
					"CobaltAutoExecuted",
					"COBALT_LATEST_URL",
					"SimpleSpy",
					"HttpSpy",
					"RemoteSpy",
					"RemoteMonitor",
					"NetworkInterceptor",
					"RemoteLogger",
					"CallLogger",
					"wax",
				}

				for _, v7 in ipairs_(tbl12) do
					if rawget_({}, v7) ~= nil then
						flag10 = true
						tableInsert(tbl11, "G_spy:" .. v7)
					end

					if getgenv and rawget_(getgenv(), v7) ~= nil then
						flag10 = true
						tableInsert(tbl11, "genv_spy:" .. v7)
					end
				end
			end)

			return flag10, tbl11
		end

		tbl10.checkLogFiles = function()
			local tbl11 = {}
			local flag10 = false

			pcall_(function()
				if isfile then
					for _, v7 in ipairs_({
						"cobalt_log.txt",
						"cobalt_logs.txt",
						"cobalt_dump.txt",
						"remote_log.txt",
						"network_log.txt",
						"intercept_log.txt",
						"spy_log.txt",
						"remotespy_log.txt",
					}) do
						local v8, v9 = pcall_(isfile, v7)

						if v8 and v9 then
							flag10 = true
							tableInsert(tbl11, "logfile:" .. v7)
						end
					end

					return
				end
			end)

			return flag10, tbl11
		end

		tbl10.checkNamecallHook = function()
			local tbl11 = {}

			pcall_(function()
				if debugInfo then
					local v7 = getmetatable_(game)

					if v7 then
						if v7.__namecall then
							if debug and debug.getupvalue then
								local v8, v9 = pcall_(debug.getupvalue, v7.__namecall, 1)

								if v8 and v9 ~= nil then
									tableInsert(tbl11, "namecall_has_upvalues")
								end
							end

							if v7.__newindex and type_(v7.__newindex) == "function" and debug and debug.getupvalue then
								local v8, v9 = pcall_(debug.getupvalue, v7.__newindex, 1)

								if v8 and v9 ~= nil then
									tableInsert(tbl11, "newindex_has_upvalues")
								end
							end

							if v7.__index then
								if type_(v7.__index) == "function" and debug and debug.getupvalue then
									local v8, v9 = pcall_(debug.getupvalue, v7.__index, 1)

									if v8 and v9 ~= nil then
										tableInsert(tbl11, "index_has_upvalues")
									end
								end

								return
							end

							return
						end

						return
					end

					return
				end
			end)

			return false, tbl11
		end

		tbl10.checkFireServerHook = function()
			local tbl11 = {}

			pcall_(function()
				if debugInfo then
					if debug then
						if debug.getupvalue then
							local fireServer = instance2.new("RemoteEvent").FireServer

							if fireServer and type_(fireServer) == "function" then
								local v7, v8 = pcall_(debug.getupvalue, fireServer, 1)

								if v7 and v8 ~= nil then
									tableInsert(tbl11, "fireserver_has_upvalues")
								end
							end

							local invokeServer = instance2.new("RemoteFunction").InvokeServer

							if invokeServer and type_(invokeServer) == "function" then
								local v7, v8 = pcall_(debug.getupvalue, invokeServer, 1)

								if v7 then
									if v8 ~= nil then
										tableInsert(tbl11, "invokeserver_has_upvalues")
										return
									end
									return
								end
							end

							return
						end

						return
					end

					return
				end
			end)

			return false, tbl11
		end

		local function runAllChecks()
			local tbl11 = {}
			local n17 = 0

			for _, v7 in ipairs_({
				{ fn = tbl10.checkAntiTamper },
				{ fn = tbl10.checkMetatable },
				{ fn = tbl10.checkFireServer },
				{ fn = tbl10.checkSpyGUI },
				{ fn = tbl10.checkSpyGlobals },
				{ fn = tbl10.checkLogFiles },
				{ fn = tbl10.checkNamecallHook },
				{ fn = tbl10.checkFireServerHook },
			}) do
				local v8, v9, tbl12 = pcall_(v7.fn)

				if v8 then
					tbl12 = tbl12 or {}

					for _, v10 in ipairs_(tbl12) do
						tableInsert(tbl11, v10)
					end

					if v9 then
						n17 += 1
					end
				end
			end

			local flag10 = n17 >= 2

			if n17 < 2 then
				local n18 = 0
				local flag11 = false

				for _, v7 in ipairs_(tbl11) do
					if stringFind(v7, "genv_spy:CobaltInitialized") or stringFind(v7, "G_spy:CobaltInitialized") or stringFind(v7, "genv_spy:CobaltAutoExecuted") or stringFind(v7, "G_spy:CobaltAutoExecuted") then
						n18 += 1
					elseif stringFind(v7, "genv_spy:Cobalt") or stringFind(v7, "G_spy:Cobalt") then
						if not stringFind(v7, "CobaltInitialized") and not stringFind(v7, "CobaltAutoExecuted") then
							n18 += 1
						end
					elseif stringFind(v7, "genv_spy:wax") or stringFind(v7, "G_spy:wax") or stringFind(v7, "getgenv.Cobalt") or stringFind(v7, "getgenv.wax") then
						n18 += 1
					end

					if stringFind(v7, "fireserver_has_upvalues") or stringFind(v7, "invokeserver_has_upvalues") or stringFind(v7, "namecall_has_upvalues") or stringFind(v7, "newindex_has_upvalues") or stringFind(v7, "index_has_upvalues") then
						flag11 = true
					end
				end

				if n18 >= 2 then
					return true, tbl11
				end

				if n18 >= 1 and flag11 then
					return true, tbl11
				end
			end

			return flag10, tbl11
		end

		tbl10.runAllChecks = runAllChecks

		taskSpawn(function()
			while tbl10._running do
				taskWait(mathRandom(50, 100) / 10)

				if tbl10._running then
					tbl10._alive = tbl10._alive + 1
					tbl10._lastAlive = osTime()
					local v7, v8 = tbl10.runAllChecks()

					if v7 then
						tbl10._detections = tbl10._detections + 1
						tbl10.reportSpy({ "runtime_cobalt_spy" }, v8)
						tbl10.disableAllFeatures()
					end

					continue
				end

				break
			end
		end)

		local function fn34()
			taskWait(mathRandom(30, 60) / 10)

			while tbl10._running do
				taskWait(mathRandom(70, 120) / 10)

				if tbl10._running then
					tbl10._alive = tbl10._alive + 1
					tbl10._lastAlive = osTime()
					local tbl11 = {}
					local v7, v8 = tbl10.checkMetatable()
					local n17 = 0

					if v7 then
						local v9, v10, v11 = ipairs_(v8)
						local v12, v13, v14 = t_1()

						if v12 then
							local v15 = v14
							local tableInsert2 = tableInsert

							while true do
								tableInsert2(tbl11, v15)
								local v16, v17, v18 = t_1()

								if v16 then
									v15 = v18
									tableInsert2 = tableInsert
								else
									break
								end
							end
						end

						n17 = 1
					end

					local v9, v10 = tbl10.checkFireServer()

					if v9 then
						n17 += 1
						local v11, v12, v13 = ipairs_(v10)
						local v14, v15, v16 = t_1()

						if v14 then
							local v17 = v16
							local tableInsert2 = tableInsert

							while true do
								tableInsert2(tbl11, v17)
								local v18, v19, v20 = t_1()

								if v18 then
									v17 = v20
									tableInsert2 = tableInsert
								else
									break
								end
							end
						end
					end

					local v11, v12 = tbl10.checkAntiTamper()

					if v11 then
						n17 += 1
						local v13, v14, v15 = ipairs_(v12)
						local v16, v17, v18 = t_1()

						if v16 then
							local v19 = v18
							local tableInsert2 = tableInsert

							while true do
								tableInsert2(tbl11, v19)
								local v20, v21, v22 = t_1()

								if v20 then
									v19 = v22
									tableInsert2 = tableInsert
								else
									break
								end
							end
						end
					end

					local v13, v14 = tbl10.checkNamecallHook()
					local v15, v16, v17 = ipairs_(v14)
					local v18, v19, v20 = t_1()

					if v18 then
						local v21 = v20
						local tableInsert2 = tableInsert

						while true do
							tableInsert2(tbl11, v21)
							local v22, v23, v24 = t_1()

							if v22 then
								v21 = v24
								tableInsert2 = tableInsert
							else
								break
							end
						end
					end

					local v21, v22 = tbl10.checkFireServerHook()
					local v23, v24, v25 = ipairs_(v22)
					local v26, v27, v28 = t_1()

					if v26 then
						local v29 = v28
						local tableInsert2 = tableInsert

						while true do
							tableInsert2(tbl11, v29)
							local v30, v31, v32 = t_1()

							if v30 then
								v29 = v32
								tableInsert2 = tableInsert
							else
								break
							end
						end
					end

					local v29, v30 = tbl10.checkSpyGlobals()
					local n18, flag10

					if v29 then
						n17 += 1
						local v31, v32, v33 = ipairs_(v30)
						local v34, v35, v36 = t_1()

						if v34 then
							local v37 = v36
							local tableInsert2 = tableInsert

							while true do
								tableInsert2(tbl11, v37)
								local v38, v39, v40 = t_1()

								if v38 then
									v37 = v40
									tableInsert2 = tableInsert
								else
									break
								end
							end
						end

						if not (n17 < 2) then
							if not (n17 >= 2) then
								continue
							end
						else
							n18 = 0
							flag10 = false

							for _, v37 in ipairs_(tbl11) do
								if stringFind(v37, "genv_spy:CobaltInitialized") or stringFind(v37, "G_spy:CobaltInitialized") or stringFind(v37, "genv_spy:CobaltAutoExecuted") or stringFind(v37, "G_spy:CobaltAutoExecuted") then
									n18 += 1
								elseif stringFind(v37, "genv_spy:Cobalt") or stringFind(v37, "G_spy:Cobalt") then
									if not stringFind(v37, "CobaltInitialized") and not stringFind(v37, "CobaltAutoExecuted") then
										n18 += 1
									end
								elseif stringFind(v37, "genv_spy:wax") or stringFind(v37, "G_spy:wax") or stringFind(v37, "getgenv.Cobalt") or stringFind(v37, "getgenv.wax") then
									n18 += 1
								end

								if stringFind(v37, "fireserver_has_upvalues") or stringFind(v37, "invokeserver_has_upvalues") or stringFind(v37, "namecall_has_upvalues") or stringFind(v37, "newindex_has_upvalues") or stringFind(v37, "index_has_upvalues") then
									flag10 = true
								end
							end

							if not (n18 >= 2) and (not (n18 >= 1) and not (n17 >= 2) or n18 >= 1 and not flag10 and not (n17 >= 2)) then
								continue
							end
						end
					elseif not (n17 < 2) then
						if not (n17 >= 2) then
							continue
						end
					else
						n18 = 0
						flag10 = false

						for _, v31 in ipairs_(tbl11) do
							if stringFind(v31, "genv_spy:CobaltInitialized") or stringFind(v31, "G_spy:CobaltInitialized") or stringFind(v31, "genv_spy:CobaltAutoExecuted") or stringFind(v31, "G_spy:CobaltAutoExecuted") then
								n18 += 1
							elseif stringFind(v31, "genv_spy:Cobalt") or stringFind(v31, "G_spy:Cobalt") then
								if not stringFind(v31, "CobaltInitialized") and not stringFind(v31, "CobaltAutoExecuted") then
									n18 += 1
								end
							elseif stringFind(v31, "genv_spy:wax") or stringFind(v31, "G_spy:wax") or stringFind(v31, "getgenv.Cobalt") or stringFind(v31, "getgenv.wax") then
								n18 += 1
							end

							if stringFind(v31, "fireserver_has_upvalues") or stringFind(v31, "invokeserver_has_upvalues") or stringFind(v31, "namecall_has_upvalues") or stringFind(v31, "newindex_has_upvalues") or stringFind(v31, "index_has_upvalues") then
								flag10 = true
							end
						end

						if not (n18 >= 2) and (not (n18 >= 1) and not (n17 >= 2) or n18 >= 1 and not flag10 and not (n17 >= 2)) then
							continue
						end
					end

					tbl10._detections = tbl10._detections + 1
					tbl10.reportSpy({ "runtime_cobalt_spy_b" }, tbl11)
					tbl10.disableAllFeatures()
					continue
				end

				break
			end
		end

		taskSpawn(fn34)

		taskSpawn(function()
			taskWait(20)

			while tbl10._running do
				taskWait(15)

				if tbl10._running then
					local lastAlive = tbl10._lastAlive
					local n17 = osTime() - lastAlive

					if n17 > 45 then
						local reportSpy = tbl10.reportSpy
						local tbl11 = { "watchdog_stale:" .. tostring_(n17) .. "s", "alive_count:" .. tostring_(tbl10._alive) }
						reportSpy({ "runtime_cobalt_spy_stale" }, tbl11)
						tbl10.disableAllFeatures()
					end

					continue
				end

				break
			end
		end)

		local tbl11 = {
			SIXSENSE_WATCHDOG = {
				alive = function()
					return tbl10._alive
				end,
				detections = function()
					return tbl10._detections
				end,
				lastAlive = function()
					return tbl10._lastAlive
				end,
				reported = function()
					return tbl10._reported
				end,
			},
		}

		local util = {
			start = function(arg, arg2)
				arg._startTime = os.clock()
				arg._active = true
				tbl5._progress = 85
				tbl5._message = "loading: " .. tostring(arg2 or "unknown"):lower()
				tbl5:_paint(Color3.new(0.13333334028720856, 1, 0.19607843458652496), "")
			end,
			finish = function(arg, arg2, arg3)
				arg._active = false
				if arg2 then
					tbl5:done("key validated, script loaded")
					return
				end
				tbl5._message = ("script failed: " .. tostring(arg3 or "unknown error")):lower()
				tbl5:_paint(Color3.new(1, 0.19607843458652496, 0.19607843458652496), "")
			end,
		}

		local fn35 = fn22(function(arg, arg2)
			local ok, list5 = pcall(function()
				return game:HttpGet(arg, arg2 or false)
			end)

			if ok and list5 and type(list5) == "string" and #list5 > 50 then
				return list5
			end
			local request_, ok2, list6, text2

			if request then
				request_ = request

				ok2, list6 = pcall(function()
					local tbl12 = { Url = arg, Method = "GET" }
					local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
					local str3

					if arg2 then
						str3 = "no-cache"
					else
						str3 = nil
					end

					headers["Cache-Control"] = str3
					tbl12.Headers = headers
					local v7 = request_(tbl12)
					local v8 = v7.Body

					if not v8 then
						v8 = v7.body

						if not v8 then
							v8 = v7.Text

							if not v8 then
								v8 = v7.text

								if not v8 then
									v8 = v7.Content

									if not v8 then
										v8 = v7.content

										if not v8 then
											v8 = v7.Data
											if not v8 then
												return v7.data
											end
										end
									end
								end
							end
						end
					end

					return v8
				end)

				if ok2 and list6 then
					text2 = type(list6)
					if text2 == "string" and #list6 > 50 then
						return list6
					end
				end
			else
				if http_request then
					request_ = http_request

					ok2, list6 = pcall(function()
						local tbl12 = { Url = arg, Method = "GET" }
						local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
						local str3

						if arg2 then
							str3 = "no-cache"
						else
							str3 = nil
						end

						headers["Cache-Control"] = str3
						tbl12.Headers = headers
						local v7 = request_(tbl12)
						local v8 = v7.Body

						if not v8 then
							v8 = v7.body

							if not v8 then
								v8 = v7.Text

								if not v8 then
									v8 = v7.text

									if not v8 then
										v8 = v7.Content

										if not v8 then
											v8 = v7.content

											if not v8 then
												v8 = v7.Data
												if not v8 then
													return v7.data
												end
											end
										end
									end
								end
							end
						end

						return v8
					end)

					if ok2 and list6 then
						text2 = type(list6)
						if text2 == "string" and #list6 > 50 then
							return list6
						end
					end
				else
					local request_2, v7

					if syn then
						local request_3 = syn.request

						if request_3 then
							request_ = request_3

							ok2, list6 = pcall(function()
								local tbl12 = { Url = arg, Method = "GET" }
								local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
								local str3

								if arg2 then
									str3 = "no-cache"
								else
									str3 = nil
								end

								headers["Cache-Control"] = str3
								tbl12.Headers = headers
								local v8 = request_(tbl12)
								local v9 = v8.Body

								if not v9 then
									v9 = v8.body

									if not v9 then
										v9 = v8.Text

										if not v9 then
											v9 = v8.text

											if not v9 then
												v9 = v8.Content

												if not v9 then
													v9 = v8.content

													if not v9 then
														v9 = v8.Data
														if not v9 then
															return v8.data
														end
													end
												end
											end
										end
									end
								end

								return v9
							end)

							if ok2 and list6 then
								text2 = type(list6)
								if text2 == "string" and #list6 > 50 then
									return list6
								end
							end
						elseif http then
							request_2 = http.request

							if request_2 then
								request_ = request_2

								ok2, list6 = pcall(function()
									local tbl12 = { Url = arg, Method = "GET" }
									local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
									local str3

									if arg2 then
										str3 = "no-cache"
									else
										str3 = nil
									end

									headers["Cache-Control"] = str3
									tbl12.Headers = headers
									local v8 = request_(tbl12)
									local v9 = v8.Body

									if not v9 then
										v9 = v8.body

										if not v9 then
											v9 = v8.Text

											if not v9 then
												v9 = v8.text

												if not v9 then
													v9 = v8.Content

													if not v9 then
														v9 = v8.content

														if not v9 then
															v9 = v8.Data
															if not v9 then
																return v8.data
															end
														end
													end
												end
											end
										end
									end

									return v9
								end)

								if ok2 and list6 then
									text2 = type(list6)
									if text2 == "string" and #list6 > 50 then
										return list6
									end
								end
							else
								v7 = fluxus

								if v7 then
									request_ = fluxus.request

									if request_ then
										ok2, list6 = pcall(function()
											local tbl12 = { Url = arg, Method = "GET" }
											local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
											local str3

											if arg2 then
												str3 = "no-cache"
											else
												str3 = nil
											end

											headers["Cache-Control"] = str3
											tbl12.Headers = headers
											local v8 = request_(tbl12)
											local v9 = v8.Body

											if not v9 then
												v9 = v8.body

												if not v9 then
													v9 = v8.Text

													if not v9 then
														v9 = v8.text

														if not v9 then
															v9 = v8.Content

															if not v9 then
																v9 = v8.content

																if not v9 then
																	v9 = v8.Data
																	if not v9 then
																		return v8.data
																	end
																end
															end
														end
													end
												end
											end

											return v9
										end)

										if ok2 and list6 then
											text2 = type(list6)
											if text2 == "string" and #list6 > 50 then
												return list6
											end
										end
									end
								end
							end
						else
							v7 = fluxus

							if v7 then
								request_ = fluxus.request

								if request_ then
									ok2, list6 = pcall(function()
										local tbl12 = { Url = arg, Method = "GET" }
										local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
										local str3

										if arg2 then
											str3 = "no-cache"
										else
											str3 = nil
										end

										headers["Cache-Control"] = str3
										tbl12.Headers = headers
										local v8 = request_(tbl12)
										local v9 = v8.Body

										if not v9 then
											v9 = v8.body

											if not v9 then
												v9 = v8.Text

												if not v9 then
													v9 = v8.text

													if not v9 then
														v9 = v8.Content

														if not v9 then
															v9 = v8.content

															if not v9 then
																v9 = v8.Data
																if not v9 then
																	return v8.data
																end
															end
														end
													end
												end
											end
										end

										return v9
									end)

									if ok2 and list6 then
										text2 = type(list6)
										if text2 == "string" and #list6 > 50 then
											return list6
										end
									end
								end
							end
						end
					elseif http then
						request_2 = http.request

						if request_2 then
							request_ = request_2

							ok2, list6 = pcall(function()
								local tbl12 = { Url = arg, Method = "GET" }
								local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
								local str3

								if arg2 then
									str3 = "no-cache"
								else
									str3 = nil
								end

								headers["Cache-Control"] = str3
								tbl12.Headers = headers
								local v8 = request_(tbl12)
								local v9 = v8.Body

								if not v9 then
									v9 = v8.body

									if not v9 then
										v9 = v8.Text

										if not v9 then
											v9 = v8.text

											if not v9 then
												v9 = v8.Content

												if not v9 then
													v9 = v8.content

													if not v9 then
														v9 = v8.Data
														if not v9 then
															return v8.data
														end
													end
												end
											end
										end
									end
								end

								return v9
							end)

							if ok2 and list6 then
								text2 = type(list6)
								if text2 == "string" and #list6 > 50 then
									return list6
								end
							end
						else
							v7 = fluxus

							if v7 then
								request_ = fluxus.request

								if request_ then
									ok2, list6 = pcall(function()
										local tbl12 = { Url = arg, Method = "GET" }
										local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
										local str3

										if arg2 then
											str3 = "no-cache"
										else
											str3 = nil
										end

										headers["Cache-Control"] = str3
										tbl12.Headers = headers
										local v8 = request_(tbl12)
										local v9 = v8.Body

										if not v9 then
											v9 = v8.body

											if not v9 then
												v9 = v8.Text

												if not v9 then
													v9 = v8.text

													if not v9 then
														v9 = v8.Content

														if not v9 then
															v9 = v8.content

															if not v9 then
																v9 = v8.Data
																if not v9 then
																	return v8.data
																end
															end
														end
													end
												end
											end
										end

										return v9
									end)

									if ok2 and list6 then
										text2 = type(list6)
										if text2 == "string" and #list6 > 50 then
											return list6
										end
									end
								end
							end
						end
					elseif fluxus then
						request_ = fluxus.request

						if request_ then
							ok2, list6 = pcall(function()
								local tbl12 = { Url = arg, Method = "GET" }
								local headers = { ["User-Agent"] = "sixsense-loader/" .. tbl4.VERSION }
								local str3

								if arg2 then
									str3 = "no-cache"
								else
									str3 = nil
								end

								headers["Cache-Control"] = str3
								tbl12.Headers = headers
								local v8 = request_(tbl12)
								local v9 = v8.Body

								if not v9 then
									v9 = v8.body

									if not v9 then
										v9 = v8.Text

										if not v9 then
											v9 = v8.text

											if not v9 then
												v9 = v8.Content

												if not v9 then
													v9 = v8.content

													if not v9 then
														v9 = v8.Data
														if not v9 then
															return v8.data
														end
													end
												end
											end
										end
									end
								end

								return v9
							end)

							if ok2 and list6 and type(list6) == "string" and #list6 > 50 then
								return list6
							end
						end
					end
				end
			end

			local ok3, list7 = pcall(function()
				return HttpService:GetAsync(arg)
			end)

			if ok3 and list7 and type(list7) == "string" and #list7 > 50 then
				return list7
			end
			return nil
		end)

		fn9 = function(text2, text3)
			if type(text2) ~= "string" then
				return nil
			end

			if type(text3) ~= "string" then
				return nil
			end

			if #text3 ~= 43 then
				return nil
			end

			if text3:match("^[%w_-]+$") then
				local str3 = tbl4.API_URL .. "/script/"

				if text2:sub(1, 32) == "https://sixsense.lol/api/script/" then
					text2 = str3 .. text2:sub(33)
				end

				if text2:sub(1, #str3) ~= str3 then
					return nil
				end

				if text2:sub(#str3 + 1):match("^[%w]+$") then
					return text2 .. "?st=" .. text3
				end
				return nil
			end

			return nil
		end

		str2 = tbl4.API_URL .. "/library/sixsense-uilib/"

		fn10 = function(arg)
			if tableValue2 and tableValue2.LoadModule then
				return tableValue2.LoadModule(arg)
			end
			local str3 = str2 .. arg
			local v7 = fn35(str3, true)

			if v7 and #v7 > 100 then
				local function fn36()
					return loadstring(v7)()
				end

				local ok, result = pcall(fn36)

				if ok and result then
					if tbl4.DEBUG then
						print("[sixsense] Loaded: " .. arg)
						return result
					end
					return result
				end

				if tbl4.DEBUG then
					warn("[sixsense] Failed to loadstring " .. arg .. ": " .. tostring(result))
				end

				return nil
			end

			if tbl4.DEBUG then
				local n17

				if v7 then
					n17 = #v7
				else
					n17 = "nil"
				end

				warn("[sixsense] Failed to fetch " .. str3 .. " (size: " .. tostring(n17) .. ")")
				return nil
			end

			return nil
		end

		fn11 = function(arg)
			if arg then
				local text2 = arg.Body
				local str3

				if text2 then
					if type(text2) == "string" then
						str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
						return (str3:gsub("^Error:%s*", ""))
					end
				else
					text2 = arg.body

					if text2 then
						if type(text2) == "string" then
							str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
							return (str3:gsub("^Error:%s*", ""))
						end
					else
						text2 = arg.Text

						if text2 then
							if type(text2) == "string" then
								str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
								return (str3:gsub("^Error:%s*", ""))
							end
						else
							text2 = arg.text

							if text2 then
								if type(text2) == "string" then
									str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
									return (str3:gsub("^Error:%s*", ""))
								end
							else
								text2 = arg.Content

								if text2 then
									if type(text2) == "string" then
										str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
										return (str3:gsub("^Error:%s*", ""))
									end
								else
									text2 = arg.content

									if text2 then
										if type(text2) == "string" then
											str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
											return (str3:gsub("^Error:%s*", ""))
										end
									else
										text2 = arg.Data

										if text2 then
											if type(text2) == "string" then
												str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
												return (str3:gsub("^Error:%s*", ""))
											end
										else
											text2 = arg.data

											if text2 then
												if type(text2) == "string" then
													str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
													return (str3:gsub("^Error:%s*", ""))
												end
											else
												text2 = arg.StatusMessage

												if text2 then
													if type(text2) == "string" then
														str3 = text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", "")
														return (str3:gsub("^Error:%s*", ""))
													end
												else
													text2 = arg.statusMessage
													if text2 and type(text2) == "string" then
														return (text2:gsub("^Xeno Server Error:%s*", ""):gsub("^Server Error:%s*", ""):gsub("^Error:%s*", ""))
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

			return nil
		end

		fn12 = function(tableValue3)
			if tbl4.VALIDATE_STRUCTURE then
				if tableValue3 and type(tableValue3) == "table" then
					if tableValue3.success ~= true then
						local error_ = tableValue3.error or tableValue3.message or "unknown"
						return false, fn4(tableValue3), error_
					end

					if type(tableValue3.game) ~= "table" then
						return false, tbl6.E105
					end

					if type(tableValue3.game.script_url) ~= "string" then
						return false, tbl6.E105
					end

					if type(tableValue3.script_token) ~= "string" then
						return false, tbl6.E105
					end

					if #tableValue3.script_token ~= 43 then
						return false, tbl6.E105
					end

					if tableValue3.script_token:match("^[%w_-]+$") then
						if tableValue3.nonce and type(tableValue3.nonce) == "string" then
							if not (#tableValue3.nonce < 16) then
								if fn28(tableValue3.nonce) then
									if tbl4.DEBUG then
										warn("[sixsense] Replay attack detected - nonce already used")
									end

									return false, tbl6.E104
								end

								if tableValue3.timestamp then
									if type(tableValue3.timestamp) ~= "string" then
										return false, tbl6.E105
									end

									if tbl4.ANTI_REPLAY_ENABLED then
										local now2

										local function fn36()
											local match, text2, text3, text4, text5, text6 = tableValue3.timestamp:match("(%d+)-(%d+)-(%d+)T(%d+):(%d+):(%d+)")

											if match then
												now2 = os.time({
													year = tonumber(match),
													month = tonumber(text2),
													day = tonumber(text3),
													hour = tonumber(text4),
													min = tonumber(text5),
													sec = tonumber(text6),
												})

												return
											end
										end

										pcall(fn36)

										if now2 then
											local n17 = math.abs(os.time() - now2)
											if n17 > tbl4.REPLAY_WINDOW then
												return false, tbl6.E104
											end

											if tbl4.DEBUG then
												print("[sixsense] Timestamp valid, age: " .. n17 .. "s")
											end
										elseif tbl4.DEBUG then
											warn("[sixsense] Could not parse timestamp: " .. tostring(tableValue3.timestamp))
										end
									end

									if tableValue3.user then
										if type(tableValue3.user) ~= "string" then
											return false, tbl6.E105
										end
										fn29(tableValue3.nonce)
										return true, "Valid"
									end

									return false, tbl6.E105
								end

								return false, tbl6.E105
							end

							return false, tbl6.E105
						end

						return false, tbl6.E105
					end

					return false, tbl6.E105
				end

				return false, tbl6.E003
			end

			return true, "Structure validation disabled"
		end

		local function fn36()
			if makefolder then
				pcall(function()
					makefolder(tbl4.FOLDER_NAME)
				end)

				return
			end
		end

		fn13 = function(text2)
			if type(text2) ~= "string" then
				return nil
			end
			local str3 = text2:gsub("%s+", "")
			if str3 ~= "" and str3 then
				return str3
			end
			return nil
		end

		local function fn37(arg)
			fn36()
			local tbl12 = { key = arg, lastUpdated = os.time(), version = tbl4.VERSION }

			return (pcall(function()
				if writefile then
					writefile(tbl4.FOLDER_NAME .. "/" .. tbl4.CONFIG_FILE, HttpService:JSONEncode(tbl12))
					if tbl4.DEBUG then
						print("[sixsense] Config saved")
						return
					end
				end
			end))
		end

		fn14 = function()
			local str3 = tbl4.FOLDER_NAME .. "/" .. tbl4.CONFIG_FILE

			local function fn38()
				if delfile then
					delfile(str3)
				elseif writefile then
					writefile(str3, HttpService:JSONEncode({ key = nil, lastUpdated = os.time(), version = tbl4.VERSION, cleared = true }))
				end

				if tbl4.DEBUG then
					print("[sixsense] Config cleared (stale key removed)")
					return
				end
			end

			pcall(fn38)
		end

		fn15 = function()
			local str3 = tbl4.FOLDER_NAME .. "/" .. tbl4.CONFIG_FILE

			local function fn38()
				if type(readfile) ~= "function" then
					return nil
				end

				if isfile and not isfile(str3) then
					return nil
				end
				local text2 = readfile(str3)

				if text2 and text2 ~= "" then
					local data = HttpService:JSONDecode(text2)

					if type(data) ~= "table" then
						error("Invalid saved key config")
					end

					if data.cleared then
						return nil
					end
					local v7 = fn13(data.key)

					if data.key ~= nil then
						if v7 then
							return v7
						end
						error("Invalid saved key")
						return v7
					end

					return v7
				end

				return nil
			end

			local ok, result = pcall(fn38)

			if ok then
				if result then
					return result
				end
				return nil
			end

			if tbl4.DEBUG then
				warn("[sixsense] Config corrupt, clearing")
			end

			fn14(306294651)
			return nil
		end

		instance = { PlaceId = game.PlaceId, GameId = game.GameId, Name = "Unknown" }

		pcall(function()
			local productInfo = MarketplaceService:GetProductInfo(game.PlaceId)
			if productInfo and productInfo.Name then
				instance.Name = productInfo.Name
				return
			end
		end)

		list = {}

		fn16 = function()
			local function fn38(text2)
				if text2 then
					if type(text2) ~= "string" then
						return false
					end

					if text2 ~= "" then
						if not (#text2 < 8) then
							if text2:lower() ~= "unknown" then
								if text2:lower() ~= "nil" then
									if text2:lower() ~= "true" then
										if text2:lower() ~= "false" then
											if text2:match("_true$") then
												return false
											end

											if text2:match("_false$") then
												return false
											end

											if ({
												bypass = true,
												spoof = true,
												spoofed = true,
												hwid = true,
												fakehwid = true,
												fake_hwid = true,
												bypasshwid = true,
												bypass_hwid = true,
												nohwid = true,
												random = true,
												none = true,
												null = true,
												undefined = true,
												["0"] = true,
												["00000000"] = true,
												["123456789"] = true,
											})[text2:lower()] then
												return false
											end

											return true
										end

										return false
									end

									return false
								end

								return false
							end

							return false
						end

						return false
					end

					return false
				end

				return false
			end

			local function fn39(arg, arg2, arg3)
				if arg then
					local str3 = tostring(arg)

					if not (#str3 <= 80) then
						local list5

						local function fn40()
						end

						pcall(fn40)
						if list5 and #list5 <= 80 then
							return list5
						end

						local function fn41(arg4, arg5)
							local n17 = 5381

							for i = 1, #arg4 do
								n17 = (n17 * 33 + string.byte(arg4, i)) % 4294967296
							end

							return string.format("%08X", n17)
						end

						return (arg3 or "HASH") .. "_" .. fn41(str3, 269387802) .. fn41(str3 .. "salt1", 269387802) .. fn41(str3 .. "salt2", 269387802) .. fn41(str3 .. "salt3", 269387802)
					end

					return str3
				end

				return nil
			end

			local function fn40()
				local ok, result = pcall(function()
					return game:GetService("RbxAnalyticsService"):GetClientId()
				end)

				if ok and result and #tostring(result) >= 8 then
					return tostring(result)
				end
				return nil
			end

			local function fn41()
				if gethwid then
					return (gethwid())
				end
				return gethwid
			end

			local function fn42()
				if get_hwid then
					return (get_hwid())
				end
				return get_hwid
			end

			local function fn43()
				if getdeviceid then
					return (getdeviceid())
				end
				return getdeviceid
			end

			local function fn44()
				if get_device_id then
					return (get_device_id())
				end
				return get_device_id
			end

			local function fn45()
				if gethardwareid then
					return (gethardwareid())
				end
				return gethardwareid
			end

			local function fn46()
				if get_hardware_id then
					return (get_hardware_id())
				end
				return get_hardware_id
			end

			local function fn47()
				if getmachineid then
					return (getmachineid())
				end
				return getmachineid
			end

			local function fn48()
				if get_machine_id then
					return (get_machine_id())
				end
				return get_machine_id
			end

			local function fn49()
				local hwid = syn

				if hwid then
					hwid = syn.hwid
					if hwid then
						return (syn.hwid())
					end
				end

				return hwid
			end

			local function fn50()
				local hwid = fluxus

				if hwid then
					hwid = fluxus.hwid
					if hwid then
						return (fluxus.hwid())
					end
				end

				return hwid
			end

			local str3

			for i, v7 in ipairs({
				fn40,
				fn41,
				fn42,
				fn43,
				fn44,
				fn45,
				fn46,
				fn47,
				fn48,
				fn49,
				fn50,
				function()
					local text2 = rawget({}, "HWID")

					if text2 then
						if type(text2) == "string" then
							if text2 ~= "" then
								return text2
							end
							return nil
						end
					else
						local genv

						if getgenv then
							genv = getgenv() or {}
						else
							genv = {}
						end

						text2 = rawget(genv, "HWID")

						if text2 and type(text2) == "string" then
							if text2 ~= "" then
								return text2
							end
							return nil
						end
					end

					return nil
				end,
				function()
					local ok, result = pcall(function()
						return game:GetService("UserInputService"):GetDeviceId()
					end)

					if ok and result then
						return "UIS_" .. tostring(result)
					end
					return nil
				end,
			}) do
				local ok, result = pcall(v7)
				local ok2, result2 = pcall(v7)

				if ok and ok2 and result and result2 then
					local match = tostring(result):match("^%s*(.-)%s*$")
					if match == tostring(result2):match("^%s*(.-)%s*$") and fn38(match, 383180610) then
						str3 = fn39(match, 199571254, "M" .. i)
						break
					end
				end
			end

			local function fn51()
				if debug then
					if not debug.info and not debug.getinfo then
						return
					end
					local list5 = {}

					local function fn52(arg, arg2)
						if type(arg) ~= "function" then
							return true
						end

						if debug.info then
							local ok, text2 = pcall(debug.info, arg, "s")

							if ok and type(text2) == "string" then
								local str4 = text2:lower()
								local flag10 = str4:find("%[c%]") ~= nil

								if not flag10 then
									flag10 = str4:find("builtin") ~= nil
									if not flag10 then
										return str4:find("native") ~= nil
									end
								end

								return flag10
							end
						end

						if debug.getinfo then
							local ok, result = pcall(debug.getinfo, arg)
							if ok and type(result) == "table" and result.what then
								return result.what == "C"
							end
						end

						return true
					end

					for _, v7 in ipairs({
						"gethwid",
						"get_hwid",
						"getdeviceid",
						"get_device_id",
						"gethardwareid",
						"get_hardware_id",
						"getmachineid",
						"get_machine_id",
						"getguid",
						"GetGUID",
					}) do
						local genv

						if getgenv then
							genv = getgenv() or {}
						else
							genv = {}
						end

						local value = rawget(genv, v7) or rawget({}, v7)

						if type(value) == "function" and not fn52(value, 331023857) then
							table.insert(list5, "hwid_fn_override:" .. v7)
						end
					end

					pcall(function()
						if syn and type(syn) == "table" and type(rawget(syn, "hwid")) == "string" then
							table.insert(list5, "hwid_field_override:syn.hwid")
							return
						end
					end)

					pcall(function()
						if fluxus and type(fluxus) == "table" and type(rawget(fluxus, "hwid")) == "string" then
							table.insert(list5, "hwid_field_override:fluxus.hwid")
							return
						end
					end)

					pcall(function()
						local genv

						if getgenv then
							genv = getgenv() or {}
						else
							genv = {}
						end

						local text2 = rawget(genv, "KRNL_HWID") or rawget({}, "KRNL_HWID")

						if type(text2) == "string" then
							if text2:lower() ~= "bypass" and not (#text2 < 8) then
								return
							end
							table.insert(list5, "hwid_field_override:KRNL_HWID")
							return
						end
					end)

					if not (#list5 > 0) then
						return
					end
					list = list5

					pcall(function()
						local HttpService2 = game:GetService("HttpService")
						local str4 = str3
						local str5 = "unknown"

						local function fn53()
							if identifyexecutor then
								str5 = identifyexecutor()
								return
							end

							if getexecutorname then
								str5 = getexecutorname()
								return
							end
						end

						pcall(fn53)
						local userId = game.Players.LocalPlayer and game.Players.LocalPlayer.UserId
						local name = game.Players.LocalPlayer and game.Players.LocalPlayer.Name
						local request_

						if syn then
							request_ = syn.request

							if request_ then
								if request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = HttpService2:JSONEncode({
											hwid = str4,
											pid = userId,
											pn = name,
											gid = game.PlaceId,
											exec = str5,
											dm = list5,
											fl = { "hwid_spoof" },
											ts = os.time(),
										}),
									})

									return
								end
							elseif http then
								request_ = http.request

								if request_ then
									if request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = HttpService2:JSONEncode({
												hwid = str4,
												pid = userId,
												pn = name,
												gid = game.PlaceId,
												exec = str5,
												dm = list5,
												fl = { "hwid_spoof" },
												ts = os.time(),
											}),
										})

										return
									end
								else
									request_ = http_request

									if request_ then
										if request_ then
											request_({
												Url = tbl4.API_URL .. "/report/crack",
												Method = "POST",
												Headers = { ["Content-Type"] = "application/json" },
												Body = HttpService2:JSONEncode({
													hwid = str4,
													pid = userId,
													pn = name,
													gid = game.PlaceId,
													exec = str5,
													dm = list5,
													fl = { "hwid_spoof" },
													ts = os.time(),
												}),
											})

											return
										end
									else
										request_ = request

										if request_ then
											if request_ then
												request_({
													Url = tbl4.API_URL .. "/report/crack",
													Method = "POST",
													Headers = { ["Content-Type"] = "application/json" },
													Body = HttpService2:JSONEncode({
														hwid = str4,
														pid = userId,
														pn = name,
														gid = game.PlaceId,
														exec = str5,
														dm = list5,
														fl = { "hwid_spoof" },
														ts = os.time(),
													}),
												})

												return
											end
										else
											request_ = fluxus

											if request_ then
												request_ = fluxus.request

												if request_ then
													request_({
														Url = tbl4.API_URL .. "/report/crack",
														Method = "POST",
														Headers = { ["Content-Type"] = "application/json" },
														Body = HttpService2:JSONEncode({
															hwid = str4,
															pid = userId,
															pn = name,
															gid = game.PlaceId,
															exec = str5,
															dm = list5,
															fl = { "hwid_spoof" },
															ts = os.time(),
														}),
													})

													return
												end
											elseif request_ then
												request_({
													Url = tbl4.API_URL .. "/report/crack",
													Method = "POST",
													Headers = { ["Content-Type"] = "application/json" },
													Body = HttpService2:JSONEncode({
														hwid = str4,
														pid = userId,
														pn = name,
														gid = game.PlaceId,
														exec = str5,
														dm = list5,
														fl = { "hwid_spoof" },
														ts = os.time(),
													}),
												})

												return
											end
										end
									end
								end
							else
								request_ = http_request

								if request_ then
									if request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = HttpService2:JSONEncode({
												hwid = str4,
												pid = userId,
												pn = name,
												gid = game.PlaceId,
												exec = str5,
												dm = list5,
												fl = { "hwid_spoof" },
												ts = os.time(),
											}),
										})

										return
									end
								else
									request_ = request

									if request_ then
										if request_ then
											request_({
												Url = tbl4.API_URL .. "/report/crack",
												Method = "POST",
												Headers = { ["Content-Type"] = "application/json" },
												Body = HttpService2:JSONEncode({
													hwid = str4,
													pid = userId,
													pn = name,
													gid = game.PlaceId,
													exec = str5,
													dm = list5,
													fl = { "hwid_spoof" },
													ts = os.time(),
												}),
											})

											return
										end
									else
										request_ = fluxus

										if request_ then
											request_ = fluxus.request

											if request_ then
												request_({
													Url = tbl4.API_URL .. "/report/crack",
													Method = "POST",
													Headers = { ["Content-Type"] = "application/json" },
													Body = HttpService2:JSONEncode({
														hwid = str4,
														pid = userId,
														pn = name,
														gid = game.PlaceId,
														exec = str5,
														dm = list5,
														fl = { "hwid_spoof" },
														ts = os.time(),
													}),
												})

												return
											end
										elseif request_ then
											request_({
												Url = tbl4.API_URL .. "/report/crack",
												Method = "POST",
												Headers = { ["Content-Type"] = "application/json" },
												Body = HttpService2:JSONEncode({
													hwid = str4,
													pid = userId,
													pn = name,
													gid = game.PlaceId,
													exec = str5,
													dm = list5,
													fl = { "hwid_spoof" },
													ts = os.time(),
												}),
											})

											return
										end
									end
								end
							end
						elseif http then
							request_ = http.request

							if request_ then
								if request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = HttpService2:JSONEncode({
											hwid = str4,
											pid = userId,
											pn = name,
											gid = game.PlaceId,
											exec = str5,
											dm = list5,
											fl = { "hwid_spoof" },
											ts = os.time(),
										}),
									})

									return
								end
							else
								request_ = http_request

								if request_ then
									if request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = HttpService2:JSONEncode({
												hwid = str4,
												pid = userId,
												pn = name,
												gid = game.PlaceId,
												exec = str5,
												dm = list5,
												fl = { "hwid_spoof" },
												ts = os.time(),
											}),
										})

										return
									end
								else
									request_ = request

									if request_ then
										if request_ then
											request_({
												Url = tbl4.API_URL .. "/report/crack",
												Method = "POST",
												Headers = { ["Content-Type"] = "application/json" },
												Body = HttpService2:JSONEncode({
													hwid = str4,
													pid = userId,
													pn = name,
													gid = game.PlaceId,
													exec = str5,
													dm = list5,
													fl = { "hwid_spoof" },
													ts = os.time(),
												}),
											})

											return
										end
									else
										request_ = fluxus

										if request_ then
											request_ = fluxus.request

											if request_ then
												request_({
													Url = tbl4.API_URL .. "/report/crack",
													Method = "POST",
													Headers = { ["Content-Type"] = "application/json" },
													Body = HttpService2:JSONEncode({
														hwid = str4,
														pid = userId,
														pn = name,
														gid = game.PlaceId,
														exec = str5,
														dm = list5,
														fl = { "hwid_spoof" },
														ts = os.time(),
													}),
												})

												return
											end
										elseif request_ then
											request_({
												Url = tbl4.API_URL .. "/report/crack",
												Method = "POST",
												Headers = { ["Content-Type"] = "application/json" },
												Body = HttpService2:JSONEncode({
													hwid = str4,
													pid = userId,
													pn = name,
													gid = game.PlaceId,
													exec = str5,
													dm = list5,
													fl = { "hwid_spoof" },
													ts = os.time(),
												}),
											})

											return
										end
									end
								end
							end
						else
							request_ = http_request

							if request_ then
								if request_ then
									request_({
										Url = tbl4.API_URL .. "/report/crack",
										Method = "POST",
										Headers = { ["Content-Type"] = "application/json" },
										Body = HttpService2:JSONEncode({
											hwid = str4,
											pid = userId,
											pn = name,
											gid = game.PlaceId,
											exec = str5,
											dm = list5,
											fl = { "hwid_spoof" },
											ts = os.time(),
										}),
									})

									return
								end
							else
								request_ = request

								if request_ then
									if request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = HttpService2:JSONEncode({
												hwid = str4,
												pid = userId,
												pn = name,
												gid = game.PlaceId,
												exec = str5,
												dm = list5,
												fl = { "hwid_spoof" },
												ts = os.time(),
											}),
										})

										return
									end
								else
									request_ = fluxus

									if request_ then
										request_ = fluxus.request

										if request_ then
											request_({
												Url = tbl4.API_URL .. "/report/crack",
												Method = "POST",
												Headers = { ["Content-Type"] = "application/json" },
												Body = HttpService2:JSONEncode({
													hwid = str4,
													pid = userId,
													pn = name,
													gid = game.PlaceId,
													exec = str5,
													dm = list5,
													fl = { "hwid_spoof" },
													ts = os.time(),
												}),
											})

											return
										end
									elseif request_ then
										request_({
											Url = tbl4.API_URL .. "/report/crack",
											Method = "POST",
											Headers = { ["Content-Type"] = "application/json" },
											Body = HttpService2:JSONEncode({
												hwid = str4,
												pid = userId,
												pn = name,
												gid = game.PlaceId,
												exec = str5,
												dm = list5,
												fl = { "hwid_spoof" },
												ts = os.time(),
											}),
										})

										return
									end
								end
							end
						end
					end)

					return
				end
			end

			pcall(fn51)

			if not str3 then
				local str4 = tostring(localPlayer.UserId)
				local name = localPlayer.Name
				local str5 = "Unknown"

				local function fn52()
					local v7

					if identifyexecutor then
						v7 = identifyexecutor()

						if v7 then
							if v7 then
								str5 = v7
								return
							end
						else
							v7 = getexecutorname

							if v7 then
								v7 = getexecutorname()
								if v7 then
									str5 = v7
									return
								end
							elseif v7 then
								str5 = v7
								return
							end
						end
					else
						v7 = getexecutorname

						if v7 then
							v7 = getexecutorname()
							if v7 then
								str5 = v7
								return
							end
						elseif v7 then
							str5 = v7
							return
						end
					end
				end

				pcall(fn52)
				local str6 = str5 .. "_" .. str4 .. "_" .. name .. "_sixsense"

				local function fn53(arg)
					local n17 = 0

					for i = 1, #arg do
						n17 = (n17 * 31 + string.byte(arg, i)) % 2147483647
					end

					return string.format("%08X", n17)
				end

				local str7 = ""

				if pcall(function()
				end) then
					if str7 == "" then
						str7 = fn53(str6, 495988293) .. fn53(str6 .. "extra", 495988293)
					end
				else
					str7 = fn53(str6, 495988293) .. fn53(str6 .. "extra", 495988293)
					str3 = "FALLBACK_" .. str5 .. "_" .. str4 .. "_" .. str7
					return str3
				end

				str3 = "FALLBACK_" .. str5 .. "_" .. str4 .. "_" .. str7
				return str3
			end

			return str3
		end

		fn17 = function()
			local list5

			pcall(function()
				local UserGameSettings = UserSettings():GetService("UserGameSettings")

				if UserGameSettings:GetTutorialState("_ss_dvc_root") then
					local n17 = 0
					local str3 = ""

					for i = 1, 16 do
						local n18 = 0
						local n19 = 1

						for i2 = 1, 5 do
							local flag10 = false

							local function fn38()
								local flag11

								if UserGameSettings:GetTutorialState("_ss_dvc_root" .. tostring(n17)) then
									flag11 = true
								else
									flag11 = false
								end

								flag10 = flag11
							end

							pcall(fn38)
							local n20

							if flag10 then
								n20 = 1
							else
								n20 = 0
							end

							n18 += n20 * n19
							n19 *= 2
							n17 += 1
						end

						str3 ..= ("qwertyuiopasdfghjklzxcvbnm0123456789"):sub(n18 % 36 + 1, n18 % 36 + 1)
					end

					list5 = str3
					return
				end

				local now2 = tick()
				local n17 = (math.floor((now2 - math.floor(now2)) * 1e9) + os.time()) % 2147483647

				local function fn38(arg)
					local n18 = n17
					n17 = (1103515245 * n18 + 12345) % 2147483647
					return n17
				end

				local n18 = 0
				local str3 = ""

				for i = 1, 16 do
					local n19 = 0
					local n20 = 1

					for i2 = 1, 5 do
						local flag10 = fn38(17330701) % 100 > 50

						local function fn39()
							UserGameSettings:SetTutorialState("_ss_dvc_root" .. tostring(n18), flag10)
						end

						pcall(fn39)
						local n21

						if flag10 then
							n21 = 1
						else
							n21 = 0
						end

						n19 += n21 * n20
						n20 *= 2
						n18 += 1
					end

					str3 ..= ("qwertyuiopasdfghjklzxcvbnm0123456789"):sub(n19 % 36 + 1, n19 % 36 + 1)
				end

				local function fn39()
					UserGameSettings:SetTutorialState("_ss_dvc_root", true)
				end

				pcall(fn39)
				list5 = str3
			end)

			if list5 and #list5 >= 8 then
				return "DVC_" .. list5
			end
			return nil
		end

		fn18 = function()
			local function fn38()
				if identifyexecutor then
					return identifyexecutor()
				end
				return nil, nil
			end

			local ok, result, result2 = pcall(fn38)
			if ok and result then
				return result, result2
			end

			local function fn39()
				return Hydrogen
			end

			local tbl12 = { check = fn39, name = "Hydrogen" }

			local tbl13 = {
				check = function()
					return getgenv().executor_name
				end,
				name = getgenv().executor_name,
			}

			local function fn40()
				return is_electron_closure
			end

			local tbl14 = { check = fn40, name = "Electron" }

			local function fn41()
				if Drawing then
					return Drawing.new
				end
				return Drawing
			end

			local list5 = {
				{
					check = function()
						return syn
					end,
					name = "Synapse X",
				},
				{
					check = function()
						return fluxus
					end,
					name = "Fluxus",
				},
				{
					check = function()
						return KRNL_LOADED
					end,
					name = "KRNL",
				},
				{
					check = function()
						return is_sirhurt_closure
					end,
					name = "SirHurt",
				},
				{
					check = function()
						return Delta
					end,
					name = "Delta",
				},
				{
					check = function()
						return Arceus
					end,
					name = "Arceus X",
				},
				{
					check = function()
						return Codex
					end,
					name = "Codex",
				},
				tbl12,
				tbl13,
				{
					check = function()
						return is_sentinel_closure
					end,
					name = "Sentinel",
				},
				{
					check = function()
						return PROTOSMASHER_LOADED
					end,
					name = "ProtoSmasher",
				},
				tbl14,
				{
					check = function()
						return pebc_execute
					end,
					name = "Electron",
				},
				{
					check = function()
						return jit
					end,
					name = "EasyExploits/Luau",
				},
				{ check = fn41, name = "Drawing Supported" },
			}

			local name = "Unknown"

			for _, v7 in ipairs(list5) do
				local ok2, result3 = pcall(v7.check)
				if ok2 and result3 then
					name = v7.name
					break
				end
			end

			return name, nil
		end

		fn19 = fn22(function(arg, text2, arg2, arg3)
			local tbl12 = arg3 or {}
			tbl12["Content-Type"] = "application/json"
			local request_

			if request then
				request_ = request
			else
				local request_2, v7, v8

				if syn then
					local request_3 = syn.request

					if request_3 then
						request_ = request_3
					elseif http then
						request_2 = http.request

						if request_2 then
							request_ = request_2
						else
							v7 = http_request

							if v7 then
								request_ = v7
							else
								v8 = fluxus
								request_ = v8 and fluxus.request
							end
						end
					else
						v7 = http_request

						if v7 then
							request_ = v7
						else
							v8 = fluxus
							request_ = v8 and fluxus.request
						end
					end
				elseif http then
					request_2 = http.request

					if request_2 then
						request_ = request_2
					else
						v7 = http_request

						if v7 then
							request_ = v7
						else
							v8 = fluxus
							request_ = v8 and fluxus.request
						end
					end
				else
					v7 = http_request
					request_ = v7 or fluxus and fluxus.request
				end
			end

			if not request_ then
				if text2 == "GET" then
					local ok, result = pcall(function()
						return HttpService:GetAsync(arg)
					end)

					if ok then
						return { StatusCode = 200, Body = result }
					end
				end

				return nil, "No HTTP request function available"
			end

			local ok, result = pcall(function()
				local tbl13 = { Url = arg, Method = text2 or "GET", Headers = tbl12 }
				local json

				if arg2 then
					json = HttpService:JSONEncode(arg2) or nil
				else
					json = nil
					tbl13.Body = json
					return request_(tbl13)
				end

				tbl13.Body = json
				return request_(tbl13)
			end)

			if ok then
				return result
			end
			return nil, tostring(result)
		end)

		local function fn38(arg)
			local sixsenseLoading

			if getgenv then
				sixsenseLoading = getgenv().SIXSENSE_LOADING or _G.SIXSENSE_LOADING
			else
				sixsenseLoading = _G.SIXSENSE_LOADING
			end

			if sixsenseLoading and type(sixsenseLoading) == "table" then
				if sixsenseLoading.Destroyed then
					return false
				end

				if type(sixsenseLoading.ShowErrorPage) ~= "function" then
					return false
				end

				return (pcall(function()
					sixsenseLoading:ShowErrorPage(true)

					if type(sixsenseLoading.SetErrorMessage) == "function" then
						sixsenseLoading:SetErrorMessage(arg or "Failed to load.")
					end

					if type(sixsenseLoading.SetErrorButtons) ~= "function" then
						return
					end

					sixsenseLoading:SetErrorButtons({
						Close = {
							Title = "Close",
							LayoutOrder = 2,
							Callback = function()
								pcall(function()
									sixsenseLoading:Destroy()
								end)
							end,
						},
					})
				end))
			end

			return false
		end

		v2 = nil
		flag = false
		flag2 = false
		flag3 = false

		local list5 = {
			"SIXSENSE_KEY",
			"SIXSENSE_LOADED",
			"SIXSENSE_IS_PREMIUM",
			"SIXSENSE_KEY_TYPE",
			"SIXSENSE_PREMIUM_TOKEN",
			"SIXSENSE_KEY_EXPIRY",
			"SIXSENSE_LOADER_SIGNATURE",
			"SIXSENSE_HWID",
			"SIXSENSE_GAME_NAME",
			"SIXSENSE_GAME_VERSION",
		}

		local function fn39()
			fn3(function(tbl12)
				for _, key in ipairs(list5) do
					tbl12[key] = nil
				end
			end)
		end

		fn20 = function()
			if flag3 then
				return
			end
			flag3 = true
			flag2 = false
			fn33()
			tbl10._running = false
			fn39()

			fn3(function(arg)
				arg.SIXSENSE_LOADER_ACTIVE = nil
				arg.SIXSENSE_VALIDATION_LEASE = nil
				arg.SIXSENSE_WATCHDOG = nil
			end)
		end

		fn21 = function(sixsenseKey, sixsenseHwid, arg, arg2, arg3)
			flag = true
			local keyType = arg2.key_type or "free"
			local flag10 = keyType == "premium"
			local sixsenseIsPremium, v7, sixsensePremiumToken

			if flag10 then
				sixsenseIsPremium = flag10
				v7 = fn8(sixsenseKey .. "|" .. keyType .. "|" .. os.time() .. "|" .. sixsenseHwid)
				sixsensePremiumToken = v7 or nil
			else
				local flag11 = keyType == "admin"

				if flag11 then
					sixsenseIsPremium = flag11
					v7 = fn8(sixsenseKey .. "|" .. keyType .. "|" .. os.time() .. "|" .. sixsenseHwid)
					sixsensePremiumToken = v7 or nil
				else
					sixsenseIsPremium = keyType == "developer"

					if sixsenseIsPremium then
						sixsensePremiumToken = fn8(sixsenseKey .. "|" .. keyType .. "|" .. os.time() .. "|" .. sixsenseHwid) or nil
					else
						sixsensePremiumToken = nil
					end
				end
			end

			local function fn40(arg4)
				arg4.SIXSENSE_KEY = sixsenseKey
				arg4.SIXSENSE_LOADED = nil
				arg4.SIXSENSE_IS_PREMIUM = sixsenseIsPremium
				arg4.SIXSENSE_KEY_TYPE = keyType
				arg4.SIXSENSE_PREMIUM_TOKEN = sixsensePremiumToken
				arg4.SIXSENSE_KEY_EXPIRY = arg2.expires_at or arg2.expiry
				arg4.SIXSENSE_LOADER_SIGNATURE = "SXS_LOADER_v" .. tbl4.VERSION .. "_" .. os.time()
				arg4.SIXSENSE_HWID = sixsenseHwid
				arg4.SIXSENSE_GAME_NAME = arg2.game and arg2.game.name
				arg4.SIXSENSE_GAME_VERSION = arg2.game and arg2.game.version
			end

			fn3(fn40)
			fn37(sixsenseKey)

			if v2 then
				v2:Unload()
			end

			local start = util.start
			local name

			if arg2.game then
				name = arg2.game.name or instance.Name
			else
				name = instance.Name
			end

			start(util, name)

			local function fn41()
				local v8 = fn35(arg3, true)

				if not v8 or v8 == "" then
					error("Empty script response")
				end

				local chunk, v9 = loadstring(v8)

				if not chunk then
					error("Failed to compile: " .. tostring(v9))
				end

				chunk()
			end

			local ok, result = pcall(fn41)
			flag = false
			util:finish(ok, result)

			if ok then
				flag2 = true

				local function fn42(arg4)
					arg4.SIXSENSE_LOADED = true
				end

				fn3(fn42)
				fn32(sixsenseKey, sixsenseHwid, arg)
				local library

				if getgenv then
					library = getgenv().Library or shared.Library
				else
					library = shared.Library
				end

				if type(library) == "table" then
					if library == v2 then
						return true
					end

					if type(library.OnUnload) == "function" then
						library:OnUnload(fn20)
						return true
					end
				end

				return true
			end

			warn("[sixsense] Failed to load game script: " .. tostring(result))
			fn39()

			if v2 then
				fn20()
			end

			fn38("Failed to load. Close and execute the loader again to revalidate.")
			return false
		end

		local sixsenseKey

		if getgenv then
			sixsenseKey = getgenv().SIXSENSE_KEY

			if sixsenseKey then
				done3 = true
			end
		end

		if not done3 then
			sixsenseKey = _G.SIXSENSE_KEY
		end

		text = fn13(sixsenseKey)
	end

	local tbl7
	local flag4 = true

	if text then
		tbl7 = nil

		if text ~= "" then
			tbl5:log("preset-key", "found preset key, validating...")

			if tbl4.DEBUG then
				print("[sixsense] Validating preset key...")
			end

			local v3 = fn16()
			local executor = fn18()
			local str3 = tbl4.API_URL .. "/validate"
			local tbl8 = { key = text, hwid = fn8(v3), device_id = fn17() }
			local list2

			if not (#list > 0) then
				list2 = nil
			else
				list2 = list
			end

			tbl8.hwid_spoof = list2
			tbl8.executor = executor
			tbl8.place_id = instance.PlaceId
			tbl8.game_name = instance.Name
			tbl8.player_name = localPlayer.Name
			tbl8.player_id = localPlayer.UserId

			if tbl4.ENCODE_REQUEST then
				tbl8._enc = 1
			else
				tbl8._enc = nil
			end

			local post = fn19(str3, "POST", tbl8)

			if post then
				local done10 = false
				local done2 = false
				local v4 = fn11(post)
				local num2 = post.StatusCode

				if not num2 then
					num2 = post.status_code

					if not num2 then
						num2 = post.Status

						if not num2 then
							done10 = true
						end
					end
				end

				if not done10 and num2 >= 400 then
					if tbl4.DEBUG then
						warn("[sixsense] Preset key: Server returned status " .. num2)
					end

					local ok, result = pcall(function()
						return HttpService:JSONDecode(v4)
					end)

					tbl7 = nil

					if ok then
						tbl7 = nil

						if type(result) == "table" then
							tbl7 = nil

							if result.error then
								local done9 = false
								local error_ = result.error
								local v5 = fn4(result)

								local tbl9 = {
									[tbl6.E201] = "key not found or invalid.",
									[tbl6.E202] = "key has expired. get a new key from discord.",
									[tbl6.E203] = "key not redeemed yet. use /redeem in discord.",
									[tbl6.E204] = "hwid mismatch. this key is bound to another device.",
									[tbl6.E205] = "key has been banned by admin.",
									[tbl6.E206] = "this game is not supported by your key.",
									[tbl6.E207] = "this key is locked to another game. each key can only be used in one game.",
									[tbl6.E208] = "your key's reseller has been suspended. contact the reseller or sixsense support.",
									[tbl6.E209] = "this key has been deactivated.",
									[tbl6.E210] = "your key is not eligible for this script. get the right key from discord.",
									[tbl6.E501] = "this game is currently under maintenance. please try again later.",
									[tbl6.E003] = "invalid request format.",
								}

								if v5 ~= tbl6.E207 and error_ ~= "GAME_LOCKED" then
									if v5 ~= tbl6.E204 then
										if v5 ~= tbl6.E205 then
											if error_ ~= "KEY_NOT_REDEEMED" then
												local str4 = tbl9[v5]
												local tbl10, error_2

												if not str4 then
													str4 = "validation failed. check your key."
												end

												tbl10 = tbl5
												error_2 = tbl5.error
												error_2(tbl10, "preset-key", v5 .. ": " .. str4)
												tbl7 = nil

												if Library then
													Library:Notify({
														Title = "Error " .. v5,
														Description = str4,
														Time = 5,
													})

													tbl7 = nil
												end
											else
												tbl5:error("preset-key", "E203: key not activated! use /redeem in discord")
												tbl7 = nil

												if Library then
													Library:Notify({
														Title = "Error " .. tbl6.E203,
														Description = "key not activated yet!\n1. join: " .. tbl4.DISCORD .. "\n2. use: /redeem\n3. try again!",
														Time = 15,
													})

													tbl7 = nil
												end
											end
										else
											tbl7 = fn5(result)
											tbl5:error("preset-key", "E205: " .. tbl7.Description)
										end
									else
										local message = result.message
										local tbl10, error_2

										if not message then
											message = "this key is bound to another device. if you are a premium user contact support for hwid reset."
										end

										tbl10 = tbl5
										error_2 = tbl5.error
										error_2(tbl10, "preset-key", "E204: " .. message)

										if Library then
											Library:Notify({
												Title = "Error " .. tbl6.E204,
												Description = message,
												Time = 10,
											})

											local n2 = n + 2939349308
											n = n2 % 4294967296 - n2 % 4294967296 % 1 + 1355617988
										end

										tbl7 = nil
									end
								else
									done9 = true
								end

								if done9 then
									local message = result.message
									local tbl10, error_2

									if not message then
										message = "this key is locked to another game."
									end

									tbl10 = tbl5
									error_2 = tbl5.error
									error_2(tbl10, "preset-key", "E207: " .. message)
									tbl7 = nil

									if Library then
										Library:Notify({
											Title = "Error " .. tbl6.E207,
											Description = message .. "\n\neach key can only be used in one game.",
											Time = 10,
										})

										tbl7 = nil
									end
								end
							end
						end
					end

					done2 = true
				end

				if not done2 then
					local v5, v6 = fn6(post, v4)

					if v5 then
						local done15 = false

						local ok, result = pcall(function()
							return HttpService:JSONDecode(v4)
						end)

						if ok and result then
							local v7, v8 = fn12(result)

							if v7 then
								if result.success then
									local done8 = false
									local done = false
									local v9

									if result.game then
										v9 = nil

										if result.game.script_url then
											local game_ = result.game
											local list3 = fn7(game_.script_url)
											v9 = nil

											if list3 then
												v9 = nil

												if #list3 > 0 then
													v9 = fn9(list3, result.script_token)
												end
											end

											if v9 then
												done8 = true
											end
										elseif v9 then
											done8 = true
										end
									elseif v9 then
										done8 = true
									end

									if not done8 then
										warn("[sixsense] No script URL provided by server")
										tbl7 = nil
										done = true
									end

									if not done then
										flag4 = not fn21(text, v3, executor, result, v9)
										tbl7 = nil
									end
								else
									tbl7 = nil

									if tbl4.DEBUG then
										warn("[sixsense] Validation failed: " .. tostring(result.error or result.message))
										tbl7 = nil
									end
								end
							else
								if tbl4.DEBUG then
									local n2 = n + 3681427421
									warn("[sixsense] Data validation: " .. tostring(v8))
									n = n2 % 4294967296 - n2 % 4294967296 % 1 + 613539875
								end

								tbl7 = nil

								if v8 == tbl6.E205 then
									tbl7 = fn5(result)
									tbl5:error("preset-key", "E205: " .. tbl7.Description)
								end
							end
						else
							done15 = true
						end

						if done15 then
							tbl7 = nil

							if tbl4.DEBUG then
								warn("[sixsense] Failed to parse response")
								tbl7 = nil
							end
						end
					elseif tbl4.DEBUG then
						warn("[sixsense] Security check failed: " .. tostring(v6))
						tbl7 = nil
					else
						tbl7 = nil
					end
				end
			else
				tbl7 = nil

				if tbl4.DEBUG then
					warn("[sixsense] Connection error")
					tbl7 = nil
				end
			end
		end
	end

	local state = 1
	local v3, v4, executor, str3, tbl8, list2, post, done14, done7, v5, num2, done17, done13, ok, result, done19, error_, v6, tbl9, message, str4, message2, v7, n2, v8, done18, result2, v9, warnFunction, toString, v10, done16, done12, done6, v11, list3, lua, lua2, url, fn22, fn23, input, n3, fn24, subTab, fn25, informationCanvas, list4, list5, gui, fn26, forF101, forS101, forC101, forIter101, num3, options, n4, purchaseCanvas, list6, gui2, tbl10, fn27, v12, v13, v14, num4, instance2, frame, instance3, color, label, text2, textColor3, textTransparency, textLabel, v15, list7, n5, forF103, forS103, forC103, forIter103, v16, lua3, notify, imageLabel, label2, text3

	while true do
		if state < 78 then
			if state < 39 then
				if state == 1 then
					v3 = nil

					if flag4 then
						state = 2
					else
						state = 3
					end
				elseif state == 2 then
					v3 = fn15(249896591)

					if v3 then
						state = 4
					else
						state = 3
					end
				elseif state == 3 then
					if flag4 then
						state = 109
					else
						state = 108
					end
				elseif state == 4 then
					if v3 ~= text then
						state = 5
					else
						state = 109
					end
				elseif state == 5 then
					tbl5:log("saved-key", "found saved key, validating...")

					if tbl4.DEBUG then
						state = 6
					else
						state = 7
					end
				elseif state == 6 then
					print("[sixsense] Checking saved key...")
					state = 7
				elseif state == 7 then
					v4 = fn16()
					executor = fn18()
					str3 = tbl4.API_URL .. "/validate"
					tbl8 = { key = v3, hwid = fn8(v4), device_id = fn17() }

					if not (#list > 0) then
						state = 9
					else
						state = 8
					end
				elseif state == 8 then
					list2 = list
					state = 10
				elseif state == 9 then
					list2 = nil
					state = 10
				elseif state == 10 then
					tbl8.hwid_spoof = list2
					tbl8.executor = executor
					tbl8.place_id = instance.PlaceId
					tbl8.game_name = instance.Name
					tbl8.player_name = localPlayer.Name
					tbl8.player_id = localPlayer.UserId

					if tbl4.ENCODE_REQUEST then
						state = 12
					else
						state = 11
					end
				elseif state == 11 then
					tbl8._enc = nil
					state = 13
				elseif state == 12 then
					tbl8._enc = 1
					state = 13
				elseif state == 13 then
					post = fn19(str3, "POST", tbl8)

					if post then
						state = 16
					else
						state = 14
					end
				elseif state == 14 then
					if tbl4.DEBUG then
						state = 15
					else
						state = 107
					end
				elseif state == 15 then
					warn("[sixsense] Connection error")
					state = 107
				elseif state == 16 then
					done14 = false
					done7 = false
					v5 = fn11(post)
					num2 = post.StatusCode

					if num2 then
						state = 22
					else
						state = 17
					end
				elseif state == 17 then
					num2 = post.status_code

					if num2 then
						state = 22
					else
						state = 18
					end
				elseif state == 18 then
					num2 = post.Status

					if num2 then
						state = 22
					else
						state = 19
					end
				elseif state == 19 then
					state = 20
				elseif state == 20 then
					done7 = true
					state = 21
				elseif state == 21 then
					done14 = true
					state = 22
				elseif state == 22 then
					if done14 then
						state = 66
					else
						state = 23
					end
				elseif state == 23 then
					if not (num2 >= 400) then
						state = 65
					else
						state = 24
					end
				elseif state == 24 then
					if tbl4.DEBUG then
						state = 25
					else
						state = 26
					end
				elseif state == 25 then
					warn("[sixsense] Saved key: Server returned status " .. num2)
					state = 26
				elseif state == 26 then
					done17 = false
					done13 = false

					ok, result = pcall(function()
						return HttpService:JSONDecode(v5)
					end)

					if ok then
						state = 27
					else
						state = 51
					end
				elseif state == 27 then
					if type(result) ~= "table" then
						state = 51
					else
						state = 28
					end
				elseif state == 28 then
					if result.error then
						state = 29
					else
						state = 51
					end
				elseif state == 29 then
					done19 = false
					error_ = result.error
					v6 = fn4(result)

					tbl9 = {
						[tbl6.E201] = "saved key is no longer valid.",
						[tbl6.E202] = "saved key has expired. get a new key from discord.",
						[tbl6.E204] = "hwid mismatch. saved key is bound to another device.",
						[tbl6.E205] = "your account has been banned.",
					}

					local e206 = tbl6.E206
					tbl9[e206] = "this game is not supported by your key."
					tbl9[tbl6.E207] = "this key is locked to another game."
					tbl9[tbl6.E209] = "this key has been deactivated."
					tbl9[tbl6.E210] = "your key is not eligible for this script."
					tbl9[tbl6.E501] = "this game is currently under maintenance. please try again later."

					if v6 ~= tbl6.E207 then
						state = 31
					else
						state = 30
					end
				elseif state == 30 then
					done19 = true
					state = 44
				elseif state == 31 then
					if error_ ~= "GAME_LOCKED" then
						state = 33
					else
						state = 32
					end
				elseif state == 32 then
					done19 = true
					state = 44
				elseif state == 33 then
					if v6 ~= tbl6.E205 then
						state = 35
					else
						state = 34
					end
				elseif state == 34 then
					tbl7 = fn5(result)
					tbl5:error("saved-key", "E205: " .. tbl7.Description)
					state = 44
				elseif state == 35 then
					if v6 ~= tbl6.E204 then
						state = 40
					else
						state = 36
					end
				elseif state == 36 then
					message = result.message

					if message then
						state = 38
					else
						state = 37
					end
				elseif state == 37 then
					message = "this key is bound to another device."
					state = 38
				elseif state == 38 then
					tbl5:error("saved-key", "E204: " .. message)

					if Library then
						state = 39
					else
						state = 44
					end
				end
			elseif state == 39 then
				Library:Notify({ Title = "Error " .. tbl6.E204, Description = message, Time = 10 })
				state = 44
			elseif state == 40 then
				str4 = tbl9[v6]

				if str4 then
					state = 42
				else
					state = 41
				end
			elseif state == 41 then
				str4 = "saved key validation failed."
				state = 42
			elseif state == 42 then
				tbl5:error("saved-key", v6 .. ": " .. str4)

				if Library then
					state = 43
				else
					state = 44
				end
			elseif state == 43 then
				Library:Notify({ Title = "Error " .. v6, Description = str4, Time = 5 })
				state = 44
			elseif state == 44 then
				if done19 then
					state = 45
				else
					state = 49
				end
			elseif state == 45 then
				message2 = result.message

				if message2 then
					state = 47
				else
					state = 46
				end
			elseif state == 46 then
				message2 = "this key is locked to another game."
				state = 47
			elseif state == 47 then
				tbl5:error("saved-key", "E207: " .. message2)

				if Library then
					state = 48
				else
					state = 49
				end
			elseif state == 48 then
				Library:Notify({
					Title = "Error " .. tbl6.E207,
					Description = message2 .. "\n\neach key can only be used in one game.",
					Time = 10,
				})

				state = 49
			elseif state == 49 then
				state = 50
			elseif state == 50 then
				done17 = true
				state = 51
			elseif state == 51 then
				if done17 then
					state = 54
				else
					state = 52
				end
			elseif state == 52 then
				if ok then
					state = 54
				else
					state = 53
				end
			elseif state == 53 then
				done13 = true
				state = 54
			elseif state == 54 then
				if done13 then
					state = 66
				else
					state = 55
				end
			elseif state == 55 then
				if type(result) ~= "table" then
					state = 66
				else
					state = 56
				end
			elseif state == 56 then
				v7 = fn4(result)

				if v7 ~= tbl6.E201 then
					state = 58
				else
					state = 57
				end
			elseif state == 57 then
				fn14(306294651)
				v3 = nil
				state = 66
			elseif state == 58 then
				if v7 ~= tbl6.E202 then
					state = 60
				else
					state = 59
				end
			elseif state == 59 then
				fn14(306294651)
				v3 = nil
				state = 66
			elseif state == 60 then
				local n6 = n + 1469674654
				n2 = n6 % 4294967296 - n6 % 4294967296 % 1

				if v7 == tbl6.E205 then
					state = 63
				else
					state = 61
				end
			elseif state == 61 then
				if v7 ~= tbl6.E209 then
					state = 64
				else
					state = 62
				end
			elseif state == 62 then
				fn14(306294651)
				v3 = nil
				state = 64
			elseif state == 63 then
				local n6 = bit32.bxor(n2, 3178448455)
				fn14(n6)
				v3 = nil
				state = 64
			elseif state == 64 then
				local n6 = n2 + 2825292642
				n = n6 % 4294967296 - n6 % 4294967296 % 1
				state = 66
			elseif state == 65 then
				done7 = true
				state = 66
			elseif state == 66 then
				if done7 then
					state = 67
				else
					state = 106
				end
			elseif state == 67 then
				local v17
				v17, v8 = fn6(post, v5)

				if v17 then
					state = 70
				else
					state = 68
				end
			elseif state == 68 then
				if tbl4.DEBUG then
					state = 69
				else
					state = 106
				end
			elseif state == 69 then
				warn("[sixsense] Saved key security check failed: " .. tostring(v8))
				state = 106
			elseif state == 70 then
				done18 = false
				local ok2

				ok2, result2 = pcall(function()
					return HttpService:JSONDecode(v5)
				end)

				if ok2 then
					state = 72
				else
					state = 71
				end
			elseif state == 71 then
				done18 = true
				state = 103
			elseif state == 72 then
				if result2 then
					state = 74
				else
					state = 73
				end
			elseif state == 73 then
				done18 = true
				state = 103
			elseif state == 74 then
				local v17
				v17, v9 = fn12(result2)

				if v17 then
					state = 79
				else
					state = 75
				end
			elseif state == 75 then
				if tbl4.DEBUG then
					state = 76
				else
					state = 77
				end
			elseif state == 76 then
				warn("[sixsense] Saved key data validation: " .. tostring(v9))
				state = 77
			elseif state == 77 then
				if v9 ~= tbl6.E205 then
					state = 103
				else
					state = 78
				end
			end
		elseif state < 117 then
			if state == 78 then
				tbl7 = fn5(result2)
				tbl5:error("saved-key", "E205: " .. tbl7.Description)
				local n6 = bit32.bxor(n, 1171839973)
				fn14(n6)
				v3 = nil
				state = 103
			elseif state == 79 then
				if result2.success then
					state = 85
				else
					state = 80
				end
			elseif state == 80 then
				if tbl4.DEBUG then
					state = 81
				else
					state = 84
				end
			elseif state == 81 then
				warnFunction = warn
				toString = tostring
				v10 = result2.error

				if v10 then
					state = 83
				else
					state = 82
				end
			elseif state == 82 then
				v10 = result2.message
				state = 83
			elseif state == 83 then
				warnFunction("[sixsense] Saved key invalid: " .. toString(v10))
				state = 84
			elseif state == 84 then
				fn14(306294651)
				v3 = nil
				state = 103
			elseif state == 85 then
				done16 = false
				done12 = false
				done6 = false
				v11 = nil

				if result2.game then
					state = 86
				else
					state = 93
				end
			elseif state == 86 then
				v11 = nil

				if result2.game.script_url then
					state = 87
				else
					state = 93
				end
			elseif state == 87 then
				list3 = fn7(result2.game.script_url)
				v11 = nil

				if list3 then
					state = 88
				else
					state = 93
				end
			elseif state == 88 then
				v11 = nil

				if not (#list3 > 0) then
					state = 93
				else
					state = 89
				end
			elseif state == 89 then
				v11 = fn9(list3, result2.script_token)

				if v11 then
					state = 91
				else
					state = 90
				end
			elseif state == 90 then
				done16 = true
				state = 93
			elseif state == 91 then
				done12 = true
				state = 92
			elseif state == 92 then
				done16 = true
				state = 93
			elseif state == 93 then
				if done16 then
					state = 96
				else
					state = 94
				end
			elseif state == 94 then
				if v11 then
					state = 95
				else
					state = 96
				end
			elseif state == 95 then
				done12 = true
				state = 96
			elseif state == 96 then
				if done12 then
					state = 101
				else
					state = 97
				end
			elseif state == 97 then
				if tbl4.DEBUG then
					state = 99
				else
					state = 98
				end
			elseif state == 98 then
				done6 = true
				state = 101
			elseif state == 99 then
				warn("[sixsense] No script URL provided")
				state = 100
			elseif state == 100 then
				done6 = true
				state = 101
			elseif state == 101 then
				if done6 then
					state = 103
				else
					state = 102
				end
			elseif state == 102 then
				flag4 = not fn21(v3, v4, executor, result2, v11)
				state = 103
			elseif state == 103 then
				if done18 then
					state = 104
				else
					state = 106
				end
			elseif state == 104 then
				if tbl4.DEBUG then
					state = 105
				else
					state = 106
				end
			elseif state == 105 then
				warn("[sixsense] Failed to parse saved key response")
				state = 106
			elseif state == 106 then
				state = 107
			elseif state == 107 then
				if flag4 then
					state = 109
				else
					state = 108
				end
			elseif state == 108 then
				tbl5:done("key validated, script loaded successfully")
				return
			elseif state == 109 then
				tbl5:log("ui", "loader connected")

				if getgenv then
					state = 110
				else
					state = 111
				end
			elseif state == 110 then
				getgenv().Library = nil
				state = 111
			elseif state == 111 then
				lua = fn10("library.lua", 178672783)

				if not lua then
					state = 112
				else
					state = 113
				end
			elseif state == 112 then
				tbl5:error("ui", "failed to load UI library from " .. str2)
				fn20()
				error("[sixsense] Failed to load Library. Check your internet or try a different executor.")
				state = 113
			elseif state == 113 then
				v2 = lua

				lua:OnUnload(function()
					if not flag and not flag2 then
						fn20()
						return
					end
				end)

				local n6 = bit32.bxor(n, 1564418065)
				lua2 = fn10("addons/ThemeManager.lua", n6)

				if lua2 then
					state = 116
				else
					state = 114
				end
			elseif state == 114 then
				if tbl4.DEBUG then
					state = 115
				else
					state = 117
				end
			elseif state == 115 then
				warn("[sixsense] ThemeManager unavailable")
				state = 117
			elseif state == 116 then
				lua2:SetLibrary(lua)
				lua2:SetFolder("sixsense")
				lua2:LoadDefault(true)
				state = 117
			end
		elseif state == 117 then
			local window = lua:CreateWindow({
				Title = "sixsense",
				Version = "feel the sense",
				Footer = "v" .. tbl4.VERSION .. " | " .. tbl4.DISCORD,
				Size = UDim2.new(0, 670, 0, 320),
				Position = UDim2.new(0.5, 0, 0.5, 0),
				Center = true,
				AutoShow = true,
				Resizable = false,
				Font = lua.Scheme.Font,
				ToggleKeybind = Enum.KeyCode.End,
				Icon = lua:GetLogo(),
			})

			url = "https://sixsense.lol"

			fn22 = function(_, arg2, tbl11)
				local instance4 = Instance.new(arg2)
				local label3 = {}
				local label4 = { DPIOffset = {} }

				if instance4:IsA("GuiObject") then
					instance4.BorderSizePixel = 0
					instance4.BackgroundTransparency = 1
				end

				if instance4:IsA("TextLabel") or instance4:IsA("TextButton") then
					instance4.FontFace = lua.Scheme.Font
					instance4.TextColor3 = lua.Scheme.FontColor
					instance4.TextSize = 12 * lua.DPIScale
					label3.FontFace = "Font"
					label3.TextColor3 = "FontColor"
					label4.TextSize = 12
				end

				for k, v17 in pairs(tbl11) do
					if k ~= "Text" then
						if type(v17) == "string" then
							if lua.Scheme[v17] then
								label3[k] = v17
								instance4[k] = lua.Scheme[v17]
							elseif type(v17) ~= "function" then
								if k == "Size" or k == "Position" then
									if typeof(v17) == "UDim2" then
										label4[k] = v17
										instance4[k] = UDim2.new(v17.X.Scale, v17.X.Offset * lua.DPIScale, v17.Y.Scale, v17.Y.Offset * lua.DPIScale)
									elseif typeof(v17) ~= "UDim" then
										if k ~= "TextSize" then
											instance4[k] = v17
										else
											label4[k] = v17
											instance4[k] = v17 * lua.DPIScale
										end
									else
										label4[k] = v17
										instance4[k] = UDim.new(v17.Scale, v17.Offset * lua.DPIScale)
									end
								elseif typeof(v17) ~= "UDim" then
									if k ~= "TextSize" then
										instance4[k] = v17
									else
										label4[k] = v17
										instance4[k] = v17 * lua.DPIScale
									end
								else
									label4[k] = v17
									instance4[k] = UDim.new(v17.Scale, v17.Offset * lua.DPIScale)
								end
							else
								label3[k] = v17
								instance4[k] = v17()
							end
						elseif type(v17) ~= "function" then
							if k == "Size" or k == "Position" then
								if typeof(v17) == "UDim2" then
									label4[k] = v17
									instance4[k] = UDim2.new(v17.X.Scale, v17.X.Offset * lua.DPIScale, v17.Y.Scale, v17.Y.Offset * lua.DPIScale)
								elseif typeof(v17) ~= "UDim" then
									if k ~= "TextSize" then
										instance4[k] = v17
									else
										label4[k] = v17
										instance4[k] = v17 * lua.DPIScale
									end
								else
									label4[k] = v17
									instance4[k] = UDim.new(v17.Scale, v17.Offset * lua.DPIScale)
								end
							elseif typeof(v17) ~= "UDim" then
								if k ~= "TextSize" then
									instance4[k] = v17
								else
									label4[k] = v17
									instance4[k] = v17 * lua.DPIScale
								end
							else
								label4[k] = v17
								instance4[k] = UDim.new(v17.Scale, v17.Offset * lua.DPIScale)
							end
						else
							label3[k] = v17
							instance4[k] = v17()
						end
					elseif type(v17) ~= "function" then
						if k == "Size" or k == "Position" then
							if typeof(v17) == "UDim2" then
								label4[k] = v17
								instance4[k] = UDim2.new(v17.X.Scale, v17.X.Offset * lua.DPIScale, v17.Y.Scale, v17.Y.Offset * lua.DPIScale)
							elseif typeof(v17) ~= "UDim" then
								if k ~= "TextSize" then
									instance4[k] = v17
								else
									label4[k] = v17
									instance4[k] = v17 * lua.DPIScale
								end
							else
								label4[k] = v17
								instance4[k] = UDim.new(v17.Scale, v17.Offset * lua.DPIScale)
							end
						elseif typeof(v17) ~= "UDim" then
							if k ~= "TextSize" then
								instance4[k] = v17
							else
								label4[k] = v17
								instance4[k] = v17 * lua.DPIScale
							end
						else
							label4[k] = v17
							instance4[k] = UDim.new(v17.Scale, v17.Offset * lua.DPIScale)
						end
					else
						label3[k] = v17
						instance4[k] = v17()
					end
				end

				lua:AddToRegistry(instance4, label3)
				lua.DPIRegistry[instance4] = label4
				return instance4
			end

			fn23 = function()
				local function fn28(num5)
					if not (num5 <= 0.04045) then
						return ((num5 + 0.055) / 1.055) ^ 2.4
					end
					return num5 / 12.92
				end

				local accentColor = lua.Scheme.AccentColor
				if not (0.2126 * fn28(accentColor.R, 161605618) + 0.7152 * fn28(accentColor.G, 161605618) + 0.0722 * fn28(accentColor.B, 161605618) > 0.179) then
					return Color3.new(1, 1, 1)
				end
				return Color3.new(0, 0, 0)
			end

			local keyTab = window:AddKeyTab({ Name = "Key System", Icon = "key" })
			local label3 = keyTab:AddLabel({ Text = "Authentication", Size = 14 })
			local str5 = ""
			local flag5 = false
			local sixsenseValidationLease
			local button

			local function fn28()
				local flag6 = false

				fn3(function(tbl11)
					if rawget(tbl11, "SIXSENSE_VALIDATION_LEASE") ~= nil then
						flag6 = true
						return
					end
				end)

				if flag6 then
					return false
				end
				sixsenseValidationLease = {}

				fn3(function(arg)
					arg.SIXSENSE_VALIDATION_LEASE = sixsenseValidationLease
				end)

				return true
			end

			local function fn29(arg)
				if sixsenseValidationLease ~= arg then
					return
				end

				fn3(function(arg2)
					if arg2.SIXSENSE_VALIDATION_LEASE ~= arg then
						return
					end
					arg2.SIXSENSE_VALIDATION_LEASE = nil
				end)

				sixsenseValidationLease = nil
				if lua.Unloaded then
					return
				end
				button:SetDisabled(false)
			end

			local function fn30(arg)
				local sixsenseValidationLease2 = sixsenseValidationLease

				arg.OnClose = function()
					fn29(sixsenseValidationLease2)
				end

				return lua:Notify(arg)
			end

			input = keyTab:AddInput("KeyInput", {
				Text = "",
				Default = "",
				Placeholder = "Key",
				MaxLength = 18,
				Finished = false,
				ClearTextOnFocus = false,
				Callback = function(arg)
					str5 = fn13(arg) or ""
				end,
			})

			local function fn31(arg)
				if arg then
					local instance4 = lua:Notify({ Title = "Validating", Description = "checking your key...", Time = 10 })
					local v17 = fn16()
					local executor2 = fn18()
					local v18 = fn8(v17)
					local str6 = tbl4.API_URL .. "/validate"
					local tbl11 = { key = arg, hwid = v18, device_id = fn17() }
					local list8

					if not (#list > 0) then
						list8 = nil
					else
						list8 = list or nil
					end

					tbl11.hwid_spoof = list8
					tbl11.executor = executor2
					tbl11.place_id = instance.PlaceId
					tbl11.game_name = instance.Name
					tbl11.player_name = localPlayer.Name
					tbl11.player_id = localPlayer.UserId

					if tbl4.ENCODE_REQUEST then
						tbl11._enc = 1
					else
						tbl11._enc = nil
					end

					local post2 = fn19(str6, "POST", tbl11)
					if flag3 then
						return
					end

					if lua.Unloaded then
						return
					end
					local statusCode, v19, protectedCall, fn32, result3, ok2, error_2, v20, tbl12, e501, str7, message3, options2, tbl13, protectedCall2, fn33, v21, str8, tbl14, v22, e101, v23, e105, name, v24, list9, description, error_3, v25, tbl15, protectedCall3, fn34, description2

					if instance4 then
						local ok3, message4, success, name2, options3, tbl16, str9, message5, message6, options4

						if instance4.Destroy then
							instance4:Destroy()

							if post2 then
								statusCode = post2.StatusCode or post2.status_code or post2.Status or 0
								v19 = fn11(post2)
								protectedCall = pcall

								fn32 = function()
									return HttpService:JSONDecode(v19)
								end

								ok3, result3 = protectedCall(fn32)
								ok2 = ok3

								if statusCode >= 400 then
									if ok2 and result3 and result3.error then
										error_2 = result3.error
										v20 = fn4(result3)

										tbl12 = {
											[tbl6.E201] = "key not found or invalid.",
											[tbl6.E202] = "key has expired. get a new key from discord.",
											[tbl6.E203] = "key not redeemed yet. use /redeem in discord.",
											[tbl6.E204] = "hwid mismatch. this key is bound to another device.",
											[tbl6.E205] = "key has been banned by admin.",
											[tbl6.E206] = "this game is not supported by your key.",
											[tbl6.E207] = "this key is locked to another game. each key can only be used in one game.",
											[tbl6.E208] = "your key's reseller has been suspended. contact the reseller or sixsense support.",
											[tbl6.E209] = "this key has been deactivated.",
											[tbl6.E210] = "your key is not eligible for this script. get the right key from discord.",
										}

										e501 = tbl6.E501
										tbl12[e501] = "this game is currently under maintenance. please try again later."
										tbl12[tbl6.E003] = "invalid request format."

										if error_2 ~= "KEY_NOT_REDEEMED" then
											if v20 ~= tbl6.E205 then
												if v20 ~= tbl6.E207 and error_2 ~= "GAME_LOCKED" then
													if v20 ~= tbl6.E208 and error_2 ~= "RESELLER_SUSPENDED" then
														if v20 ~= tbl6.E204 then
															str7 = tbl12[v20] or "validation failed. check your key."

															fn30({
																Title = "Error " .. v20,
																Description = str7,
																Time = 5,
															})

															if tbl4.DEBUG then
																warn("[sixsense] Server error: " .. error_2 .. " (status: " .. statusCode .. ")")
																return
															end
															return
														end

														message3 = result3.message or "this key is bound to another device."
														options2 = {}
														tbl13 = tbl6
														options2.Title = "Error " .. tbl13.E204
														options2.Description = message3
														options2.Time = 10
														fn30(options2)
														return
													end

													fn30({
														Title = "Error " .. tbl6.E208,
														Description = "the reseller who sold this key has been suspended.\ncontact the reseller or sixsense support.",
														Time = 15,
													})

													return
												end

												message4 = result3.message or "this key is locked to another game."

												fn30({
													Title = "Error " .. tbl6.E207,
													Description = message4 .. "\n\neach key can only be used in one game.",
													Time = 10,
												})

												return
											end

											fn30(fn5(result3))
											return
										end

										fn30({
											Title = "Error " .. tbl6.E203,
											Description = "key not activated yet!\n" .. "1. join: " .. tbl4.DISCORD .. "\n2. use: /redeem\n3. try again!",
											Time = 15,
										})

										protectedCall2 = pcall

										fn33 = function()
											if setclipboard then
												setclipboard("https://" .. tbl4.DISCORD)
												return
											end
										end

										protectedCall2(fn33)
										return
									end

									v21 = tbl6.E002

									if statusCode ~= 400 then
										if statusCode ~= 401 then
											if statusCode ~= 403 then
												if statusCode ~= 404 then
													if statusCode ~= 409 then
														if statusCode ~= 410 then
															if statusCode ~= 429 then
																str8 = "server error. try again later."

																if statusCode >= 500 and statusCode < 600 then
																	v21 = tbl6.E002
																	str8 = "server unavailable. try again later."
																end
															else
																v21 = tbl6.E004
																str8 = "rate limited. wait a moment and retry."
															end
														else
															v21 = tbl6.E202
															str8 = "key has expired. get a new key."
														end
													else
														v21 = tbl6.E204
														str8 = "hwid conflict. key used on another device."
													end
												else
													v21 = tbl6.E201
													str8 = "key not found in database."
												end
											else
												v21 = tbl6.E201
												str8 = "key rejected by server."
											end
										else
											v21 = tbl6.E201
											str8 = "key authentication failed."
										end
									else
										v21 = tbl6.E003
										str8 = "bad request. check your input."
									end

									fn30({ Title = "Error " .. v21, Description = str8, Time = 5 })
									tbl14 = tbl4
									if tbl14.DEBUG then
										warn("[sixsense] Server returned status: " .. statusCode)
										return
									end
									return
								end

								v22, e101 = fn6(post2, v19)

								if v22 then
									if ok2 and result3 then
										success = result3.success

										if success and not result3.error then
											if result3.success then
												v23, e105 = fn12(result3)

												if v23 then
													name = instance.Name
													v24 = nil

													if result3.game then
														v24 = nil

														if result3.game.script_url then
															list9 = fn7(result3.game.script_url)
															v24 = nil

															if list9 then
																v24 = nil

																if #list9 > 0 then
																	v24 = fn9(list9, result3.script_token)
																end
															end

															name2 = result3.game.name
															name = name2 or name

															if v24 then
																fn30({
																	Title = "Success!",
																	Description = "key validated for " .. name .. "! loading script...",
																	Time = 3,
																})

																fn21(arg, v17, executor2, result3, v24)
																return
															end
														elseif v24 then
															fn30({
																Title = "Success!",
																Description = "key validated for " .. name .. "! loading script...",
																Time = 3,
															})

															fn21(arg, v17, executor2, result3, v24)
															return
														end
													elseif v24 then
														fn30({
															Title = "Success!",
															Description = "key validated for " .. name .. "! loading script...",
															Time = 3,
														})

														fn21(arg, v17, executor2, result3, v24)
														return
													end

													fn30({
														Title = "Error " .. tbl6.E301,
														Description = "script not available for this game.",
														Time = 5,
													})

													return
												end

												if e105 ~= tbl6.E104 then
													if e105 ~= tbl6.E105 then
														description = "response structure invalid."

														if e105 == tbl6.E201 then
															description = "key validation failed."
														end
													else
														description = "missing security fields in response."
													end
												else
													description = "response expired or replayed. try again."
												end

												options3 = {}
												e105 = e105 or tbl6.E105
												options3.Title = "Error " .. e105
												options3.Description = description
												options3.Time = 5
												fn30(options3)
												return
											end

											return
										end

										error_3 = result3.error or "unknown"
										v25 = fn4(result3)
										tbl16 = tbl6

										tbl15 = {
											[tbl6.E201] = "key not found or invalid.",
											[tbl6.E202] = "key has expired. get a new key from discord.",
											[tbl6.E203] = "key not redeemed yet. use /redeem in discord.",
											[tbl6.E204] = "hwid mismatch. this key is bound to another device.",
											[tbl16.E205] = "key has been banned by admin.",
											[tbl6.E206] = "this game is not supported by your key.",
											[tbl6.E207] = "this key is locked to another game. each key can only be used in one game.",
											[tbl6.E208] = "your key's reseller has been suspended. contact the reseller or sixsense support.",
											[tbl6.E209] = "this key has been deactivated.",
											[tbl6.E210] = "your key is not eligible for this script. get the right key from discord.",
											[tbl6.E501] = "this game is currently under maintenance. please try again later.",
											[tbl6.E003] = "invalid request format.",
										}

										if error_3 ~= "KEY_NOT_REDEEMED" then
											if v25 ~= tbl6.E205 then
												if v25 ~= tbl6.E207 and error_3 ~= "GAME_LOCKED" then
													if v25 ~= tbl6.E208 and error_3 ~= "RESELLER_SUSPENDED" then
														if v25 ~= tbl6.E204 then
															str9 = tbl15[v25] or "validation failed. check your key."

															fn30({
																Title = "Error " .. v25,
																Description = str9,
																Time = 5,
															})

															if tbl4.DEBUG then
																warn("[sixsense] Server error: " .. error_3)
																return
															end
															return
														end

														message5 = result3.message or "this key is bound to another device."

														fn30({
															Title = "Error " .. tbl6.E204,
															Description = message5,
															Time = 10,
														})

														return
													end

													fn30({
														Title = "Error " .. tbl6.E208,
														Description = "the reseller who sold this key has been suspended.\ncontact the reseller or sixsense support.",
														Time = 15,
													})

													return
												end

												message6 = result3.message or "this key is locked to another game."

												fn30({
													Title = "Error " .. tbl6.E207,
													Description = message6 .. "\n\neach key can only be used in one game.",
													Time = 10,
												})

												return
											end

											fn30(fn5(result3))
											return
										end

										fn30({
											Title = "Error " .. tbl6.E203,
											Description = "key not activated yet!\n" .. "1. join: " .. tbl4.DISCORD .. "\n2. use: /redeem\n3. try again!",
											Time = 15,
										})

										protectedCall3 = pcall

										fn34 = function()
											if setclipboard then
												setclipboard("https://" .. tbl4.DISCORD)
												return
											end
										end

										protectedCall3(fn34)
										return
									end

									fn30({
										Title = "Error " .. tbl6.E003,
										Description = "invalid response format from server.",
										Time = 5,
									})

									return
								end

								if e101 == tbl6.E003 then
									description2 = "invalid response format from server"
								elseif e101 ~= tbl6.E101 then
									if e101 ~= tbl6.E102 then
										description2 = "security verification failed."

										if e101 == tbl6.E403 then
											description2 = "executor incompatible with security features."
										end
									else
										description2 = "response tampered. avoid public wifi."
									end
								else
									description2 = "response signature mismatch. use trusted network."
								end

								options4 = {}
								e101 = e101 or tbl6.E101
								options4.Title = "Error " .. e101
								options4.Description = description2
								options4.Time = 7
								fn30(options4)
								return
							end
						elseif post2 then
							statusCode = post2.StatusCode or post2.status_code or post2.Status or 0
							v19 = fn11(post2)
							protectedCall = pcall

							fn32 = function()
								return HttpService:JSONDecode(v19)
							end

							ok3, result3 = protectedCall(fn32)
							ok2 = ok3

							if statusCode >= 400 then
								if ok2 and result3 and result3.error then
									error_2 = result3.error
									v20 = fn4(result3)

									tbl12 = {
										[tbl6.E201] = "key not found or invalid.",
										[tbl6.E202] = "key has expired. get a new key from discord.",
										[tbl6.E203] = "key not redeemed yet. use /redeem in discord.",
										[tbl6.E204] = "hwid mismatch. this key is bound to another device.",
										[tbl6.E205] = "key has been banned by admin.",
										[tbl6.E206] = "this game is not supported by your key.",
										[tbl6.E207] = "this key is locked to another game. each key can only be used in one game.",
										[tbl6.E208] = "your key's reseller has been suspended. contact the reseller or sixsense support.",
										[tbl6.E209] = "this key has been deactivated.",
										[tbl6.E210] = "your key is not eligible for this script. get the right key from discord.",
									}

									e501 = tbl6.E501
									tbl12[e501] = "this game is currently under maintenance. please try again later."
									tbl12[tbl6.E003] = "invalid request format."

									if error_2 ~= "KEY_NOT_REDEEMED" then
										if v20 ~= tbl6.E205 then
											if v20 ~= tbl6.E207 and error_2 ~= "GAME_LOCKED" then
												if v20 ~= tbl6.E208 and error_2 ~= "RESELLER_SUSPENDED" then
													if v20 ~= tbl6.E204 then
														str7 = tbl12[v20] or "validation failed. check your key."

														fn30({
															Title = "Error " .. v20,
															Description = str7,
															Time = 5,
														})

														if tbl4.DEBUG then
															warn("[sixsense] Server error: " .. error_2 .. " (status: " .. statusCode .. ")")
															return
														end
														return
													end

													message3 = result3.message or "this key is bound to another device."
													options2 = {}
													tbl13 = tbl6
													options2.Title = "Error " .. tbl13.E204
													options2.Description = message3
													options2.Time = 10
													fn30(options2)
													return
												end

												fn30({
													Title = "Error " .. tbl6.E208,
													Description = "the reseller who sold this key has been suspended.\ncontact the reseller or sixsense support.",
													Time = 15,
												})

												return
											end

											message4 = result3.message or "this key is locked to another game."

											fn30({
												Title = "Error " .. tbl6.E207,
												Description = message4 .. "\n\neach key can only be used in one game.",
												Time = 10,
											})

											return
										end

										fn30(fn5(result3))
										return
									end

									fn30({
										Title = "Error " .. tbl6.E203,
										Description = "key not activated yet!\n" .. "1. join: " .. tbl4.DISCORD .. "\n2. use: /redeem\n3. try again!",
										Time = 15,
									})

									protectedCall2 = pcall

									fn33 = function()
										if setclipboard then
											setclipboard("https://" .. tbl4.DISCORD)
											return
										end
									end

									protectedCall2(fn33)
									return
								end

								v21 = tbl6.E002

								if statusCode ~= 400 then
									if statusCode ~= 401 then
										if statusCode ~= 403 then
											if statusCode ~= 404 then
												if statusCode ~= 409 then
													if statusCode ~= 410 then
														if statusCode ~= 429 then
															str8 = "server error. try again later."

															if statusCode >= 500 and statusCode < 600 then
																v21 = tbl6.E002
																str8 = "server unavailable. try again later."
															end
														else
															v21 = tbl6.E004
															str8 = "rate limited. wait a moment and retry."
														end
													else
														v21 = tbl6.E202
														str8 = "key has expired. get a new key."
													end
												else
													v21 = tbl6.E204
													str8 = "hwid conflict. key used on another device."
												end
											else
												v21 = tbl6.E201
												str8 = "key not found in database."
											end
										else
											v21 = tbl6.E201
											str8 = "key rejected by server."
										end
									else
										v21 = tbl6.E201
										str8 = "key authentication failed."
									end
								else
									v21 = tbl6.E003
									str8 = "bad request. check your input."
								end

								fn30({ Title = "Error " .. v21, Description = str8, Time = 5 })
								tbl14 = tbl4
								if tbl14.DEBUG then
									warn("[sixsense] Server returned status: " .. statusCode)
									return
								end
								return
							end

							v22, e101 = fn6(post2, v19)

							if v22 then
								if ok2 and result3 then
									success = result3.success

									if success and not result3.error then
										if result3.success then
											v23, e105 = fn12(result3)

											if v23 then
												name = instance.Name
												v24 = nil

												if result3.game then
													v24 = nil

													if result3.game.script_url then
														list9 = fn7(result3.game.script_url)
														v24 = nil

														if list9 then
															v24 = nil

															if #list9 > 0 then
																v24 = fn9(list9, result3.script_token)
															end
														end

														name2 = result3.game.name
														name = name2 or name

														if v24 then
															fn30({
																Title = "Success!",
																Description = "key validated for " .. name .. "! loading script...",
																Time = 3,
															})

															fn21(arg, v17, executor2, result3, v24)
															return
														end
													elseif v24 then
														fn30({
															Title = "Success!",
															Description = "key validated for " .. name .. "! loading script...",
															Time = 3,
														})

														fn21(arg, v17, executor2, result3, v24)
														return
													end
												elseif v24 then
													fn30({
														Title = "Success!",
														Description = "key validated for " .. name .. "! loading script...",
														Time = 3,
													})

													fn21(arg, v17, executor2, result3, v24)
													return
												end

												fn30({
													Title = "Error " .. tbl6.E301,
													Description = "script not available for this game.",
													Time = 5,
												})

												return
											end

											if e105 ~= tbl6.E104 then
												if e105 ~= tbl6.E105 then
													description = "response structure invalid."

													if e105 == tbl6.E201 then
														description = "key validation failed."
													end
												else
													description = "missing security fields in response."
												end
											else
												description = "response expired or replayed. try again."
											end

											options3 = {}
											e105 = e105 or tbl6.E105
											options3.Title = "Error " .. e105
											options3.Description = description
											options3.Time = 5
											fn30(options3)
											return
										end

										return
									end

									error_3 = result3.error or "unknown"
									v25 = fn4(result3)
									tbl16 = tbl6

									tbl15 = {
										[tbl6.E201] = "key not found or invalid.",
										[tbl6.E202] = "key has expired. get a new key from discord.",
										[tbl6.E203] = "key not redeemed yet. use /redeem in discord.",
										[tbl6.E204] = "hwid mismatch. this key is bound to another device.",
										[tbl16.E205] = "key has been banned by admin.",
										[tbl6.E206] = "this game is not supported by your key.",
										[tbl6.E207] = "this key is locked to another game. each key can only be used in one game.",
										[tbl6.E208] = "your key's reseller has been suspended. contact the reseller or sixsense support.",
										[tbl6.E209] = "this key has been deactivated.",
										[tbl6.E210] = "your key is not eligible for this script. get the right key from discord.",
										[tbl6.E501] = "this game is currently under maintenance. please try again later.",
										[tbl6.E003] = "invalid request format.",
									}

									if error_3 ~= "KEY_NOT_REDEEMED" then
										if v25 ~= tbl6.E205 then
											if v25 ~= tbl6.E207 and error_3 ~= "GAME_LOCKED" then
												if v25 ~= tbl6.E208 and error_3 ~= "RESELLER_SUSPENDED" then
													if v25 ~= tbl6.E204 then
														str9 = tbl15[v25] or "validation failed. check your key."

														fn30({
															Title = "Error " .. v25,
															Description = str9,
															Time = 5,
														})

														if tbl4.DEBUG then
															warn("[sixsense] Server error: " .. error_3)
															return
														end
														return
													end

													message5 = result3.message or "this key is bound to another device."

													fn30({
														Title = "Error " .. tbl6.E204,
														Description = message5,
														Time = 10,
													})

													return
												end

												fn30({
													Title = "Error " .. tbl6.E208,
													Description = "the reseller who sold this key has been suspended.\ncontact the reseller or sixsense support.",
													Time = 15,
												})

												return
											end

											message6 = result3.message or "this key is locked to another game."

											fn30({
												Title = "Error " .. tbl6.E207,
												Description = message6 .. "\n\neach key can only be used in one game.",
												Time = 10,
											})

											return
										end

										fn30(fn5(result3))
										return
									end

									fn30({
										Title = "Error " .. tbl6.E203,
										Description = "key not activated yet!\n" .. "1. join: " .. tbl4.DISCORD .. "\n2. use: /redeem\n3. try again!",
										Time = 15,
									})

									protectedCall3 = pcall

									fn34 = function()
										if setclipboard then
											setclipboard("https://" .. tbl4.DISCORD)
											return
										end
									end

									protectedCall3(fn34)
									return
								end

								fn30({
									Title = "Error " .. tbl6.E003,
									Description = "invalid response format from server.",
									Time = 5,
								})

								return
							end

							if e101 == tbl6.E003 then
								description2 = "invalid response format from server"
							elseif e101 ~= tbl6.E101 then
								if e101 ~= tbl6.E102 then
									description2 = "security verification failed."

									if e101 == tbl6.E403 then
										description2 = "executor incompatible with security features."
									end
								else
									description2 = "response tampered. avoid public wifi."
								end
							else
								description2 = "response signature mismatch. use trusted network."
							end

							options4 = {}
							e101 = e101 or tbl6.E101
							options4.Title = "Error " .. e101
							options4.Description = description2
							options4.Time = 7
							fn30(options4)
							return
						end
					elseif post2 then
						statusCode = post2.StatusCode or post2.status_code or post2.Status or 0
						v19 = fn11(post2)
						protectedCall = pcall

						fn32 = function()
							return HttpService:JSONDecode(v19)
						end

						ok2, result3 = protectedCall(fn32)

						if statusCode >= 400 then
							if ok2 and result3 and result3.error then
								error_2 = result3.error
								v20 = fn4(result3)

								tbl12 = {
									[tbl6.E201] = "key not found or invalid.",
									[tbl6.E202] = "key has expired. get a new key from discord.",
									[tbl6.E203] = "key not redeemed yet. use /redeem in discord.",
									[tbl6.E204] = "hwid mismatch. this key is bound to another device.",
									[tbl6.E205] = "key has been banned by admin.",
									[tbl6.E206] = "this game is not supported by your key.",
									[tbl6.E207] = "this key is locked to another game. each key can only be used in one game.",
									[tbl6.E208] = "your key's reseller has been suspended. contact the reseller or sixsense support.",
									[tbl6.E209] = "this key has been deactivated.",
									[tbl6.E210] = "your key is not eligible for this script. get the right key from discord.",
								}

								e501 = tbl6.E501
								tbl12[e501] = "this game is currently under maintenance. please try again later."
								tbl12[tbl6.E003] = "invalid request format."

								if error_2 ~= "KEY_NOT_REDEEMED" then
									if v20 ~= tbl6.E205 then
										if v20 ~= tbl6.E207 and error_2 ~= "GAME_LOCKED" then
											if v20 ~= tbl6.E208 and error_2 ~= "RESELLER_SUSPENDED" then
												if v20 ~= tbl6.E204 then
													str7 = tbl12[v20] or "validation failed. check your key."

													fn30({
														Title = "Error " .. v20,
														Description = str7,
														Time = 5,
													})

													if tbl4.DEBUG then
														warn("[sixsense] Server error: " .. error_2 .. " (status: " .. statusCode .. ")")
														return
													end
													return
												end

												message3 = result3.message or "this key is bound to another device."
												options2 = {}
												tbl13 = tbl6
												options2.Title = "Error " .. tbl13.E204
												options2.Description = message3
												options2.Time = 10
												fn30(options2)
												return
											end

											fn30({
												Title = "Error " .. tbl6.E208,
												Description = "the reseller who sold this key has been suspended.\ncontact the reseller or sixsense support.",
												Time = 15,
											})

											return
										end

										fn30({
											Title = "Error " .. tbl6.E207,
											Description = (result3.message or "this key is locked to another game.") .. "\n\neach key can only be used in one game.",
											Time = 10,
										})

										return
									end

									fn30(fn5(result3))
									return
								end

								fn30({
									Title = "Error " .. tbl6.E203,
									Description = "key not activated yet!\n" .. "1. join: " .. tbl4.DISCORD .. "\n2. use: /redeem\n3. try again!",
									Time = 15,
								})

								protectedCall2 = pcall

								fn33 = function()
									if setclipboard then
										setclipboard("https://" .. tbl4.DISCORD)
										return
									end
								end

								protectedCall2(fn33)
								return
							end

							v21 = tbl6.E002

							if statusCode ~= 400 then
								if statusCode ~= 401 then
									if statusCode ~= 403 then
										if statusCode ~= 404 then
											if statusCode ~= 409 then
												if statusCode ~= 410 then
													if statusCode ~= 429 then
														str8 = "server error. try again later."

														if statusCode >= 500 and statusCode < 600 then
															v21 = tbl6.E002
															str8 = "server unavailable. try again later."
														end
													else
														v21 = tbl6.E004
														str8 = "rate limited. wait a moment and retry."
													end
												else
													v21 = tbl6.E202
													str8 = "key has expired. get a new key."
												end
											else
												v21 = tbl6.E204
												str8 = "hwid conflict. key used on another device."
											end
										else
											v21 = tbl6.E201
											str8 = "key not found in database."
										end
									else
										v21 = tbl6.E201
										str8 = "key rejected by server."
									end
								else
									v21 = tbl6.E201
									str8 = "key authentication failed."
								end
							else
								v21 = tbl6.E003
								str8 = "bad request. check your input."
							end

							fn30({ Title = "Error " .. v21, Description = str8, Time = 5 })
							tbl14 = tbl4
							if tbl14.DEBUG then
								warn("[sixsense] Server returned status: " .. statusCode)
								return
							end
							return
						end

						v22, e101 = fn6(post2, v19)

						if v22 then
							if ok2 and result3 then
								if result3.success and not result3.error then
									if result3.success then
										v23, e105 = fn12(result3)

										if v23 then
											name = instance.Name
											v24 = nil

											if result3.game then
												v24 = nil

												if result3.game.script_url then
													list9 = fn7(result3.game.script_url)
													v24 = nil

													if list9 then
														v24 = nil

														if #list9 > 0 then
															v24 = fn9(list9, result3.script_token)
														end
													end

													name = result3.game.name or name

													if v24 then
														fn30({
															Title = "Success!",
															Description = "key validated for " .. name .. "! loading script...",
															Time = 3,
														})

														fn21(arg, v17, executor2, result3, v24)
														return
													end
												elseif v24 then
													fn30({
														Title = "Success!",
														Description = "key validated for " .. name .. "! loading script...",
														Time = 3,
													})

													fn21(arg, v17, executor2, result3, v24)
													return
												end
											elseif v24 then
												fn30({
													Title = "Success!",
													Description = "key validated for " .. name .. "! loading script...",
													Time = 3,
												})

												fn21(arg, v17, executor2, result3, v24)
												return
											end

											fn30({
												Title = "Error " .. tbl6.E301,
												Description = "script not available for this game.",
												Time = 5,
											})

											return
										end

										if e105 ~= tbl6.E104 then
											if e105 ~= tbl6.E105 then
												description = "response structure invalid."

												if e105 == tbl6.E201 then
													description = "key validation failed."
												end
											else
												description = "missing security fields in response."
											end
										else
											description = "response expired or replayed. try again."
										end

										fn30({
											Title = "Error " .. (e105 or tbl6.E105),
											Description = description,
											Time = 5,
										})

										return
									end

									return
								end

								error_3 = result3.error or "unknown"
								v25 = fn4(result3)

								tbl15 = {
									[tbl6.E201] = "key not found or invalid.",
									[tbl6.E202] = "key has expired. get a new key from discord.",
									[tbl6.E203] = "key not redeemed yet. use /redeem in discord.",
									[tbl6.E204] = "hwid mismatch. this key is bound to another device.",
									[tbl6.E205] = "key has been banned by admin.",
									[tbl6.E206] = "this game is not supported by your key.",
									[tbl6.E207] = "this key is locked to another game. each key can only be used in one game.",
									[tbl6.E208] = "your key's reseller has been suspended. contact the reseller or sixsense support.",
									[tbl6.E209] = "this key has been deactivated.",
									[tbl6.E210] = "your key is not eligible for this script. get the right key from discord.",
									[tbl6.E501] = "this game is currently under maintenance. please try again later.",
									[tbl6.E003] = "invalid request format.",
								}

								if error_3 ~= "KEY_NOT_REDEEMED" then
									if v25 ~= tbl6.E205 then
										if v25 ~= tbl6.E207 and error_3 ~= "GAME_LOCKED" then
											if v25 ~= tbl6.E208 and error_3 ~= "RESELLER_SUSPENDED" then
												if v25 ~= tbl6.E204 then
													fn30({
														Title = "Error " .. v25,
														Description = tbl15[v25] or "validation failed. check your key.",
														Time = 5,
													})

													if tbl4.DEBUG then
														warn("[sixsense] Server error: " .. error_3)
														return
													end
													return
												end

												fn30({
													Title = "Error " .. tbl6.E204,
													Description = result3.message or "this key is bound to another device.",
													Time = 10,
												})

												return
											end

											fn30({
												Title = "Error " .. tbl6.E208,
												Description = "the reseller who sold this key has been suspended.\ncontact the reseller or sixsense support.",
												Time = 15,
											})

											return
										end

										fn30({
											Title = "Error " .. tbl6.E207,
											Description = (result3.message or "this key is locked to another game.") .. "\n\neach key can only be used in one game.",
											Time = 10,
										})

										return
									end

									fn30(fn5(result3))
									return
								end

								fn30({
									Title = "Error " .. tbl6.E203,
									Description = "key not activated yet!\n" .. "1. join: " .. tbl4.DISCORD .. "\n2. use: /redeem\n3. try again!",
									Time = 15,
								})

								protectedCall3 = pcall

								fn34 = function()
									if setclipboard then
										setclipboard("https://" .. tbl4.DISCORD)
										return
									end
								end

								protectedCall3(fn34)
								return
							end

							fn30({
								Title = "Error " .. tbl6.E003,
								Description = "invalid response format from server.",
								Time = 5,
							})

							return
						end

						if e101 == tbl6.E003 then
							description2 = "invalid response format from server"
						elseif e101 ~= tbl6.E101 then
							if e101 ~= tbl6.E102 then
								description2 = "security verification failed."

								if e101 == tbl6.E403 then
									description2 = "executor incompatible with security features."
								end
							else
								description2 = "response tampered. avoid public wifi."
							end
						else
							description2 = "response signature mismatch. use trusted network."
						end

						fn30({ Title = "Error " .. (e101 or tbl6.E101), Description = description2, Time = 7 })
						return
					end

					fn30({
						Title = "Error " .. tbl6.E001,
						Description = "connection failed. check your internet connection.",
						Time = 5,
					})

					return
				end

				fn30({ Title = "Error", Description = "please enter a key!", Time = 3 })
			end

			button = keyTab:AddButton({
				Text = "Enter",
				Func = function()
					if flag5 then
						return
					end

					if sixsenseValidationLease then
						return
					end

					if flag3 then
						return
					end

					if lua.Unloaded then
						return
					end

					if fn28() then
						flag5 = true
						button:SetDisabled(true)
						local v17 = fn13(str5)
						local ok2, result3 = pcall(fn31, v17)
						flag5 = false

						if not ok2 and not flag3 and not lua.Unloaded then
							warn("[sixsense] Validation failed: " .. tostring(result3))
							fn30({ Title = "Error", Description = "validation failed. try again.", Time = 5 })
							return
						end

						if lua.Unloaded then
							fn29(sixsenseValidationLease)
							return
						end
						return
					end
				end,
				DoubleClick = false,
			})

			local n6 = n + 3359479154
			local n7 = n6 % 4294967296 - n6 % 4294967296 % 1
			local flag6 = false
			local flag7 = false
			local imageLabel2

			local function fn32()
				local disabled = button.Disabled
				local flag8 = not disabled

				if not disabled then
					flag8 = flag6
					if not flag6 then
						return flag7
					end
				end

				return flag8
			end

			local function backgroundColor3()
				local v17

				if button.Disabled then
					v17 = lua.Scheme.BackgroundColor

					if not v17 then
						if fn32() then
							v17 = lua.Scheme.AccentColor
							if v17 then
								return v17
							end
						end

						return lua.Scheme.MainColor
					end
				else
					if fn32() then
						v17 = lua.Scheme.AccentColor
						if v17 then
							return v17
						end
					end

					return lua.Scheme.MainColor
				end

				return v17
			end

			local function textColor32()
				local fontColor

				if button.Disabled then
					fontColor = lua.Scheme.FontColor

					if not fontColor then
						if fn32() then
							fontColor = fn23()
							if fontColor then
								return fontColor
							end
						end

						return lua.Scheme.AccentColor
					end
				else
					if fn32() then
						fontColor = fn23()
						if fontColor then
							return fontColor
						end
					end

					return lua.Scheme.AccentColor
				end

				return fontColor
			end

			local updateColors = button.UpdateColors

			button.UpdateColors = function(arg)
				updateColors(arg)

				if arg.Disabled then
					flag6 = false
					flag7 = false
				end

				arg.Base.BackgroundColor3 = backgroundColor3()
				arg.Base.TextColor3 = textColor32()
				local base = arg.Base
				local textTransparency2

				if arg.Disabled then
					textTransparency2 = 0.8
				else
					textTransparency2 = 0
				end

				base.TextTransparency = textTransparency2
				local stroke = arg.Stroke
				local color2

				if arg.Disabled then
					color2 = lua.Scheme.OutlineColor or lua.Scheme.AccentColor
				else
					color2 = lua.Scheme.AccentColor
				end

				stroke.Color = color2
				lua.Registry[arg.Base].BackgroundColor3 = backgroundColor3
				lua.Registry[arg.Base].TextColor3 = textColor32
				local v17 = lua.Registry[arg.Stroke]

				local function color3()
					if arg.Disabled then
						local outlineColor = lua.Scheme.OutlineColor
						if outlineColor then
							return outlineColor
						end
					end

					return lua.Scheme.AccentColor
				end

				v17.Color = color3

				if imageLabel2 then
					imageLabel2.ImageColor3 = textColor32()
					local imageLabel3 = imageLabel2

					if arg.Disabled then
						imageLabel3.ImageTransparency = 0.6
					else
						imageLabel3.ImageTransparency = 0
					end

					return
				end
			end

			button.Base.AutoButtonColor = false
			button:UpdateColors()

			lua:GiveSignal(button.Base.MouseEnter:Connect(function()
				flag6 = true
				button:UpdateColors()
			end))

			lua:GiveSignal(button.Base.MouseLeave:Connect(function()
				flag6 = false
				button:UpdateColors()
			end))

			local giveSignal = lua.GiveSignal
			local inputBegan = button.Base.InputBegan
			local connect = inputBegan.Connect

			local function fn33(input2)
				if input2.UserInputType ~= Enum.UserInputType.MouseButton1 and input2.UserInputType ~= Enum.UserInputType.Touch then
					return
				end
				flag7 = true
				button:UpdateColors()
			end

			giveSignal(lua, connect(inputBegan, fn33))

			lua:GiveSignal(game:GetService("UserInputService").InputEnded:Connect(function(input2)
				if input2.UserInputType ~= Enum.UserInputType.MouseButton1 and input2.UserInputType ~= Enum.UserInputType.Touch then
					return
				end
				flag7 = false
				button:UpdateColors()
			end))

			lua:AddTooltip("Enter", "Enter", button.Base)
			local gui3 = assert(lua:GetCustomIcon("log-in"), "Lucide log-in icon unavailable")
			n3 = n7 + 361326192

			imageLabel2 = fn22(427189588, "ImageLabel", {
				Name = "LoginIcon",
				AnchorPoint = Vector2.new(0.5, 0.5),
				Position = UDim2.new(0, 14, 0.5, 0),
				Size = UDim2.new(0, 12, 0, 12),
				Image = gui3.Url,
				ImageRectOffset = gui3.ImageRectOffset,
				ImageRectSize = gui3.ImageRectSize,
				ImageColor3 = textColor32,
				Parent = button.Base,
			})

			local tbl11 = { Parent = button.Base }
			local uiPadding = fn22(bit32.bxor(n3, 739644884), "UIPadding", tbl11)

			local button2 = keyTab:AddButton({
				Text = "Get key",
				Func = function()
					lua:CopyLink(url .. "/get-key")
				end,
			})

			button2:AddButton({
				Text = "Discord",
				Func = function()
					lua:CopyLink(tbl4.DISCORD)
				end,
			})

			local textBox = input.Holder:FindFirstChildWhichIsA("TextBox")
			input.Holder:FindFirstChildWhichIsA("TextLabel").Visible = false
			button.Holder.Parent = input.Holder
			button.Holder.AnchorPoint = Vector2.new(1, 0)
			button.Holder.Position = UDim2.new(1, 0, 0, 0)
			lua:UpdateDPI(button.Holder, { Position = UDim2.new(1, 0, 0, 0) })

			fn24 = function(arg, arg2)
				arg.Size = UDim2.new(arg2.X.Scale, arg2.X.Offset * lua.DPIScale, arg2.Y.Scale, arg2.Y.Offset * lua.DPIScale)
				lua:UpdateDPI(arg, { Size = arg2 })
			end

			local function fn34()
				local dpiScale = lua.DPIScale
				local n8 = math.min(340, math.max(0, keyTab.Container.AbsoluteSize.X / dpiScale - 32))
				local n9 = math.min(63, math.max(40, n8 * 0.25))
				local flag8 = n9 >= 56
				local base = button.Base
				local text4

				if flag8 then
					text4 = "Enter"
				else
					text4 = ""
				end

				base.Text = text4
				local udim = UDim.new
				local n10

				if flag8 then
					n10 = 16 * dpiScale
				else
					n10 = 0
				end

				uiPadding.PaddingLeft = udim(0, n10)
				local imageLabel3 = imageLabel2
				local udim2

				if flag8 then
					udim2 = UDim2.new(0, -2 * dpiScale, 0.5, 0)
				else
					udim2 = UDim2.new(0.5, 0, 0.5, 0)
				end

				imageLabel3.Position = udim2
				local lua4 = lua
				local updateDPI = lua.UpdateDPI
				local imageLabel4 = imageLabel2
				local udim22

				if flag8 then
					udim22 = UDim2.new(0, -2, 0.5, 0)
				else
					udim22 = UDim2.new(0.5, 0, 0.5, 0)
				end

				updateDPI(lua4, imageLabel4, { Position = udim22 })
				fn24(label3.TextLabel, UDim2.fromOffset(n8, 20))
				fn24(input.Holder, UDim2.fromOffset(n8, 21))
				fn24(textBox, UDim2.new(1, -(n9 + 8), 1, 0))
				fn24(button.Holder, UDim2.new(0, n9, 1, 0))
				fn24(button2.Holder, UDim2.fromOffset(n8, 21))
				keyTab:Resize()
			end

			lua:GiveSignal(keyTab.Container:GetPropertyChangedSignal("AbsoluteSize"):Connect(fn34))
			lua:GiveSignal(textBox:GetPropertyChangedSignal("TextSize"):Connect(fn34))
			fn34()
			local tab = window:AddTab("Information", "info")
			local subTab2 = tab:AddSubTab("General", "info")
			subTab = tab:AddSubTab("Purchase", "shopping-cart")
			tab:SetExpanded(false)

			fn25 = function(arg, arg2, num5)
				arg.Sides[1].Visible = false
				arg.Sides[2].Visible = false

				local tbl12 = {
					Name = arg2,
					Position = UDim2.new(0, 1, 0, 6),
					Size = UDim2.new(1, -2, 1, -12),
					CanvasSize = UDim2.new(0, 0, 0, 0),
					ScrollBarThickness = 0,
					ScrollingDirection = Enum.ScrollingDirection.Y,
					Parent = arg.Container,
				}

				return fn22(bit32.bxor(num5, 346704254), "ScrollingFrame", tbl12)
			end

			informationCanvas = fn25(subTab2, "InformationCanvas", 232533034)

			list4 = {
				{ Title = "Current game", Icon = "gamepad-2", Answer = instance.Name },
				{
					Title = "How do keys work?",
					Icon = "key",
					Answer = "One key is bound to one device (HWID). Enter your key on the Authentication page, then press Enter.",
				},
				{
					Title = "How do I get a key?",
					Icon = "link",
					Answer = "Click Get key to copy the key page. Open it in your browser and complete the access steps. Premium options are on the Purchase page.",
				},
				{
					Title = "How do I redeem my key?",
					Icon = "gift",
					Answer = "Join the sixsense Discord server and use /redeem with the bot. Follow its prompts, then return to Authentication and enter your key.",
				},
				{
					Title = "How do I reset my HWID?",
					Icon = "refresh-cw",
					Answer = "Use the HWID reset option in the sixsense Discord server bot and follow its prompts for your key. Reset access depends on your plan. If the bot cannot reset it, contact support in the server.",
				},
				{
					Title = "Why does HWID mismatch appear?",
					Icon = "monitor",
					Answer = "The key is bound to another device. Premium users can request an HWID reset through the Discord bot before signing in on the new device. Do not share your key.",
				},
				{
					Title = "My key is invalid or expired",
					Icon = "circle-alert",
					Answer = "Check that you copied the complete key. If it is not redeemed, use /redeem in Discord. Expired keys need renewal; for a banned or still-invalid key, contact support.",
				},
				{
					Title = "Is this game supported?",
					Icon = "gamepad-2",
					Answer = "Validation checks the current Roblox game and your key's access. If this game is not covered, check the supported scripts on the website or ask Discord support.",
				},
				{
					Title = "Where can I get help?",
					Icon = "message-circle",
					Answer = "Use Discord to copy the server invite. Share the loader's error code and game name with support, but never post your full key publicly.",
				},
			}

			list5 = {}
			gui = assert(lua:GetCustomIcon("chevron-right"), "Lucide chevron unavailable")
			fn26 = nil
			forF101, forS101, forC101 = ipairs(list4)
			forIter101 = nil
			state = 118
		elseif state == 118 then
			if forIter101 == nil then
				forIter101 = coroutine.wrap(function(f, s, c)
					for k, v17 in f, s, c do
						coroutine.yield(true, k, v17)
					end
				end)
			end

			local forOk101
			forOk101, num3, options = forIter101(forF101, forS101, forC101)

			if forOk101 then
				state = 149
			else
				forIter101 = nil
				state = 152
			end
		else
			local forF102, forS102, forC102, forIter102

			if state == 119 then
				fn26 = function()
					local dpiScale = lua.DPIScale
					local n6 = 0

					for _, v17 in ipairs(list5) do
						v17.Answer.Visible = v17.Open
						local chevron = v17.Chevron
						local rotation

						if v17.Open then
							rotation = 90
						else
							rotation = 0
						end

						chevron.Rotation = rotation
						local n7 = 28

						if v17.Open then
							local textBounds, num5 = lua:GetTextBounds(v17.Answer.Text, v17.Answer.FontFace, v17.Answer.TextSize, math.max(1, informationCanvas.AbsoluteSize.X - 24 * dpiScale))
							v17.Answer.Position = UDim2.fromOffset(12 * dpiScale, 36 * dpiScale)
							lua:UpdateDPI(v17.Answer, { Position = UDim2.new(0, 12, 0, 36) })
							fn24(v17.Answer, UDim2.new(1, -24, 0, num5 / dpiScale))
							n7 = 28 + num5 / dpiScale + 18
						end

						v17.Card.Position = UDim2.fromOffset(0, n6 * dpiScale)
						lua:UpdateDPI(v17.Card, { Position = UDim2.fromOffset(0, n6) })
						fn24(v17.Card, UDim2.new(1, 0, 0, n7))
						n6 += n7 + 6
					end

					local informationCanvas2 = informationCanvas
					informationCanvas2.CanvasSize = UDim2.fromOffset(0, n6 * dpiScale)
				end

				lua:GiveSignal(informationCanvas:GetPropertyChangedSignal("AbsoluteSize"):Connect(fn26))
				lua:GiveSignal(list5[1].Answer:GetPropertyChangedSignal("TextSize"):Connect(fn26))
				lua:GiveSignal(list5[1].Answer:GetPropertyChangedSignal("FontFace"):Connect(fn26))
				fn26()
				local n6 = n3 + 895512704
				n4 = n6 % 4294967296 - n6 % 4294967296 % 1
				local tbl11 = { Name = "Premium", Price = "$1.99", Period = "/ month" }
				tbl11.Popular = true
				tbl11.Action = "Buy now"
				tbl11.URL = url

				tbl11.Features = {
					"Monthly key",
					"Selected game scripts",
					"Priority support",
					"Unlimited HWID resets",
					"Unlock all features",
					"Exclusive Discord role",
				}

				local list8 = {
					{
						Name = "Free",
						Price = "$0",
						Period = "",
						Action = "Get key",
						URL = "https://sixsense.lol/get-key",
						Features = {
							"Daily/weekly keys via ads",
							"Free script access",
							"Community support",
							"No HWID reset",
						},
					},
					tbl11,
					{
						Name = "Premium",
						Price = "$8.49",
						Period = "/ 6 months",
						Action = "Buy now",
						URL = url,
						Features = {
							"6 months key",
							"Selected game scripts",
							"Priority support",
							"Unlimited HWID resets",
							"Unlock all features",
							"Exclusive Discord role",
						},
					},
				}

				purchaseCanvas = fn25(subTab, "PurchaseCanvas", 232533034)
				list6 = {}
				gui2 = assert(lua:GetCustomIcon("check"), "Lucide check icon unavailable")

				tbl10 = {
					["Daily/weekly keys via ads"] = "Daily/weekly keys",
					["Free script access"] = "Free scripts",
					["Community support"] = "Community help",
					["Selected game scripts"] = "Selected scripts",
					["Priority support"] = "Priority help",
					["Unlimited HWID resets"] = "Unlimited resets",
					["Unlock all features"] = "All features",
					["Exclusive Discord role"] = "Discord role",
				}

				fn27 = function(parent, arg, _, arg3, arg4)
					local label3 = { Text = arg, TextSize = 12, BackgroundTransparency = 0 }
					local backgroundColor3

					if arg4 then
						backgroundColor3 = "AccentColor"
					else
						backgroundColor3 = "BackgroundColor"
					end

					label3.BackgroundColor3 = backgroundColor3
					local textColor32

					if arg4 then
						textColor32 = fn23
					else
						textColor32 = function()
							return lua.Scheme.FontColor
						end
					end

					label3.TextColor3 = textColor32
					label3.Size = UDim2.new(1, 0, 0, 21)
					label3.Parent = parent
					local textButton = fn22(427189588, "TextButton", label3)
					local instance4 = { ApplyStrokeMode = Enum.ApplyStrokeMode.Border }
					local color2

					if arg4 then
						color2 = "AccentColor"
					else
						color2 = "OutlineColor"
					end

					instance4.Color = color2
					instance4.Parent = textButton
					fn22(427189588, "UIStroke", instance4)
					local lua4 = lua
					local giveSignal = lua.GiveSignal
					local mouseButton1Click = textButton.MouseButton1Click
					local connect = mouseButton1Click.Connect

					local function fn28()
						lua:CopyLink(arg3)
					end

					giveSignal(lua4, connect(mouseButton1Click, fn28))

					local function fn29()
						textButton.TextTransparency = 0.2
					end

					lua:GiveSignal(textButton.MouseEnter:Connect(fn29))

					local function fn30()
						textButton.TextTransparency = 0
					end

					lua:GiveSignal(textButton.MouseLeave:Connect(fn30))
					return textButton
				end

				v12, v13, v14 = ipairs(list8)
				forF102, forS102, forC102 = v12, v13, v14
				forIter102 = nil

				if forIter102 == nil then
					forIter102 = coroutine.wrap(function(f, s, c)
						for k, v17 in f, s, c do
							coroutine.yield(true, k, v17)
						end
					end)
				end

				local forOk102
				forOk102, num4, instance2 = forIter102(forF102, forS102, forC102)

				if forOk102 then
					state = 120
				else
					forIter102 = nil
					state = 137
				end
			elseif state == 120 then
				frame = fn22(bit32.bxor(n4, 1941341268), "Frame", {
					Name = "PricingCard" .. num4,
					BackgroundColor3 = "MainColor",
					BackgroundTransparency = 0,
					Size = UDim2.new(0, 150, 0, 220),
					Parent = purchaseCanvas,
				})

				fn22(427189588, "UICorner", { CornerRadius = UDim.new(0, 4), Parent = frame })
				instance3 = {}

				if instance2.Popular then
					state = 122
				else
					state = 121
				end
			elseif state == 121 then
				color = "OutlineColor"
				state = 123
			elseif state == 122 then
				color = "AccentColor"
				state = 123
			elseif state == 123 then
				instance3.Color = color
				instance3.Parent = frame
				fn22(427189588, "UIStroke", instance3)
				label = {}

				if instance2.Popular then
					state = 127
				else
					state = 124
				end
			elseif state == 124 then
				if num4 == 1 then
					state = 126
				else
					state = 125
				end
			elseif state == 125 then
				text2 = "6 MONTHS"
				state = 128
			elseif state == 126 then
				text2 = "BASIC"
				state = 128
			elseif state == 127 then
				text2 = "MOST POPULAR"
				state = 128
			elseif state == 128 then
				label.Text = text2
				label.TextSize = 10

				if instance2.Popular then
					state = 130
				else
					state = 129
				end
			elseif state == 129 then
				textColor3 = "FontColor"
				state = 131
			elseif state == 130 then
				textColor3 = "AccentColor"
				state = 131
			elseif state == 131 then
				label.TextColor3 = textColor3

				if instance2.Popular then
					state = 133
				else
					state = 132
				end
			elseif state == 132 then
				textTransparency = 0.4
				state = 134
			elseif state == 133 then
				textTransparency = 0
				state = 134
			elseif state == 134 then
				label.TextTransparency = textTransparency
				label.TextXAlignment = Enum.TextXAlignment.Left
				label.Position = UDim2.new(0, 10, 0, 8)
				label.Size = UDim2.new(1, -20, 0, 12)
				label.Parent = frame
				fn22(bit32.bxor(n4, 1941341268), "TextLabel", label)
				local n6 = n4 + 1605746591
				local n7 = n6 % 4294967296 - n6 % 4294967296 % 1

				fn22(427189588, "TextLabel", {
					Text = instance2.Name,
					TextSize = 14,
					TextXAlignment = Enum.TextXAlignment.Left,
					Position = UDim2.new(0, 10, 0, 24),
					Size = UDim2.new(1, -20, 0, 16),
					Parent = frame,
				})

				textLabel = fn22(427189588, "TextLabel", {
					Text = instance2.Price,
					TextSize = 20,
					TextXAlignment = Enum.TextXAlignment.Left,
					Position = UDim2.new(0, 10, 0, 44),
					Size = UDim2.new(1, -20, 0, 24),
					Parent = frame,
				})

				local tbl11 = {
					Text = instance2.Period,
					TextSize = 11,
					TextTransparency = 0.35,
					TextXAlignment = Enum.TextXAlignment.Left,
					Position = UDim2.new(0, 10, 0, 68),
					Size = UDim2.new(1, -20, 0, 14),
					Parent = frame,
				}

				fn22(bit32.bxor(n7, 3540043211), "TextLabel", tbl11)
				local url2 = instance2.URL
				local popular = instance2.Popular
				v15 = fn27(frame, instance2.Action, bit32.bxor(n7, 3596823833), url2, popular)
				list7 = {}
				local n8 = n7 + 1605746591
				n5 = n8 % 4294967296 - n8 % 4294967296 % 1
				forF103, forS103, forC103 = ipairs(instance2.Features)
				forIter103 = nil
				state = 135
			elseif state == 135 then
				if forIter103 == nil then
					forIter103 = coroutine.wrap(function(f, s, c)
						for k, v17 in f, s, c do
							coroutine.yield(true, k, v17)
						end
					end)
				end

				local forOk103, v17
				forOk103, v17, v16 = forIter103(forF103, forS103, forC103)

				if forOk103 then
					state = 146
				else
					forIter103 = nil
					state = 136
				end
			elseif state == 136 then
				table.insert(list6, { Card = frame, Price = textLabel, Action = v15, Features = list7 })
				n4 = n5 + 1083474114
				local v17 = t_1()

				if v17 then
					state = 145
				else
					state = 137
				end
			elseif state == 137 then
				local frame2 = fn22(bit32.bxor(n4, 1941341268), "Frame", { Name = "PurchaseLinks", Size = UDim2.new(1, 0, 0, 32), Parent = purchaseCanvas })
				local discord = fn27(frame2, "Discord", 471174534, tbl4.DISCORD, false)
				local website = fn27(frame2, "Website", 471174534, "https://sixsense.lol", false)

				local function fn28(arg, num5, num6)
					arg.Position = UDim2.fromOffset(num5 * lua.DPIScale, num6 * lua.DPIScale)
					lua:UpdateDPI(arg, { Position = UDim2.fromOffset(num5, num6) })
				end

				local function fn29()
					local state = 1
					local dpiScale, n6, n7, n8, v17, v18, v19, n9, v20, n10, forF2, forS2, forC2, forIter2, v21, forF3, forS3, forC3, forIter3, num5, v22

					while true do
						if state == 1 then
							dpiScale = lua.DPIScale
							n6 = math.max(1, purchaseCanvas.AbsoluteSize.X / dpiScale)

							if not (n6 >= 480) then
								state = 3
							else
								state = 2
							end
						elseif state == 2 then
							n7 = 3
							state = 14
						elseif state == 3 then
							n7 = 1
							state = 14
						else
							local forF1, forS1, forC1, forIter1

							if state == 4 then
								n8 = (n6 - 12 - (n7 - 1) * 10) / n7
								v17, v18, v19 = ipairs(list6)
								n9 = 0
								forF1, forS1, forC1 = v17, v18, v19
								forIter1 = nil

								if forIter1 == nil then
									forIter1 = coroutine.wrap(function(f, s, c)
										for k, v23 in f, s, c do
											coroutine.yield(true, k, v23)
										end
									end)
								end

								local forOk1, v23
								forOk1, v23, v20 = forIter1(forF1, forS1, forC1)

								if forOk1 then
									state = 5
								else
									forIter1 = nil
									state = 8
								end
							elseif state == 5 then
								fn28(v20.Action, 10, 86)
								fn24(v20.Action, UDim2.new(1, -20, 0, 21))
								n10 = 115
								forF2, forS2, forC2 = ipairs(v20.Features)
								forIter2 = nil
								state = 6
							elseif state == 6 then
								if forIter2 == nil then
									forIter2 = coroutine.wrap(function(f, s, c)
										for k, v23 in f, s, c do
											coroutine.yield(true, k, v23)
										end
									end)
								end

								local forOk2, v23
								forOk2, v23, v21 = forIter2(forF2, forS2, forC2)

								if forOk2 then
									state = 13
								else
									forIter2 = nil
									state = 7
								end
							elseif state == 7 then
								n9 = math.max(n9, n10 + 6)
								local v23 = t_1()

								if v23 then
									state = 12
								else
									state = 8
								end
							elseif state == 8 then
								forF3, forS3, forC3 = ipairs(list6)
								forIter3 = nil
								state = 9
							elseif state == 9 then
								if forIter3 == nil then
									forIter3 = coroutine.wrap(function(f, s, c)
										for k, v23 in f, s, c do
											coroutine.yield(true, k, v23)
										end
									end)
								end

								local forOk3
								forOk3, num5, v22 = forIter3(forF3, forS3, forC3)

								if forOk3 then
									state = 11
								else
									forIter3 = nil
									state = 10
								end
							elseif state == 10 then
								local n11 = 6 + math.ceil(#list6 / n7) * (n9 + 8)
								fn28(frame2, 6, n11)
								fn24(frame2, UDim2.new(1, -12, 0, 21))
								fn24(discord, UDim2.new(0.5, -4, 1, 0))
								website.Position = UDim2.new(0.5, 4 * dpiScale, 0, 0)
								lua:UpdateDPI(website, { Position = UDim2.new(0.5, 4, 0, 0) })
								fn24(website, UDim2.new(0.5, -4, 1, 0))
								purchaseCanvas.CanvasSize = UDim2.fromOffset(0, (n11 + 21 + 6) * dpiScale)
								return
							elseif state == 11 then
								fn28(v22.Card, 6 + (num5 - 1) % n7 * (n8 + 10), 6 + math.floor((num5 - 1) / n7) * (n9 + 8))
								fn24(v22.Card, UDim2.fromOffset(n8, n9))
								state = 19
							elseif state == 12 then
								v20 = t249_135_1[3]
								state = 5
							elseif state == 13 then
								local textBounds, num6 = lua:GetTextBounds(v21.Label.Text, v21.Label.FontFace, v21.Label.TextSize, math.max(1, (n8 - 34) * dpiScale))
								local n11 = math.max(14, num6 / dpiScale)
								fn28(v21.Icon, 10, n10 + 1)
								fn28(v21.Label, 24, n10)
								fn24(v21.Label, UDim2.new(1, -34, 0, n11))
								n10 += n11 + 2
								state = 17
							elseif state == 14 then
								forF1, forS1, forC1 = v17, v18, v19
								forIter1 = nil
								state = 4
							elseif state == 15 then
								state = 4
							elseif state == 16 then
								forF2, forS2, forC2 = ipairs(v20.Features)
								forIter2 = nil
								state = 6
							elseif state == 17 then
								state = 6
							elseif state == 18 then
								forF3, forS3, forC3 = ipairs(list6)
								forIter3 = nil
								state = 9
							elseif state == 19 then
								state = 9
							end
						end
					end
				end

				lua:GiveSignal(purchaseCanvas:GetPropertyChangedSignal("AbsoluteSize"):Connect(fn29))
				lua:GiveSignal(list6[1].Price:GetPropertyChangedSignal("TextSize"):Connect(fn29))
				lua:GiveSignal(list6[1].Price:GetPropertyChangedSignal("FontFace"):Connect(fn29))
				fn29()

				if v3 then
					state = 138
				else
					state = 140
				end
			elseif state == 138 then
				if lua.Unloaded then
					state = 140
				else
					state = 139
				end
			elseif state == 139 then
				input:SetValue(v3)
				state = 140
			elseif state == 140 then
				lua3 = lua
				notify = lua.Notify

				if tbl7 then
					state = 142
				else
					state = 141
				end
			elseif state == 141 then
				tbl7 = { Title = "Sixsense Key System", Description = "enter your key to continue", Time = 5 }
				state = 142
			elseif state == 142 then
				notify(lua3, tbl7)

				if tbl4.DEBUG then
					state = 144
				else
					state = 143
				end
			elseif state == 143 then
				return
			elseif state == 144 then
				print("[sixsense] v" .. tbl4.VERSION)
				print("[sixsense] Game: " .. instance.Name)
				print("[sixsense] Executor: " .. fn18())
				return
			elseif state == 145 then
				num4 = t619_2242_1[2]
				instance2 = t619_2242_1[3]
				state = 120
			elseif state == 146 then
				imageLabel = fn22(427189588, "ImageLabel", {
					Image = gui2.Url,
					ImageRectOffset = gui2.ImageRectOffset,
					ImageRectSize = gui2.ImageRectSize,
					ImageColor3 = "AccentColor",
					Size = UDim2.new(0, 12, 0, 12),
					Parent = frame,
				})

				label2 = {}
				text3 = tbl10[v16]

				if text3 then
					state = 148
				else
					state = 147
				end
			elseif state == 147 then
				text3 = v16
				state = 148
			elseif state == 148 then
				label2.Text = text3
				label2.TextSize = 11
				label2.TextWrapped = true
				label2.TextXAlignment = Enum.TextXAlignment.Left
				label2.TextYAlignment = Enum.TextYAlignment.Top
				label2.Size = UDim2.new(1, -34, 0, 14)
				label2.Parent = frame
				local textLabel2 = fn22(427189588, "TextLabel", label2)
				lua:AddTooltip(v16, v16, textLabel2)
				table.insert(list7, { Icon = imageLabel, Label = textLabel2 })
				state = 155
			elseif state == 149 then
				local frame2 = fn22(427189588, "Frame", {
					Name = "FAQ" .. num3,
					BackgroundColor3 = "MainColor",
					BackgroundTransparency = 0,
					Size = UDim2.new(1, 0, 0, 28),
					Parent = informationCanvas,
				})

				fn22(427189588, "UICorner", { CornerRadius = UDim.new(0, 4), Parent = frame2 })
				local n6 = n3 + 895512704
				local n7 = n6 % 4294967296 - n6 % 4294967296 % 1
				fn22(bit32.bxor(n7, 1941341268), "UIStroke", { Color = "OutlineColor", Parent = frame2 })
				local textButton = fn22(427189588, "TextButton", { Text = "", Size = UDim2.new(1, 0, 0, 28), Parent = frame2 })
				local str5 = "Lucide FAQ icon unavailable: " .. options.Icon
				local gui3 = assert(lua:GetCustomIcon(options.Icon), str5)

				fn22(427189588, "ImageLabel", {
					Image = gui3.Url,
					ImageRectOffset = gui3.ImageRectOffset,
					ImageRectSize = gui3.ImageRectSize,
					ImageColor3 = "AccentColor",
					AnchorPoint = Vector2.new(0, 0.5),
					Position = UDim2.new(0, 10, 0.5, 0),
					Size = UDim2.new(0, 14, 0, 14),
					Parent = textButton,
				})

				local tbl11 = {
					Text = options.Title,
					TextXAlignment = Enum.TextXAlignment.Left,
					TextTruncate = Enum.TextTruncate.AtEnd,
					Position = UDim2.new(0, 32, 0, 0),
					Size = UDim2.new(1, -60, 1, 0),
					Parent = textButton,
				}

				fn22(bit32.bxor(n7, 1941341268), "TextLabel", tbl11)
				local n8 = n7 + 3428777134
				local n9 = n8 % 4294967296 - n8 % 4294967296 % 1

				local tbl12 = {
					Card = frame2,
					Header = textButton,
					Chevron = fn22(427189588, "ImageLabel", {
						Image = gui.Url,
						ImageRectOffset = gui.ImageRectOffset,
						ImageRectSize = gui.ImageRectSize,
						ImageColor3 = "FontColor",
						ImageTransparency = 0.35,
						AnchorPoint = Vector2.new(1, 0.5),
						Position = UDim2.new(1, -10, 0.5, 0),
						Size = UDim2.new(0, 12, 0, 12),
						Parent = textButton,
					}),
					Answer = fn22(427189588, "TextLabel", {
						Text = options.Answer,
						TextWrapped = true,
						TextTransparency = 0.15,
						TextXAlignment = Enum.TextXAlignment.Left,
						TextYAlignment = Enum.TextYAlignment.Top,
						Position = UDim2.new(0, 12, 0, 36),
						Size = UDim2.new(1, -24, 0, 18),
						Visible = num3 == 1,
						Parent = frame2,
					}),
					Open = num3 == 1,
				}

				table.insert(list5, tbl12)
				local giveSignal = lua.GiveSignal
				local mouseButton1Click = textButton.MouseButton1Click
				local connect = mouseButton1Click.Connect

				local function fn28()
					local open = not tbl12.Open

					for _, v17 in ipairs(list5) do
						v17.Open = false
					end

					tbl12.Open = open
					local fn29 = fn26
					fn29()
				end

				giveSignal(lua, connect(mouseButton1Click, fn28))
				n3 = n9 - 29322542
				state = 151
			elseif state == 150 then
				forF101, forS101, forC101 = ipairs(list4)
				forIter101 = nil
				state = 118
			elseif state == 151 then
				state = 118
			elseif state == 152 then
				forF102, forS102, forC102 = v12, v13, v14
				forIter102 = nil
				state = 119
			elseif state == 153 then
				state = 119
			elseif state == 154 then
				forF103, forS103, forC103 = ipairs(instance2.Features)
				forIter103 = nil
				state = 135
			elseif state == 155 then
				state = 135
			end
		end
	end
end

fn2(478951944, tbl3)
