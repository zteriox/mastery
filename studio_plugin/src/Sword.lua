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
	local out = {}
	for w in string.gmatch(words, "%S+") do
		out[w] = true
	end
	return out
end
local HANDLE = set("handle hilt grip pommel tsuka guard tsuba crossguard")
local BLADE = set("blade tip edge")
local SKIP = set("sheath scabbard saya hitbox")
local OTHER = set("gun rifle pistol revolver shotgun bow crossbow shield")

local function has(name: string, words: { [string]: boolean }): boolean
	local spaced = string.gsub(name, "(%l)(%u)", "%1 %2")
	for w in string.gmatch(string.lower(spaced), "%a+") do
		if words[w] then
			return true
		end
	end
	return false
end

------------------------------------------------------------------------------------------------ the surface
local BOX = { { 1, 2, 4, 3 }, { 5, 7, 8, 6 }, { 1, 5, 6, 2 }, { 3, 4, 8, 7 }, { 1, 3, 7, 5 }, { 2, 6, 8, 4 } }

local function boxTris(cf: CFrame, size: Vector3, out: { Tri })
	local c = {}
	for x = -1, 1, 2 do
		for y = -1, 1, 2 do
			for z = -1, 1, 2 do
				table.insert(c, cf * (size * Vector3.new(x, y, z) / 2))
			end
		end
	end
	for _, f in ipairs(BOX) do
		local mid = (c[f[1]] + c[f[3]]) / 2 -- four triangles a side: two would lean the measured axes
		for k = 1, 4 do
			table.insert(out, { c[f[k]], c[f[k % 4 + 1]], mid })
		end
	end
end

-- A part's mesh as triangles in its own space. nil when Roblox won't let this account read the mesh.
local function meshTris(p: BasePart): { Tri }?
	local content: any, scale: Vector3?, offset = nil, nil, Vector3.zero
	local fm = p:FindFirstChildWhichIsA("FileMesh")
	if p:IsA("MeshPart") then
		content = (p :: any).MeshContent
	elseif fm and fm.MeshId ~= "" then
		content = Content.fromUri(fm.MeshId)
		scale, offset = fm.Scale, fm.Offset
	else
		return nil
	end
	local ok, em = pcall(function()
		return (AssetService :: any):CreateEditableMeshAsync(content)
	end)
	if not ok or not em then
		return nil
	end
	local at = {}
	local lo, hi = Vector3.one * math.huge, Vector3.one * -math.huge
	for _, v in ipairs(em:GetVertices()) do
		local pos = em:GetPosition(v)
		at[v] = pos
		lo, hi = lo:Min(pos), hi:Max(pos)
	end
	local mid = Vector3.zero
	if not scale then -- a MeshPart stretches its mesh to fill its Size
		local s = hi - lo
		mid = (lo + hi) / 2
		scale = Vector3.new(p.Size.X / math.max(s.X, 1e-6), p.Size.Y / math.max(s.Y, 1e-6), p.Size.Z / math.max(s.Z, 1e-6))
	end
	local out = {}
	for _, f in ipairs(em:GetFaces()) do
		local t = {}
		for i, v in ipairs(em:GetFaceVertices(f)) do
			t[i] = (at[v] - mid) * (scale :: Vector3) + offset
		end
		if #t == 3 then
			table.insert(out, t)
		end
	end
	em:Destroy()
	return if #out > 0 then out else nil
end

-- The weapon's parts worth measuring: no sheath, and no invisible hitbox or handle block when something shows.
local function solid(parts: { BasePart }): { BasePart }
	local out = {}
	for _, p in ipairs(parts) do
		if p.Transparency < 1 and not has(p.Name, SKIP) then
			table.insert(out, p)
		end
	end
	return if #out > 0 then out else parts
end

