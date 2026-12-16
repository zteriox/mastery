--!strict
-- One click: a character model that came in as loose pieces (hair, coat, sleeves, shoes...) welded onto an R6 rig,
-- each piece to the body part it sits on.
--   * Position decides, not names: imported models often have left / right swapped or named at random. Names only
--     settle what position can't (long hair is still Head, a sword in the hand's reach is still held).
--   * The model is measured first (middle, feet, size, front) from its mirrored pairs, so it may stand anywhere,
--     turned, or at another scale.
--   * Anything standing beside the body (a sword on display) is left loose for "Weld to…".

local Rig = require(script.Parent.Rig)

local Dress = {}

export type Piece = { part: BasePart, c: Vector3, h: Vector3, limb: string?, sure: boolean }
export type Fit = { frame: CFrame, scale: number, notes: { string } }

Dress.LIMBS = { "Head", "Torso", "Left Arm", "Right Arm", "Left Leg", "Right Leg" }

-- R6 at rest, measured from between the feet, facing -Z (so the right side is +X).
local BOX: { [string]: { c: Vector3, s: Vector3 } } = {
	["Head"] = { c = Vector3.new(0, 4.5, 0), s = Vector3.new(1, 1, 1) },
	["Torso"] = { c = Vector3.new(0, 3, 0), s = Vector3.new(2, 2, 1) },
	["Left Arm"] = { c = Vector3.new(-1.5, 3, 0), s = Vector3.new(1, 2, 1) },
	["Right Arm"] = { c = Vector3.new(1.5, 3, 0), s = Vector3.new(1, 2, 1) },
	["Left Leg"] = { c = Vector3.new(-0.5, 1, 0), s = Vector3.new(1, 2, 1) },
	["Right Leg"] = { c = Vector3.new(0.5, 1, 0), s = Vector3.new(1, 2, 1) },
}

local function set(words: string): { [string]: boolean }
	local out = {}
	for w in string.gmatch(words, "%S+") do
		out[w] = true
	end
	return out
end
local HEAD = set("head hair bangs hat cap helmet helm crown beard mustache moustache eye eyes brow brows eyebrow "
	.. "eyebrows eyelash eyelashes ear ears earring earrings mouth nose face mask glasses horn horns teeth tongue")
local BODY = set("torso chest body coat cape cloak jacket shirt vest belt necklace scarf tie backpack")
local HUNG = set("holster pouch sheath scabbard wing wings tail backpack quiver") -- worn on the body, wherever they reach
local WEAPON = set("sword blade katana gun rifle pistol weapon axe scythe spear staff dagger knife hammer shield")
local FRONT = set("beard mustache moustache nose eye eyes brow brows eyebrow eyebrows mouth face mask glasses tie "
	.. "buckle teeth necklace")
local BACK = set("hair coat cape cloak backpack wing wings tail quiver")

-- "Shoe_L2" → shoe, l
local function has(name: string, words: { [string]: boolean }): boolean
	local spaced = string.gsub(name, "(%l)(%u)", "%1 %2")
	for w in string.gmatch(string.lower(spaced), "%a+") do
		if words[w] then
			return true
		end
	end
	return false
end

function Dress.isR6(model: Instance?): boolean
	if not model or not model:IsA("Model") or not Rig.isRig(model) then
		return false
	end
	for _, n in ipairs(Dress.LIMBS) do
		local p = model:FindFirstChild(n)
		if not p or not p:IsA("BasePart") then
			return false
		end
	end
	return true
end

-- Where an R6 rig stands, as a frame between its feet, and its size next to a standard one.
function Dress.rigFrame(rig: Model): (CFrame, number)
	local torso = rig:FindFirstChild("Torso") :: BasePart
	local scale = torso.Size.Y / 2
	return torso.CFrame * CFrame.new(0, -3 * scale, 0), scale
end

