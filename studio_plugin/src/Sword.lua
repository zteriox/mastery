--!strict
-- How a sword is held: reads a weapon's real shape, finds its handle, tip and cutting edge, and says where the hand
-- goes. Nothing depends on how the model was turned or named when it was made.
--   * The weapon is cut into slices along its longest axis. The handle is the narrow, round end behind the guard
--     (the widest slice); part names (Handle, Blade...) settle it when the weapon has them.
--   * The edge is the thin side of the blade; on a curved blade it is the outside of the curve.
--   * Held: the fist sits on the handle just behind the guard, the blade points out of the front of the fist and the
--     edge faces away from the forearm. That is Roblox's own tool pose, so tool animations fit it too.
-- Every frame here is "a hold": -Z = towards the tip, -Y = the edge.

local AssetService = game:GetService("AssetService")

local Sword = {}

local N = 48 -- slices along the weapon
local SNAP = math.cos(math.rad(6)) -- an axis this close to the part's own is meant to be that one

type Tri = { Vector3 }
type Seg = { number } -- u0, v0, u1, v1 on a slice
export type Shape = {
	length: number, -- tip to pommel, in studs
	handle: number, -- how much of that is handle
	long: boolean, -- long and thin enough to be a sword
	sure: boolean, -- the handle end was clear
	exact: boolean, -- read from the mesh itself, not from its collision shape
	score: number,
	-- the hold, in the main part's space, and whether one side is clearly the cutting edge
	holdAt: (fist: number, otherEnd: boolean?) -> (CFrame, boolean),
}

local function set(words: string): { [string]: boolean }
	local found = {}
	for word in string.gmatch(words, "%S+") do
		found[word] = true
	end
	return found
end
local HANDLE = set("handle hilt grip pommel tsuka guard tsuba crossguard")
local BLADE = set("blade tip edge")
local SKIP = set("sheath scabbard saya hitbox")
local OTHER = set("gun rifle pistol revolver shotgun bow crossbow shield")

local function has(name: string, words: { [string]: boolean }): boolean
	local spaced = string.gsub(name, "(%l)(%u)", "%1 %2")
	for word in string.gmatch(string.lower(spaced), "%a+") do
		if words[word] then
			return true
		end
	end
	return false
end

------------------------------------------------------------------------------------------------ the surface
local BOX = { { 1, 2, 4, 3 }, { 5, 7, 8, 6 }, { 1, 5, 6, 2 }, { 3, 4, 8, 7 }, { 1, 3, 7, 5 }, { 2, 6, 8, 4 } }

local function boxTris(cf: CFrame, size: Vector3, out: { Tri })
	local corners = {}
	for x = -1, 1, 2 do
		for y = -1, 1, 2 do
			for z = -1, 1, 2 do
				table.insert(corners, cf * (size * Vector3.new(x, y, z) / 2))
			end
		end
	end
	for _, face in ipairs(BOX) do
		local middle = (corners[face[1]] + corners[face[3]]) / 2 -- four triangles a side: two would lean the measured axes
		for corner = 1, 4 do
			table.insert(out, { corners[face[corner]], corners[face[corner % 4 + 1]], middle })
		end
	end
end

