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

export type Piece = { part: BasePart, c: Vector3, h: Vector3, limb: string?, sure: boolean, spans: string? }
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
	local found = {}
	for word in string.gmatch(words, "%S+") do
		found[word] = true
	end
	return found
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
	for word in string.gmatch(string.lower(spaced), "%a+") do
		if words[word] then
			return true
		end
	end
	return false
end

function Dress.isR6(model: Instance?): boolean
	if not model or not model:IsA("Model") or not model:FindFirstChildOfClass("Humanoid") then -- not isRig: a redo can lose its PrimaryPart
		return false
	end
	for _, limb in ipairs(Dress.LIMBS) do
		local part = model:FindFirstChild(limb)
		if not part or not part:IsA("BasePart") then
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
	local pieces = {}
	for _, part in ipairs(parts) do
		local relative = frame:ToObjectSpace(part.CFrame)
		local right, up, back = relative.RightVector, relative.UpVector, relative.LookVector
		local halfSize = part.Size / 2
		local half = Vector3.new(
			math.abs(right.X) * halfSize.X + math.abs(up.X) * halfSize.Y + math.abs(back.X) * halfSize.Z,
			math.abs(right.Y) * halfSize.X + math.abs(up.Y) * halfSize.Y + math.abs(back.Y) * halfSize.Z,
			math.abs(right.Z) * halfSize.X + math.abs(up.Z) * halfSize.Y + math.abs(back.Z) * halfSize.Z)
		table.insert(pieces, { part = part, c = relative.Position / scale, h = half / scale, limb = nil, sure = true })
	end
	return pieces
end

