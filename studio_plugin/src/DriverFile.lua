--!strict
-- A Driver, from Blender (driver_send.py) or made here (DriverMake.lua) -> the ModuleScript that runs it: LiveDriver's source with its formulas in it.

local DriverFile = {}

local MARK = "local DATA: any = nil --@data"

local function formula(text: any): string
	assert(type(text) == "string" and #text < 2000 and not string.find(text, "[^%w%.%+%-%*/%(%), ]"), "that driver has a formula this can't read")
	for word in string.gmatch(text, "%a[%w]*") do
		assert(#word <= 2 or word == "frame" or word == "sin" or word == "cos" or word == "tan" or word == "clamp" or word == "smoothstep",
			"that driver uses " .. word .. ", which this doesn't know")
	end
	return (string.gsub(text, "%-%-", "- -")) -- (two in a row would start a comment)
end

local function numbers(list: { number }): string
	local out = {}
	for i, number in ipairs(list) do
		out[i] = string.format("%.6g", number)
	end
	return table.concat(out, ", ")
end

function DriverFile.write(player: string, driver: any): string
	local words = {}
	for i, word in ipairs(driver.words) do
		words[i] = formula(word)
	end
	local asks = table.concat({ "frame", "s", "h", table.unpack(words) }, ", ")
	local lines = { "local DATA: any = {",
		string.format("\tname = %q, fps = %.6g, step = %.6g, stud = %.6g, moves = %s,", driver.name, driver.fps, driver.step, driver.stud, tostring(driver.moves == true)),
		string.format("\treach = { { %s }, { %s } },", numbers(driver.reach[1]), numbers(driver.reach[2])),
		"\twords = {" .. (if #words > 0 then ' "' .. table.concat(words, '", "') .. '" ' else "") .. "},", "\tsettings = {" }
	for _, word in ipairs(driver.words) do
		table.insert(lines, string.format("\t\t%s = { %q, %.6g },", word, driver.settings[word][1], driver.settings[word][2]))
	end
	table.insert(lines, "\t},\n\tpieces = {")
	for _, piece in ipairs(driver.pieces) do
		table.insert(lines, string.format("\t\t{ name = %q, part = %s, stands = CFrame.new(%s), pose = function(%s)", piece.name,
			tostring(piece.part == true), numbers(piece.stands), asks))
		for _, first in ipairs(piece.first) do
			table.insert(lines, string.format("\t\t\tlocal %s = %s", formula(first[1]), formula(first[2])))
		end
		local channels = {}
		for i = 1, 7 do
			channels[i] = formula(piece.channels[i])
		end
		table.insert(lines, "\t\t\treturn " .. table.concat(channels, ", ") .. "\n\t\tend },")
	end
	table.insert(lines, "\t},\n}")
	local from, to = string.find(player, MARK, 1, true)
	assert(from and to, "the script has no place for the driver")
	return string.sub(player, 1, from - 1) .. table.concat(lines, "\n") .. string.sub(player, to + 1)
end

-- The driver as its script has it, with its formulas to call: to show it here without starting the script.
function DriverFile.read(player: string, driver: any): any
	local module = Instance.new("ModuleScript")
	local source = DriverFile.write(player, driver)
	local from = string.find(source, "local sin, cos", 1, true) :: number
	local to = string.find(source, "local LiveDriver = {}", from, true) :: number
	module.Source = string.sub(source, from, to - 1) .. "\nreturn DATA"
	return (require :: any)(module)
end

return DriverFile