------------------------------------------------------------------------------------------------ measuring
local function axes3(tris: { Tri }): (Vector3, { Vector3 })
	local area, c = 0, Vector3.zero
	for _, t in ipairs(tris) do
		local a = (t[2] - t[1]):Cross(t[3] - t[1]).Magnitude
		area += a
		c += (t[1] + t[2] + t[3]) * (a / 3)
	end
	c /= math.max(area, 1e-12)
	local m = { { 0, 0, 0 }, { 0, 0, 0 }, { 0, 0, 0 } }
	for _, t in ipairs(tris) do
		local a = (t[2] - t[1]):Cross(t[3] - t[1]).Magnitude / area
		for _, p in ipairs(t) do
			local q = p - c
			local k = { q.X, q.Y, q.Z }
			for i = 1, 3 do
				for j = 1, 3 do
					m[i][j] += a * k[i] * k[j]
				end
			end
		end
	end
	local v = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }
	for _ = 1, 30 do -- Jacobi
		local p, q = 1, 2
		for _, pq in ipairs({ { 1, 3 }, { 2, 3 } }) do
			if math.abs(m[pq[1]][pq[2]]) > math.abs(m[p][q]) then
				p, q = pq[1], pq[2]
			end
		end
		if math.abs(m[p][q]) < 1e-14 then
			break
		end
		local th = 0.5 * math.atan2(2 * m[p][q], m[q][q] - m[p][p])
		local co, s = math.cos(th), math.sin(th)
		for k = 1, 3 do
			m[k][p], m[k][q] = co * m[k][p] - s * m[k][q], s * m[k][p] + co * m[k][q]
		end
		for k = 1, 3 do
			m[p][k], m[q][k] = co * m[p][k] - s * m[q][k], s * m[p][k] + co * m[q][k]
		end
		for k = 1, 3 do
			v[k][p], v[k][q] = co * v[k][p] - s * v[k][q], s * v[k][p] + co * v[k][q]
		end
	end
	local order = { 1, 2, 3 }
	table.sort(order, function(a, b)
		return m[a][a] > m[b][b]
	end)
	local out = {}
	for _, i in ipairs(order) do
		table.insert(out, Vector3.new(v[1][i], v[2][i], v[3][i]).Unit)
	end
	return c, out
end

local function snapAxis(a: Vector3): Vector3
	for _, x in ipairs({ Vector3.xAxis, Vector3.yAxis, Vector3.zAxis }) do
		if math.abs(a:Dot(x)) > SNAP then
			return x * math.sign(a:Dot(x))
		end
	end
	return a
end

-- Cut triangles at the middle of each slice along frame's Z. -> slices of segments
local function cut(tris: { Tri }, frame: CFrame, lo: number, step: number): { { Seg } }
	local out = {}
	for i = 1, N do
		out[i] = {}
	end
	for _, t in ipairs(tris) do
		local q = { frame:PointToObjectSpace(t[1]), frame:PointToObjectSpace(t[2]), frame:PointToObjectSpace(t[3]) }
		local a = math.min(q[1].Z, q[2].Z, q[3].Z)
		local b = math.max(q[1].Z, q[2].Z, q[3].Z)
		for i = math.max(1, math.ceil((a - lo) / step + 0.5)), math.min(N, math.floor((b - lo) / step + 0.5)) do
			local z = lo + (i - 0.5) * step
			local s: Seg = {}
			for k = 1, 3 do
				local m, n = q[k], q[k % 3 + 1]
				if #s < 4 and (m.Z < z) ~= (n.Z < z) then
					local f = (z - m.Z) / (n.Z - m.Z)
					table.insert(s, m.X + f * (n.X - m.X))
					table.insert(s, m.Y + f * (n.Y - m.Y))
				end
			end
			if #s == 4 then
				table.insert(out[i], s)
			end
		end
	end
	return out
end