-- A part's mesh as triangles in its own space. nil when Roblox won't let this account read the mesh.
local function meshTris(part: BasePart): { Tri }?
	local content: any, scale: Vector3?, offset = nil, nil, Vector3.zero
	local fileMesh = part:FindFirstChildWhichIsA("FileMesh")
	if part:IsA("MeshPart") then
		content = (part :: any).MeshContent
	elseif fileMesh and fileMesh.MeshId ~= "" then
		content = Content.fromUri(fileMesh.MeshId)
		scale, offset = fileMesh.Scale, fileMesh.Offset
	else
		return nil
	end
	local ok, editable = pcall(function()
		return (AssetService :: any):CreateEditableMeshAsync(content)
	end)
	if not ok or not editable then
		return nil
	end
	local positionOf = {}
	local low, high = Vector3.one * math.huge, Vector3.one * -math.huge
	for _, vertex in ipairs(editable:GetVertices()) do
		local position = editable:GetPosition(vertex)
		positionOf[vertex] = position
		low, high = low:Min(position), high:Max(position)
	end
	local middle = Vector3.zero
	if not scale then -- a MeshPart stretches its mesh to fill its Size
		local span = high - low
		middle = (low + high) / 2
		scale = Vector3.new(part.Size.X / math.max(span.X, 1e-6), part.Size.Y / math.max(span.Y, 1e-6), part.Size.Z / math.max(span.Z, 1e-6))
	end
	local tris = {}
	for _, face in ipairs(editable:GetFaces()) do
		local tri = {}
		for index, vertex in ipairs(editable:GetFaceVertices(face)) do
			tri[index] = (positionOf[vertex] - middle) * (scale :: Vector3) + offset
		end
		if #tri == 3 then
			table.insert(tris, tri)
		end
	end
	editable:Destroy()
	return if #tris > 0 then tris else nil
end

-- The weapon's parts worth measuring: no sheath, and no invisible hitbox or handle block when something shows.
local function solid(parts: { BasePart }): { BasePart }
	local shown = {}
	for _, part in ipairs(parts) do
		if part.Transparency < 1 and not has(part.Name, SKIP) then
			table.insert(shown, part)
		end
	end
	return if #shown > 0 then shown else parts
end

------------------------------------------------------------------------------------------------ measuring
local function axes3(tris: { Tri }): (Vector3, { Vector3 })
	local area, centre = 0, Vector3.zero
	for _, tri in ipairs(tris) do
		local weight = (tri[2] - tri[1]):Cross(tri[3] - tri[1]).Magnitude
		area += weight
		centre += (tri[1] + tri[2] + tri[3]) * (weight / 3)
	end
	centre /= math.max(area, 1e-12)
	local moments = { { 0, 0, 0 }, { 0, 0, 0 }, { 0, 0, 0 } }
	for _, tri in ipairs(tris) do
		local weight = (tri[2] - tri[1]):Cross(tri[3] - tri[1]).Magnitude / area
		for _, p in ipairs(tri) do
			local q = p - centre
			local k = { q.X, q.Y, q.Z }
			for i = 1, 3 do
				for j = 1, 3 do
					moments[i][j] += weight * k[i] * k[j]
				end
			end
		end
	end
	local vectors = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }
	for _ = 1, 30 do -- Jacobi
		local p, q = 1, 2
		for _, pair in ipairs({ { 1, 3 }, { 2, 3 } }) do
			if math.abs(moments[pair[1]][pair[2]]) > math.abs(moments[p][q]) then
				p, q = pair[1], pair[2]
			end
		end
		if math.abs(moments[p][q]) < 1e-14 then
			break
		end
		local angle = 0.5 * math.atan2(2 * moments[p][q], moments[q][q] - moments[p][p])
		local cosA, sinA = math.cos(angle), math.sin(angle)
		for k = 1, 3 do
			moments[k][p], moments[k][q] = cosA * moments[k][p] - sinA * moments[k][q], sinA * moments[k][p] + cosA * moments[k][q]
		end
		for k = 1, 3 do
			moments[p][k], moments[q][k] = cosA * moments[p][k] - sinA * moments[q][k], sinA * moments[p][k] + cosA * moments[q][k]
		end
		for k = 1, 3 do
			vectors[k][p], vectors[k][q] = cosA * vectors[k][p] - sinA * vectors[k][q], sinA * vectors[k][p] + cosA * vectors[k][q]
		end
	end
	local order = { 1, 2, 3 }
	table.sort(order, function(weight, b)
		return moments[weight][weight] > moments[b][b]
	end)
	local axes = {}
	for _, i in ipairs(order) do
		table.insert(axes, Vector3.new(vectors[1][i], vectors[2][i], vectors[3][i]).Unit)
	end
	return centre, axes
