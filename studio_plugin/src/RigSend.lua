--!strict
-- The meshes and images of a rig that Roblox won't give Blender, read here and handed over.
-- Blender asks Roblox without an account, and most newer uploads are refused that way, your own too. Studio is signed in:
-- it opens what is yours or shared with you, and nothing else. Blender's side: rig_kit/roblox/rig/studio_pieces.py

local AssetService = game:GetService("AssetService")
local ContentProvider = game:GetService("ContentProvider")
local Selection = game:GetService("Selection")

local Split = require(script.Parent.Split)

local RigSend = {}

local MAGIC = "MPC1"

-- A mesh as bytes, a corner for each place where the position, normal, texture spot or colour differs. Errors when Roblox won't open it.
function RigSend.mesh(id: string): string
	local editable = (AssetService :: any):CreateEditableMeshAsync(Content.fromUri(id))
	if not editable then
		error("Roblox didn't open " .. id, 0)
	end
	local corners: { { any } }, faces: { number } = {}, {}
	local known: { [any]: { [any]: { [any]: { [any]: number } } } } = {}
	local function under(at: any, key: any): any
		local found = at[key]
		if not found then
			found = {}
			at[key] = found
		end
		return found
	end
	for index, face in ipairs(editable:GetFaces()) do
		local ps, ns, us, cs = editable:GetFaceVertices(face), editable:GetFaceNormals(face), editable:GetFaceUVs(face), editable:GetFaceColors(face)
		if #ps == 3 then
			for i = 1, 3 do
				local p, n, u, c = ps[i], ns[i] or 0, us[i] or 0, cs[i] or 0
				local last = under(under(under(known, p), n), u)
				local corner = last[c]
				if not corner then
					corner = #corners
					last[c] = corner
					table.insert(corners, { p, n, u, c })
				end
				table.insert(faces, corner)
			end
		end
		if index % 8000 == 0 then
			task.wait()
		end
	end
	local bones = editable:GetBones()
	local boneAt: { [any]: number }, names, nameBytes = {}, {}, 0
	for index, bone in ipairs(bones) do
		boneAt[bone], names[index] = index - 1, editable:GetBoneName(bone)
		nameBytes += #names[index]
	end
	local count = #corners
	local out = buffer.create(16 + count * (36 + if #bones > 0 then 24 else 0) + #faces * 4 + #bones * 52 + nameBytes)
	buffer.writestring(out, 0, MAGIC)
	buffer.writeu32(out, 4, count)
	buffer.writeu32(out, 8, #faces // 3)
	buffer.writeu32(out, 12, #bones)
	local atNormal, atUV, atColor = 16 + count * 12, 16 + count * 24, 16 + count * 32
	local atFace = atColor + count * 4
	local atBone = atFace + #faces * 4
	local atWeight = atBone + count * 8
	local function vector(at: number, v: Vector3)
		buffer.writef32(out, at, v.X)
		buffer.writef32(out, at + 4, v.Y)
		buffer.writef32(out, at + 8, v.Z)
	end
	for index, corner in ipairs(corners) do
		local i = index - 1
		vector(16 + i * 12, editable:GetPosition(corner[1]))
		vector(atNormal + i * 12, if corner[2] ~= 0 then editable:GetNormal(corner[2]) or Vector3.yAxis else Vector3.yAxis)
		local uv = if corner[3] ~= 0 then editable:GetUV(corner[3]) or Vector2.zero else Vector2.zero
		buffer.writef32(out, atUV + i * 8, uv.X)
		buffer.writef32(out, atUV + i * 8 + 4, uv.Y)
		local color = if corner[4] ~= 0 then editable:GetColor(corner[4]) or Color3.new(1, 1, 1) else Color3.new(1, 1, 1)
		local alpha = if corner[4] ~= 0 then editable:GetColorAlpha(corner[4]) or 1 else 1
		for channel, value in ipairs({ color.R, color.G, color.B, alpha }) do
			buffer.writeu8(out, atColor + i * 4 + channel - 1, math.clamp(math.round(value * 255), 0, 255))
		end
		if #bones > 0 then
			local which, much = editable:GetVertexBones(corner[1]), editable:GetVertexBoneWeights(corner[1])
			for slot = 1, 4 do -- a slot not used stays 0
				local bone = which[slot] and boneAt[which[slot]]
				if bone then
					buffer.writeu16(out, atBone + i * 8 + (slot - 1) * 2, bone)
					buffer.writef32(out, atWeight + i * 16 + (slot - 1) * 4, much[slot] or 0)
				end
			end
		end
		if index % 8000 == 0 then
			task.wait()
		end
	end
	for i, corner in ipairs(faces) do
		buffer.writeu32(out, atFace + (i - 1) * 4, corner)
	end
	local at = atWeight + count * 16
	for index, bone in ipairs(bones) do
		buffer.writeu16(out, at, #names[index])
		buffer.writei16(out, at + 2, boneAt[editable:GetBoneParent(bone)] or -1)
		buffer.writestring(out, at + 4, names[index])
		at += 4 + #names[index]
		for i, number in ipairs({ editable:GetBoneCFrame(bone):GetComponents() }) do
			buffer.writef32(out, at + (i - 1) * 4, number)
		end
		at += 48
	end
	editable:Destroy()
	return buffer.tostring(out)
end

-- An image as bytes, red, green, blue and alpha of each pixel. Errors when Roblox won't open it.
function RigSend.image(id: string): string
	local editable = (AssetService :: any):CreateEditableImageAsync(Content.fromUri(id))
	if not editable then
		error("Roblox didn't open " .. id, 0)
	end
	local size = editable.Size
	local pixels = editable:ReadPixelsBuffer(Vector2.zero, size)
	editable:Destroy()
	local out = buffer.create(12 + buffer.len(pixels))
	buffer.writestring(out, 0, MAGIC)
	buffer.writeu32(out, 4, size.X)
	buffer.writeu32(out, 8, size.Y)
	buffer.copy(out, 12, pixels)
	return buffer.tostring(out)
end

-- The number of an asset, however its address is written
local function numberOf(id: string): string
	return string.match(id, "%d+") or id
end

-- Hand Blender what it can't get of a rig (its .rbxm bytes). One that can't be read or sent is left out: Blender puts a
-- block there. progress: told before each one. -> how many it took, and why not the others: { [asset number]: reason }
-- (under "all" when Blender didn't say what it misses)
function RigSend.send(conn: any, bytes: string, progress: ((number, number) -> ())?): (number, { [string]: string })
	local problems: { [string]: string } = {}
	local missing, silent = conn:missing(bytes)
	if not missing then
		problems.all = "Blender didn't say what it needs (" .. tostring(silent) .. ")"
		return 0, problems
	end
	local jobs = {}
	for _, id in ipairs(missing.meshes) do
		table.insert(jobs, { "mesh", id })
	end
	for _, id in ipairs(missing.images) do
		table.insert(jobs, { "image", id })
	end
	local took = 0
	for index, job in ipairs(jobs) do
		if progress then
			progress(index, #jobs)
		end
		local ok, piece = pcall(if job[1] == "mesh" then RigSend.mesh else RigSend.image, job[2])
		local sent, problem = false, tostring(piece)
		if ok then
			sent, problem = conn:sendPiece(job[1], job[2], piece)
		end
		if sent then
			took += 1
		else
			problems[numberOf(job[2])] = tostring(problem)
			-- somebody else's picture that Blender has the small one of is no trouble: picturesNote says it
			local fine = job[1] == "image" and string.find(tostring(problem), "permission") and table.find(missing.small or {}, job[2])
			if not fine then
				warn(string.format("Mastery: the %s %s didn't go to Blender: %s", job[1], job[2], tostring(problem)))
			end
		end
	end
	return took, problems
end

-- What to say about the parts Blender has as blocks: which, why (send's problems), and what helps. "" when there are none
function RigSend.lockedNote(result: any, problems: { [string]: string }?): string
	local locked = result.locked
	if type(locked) ~= "table" or (locked[1] and not locked[1].key) then -- an older Mastery: it only counts them, or has no keys
		return if (tonumber(result.boxes) or 0) > 0
			then string.format(" Some parts (%d) came as boxes, because Blender still runs an older Mastery. Update it there, restart Blender, then send the rig again.", result.boxes)
			else ""
	elseif #locked == 0 then
		return ""
	end
	local names, owners = {}, {}
	local asked: { [string]: boolean } = {}
	local hidden, other = 0, problems and problems.all
	for index, part in ipairs(locked) do
		if index <= 3 then
			table.insert(names, part.name)
		end
		if part.hidden then
			hidden += 1
		end
		local why = problems and problems[numberOf(part.mesh)]
		if why and not string.find(why, "permission") then -- not about whose it is
			other = other or why
		elseif not asked[part.mesh] and #owners < 2 then
			asked[part.mesh] = true
			local owner = Split.ownerOf(part.mesh)
			if owner and not table.find(owners, owner) then
				table.insert(owners, owner)
			end
		end
	end
	local which = table.concat(names, ", ") .. (if #locked > 3 then string.format(" and %d more", #locked - 3) else "")
	local kind = if hidden == 0 then "" elseif hidden == #locked then "hidden " else "(partly hidden) "
	local came = which .. (if #locked == 1 then " came as a " .. kind .. "block: " else " came as " .. kind .. "blocks: ")
	if result.online == false then
		return " " .. came .. "turn on Allow Online Access in Blender (Preferences, System) and send it again, or press Get missing parts."
	elseif other then
		return " " .. came .. "Studio couldn't hand it over (" .. string.sub(other, 1, 160) .. "). Press Get missing parts."
	end
	return " " .. came .. (if #owners > 0 then "uploaded by " .. table.concat(owners, " and ") .. ", and " else "")
		.. "Roblox won't open the mesh for you. Press Get missing parts."
end

-- What to say about clothes and textures that didn't come in full. "" when they all did, or Blender is an older Mastery
function RigSend.picturesNote(result: any): string
	local left = result.pictures
	if type(left) ~= "table" then
		return ""
	end
	local function count(many: number): string
		return if many == 1 then "1 picture (clothes, textures)" else many .. " pictures (clothes, textures)"
	end
	if left.none > 0 and result.online == false then
		return " " .. count(left.none) .. " didn't come: turn on Allow Online Access in Blender (Preferences, System) and send it again."
	end
	return (if left.none > 0 then " " .. count(left.none) .. " didn't come: Roblox gives them only to who uploaded them." else "")
		.. (if left.small > 0 then " " .. count(left.small) .. " came as Roblox's smaller preview, because somebody else uploaded them." else "")
end

-- The same parts through Studio's own Export Selection, which writes an .obj with their textures. Blender's side:
-- rig_kit/missing_parts.py. What Studio won't export stays a block; nothing here gets round that.

local EXPORT = "MasteryMissingParts"
local fetching = 0 -- bumps, so an earlier fetch stops

local function meshOf(part: BasePart): (string, string)
	local special = part:FindFirstChildWhichIsA("SpecialMesh")
	if special and special.MeshId ~= "" then
		return special.MeshId, special.TextureId
	elseif part:IsA("MeshPart") then
		return part.MeshId, part.TextureID
	end
	return "", ""
end

-- Copies of the parts Blender misses, each at the middle of the world, named after its block and with a colour of its
-- own: Studio gives parts of one colour the texture of the first. Nearly see-through: Studio leaves out what can't be
-- seen at all, and writes no mesh that isn't in the Workspace.
function RigSend.copies(model: Model, locked: { any }): (Folder, number)
	local folder = Instance.new("Folder")
	folder.Name = EXPORT
	folder.Archivable = false -- never saved with the place
	local made: { [string]: boolean }, colours: { [string]: boolean }, count = {}, {}, 0
	local parts = {}
	for _, part in ipairs(model:GetDescendants()) do
		if part:IsA("BasePart") then
			local mesh, texture = meshOf(part)
			if mesh ~= "" then
				local name = if part.Parent and part.Parent:IsA("Accessory") then part.Parent.Name else part.Name
				table.insert(parts, { part = part, name = name, mesh = numberOf(mesh), texture = numberOf(texture) })
			end
		end
	end
	for _, want in ipairs(locked) do
		for _, have in ipairs(parts) do
			if want.key and not made[want.key] and have.name == want.name and have.mesh == numberOf(want.mesh)
				and have.texture == numberOf(want.texture or "") then
				made[want.key] = true
				local copy = have.part:Clone()
				for _, child in ipairs(copy:GetChildren()) do
					if not (child:IsA("SpecialMesh") or child:IsA("SurfaceAppearance")) then
						child:Destroy()
					end
				end
				copy.Name = "Mastery" .. want.key .. "x"
				copy.CFrame = CFrame.identity
				copy.Anchored, copy.CanCollide, copy.CanQuery, copy.CanTouch = true, false, false, false
				copy.Transparency, copy.LocalTransparencyModifier = 0, 0.98
				local r, g, b = math.round(copy.Color.R * 255), math.round(copy.Color.G * 255), math.round(copy.Color.B * 255)
				local step = if b > 127 then -1 else 1
				while colours[r .. " " .. g .. " " .. b] do
					b += step
				end
				colours[r .. " " .. g .. " " .. b] = true
				copy.Color = Color3.fromRGB(r, g, b)
				copy.Parent = folder
				count += 1
			end
		end
	end
	return folder, count
end

-- Export them and wait for Blender to have them. say: the dock's line. -> did they come?
function RigSend.fetch(conn: any, model: Model, locked: { any }, say: (string, boolean?) -> ()): boolean
	fetching += 1
	local mine = fetching
	if not conn:partsWatch() then
		say("Blender can't take them: it is closed, or still runs an older Mastery. Update it there, restart Blender, then send the rig again.", true)
		return false
	end
	local folder, count = RigSend.copies(model, locked)
	if count == 0 then
		folder:Destroy()
		say("Those parts aren't on " .. model.Name .. " any more. Send the rig again.", true)
		return false
	end
	local old = workspace:FindFirstChild(EXPORT)
	if old then
		old:Destroy()
	end
	folder.Parent = workspace
	local before = Selection:Get()
	local came, problem = false, nil :: string?
	local ok, why = pcall(function()
		ContentProvider:PreloadAsync(folder:GetDescendants())
		Selection:Set({ folder })
		local exporter: any = (PluginManager :: any)()
		exporter:ExportSelection("")
	end)
	if ok then
		say("Type any name and press Save. Keep it in Documents, Desktop or Downloads: Blender finds it there. No window? Restart Studio and try again.")
		while mine == fetching do
			task.wait(1)
			local state = conn:partsState()
			if not state then
				problem = "Blender stopped answering."
				break
			elseif #state.names > 0 then
				came = true
				break
			elseif state.problem ~= "" then
				problem = "Blender couldn't use it: " .. state.problem .. "."
				break
			elseif not state.waiting then
				problem = "Blender didn't see the file. In Blender: Mastery › Roblox › Rig › Pick the saved .obj."
				break
			end
		end
	else
		problem = "Studio didn't export them: " .. tostring(why)
	end
	folder:Destroy()
	if mine == fetching then
		Selection:Set(before)
		if came then
			say("The missing parts are on the rig in Blender. They belong to who made them: animate with them, don't upload them.")
		elseif problem then
			say(problem, true)
		end
	end
	return came
end

return RigSend