-- The same slices from raycasts on copies of the parts, for meshes this account may not read.
local function castSlices(parts: { BasePart }, main: BasePart, frame: CFrame, lo: number, step: number,
	half: Vector3): { { Seg } }
	local world = Instance.new("WorldModel")
	world.Name = "RigKitMeasure"
	for _, p in ipairs(parts) do
		local was = p.Archivable
		p.Archivable = true
		local c = p:Clone()
		p.Archivable = was
		for _, d in ipairs(c:GetDescendants()) do
			if not d:IsA("DataModelMesh") then
				d:Destroy()
			end
		end
		pcall(function()
			(c :: any).CollisionFidelity = Enum.CollisionFidelity.PreciseConvexDecomposition
		end)
		c.CFrame = frame:Inverse() * main.CFrame:Inverse() * p.CFrame
		c.Anchored, c.CanQuery, c.CanCollide = true, true, true
		c.Parent = world
	end
	world.Parent = game:GetService("CoreGui")
	local out = {}
	local cols, reach = 16, half.Y + 1
	local far = half.X + 1
	local slab = Vector3.new(0.05, 2 * reach, step * 0.2)
	for i = 1, N do
		local z = lo + (i - 0.5) * step
		local list: { Seg } = {}
		local last: { number }? = nil
		-- the slice's two sides first, so the rays land on it however thin it is next to the guard
		local right = world:Blockcast(CFrame.new(far, 0, z), slab, Vector3.new(-2 * far, 0, 0))
		local left = right and world:Blockcast(CFrame.new(-far, 0, z), slab, Vector3.new(2 * far, 0, 0))
		if not right or not left then
			out[i] = list
			continue
		end
		local mid, reachU = (right.Position.X + left.Position.X) / 2, (right.Position.X - left.Position.X) / 2
		for k = 0, cols do
			local u = mid + reachU * (2 * k / cols - 1) * 0.98
			local top = world:Raycast(Vector3.new(u, reach, z), Vector3.new(0, -2 * reach, 0))
			local bottom = top and world:Raycast(Vector3.new(u, -reach, z), Vector3.new(0, 2 * reach, 0))
			if top and bottom then
				local now = { u, top.Position.Y, bottom.Position.Y }
				if last then
					table.insert(list, { last[1], last[2], u, now[2] })
					table.insert(list, { last[1], last[3], u, now[3] })
				else
					table.insert(list, { u, now[2], u, now[3] })
				end
				last = now
			else
				last = nil
			end
		end
		out[i] = list
	end
	world:Destroy()
	return out
end

local function extents(list: { Seg }): (number, number, number, number)
	local u0, u1, v0, v1 = math.huge, -math.huge, math.huge, -math.huge
	for _, s in ipairs(list) do
		u0, u1 = math.min(u0, s[1], s[3]), math.max(u1, s[1], s[3])
		v0, v1 = math.min(v0, s[2], s[4]), math.max(v1, s[2], s[4])
	end
	return u0, u1, v0, v1
end

-- How thick the slice is at u.
local function thick(list: { Seg }, u: number): number
	local lo, hi = math.huge, -math.huge
	for _, s in ipairs(list) do
		if (s[1] < u) ~= (s[3] < u) then
			local v = s[2] + (u - s[1]) / (s[3] - s[1]) * (s[4] - s[2])
			lo, hi = math.min(lo, v), math.max(hi, v)
		end
	end
	return math.max(hi - lo, 0)
end