local function median(list: { number }): number
	if #list == 0 then
		return 0
	end
	table.sort(list)
	return list[math.ceil(#list / 2)]
end

-- Mirror pairs about x = x0, and how well the pieces mirror there.
local function mirror(pieces: { Piece }, middleX: number, tolerance: number): (number, { any })
	local score, pairsFound, used = 0, {}, {}
	for i, piece in ipairs(pieces) do
		if math.abs(piece.c.X - middleX) <= tolerance then
			score += 1
		elseif not used[i] then
			for j = i + 1, #pieces do
				local other = pieces[j]
				if not used[j] and math.abs(piece.c.X + other.c.X - 2 * middleX) <= tolerance * 2 and math.abs(piece.c.Y - other.c.Y) <= tolerance
					and math.abs(piece.c.Z - other.c.Z) <= tolerance and (piece.h - other.h).Magnitude <= tolerance then
					used[i], used[j] = true, true
					score += 4
					table.insert(pairsFound, { a = piece, b = other, gap = math.abs(piece.c.X - other.c.X) })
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
	for _, part in ipairs(parts) do
		local alike = 0
		for _, other in ipairs(parts) do
			if part.CFrame.LookVector:Dot(other.CFrame.LookVector) > 0.999 and part.CFrame.UpVector:Dot(other.CFrame.UpVector) > 0.999 then
				alike += 1
			end
		end
		if alike > votes then
			turn, votes = part.CFrame.Rotation, alike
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
		local pieces = measure(parts, frame, 1)
		local bottom, top = math.huge, -math.huge
		for _, piece in ipairs(pieces) do
			bottom, top = math.min(bottom, piece.c.Y - piece.h.Y), math.max(top, piece.c.Y + piece.h.Y)
		end
		local tolerance = (top - bottom) * 0.012
		local tries = {}
		for i, candidate in ipairs(pieces) do
			table.insert(tries, candidate.c.X)
			for j = i + 1, #pieces do
				if (candidate.h - pieces[j].h).Magnitude <= tolerance and math.abs(candidate.c.Y - pieces[j].c.Y) <= tolerance then
					table.insert(tries, (candidate.c.X + pieces[j].c.X) / 2)
				end
			end
		end
		for _, middleX in ipairs(tries) do
			local score, found = mirror(pieces, middleX, tolerance)
			if score > best.score then
				best = { score = score, frame = frame, ps = pieces, x0 = middleX, pairs = found, tol = tolerance }
			end
		end
	end

	-- the size: an R6 rig's arms are 3 apart and its legs 1, so the pairs give it away
	local scale, agree = 1, 0
	for _, pair in ipairs(best.pairs) do
		for _, gap in ipairs({ 3, 1 }) do
			local unit = pair.gap / gap
			local arms, legs = 0, 0
			for _, other in ipairs(best.pairs) do
				if math.abs(other.gap / unit - 3) < 0.35 then
					arms += 1
				elseif math.abs(other.gap / unit - 1) < 0.2 then
					legs += 1
				end
			end
			local agreeing = arms + legs + (if arms > 0 and legs > 0 then 2 else 0)
			if agreeing > agree or (agreeing == agree and math.abs(math.log(unit)) < math.abs(math.log(scale))) then
				scale, agree = unit, agreeing
			end
		end
	end
	local torso: Piece? = nil
	for _, piece in ipairs(best.ps) do
		if has(piece.part.Name, set("torso chest body")) and math.abs(piece.c.X - best.x0) <= best.tol * 3 then
			torso = piece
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
	for _, pair in ipairs(best.pairs) do
		if math.abs(pair.gap / scale - 1) < 0.2 then
			feet = math.min(feet, pair.a.c.Y - pair.a.h.Y)
		elseif math.abs(pair.gap / scale - 3) < 0.35 and (not arm or pair.a.h.Y > arm.a.h.Y) then
			arm = pair
		end
	end
	if torso then
		high = (torso :: Piece).c.Y - 3 * scale
	elseif arm then
		high = arm.a.c.Y - 3 * scale
	end
	local ground = math.huge
	for _, piece in ipairs(best.ps) do
		if math.abs(piece.c.X - best.x0) < 2 * scale then
			ground = math.min(ground, piece.c.Y - piece.h.Y)
		end
	end
	local footY = if feet < math.huge then feet else (high or ground)
	if high and math.abs(footY - high) > 0.4 * scale then
		footY = high
	end

	-- depth and front: toes, faces and belts point forward, hair and capes back
	local depths = {}
	for _, pair in ipairs(best.pairs) do
		table.insert(depths, pair.a.c.Z)
	end
	if torso then
		table.insert(depths, (torso :: Piece).c.Z)
	end
	if #depths == 0 then
		for _, piece in ipairs(best.ps) do
			table.insert(depths, piece.c.Z)
		end
	end
	local middleZ = median(depths)
	local front = 0
	for _, piece in ipairs(best.ps) do
		local depth = (piece.c.Z - middleZ) / scale
		local isLow = (piece.c.Y - footY) / scale < 0.6 and math.abs(piece.c.X - best.x0) / scale < 1.2
		if isLow and math.abs(depth) > 0.05 then
			front += if depth < 0 then 2 else -2
		elseif math.abs(depth) > 0.1 then
			if has(piece.part.Name, FRONT) then
				front += if depth < 0 then 1 else -1
			elseif has(piece.part.Name, BACK) then
				front += if depth < 0 then -1 else 1
			end
		end
	end
	if front == 0 then
		table.insert(notes, "couldn't tell its front; if left and right are swapped, undo and stand an R6 rig in it first")
	end
	local frame = best.frame * CFrame.new(best.x0, footY, middleZ)
	if front < 0 then
		frame *= CFrame.Angles(0, math.pi, 0)
	end
	return { frame = frame, scale = scale, notes = notes }
end

-- Which body part a spot in front view belongs to (nil = beside the body).
local function zone(x: number, y: number): string?
	local absX = math.abs(x)
	local side = if x < 0 then "Left " else "Right "
	if absX > 2.4 then
		return nil
	elseif y >= 4.6 or (y >= 4 and absX <= 1.25) then
		return "Head"
	elseif y >= 2 then
		return if absX <= 1 then "Torso" else side .. "Arm"
	elseif absX <= (if y >= 1.6 then 1.25 else 1.6) then
		return side .. "Leg"
	end
	return side .. "Arm"
end

-- The body part a piece goes on, from where it sits in front view; nil = leave it loose.
function Dress.classify(piece: Piece): (string?, boolean)
	local name = piece.part.Name
	local leftX, rightX = piece.c.X - piece.h.X, piece.c.X + piece.h.X
	local across = leftX < 0 and rightX > 0 and math.min(-leftX, rightX) >= 0.3 * math.max(-leftX, rightX)
	local held = math.abs(math.abs(piece.c.X) - 1.5) < 0.7
	if has(name, WEAPON) and not across then
		return if held then (if piece.c.X < 0 then "Left Arm" else "Right Arm") else nil, true
	end

	local count: { [string]: number }, beside, N = {}, 0, 24
	for i = 1, N do
		for j = 1, N do
			local zoneName = zone(leftX + (i - 0.5) / N * 2 * piece.h.X, piece.c.Y - piece.h.Y + (j - 0.5) / N * 2 * piece.h.Y)
			if not zoneName then
				beside += 1
			else
				if across and zoneName ~= "Head" then
					zoneName = "Torso" -- a piece on both sides can't follow one arm or leg
				end
				count[zoneName :: string] = (count[zoneName :: string] or 0) + 1
			end
		end
	end
	if has(name, HUNG) then
		return "Torso", true
	end
	if beside >= N * N / 2 and not across then
		return nil, true
	end
	local limb, most = "Torso", 0
	for _, limbName in ipairs(Dress.LIMBS) do
		if (count[limbName] or 0) > most then
			limb, most = limbName, count[limbName]
		end
	end
	if has(name, HEAD) and piece.c.Y + piece.h.Y > 3.8 and (across or limb == "Torso") then
		return "Head", true
	elseif limb == "Head" and has(name, BODY) and not has(name, HEAD) and piece.c.Y - piece.h.Y < 4 then
		return "Torso", true
	end
	return limb, most >= 0.55 * (N * N - beside)
end

-- A piece that is one mesh over both arms or both legs: it can only go on the body, so it can't follow either.
function Dress.spans(piece: Piece): string?
	if piece.limb ~= "Torso" or has(piece.part.Name, HUNG) then
		return nil
	end
	local leftX, rightX, low, high = piece.c.X - piece.h.X, piece.c.X + piece.h.X, piece.c.Y - piece.h.Y, piece.c.Y + piece.h.Y
	if leftX <= -1.6 and rightX >= 1.6 and piece.h.Z >= 0.3 and math.min(high, 4) - math.max(low, 2) >= 0.5 then
		return "arms"
	elseif leftX <= -0.7 and rightX >= 0.7 and piece.h.Z >= 0.3 and low <= 1 and not has(piece.part.Name, set("coat cape cloak dress robe skirt")) then
		return "legs"
	end
	return nil
end

-- The meshes on a rig that cover both arms or both legs, and which. only: look at these parts alone.
function Dress.spanning(rig: Model, only: { [Instance]: boolean }?): { { part: MeshPart, kind: string } }
	local parts: { BasePart } = {}
	for _, descendant in ipairs(rig:GetDescendants()) do
		if descendant:IsA("MeshPart") and descendant.Parent ~= rig and (not only or only[descendant]) then
			table.insert(parts, descendant)
		end
	end
	local frame, scale = Dress.rigFrame(rig)
	local found = {}
	for _, piece in ipairs(measure(parts, frame, scale)) do
		piece.limb = Dress.classify(piece)
		local kind = Dress.spans(piece)
		if kind then
			table.insert(found, { part = piece.part :: MeshPart, kind = kind })
		end
	end
	return found
end

local GREY = Color3.fromRGB(163, 162, 165) -- a part nobody gave a colour

-- The skin of a model: its Body Colors, else the colour of its head. nil: it doesn't say.
local function skinOf(sources: { Instance }, pieces: { Piece }): (string) -> Color3?
	local colors: BodyColors? = nil
	for _, source in ipairs(sources) do
		colors = colors or source:FindFirstChildWhichIsA("BodyColors", true)
	end
	local head: Color3? = nil
	for _, piece in ipairs(pieces) do
		if piece.limb == "Head" and has(piece.part.Name, set("head face")) and piece.part.Color ~= GREY then
			head = piece.part.Color
		end
	end
	return function(limb)
		return if colors then (colors :: any)[(string.gsub(limb, " ", "")) .. "Color3"] else head
	end
end

local function newPart(model: Model, name: string, size: Vector3, cframe: CFrame): Part
	local part = Instance.new("Part")
	part.Name = name
	part.Size = size
	part.CFrame = cframe
	part.TopSurface, part.BottomSurface = Enum.SurfaceType.Smooth, Enum.SurfaceType.Smooth
	part.Color = GREY
	part.Parent = model
	return part
end

-- A plain R6 rig standing on frame (joints as Roblox's own R6 characters have them).
function Dress.buildRig(name: string, frame: CFrame): Model
	local model = Instance.new("Model")
	model.Name = name
	local rootAt = frame * CFrame.new(0, 3, 0)
	local root = newPart(model, "HumanoidRootPart", Vector3.new(2, 2, 1), rootAt)
	root.Transparency = 1
	root.CanCollide = false
	local body: { [string]: Part } = { HumanoidRootPart = root }
	for _, limb in ipairs(Dress.LIMBS) do
		local size = if limb == "Head" then Vector3.new(2, 1, 1) else BOX[limb].s
		body[limb] = newPart(model, limb, size, frame * CFrame.new(BOX[limb].c))
		body[limb].CanCollide = limb == "Head" or limb == "Torso"
	end
	local mesh = Instance.new("SpecialMesh")
	mesh.MeshType = Enum.MeshType.Head
	mesh.Scale = Vector3.new(1.25, 1.25, 1.25)
	mesh.Parent = body.Head

	local function joint(jname: string, part0: string, part1: string, c0: CFrame, c1: CFrame)
		local motor = Instance.new("Motor6D")
		motor.Name = jname
		motor.Part0, motor.Part1 = body[part0], body[part1]
		motor.C0, motor.C1 = c0, c1
		motor.MaxVelocity = 0.1
		motor.Parent = body[part0]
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
		local grip = Instance.new("Attachment")
		grip.Name = side .. "GripAttachment"
		grip.CFrame = CFrame.new(0, -1, 0)
		grip.Parent = body[side .. " Arm"]
	end
	local humanoid = Instance.new("Humanoid")
	humanoid.RigType = Enum.HumanoidRigType.R6
	humanoid.DisplayDistanceType = Enum.HumanoidDisplayDistanceType.None
	humanoid.Parent = model
	Instance.new("Animator").Parent = humanoid
	model.PrimaryPart = root
	return model
end

-- Is a body part's whole box inside the pieces welded to it?
local function covered(limb: string, pieces: { Piece }): boolean
	local box, inside, N = BOX[limb], 0, 6
	for i = 0, N - 1 do
		for j = 0, N - 1 do
			for k = 0, N - 1 do
				local spot = box.c + box.s * (Vector3.new(i + 0.5, j + 0.5, k + 0.5) / N - Vector3.new(0.5, 0.5, 0.5))
				for _, piece in ipairs(pieces) do
					local offset = spot - piece.c
					local on = piece.limb == limb or string.find(limb, if piece.spans == "arms" then "Arm" elseif piece.spans == "legs" then "Leg" else "^$") ~= nil
					if on and math.abs(offset.X) <= piece.h.X + 0.05 and math.abs(offset.Y) <= piece.h.Y + 0.05
						and math.abs(offset.Z) <= piece.h.Z + 0.05 then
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
	local middle = Vector3.zero
	for _, part in ipairs(parts) do
		middle += part.Position / #parts
	end
	local best: Model?, bestDistance = nil, 2
	for _, descendant in ipairs(Rig.every(workspace, "Model")) do
		if Dress.isR6(descendant) then
			local torso = descendant:FindFirstChild("Torso") :: BasePart
			local gap = (torso.Position - middle).Magnitude
			if gap < bestDistance * torso.Size.Y / 2 then
				best, bestDistance = descendant, gap / (torso.Size.Y / 2)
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
	for _, source in ipairs(sources) do
		local list = source:GetDescendants()
		table.insert(list, source)
		for _, descendant in ipairs(list) do
			if descendant:IsA("BasePart") and not seen[descendant] and not (rig and descendant.Parent == rig) then
				seen[descendant] = true
				table.insert(parts, descendant)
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
	for _, item in ipairs(pieces) do
		item.limb, item.sure = Dress.classify(item)
		if item.limb then
			table.insert(worn, item)
			item.spans = Dress.spans(item)
			if not item.sure then
				table.insert(unsure, item.part)
			end
		else
			table.insert(loose, item.part)
		end
	end
	assert(#worn > 0, "None of its pieces sit on a body; is it standing up?")

	local built = rig == nil
	local name = sources[1].Name
	if not rig then
		-- into the workspace before any piece moves into it: from outside, Ctrl+Z could not bring the pieces back
		local builtRig = Dress.buildRig(name .. " R6", frame)
		builtRig.Parent = workspace
		rig = builtRig
	end
	local model = rig :: Model
	local skin = skinOf(sources, worn)
	local goal, size = Dress.rigFrame(model)
	if built then
		size = 1
	end

	for _, item in ipairs(parts) do -- old welds would tie one limb's pieces to another's
		for _, joint in ipairs(item:GetJoints()) do
			if joint:IsA("JointInstance") or joint:IsA("WeldConstraint") or joint:IsA("RigidConstraint") or joint:IsA("AnimationConstraint") then
				joint.Parent = nil
			end
		end
	end
	local root = model:FindFirstChild("HumanoidRootPart")
	for _, limbName in ipairs(Dress.LIMBS) do -- an anchored limb can't move: only the root holds the rig in place
		local limb = model:FindFirstChild(limbName) :: BasePart
		if limb.Anchored and root and root:IsA("BasePart") then
			limb.Anchored = false
			root.Anchored = true
		end
	end
	local factor = size / scale
	if not here then
		local goalOf = {}
		for _, item in ipairs(parts) do
			local relative = frame:ToObjectSpace(item.CFrame)
			goalOf[item] = goal * CFrame.new(relative.Position * factor) * relative.Rotation
		end
		for _, item in ipairs(parts) do
			if math.abs(factor - 1) > 1e-3 then
				item.Size *= factor
			end
			item.CFrame = goalOf[item]
		end
	end

	local outfit = Instance.new("Model")
	outfit.Name = name
	outfit:SetAttribute("RigKitOutfit", true) -- Weld reads this: its pieces are picked one by one
	outfit.Parent = model
	for _, item in ipairs(worn) do
		local part = item.part
		part.Parent = outfit
		part.Anchored = false
		part.CanCollide = false
		part.Massless = true
		local weld = Instance.new("WeldConstraint")
		weld.Name = "RigKitWeld"
		weld.Part0, weld.Part1 = model:FindFirstChild(item.limb :: string) :: BasePart, part
		weld.Parent = part
	end
	for _, source in ipairs(sources) do -- an emptied model goes; one still holding a loose weapon stays
		if source:IsA("Model") and source ~= model and not source:FindFirstChildWhichIsA("BasePart", true) then
			source.Parent = nil
		end
	end

	local hidden = {}
	for _, limbName in ipairs(Dress.LIMBS) do -- what shows of a plain grey body between the pieces is skin
		local limb, color = model:FindFirstChild(limbName) :: BasePart, skin(limbName)
		if color and limb.Color == GREY then
			limb.Color = color
		end
	end
	if hide then
		for _, limbName in ipairs(Dress.LIMBS) do
			if covered(limbName, worn) then
				local limb = model:FindFirstChild(limbName) :: BasePart
				limb.Transparency = 1
				for _, descendant in ipairs(limb:GetChildren()) do
					if descendant:IsA("Decal") then
						descendant.Transparency = 1
					end
				end
				table.insert(hidden, limbName)
			end
		end
	end
	return { rig = model, built = built, outfit = outfit, pieces = worn, loose = loose, unsure = unsure,
		hidden = hidden, notes = notes }
end

return Dress
