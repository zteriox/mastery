--!strict
-- A camera move <-> the ModuleScript that plays it in the game: CameraShot's source with the move written in it.

local CameraFile = {}

local MARK = "local DATA: any = nil --@data"

-- shot: { fps, length, part, keys } as Blender sends it (camera_send.py).
function CameraFile.write(player: string, shot: any): string
	local lines = {}
	for _, key in ipairs(shot.keys) do
		assert(#key == 10, "that camera move is not whole")
		local numbers = {}
		for i, number in ipairs(key) do
			numbers[i] = string.format("%.7g", number)
		end
		table.insert(lines, "\t{" .. table.concat(numbers, ",") .. "},")
	end
	local data = string.format("local DATA: any = { length = %.7g, part = %q, keys = {\n%s\n} }", shot.length, tostring(shot.part),
		table.concat(lines, "\n"))
	local from, to = string.find(player, MARK, 1, true)
	assert(from and to, "the player script has no place for the move")
	return string.sub(player, 1, from - 1) .. data .. string.sub(player, to + 1)
end

-- The move in a script write() made; an error when it is some other script.
function CameraFile.read(source: string): any
	local length, part, body = string.match(source, 'local DATA: any = { length = (%S+), part = "([^"]*)", keys = {\n(.-)\n} }')
	assert(length and body, "not a camera move")
	local keys = {}
	for line in string.gmatch(body, "{([^}]+)}") do
		local key = {}
		for number in string.gmatch(line, "[^,]+") do
			table.insert(key, tonumber(number))
		end
		table.insert(keys, key)
	end
	return { length = tonumber(length), part = part, keys = keys }
end

return CameraFile