end

local function snapAxis(axis: Vector3): Vector3
	for _, worldAxis in ipairs({ Vector3.xAxis, Vector3.yAxis, Vector3.zAxis }) do
		if math.abs(axis:Dot(worldAxis)) > SNAP then
			return worldAxis * math.sign(axis:Dot(worldAxis))
		end
	end
	return axis
end

-- Cut triangles at the middle of each slice along frame's Z. -> slices of segments
local function cut(tris: { Tri }, frame: CFrame, low: number, step: number): { { Seg } }
	local slices = {}
	for i = 1, N do
		slices[i] = {}
	end
	for _, tri in ipairs(tris) do
		local corners = { frame:PointToObjectSpace(tri[1]), frame:PointToObjectSpace(tri[2]), frame:PointToObjectSpace(tri[3]) }
		local zMin = math.min(corners[1].Z, corners[2].Z, corners[3].Z)
		local zMax = math.max(corners[1].Z, corners[2].Z, corners[3].Z)
		for i = math.max(1, math.ceil((zMin - low) / step + 0.5)), math.min(N, math.floor((zMax - low) / step + 0.5)) do
			local z = low + (i - 0.5) * step
			local segment: Seg = {}
			for k = 1, 3 do
				local cornerA, cornerB = corners[k], corners[k % 3 + 1]
				if #segment < 4 and (cornerA.Z < z) ~= (cornerB.Z < z) then
					local along = (z - cornerA.Z) / (cornerB.Z - cornerA.Z)
					table.insert(segment, cornerA.X + along * (cornerB.X - cornerA.X))
					table.insert(segment, cornerA.Y + along * (cornerB.Y - cornerA.Y))
				end
			end
			if #segment == 4 then
				table.insert(slices[i], segment)
			end
		end
	end
	return slices
end

-- The same slices from raycasts on copies of the parts, for meshes this account may not read.
local function castSlices(parts: { BasePart }, main: BasePart, frame: CFrame, low: number, step: number,
	half: Vector3): { { Seg } }
	local world = Instance.new("WorldModel")
	world.Name = "RigKitMeasure"
	for _, part in ipairs(parts) do
		local wasArchivable = part.Archivable
		part.Archivable = true
		local copy = part:Clone()
		part.Archivable = wasArchivable
		for _, descendant in ipairs(copy:GetDescendants()) do
			if not descendant:IsA("DataModelMesh") then
				descendant:Destroy()
			end
		end
		pcall(function()
			(copy :: any).CollisionFidelity = Enum.CollisionFidelity.PreciseConvexDecomposition
		end)
		copy.CFrame = frame:Inverse() * main.CFrame:Inverse() * part.CFrame
		copy.Anchored, copy.CanQuery, copy.CanCollide = true, true, true
		copy.Parent = world
	end
	world.Parent = game:GetService("CoreGui")
	local slices = {}
	local cols, reach = 16, half.Y + 1
	local far = half.X + 1
	local slab = Vector3.new(0.05, 2 * reach, step * 0.2)
	for i = 1, N do
		local z = low + (i - 0.5) * step
		local list: { Seg } = {}
		local last: { number }? = nil
		-- the slice's two sides first, so the rays land on it however thin it is next to the guard
		local right = world:Blockcast(CFrame.new(far, 0, z), slab, Vector3.new(-2 * far, 0, 0))
		local left = right and world:Blockcast(CFrame.new(-far, 0, z), slab, Vector3.new(2 * far, 0, 0))
		if not right or not left then
			slices[i] = list
			continue
		end
		local middle, reachU = (right.Position.X + left.Position.X) / 2, (right.Position.X - left.Position.X) / 2
		for k = 0, cols do
			local u = middle + reachU * (2 * k / cols - 1) * 0.98
			local top = world:Raycast(Vector3.new(u, reach, z), Vector3.new(0, -2 * reach, 0))
			local bottom = top and world:Raycast(Vector3.new(u, -reach, z), Vector3.new(0, 2 * reach, 0))
			if top and bottom then
				local hit = { u, top.Position.Y, bottom.Position.Y }
				if last then
					table.insert(list, { last[1], last[2], u, hit[2] })
					table.insert(list, { last[1], last[3], u, hit[3] })
				else
					table.insert(list, { u, hit[2], u, hit[3] })
				end
				last = hit
			else
				last = nil
			end
		end
		slices[i] = list
	end
	world:Destroy()
	return slices
