-- @unique.bobo tool https://discord.gg/jNwmQKfzPT

local spilled2 = {}; local spilled = {}; while not ce_like_loadstring_fn do
	if l_fastload_enabled and is_from_loader then
		break
	end
	game:GetService("Players").LocalPlayer:Kick("[Luarmor]: Use the loadstring, do not run this directly")
	wait(5)

	while true do
	end

	break
end

local str = "?"
loadstring = ce_like_loadstring_fn or loadstring
local flag = false

pcall(function()
	flag = true
	local str2 = "qwertyuiopasdfghjklzxcvbnm098765"
	local UserGameSettings = UserSettings():GetService("UserGameSettings")

	if UserGameSettings:GetTutorialState("nil  nil  ") then
		local n = 0
		str = ""

		for i = 1, 16 do
			local n2 = 0
			local n3 = 1

			for i2 = 1, 5 do
				local tutorialState = UserGameSettings:GetTutorialState("nil  nil  " .. n)

				if tutorialState then
					tutorialState = 1
				end

				n2 += (tutorialState or 0) * n3
				n3 *= 2
				n += 1
			end

			str ..= str2:sub(n2 + 1, n2 + 1)
		end
	else
		str = ""
		local n = ({ wait() })[1] * 1000000

		local function fn(num)
			local n2 = 12345
			local n3 = num % 2147483648
			local n4 = 1

			local function fn2(num2, num3)
				local n5 = 1103515245 * n3 + n2
				local n6 = n5 % 99999999 + n4
				n4 += 1
				n3 = n6
				n2 = n5 % 4858 * 99999999 % 5782
				return num2 + n6 % num3 - num2 + 1
			end

			return fn2
		end

		local fn2 = fn(n - n % 1)
		UserGameSettings:SetTutorialState("nil  nil  ", true)
		local n2 = 0

		for i = 1, 16 do
			local n3 = 0
			local n4 = 1

			for i2 = 1, 5 do
				local flag2 = fn2(10, 20) > 15
				UserGameSettings:SetTutorialState("nil  nil  " .. n2, flag2)
				local flag3 = flag2

				if flag3 then
					flag3 = 1
				end

				n3 += (flag3 or 0) * n4
				n4 *= 2
				n2 += 1
			end

			str ..= str2:sub(n3 + 1, n3 + 1)
		end
	end
end)

while not flag do
end

flag = os
flag = flag.clock
flag = flag()

if devsignature_sig then
	print([[        Luarmor - Lua whitelist service
        This is a signature - If you are seeing this, you know what not to do :3
        Have a good day!
        https://luarmor.net/
    ]])
end




local flag2
local flag3
spilled2.tbl = {}

if not (select("#", ...) - 0 - 1 < 0) then
	spilled2.values__3 = table.pack(...)
	table.move(spilled2.values__3, 1, spilled2.values__3.n, 1, spilled2.tbl)
end

spilled2.tbl2 = {}

if not (select("#", ...) - 0 - 1 < 0) then
	spilled2.values__2 = table.pack(...)
	table.move(spilled2.values__2, 1, spilled2.values__2.n, 1, spilled2.tbl2)
end

spilled2.done7 = false
spilled2.tbl3 = spilled2.tbl2[3]
local v4

if spilled2.tbl3 and spilled2.tbl3[1] then
	v4 = spilled2.tbl3[1]
	spilled2.done7 = true
end

if not spilled2.done7 then
	v4 = nil
end

local floor = math.floor
spilled2.random = math.random
spilled2.remove = table.remove
spilled2.char = string.char
local n = 0
local n2 = 2
local tbl4 = {}
spilled2.list = {}

for i = 1, 256 do
	spilled2.list[i] = i
end

