--!strict
-- Sleeves or trousers made as one mesh over both sides, cut into a piece for each limb and welded to it.
--   * The rig says where to cut: a jacket at the shoulders (its body stays on the Torso), trousers down the middle.
--   * What is separate already (two sleeves in one mesh) is only sorted, not cut.
--   * Studio does not save a mesh made by a plugin with the place, so the pieces are uploaded as new meshes, as its own
--     importer does. All of them are up before the model is touched: a failed upload changes nothing.

local AssetService = game:GetService("AssetService")

local Dress = require(script.Parent.Dress)

local Split = {}

type Corner = { p: any, n: any, u: any, c: any }
type Tri = { Corner }
type Mesh = { P: { [any]: Vector3 }, N: { [any]: Vector3 }, U: { [any]: Vector2 }, C: { [any]: Color3 }, A: { [any]: number }, tris: { Tri } }
export type Cut = { limb: string, tris: { Tri } }

-- Who uploaded a mesh. nil: Roblox doesn't say
function Split.ownerOf(content: string): string?
	local ok, owner = pcall(function()
		local id = tonumber(string.match(content, "%d+")) :: number
		local creator = (game:GetService("MarketplaceService") :: any):GetProductInfoAsync(id).Creator
		return (if creator.CreatorType == "Group" then "the group " else "@") .. creator.Name
	end)
	return if ok then owner else nil
end

-- Why a mesh can't be read: whose it is, as Roblox opens a mesh only for its owner and who they share it with.
function Split.refused(part: MeshPart, problem: string): string
	if not string.find(problem, "permission") then
		return part.Name .. ": Roblox didn't open its mesh (" .. problem .. ")."
	end
	return part.Name .. " was uploaded by " .. (Split.ownerOf(part.MeshId) or "another account") .. ", and Roblox lets only them change it. "
		.. "Ask them to share the mesh with you, or split their Blender file (Mastery: Roblox, Rig page) and import it yourself."
end

-- The mesh of a part, in studs from the part's own middle. Studio puts the mesh's zero there, not the middle of the mesh.
local function read(part: MeshPart): Mesh
	local ok, editable = pcall(function()
		return (AssetService :: any):CreateEditableMeshAsync((part :: any).MeshContent)
	end)
	if not ok or not editable then
		error(Split.refused(part, tostring(editable)), 0)
	end
	local mesh: Mesh = { P = {}, N = {}, U = {}, C = {}, A = {}, tris = {} }
	local low, high = Vector3.one * math.huge, Vector3.one * -math.huge
	for _, id in ipairs(editable:GetVertices()) do
		local position = editable:GetPosition(id)
		mesh.P[id] = position
		low, high = low:Min(position), high:Max(position)
	end
	local scale = part.Size / (high - low):Max(Vector3.one * 1e-6) -- a MeshPart stretches its mesh to fill its Size
	for id, position in pairs(mesh.P) do
		mesh.P[id] = position * scale
	end
	for _, id in ipairs(editable:GetNormals()) do
		local normal = editable:GetNormal(id)
		if normal then
			local turned = normal / scale
			mesh.N[id] = if turned.Magnitude > 1e-9 then turned.Unit else normal
		end
	end
	for _, id in ipairs(editable:GetUVs()) do
		mesh.U[id] = editable:GetUV(id)
	end
	for _, id in ipairs(editable:GetColors()) do
		mesh.C[id], mesh.A[id] = editable:GetColor(id), editable:GetColorAlpha(id)
	end
	for index, face in ipairs(editable:GetFaces()) do
		local ps, ns, us, cs = editable:GetFaceVertices(face), editable:GetFaceNormals(face), editable:GetFaceUVs(face), editable:GetFaceColors(face)
		local tri = {}
		for i = 1, 3 do
			tri[i] = { p = ps[i], n = ns[i], u = us[i], c = cs[i] }
		end
		table.insert(mesh.tris, tri)
		if index % 4000 == 0 then
			task.wait()
		end
	end
	editable:Destroy()
	return mesh
end