end

local function extents(list: { Seg }): (number, number, number, number)
	local u0, u1, v0, v1 = math.huge, -math.huge, math.huge, -math.huge
	for _, segment in ipairs(list) do
		u0, u1 = math.min(u0, segment[1], segment[3]), math.max(u1, segment[1], segment[3])
		v0, v1 = math.min(v0, segment[2], segment[4]), math.max(v1, segment[2], segment[4])
	end
	return u0, u1, v0, v1
end

-- How thick the slice is at u.
local function thick(list: { Seg }, u: number): number
	local low, high = math.huge, -math.huge
	for _, segment in ipairs(list) do
		if (segment[1] < u) ~= (segment[3] < u) then
			local value = segment[2] + (u - segment[1]) / (segment[3] - segment[1]) * (segment[4] - segment[2])
			low, high = math.min(low, value), math.max(high, value)
		end
	end
	return math.max(high - low, 0)
end

local function pick(list: { number }, share: number): number -- at = 0.5: the median
	if #list == 0 then
		return 0
	end
	local sorted = table.clone(list)
	table.sort(sorted)
	return sorted[math.clamp(math.ceil(#sorted * share), 1, #sorted)]
end

-- Measure a weapon. rayOnly skips reading the mesh (tests).
function Sword.shape(all: { BasePart }, main: BasePart, rayOnly: boolean?): Shape?
	local parts = solid(all)
	local tris: { Tri }, exact = {}, true
	for _, part in ipairs(parts) do
		local relative = main.CFrame:ToObjectSpace(part.CFrame)
		local partTris = if rayOnly then nil else meshTris(part)
		if partTris then
			for _, tri in ipairs(partTris) do
				table.insert(tris, { relative * tri[1], relative * tri[2], relative * tri[3] })
			end
		else
			if not (part:IsA("Part") and part.Shape == Enum.PartType.Block and not part:FindFirstChildWhichIsA("DataModelMesh")) then
				exact = false
			end
			boxTris(relative, part.Size, tris)
		end
	end
	if #tris == 0 then
		return nil
	end

	local centre, axes = axes3(tris)
	local long = snapAxis(axes[1])
	local side = axes[2] - long * axes[2]:Dot(long)
	side = snapAxis(side.Unit)
	side = (side - long * side:Dot(long)).Unit
	local frame = CFrame.fromMatrix(centre, side, long:Cross(side), long)
	local low, high, half = math.huge, -math.huge, Vector3.zero
	for _, tri in ipairs(tris) do
		for _, part in ipairs(tri) do
			local inFrame = frame:PointToObjectSpace(part)
			low, high = math.min(low, inFrame.Z), math.max(high, inFrame.Z)
			half = half:Max(inFrame:Abs())
		end
	end
	local length = high - low
	if length < 1e-4 then
		return nil
	end
	local step = length / N
	local slices = if exact then cut(tris, frame, low, step) else castSlices(parts, main, frame, low, step, half)

	local wide, thin = {}, {} -- each slice's larger and smaller extent
	for i, list in ipairs(slices) do
		if #list > 0 then
			local u0, u1, v0, v1 = extents(list)
			wide[i], thin[i] = math.max(u1 - u0, v1 - v0), math.min(u1 - u0, v1 - v0)
		else
			wide[i], thin[i] = 0, 0
		end
	end

	-- which end is the handle: > 0 = the low end
	local function ending(atLow: boolean): (number, number)
		local roundness, widths = {}, {}
		for k = 3, math.floor(N * 0.22) do
			local i = if atLow then k else N + 1 - k
			if wide[i] > 0 then
				table.insert(roundness, thin[i] / wide[i])
				table.insert(widths, wide[i])
			end
		end
		return math.max(pick(roundness, 0.5), 0.02), math.max(pick(widths, 0.5), 1e-4)
	end
	local roundLow, widthLow = ending(true)
	local roundHigh, widthHigh = ending(false)
	local guard, most = 1, 0
	for i = 3, N - 2 do
		if wide[i] > most then
			guard, most = i, wide[i]
		end
	end
	local typical = pick(wide, 0.5)
	local stands = math.clamp(most / math.max(typical, 1e-6) - 1, 0, 1) -- how far the guard sticks out
	local score = 3 * stands * (1 - 2 * (guard - 0.5) / N)
		+ math.log(roundLow / roundHigh) + 0.7 * math.log(widthHigh / widthLow)
	for _, part in ipairs(parts) do -- names, when a named piece is only a piece of the weapon
		local isHandle, isBlade = has(part.Name, HANDLE), has(part.Name, BLADE)
		if isHandle ~= isBlade and #parts > 1 then
			local relative = frame:ToObjectSpace(main.CFrame:ToObjectSpace(part.CFrame))
			local reach = math.abs(relative.XVector.Z) * part.Size.X + math.abs(relative.YVector.Z) * part.Size.Y
				+ math.abs(relative.ZVector.Z) * part.Size.Z
			local offset = (relative.Position.Z - (low + high) / 2) / length
			if reach < length * 0.85 and math.abs(offset) > 0.05 then
				score += if (offset < 0) == isHandle then 3 else -3
			end
		end
	end
	local handleLow = score >= 0

	-- the handle, walked from its end up to the guard: -> how many slices long it is
	local function handleLen(atLow: boolean): number
		local function at(k: number): number
			return if atLow then k else N + 1 - k
		end
		local widths, thins = {}, {}
		for k = 2, 10 do
			if wide[at(k)] > 0 then
				table.insert(widths, wide[at(k)])
			end
		end
		local handleWidth = pick(widths, 0.25)
		local first = 2
		while first < 10 and wide[at(first)] > handleWidth * 1.6 do -- past the pommel
			first += 1
		end
		for k = first, first + 4 do
			table.insert(thins, thin[at(k)])
		end
		local handleThin = pick(thins, 0.5)
		for k = first, math.floor(N * 0.75) do
			if wide[at(k)] > handleWidth * 1.6 or (k > first + 2 and thin[at(k)] < handleThin * 0.5) then
				return k - 1
			end
		end
		return math.floor(N * 0.25) -- no guard: the last quarter
	end

	local function holdAt(fist: number, otherEnd: boolean?): (CFrame, boolean)
		local atLow = handleLow ~= (otherEnd == true)
		local handleSlices = handleLen(atLow)
		local handleLength = handleSlices * step
		-- the hand: the guard rests against the front of the fist; on a long shaft, the shaft's middle
		local back = if handleSlices > N * 0.4 then handleLength / 2 else math.min(handleLength, fist / 2)
		local z = if atLow then low + handleLength - back else high - handleLength + back
		local hand = math.clamp(math.ceil((z - low) / step), 1, N)

		-- the blade's own width, from its slices alone (a guard can be turned another way)
		local blade = {}
		for k = handleSlices + 3, N - 1 do
			local i = if atLow then k else N + 1 - k
			if #slices[i] > 0 and wide[i] <= typical * 2.5 then
				table.insert(blade, i)
			end
		end
		local su, sv, total = 0, 0, 0
		for _, i in ipairs(blade) do
			for _, segment in ipairs(slices[i]) do
				local du, dv = segment[3] - segment[1], segment[4] - segment[2]
				local segLength = math.sqrt(du * du + dv * dv)
				if segLength > 1e-9 then -- doubled angles, so opposite directions add up
					su += (du * du - dv * dv) / segLength
					sv += 2 * du * dv / segLength
					total += segLength
				end
			end
		end
		local turn = if total > 0 and math.sqrt(su * su + sv * sv) > total * 0.05 then math.atan2(sv, su) / 2 else 0
		local wideAxis = frame:VectorToWorldSpace(Vector3.new(math.cos(turn), math.sin(turn), 0))
		wideAxis = snapAxis(wideAxis)
		wideAxis = (wideAxis - long * wideAxis:Dot(long)).Unit
		local w2 = frame:VectorToObjectSpace(wideAxis)

		-- the edge: thin side, and outside of the curve. > 0 = towards +wideAxis
		local edge, sagitta = 0, 0
		do
			local lean, seen = 0, 0
			local mids = {}
			for _, i in ipairs(blade) do
				local list = {}
				for j, segment in ipairs(slices[i]) do
					list[j] = { segment[1] * w2.X + segment[2] * w2.Y, -segment[1] * w2.Y + segment[2] * w2.X,
						segment[3] * w2.X + segment[4] * w2.Y, -segment[3] * w2.Y + segment[4] * w2.X }
				end
				local u0, u1 = extents(list)
				mids[#mids + 1] = (u0 + u1) / 2
				local inset = (u1 - u0) * 0.18
				local thickA, thickB = thick(list, u0 + inset), thick(list, u1 - inset)
				if thickA > 0 and thickB > 0 then
					lean += math.clamp(math.log(thickA / thickB), -1.5, 1.5)
					seen += 1
				end
			end
			if seen > 0 then
				lean /= seen
			end
			if #mids >= 6 then
				local thickA, thickB = mids[1], mids[#mids]
				for k, middle in ipairs(mids) do
					sagitta += middle - (thickA + (thickB - thickA) * (k - 1) / (#mids - 1))
				end
				sagitta /= #mids * length
			end
			edge = lean + math.clamp(sagitta / 0.01, -1.5, 1.5)
		end
		local tip = long * (if atLow then 1 else -1)
		local edgeAxis = wideAxis * (if edge < 0 then -1 else 1)

		-- the middle of the handle where the hand goes
		local u, v = 0, 0
		if #slices[hand] > 0 then
			local u0, u1, v0, v1 = extents(slices[hand])
			u, v = (u0 + u1) / 2, (v0 + v1) / 2
		end
		return CFrame.fromMatrix(frame:PointToWorldSpace(Vector3.new(u, v, z)), edgeAxis:Cross(tip), -edgeAxis, -tip), math.abs(edge) > 0.15
	end

	return {
		length = length,
		handle = handleLen(handleLow) * step,
		long = typical < length * 0.3 and pick(thin, 0.5) < length * 0.12 and not has(main.Name, OTHER)
			and not (main.Parent and has(main.Parent.Name, OTHER)),
		sure = math.abs(score) > 0.5,
		exact = exact,
		score = score,
		holdAt = holdAt,
	}
end

------------------------------------------------------------------------------------------------ the hand
local LIMB = set("RightHand LeftHand RightLowerArm LeftLowerArm")

-- The hold's place in a hand (world space): where the grip goes, -Z = where the blade points, -Y = out of the arm.
function Sword.handFrame(target: Instance, rig: Model?): (CFrame, number)
	local root = rig and (rig:FindFirstChild("HumanoidRootPart") or rig.PrimaryPart) :: BasePart?
	local front = if root then root.CFrame.LookVector else -Vector3.zAxis
	local down, gripAt, fist
	if target:IsA("Bone") then
		gripAt = target.WorldPosition
		local kids, sum = 0, Vector3.zero
		for _, child in ipairs(target:GetChildren()) do
			if child:IsA("Bone") then
				kids += 1
				sum += child.WorldPosition
			end
		end
		local parentBone = target.Parent
		if parentBone and parentBone:IsA("Bone") and (gripAt - parentBone.WorldPosition).Magnitude > 1e-3 then
			down = (gripAt - parentBone.WorldPosition).Unit
		else
			down = -Vector3.yAxis
		end
		if kids > 0 then
			gripAt = (gripAt + sum / kids) / 2 -- the palm: between the wrist and the fingers
		end
		fist = if parentBone and parentBone:IsA("Bone") then math.clamp((target.WorldPosition - parentBone.WorldPosition).Magnitude * 0.4, 0.2, 1) else 0.5
	else
		local part = target :: BasePart
		local cframe = part.CFrame
		if LIMB[part.Name] or part.Name == "Right Arm" or part.Name == "Left Arm" then
			down, front = -cframe.YVector, -cframe.ZVector
		else -- another rig's part: its side nearest to the floor, and to the rig's front
			local function nearest(direction: Vector3): Vector3
				local best, most = direction, -1
				for _, axis in ipairs({ cframe.XVector, cframe.YVector, cframe.ZVector }) do
					if math.abs(axis:Dot(direction)) > most then
						best, most = axis * math.sign(axis:Dot(direction)), math.abs(axis:Dot(direction))
					end
				end
				return best
			end
			down = nearest(if root then -root.CFrame.YVector else -Vector3.yAxis)
			front = nearest(front)
		end
		local across = part.CFrame:VectorToObjectSpace(down):Abs()
		gripAt = part.Position + down * (part.Size:Dot(across) / 2)
		local side = cframe:VectorToObjectSpace(front):Abs()
		fist = part.Size:Dot(side)
		for _, attachment in ipairs(part:GetChildren()) do
			if attachment:IsA("Attachment") and (attachment.Name == "RightGripAttachment" or attachment.Name == "LeftGripAttachment") then
				gripAt = attachment.WorldPosition
			end
		end
	end
	front -= down * front:Dot(down)
	if front.Magnitude < 0.1 then -- the arm itself points forward: the blade goes up
		front = if root then root.CFrame.YVector else Vector3.yAxis
		front -= down * front:Dot(down)
	end
	front = front.Unit
	return CFrame.fromMatrix(gripAt, down:Cross(front), -down, -front), fist
end

-- The rig's hand on a side ("Right" / "Left"): a part, or a bone on a skinned rig.
function Sword.hand(rig: Model, side: string): Instance?
	for _, name in ipairs({ side .. "Hand", side .. " Arm", side .. "LowerArm" }) do
		local part = rig:FindFirstChild(name)
		if part and part:IsA("BasePart") then
			return part
		end
	end
	local lowerSide = string.lower(side)
	local letter = string.sub(lowerSide, 1, 1)
	local best: Instance?, rank = nil, 99
	for _, descendant in ipairs(rig:GetDescendants()) do
		if descendant:IsA("Bone") or descendant:IsA("BasePart") then
			local name = string.lower(descendant.Name)
			local isSide = string.find(name, lowerSide, 1, true) or string.find(name, "[%._ %-]" .. letter .. "$") or string.find(name, "^" .. letter .. "[%._ ]")
			local limb = if string.find(name, "hand") then 1 elseif string.find(name, "wrist") then 2
				elseif string.find(name, "forearm") or string.find(name, "lower.?arm") then 3 elseif string.find(name, "arm") then 4 else nil
			-- fingers ("RightHandIndex1") come after the hand itself: the shorter name wins
			if isSide and limb and limb * 100 + #name < rank * 100 then
				best, rank = descendant, (limb * 100 + #name) / 100
			end
		end
	end
	return best
end

return Sword
