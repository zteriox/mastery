--!strict
-- The meshes and images of a rig that Roblox won't give Blender, read here and handed over.
-- Blender asks Roblox without an account, and most newer uploads are refused that way, your own too. Studio is signed in:
-- it opens what is yours or shared with you, and nothing else. Blender's side: rig_kit/roblox/rig/studio_pieces.py

local AssetService = game:GetService("AssetService")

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

-- Hand Blender what it can't get of a rig (its .rbxm bytes). One that can't be read or sent is left out: Blender puts a
-- block there. progress: told before each one. -> how many it took
function RigSend.send(conn: any, bytes: string, progress: ((number, number) -> ())?): number
	local missing = conn:missing(bytes)
	if not missing then
		return 0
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
		if ok and conn:sendPiece(job[1], job[2], piece) then
			took += 1
		end
	end
	return took
end

-- What to say about the parts Blender has as blocks: which, whose they are, and what helps. "" when there are none
function RigSend.lockedNote(result: any): string
	local locked = result.locked
	if type(locked) ~= "table" then -- an older Mastery only counts them
		return if (tonumber(result.boxes) or 0) > 0 then string.format(" %d parts came as boxes: update Mastery in Blender and send it again.", result.boxes) else ""
	elseif #locked == 0 then
		return ""
	end
	local names, owners = {}, {}
	local asked: { [string]: boolean } = {}
	for index, part in ipairs(locked) do
		if index <= 3 then
			table.insert(names, part.name)
		end
		if not asked[part.mesh] and #owners < 2 then
			asked[part.mesh] = true
			local owner = Split.ownerOf(part.mesh)
			if owner and not table.find(owners, owner) then
				table.insert(owners, owner)
			end
		end
	end
	local which = table.concat(names, ", ") .. (if #locked > 3 then string.format(" and %d more", #locked - 3) else "")
	local came = which .. (if #locked == 1 then " came as a block: " else " came as blocks: ")
	if result.online == false then
		return " " .. came .. "turn on Allow Online Access in Blender (Preferences, System) and send it again."
	end
	return " " .. came .. (if #owners > 0 then "uploaded by " .. table.concat(owners, " and ") .. ", and " else "")
		.. "Roblox won't open the mesh for you. If they share it with you, send the rig again."
end

return RigSend