-- Triangles that hang together, by where their corners are (a seam in the texture is no gap).
local function islands(mesh: Mesh, tris: { Tri }): { { Tri } }
	local above: { [any]: any } = {}
	local function top(key: any): any
		while above[key] ~= key do
			above[key] = above[above[key]]
			key = above[key]
		end
		return key
	end
	local spot, at: { [any]: any } = {}, {}
	local function key(id: any): any
		local found = at[id]
		if not found then
			local p = mesh.P[id]
			local place = Vector3.new(math.round(p.X * 2000), math.round(p.Y * 2000), math.round(p.Z * 2000))
			found = spot[place] or id
			spot[place], at[id] = found, found
			above[found] = above[found] or found
		end
		return found
	end
	for _, tri in ipairs(tris) do
		local first = top(key(tri[1].p))
		above[top(key(tri[2].p))] = first
		above[top(key(tri[3].p))] = top(first)
	end
	local list, of = {}, {}
	for _, tri in ipairs(tris) do
		local root = top(key(tri[1].p))
		if not of[root] then
			of[root] = {}
			table.insert(list, of[root])
		end
		table.insert(of[root], tri)
	end
	return list
end

-- Closes the holes a cut leaves. `edges` run along the cut, as the triangles of this side have them.
local function cap(mesh: Mesh, edges: { { Corner } }, out: { Tri }, facing: Vector3)
	local nextOf: { [any]: { Corner } }, comes = {}, {}
	for _, edge in ipairs(edges) do
		if nextOf[edge[1].p] or comes[edge[2].p] then
			return -- the cut runs through itself: leave it open rather than fill it wrong
		end
		nextOf[edge[1].p], comes[edge[2].p] = edge, true
	end
	local normal = {}
	mesh.N[normal] = facing
	local done = {}
	for _, edge in ipairs(edges) do
		if done[edge[1].p] then
			continue
		end
		local loop: { { Corner } }, step: { Corner }? = {}, edge
		while step and not done[step[1].p] do
			done[step[1].p] = true
			table.insert(loop, step)
			step = nextOf[step[2].p]
		end
		if #loop < 3 or loop[#loop][2].p ~= loop[1][1].p then
			continue -- a cloth with no thickness, not a hole
		end
		local middle, sum = {}, Vector3.zero
		for _, side in ipairs(loop) do
			sum += mesh.P[side[1].p]
		end
		mesh.P[middle] = sum / #loop
		for _, side in ipairs(loop) do
			local a, b = side[1], side[2]
			table.insert(out, { { p = b.p, n = normal, u = a.u, c = a.c }, { p = a.p, n = normal, u = a.u, c = a.c }, { p = middle, n = normal, u = a.u, c = a.c } })
		end
	end
end