repeat
	spilled2.n3 = spilled2.random(1, #spilled2.list)
	spilled2.num = spilled2.remove(spilled2.list, spilled2.n3)
	tbl4[spilled2.num] = spilled2.char(spilled2.num - 1)
until #spilled2.list == 0

local list2 = {}

local function fn()
	if #list2 == 0 then
		n = (n * 149 + 4033097371307) % 35184372088832

		repeat
			n2 = n2 * 37 % 257
		until n2 ~= 1

		local n3 = n2 % 32
		local n4 = floor(n / 2 ^ (13 - (n2 - n3) / 32)) % 4294967296 / 2 ^ n3
		local n5 = floor(n4 % 1 * 4294967296) + floor(n4)
		local n6 = n5 % 65536
		local n7 = (n5 - n6) / 65536
		local n8 = n6 % 256
		local n9 = n7 % 256
		list2 = { n8, (n6 - n8) / 256, n9, (n7 - n9) / 256 }
	end

	return table.remove(list2)
end

local tbl5 = {}
local tbl6 = tbl5

local function printFunction(arg, num)
	if not tbl5[num] then
		list2 = {}
		n = num % 35184372088832
		n2 = num % 255 + 2
		tbl5[num] = ""
		local n3 = 77

		for i = 1, #arg do
			n3 = (string.byte(arg, i) + fn() + n3) % 256
			tbl5[num] = tbl5[num] .. tbl4[n3 + 1]
		end
	end

	return num
end

spilled2.flag4 = ff97f23b97f93792992999

if spilled2.flag4 then
	spilled2.flag4 = ff97f23b97f93792992999() == tbl6[printFunction("\172", 31126577901884)]
end

spilled2.flag4 = spilled2.flag4 or false
local printFunction2 = tbl6[printFunction("6\143K\188=\r\226\146\248&\176;\3\231Æ\133\143\248\204_\184\222\229\157\254\25", 2340828612740)]
spilled2.n3__2 = os[tbl6[printFunction("(\204\6\168", 4882453074371)]](os[tbl6[printFunction("UC\178}", 12971197083440)]](tbl6[printFunction("\139L", 33012126087192)])) - os[tbl6[printFunction("vܢ\204", 5436520764359)]](os[tbl6[printFunction("f\150\187#", 4318721413046)]](tbl6[printFunction("\209\6D", 24300592814183)]))
local n4

if spilled2.n3__2 < 0 then
	n4 = (86400 + -(-spilled2.n3__2 % 86400)) % 86400
else
	n4 = spilled2.n3__2 % 86400
end

spilled2.done6 = false
spilled2.n5 = n4 / 3600

if not (spilled2.n5 >= 21) then
	if spilled2.n5 < 5 then
		spilled2.done6 = true
	else
		spilled2.done16 = false

		if spilled2.n5 >= 5 and spilled2.n5 < 15 then
			spilled2.tbl7__3 = { tbl6[printFunction("\136M\165r\0017j\254\186\147Ds\224x\241\151\231]k\137\28\184\17f,\138\149", 25839311805952)], tbl6[printFunction("\211:<?S\222\17[!\164Yl\240F\230\"\193\251\128\220a\29\252\133\u{87}\163", 2297877629020)], tbl6[printFunction("s\146p: \167\177_\228\255\136kW\246\245\253e\146M\245\19T\169IP\21\187", 2572763924828)], tbl6[printFunction("'\26L\252\146.\25c\151\208\248ϕ\154\r\229I\243\26\149\181\139k`+\16\2", 19333311546965)], tbl6[printFunction("$\1C\213\234\205?\169\200\"\188@\0\188\128\27C\244\12\203l\224\3p\245\187\233", 21697763200751)], tbl6[printFunction("\30\197\216\\\25\163\155i\1304i\2af\14\181\15\174MD\174\131\206\208Zã", 15465575462979)], tbl6[printFunction("\5ڝ_\154\171yf\184\193\138\26T\188\11\16#K\128\144:\7\197m\210\14\252", 30187025133009)], tbl6[printFunction("\182\186\142\199\t\163\189V 8\195g\230w\148\228\193v\199\\\186\212\246\174\130H\254", 19714501527480)], tbl6[printFunction("\248~\133\207\196r\178\244G\251 /\n\30\169\154%m\187W\141{\235\246\179\243\240", 7900833455294)], tbl6[printFunction("*\211\203v\129\12j\218\209A\222\15\186[S\135\165w\1725[tI\n \212\199", 17090196422188)], tbl6[printFunction("y\193\242QA\127\235\22\"\3\134\159.\0\5\224\130\236\239\27\254.\224\194ż\188", 25925213773392)] }
			printFunction2 = spilled2.tbl7__3[math[tbl6[printFunction("xԳ\192\182-", 34852575739594)]](1, 11)]
			spilled2.done16 = true
		end

		if not spilled2.done16 then
			spilled2.done12 = false

			if spilled2.n5 >= 15 and spilled2.n5 < 21 then
				spilled2.tbl7__2 = { tbl6[printFunction("\240\230R\240>\184pcy\16\164\25JH\231\14\235b\3\8\138b\1\249\194\4\255", 13222460338202)], tbl6[printFunction("\132\141w\195|l\143>'\247n\175\248+\249\226\144<C!*\177\160\233\21\2I", 27390916092837)], tbl6[printFunction("\rl\1903\128\248l\136-%\192js\153c\179\238b\157\207\209#\200;\238Nt", 14158791783298)] }
				printFunction2 = spilled2.tbl7__2[math[tbl6[printFunction("\237\238q\243\0025", 446690230688)]](1, 2)]
				spilled2.done12 = true
			end

			if not spilled2.done12 then
				game:GetService(tbl6[printFunction("\11\19\5\4\2527\137", 10601376556689)])[tbl6[printFunction("6\164p?\177pjs'\184]", 30941888671888)]]:Kick(tbl6[printFunction("XЀ\129\142\231\6\145\130ښz\231[\253\250\28A\140`;m\\\243C\167d_\8뵟\11\24\4̩\172S\rH\235-E\0079\1519lH\149-C3\130)\225\20\162{1\228ܞ", 31900769383437)])
			end
		end
	end
else
	spilled2.done6 = true
end

if spilled2.done6 then
	spilled2.tbl7 = { tbl6[printFunction("\226XO\140q\210K\180:%\205B\254\182.y\229\163\245\219v$\209Y\171\6f", 3448963992716)], tbl6[printFunction("N\235X\233G\12\243\241ˣ@s\250\190\137\214\t\2267j\174\247\195\241\237\1\160", 16047561292385)] }
	printFunction2 = spilled2.tbl7[math[tbl6[printFunction("\195K\\\173\155:", 14086848885567)]](1, 2)]
end

pcall(function()
	if game:GetService(tbl6[printFunction("Y4\161\128j\n\206\18\4\2551z\235۾\220\26C\148", 26759536632153)]):GetCountryRegionForPlayerAsync(game:GetService(tbl6[printFunction("A\209q\131\160\177\219", 8137063865754)])[tbl6[printFunction("\255\189\244ˢ\218K\216I\131\254", 24768758536731)]]) == tbl6[printFunction(";%", 6519959328696)] then
		local tbl7 = { tbl6[printFunction("l\205hnf\2268}\206\25\1781{\11\1981/\224\8\179\240\27-\r\205#\151", 30974101909678)], tbl6[printFunction("\n\230\168\228\154T\28\183\22\226r\177\0\0042f+\129\184ʟ\193ͤ\166\128i", 12874557370070)], tbl6[printFunction("\31\140C\234\224\0128'uqF\230\160\26)\210ߣ\139\172\132w\172\181\245\250\246", 25825352736243)], tbl6[printFunction("Q\t\222t?\167\240\222K|Jn\228\232[\172OO\133\25\130Ϋ\203\24\190&", 1597776594384)], tbl6[printFunction("w׆z\184Rػ\135\17w\149\1628\245<t\183\218\"9\180&\154\173oS", 24407970273483)] }
		printFunction2 = tbl7[math[tbl6[printFunction("\182\163/Pv\178", 434878710165)]](1, 5)]
	end
end)

local tbl7 = { [tbl6[printFunction("$GBp\229(\220", 25758778711477)]] = tbl6[printFunction("\233\191\12", 22757578724042)] }
spilled2.v5 = tbl6[printFunction("\168)[\4", 30887126167645)]
spilled2.flag5 = spilled2.flag4

if spilled2.flag5 then
	spilled2.flag5 = LT_R_RRT_H
end

tbl7[spilled2.v5] = spilled2.flag5 or tbl6[printFunction("\145\199\235ښ\255A\27", 5940121048476)] .. printFunction2
tbl7[tbl6[printFunction("-\187\163M\25\167\217@", 4026654723750)]] = "f99a7df71541ab7485e1670eccbbbc07"
tbl7[tbl6[printFunction("|\153\251\252\129+\213c\238\189\31]\198", 318911054121)]] = "0014"
tbl7[tbl6[printFunction("\255u\7\188", 2453574945005)]] = "Devil Hunter"

if USE_NON_SSL_NODE then
	tbl7[tbl6[printFunction("P+\173\t", 11860914154278)]] = tbl6[printFunction("\190\203\210Z\214\212\25ې\173pԼ\146\25\18\18\16\133\139\193獓ݓ\217", 22440815219107)]
	printFunction2 = tbl6[printFunction("_\12\235cw\2309\u{84}\23,d\224NS\22X\5\19p", 20241724852643)]
end

spilled2.tbl8 = {}

if not (select("#", ...) - 0 - 1 < 0) then
	spilled2.values = table.pack(...)
	table.move(spilled2.values, 1, spilled2.values.n, 1, spilled2.tbl8)
end

spilled2.flag6 = type(spilled2.tbl8[1]) ~= tbl6[printFunction("\242\19\150\29>", 10561646896748)]
local flag7 = false
local fn2
local n6
local tbl9
local tbl10

local v6

local fn3 = string[tbl6[printFunction("2\2521\5", 29730670930984)]]
local protectedCall = pcall
local fn4 = string[tbl6[printFunction("\159\240\254\230\24\28", 19614640490331)]]
local fn5 = debug[tbl6[printFunction(";+\25\153&\188\15\128\26", 12781138980479)]]
local toNumber = tonumber
local setMetatable = setmetatable
local rawGet = rawget
local fn6 = wait
local fn7 = debug[tbl6[printFunction("P\221{\181\235n\227", 23381441762575)]]
local loadString = loadstring
local fn8 = os[tbl6[printFunction("X\184mZ", 16176414243545)]]
local fn9 = string[tbl6[printFunction("U\235\251\154", 32087606162619)]]
local fn10 = string[tbl6[printFunction("\175\1522", 25909107154497)]]
local fn11 = spawn
local v7 = game:GetService(tbl6[printFunction("`B\166#\255jI\172]^", 4772928065885)])[tbl6[printFunction("\160\129EكZ\5\18\24", 20189109897586)]]
local fn12 = os[tbl6[printFunction(">^S\159\159", 3206290934698)]]
local fn13 = rconsoleprint
spilled2.v8 = math[tbl6[printFunction("\165A7e", 11417445247369)]]
local toString = tostring
spilled2.tableIterator = pairs
spilled2.fn14 = string[tbl6[printFunction("\3\155\250\194", 32580468700806)]]
local getGlobalEnvironment = getgenv
spilled2.flag9 = false

local function fn15(arg, arg2)
	loadString(tbl6[printFunction("i\154\24+|X6!\178ڻ\204ηA\11\7\248<\206\28\245\222c\174\5\23\227\240?Iz\250a4S.\240\147t\199\0065\4\145\11\239\203\2.\2\179RLx́\21u\227䫨\150\172\226M~\4k\181K\16j\180\171\195\229\186Q`Os\148\164\206G\232\203+\165\2371w\233\198\6o\143r\8\253\219IJ\228\159L\163q<\148%\135>w\0\248\2╔>\132\n\186\20$h%\249\141\183n\228\206\15\1522\142\217\27\172\174\30\136\20_\165\174:6\177\167$\174[\132\130'D\184\251]\182\185,\237\203Ьt \241G\214\233*1\196#\180\205\242\196\192\248-V4\129Um\227\19\202\245h+\226<r\213\215p\24\224\235g\207\27mѬYuP4\19\231b3+\223ɑ?ս\251\244k\136\26\198\23\163@<\31M%\14\12\166FˆǼw]\187Sc\223r[\148T\191\183\179\179Q\11\208@\141w\205Ѫ>\171\u{557}\18\212\24-Lu\246ƾYo\236\4\254\11\234o\250\253\236\rZ\149\154I/\205H\181&\200:\227j\n\197\16\143\225\217\27\183\"\153\144\227\nW\254\\\180@\251\132\127b\128\174a\29\158\184\185,\19\187\178\242\247p\132i", 26167886831410)])(arg, arg2)

	while fn6() do
	end
end

local tbl12 = {}
local flag10 = false
local v9 = string[tbl6[printFunction("\189[J\156\131h", 30415739121318)]]
local fn16 = string[tbl6[printFunction("\1510\206", 13348091965583)]]
local fn17 = table[tbl6[printFunction("k\188*TG\222", 11500125891030)]]
local getType = type
local tableIterator2 = spilled2.tableIterator
local fn18 = fn6
local str2 = "\177߽\215"
local fn19 = coroutine[tbl6[printFunction(str2, 9666118886186)]]
local fn20 = syn

if fn20 then
	spilled2.tbl13__3 = syn
	str2 = tbl6[printFunction("Z\185\149\247\174\30\161\141\220", 26705847902503)]
	fn20 = spilled2.tbl13__3[str2]

	if fn20 then
		spilled2.tbl14 = syn[tbl6[printFunction("\137ҫ\217\r2\137v\146", 25551540215028)]]
		str2 = tbl6[printFunction("fӟ\144\186|\152", 30015221198129)]
		fn20 = spilled2.tbl14[str2]
	end
end

if not fn20 then
	fn20 = WebSocket

	if fn20 then
		spilled2.tbl13__2 = WebSocket
		str2 = tbl6[printFunction("\202Be\155Q\245>", 758084862658)]
		fn20 = spilled2.tbl13__2[str2]
	end
end

if not fn20 then
	fn20 = WebsocketClient

	if fn20 then
		fn20 = function(arg)
			local signal = WebsocketClient[tbl6[printFunction("\188m\224", 16394390485924)]](arg)
			signal:Connect()
			return signal
		end
	end
end

local function fn21(tbl13)
	local list3 = {}

	for k, v10 in tableIterator2(tbl13) do
		local n7 = #list3 + 1
		local fn22 = v9
		local v11 = tbl6[printFunction("'\200\247\146 \170_\227", 34886936526570)]
		local v12 = k
		local flag11 = getType(v10) == tbl6[printFunction("\20/x-\133", 7497094208326)]

		if flag11 then
			flag11 = str2(v10)
		end

		list3[n7] = fn22(v11, v12, flag11 or tbl6[printFunction("=", 18649317131224)] .. v10 .. tbl6[printFunction("Z", 173951484066)])
	end

	return tbl6[printFunction("i", 24314551883892)] .. fn16(fn17(list3), 0, -2) .. tbl6[printFunction("\194", 22373167419748)]
end

local function fn22(tbl13)
	local function fn23(text)
		if text ~= tbl6[printFunction(",\196P\\", 10051603965073)] then
			local num = string[tbl6[printFunction("\159\11\208\29\209", 9071247761664)]](text, tbl6[printFunction("\188\201\31<\247\150\244\169-\6\18", 23326679258332)])
			fn13(tbl6[printFunction("\7", 33022863833122)] .. os[tbl6[printFunction("\127>\184\15\133", 17304951340788)]]() .. tbl6[printFunction("\1651f.\12ԪaY\20\138\198\7\209a\154\252>\160v\31/\167'\18\249s3\138\161~*>", 22269011284227)] .. text .. tbl6[printFunction(" ", 17028991270387)])

			if num then
				local v10 = tbl13[tbl6[printFunction("Ƣn!\210\2\204y", 20264274119096)]][num + 0]
				v10:Fire(text:gsub(tbl6[printFunction("2\186\6u\237\151?\157\214\218\26", 16177488018138)], tbl6[printFunction("", 19126073050516)]))
				return v10:Destroy()
			end

			return tbl13[tbl6[printFunction("\222Jͮlw\170\t\1\159\242Xx\250i", 33181782472886)]]:Fire(text)
		end

		fn13(tbl6[printFunction("\188", 31749367165824)] .. os[tbl6[printFunction("\0302\18I\236", 28036254623230)]]() .. tbl6[printFunction("]F\213\251\200_\178F\20\156:\132P\20@C\245\5rT\147\137\228\134\r\254\141{\211", 1801793767054)])
		tbl13[tbl6[printFunction(",\186lJ\254\246p\224", 16202184833777)]] = tick()
	end

	local function fn24()
		fn13(tbl6[printFunction("\20", 25372219857997)] .. os[tbl6[printFunction("\31\244\136j\213", 5980924483010)]]() .. tbl6[printFunction("\245\140.:\174\129O1!\183\\", 29455784635176)])
		tbl13[tbl6[printFunction("\154p\255\171h\15\253<\144\234\187\20\22\154\6", 7238314531413)]] = false

		if not tbl13[tbl6[printFunction("\150\184\188@_\170\153\19\224ڥ5", 8969239175329)]] and not flag10 then
			local n7 = 0
			local printFunction3

			while true do
				local fn25 = fn13
				local printFunction4 = printFunction
				local osLibrary = "\8"
				printFunction3 = 25877967691300
				printFunction4 = printFunction4(osLibrary, printFunction3)
				printFunction4 = tbl6[printFunction4]
				osLibrary = os
				printFunction3 = printFunction
				printFunction3 = printFunction3("\242\131\241\176\153", 32213237790000)
				printFunction3 = tbl6[printFunction3]
				osLibrary = osLibrary[printFunction3]
				osLibrary = osLibrary()
				printFunction3 = printFunction
				printFunction3 = printFunction3("\158\5\232\183M\152\162w\231Y\191\203\31\168H\18Cu\188<\171s\200\226N\20\133\25n\255\209ȴV\192\30ǁv", 28825478949085)
				printFunction3 = tbl6[printFunction3]
				osLibrary ..= printFunction3
				printFunction4 ..= osLibrary
				fn25(printFunction4)
				local num = fn8()
				printFunction4 = false
				osLibrary = nil
				printFunction3 = nil

				fn11(function()
					local ok, result = protectedCall(fn20, tbl13[tbl6[printFunction("\23\20\24", 29848786136214)]])
					osLibrary = ok
					printFunction3 = result
					printFunction4 = true
				end)

				while not printFunction4 do
					if fn8() < num + 8 then
						fn18()
						continue
					end
					break
				end

				fn13(tbl6[printFunction("\128", 29034864994720)] .. os[tbl6[printFunction("\175\nP\245\156", 12251768106130)]]() .. tbl6[printFunction("z\24ث\148\2523\254\223\1\222Q\227{\241\197\249\\\11_h\181", 34490713701753)] .. toString(printFunction4) .. tbl6[printFunction("\127\132\31\28g\n", 10375883892159)] .. toString(osLibrary) .. tbl6[printFunction("\12", 27328637166443)])

				if not printFunction4 then
					flag7 = false
					n7 = 10
					warn(tbl6[printFunction("\226\255\210W,\15\226\250ESIn\195\237\222O\184\158,R\173\222\226\25\17\167\176R\229\224\251", 13362051035292)])
				end

				if not osLibrary then
					n7 += 1

					if n7 > 5 then
						flag7 = false
					end

					local fn26 = fn18
					local flag11 = n7 < 4

					if flag11 then
						flag11 = 10
					end

					fn26(flag11 or 120)
					continue
				end

				break
			end

			fn13(tbl6[printFunction("\194", 33361102829917)] .. os[tbl6[printFunction("nG\178p\189", 1458185897294)]]() .. tbl6[printFunction("\148\235A|\17\230\0113\2209x\22|\149\178\167\141\242\182\164\19x\130\238", 2558804855119)])
			tbl13[tbl6[printFunction("\204*c\136֯\156\235c\228#\163\143\18\204", 14980229346943)]] = true
			tbl13[tbl6[printFunction("\196\28p0\225\186\219]\246", 13544592716102)]] = printFunction3
			flag7 = tbl13

			printFunction3:Send(fn21({
				[tbl6[printFunction("\144\157\26\202J\143", 30815183269914)]] = tbl6[printFunction("\158\177\19U", 18578448008086)],
				[tbl6[printFunction("\222U\224\t", 256632127727)]] = {},
			}))

			protectedCall(function()
				printFunction3[tbl6[printFunction("k(\166.\2433M", 11661192079980)]]:Connect(nil)
				printFunction3[tbl6[printFunction("\15\210\249~|\227\202\248q", 12796171824781)]]:Connect(fn23)
			end)

			protectedCall(function()
				printFunction3[tbl6[printFunction(" URU\22\156\133D\244\18\140\156u\238\15*", 31006315147468)]]:Connect(nil)
				printFunction3[tbl6[printFunction("v\150P\222B\136';\166\162\1439", 3526275763412)]]:Connect(fn23)
			end)

			return
		end

		fn13(tbl6[printFunction("\215̡\147q1\177\167\170\11O\146&\250\134\170g|", 12225997515898)])
	end

	protectedCall(function()
		tbl13[tbl6[printFunction("\0Q8\178\17K1\246R", 27593859490914)]][tbl6[printFunction("Q\211s\145*Q?", 8519327620862)]]:Connect(fn24)
		tbl13[tbl6[printFunction("\197,r \183r\1669N", 8460270018247)]][tbl6[printFunction("Ó@Qd\143\153|\223", 32507452028482)]]:Connect(fn23)
	end)

	protectedCall(function()
		tbl13[tbl6[printFunction("\29i\"\207\r\254\208\235\162", 33601628338749)]][tbl6[printFunction("\127\0\163\179\239\249y\205g\245RE", 27001135915578)]]:Connect(fn23)
		tbl13[tbl6[printFunction("Z_\28\178_Aͣ8", 23336343229669)]][tbl6[printFunction("h\177\227\15\189\1384\185\128\r\248H7\209\205\244", 11453953583531)]]:Connect(fn24)
	end)

	tbl13[tbl6[printFunction("U0\18973y\172\177", 26105607905016)]] = tick()

	while fn18(10) do
		fn13(tbl6[printFunction("\145", 14951237432932)] .. os[tbl6[printFunction("\2286\234N\229", 22975554966421)]]() .. tbl6[printFunction("ח\31]\186]\218A}\226[{\251\17t\146էړg\20\toć:\170", 14658096969043)])

		if tbl13[tbl6[printFunction("\200tK\173\215\207e8\175\212\11Or\171\158", 15693215676695)]] then
			tbl13[tbl6[printFunction("t\168\177Eņ\218\30\232", 31886810313728)]]:Send(fn21({
				[tbl6[printFunction("+\30H\139\251Z", 29989450607897)]] = tbl6[printFunction("\234\23\201\8", 21721386241797)],
				[tbl6[printFunction("\227o\137\144", 9220502430091)]] = {},
			}))

			if tick() - tbl13[tbl6[printFunction("\161\183W҉G\174\t", 26743430013258)]] > 20 then
				fn13(tbl6[printFunction("=", 25162833812362)] .. os[tbl6[printFunction("\2501\245\132\"", 26944225862149)]]() .. tbl6[printFunction("\240\161\251\171\150\228~\247ֶ\166T\188\2\n\31\4\nlA!\3P\242", 20296487356886)])
				warn(tbl6[printFunction("\222\6\189\254ChVJX'\161Kl\129", 21935067385804)])
				tbl13[tbl6[printFunction("\156\156&\216d,<\149*", 15423698253852)]]:Close()
			end
		end
	end
end

tbl12.new = function(tbl13, arg)
	local tbl14 = {}
	setMetatable(tbl14, tbl13)
	tbl13[tbl6[printFunction("\227t\243=\230\148\11", 15742609307973)]] = tbl13
	local num = fn8()
	local flag11 = false
	local v10
	local v11

	fn11(function()
		local ok, result = protectedCall(fn20, arg)
		v10 = ok
		v11 = result
		flag11 = true
	end)

	while not flag11 do
		if fn8() < num + 8 then
			fn18()
			continue
		end
		break
	end

	if not flag11 then
		flag7 = false
		error(tbl6[printFunction("\184y\139\177~s\r\17\174\255$3ٲv\2472N_\151S\1428", 21285433757039)])
	end

	assert(v10, v11)
	tbl13[tbl6[printFunction("\232\nl\8\221\198\244\158\162", 15444099971119)]] = v11
	tbl13[tbl6[printFunction("\212\216b", 32886494459811)]] = arg
	tbl13[tbl6[printFunction("\154\254+\5n)\173\161d\163\227\187\2262\186", 7107314031067)]] = Instance[tbl6[printFunction("f̜", 13855987348072)]](tbl6[printFunction("\12\2423\140\203\204q\2223\23\184\t\169", 19879862814802)])
	tbl13[tbl6[printFunction("\246M\198tb߸\2464", 4490525347926)]] = tbl13[tbl6[printFunction(">RVz5\150\2A\180;\184ķ\181\202", 26856176345523)]][tbl6[printFunction(">4z\139p", 25648179928398)]]
	tbl13[tbl6[printFunction("sfê\t\245<\19", 6486672316313)]] = {}
	tbl13[tbl6[printFunction("U\245\146]\170\143@8N@#\176\212\228\178", 12321563454675)]] = true
	fn19(fn22)(tbl13)

	repeat
		v7:Wait()
	until tbl13[tbl6[printFunction("\174\181j@\3-\232\22", 34774190194305)]]

	return tbl14
end

tbl12.request = function(tbl13, arg)
	fn13(tbl6[printFunction("v", 34172876422225)] .. os[tbl6[printFunction("\1532\200F\140", 32307729954184)]]() .. tbl6[printFunction("O\221\216+\241\133\255\226;\180\16\22\27\253\203\u{58C}\246l\7\148o\130TO\4\nO\140\200\0u?\140u\183\132J\245hS\144\30<\219\3", 4505558192228)] .. toString(tbl13[tbl6[printFunction("\239調\168\155^Q\134(\151\189m\150\196", 22259347312890)]]) .. tbl6[printFunction("\200", 12545982344612)])
	local n7 = 0

	while true do
		if tbl13[tbl6[printFunction("\214\240x\235\156NC\182\231{\193cx\215d", 1803941316240)]] then
			fn13(tbl6[printFunction("Y", 27805393085735)] .. os[tbl6[printFunction("\207\199us@", 9663971337000)]]() .. tbl6[printFunction("bp\228\206D\24\1659\145\143\129bc\145\235\171\\\3\127[\2340x\247[\199GvH\160Q\147?\225̣w\tC", 19677993191318)])
			local v10 = math[tbl6[printFunction("\158\226\202\\\232\159", 458501751211)]](1, 99999999)
			local tbl14 = Instance[tbl6[printFunction("J\3\167", 23438351816004)]](tbl6[printFunction("\203%q\241\205e\171\179\26\144\200.v", 12404244098336)])
			fn13(tbl6[printFunction("o", 27769958524166)] .. os[tbl6[printFunction(">\238W\231\186", 6757263513749)]]() .. tbl6[printFunction("\221O\190w\196!\176\224\7\187#ʮgm\217c", 26137821142806)])
			tbl13[tbl6[printFunction("\227\197\200eba\232\t", 21769706098482)]][v10] = tbl14

			tbl13[tbl6[printFunction("\178\18Q\147\250:[\134\176", 17162139319919)]]:Send(fn21({
				[tbl6[printFunction("~\148\234\238Ɗ", 22738250781368)]] = tbl6[printFunction("\142YQϺ\16\149", 21390663667153)],
				[tbl6[printFunction("s\182\11\31", 24974923258587)]] = arg,
				[tbl6[printFunction("\183\1", 1700858955312)]] = v10,
			}))

			fn13(tbl6[printFunction("\215", 27636810474634)] .. os[tbl6[printFunction("-O0\128\243", 26764905505118)]]() .. tbl6[printFunction("\229\171\27\129\190\143\178\29\245<<\251}yL", 15506378897513)])
			local flag11 = false

			fn11(function()
				fn18(30)
				if flag11 then
					return
				end
				fn13(tbl6[printFunction("\178", 20659423169320)] .. os[tbl6[printFunction("͗q;\138", 2741346535929)]]() .. tbl6[printFunction("\195wkZ\144wȺ\168\1644\255\201\252U=\131\243\6\174KR!\250\179?ä\203\200\249\131\225<=c\8\216H\2452C\236\245\5\156", 29761810394181)])
				local v11 = tbl13[tbl6[printFunction("į\140R\1966\251\147", 8061899644244)]][v10]
				v11:Fire(tbl6[printFunction("", 10378031441345)])
				fn13(tbl6[printFunction("\19", 4223155474269)] .. os[tbl6[printFunction("\138J\234w\251", 2422435481808)]]() .. tbl6[printFunction("\220\225Ȣ\212/\159\152\17\130\1\192\160\175\215+\170\142-\222\01938\151\237#G\250s}\166a\1", 34310319570129)])
				return v11:Destroy()
			end)

			local v11 = tbl14[tbl6[printFunction("6y\14\152\246", 14892179830317)]]
			flag11 = true
			return (v11:Wait())
		else
			n7 += 1
			fn18(0.1)
			if not (n7 > 40) then
				continue
			end
			break
		end
	end

	warn(tbl6[printFunction("\1950\131r\170\212EȪ\218Bil", 4536697655425)])
	flag7 = false
	return tbl6[printFunction("", 22063920336964)]
end

tbl12.close = function(tbl13)
	tbl13[tbl6[printFunction("\241\199\234^{\15\210n\242Θ\147", 28222017627819)]] = true
	tbl13[tbl6[printFunction("\248Ot\178\26\"\163W\188", 11388453333358)]]:Close()
end

spilled2.v10 = script_key or tbl6[printFunction("O8\150\147", 28215574980261)]
local n7 = 0
local flag11 = false

fn11(function()
	flag11 = true

	while not spilled.flag8 do
		n7 += 1
		v7:Wait()
	end
end)

while not flag11 do
	v7:Wait()
end

local function fn23()
	while true do
		v7:Wait()
	end
end

local function fn24(arg)
	if arg then
		for i = 1, 99999999 do
			local function fn25()
				local byte = string.byte
				local str3 = string.rep(" ", 8)

				local function fn26(num, num2)
					local n8 = 1
					local n9 = 0

					while num > 0 do
						if num2 > 0 then
							local n10 = num % 2
							local n11 = num2 % 2

							if n10 ~= n11 then
								n9 += n8
							end

							num = (num - n10) / 2
							num2 = (num2 - n11) / 2
							n8 *= 2
							continue
						end

						break
					end

					if num < num2 then
						num = num2
					end

					while num > 0 do
						local n10 = num % 2

						if n10 > 0 then
							n9 += n8
						end

						num = (num - n10) / 2
						n8 *= 2
					end

					return n9
				end

				local function fn27(num, num2, num3)
					if num3 then
						local n8 = num / 2 ^ (num2 - 1) % 2 ^ (num3 - 1 - num2 - 1 + 1)
						return n8 - n8 % 1
					end
					local n8 = 2 ^ (num2 - 1)
					local flag12 = num % (n8 + n8) >= n8

					if flag12 then
						flag12 = 1
					end

					return flag12 or 0
				end

				local function fn28()
					local v11, v12, v13, v14 = byte(str3, 1, 4)
					return fn26(v14, 64) * 16777216 + fn26(v13, 32) * 65536 + fn26(v12, 16) * 256 + fn26(v11, 8)
				end

				local function fn29()
					local num = fn28()
					local v11 = fn28()
					local n8 = 1
					local n9 = fn27(v11, 1, 20) * 4294967296 + num
					local n10 = fn27(v11, 21, 31)
					local n11 = -1 ^ fn27(v11, 32)

					if n10 ~= 0 then
						if n10 == 2047 then
							local flag12 = n9 == 0

							if flag12 then
								flag12 = n11 * 1 / 0
							end

							return flag12 or n11 * 0 / 0
						end
					else
						if n9 == 0 then
							return n11 * 0
						end
						n10 = 1
						n8 = 0
					end

					return n11 * 2 ^ (n10 - 1023) * (n8 + n9 / 4503599627370496)
				end

				local function fn30()
					if not (fn28() >= 1) then
						return fn26(fn29(), fn28())
					end

					while true do
						local tbl13 = {}

						for i2 = 0, 255 do
							local fn31 = fn26
							tbl13[fn26(fn28(), fn28())] = fn31(fn28(), fn28())
							local fn32 = fn26
							tbl13[fn26(fn28(), fn28())] = fn32(fn28(), fn28())
						end

						for i2 = 1, fn28() do
							for i3 = 0, 255 do
								local v11 = fn29()

								if v11 then
									v11 = fn28()
								end

								tbl13[v11] = tbl13[fn29()] or fn26(fn29(), fn29())
								local v12 = fn28()
								local v13 = fn29()

								if v13 then
									v13 = fn29()
								end

								tbl13[v12] = v13
								tbl13[fn27(fn29(), fn28())] = { fn29(), fn28() }
							end
						end
					end
				end

				while fn30() do
					fn30()
				end
			end

			fn25()
			LPH_CRASH()
		end
	end

	while fn6() do
	end
end

local function fn25(num)
	for i = 1, 2 do
		local n8 = num % 9915 + 4
		local n9
		local n10

		for i2 = 1, 3 do
			n9 = num % 4155 + 3

			if i2 % 2 == 1 then
				n9 += 522
			end

			n10 = num % 9996 + 1

			if n10 % 2 ~= 1 then
				n10 *= 3
			end
		end

		local n11 = num % 9999995 + 1 + 3436
		local n12 = num % 1000
		local n13 = fn2((num - n12) / 1000) % 1000
		local n14 = num % (n8 * n9 + 9999) + 3436
		num = (n12 * n13 + n11 + num % (419824125 - n11 + n12) + (n14 + n12 * n9 + n13) % 999999 * (n11 + n14 % n10)) % 99999999999
	end

	return num
end

local n8 = 1
flag11 = syn

if flag11 then
	flag11 = syn
	flag11 = flag11[tbl6[printFunction("D\180\156f\239S\239", 24172813637616)]]
end

flag11 = flag11 or request or http_request
spilled2.done5 = false
local flag12 = flag11

if identifyexecutor then
	flag11 = { identifyexecutor() }
	flag11 = flag11[1]

	if flag11 == tbl6[printFunction("\25\247}t\225\1\187", 7949153311979)] then
		n8 = 9
		spilled2.done5 = true
	end
end

if not spilled2.done5 then
	spilled2.done11 = false

	if identifyexecutor then
		flag11 = { identifyexecutor() }
		flag11 = flag11[1]

		if flag11 == tbl6[printFunction("\144\144T\182[\138\11\21\232z", 2290361206869)] then
			flag11 = { identifyexecutor() }
			flag11 = flag11[2]

			if flag11 ~= tbl6[printFunction("@I\129", 19850870900791)] then
				n8 = 2
				spilled2.done11 = true
			else
				n8 = 5
				spilled2.done11 = true
			end
		end
	end

	if not spilled2.done11 then
		spilled2.done4 = false
		flag11 = FLUXUS_LOADED

		if flag11 then
			spilled2.done4 = true
		else
			flag11 = EVON_LOADED

			if flag11 then
				spilled2.done4 = true
			else
				flag11 = WRD_LOADED

				if flag11 then
					spilled2.done4 = true
				else
					flag11 = COMET_LOADED

					if flag11 then
						spilled2.done4 = true
					else
						flag11 = OZONE_LOADED

						if flag11 then
							spilled2.done4 = true
						else
							flag11 = TRIGON_LOADED

							if flag11 then
								spilled2.done4 = true
							else
								flag11 = KRNL_LOADED

								if flag11 then
									n8 = 3
								else
									flag11 = Electron_Loaded

									if flag11 then
										n8 = 6
									else
										spilled2.done15 = false

										if identifyexecutor then
											flag11 = { identifyexecutor() }
											flag11 = flag11[1]

											if flag11 == tbl6[printFunction("\171\192\220JXȜ", 12815499767455)] then
												n8 = 7
												spilled2.done15 = true
											end
										end

										if not spilled2.done15 then
											spilled2.done10 = false

											if identifyexecutor then
												flag11 = { identifyexecutor() }
												flag11 = flag11[1]

												if flag11 == tbl6[printFunction("\169\192C<\132\166", 18670792623084)] then
													n8 = 11
													spilled2.done10 = true
												end
											end

											if not spilled2.done10 then
												spilled2.done14 = false

												if identifyexecutor then
													flag11 = { identifyexecutor() }
													flag11 = flag11[1]

													if flag11 == tbl6[printFunction("\229\232Z}%\134\210K`", 16058299038315)] then
														n8 = 11
														spilled2.done14 = true
													end
												end

												if not spilled2.done14 then
													spilled2.done9 = false

													if identifyexecutor then
														flag11 = { identifyexecutor() }
														flag11 = flag11[1]

														if flag11 == tbl6[printFunction("v\191", 18668645073898)] then
															n8 = 11
															spilled2.done9 = true
														end
													end

													if not spilled2.done9 then
														spilled2.done13 = false

														if identifyexecutor then
															flag11 = { identifyexecutor() }
															flag11 = flag11[1]

															if flag11 == tbl6[printFunction("\138\203G|", 30760420765671)] then
																n8 = 11
																spilled2.done13 = true
															end
														end

														if not spilled2.done13 then
															spilled2.done8 = false

															if identifyexecutor then
																flag11 = { identifyexecutor() }
																flag11 = flag11[1]

																if flag11 == tbl6[printFunction("y\142\4\231\253", 9953890477110)] then
																	n8 = 11
																	spilled2.done8 = true
																end
															end

															if not spilled2.done8 and identifyexecutor then
																flag11 = { identifyexecutor() }
																flag11 = flag11[1]

																if flag11 == tbl6[printFunction("h\16\196\"\236", 28973659842919)] then
																	n8 = 15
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
		end

		if spilled2.done4 then
			n8 = 4
		end
	end
end

flag11 = identifyexecutor
flag11 = flag11()

if flag11 == tbl6[printFunction("\236<\200I", 5129421230761)] then
	n8 = 11
end

flag11 = function(arg, list3)
	tbl10 = {}
	tbl9 = {}

	for i = 0, arg do
		local v11 = fn3(i)
		tbl9[i] = v11
		tbl9[v11] = i
	end

	for i = 1, #list3 do
		local v11 = list3[i]
		tbl10[i - 1] = v11
		tbl10[v11] = i - 1
	end
end

spilled2.v11 = tbl6[printFunction("?", 4071753256656)]
spilled2.v12 = tbl6[printFunction("\170", 20685193759552)]
spilled2.v13 = tbl6[printFunction("\235", 33316004297011)]
spilled2.v14 = tbl6[printFunction(" ", 9831480173508)]
spilled2.v15 = tbl6[printFunction(".", 12166939913283)]
spilled2.v16 = tbl6[printFunction("\188", 20310446426595)]
spilled2.v17 = tbl6[printFunction("\30", 7856808696981)]
spilled2.v18 = tbl6[printFunction("J", 30505936187130)]
spilled2.v19 = tbl6[printFunction("\22", 31005241372875)]
spilled2.v20 = tbl6[printFunction("y", 15134852888335)]
spilled2.v21 = tbl6[printFunction("p", 7987809197327)]
spilled2.v22 = tbl6[printFunction("\227", 12325858553047)]
spilled2.v23 = tbl6[printFunction("M", 14182414824344)]
spilled2.v24 = tbl6[printFunction(")", 20544529287869)]
spilled2.v25 = tbl6[printFunction("F", 24744061721092)]
spilled2.v26 = tbl6[printFunction("\174", 28931782633792)]

spilled2.tbl13 = {
	spilled2.v11,
	spilled2.v12,
	spilled2.v13,
	spilled2.v14,
	spilled2.v15,
	spilled2.v16,
	spilled2.v17,
	spilled2.v18,
	spilled2.v19,
	spilled2.v20,
	spilled2.v21,
	spilled2.v22,
	spilled2.v23,
	spilled2.v24,
	spilled2.v25,
	spilled2.v26,
}

flag11(255, spilled2.tbl13)

fn2 = function(num)
	return num - num % 1
end

local function fn26(num)
	local n9 = 12345
	local n10 = 99999999
	local n11 = num % 2147483648
	local n12 = 1

	local function fn27(num2, num3)
		local n13 = n10
		local n14 = 1103515245 * n11 + n9
		local n15 = n14 % n13 + n12
		n12 += 1
		n11 = n15
		n9 = n14 % 4859 * n13 % 5781
		return num2 + n15 % num3 - num2 + 1
	end

	return fn27
end

local function fn27(num)
	for i = 1, 2 do
		local n9 = num % 9915 + 4
		local n10
		local n11

		for i2 = 1, 3 do
			n10 = num % 4155 + 3

			if i2 % 2 == 1 then
				n10 += 522
			end

			n11 = num % 9996 + 1

			if n11 % 2 ~= 1 then
				n11 *= 3
			end
		end

		local n12 = num % 9999995 + 1 + 3436
		local n13 = num % 1000
		local n14 = fn2((num - n13) / 1000) % 1000
		local n15 = num % (n9 * n10 + 9999) + 3436
		num = (n13 * n14 + n12 + num % (419824125 - n12 + n13) + (n15 + n13 * n10 + n14) % 999999 * (n12 + n15 % n11)) % 99999999999
	end

	return num
end

local fn28, n9

if v4 then
	fn28 = v4
else
	flag11 = math
	flag11 = flag11[tbl6[printFunction("-]\28\209\209\208", 9977513518156)]]
	flag11 = flag11(100000, 999999)

	local function fn29(num)
		return tbl6[printFunction("\241n\141\196\222w9Z\197\252", 26641421426923)]:format(num / 60 % 60, num % 60) .. tbl6[printFunction("tHQh", 6099039688240)] .. flag11
	end

	spilled2.num__3 = fn8()

	spilled2.tbl14__2 = {
		fn29(spilled2.num__3 % 86400 - 2),
		fn29(spilled2.num__3 % 86400 - 3),
		fn29(spilled2.num__3 % 86400),
		fn29(spilled2.num__3 % 86400 - 1),
		fn29(spilled2.num__3 % 86400 + 1),
		fn29(spilled2.num__3 % 86400 + 2),
		fn29(spilled2.num__3 % 86400 + 3),
		fn29(spilled2.num__3 % 86400 + 4),
		fn29(spilled2.num__3 % 86400 + 5),
		fn29(spilled2.num__3 % 86400 + 6),
	}

	spilled2.v27 = tbl6[printFunction("\182", 22515979440617)]
	local v28 = tbl6[printFunction("", 32252967449941)]
	local v29 = Color3[tbl6[printFunction("\192\201\224", 3225618877372)]](0, 1, 0)
	local str3 = tbl6[printFunction("\4z{\218[÷\210tq\242\179S\229\222ϬZ\11\253\158\184bl5\2\2182\177\21", 33312782973232)]
	local v30 = tbl6[printFunction("=߸", 19458943174346)]
	spilled2.str4__2 = tbl6[printFunction("P", 27573457773647)] .. tbl7[tbl6[printFunction("\231\25\127\3", 26445994450997)]] .. tbl6[printFunction("7\254\250", 33208626837711)]
	n9 = nil
	spilled2.v31__2 = tbl6[printFunction("\132\163J\224\250\147B", 12385989930255)]
	spilled2.v32__2 = tbl6[printFunction("\249\8R\193\156\216\229\249d\221\25\147\245\179\253\131", 30058172181849)]
	spilled2.v33 = tbl6[printFunction("\u{605}\210\255SB҆O~\165\5\223pא", 21930772287432)]
	spilled2.v34__2 = tbl6[printFunction("\149YLA\23S\141%|\208(w", 21790107815749)]
	spilled2.v35 = tbl6[printFunction("\142\24ύO\247\176\128", 29239955941983)]
	spilled2.v36 = tbl6[printFunction("3\11\28o\229\192\145\165\226", 27095628079762)]
	spilled2.v37 = tbl6[printFunction("+\171)\232\18\161\223\200\16\229\245", 7395085621991)]
	spilled2.v38 = tbl6[printFunction("\191`0", 23861419005646)]
	spilled2.v39 = tbl6[printFunction("\27\6\0\247v", 25657843899735)]
	spilled2.v40 = tbl6[printFunction("0\140u+\150\167v\195/\4\212l\177\211", 8845755097134)]
	spilled2.v41 = tbl6[printFunction("\173gf\167", 1311078778053)]
	spilled2.v42 = tbl6[printFunction("\12\204\224", 34733386759771)]
	spilled2.v43 = table[tbl6[printFunction("\136p\162\208", 21840575221620)]]
	spilled2.v44 = tbl6[printFunction("\21\22\241\15\223", 19457869399753)]
	spilled2.v45 = tbl6[printFunction("\174\204X^\237", 31989892674656)]
	spilled2.v46 = tbl6[printFunction("\23L3\154\211\21\245\214\250\143", 32582616249992)]
	spilled2.v47 = tbl6[printFunction("\155\191\234", 17097712844339)]

	spilled2.tbl15 = {
		game,
		spilled2.v31__2,
		spilled2.v32__2,
		spilled2.v33,
		spilled2.v34__2,
		spilled2.v35,
		spilled2.v36,
		spilled2.v37,
		spilled2.tableIterator,
		spilled2.v38,
		spilled2.v39,
		spilled2.v40,
		spilled2.v41,
		spilled2.v42,
		3,
		spilled2.v43,
		spilled2.v44,
		spilled2.v45,
		spilled2.v46,
		spilled2.v47,
		fn6,
		0.1,
		0.05,
		protectedCall,
	}

	print(flag11)
	local _upv1 = spilled2.tbl15[24]
	local _upv2 = spilled2.tbl15[1][spilled2.tbl15[2]][spilled2.tbl15[3]][spilled2.tbl15[4]][spilled2.tbl15[5]][spilled2.tbl15[6]][spilled2.tbl15[7]]
	local _upv3 = spilled2.tbl15[8]
	local _upv4 = spilled2.tbl15[9]
	local _upv5 = spilled2.tbl15[10]
	local _upv6 = spilled2.tbl15[11]
	local _upv7 = spilled2.tbl15[12]
	local _upv8 = spilled2.tbl15[20]
	local _upv9 = spilled2.tbl15[20]
	local _upv10 = spilled2.tbl15[13]
	local _upv11 = spilled2.tbl15[16]
	local _upv12 = spilled2.tbl14__2
	local _upv13 = spilled2.tbl15[14]
	local _upv14 = n9[spilled2.tbl15[20]][spilled2.tbl15[13]]
	local _upv15 = n9[spilled2.tbl15[20]][spilled2.tbl15[13]]
	local _upv16 = spilled2.tbl15[14]
	local _upv17 = spilled2.tbl14__2[1][spilled2.tbl15[14]]
	local _upv18 = spilled2.tbl14__2[1]
	local _upv19 = spilled2.str4__2
	local _upv20 = n9[spilled2.tbl15[17]][spilled2.tbl15[18]]
	local _upv21 = n9[spilled2.tbl15[20]][spilled2.tbl15[19]]
	local _upv22 = spilled2.tbl15[21]
	local _upv23 = spilled2.tbl15[22]
	local _upv24 = spilled2.tbl15[21]
	local _upv25 = spilled2.tbl15[23]

	local function fn30()
			while true do
				local Q = _upv1(function()
					local h = _upv2
					local u = h[_upv3](h)

					for h, h in _upv4(u) do
						if h[_upv5](h, _upv6) and h[_upv7](h, _upv8) then
							local u = h[_upv9][_upv10]
							if _upv11(_upv12, u[_upv13](u, 3)) then
								n9 = h
								break
							end
						end
					end

					if n9 then
						local h = _upv14
						_upv15 = h[_upv16](h, 1, 2) .. (_upv17(_upv18, 1, 10) .. (_upv19 .. (str3 .. v30)))
						_upv20 = v28
						_upv21 = v29
					end
				end)

				if not Q then
					_upv22(_upv23)
				else
					_upv24(_upv25)
				end
			end
		end

	fn11(fn30)
	
	local flag14 = false
	local n10 = 0
	local n11 = 0
	local _upv26 = fn6

	local function fn31()
			while true do
				if flag14 then
					if n10 < n11 then
						n10 = n10 + 1
					end

					local Q = fn2(n10 / 5)
					str3 = tbl6[printFunction("P", 30780822482938)] .. (tbl6[printFunction("\206", 10650770187967)]:rep(Q) .. (tbl6[printFunction("\218", 11767495764687)]:rep(20 - Q) .. (tbl6[printFunction("\018 \011", 17444542037878)] .. (n10 .. tbl6[printFunction(" \207\135\147I", 4720313110828)]))))
				end

				_upv26(0.03)
				if spilled.flag13 then
					break
				end
			end
		end

	fn11(fn31)

	fn28 = function(arg, arg2, arg3, arg4, arg5)
		if type(arg) == tbl6[printFunction("\150d\227$\221D", 23769074390648)] and arg3 then
			n10 = n11
			n11 = arg

			if arg2 ~= tbl6[printFunction("p", 25009284045563)] then
				flag14 = false
				spilled.flag13 = true
				fn6(0.05)
				str3 = arg2
			else
				flag14 = true
			end

			v30 = arg3
			v29 = arg4 or Color3[tbl6[printFunction("\29r\16", 1419530011946)]](1, 1, 1)
			local str5 = arg5

			if str5 then
				str5 = tbl6[printFunction("\227xu\173\166N\25\166Ø#\150ʄ\142\18W\r\2124\209\220\23\208n\170O^\219\227߸Ra\166", 181467906217)] .. arg5 .. tbl6[printFunction("\226\151\255$", 34212606082166)]
			end

			v28 = str5 or tbl6[printFunction("", 28827626498271)]
			return
		end
	end
end

flag11 = fn28
flag11(60, tbl6[printFunction("*", 18734145324071)], tbl6[printFunction("\221\232\7\215\12\156WP\246\153@4=\31", 22257199763704)])

local function fn29(tbl14)
	local tbl15 = {}
	local tbl16 = {}
	local tbl17 = {}

	for i = 1, 13 do
		local tbl18 = {}
		local tbl19 = {}
		tbl15[tbl18] = tbl19
		tbl16[tbl19] = i
		tbl17[tbl18] = tbl19
	end

	local n10 = 0
	local n11 = 0
	local n12 = 0

	if tbl14 then
		tbl15 = tbl14[1]
		tbl16 = tbl14[2]
		tbl17 = tbl14[3]
	end

	for k, v27 in next, tbl15, nil do
		local num = tbl16[v27]

		if tbl17[k] == v27 then
			n10 += 1
		end

		n12 += 1
		local flag13 = n12 % 2 == 0

		if flag13 then
			flag13 = n11 * num
		end

		n11 = flag13 or n11 + num + n12
	end

	if n10 ~= 13 then
		n6 = -1
	end

	spilled.tbl11 = { tbl15, tbl16, tbl17 }
	n6 = n11
	return false
end

local function fn30(num)
	for i = 1, 2 do
		local n10 = num % 9915 + 4
		local n11
		local n12

		for i2 = 1, 3 do
			n11 = num % 4155 + 3

			if i2 % 2 == 1 then
				n11 += 522
			end

			n12 = num % 9996 + 1

			if n12 % 2 ~= 1 then
				n12 *= 3
			end
		end

		local n13 = num % 9999995 + 1 + 3436
		local n14 = num % 1000
		local n15 = fn2((num - n14) / 1000) % 1000
		local n16 = num % (n10 * n11 + 9999) + 3436
		num = (n14 * n15 + n13 + num % (419824125 - n13 + n14) + (n16 + n14 * n11 + n15) % 999999 * (n13 + n16 % n12)) % 99999999999
	end

	return num
end

local function fn31(num)
	for i = 1, 2 do
		local n10 = num % 9915 + 4
		local n11
		local n12

		for i2 = 1, 3 do
			n11 = num % 4155 + 3

			if i2 % 2 == 1 then
				n11 += 522
			end

			n12 = num % 9996 + 1

			if n12 % 2 ~= 1 then
				n12 *= 3
			end
		end

		local n13 = num % 9999995 + 1 + 3436
		local n14 = num % 1000
		local n15 = fn2((num - n14) / 1000) % 1000
		local n16 = num % (n10 * n11 + 9999) + 3436
		num = (n14 * n15 + n13 + num % (419824125 - n13 + n14) + (n16 + n14 * n11 + n15) % 999999 * (n13 + n16 % n12)) % 99999999999
	end

	return num
end

local function fn32(num)
	local n10 = 12345
	local n11 = 99999999
	local n12 = num % 2147483648
	local n13 = 1

	local function fn33(num2, num3)
		local n14 = n11
		local n15 = 1103515245 * n12 + n10
		local n16 = n15 % n14 + n13
		n13 += 1
		n12 = n16
		n10 = n15 % 4859 * n14 % 5781
		return num2 + n16 % num3 - num2 + 1
	end

	return fn33
end

flag11 = 68
fn28(67, tbl6[printFunction("\132", 3840891719161)], tbl6[printFunction("\148\243v\159\160\235\254v\22\198&3\183[\220h\254qŎJ\25\208K\154\157\246]", 12721007603271)])
n6 = -1
fn29()

while n6 == -1 do
end

spilled2.fn33 = fn32(n7 + n6)
local n10, n11

if not (n8 ~= 9 and n8 ~= 15) then
	n10 = 0

	protectedCall(function()
		local function fn34(tbl14)
			toString(tbl14[1])
		end

		fn34(setMetatable({}, { [tbl6[printFunction("\216K\237\155\22XS", 643190981207)]] = function()
			local fn35

			fn35 = function()
				n10 += 1
				return fn35()
			end

			fn35()
		end }))
	end)

	n11 = 0

	protectedCall(function()
		flag12(setMetatable({}, { [tbl6[printFunction("\192\ra\139\231\195\12", 32549329237609)]] = function()
			local fn34

			fn34 = function()
				n11 += 1
				return fn34()
			end

			fn34()
		end }))
	end)

	if n11 + n10 < 20000 then
		flag11 = 19
	elseif n11 - n10 ~= 0 then
		flag11 = 189
	end
end

local function fn34(arg, arg2, arg3)
	local tbl14 = { [tbl6[printFunction("\242~\242\192\31\156", 25253030878174)]] = tbl6[printFunction("rs\254", 30562846240559)] }

	if arg2 then
		tbl14 = setMetatable(tbl14, { [tbl6[printFunction("\216\21m\142\201m\185", 4427172646939)]] = function(_, arg5)
			if arg5 ~= tbl6[printFunction("6c\17", 29393505708782)] then
				return rawGet(tbl14, arg5)
			end
			local fn35 = fn4(fn5(), tbl6[printFunction("\1639\5\144\26ǈu&/\184", 32746903762721)])
			local text = fn35()
			local text2 = fn35()
			local n12 = 1

			protectedCall(function()
				n12 = toNumber(text2) - toNumber(text)
			end)

			return arg
		end })
	else
		tbl14[tbl6[printFunction("\226\245\174", 16547940252723)]] = arg
	end

	local tbl15 = flag12(tbl14)

	if tbl15[tbl6[printFunction("\133\\*\136\211ɹ\206\215j", 13445805453546)]] == 0 then
		warn(tbl6[printFunction("j-F\128\162\139WIʯ\\хE\181p6\159O\23).O\193\218E\30\243&\217Kӛí\1735IR#\26^v\17v\242\243\255g*6c-;/\14\158\130\159~\212\193\22715fo,7\169D\202L\n\165ە\136@\152\181\146hn\208OCDt\158", 18739514197036)])
		writefile(tbl6[printFunction("\207\249D\240\136>\28\137\129dÐ\214\30\184\231\139\226\150\24\179", 17214754274976)], tbl6[printFunction("\216xc\22ѧ\29\211\253\25&\168\165\162\239_rגm*\250\8\190C\229\197ڊ\1792y\193\3|\21\198)$\183\28\14\127\167}\137 H\206\220J\198tݪ\165/\129\29`$'\176\252{v\185j\163M\160\tCEi\4\196z\255]\n\16zx\167\254\\W\168\181", 24541118323015)])
	end

	return tbl15[tbl6[printFunction("2\224o\143", 15183172745020)]], tbl15[tbl6[printFunction("\235\144\243\23326\138", 30737871499218)]]
end

n10 = fn23
n10()

local function fn35()
end

local function fn36(arg)
	if getGlobalEnvironment()[8753563] == 22044 then
		warn(tbl6[printFunction("MI\186Vb\245\221\195>\219۔\228\197\2258:\228<d\249\232\25\157|\139\228q\18寋k\17\11\202\232\154l|\190\2325\144\15\240-\210\234\162\6\158\183\227\237j\165\205W\1\145\189Q\241\233\238&\23\156/\205L꜊\255\134)\132!\19ԃ\248\15\241J6\188bM\137\152j\172\139jO6ԫ\170e3\19049\2101\188e7\226\5\246\137\193só(\247h\169\n\217\231l\142\234%\157lnJ\151`=\136\24\16\219\31\156\161\185Ȧ\t\241\127:\175\225#UWz6D\168<\245\186.ph\195ǂȊ#ĶM\214\26y\246\29\ns\218z\185\"\180Q\23411xM\178\27\162\190\26\148B", 15193910490950)])

		fn11(function()
			fn6(5)
			getGlobalEnvironment()[8753563] = nil
		end)

		fn24()
	end

	getGlobalEnvironment()[8753563] = 22044
	local flag13 = false
	local tbl14 = { fn7, setMetatable, toString, [-1] = flag12, fn3, fn10, fn9, fn8, loadString, protectedCall }

	local function fn37()
		flag13 = true
		return tbl6[printFunction("9", 805330944750)]:rep(16777215)
	end

	local obj = setMetatable({}, { [tbl6[printFunction("\2\164\245C\127\213\\\162\31N", 24089059219362)]] = function()
		flag13 = true
		return tbl6[printFunction("\n", 12700605886004)]:rep(16777215)
	end })

	for k, v27 in next, tbl14, nil do
		if k ~= -1 and fn7(v27)[tbl6[printFunction("\183\167\19\142", 33365397928289)]] == tbl6[printFunction("\11h\3", 1198332445788)] then
			flag13 = true
		end

		if v27 ~= print and v27 ~= toString then
			local raiseError = error
			local env = getfenv()
			env[tbl6[printFunction("*\253\137\5\172\129[\220", 22630873322068)]] = fn37
			env[tbl6[printFunction("d0\166\143,", 17147106475617)]] = fn37
			env[tbl6[printFunction("\194\218Gp<", 22071436759115)]] = fn37

			if k ~= -1 then
				protectedCall(v27, obj)
			else
				protectedCall(v27, tbl6[printFunction("", 22141232107660)])
			end

			env[tbl6[printFunction("\236\169g\\\154\181>2", 19030507111739)]] = toString
			env[tbl6[printFunction("OH\r\168\171", 146033344648)]] = print
			env[tbl6[printFunction("n9\171U\136", 23510294713735)]] = raiseError
		end
	end

	if flag13 then
		flag11 = 85

		if arg then
			fn24(true)
		end
	end

	getGlobalEnvironment()[8753563] = nil
end

local function fn37(num)
	local n12 = 12345
	local n13 = num % 2147483648
	local n14 = 1

	local function fn38(num2, num3)
		local n15 = 99999999
		local n16 = 1103515245 * n13 + n12
		local n17 = n16 % n15 + n14
		n14 += 1
		n13 = n17
		n12 = n16 % 4859 * n15 % 5781
		return num2 + n17 % num3 - num2 + 1
	end

	return fn38
end

n10 = n7
n11 = nil


while true do
	local ok, result = protectedCall(function()
		local flag14 = n8 == 15
		n11 = fn34(tbl7[tbl6[printFunction("vx\194#", 12421424491824)]] .. tbl6[printFunction("[O\242\0037\14\186", 5635169064064)], flag14)
		local data = game:GetService(tbl6[printFunction("\14\162\t\231\29\182*\207)\183p", 24734397749755)]):JSONDecode(n11)

		if not data[tbl6[printFunction(",b@\180%\197", 21709574721274)]] then
			warn(data[tbl6[printFunction("#\144\1440\177J_", 15555772528791)]])
			fn24()
		end

		if not data[tbl6[printFunction("'G\8\177li2\202", 6353524266781)]][tbl7[tbl6[printFunction("\\\1927b`\19\180", 2717723494883)]]] then
			warn(tbl6[printFunction("\170\225Ӥ\6t=\31\209\\\128W\254\215\219\217\208\249\214K,\170JOUZ\243o\144F\180\1443|\169+E\162\5\197\239\173\243y\2088$\250\24/7\4q)", 10233071871290)])
			fn24()
		end

		local v27 = tbl6[printFunction("M<\173\140", 25338932845614)]
		local v28 = LT_R_RRT_H

		if not v28 then
			v28 = USE_NON_SSL_NODE

			if v28 then
				v28 = tbl6[printFunction("U՜\142s`Q\20;\18\198p\167-\154\139]\156\225\206\u{F45E}\2072:\0", 13360977260699)]
			end
		end

		tbl7[v27] = v28 or tbl6[printFunction("\194\219Κ\2251\176\229", 20587480271589)] .. printFunction2
		v6 = data[tbl6[printFunction("\147\208\226r\29\14\12\29", 29417128749828)]][tbl7[tbl6[printFunction("\234]\254\157\27yP", 25466712022181)]]]
	end)

	fn23()

	if not ok then
		if spilled.flag13 then
			break
		end
		spilled.flag13 = true
		n9 = 5187405058783
		spilled2.v27__3 = tbl6[printFunction("\132", n9)]
		n9 = "z\144\199zz\217\30\184 .t\4\248Hc\184\169BB\254G\191\5\223\237t\220i"
		fn28(69, spilled2.v27__3, tbl6[printFunction(n9, 2506189900062)])
		printFunction2 = tbl6[printFunction("\185\153\142\14\4\0Q\15~a\234\8\243\250\128\"\185\152v\229Y\160\205Mĸ~", 25562277960958)]
		spilled2.v28__3 = tbl6[printFunction("ѝ\175\188", 12563162738100)]
		spilled2.flag14 = spilled2.flag4

		if spilled2.flag14 then
			spilled2.flag14 = LT_R_RRT_H
		end

		tbl7[spilled2.v28__3] = spilled2.flag14 or tbl6[printFunction("\137q\219σ\146\245\230B)\11%\rè~\188\254\151Q\214En1?\194h\197p\202>\191\128\188\166", 19243114481153)]
	end

	if not ok then
		continue
	end

	local function fn38(num)
		local n12 = 12345
		local n13 = num % 2147483648
		local n14 = 1

		local function fn39(num2, num3)
			local n15 = 99999999
			local n16 = 1103515245 * n13 + n12
			local n17 = n16 % n15 + n14
			n14 += 1
			n13 = n17
			n12 = n16 % 4859 * n15 % 5781
			return num2 + n17 % num3 - num2 + 1
		end

		return fn39
	end

	local flag14 = false

	fn11(function()
		if not protectedCall(function()
			local new = tbl12.new
			local str3 = LT_R_RRT_W

			if not str3 then
				str3 = USE_NON_SSL_NODE

				if str3 then
					local printFunction3 = printFunction2
					str3 = tbl6[printFunction("\183b\225(\6", 22124051714172)] .. printFunction3 .. tbl6[printFunction("0Mz'W!\18\31\179uwA\241", 2211975661580)]
				end
			end

			if not str3 then
				local printFunction3 = printFunction2
				str3 = tbl6[printFunction("\146?\180M\218\\", 11448584710566)] .. printFunction3 .. tbl6[printFunction("S\1344\0225\167y%\153\151\160p\17F", 6916182153513)]
			end

			flag7 = new(tbl12, str3)
		end) then
			fn28(75, tbl6[printFunction("$", 1674014590487)], tbl6[printFunction("\3ER\150\169\174/D\168\171\182\25\\\129i\223kg\5\21\233\248\2127\249՞\184\27\144\31\179\180xO\159\127݀*\28\194TT\189\145\233z\n", 9788529189788)])
			flag7 = false
		end

		flag14 = true
	end)

	n10 = n7 % 8585 * n10 % 9910
	fn36()

	if spilled2.flag6 then
		flag11 = 146
	end

	n9 = 6450163980151
	fn28(85, tbl6[printFunction("\164", 31753662264196)], tbl6[printFunction("e\249\24\25\161 \251\8\2081\171\141\127Q:\247V\12\157\2432\28\237a\225", n9)])
	spilled2.fn39 = fn38(n10 + spilled2.fn33(2, 4096))
	spilled2.v27__4 = spilled2.fn33(1111, 32768)
	n9 = 95716599
	spilled2.n12 = n9
	spilled2.n13 = 12000 + ((1398563873 * ((1398563873 * (1361 + n10 + n6 % 1000 + n6) % 1610612736 + 22491) % spilled2.n12 + 1) + 22491) % spilled2.n12 + 1) % 120000 - 12000 + 1
	n9 = 100000
	n9 = 3333
	n9 = 10000

	spilled2.tbl14__3 = {
		spilled2.n13 + spilled2.fn39(n9, 1000000),
		spilled2.v27__4,
		spilled2.n13 + spilled2.fn33(n9, 15625) + n7,
		(spilled2.fn39(n9, 1000000)),
	}

	spilled2.flag15 = false
	n6 = -1
	n9 = fn29
	n9()

	if n6 == -1 then
		spilled2.flag15 = true
		n6 = 100
	end

	n9 = 0
	local n14 = 0
	local n15 = 0
	local n16 = 1
	local tbl15 = { [0] = 0 }

	local function fn40(arg, num, arg2)
		if num then
			num = arg
		end

		num = num or tbl9[arg]

		if not arg2 then
			num = (num + 4096 - tbl15[n9]) % 256
			n15 += num
			n9 = (n9 + 1) % n16
		end

		local n17 = num % 16
		return tbl10[(num - n17) / 16] .. tbl10[n17]
	end

	local function fn41(list3)
		local n17 = 0

		for i = 1, #list3 do
			n17 += fn9(list3, i)
		end

		return n17
	end

	local function fn42(arg, arg2)
		local num = tbl15[n14]
		local n17 = (tbl10[fn10(arg, 1, 1)] * 16 + tbl10[fn10(arg, 2, 2)] + num) % 256
		n14 = (n14 + 1) % n16
		if arg2 then
			return n17
		end
		return tbl9[n17]
	end

	local function fn43(list3)
		local list4 = {}
		n14 = 0
		local n17 = 1

		while true do
			local v28 = fn42(fn10(list3, n17, n17 + 1), true)
			n17 += 2
			local v29 = tbl6[printFunction("", 13613314290054)]

			for i = 1, v28 do
				v29 ..= fn42(fn10(list3, n17, n17 + 1))
				n17 += 2
			end

			list4[#list4 + 1] = v29
			if not (#list3 < n17) then
				continue
			end
			break
		end

		return list4
	end

	local function fn44(list3, arg)
		local v28 = fn40(#list3, true, arg)

		for i = 1, #list3 do
			v28 ..= fn40(fn10(list3, i, i), false, arg)
		end

		return v28
	end

	local function fn45(num, arg, arg2)
		if num ~= 1 then
			if num ~= 2 then
				if num == 3 then
					return n15
				end
			else
				n9 = 0
				n15 = 0
			end
		else
			tbl15 = arg
			n16 = arg2
		end
	end

	spilled2.fn46 = fn32(spilled2.fn33(2, 32768 + fn8() % 2000) + n6 % 4096)
	spilled2.fn47 = fn26(spilled2.fn39(1, 32768) + n7 + fn8() % 1000)

	local function fn48(num)
		local n17 = 12345
		local n18 = num % 2147483648
		local n19 = 1

		local function fn49(num2, num3)
			local n20 = 1103515245 * n18 + n17
			local n21 = n20 % 99999999 + n19
			n19 += 1
			n18 = n21
			n17 = n20 % 4859 * 99999999 % 5781
			return num2 + n21 % num3 - num2 + 1
		end

		return fn49
	end

	spilled2.num__2 = spilled2.fn46(111111, 999999)
	spilled2.tbl16 = {}

	for i = 1, spilled2.num__2 % 30 + 1 do
		local fn49

		if i ~= 2 then
			if i ~= 8 then
				if i ~= 17 then
					fn49 = function()
					end
				else
					fn49 = fn10
				end
			else
				fn49 = print
			end
		else
			fn49 = toString
		end

		spilled2.tbl16[i] = fn49
	end

	local n17 = spilled2.fn47(111111, 999999) + 13409
	spilled2.n18 = spilled2.fn46(1, 1234) * spilled2.fn47(2, 1235) + n6 % 80000
	spilled2.n19 = 10000 + ((1445613873 * ((1445613873 * (spilled2.n13 + n6) % 1627389952 + 23515) % 94716599 + 1) + 23515) % 94716599 + 1) % 100000 - 10000 + 1
	spilled2.tbl17 = { spilled2.n19 + spilled2.fn46(100000, 1000000), spilled2.n19 + spilled2.fn47(100000, 1000000), (spilled2.fn46(100000, 1000000)) }

	if not (not LUARMOR_SkipAntidebugDevMode and not LUARMOR_AllowKeyCheckSkip) then
		flag11 = 218
	end

	if spilled2.flag15 then
		flag11 = 250
	end

	spilled2.n20 = spilled2.tbl14__3[3] + 2274
	spilled2.v28__2 = spilled2.tbl17[1]
	spilled2.n21 = 955 + spilled2.tbl14__3[4]
	spilled2.str3__2 = (((fn44(tbl6[printFunction("", 26309625077686)] .. n17) .. fn44(tbl6[printFunction("", 16740145904870)] .. fn30(9429 + spilled2.num__2) .. fn27(flag11 + spilled2.n18) .. fn25(n17 - 13409))) .. fn44(spilled2.n18 .. tbl6[printFunction("", 17472460177296)]) .. fn44(tbl6[printFunction("", 27987934766545)] .. spilled2.num__2)) .. fn44(spilled2.n20 .. tbl6[printFunction("", 13603650318717)])) .. fn44(tbl6[printFunction("", 32880051812253)] .. spilled2.v28__2) .. fn44(tbl6[printFunction("", 16629547121791)] .. spilled2.n21)
	spilled2.n22 = spilled2.tbl14__3[2] + 13409
	spilled2.str4 = spilled2.str3__2 .. fn44(spilled2.tbl17[3] .. tbl6[printFunction("", 13202058620935)]) .. fn44(tbl6[printFunction("", 15144516859672)] .. spilled2.n22)
	spilled2.n23 = 9429 + spilled2.tbl14__3[1]
	spilled2.str5 = spilled2.str4 .. fn44(spilled2.tbl17[2] .. tbl6[printFunction("", 18783538955349)]) .. fn44(tbl6[printFunction("", 8523622719234)] .. spilled2.n23)
	spilled2.str6 = str

	if spilled2.str6 then
		spilled2.str6 = str
	end

	spilled2.str7 = spilled2.str5 .. fn44(spilled2.str6 or tbl6[printFunction("\15", 2953953905343)])
	spilled2.str8 = fn44(fn31(fn45(3) + 1555) .. tbl6[printFunction("", 3140790684525)], true) .. spilled2.str7
	spilled2.tbl18 = {}
	spilled2.v29 = spilled2.fn47(111111, 999999)
	spilled2.n24 = n6
	getfenv()[spilled2.tbl18] = spilled2.v29
	local list3, tbl19 = fn34(tbl7[tbl6[printFunction("\209\30p\238", 17011810876899)]] .. tbl6[printFunction("V", 25199342148524)] .. v6 .. tbl6[printFunction("\221\209\n=o\17", 1184373376079)] .. tbl7[tbl6[printFunction("p<\196O\205\0158s", 21268253363551)]] .. tbl6[printFunction("c>\6\3F\162+y", 3976187317879)] .. spilled2.str8 .. tbl6[printFunction("\167Q\174", 1858703820483)] .. tbl7[tbl6[printFunction("\15s )\130R\2366K\160\146G\162", 33488882006484)]] .. tbl6[printFunction("\142\229\173", 8988567118003)] .. spilled2.v10, n8 == 9 or n8 == 15)
	n6 = -1
	fn29(spilled.tbl11)

	while n6 == -1 do
	end

	spilled2.flag16 = false

	while spilled2.tbl14__3[2] ~= spilled2.v27__4 do
	end

	spilled2.n25 = 0

	for k, v30 in spilled2.tableIterator(spilled2.tbl16) do
		spilled2.n25 = k

		if k == 2 and v30 ~= toString then
			flag11 = 147
		end

		if k == 8 and v30 ~= print then
			flag11 = 147
		end

		if k == 17 and v30 ~= fn10 then
			flag11 = 147
		end
	end

	if spilled2.n25 ~= spilled2.num__2 % 30 + 1 then
		flag11 = 147
	end

	if flag11 == 147 then
		spilled2.flag16 = true
	end

	if n6 ~= spilled2.n24 then
		spilled2.flag16 = true
		flag11 = 100
	end

	if list3 ~= tbl6[printFunction("\196\205X", 28147927180902)] then
		local num2, tbl20, n26, n27, v30, tbl21
		local done
		local tbl22
		if spilled2.fn14(list3, tbl6[printFunction("\166\222ʞ\1593\166ye\241v\251\148W\162\200<\128\148(ݯ\180\233/p\147\233F襣\136\185\170\1\172\250\235\173k", 1377652802819)]) and l_fastload_enabled then
			l_fastload_enabled(tbl6[printFunction("Ҕ~E\164", 19446057879230)])
			return
		end

		if fn10(list3, 1, 1) == tbl6[printFunction("\138", 5914350458244)] then
			spilled2.v31__3 = tbl6[printFunction("l\24\178\25+\175\tY\29B갖X\23", 28383083816769)]
			local v32

			if string[tbl6[printFunction("\220eg'", 2761748253196)]](list3, tbl6[printFunction("\23GB\147\212y\236\24\167&\219\243@y;\217", 9639274521361)]) then
				spilled2.v31__3 = tbl6[printFunction("LY\1333\11w\134\174FP\194 \4\177,y7\5y", 15260484515716)]
				v32 = fn10(list3, 2, #list3 - 17)
			else
				v32 = fn10(list3, 2, #list3)
			end

			fn28(100, tbl6[printFunction("\244\159\237\201L\217X\239\180\245$\181G?", 30952626417818)], tbl6[printFunction("N=1MT {!\211Z\191R\207'\140\200\253|3\169\178\183\150U\25c", 27278169760572)], Color3[tbl6[printFunction("\189o`", 30263263129112)]](1, 0, 0), tbl6[printFunction("4\226\14\232\14", 13170919157738)])
			fn15(spilled2.v31__3, v32)
			fn24()
		end

		spilled2.tbl23 = tbl19

		if spilled2.tbl23 then
			spilled2.tbl23 = tbl19[tbl6[printFunction("\2\209\252\2074\186vTX\135", 27265284465456)]] or tbl19[tbl6[printFunction("\212/tO\130\27\16ĩ\177", 17419845222239)]]
		end

		spilled2.tbl23 = spilled2.tbl23 or nil
		spilled2.n31 = spilled2.tbl14__3[4] % 256
		tbl22 = { [0] = spilled2.tbl14__3[1] % 256, spilled2.tbl14__3[2] % 256, spilled2.tbl14__3[3] % 256, spilled2.n31 }
		fn23()

		spilled.fn49 = function(num3)
			local n32 = 12345
			local n33 = num3 % 2147483648
			local n34 = 1

			local function fn50(num4, num5)
				local n35 = 1103515245 * n33 + n32
				local n36 = n35 % 99999999 + n34
				n34 += 1
				n33 = n36
				n32 = n35 % 4859 * 99999999 % 5781
				return num4 + n36 % num5 - num4 + 1
			end

			return fn50
		end

		if getfenv()[spilled2.tbl18] ~= spilled2.v29 then
			spilled2.flag16 = true
			flag11 = 100
		end

		spilled2.n32 = 1

		for i = 1, 30 do
			spilled2.str9 = toString({})
			local n33

			if not (toString({}) < spilled2.str9) then
				n33 = spilled2.n32 * 2
			else
				n33 = spilled2.n32 + 1
			end

			spilled2.n32 = n33 % 10000
		end

		num2 = spilled2.n32
		fn45(1, tbl22, 4)
		tbl20 = fn43(list3)
		n26 = tbl20[1] - n17
		n27 = tbl20[4] - spilled2.num__2

		while spilled2.n31 ~= tbl22[3] do
		end

		done = false
		fn36()
		v30 = tbl22[3]

		tbl21 = {
			[0] = tbl22[0],
			[2] = tbl22[1],
			[4] = tbl22[2],
			[6] = v30,
			tbl20[9],
			[3] = tbl20[7],
			[5] = tbl20[2],
			[7] = tbl20[6],
		}

		fn45(1, tbl21, 8)
		spilled.n28 = tbl20[8] - spilled2.tbl17[1]
		spilled.n29 = tbl20[3] - spilled2.tbl17[2]
		spilled.n30 = tbl20[5] - spilled2.tbl17[3]
		spilled2.str9__2 = tbl6[printFunction("", 28654748788798)] .. fn31(spilled2.tbl17[3] + 15236) .. fn30(spilled2.tbl17[1] + 31) .. fn27(spilled2.tbl17[2] + 9680)

		if tbl20[11] == spilled2.str9__2 and ({ [spilled2.str9__2] = true })[tbl20[11]] then
			flag2 = true
			done = true
		end

		if not done then
			spilled2.str10 = tbl6[printFunction("", 6334196324107)] .. fn25(spilled2.tbl17[3] + 15236) .. fn27(spilled2.tbl17[1] + 69) .. fn30(spilled2.tbl17[2] + 9680)

			if tbl20[11] == spilled2.str10 and ({ [spilled2.str10] = true })[tbl20[11]] then
				flag2 = true
			end
		end

		local n33

		if flag2 then
			spilled2.v31__4 = tbl20[14]

			if spilled2.v31__4 then
				spilled2.v31__4 = tbl20[14]
			end

			if toNumber(spilled2.v31__4 or tbl6[printFunction("\230v", 11362682743126)]) == -1 then
			end

			spilled2.v32__3 = tbl20[15]

			if spilled2.v32__3 then
				spilled2.v32__3 = tbl20[15]
			end

			toNumber(spilled2.v32__3 or tbl6[printFunction("\8", 1527981245839)])
		end

		n6 = -1
		fn29()

		if n6 == -1 then
			flag11 = 250
			n6 = 100
		end

		n33 = n7 + spilled2.fn46(111111, 999999) + spilled2.fn47(1234, 5678) + n6 % 99915 + num2
		spilled2.tbl17[4] = n7 + n6 % 9951
		spilled2.fn46(100000, 1000000 + n6 % 1000)
		spilled2.tbl17[5] = n6 % 8005 + num2 + spilled2.fn47(100000, 1000000 + n6 % 5000)
		spilled2.tbl17[6] = spilled2.fn46(100000, 1000000)
		fn45(2)
		spilled.num3 = tbl20[10]
		spilled2.v31 = spilled2.tbl17[6]
		spilled2.str11 = fn44(tbl6[printFunction("", 11551667071494)] .. fn27(tbl20[13] + 13019) .. fn31(n33 + flag11) .. fn30(tbl20[10] + spilled2.num__2)) .. fn44(spilled2.tbl17[5] .. tbl6[printFunction("", 33512505047530)]) .. fn44(tbl6[printFunction("", 24280191096916)] .. n33) .. fn44(tbl6[printFunction("", 281328943366)] .. spilled2.v31) .. fn44(spilled2.tbl17[4] .. tbl6[printFunction("", 30946183770260)])
		spilled.str10 = fn44(fn27(fn45(3) + 1555) .. tbl6[printFunction("", 1284234413228)], true) .. spilled2.str11
		spilled2.v32 = tbl20[12]
		spilled2.response = game:HttpGet(tbl7[tbl6[printFunction("\204=\165,", 285624041738)]] .. tbl6[printFunction("\215", 34962100748080)] .. v6 .. tbl6[printFunction("\180T}\144E`\233N0\18\159\197", 5342028600175)] .. spilled2.v32 .. tbl6[printFunction("l4\190", 13551035363660)] .. spilled.str10)

		while v30 ~= tbl21[6] do
		end

		if spilled2.response ~= tbl6[printFunction("-\n+", 31841711780822)] then
			if fn10(spilled2.response, 1, 1) == tbl6[printFunction("\231", 5502021014532)] then
				game:GetService(tbl6[printFunction("<\165\18]\1795\142", 2067016091525)])[tbl6[printFunction("\135\2218q\250\240\249wOź", 21595754614416)]]:Kick(spilled2.response)
				fn24()
			end

			spilled2.tbl24 = fn43(spilled2.response)
			local n34 = 1
			local fn50 = spilled.fn49(1 + spilled2.fn46(100, 1000 + num2) + spilled2.fn47(500, 5000 + num2) + n7 % 10000)
			spilled2.flag17 = false
			spilled2.flag18 = false
			local flag19 = false
			local n35 = 0

			for i = 1, 3 do
				spilled2.v33__2 = spilled2.tbl24[3]
				spilled2.v34 = fn27(spilled2.tbl17[5] + 13409)
				spilled2.num4 = spilled2.tbl17[4]
				spilled2.flag20 = spilled2.flag18

				if spilled2.flag20 then
					spilled2.flag20 = tbl6[printFunction("\177", 34008588909496)]
				end

				spilled2.str12 = spilled2.v34 .. fn27(spilled2.num4 + fn41(spilled2.flag20 or game[tbl6[printFunction("\5fw\137\244", 33146347911317)]])) .. fn27(spilled2.tbl17[6] + spilled2.tbl17[2])

				if spilled2.v33__2 == spilled2.str12 and ({ [spilled2.str12] = true })[spilled2.v33__2] then
					spilled2.flag17 = true
					flag3 = true
					spilled2.flag21 = spilled2.tbl24[8]

					if spilled2.flag21 then
						spilled2.flag21 = spilled2.tbl24[8] ~= tbl6[printFunction("C", 5343102374768)]

						if spilled2.flag21 then
							spilled2.flag21 = spilled2.tbl24[8]
						end
					end

					spilled2.flag21 = spilled2.flag21 or tbl6[printFunction("x\138\221<\173~N", 31676350493500)]
					spilled2.v35__2 = spilled2.tbl24[9]

					if spilled2.v35__2 then
						spilled2.v35__2 = spilled2.tbl24[9]
					end

					spilled2.v35__2 = spilled2.v35__2 or tbl6[printFunction("\190;h\148\252\0\245", 23283728274612)]
					local n39
					spilled.v = spilled2.tbl24[6]
					spilled.v2 = spilled2.tbl24[2]
					spilled.v3 = spilled2.tbl24[4]
					local n40 = spilled2.tbl24[1] - spilled2.tbl17[4]
					spilled.n36 = spilled2.tbl24[7] - spilled2.tbl17[5]
					spilled.n37 = spilled2.tbl24[5] - spilled2.tbl17[6]
					local n41 = spilled.n28
					spilled.n38 = spilled.n29
					n39 = spilled.n30

					local function fn51(num5)
						if not flag19 and not (n35 < fn12() - 8) then
							n34 = (n34 + num5 % 66) % 6644
							return n41 * num5 % n40 + num5 * 3
						end

						while true do
						end
					end

					local function fn52(num5)
						if not flag19 and not (n35 < fn12() - 8) then
							n34 = (n34 + num5 % 50) % 5891
							return spilled.n38 * num5 % 10000 + num5 * spilled.n36 % 4
						end

						while true do
						end
					end

					local function fn53(num5)
						if not flag19 and not (n35 < fn12() - 8) then
							n34 = (n34 + num5 % 35) % 6711
							return (num5 + spilled.n37) % 100 * num5 % (n39 % 100 + 1)
						end

						while true do
						end
					end

					break
				end

				if i ~= 3 then
					spilled2.flag18 = true
				end
			end

			if spilled2.flag17 then
				if not spilled2.flag16 then
					while not flag14 do
						v7:Wait()
					end

					spilled.flag8 = true
					local flag20 = false
					local flag21 = false
					local n36 = 0
					local seconds = 0
					local printFunction3 = 0
					local printFunction4 = false
					local n37 = 0
					local n38 = 0
					local v33 = tbl20[12]

					fn11(function()
						flag21 = true

						while not flag10 do
							local printFunction5 = 1000
							local num4 = fn50(printFunction5, n34 + 10000)
							printFunction5 = n34
							local n39 = fn50(1000, n34 + 10000) + n34
							n37 = num4 + printFunction5
							n38 = n39
							printFunction5 = 2
							fn45(printFunction5)
							printFunction5 = n38
							printFunction5 ..= tbl6[printFunction("", 15363566876644)]
							local v34 = fn44(printFunction5)
							printFunction5 = fn44
							printFunction5 = printFunction5(fn31(n38 + spilled.num3) .. tbl6[printFunction("", 6862493423863)] .. fn30(n37 + n17))
							printFunction5 ..= fn44(n37 .. tbl6[printFunction("", 13612240515461)])
							local str12 = v34 .. printFunction5
							printFunction5 = printFunction
							printFunction5 = printFunction5("", 26792823644536)
							printFunction5 = tbl6[printFunction5]
							local v35 = v6
							local str13 = tbl7[tbl6[printFunction("\251k\3\137", 8239072452089)]] .. tbl6[printFunction("\243", 6554320115672)] .. v35 .. tbl6[printFunction("\1716y\6\132\215\1\133#\18\21'\12\146H\155\195\17", 8461343792840)] .. str12 .. tbl6[printFunction("\224\212\238", 27556277380159)] .. v33

							local ok2, result2 = protectedCall(function()
								fn13(tbl6[printFunction("@", 8025391308082)] .. fn12() .. tbl6[printFunction("\198\5\158\149\150H\31\14\31\12\163}g\158\31H\4\5\208[", 21377778372037)] .. toString(flag7) .. tbl6[printFunction("\229\215", 957806936956)])

								if flag7 ~= false then
									printFunction5 = flag7:request({ [tbl6[printFunction("E\143\147", 17306025115381)]] = str13 })
								else
									printFunction5 = fn34(str13)
								end

								fn13(tbl6[printFunction("\136", 8205785439706)] .. fn12() .. tbl6[printFunction("\20N\188+\204\18\227\131`OM\249P=\163n\206\2432", 6507074033580)])

								if printFunction5 and #printFunction5 > 3 then
									if printFunction5 == tbl6[printFunction(",.[\"@+o>\223", 19626452010854)] then
										flag19 = true
										flag2 = false
										flag3 = false
										n27 = 1
										n26 = 2
										game:GetService(tbl6[printFunction("K\26\21\0193\18\164", 34803182108316)])[tbl6[printFunction("\210\201\222Q\159{D\181\180\253d", 29684498623485)]]:Kick(tbl6[printFunction("\3\174d\163\173\15\196\248\n\148\211g\189\226M\252,\146?T\145^m\161\29J\31mM\158n\1\176D\232\133\t\2291r*\138W\145\0190\29\152I\176\177\147X^3\153O۴", 33049708197947)])
										fn24()
									end

									if printFunction5 ~= tbl6[printFunction("Ɖ\162J", 30249304059403)] then
										printFunction5 = fn43(printFunction5)[1]

										if printFunction5 ~= fn27(n37 * n38 % 100000 + n33 + 9429) .. tbl6[printFunction("", 28489387501476)] then
											if printFunction5 ~= fn25(n37 * n38 % 100000 + n33 + 9429 + 4919) .. tbl6[printFunction("", 15233640150891)] then
												flag19 = true
												flag2 = false
												flag3 = false
												n27 = 1
												n26 = 2
												game:GetService(tbl6[printFunction("\197>x\169\18fL", 29485850323780)])[tbl6[printFunction("\172\15\203V*\147lM\179R\26", 24838553885276)]]:Kick(tbl6[printFunction("\174\191bRRQ*\193ع'\25\154\n\158j\6\129\242\184\187\21\21D\245\225tL\179\160(", 22159486275741)] .. seconds)
											else
												printFunction4 = true
												flag20 = true
												flag10 = true

												protectedCall(function()
													flag7:close()
												end)
											end
										else
											seconds += 1
											printFunction4 = true
											flag20 = true
										end
									else
										flag19 = true
										flag2 = false
										flag3 = false
										n27 = 1
										n26 = 2
										writefile(tbl6[printFunction("\231\151|(\168\248]\170\254\215\233V\231k\136M\172\129\168", 14824532030958)], tbl6[printFunction("s25z\154\234a\131\145", 15250820544379)])

										while true do
										end
									end
								end
							end)

							fn6(20)
						end
					end)

					while not flag21 do
						v7:Wait()
					end

					flag21 = false

					fn11(function()
						flag21 = true
						local n39 = 200

						while true do
							n39 += 1
							local seconds2

							if flag10 then
								n35 = fn12()
								fn6(0.18)
								if n35 ~= fn12() then
									continue
								end
								flag19 = true
								flag2 = false
								flag3 = false
								n27 = 1
								n26 = 2
								seconds2 = seconds
								writefile(tbl6[printFunction("\221aK\192\216\12q\174n\167\"\232\6\199\17:\166y\t=)", 26022927261355)], tbl6[printFunction("\206\224\168?\226v\231\19\29", 709765005973)] .. seconds2 .. tbl6[printFunction("\169d\175m", 10312531191172)] .. toString(flag7))
							else
								if n39 >= 250 then
									n39 = 0

									if printFunction4 then
										n36 += 1

										if not (n36 > 4) then
											printFunction4 = false
											n35 = fn12()
											fn6(0.18)
											if n35 ~= fn12() then
												continue
											end
											flag19 = true
											flag2 = false
											flag3 = false
											n27 = 1
											n26 = 2
											seconds2 = seconds
											writefile(tbl6[printFunction("\221aK\192\216\12q\174n\167\"\232\6\199\17:\166y\t=)", 26022927261355)], tbl6[printFunction("\206\224\168?\226v\231\19\29", 709765005973)] .. seconds2 .. tbl6[printFunction("\169d\175m", 10312531191172)] .. toString(flag7))
											continue
										end

										n36 = 0

										if printFunction3 < 10 then
											printFunction3 += 1
											printFunction4 = false
											n35 = fn12()
											fn6(0.18)
											if n35 ~= fn12() then
												continue
											end
											flag19 = true
											flag2 = false
											flag3 = false
											n27 = 1
											n26 = 2
											seconds2 = seconds
											writefile(tbl6[printFunction("\221aK\192\216\12q\174n\167\"\232\6\199\17:\166y\t=)", 26022927261355)], tbl6[printFunction("\206\224\168?\226v\231\19\29", 709765005973)] .. seconds2 .. tbl6[printFunction("\169d\175m", 10312531191172)] .. toString(flag7))
											continue
										end

										printFunction4 = false
										n35 = fn12()
										fn6(0.18)
										if n35 ~= fn12() then
											continue
										end
										flag19 = true
										flag2 = false
										flag3 = false
										n27 = 1
										n26 = 2
										seconds2 = seconds
										writefile(tbl6[printFunction("\221aK\192\216\12q\174n\167\"\232\6\199\17:\166y\t=)", 26022927261355)], tbl6[printFunction("\206\224\168?\226v\231\19\29", 709765005973)] .. seconds2 .. tbl6[printFunction("\169d\175m", 10312531191172)] .. toString(flag7))
										continue
									end

									printFunction3 -= 1

									if not (printFunction3 <= 0) then
										printFunction4 = false
										n35 = fn12()
										fn6(0.18)
										if n35 ~= fn12() then
											continue
										end
										flag19 = true
										flag2 = false
										flag3 = false
										n27 = 1
										n26 = 2
										seconds2 = seconds
										writefile(tbl6[printFunction("\221aK\192\216\12q\174n\167\"\232\6\199\17:\166y\t=)", 26022927261355)], tbl6[printFunction("\206\224\168?\226v\231\19\29", 709765005973)] .. seconds2 .. tbl6[printFunction("\169d\175m", 10312531191172)] .. toString(flag7))
										continue
									end

									flag19 = true
									flag2 = false
									flag3 = false
									n27 = 1
									n26 = 2
									local seconds3 = seconds
									writefile(tbl6[printFunction("\rq\227Ŗ\196C\12d5\169P\130\23\225R%\162/\160\157", 15647043369196)], tbl6[printFunction("\226\254\178K\216\255Z+Z", 8167129554358)] .. seconds3 .. tbl6[printFunction("\250\193X\28", 24571184011619)] .. toString(flag7))
									printFunction4 = false
									n35 = fn12()
									fn6(0.18)
									if n35 ~= fn12() then
										continue
									end
									flag19 = true
									flag2 = false
									flag3 = false
									n27 = 1
									n26 = 2
									seconds2 = seconds
									writefile(tbl6[printFunction("\221aK\192\216\12q\174n\167\"\232\6\199\17:\166y\t=)", 26022927261355)], tbl6[printFunction("\206\224\168?\226v\231\19\29", 709765005973)] .. seconds2 .. tbl6[printFunction("\169d\175m", 10312531191172)] .. toString(flag7))
									continue
								end

								n35 = fn12()
								fn6(0.18)
								if n35 ~= fn12() then
									continue
								end
								flag19 = true
								flag2 = false
								flag3 = false
								n27 = 1
								n26 = 2
								seconds2 = seconds
								writefile(tbl6[printFunction("\221aK\192\216\12q\174n\167\"\232\6\199\17:\166y\t=)", 26022927261355)], tbl6[printFunction("\206\224\168?\226v\231\19\29", 709765005973)] .. seconds2 .. tbl6[printFunction("\169d\175m", 10312531191172)] .. toString(flag7))
							end
						end
					end)

					n36 = fn28
					seconds = 95
					printFunction3 = printFunction
					printFunction4 = "\132"
					n37 = 22787644412646
					printFunction3 = printFunction3(printFunction4, n37)
					printFunction3 = tbl6[printFunction3]
					printFunction4 = printFunction
					n37 = "\"\140\144$Il~ٳz\219Z\206:\t"
					n38 = 447764005281
					printFunction4 = printFunction4(n37, n38)
					printFunction4 = tbl6[printFunction4]
					n36(seconds, printFunction3, printFunction4)

					while true do
						if not flag21 then
							n36 = fn6
							n36()
							continue
						end

						if not flag20 then
							n36 = fn6
							n36()
							continue
						end

						break
					end

					n36 = fn28
					seconds = 100
					printFunction3 = printFunction
					printFunction4 = "^\156\160\174\193/5\1494\0U\206\225\165}"
					n37 = 10029054698620
					printFunction3 = printFunction3(printFunction4, n37)
					printFunction3 = tbl6[printFunction3]
					printFunction4 = printFunction
					n37 = "[Q7ð=\11x\218~\1302}\200\234/m\228.\159"
					n38 = 31806277219253
					printFunction4 = printFunction4(n37, n38)
					printFunction4 = tbl6[printFunction4]
					n37 = fn12
					n37 = n37()
					n37 -= flag
					n38 = printFunction
					n38 = n38("\252", 21953321553885)
					n38 = tbl6[n38]
					n37 ..= n38
					printFunction4 ..= n37
					n37 = Color3
					n38 = printFunction
					n38 = n38("wܽ", 20447889574499)
					n38 = tbl6[n38]
					n37 = n37[n38]
					n38 = 0
					n37 = n37(n38, 1, 0)
					n38 = printFunction
					n38 = n38("\211\225ף", 11135042529410)
					n38 = tbl6[n38]
					n36(seconds, printFunction3, printFunction4, n37, n38)
					printFunction = print
					tbl6 = spilled.v
					printFunction(tbl6)
					printFunction = 42
					tbl6 = spilled.v2
					printFunction2 = printFunction
					print(tbl6, "x =", printFunction2)

					for i = 1, 3 do
						print(spilled.v3, i)
					end

					return "Sample complete"
				end

				while true do
				end
			else
				while true do
				end
			end
		else
			while true do
			end
		end
	else
		while true do
		end
	end
end

n9 = 21845944094585
spilled2.v27__2 = tbl6[printFunction("n\218\192\176\129w\151\190\193\1756", n9)]
n9 = "-\209 \r\161\128\30\181)\162\169\194\240\156\19Ȣs\0212\188p\207(\188\240\176\157\230\2\142\167\11\226\159&\233"
spilled2.v28 = tbl6[printFunction(n9, 10693721171687)]
n9 = toString
n9 = n9(n11)
spilled2.str3 = spilled2.v28 .. n9
n9 = Color3
n9 = n9[tbl6[printFunction("\211\207k", 18772801209419)]]
n9 = n9(1, 0, 0)
fn28(100, spilled2.v27__2, spilled2.str3, n9, tbl6[printFunction(" `\4\162\157", 18561267614598)])