local function pick(list: { number }, at: number): number -- at = 0.5: the median
	if #list == 0 then
		return 0
	end
	local s = table.clone(list)
	table.sort(s)
	return s[math.clamp(math.ceil(#s * at), 1, #s)]
end

-- Measure a weapon. rayOnly skips reading the mesh (tests).
function Sword.shape(all: { BasePart }, main: BasePart, rayOnly: boolean?): Shape?
	local parts = solid(all)
	local tris: { Tri }, exact = {}, true
	for _, p in ipairs(parts) do
		local rel = main.CFrame:ToObjectSpace(p.CFrame)
		local own = if rayOnly then nil else meshTris(p)
		if own then
			for _, t in ipairs(own) do
				table.insert(tris, { rel * t[1], rel * t[2], rel * t[3] })
			end
		else
			if not (p:IsA("Part") and p.Shape == Enum.PartType.Block and not p:FindFirstChildWhichIsA("DataModelMesh")) then
				exact = false
			end
			boxTris(rel, p.Size, tris)
		end
	end
	if #tris == 0 then
		return nil
	end

	local c, ax = axes3(tris)
	local long = snapAxis(ax[1])
	local side = ax[2] - long * ax[2]:Dot(long)
	side = snapAxis(side.Unit)
	side = (side - long * side:Dot(long)).Unit
	local frame = CFrame.fromMatrix(c, side, long:Cross(side), long)
	local lo, hi, half = math.huge, -math.huge, Vector3.zero
	for _, t in ipairs(tris) do
		for _, p in ipairs(t) do
			local q = frame:PointToObjectSpace(p)
			lo, hi = math.min(lo, q.Z), math.max(hi, q.Z)
			half = half:Max(q:Abs())
		end
	end
	local length = hi - lo
	if length < 1e-4 then
		return nil
	end
	local step = length / N
	local slices = if exact then cut(tris, frame, lo, step) else castSlices(parts, main, frame, lo, step, half)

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
	local function ending(low: boolean): (number, number)
		local r, w = {}, {}
		for k = 3, math.floor(N * 0.22) do
			local i = if low then k else N + 1 - k
			if wide[i] > 0 then
				table.insert(r, thin[i] / wide[i])
				table.insert(w, wide[i])
			end
		end
		return math.max(pick(r, 0.5), 0.02), math.max(pick(w, 0.5), 1e-4)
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
	for _, p in ipairs(parts) do -- names, when a named piece is only a piece of the weapon
		local isHandle, isBlade = has(p.Name, HANDLE), has(p.Name, BLADE)
		if isHandle ~= isBlade and #parts > 1 then
			local rel = frame:ToObjectSpace(main.CFrame:ToObjectSpace(p.CFrame))
			local reach = math.abs(rel.XVector.Z) * p.Size.X + math.abs(rel.YVector.Z) * p.Size.Y
				+ math.abs(rel.ZVector.Z) * p.Size.Z
			local off = (rel.Position.Z - (lo + hi) / 2) / length
			if reach < length * 0.85 and math.abs(off) > 0.05 then
				score += if (off < 0) == isHandle then 3 else -3
			end
		end
	end
	local handleLow = score >= 0

	-- the handle, walked from its end up to the guard: -> how many slices long it is
	local function handleLen(low: boolean): number
		local function at(k: number): number
			return if low then k else N + 1 - k
		end
		local w, t = {}, {}
		for k = 2, 10 do
			if wide[at(k)] > 0 then
				table.insert(w, wide[at(k)])
			end
		end
		local h = pick(w, 0.25)
		local first = 2
		while first < 10 and wide[at(first)] > h * 1.6 do -- past the pommel
			first += 1
		end
		for k = first, first + 4 do
			table.insert(t, thin[at(k)])
		end
		local ht = pick(t, 0.5)
		for k = first, math.floor(N * 0.75) do
			if wide[at(k)] > h * 1.6 or (k > first + 2 and thin[at(k)] < ht * 0.5) then
				return k - 1
			end
		end
		return math.floor(N * 0.25) -- no guard: the last quarter
	end

	local function holdAt(fist: number, otherEnd: boolean?): (CFrame, boolean)
		local low = handleLow ~= (otherEnd == true)
		local n = handleLen(low)
		local len = n * step
		-- the hand: the guard rests against the front of the fist; on a long shaft, the shaft's middle
		local back = if n > N * 0.4 then len / 2 else math.min(len, fist / 2)
		local z = if low then lo + len - back else hi - len + back
		local hand = math.clamp(math.ceil((z - lo) / step), 1, N)

		-- the blade's own width, from its slices alone (a guard can be turned another way)
		local blade = {}
		for k = n + 3, N - 1 do
			local i = if low then k else N + 1 - k
			if #slices[i] > 0 and wide[i] <= typical * 2.5 then
				table.insert(blade, i)
			end
		end
		local su, sv, total = 0, 0, 0
		for _, i in ipairs(blade) do
			for _, s in ipairs(slices[i]) do
				local du, dv = s[3] - s[1], s[4] - s[2]
				local l = math.sqrt(du * du + dv * dv)
				if l > 1e-9 then -- doubled angles, so opposite directions add up
					su += (du * du - dv * dv) / l
					sv += 2 * du * dv / l
					total += l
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
				for j, s in ipairs(slices[i]) do
					list[j] = { s[1] * w2.X + s[2] * w2.Y, -s[1] * w2.Y + s[2] * w2.X,
						s[3] * w2.X + s[4] * w2.Y, -s[3] * w2.Y + s[4] * w2.X }
				end
				local u0, u1 = extents(list)
				mids[#mids + 1] = (u0 + u1) / 2
				local inset = (u1 - u0) * 0.18
				local a, b = thick(list, u0 + inset), thick(list, u1 - inset)
				if a > 0 and b > 0 then
					lean += math.clamp(math.log(a / b), -1.5, 1.5)
					seen += 1
				end
			end
			if seen > 0 then
				lean /= seen
			end
			if #mids >= 6 then
				local a, b = mids[1], mids[#mids]
				for k, m in ipairs(mids) do
					sagitta += m - (a + (b - a) * (k - 1) / (#mids - 1))
				end
				sagitta /= #mids * length
			end
			edge = lean + math.clamp(sagitta / 0.01, -1.5, 1.5)
		end
		local tip = long * (if low then 1 else -1)
		local e = wideAxis * (if edge < 0 then -1 else 1)

		-- the middle of the handle where the hand goes
		local u, v = 0, 0
		if #slices[hand] > 0 then
			local u0, u1, v0, v1 = extents(slices[hand])
			u, v = (u0 + u1) / 2, (v0 + v1) / 2
		end
		return CFrame.fromMatrix(frame:PointToWorldSpace(Vector3.new(u, v, z)), e:Cross(tip), -e, -tip), math.abs(edge) > 0.15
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
	local down, at, fist
	if target:IsA("Bone") then
		at = target.WorldPosition
		local kids, sum = 0, Vector3.zero
		for _, k in ipairs(target:GetChildren()) do
			if k:IsA("Bone") then
				kids += 1
				sum += k.WorldPosition
			end
		end
		local up = target.Parent
		if up and up:IsA("Bone") and (at - up.WorldPosition).Magnitude > 1e-3 then
			down = (at - up.WorldPosition).Unit
		else
			down = -Vector3.yAxis
		end
		if kids > 0 then
			at = (at + sum / kids) / 2 -- the palm: between the wrist and the fingers
		end
		fist = if up and up:IsA("Bone") then math.clamp((target.WorldPosition - up.WorldPosition).Magnitude * 0.4, 0.2, 1) else 0.5
	else
		local p = target :: BasePart
		local cf = p.CFrame
		if LIMB[p.Name] or p.Name == "Right Arm" or p.Name == "Left Arm" then
			down, front = -cf.YVector, -cf.ZVector
		else -- another rig's part: its side nearest to the floor, and to the rig's front
			local function nearest(d: Vector3): Vector3
				local best, most = d, -1
				for _, a in ipairs({ cf.XVector, cf.YVector, cf.ZVector }) do
					if math.abs(a:Dot(d)) > most then
						best, most = a * math.sign(a:Dot(d)), math.abs(a:Dot(d))
					end
				end
				return best
			end
			down = nearest(if root then -root.CFrame.YVector else -Vector3.yAxis)
			front = nearest(front)
		end
		local l = p.CFrame:VectorToObjectSpace(down):Abs()
		at = p.Position + down * (p.Size:Dot(l) / 2)
		local side = cf:VectorToObjectSpace(front):Abs()
		fist = p.Size:Dot(side)
		for _, a in ipairs(p:GetChildren()) do
			if a:IsA("Attachment") and (a.Name == "RightGripAttachment" or a.Name == "LeftGripAttachment") then
				at = a.WorldPosition
			end
		end
	end
	front -= down * front:Dot(down)
	if front.Magnitude < 0.1 then -- the arm itself points forward: the blade goes up
		front = if root then root.CFrame.YVector else Vector3.yAxis
		front -= down * front:Dot(down)
	end
	front = front.Unit
	return CFrame.fromMatrix(at, down:Cross(front), -down, -front), fist
end

-- The rig's hand on a side ("Right" / "Left"): a part, or a bone on a skinned rig.
function Sword.hand(rig: Model, side: string): Instance?
	for _, n in ipairs({ side .. "Hand", side .. " Arm", side .. "LowerArm" }) do
		local p = rig:FindFirstChild(n)
		if p and p:IsA("BasePart") then
			return p
		end
	end
	local s = string.lower(side)
	local l = string.sub(s, 1, 1)
	local best: Instance?, rank = nil, 99
	for _, d in ipairs(rig:GetDescendants()) do
		if d:IsA("Bone") or d:IsA("BasePart") then
			local n = string.lower(d.Name)
			local isSide = string.find(n, s, 1, true) or string.find(n, "[%._ %-]" .. l .. "$") or string.find(n, "^" .. l .. "[%._ ]")
			local limb = if string.find(n, "hand") then 1 elseif string.find(n, "wrist") then 2
				elseif string.find(n, "forearm") or string.find(n, "lower.?arm") then 3 elseif string.find(n, "arm") then 4 else nil
			-- fingers ("RightHandIndex1") come after the hand itself: the shorter name wins
			if isSide and limb and limb * 100 + #n < rank * 100 then
				best, rank = d, (limb * 100 + #n) / 100
			end
		end
	end
	return best
end

return Sword