-- Cuts at `value` along what `where` measures (rig studs). A piece reaching less than `sliver` over goes whole to its side.
local function divide(mesh: Mesh, tris: { Tri }, where: (Vector3) -> number, value: number, sliver: number, up: Vector3): ({ Tri }, { Tri })
	local lowSide: { Tri }, highSide: { Tri } = {}, {}
	local far: { [any]: number } = {}
	local function off(id: any): number
		local found = far[id]
		if not found then
			found = where(mesh.P[id]) - value
			if math.abs(found) < 1e-4 then
				found = 1e-4 -- no corner exactly on the cut
			end
			far[id] = found
		end
		return found
	end
	for _, island in ipairs(islands(mesh, tris)) do
		local least, most = math.huge, -math.huge
		for _, tri in ipairs(island) do
			for _, corner in ipairs(tri) do
				least, most = math.min(least, off(corner.p)), math.max(most, off(corner.p))
			end
		end
		if math.min(-least, most) <= sliver then
			table.move(island, 1, #island, #(if most > -least then highSide else lowSide) + 1, if most > -least then highSide else lowSide)
			continue
		end
		local made: { [any]: { [any]: any } } = {}
		local function between(a: Corner, b: Corner): Corner
			local swap = off(a.p) > off(b.p) -- the same point whichever triangle asks
			local first, second = if swap then b else a, if swap then a else b
			local t = off(first.p) / (off(first.p) - off(second.p))
			made[first.p] = made[first.p] or {}
			local p = made[first.p][second.p]
			if not p then
				p = {}
				mesh.P[p] = mesh.P[first.p]:Lerp(mesh.P[second.p], t)
				made[first.p][second.p] = p
			end
			local corner: Corner = { p = p, n = nil, u = nil, c = nil }
			if mesh.N[first.n] and mesh.N[second.n] then
				local normal = mesh.N[first.n]:Lerp(mesh.N[second.n], t)
				corner.n = {}
				mesh.N[corner.n] = if normal.Magnitude > 1e-6 then normal.Unit else mesh.N[first.n]
			end
			if mesh.U[first.u] and mesh.U[second.u] then
				corner.u = {}
				mesh.U[corner.u] = mesh.U[first.u]:Lerp(mesh.U[second.u], t)
			end
			if mesh.C[first.c] and mesh.C[second.c] then
				corner.c = {}
				mesh.C[corner.c] = mesh.C[first.c]:Lerp(mesh.C[second.c], t)
				mesh.A[corner.c] = mesh.A[first.c] + (mesh.A[second.c] - mesh.A[first.c]) * t
			end
			return corner
		end
		local lowEdges, highEdges = {}, {}
		for _, tri in ipairs(island) do
			local count = 0
			for _, corner in ipairs(tri) do
				count += if off(corner.p) > 0 then 1 else 0
			end
			if count == 0 or count == 3 then
				table.insert(if count == 3 then highSide else lowSide, tri)
				continue
			end
			local turn = 1 -- the corner alone on its side comes first
			for i = 1, 3 do
				if (off(tri[i].p) > 0) == (count == 1) then
					turn = i
				end
			end
			local a, b, c = tri[turn], tri[turn % 3 + 1], tri[(turn + 1) % 3 + 1]
			local ab, ac = between(a, b), between(a, c)
			local alone, rest = if count == 1 then highSide else lowSide, if count == 1 then lowSide else highSide
			table.insert(alone, { a, ab, ac })
			table.insert(rest, { ab, b, c })
			table.insert(rest, { ab, c, ac })
			table.insert(if count == 1 then highEdges else lowEdges, { ab, ac })
			table.insert(if count == 1 then lowEdges else highEdges, { ac, ab })
		end
		cap(mesh, lowEdges, lowSide, up)
		cap(mesh, highEdges, highSide, -up)
	end
	return lowSide, highSide
end

-- What each limb gets of a part. kind: "arms" or "legs" (as Dress.spans says it).
function Split.plan(part: MeshPart, rig: Model, kind: string): (Mesh, { Cut })
	local mesh = read(part)
	local frame, size = Dress.rigFrame(rig)
	local toRig = frame:ToObjectSpace(part.CFrame)
	local function x(p: Vector3): number
		return (toRig * p).X / size
	end
	local function y(p: Vector3): number
		return (toRig * p).Y / size
	end
	local right, up = toRig:VectorToObjectSpace(Vector3.xAxis), toRig:VectorToObjectSpace(Vector3.yAxis)
	local cuts: { Cut } = {}
	local function add(limb: string, tris: { Tri })
		if #tris > 0 then
			table.insert(cuts, { limb = limb, tris = tris })
		end
	end
	if kind == "arms" then
		local left, rest = divide(mesh, mesh.tris, x, -1, 0.25, right)
		local middle, rightArm = divide(mesh, rest, x, 1, 0.25, right)
		add("Left Arm", left)
		add("Torso", middle)
		add("Right Arm", rightArm)
	else
		local low, high = divide(mesh, mesh.tris, y, 2, 0.6, up) -- a waistband stays on the legs, a whole top does not
		local left, rightLeg = divide(mesh, low, x, 0, 0.15, right)
		add("Left Leg", left)
		add("Torso", high)
		add("Right Leg", rightLeg)
	end
	return mesh, cuts
end

-- A new mesh from some of the triangles, about its own middle. -> mesh, middle, size
local function build(mesh: Mesh, tris: { Tri }): (any, Vector3, Vector3)
	local low, high = Vector3.one * math.huge, Vector3.one * -math.huge
	for _, tri in ipairs(tris) do
		for _, corner in ipairs(tri) do
			low, high = low:Min(mesh.P[corner.p]), high:Max(mesh.P[corner.p])
		end
	end
	local middle = (low + high) / 2
	local editable = (AssetService :: any):CreateEditableMesh()
	assert(editable, "Studio has no memory left for the pieces.")
	local P, N, U, C = {}, {}, {}, {}
	for index, tri in ipairs(tris) do
		local ids, normals, uvs, colors = {}, {}, {}, {}
		for i, corner in ipairs(tri) do
			P[corner.p] = P[corner.p] or editable:AddVertex(mesh.P[corner.p] - middle)
			ids[i] = P[corner.p]
			if corner.n and mesh.N[corner.n] then
				N[corner.n] = N[corner.n] or editable:AddNormal(mesh.N[corner.n])
				table.insert(normals, N[corner.n])
			end
			if corner.u and mesh.U[corner.u] then
				U[corner.u] = U[corner.u] or editable:AddUV(mesh.U[corner.u])
				table.insert(uvs, U[corner.u])
			end
			if corner.c and mesh.C[corner.c] then
				C[corner.c] = C[corner.c] or editable:AddColor(mesh.C[corner.c], mesh.A[corner.c] or 1)
				table.insert(colors, C[corner.c])
			end
		end
		if ids[1] ~= ids[2] and ids[2] ~= ids[3] and ids[1] ~= ids[3] then
			local face = editable:AddTriangle(ids[1], ids[2], ids[3])
			if #normals == 3 then
				editable:SetFaceNormals(face, normals)
			end
			if #uvs == 3 then
				editable:SetFaceUVs(face, uvs)
			end
			if #colors == 3 then
				editable:SetFaceColors(face, colors)
			end
		end
		if index % 4000 == 0 then
			task.wait()
		end
	end
	return editable, middle, high - low
end

-- Uploads a mesh to whoever owns the place (a group's place can't use a member's own meshes). -> its Content
function Split.upload(editable: any, name: string): any
	local options: { [string]: any } = { Name = string.sub(name, 1, 50), Description = "Split left / right by Mastery" }
	if game.CreatorType == Enum.CreatorType.Group and game.CreatorId > 0 then
		options.CreatorId, options.CreatorType = game.CreatorId, Enum.AssetCreatorType.Group
	end
	for try = 1, 3 do
		local ok, result = pcall(function()
			return (AssetService :: any):CreatePlatformContentAsync(editable, Enum.AssetType.Mesh, options)
		end)
		if ok then
			return result
		end
		local problem: any = if typeof(result) == "table" then result else { Code = "", Message = tostring(result) }
		if problem.Code == "NotAllowed" then
			error("Studio doesn't let plugins upload yet. In File > Studio Settings, search for \"Allow Local Plugins To Create Assets\", turn it on, and press this again.", 0)
		elseif try < 3 and problem.Code == "RateLimited" and (problem.RetryAfter or 60) <= 60 then
			task.wait(problem.RetryAfter or 30)
		elseif try < 3 and problem.Code == "UploadFailed" and problem.Retryable then
			task.wait(3)
		else
			error("Roblox didn't take " .. name .. ": " .. tostring(problem.Message), 0)
		end
	end
	return nil
end

export type Job = { part: MeshPart, pieces: { MeshPart }, limbs: { string } }

-- Makes the pieces of one part, uploaded and ready, without touching the model. nil: there is nothing to split in it.
function Split.make(part: MeshPart, rig: Model, kind: string, upload: ((any, string) -> any)?): Job?
	local mesh, cuts = Split.plan(part, rig, kind)
	if #cuts < 2 then
		return nil
	end
	local job: Job = { part = part, pieces = {}, limbs = {} }
	local built = {}
	for _, cut in ipairs(cuts) do
		local editable, middle, size = build(mesh, cut.tris)
		table.insert(built, { limb = cut.limb, editable = editable, middle = middle, size = size, name = part.Name .. " " .. (string.gsub(cut.limb, " %a+$", "")) })
	end
	for _, item in ipairs(built) do
		local content = (upload or Split.upload)(item.editable, item.name)
		local fresh: any, problem: any = nil, nil
		for try = 1, 5 do -- a new asset can take a moment before it loads
			local ok, result = pcall(function()
				return (AssetService :: any):CreateMeshPartAsync(content, { CollisionFidelity = part.CollisionFidelity, RenderFidelity = part.RenderFidelity })
			end)
			if ok then
				fresh = result
				break
			end
			problem = result
			task.wait(try)
		end
		assert(fresh, item.name .. " is uploaded but doesn't load yet (" .. tostring(problem) .. "). Nothing was changed; try again in a minute.")
		local piece = part:Clone()
		for _, child in ipairs(piece:GetDescendants()) do
			if child:IsA("JointInstance") or child:IsA("WeldConstraint") or child:IsA("Constraint") or child:IsA("Bone") then
				child:Destroy()
			elseif child:IsA("Attachment") and child.Parent == piece then
				child.CFrame = CFrame.new(-item.middle) * child.CFrame
			end
		end
		piece.Name = item.name
		piece:ApplyMesh(fresh)
		piece.Size = item.size
		piece.CFrame = part.CFrame * CFrame.new(item.middle)
		table.insert(job.pieces, piece)
		table.insert(job.limbs, item.limb)
	end
	return job
end

-- Puts the pieces where the part was, each on its limb. For one undo step.
function Split.place(job: Job, rig: Model)
	local home = job.part.Parent
	job.part.Parent = nil
	for index, piece in ipairs(job.pieces) do
		piece.Anchored, piece.CanCollide, piece.Massless = false, false, true
		piece.Parent = home
		local weld = Instance.new("WeldConstraint")
		weld.Name = "RigKitWeld"
		weld.Part0, weld.Part1 = rig:FindFirstChild(job.limbs[index]) :: BasePart, piece
		weld.Parent = piece
	end
end

return Split