-- A piece's middle and half size along a frame's axes, in R6 studs.
local function measure(parts: { BasePart }, frame: CFrame, scale: number): { Piece }
	local out = {}
	for _, p in ipairs(parts) do
		local rel = frame:ToObjectSpace(p.CFrame)
		local r, u, b = rel.RightVector, rel.UpVector, rel.LookVector
		local s = p.Size / 2
		local h = Vector3.new(
			math.abs(r.X) * s.X + math.abs(u.X) * s.Y + math.abs(b.X) * s.Z,
			math.abs(r.Y) * s.X + math.abs(u.Y) * s.Y + math.abs(b.Y) * s.Z,
			math.abs(r.Z) * s.X + math.abs(u.Z) * s.Y + math.abs(b.Z) * s.Z)
		table.insert(out, { part = p, c = rel.Position / scale, h = h / scale, limb = nil, sure = true })
	end
	return out
end

local function median(list: { number }): number
	if #list == 0 then
		return 0
	end
	table.sort(list)
	return list[math.ceil(#list / 2)]
end

-- Mirror pairs about x = x0, and how well the pieces mirror there.
local function mirror(ps: { Piece }, x0: number, tol: number): (number, { any })
	local score, pairsFound, used = 0, {}, {}
	for i, a in ipairs(ps) do
		if math.abs(a.c.X - x0) <= tol then
			score += 1
		elseif not used[i] then
			for j = i + 1, #ps do
				local b = ps[j]
				if not used[j] and math.abs(a.c.X + b.c.X - 2 * x0) <= tol * 2 and math.abs(a.c.Y - b.c.Y) <= tol
					and math.abs(a.c.Z - b.c.Z) <= tol and (a.h - b.h).Magnitude <= tol then
					used[i], used[j] = true, true
					score += 4
					table.insert(pairsFound, { a = a, b = b, gap = math.abs(a.c.X - b.c.X) })
					break
				end
			end
		end
	end
	return score, pairsFound
end

-- Find the body in a standing model: its middle, feet, size and front.
function Dress.fit(parts: { BasePart }): Fit
	local notes = {}
	-- the way most pieces are turned, flattened to a turn around the vertical
	local turn, votes = CFrame.identity, 0
	for _, p in ipairs(parts) do
		local n = 0
		for _, q in ipairs(parts) do
			if p.CFrame.LookVector:Dot(q.CFrame.LookVector) > 0.999 and p.CFrame.UpVector:Dot(q.CFrame.UpVector) > 0.999 then
				n += 1
			end
		end
		if n > votes then
			turn, votes = p.CFrame.Rotation, n
		end
	end
	local flat = Vector3.new(turn.LookVector.X, 0, turn.LookVector.Z)
	if flat.Magnitude < 0.5 then
		flat = Vector3.new(turn.UpVector.X, 0, turn.UpVector.Z)
	end
	local base = CFrame.lookAt(Vector3.zero, flat.Unit)

	-- the middle: where the most pieces mirror; tried both ways round, as the width may run along either axis
	local best = { score = -1 } :: any
	for _, yaw in ipairs({ 0, math.pi / 2 }) do
		local frame = base * CFrame.Angles(0, yaw, 0)
		local ps = measure(parts, frame, 1)
		local lo, hi = math.huge, -math.huge
		for _, p in ipairs(ps) do
			lo, hi = math.min(lo, p.c.Y - p.h.Y), math.max(hi, p.c.Y + p.h.Y)
		end
		local tol = (hi - lo) * 0.012
		local tries = {}
		for i, a in ipairs(ps) do
			table.insert(tries, a.c.X)
			for j = i + 1, #ps do
				if (a.h - ps[j].h).Magnitude <= tol and math.abs(a.c.Y - ps[j].c.Y) <= tol then
					table.insert(tries, (a.c.X + ps[j].c.X) / 2)
				end
			end
		end
		for _, x0 in ipairs(tries) do
			local score, found = mirror(ps, x0, tol)
			if score > best.score then
				best = { score = score, frame = frame, ps = ps, x0 = x0, pairs = found, tol = tol }
			end
		end
	end

	-- the size: an R6 rig's arms are 3 apart and its legs 1, so the pairs give it away
	local scale, agree = 1, 0
	for _, p in ipairs(best.pairs) do
		for _, gap in ipairs({ 3, 1 }) do
			local s = p.gap / gap
			local arms, legs = 0, 0
			for _, q in ipairs(best.pairs) do
				if math.abs(q.gap / s - 3) < 0.35 then
					arms += 1
				elseif math.abs(q.gap / s - 1) < 0.2 then
					legs += 1
				end
			end
			local n = arms + legs + (if arms > 0 and legs > 0 then 2 else 0)
			if n > agree or (n == agree and math.abs(math.log(s)) < math.abs(math.log(scale))) then
				scale, agree = s, n
			end
		end
	end
	local torso: Piece? = nil
	for _, p in ipairs(best.ps) do
		if has(p.part.Name, set("torso chest body")) and math.abs(p.c.X - best.x0) <= best.tol * 3 then
			torso = p
		end
	end
	if agree < 2 then
		if torso then
			scale = (torso :: Piece).h.X -- an R6 torso is 2 wide
		else
			scale = 1
			table.insert(notes, "couldn't measure its size, took it as R6 size")
		end
	end
	if math.abs(scale - 1) < 0.12 then
		scale = 1
	end

	-- the feet: the bottom of the leg pairs, unless the torso or arms say the legs are cut short
	local feet, high, arm = math.huge, nil :: number?, nil :: any
	for _, q in ipairs(best.pairs) do
		if math.abs(q.gap / scale - 1) < 0.2 then
			feet = math.min(feet, q.a.c.Y - q.a.h.Y)
		elseif math.abs(q.gap / scale - 3) < 0.35 and (not arm or q.a.h.Y > arm.a.h.Y) then
			arm = q
		end
	end
	if torso then
		high = (torso :: Piece).c.Y - 3 * scale
	elseif arm then
		high = arm.a.c.Y - 3 * scale
	end
	local ground = math.huge
	for _, p in ipairs(best.ps) do
		if math.abs(p.c.X - best.x0) < 2 * scale then
			ground = math.min(ground, p.c.Y - p.h.Y)
		end
	end
	local y0 = if feet < math.huge then feet else (high or ground)
	if high and math.abs(y0 - high) > 0.4 * scale then
		y0 = high
	end

	-- depth and front: toes, faces and belts point forward, hair and capes back
	local depths = {}
	for _, q in ipairs(best.pairs) do
		table.insert(depths, q.a.c.Z)
	end
	if torso then
		table.insert(depths, (torso :: Piece).c.Z)
	end
	if #depths == 0 then
		for _, p in ipairs(best.ps) do
			table.insert(depths, p.c.Z)
		end
	end
	local z0 = median(depths)
	local front = 0
	for _, p in ipairs(best.ps) do
		local dz = (p.c.Z - z0) / scale
		local low = (p.c.Y - y0) / scale < 0.6 and math.abs(p.c.X - best.x0) / scale < 1.2
		if low and math.abs(dz) > 0.05 then
			front += if dz < 0 then 2 else -2
		elseif math.abs(dz) > 0.1 then
			if has(p.part.Name, FRONT) then
				front += if dz < 0 then 1 else -1
			elseif has(p.part.Name, BACK) then
				front += if dz < 0 then -1 else 1
			end
		end
	end
	if front == 0 then
		table.insert(notes, "couldn't tell its front; if left and right are swapped, undo and stand an R6 rig in it first")
	end
	local frame = best.frame * CFrame.new(best.x0, y0, z0)
	if front < 0 then
		frame *= CFrame.Angles(0, math.pi, 0)
	end
	return { frame = frame, scale = scale, notes = notes }
end

-- Which body part a spot in front view belongs to (nil = beside the body).
local function zone(x: number, y: number): string?
	local ax = math.abs(x)
	local side = if x < 0 then "Left " else "Right "
	if ax > 2.4 then
		return nil
	elseif y >= 4.6 or (y >= 4 and ax <= 1.25) then
		return "Head"
	elseif y >= 2 then
		return if ax <= 1 then "Torso" else side .. "Arm"
	elseif ax <= (if y >= 1.6 then 1.25 else 1.6) then
		return side .. "Leg"
	end
	return side .. "Arm"
end

-- The body part a piece goes on, from where it sits in front view; nil = leave it loose.
function Dress.classify(p: Piece): (string?, boolean)
	local name = p.part.Name
	local x1, x2 = p.c.X - p.h.X, p.c.X + p.h.X
	local across = x1 < 0 and x2 > 0 and math.min(-x1, x2) >= 0.3 * math.max(-x1, x2)
	local held = math.abs(math.abs(p.c.X) - 1.5) < 0.7
	if has(name, WEAPON) and not across then
		return if held then (if p.c.X < 0 then "Left Arm" else "Right Arm") else nil, true
	end

	local count: { [string]: number }, beside, N = {}, 0, 24
	for i = 1, N do
		for j = 1, N do
			local z = zone(x1 + (i - 0.5) / N * 2 * p.h.X, p.c.Y - p.h.Y + (j - 0.5) / N * 2 * p.h.Y)
			if not z then
				beside += 1
			else
				if across and z ~= "Head" then
					z = "Torso" -- a piece on both sides can't follow one arm or leg
				end
				count[z :: string] = (count[z :: string] or 0) + 1
			end
		end
	end
	if has(name, HUNG) then
		return "Torso", true
	end
	if beside >= N * N / 2 and not across then
		return nil, true
	end
	local limb, n = "Torso", 0
	for _, l in ipairs(Dress.LIMBS) do
		if (count[l] or 0) > n then
			limb, n = l, count[l]
		end
	end
	if has(name, HEAD) and p.c.Y + p.h.Y > 3.8 and (across or limb == "Torso") then
		return "Head", true
	elseif limb == "Head" and has(name, BODY) and not has(name, HEAD) and p.c.Y - p.h.Y < 4 then
		return "Torso", true
	end
	return limb, n >= 0.55 * (N * N - beside)
end

local function newPart(model: Model, name: string, size: Vector3, cf: CFrame): Part
	local p = Instance.new("Part")
	p.Name = name
	p.Size = size
	p.CFrame = cf
	p.TopSurface, p.BottomSurface = Enum.SurfaceType.Smooth, Enum.SurfaceType.Smooth
	p.Color = Color3.fromRGB(163, 162, 165)
	p.Parent = model
	return p
end

-- A plain R6 rig standing on frame (joints as Roblox's own R6 characters have them).
function Dress.buildRig(name: string, frame: CFrame): Model
	local model = Instance.new("Model")
	model.Name = name
	local at = frame * CFrame.new(0, 3, 0)
	local root = newPart(model, "HumanoidRootPart", Vector3.new(2, 2, 1), at)
	root.Transparency = 1
	root.CanCollide = false
	local body: { [string]: Part } = { HumanoidRootPart = root }
	for _, n in ipairs(Dress.LIMBS) do
		local size = if n == "Head" then Vector3.new(2, 1, 1) else BOX[n].s
		body[n] = newPart(model, n, size, frame * CFrame.new(BOX[n].c))
		body[n].CanCollide = n == "Head" or n == "Torso"
	end
	local mesh = Instance.new("SpecialMesh")
	mesh.MeshType = Enum.MeshType.Head
	mesh.Scale = Vector3.new(1.25, 1.25, 1.25)
	mesh.Parent = body.Head

	local function joint(jname: string, p0: string, p1: string, c0: CFrame, c1: CFrame)
		local m = Instance.new("Motor6D")
		m.Name = jname
		m.Part0, m.Part1 = body[p0], body[p1]
		m.C0, m.C1 = c0, c1
		m.MaxVelocity = 0.1
		m.Parent = body[p0]
	end
	local up = CFrame.fromMatrix(Vector3.zero, Vector3.new(-1, 0, 0), Vector3.new(0, 0, 1), Vector3.new(0, 1, 0))
	local right = CFrame.Angles(0, math.pi / 2, 0)
	local left = CFrame.Angles(0, -math.pi / 2, 0)
	joint("RootJoint", "HumanoidRootPart", "Torso", up, up)
	joint("Neck", "Torso", "Head", CFrame.new(0, 1, 0) * up, CFrame.new(0, -0.5, 0) * up)
	joint("Right Shoulder", "Torso", "Right Arm", CFrame.new(1, 0.5, 0) * right, CFrame.new(-0.5, 0.5, 0) * right)
	joint("Left Shoulder", "Torso", "Left Arm", CFrame.new(-1, 0.5, 0) * left, CFrame.new(0.5, 0.5, 0) * left)
	joint("Right Hip", "Torso", "Right Leg", CFrame.new(1, -1, 0) * right, CFrame.new(0.5, 1, 0) * right)
	joint("Left Hip", "Torso", "Left Leg", CFrame.new(-1, -1, 0) * left, CFrame.new(-0.5, 1, 0) * left)

	for _, side in ipairs({ "Right", "Left" }) do
		local att = Instance.new("Attachment")
		att.Name = side .. "GripAttachment"
		att.CFrame = CFrame.new(0, -1, 0)
		att.Parent = body[side .. " Arm"]
	end
	local hum = Instance.new("Humanoid")
	hum.RigType = Enum.HumanoidRigType.R6
	hum.Parent = model
	Instance.new("Animator").Parent = hum
	model.PrimaryPart = root
	return model
end

-- Is a body part's whole box inside the pieces welded to it?
local function covered(limb: string, ps: { Piece }): boolean
	local box, inside, N = BOX[limb], 0, 6
	for i = 0, N - 1 do
		for j = 0, N - 1 do
			for k = 0, N - 1 do
				local at = box.c + box.s * (Vector3.new(i + 0.5, j + 0.5, k + 0.5) / N - Vector3.new(0.5, 0.5, 0.5))
				for _, p in ipairs(ps) do
					local d = at - p.c
					if p.limb == limb and math.abs(d.X) <= p.h.X + 0.05 and math.abs(d.Y) <= p.h.Y + 0.05
						and math.abs(d.Z) <= p.h.Z + 0.05 then
						inside += 1
						break
					end
				end
			end
		end
	end
	return inside >= 0.9 * N ^ 3
end

-- An R6 rig the model already stands in, if any.
function Dress.rigAround(parts: { BasePart }): Model?
	local mid = Vector3.zero
	for _, p in ipairs(parts) do
		mid += p.Position / #parts
	end
	local best: Model?, dist = nil, 2
	for _, d in ipairs(workspace:GetDescendants()) do
		if d:IsA("Model") and Dress.isR6(d) then
			local torso = d:FindFirstChild("Torso") :: BasePart
			local gap = (torso.Position - mid).Magnitude
			if gap < dist * torso.Size.Y / 2 then
				best, dist = d, gap / (torso.Size.Y / 2)
			end
		end
	end
	return best
end

export type Result = { rig: Model, built: boolean, outfit: Model, pieces: { Piece }, loose: { BasePart },
	unsure: { BasePart }, hidden: { string }, notes: { string } }

-- Weld the pieces of `sources` onto rig (nil: the R6 rig they stand in, else a new one built around them).
function Dress.run(sources: { Instance }, rig: Model?, hide: boolean): Result
	local parts: { BasePart }, seen = {}, {}
	for _, s in ipairs(sources) do
		local list = s:GetDescendants()
		table.insert(list, s)
		for _, d in ipairs(list) do
			if d:IsA("BasePart") and not seen[d] and not (rig and d.Parent == rig) then
				seen[d] = true
				table.insert(parts, d)
			end
		end
	end
	assert(#parts >= 2, "Select the whole character model, with its pieces inside.")

	-- measure the model; a rig it already stands in is the better ruler, and then nothing moves
	local around = Dress.rigAround(parts)
	local here = around ~= nil and (rig == nil or rig == around)
	local notes: { string } = {}
	local frame: CFrame, scale: number
	if here then
		rig = around
		frame, scale = Dress.rigFrame(around :: Model)
	else
		local fit = Dress.fit(parts)
		frame, scale, notes = fit.frame, fit.scale, fit.notes
	end
	local pieces, worn, loose, unsure = measure(parts, frame, scale), {}, {}, {}
	for _, p in ipairs(pieces) do
		p.limb, p.sure = Dress.classify(p)
		if p.limb then
			table.insert(worn, p)
			if not p.sure then
				table.insert(unsure, p.part)
			end
		else
			table.insert(loose, p.part)
		end
	end
	assert(#worn > 0, "None of its pieces sit on a body; is it standing up?")

	local built = rig == nil
	local name = sources[1].Name
	if not rig then
		-- into the workspace before any piece moves into it: from outside, Ctrl+Z could not bring the pieces back
		local new = Dress.buildRig(name .. " R6", frame)
		new.Parent = workspace
		rig = new
	end
	local model = rig :: Model
	local goal, size = Dress.rigFrame(model)
	if built then
		size = 1
	end

	for _, p in ipairs(parts) do -- old welds would tie one limb's pieces to another's
		for _, j in ipairs(p:GetJoints()) do
			if j:IsA("JointInstance") or j:IsA("WeldConstraint") then
				j.Parent = nil
			end
		end
	end
	local k = size / scale
	if not here then
		local to = {}
		for _, p in ipairs(parts) do
			local rel = frame:ToObjectSpace(p.CFrame)
			to[p] = goal * CFrame.new(rel.Position * k) * rel.Rotation
		end
		for _, p in ipairs(parts) do
			if math.abs(k - 1) > 1e-3 then
				p.Size *= k
			end
			p.CFrame = to[p]
		end
	end

	local outfit = Instance.new("Model")
	outfit.Name = name
	outfit:SetAttribute("RigKitOutfit", true) -- Weld reads this: its pieces are picked one by one
	outfit.Parent = model
	for _, p in ipairs(worn) do
		local part = p.part
		part.Parent = outfit
		part.Anchored = false
		part.CanCollide = false
		part.Massless = true
		local w = Instance.new("WeldConstraint")
		w.Name = "RigKitWeld"
		w.Part0, w.Part1 = model:FindFirstChild(p.limb :: string) :: BasePart, part
		w.Parent = part
	end
	for _, s in ipairs(sources) do -- an emptied model goes; one still holding a loose weapon stays
		if s:IsA("Model") and s ~= model and not s:FindFirstChildWhichIsA("BasePart", true) then
			s.Parent = nil
		end
	end

	local hidden = {}
	if hide then
		for _, n in ipairs(Dress.LIMBS) do
			if covered(n, worn) then
				local limb = model:FindFirstChild(n) :: BasePart
				limb.Transparency = 1
				for _, d in ipairs(limb:GetChildren()) do
					if d:IsA("Decal") then
						d.Transparency = 1
					end
				end
				table.insert(hidden, n)
			end
		end
	end
	return { rig = model, built = built, outfit = outfit, pieces = worn, loose = loose, unsure = unsure,
		hidden = hidden, notes = notes }
end

return Dress
