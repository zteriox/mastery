--!strict
-- A rig's joints: reading them, moving where a part turns without moving the part, joining parts, and what is wrong with a
-- rig. Only the logic: JointView.lua draws them and takes the mouse, JointsTool.lua is the card.
-- What it can do follows RigEdit (join, weld, move and turn joints) and Blender (set origin, mirror, chains, parents);
-- the code is new.

local Joints = {}

export type Joint = {
	inst: Instance,
	kind: string, -- "motor", "weld", "constraint" (AnimationConstraint), "bone"
	p0: Instance, -- what holds
	p1: Instance, -- what is held
}

local MIRROR = { { "Left", "Right" }, { "left", "right" }, { ".L", ".R" }, { "_L", "_R" } }

local function partOf(inst: Instance?): BasePart?
	while inst and not inst:IsA("BasePart") do
		inst = inst.Parent
	end
	return inst :: BasePart?
end

-- One joint, or nil when inst isn't one that holds two things.
function Joints.of(inst: Instance?): Joint?
	if not inst then
		return nil
	end
	if inst:IsA("Motor6D") or inst:IsA("Weld") then
		local joint = inst :: JointInstance
		if joint.Part0 and joint.Part1 and joint.Part0 ~= joint.Part1 then
			return { inst = inst, kind = if inst:IsA("Motor6D") then "motor" else "weld", p0 = joint.Part0 :: Instance, p1 = joint.Part1 :: Instance }
		end
	elseif inst:IsA("AnimationConstraint") then
		local constraint = inst :: AnimationConstraint
		local partA, partB = partOf(constraint.Attachment0), partOf(constraint.Attachment1)
		if partA and partB and partA ~= partB then
			return { inst = inst, kind = "constraint", p0 = partA, p1 = partB }
		end
	elseif inst:IsA("Bone") and inst.Parent and (inst.Parent:IsA("Bone") or inst.Parent:IsA("BasePart")) then
		return { inst = inst, kind = "bone", p0 = inst.Parent, p1 = inst }
	end
	return nil
end

function Joints.all(model: Instance): { Joint }
	local found = {}
	for _, descendant in ipairs(model:GetDescendants()) do
		local joint = Joints.of(descendant)
		if joint then
			table.insert(found, joint)
		end
	end
	return found
end

-- The joint that holds a part: the one that can be animated first.
function Joints.holding(model: Instance, part: Instance): Joint?
	local best: Joint? = nil
	for _, joint in ipairs(Joints.all(model)) do
		if joint.p1 == part and (not best or best.kind == "weld") then
			best = joint
		end
	end
	return best
end

-- Where a joint is: the spot its part turns around.
function Joints.where(joint: Joint): CFrame
	if joint.kind == "bone" then
		return (joint.inst :: Bone).TransformedWorldCFrame
	elseif joint.kind == "constraint" then
		return ((joint.inst :: AnimationConstraint).Attachment0 :: Attachment).WorldCFrame
	end
	return (joint.p0 :: BasePart).CFrame * (joint.inst :: JointInstance).C0
end

function Joints.editable(joint: Joint): boolean
	return joint.kind ~= "bone"
end

-- Everything a joint's place is made of, to put it back.
export type Saved = { p0: Instance, p1: Instance, a: CFrame, b: CFrame, parent: Instance? }
function Joints.save(joint: Joint): Saved
	if joint.kind == "constraint" then
		local constraint = joint.inst :: AnimationConstraint
		return { p0 = joint.p0, p1 = joint.p1, a = (constraint.Attachment0 :: Attachment).CFrame, b = (constraint.Attachment1 :: Attachment).CFrame, parent = joint.inst.Parent }
	end
	local jointInst = joint.inst :: JointInstance
	return { p0 = joint.p0, p1 = joint.p1, a = jointInst.C0, b = jointInst.C1, parent = joint.inst.Parent }
end

function Joints.restore(joint: Joint, saved: Saved)
	if joint.kind == "constraint" then
		local constraint = joint.inst :: AnimationConstraint
		;(constraint.Attachment0 :: Attachment).CFrame = saved.a
		;(constraint.Attachment1 :: Attachment).CFrame = saved.b
		return
	end
	local jointInst = joint.inst :: JointInstance
	if jointInst.Part0 ~= saved.p0 then
		jointInst.Part0 = saved.p0 :: BasePart
		joint.p0 = saved.p0
		jointInst.Parent = saved.parent
	end
	jointInst.C0, jointInst.C1 = saved.a, saved.b
end

function Joints.same(first: Saved, second: Saved): boolean
	return first.p0 == second.p0 and first.p1 == second.p1 and first.a:FuzzyEq(second.a, 1e-4) and first.b:FuzzyEq(second.b, 1e-4)
end

-- Put a joint at a place in the world. Its part stays where it is, or comes along.
function Joints.place(joint: Joint, at: CFrame, bring: boolean)
	assert(Joints.editable(joint), "A skinned rig's bones can't be moved here: that would bend its mesh.")
	at = at:Orthonormalize()
	if joint.kind == "constraint" then
		local constraint = joint.inst :: AnimationConstraint
		local frame0, frame1 = (joint.p0 :: BasePart).CFrame:ToObjectSpace(at), (joint.p1 :: BasePart).CFrame:ToObjectSpace(at)
		local wasEnabled = constraint.Enabled
		constraint.Enabled = false
		;(constraint.Attachment0 :: Attachment).CFrame = frame0
		if not bring then
			(constraint.Attachment1 :: Attachment).CFrame = frame1
		end
		constraint.Enabled = wasEnabled
		return
	end
	local jointInst, p0, p1 = joint.inst :: JointInstance, joint.p0 :: BasePart, joint.p1 :: BasePart
	local stays = p1.CFrame
	if bring then
		local target = at * jointInst.C1:Inverse()
		jointInst.C0 = p0.CFrame:ToObjectSpace(at)
		if not p1.CFrame:FuzzyEq(target, 1e-3) then -- an anchored part doesn't follow its joint
			Joints.carry(joint, stays, target)
		end
	else
		-- both at once, as far as the part can tell: it has not moved
		jointInst.Enabled = false
		jointInst.C0, jointInst.C1 = p0.CFrame:ToObjectSpace(at), stays:ToObjectSpace(at)
		jointInst.Enabled = true
	end
end

-- Move a held part, and what it holds, by hand.
function Joints.carry(joint: Joint, from: CFrame, target: CFrame)
	local model = joint.p1:FindFirstAncestorWhichIsA("Model") or joint.p1.Parent
	local shift = target * from:Inverse()
	for part in pairs(Joints.under(model :: Instance, joint.p1)) do
		if part:IsA("BasePart") and part.Anchored then
			part.CFrame = shift * part.CFrame
		end
	end
end

-- A part and everything that hangs on it: { [part]: true }
function Joints.under(model: Instance, part: Instance): { [Instance]: boolean }
	local kids: { [Instance]: { Instance } } = {}
	for _, joint in ipairs(Joints.all(model)) do
		kids[joint.p0] = kids[joint.p0] or {}
		table.insert(kids[joint.p0], joint.p1)
	end
	local found: { [Instance]: boolean }, todo = {}, { part }
	while #todo > 0 do
		local current = table.remove(todo) :: Instance
		if not found[current] then
			found[current] = true
			for _, child in ipairs(kids[current] or {}) do
				table.insert(todo, child)
			end
		end
	end
	return found
end

------------------------------------------------------------------------------------------------ places on a part
-- The part's own direction closest to up, and half its size that way.
local function upOf(part: BasePart): (Vector3, number)
	local best, bestUp, half = Vector3.yAxis, -1, 0
	for _, axis in ipairs({ { Vector3.xAxis, part.Size.X }, { Vector3.yAxis, part.Size.Y }, { Vector3.zAxis, part.Size.Z } }) do
		for _, sign in ipairs({ 1, -1 }) do
			local upness = part.CFrame:VectorToWorldSpace(axis[1] * sign).Y
			if upness > bestUp + 1e-4 then
				best, bestUp, half = axis[1] * sign, upness, axis[2] / 2
			end
		end
	end
	return best, half
end

-- "top", "middle" or "bottom" of the held part, turned as the joint is now.
function Joints.spot(joint: Joint, which: string): CFrame
	local part = joint.p1 :: BasePart
	local up, half = upOf(part)
	local offset = if which == "top" then half elseif which == "bottom" then -half else 0
	return CFrame.new(part.CFrame * (up * offset)) * Joints.where(joint).Rotation
end

-- Corners, middles of edges and of faces, and the middle, in the world.
function Joints.corners(part: BasePart): { Vector3 }
	local points = {}
	for x = -1, 1 do
		for y = -1, 1 do
			for z = -1, 1 do
				table.insert(points, part.CFrame * (Vector3.new(x, y, z) * part.Size / 2))
			end
		end
	end
	return points
end

-- Where a new joint goes: the end of a long part that is nearer to what holds it (the top one if both are), else its middle.
local function firstPlace(holder: BasePart, part: BasePart): CFrame
	local size = part.Size
	local long = math.max(size.X, size.Y, size.Z)
	local middle = size.X + size.Y + size.Z - long - math.min(size.X, size.Y, size.Z)
	if long < middle * 1.3 then
		return part.CFrame
	end
	local axis = if long == size.Y then Vector3.yAxis elseif long == size.X then Vector3.xAxis else Vector3.zAxis
	local function far(point: Vector3): number
		local inHolder = holder.CFrame:PointToObjectSpace(point)
		local half = holder.Size / 2
		return (inHolder - inHolder:Max(-half):Min(half)).Magnitude
	end
	local endA, endB = part.CFrame * (axis * long / 2), part.CFrame * (-axis * long / 2)
	local gapA, gapB = far(endA), far(endB)
	local spot = if math.abs(gapA - gapB) < 0.05 * long then (if endA.Y >= endB.Y then endA else endB) elseif gapA < gapB then endA else endB
	return CFrame.new(spot) * part.CFrame.Rotation
end

------------------------------------------------------------------------------------------------ both sides
local function swapped(name: string): string?
	for _, pair in ipairs(MIRROR) do
		for i = 1, 2 do
			local find, replace = pair[i], pair[3 - i]
			local startAt, endAt = string.find(name, find, 1, true)
			if startAt and (#find > 2 or endAt == #name) then
				return string.sub(name, 1, startAt - 1) .. replace .. string.sub(name, endAt :: number + 1)
			end
		end
	end
	return nil
end
Joints.swapped = swapped

-- The same joint on the other side, or nil for one in the middle.
function Joints.partner(model: Instance, joint: Joint): Joint?
	local want = swapped(joint.p1.Name)
	if not want then
		return nil
	end
	local from = swapped(joint.p0.Name) or joint.p0.Name
	for _, other in ipairs(Joints.all(model)) do
		if other.kind == joint.kind and other.p1.Name == want and other.p0.Name == from then
			return other
		end
	end
	return nil
end

-- The middle of the rig: mirroring flips left and right of this.
function Joints.centre(model: Instance): CFrame?
	local root = model:FindFirstChild("HumanoidRootPart", true) :: BasePart? -- an R6 avatar's PrimaryPart is its Head
	root = root or (if model:IsA("Model") then model.PrimaryPart else nil)
	return if root and root:IsA("BasePart") then root.CFrame else nil
end

-- What moving one side from a to b means for a joint at p on the other.
function Joints.mirrored(centre: CFrame, before: CFrame, after: CFrame, place: CFrame): CFrame
	local change = centre:ToObjectSpace(after * before:Inverse() * centre)
	local x, y, z, r00, r01, r02, r10, r11, r12, r20, r21, r22 = change:GetComponents()
	local flipped = CFrame.new(-x, y, z, r00, -r01, -r02, -r10, r11, r12, -r20, r21, r22)
	return centre * flipped * centre:Inverse() * place
end

------------------------------------------------------------------------------------------------ joining
-- Whether a is held, directly or not, by b.
local function heldBy(model: Instance, part: Instance, holder: Instance): boolean
	return Joints.under(model, holder)[part] == true
end

-- The model these parts are in together; a new one around them when there is none.
local function home(parts: { BasePart }): Model
	local model = parts[1]:FindFirstAncestorWhichIsA("Model")
	while model and not model:IsA("WorldRoot") do
		local all = true
		for _, part in ipairs(parts) do
			all = all and part:IsDescendantOf(model :: Model)
		end
		if all then
			return model :: Model
		end
		model = (model :: Model):FindFirstAncestorWhichIsA("Model")
	end
	local created = Instance.new("Model")
	created.Name = "Rig"
	created.Parent = parts[1].Parent
	for _, part in ipairs(parts) do
		part.Parent = created
	end
	return created
end

-- Join parts where they are. chain: each to the one before, else all to the first. stiff: they can't be animated apart.
-- Says what it can't do before it changes anything. -> the joints made, their model
function Joints.join(parts: { BasePart }, chain: boolean, stiff: boolean): ({ Instance }, Model)
	assert(#parts >= 2, "Select at least two parts. Hold Shift to pick more.")
	local about: Instance = parts[1]:FindFirstAncestorWhichIsA("Model") or workspace
	while about ~= workspace and not (function()
		for _, part in ipairs(parts) do
			if not part:IsDescendantOf(about) then
				return false
			end
		end
		return true
	end)() do
		about = about:FindFirstAncestorWhichIsA("Model") or workspace
	end
	for i = 2, #parts do
		local part, holder = parts[i], if chain then parts[i - 1] else parts[1]
		if about ~= workspace then
			local joint = Joints.holding(about, part)
			assert(not joint, string.format("%s is already held by %s. Click its joint to change that.", part.Name, if joint then joint.p0.Name else ""))
			assert(not heldBy(about, holder, part), string.format("%s already hangs on %s, so it can't hold it too.", holder.Name, part.Name))
		end
	end
	local model = home(parts)
	if not model.PrimaryPart then
		model.PrimaryPart = (model:FindFirstChild("HumanoidRootPart") :: BasePart?) or parts[1]
	end
	local made = {}
	for i = 2, #parts do
		local part, holder = parts[i], if chain then parts[i - 1] else parts[1]
		local spot = firstPlace(holder, part)
		local joint = Instance.new(if stiff then "Weld" else "Motor6D") :: JointInstance
		joint.Name = part.Name
		joint.Part0, joint.Part1 = holder, part
		joint.C0, joint.C1 = holder.CFrame:ToObjectSpace(spot), part.CFrame:ToObjectSpace(spot)
		joint.Parent = holder
		part.Anchored = false
		table.insert(made, joint)
	end
	return made, model
end

-- Let another part hold this one. Nothing moves.
function Joints.holdBy(model: Instance, joint: Joint, part: BasePart)
	assert(joint.kind == "motor" or joint.kind == "weld", "This kind of rig keeps its joints between the parts it came with.")
	assert(part ~= joint.p1, "A part can't hold itself.")
	assert(not heldBy(model, part, joint.p1), string.format("%s hangs on %s, so it can't hold it.", part.Name, joint.p1.Name))
	local jointInst = joint.inst :: JointInstance
	local spot, inside = Joints.where(joint), jointInst.Parent == joint.p0
	jointInst.Enabled = false
	jointInst.Part0 = part
	jointInst.C0 = part.CFrame:ToObjectSpace(spot)
	jointInst.Enabled = true
	if inside then
		jointInst.Parent = part
	end
	joint.p0 = part
end

------------------------------------------------------------------------------------------------ what is wrong
export type Problem = { text: string, show: { Instance }, fix: (() -> ())?, fixed: string? }

function Joints.problems(model: Model): { Problem }
	local problems: { Problem } = {}
	local all = Joints.all(model)
	local holders: { [Instance]: { Joint } } = {}
	local animated: { [string]: { Instance } } = {}
	local bones = 0
	for _, joint in ipairs(all) do
		if joint.kind == "bone" then
			bones += 1
		else
			holders[joint.p1] = holders[joint.p1] or {}
			table.insert(holders[joint.p1], joint)
			if joint.kind ~= "weld" then
				animated[joint.p1.Name] = animated[joint.p1.Name] or {}
				if not table.find(animated[joint.p1.Name], joint.p1) then
					table.insert(animated[joint.p1.Name], joint.p1)
				end
			end
		end
	end
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:IsA("Motor6D") and not ((descendant :: Motor6D).Part0 and (descendant :: Motor6D).Part1) then
			table.insert(problems, { text = "A joint with a missing part", show = { descendant }, fixed = "Removed the empty joint.", fix = function()
				descendant.Parent = nil
			end })
		end
	end
	for part, list in pairs(holders) do
		if #list > 1 then
			local show = {}
			for _, joint in ipairs(list) do
				table.insert(show, joint.inst)
			end
			table.insert(problems, { text = part.Name .. " has " .. #list .. " joints", show = show })
		end
		if list[1].kind ~= "weld" and (part :: BasePart).Anchored then
			table.insert(problems, { text = part.Name .. " is anchored", show = { part }, fixed = part.Name .. " can move now.", fix = function()
				(part :: BasePart).Anchored = false
			end })
		end
	end
	for name, parts in pairs(animated) do
		if #parts > 1 then
			table.insert(problems, { text = #parts .. " parts named " .. name, show = parts })
		end
	end
	local seen: { [Instance]: number } = {} -- 1: on the way down, 2: done
	local kids: { [Instance]: { Joint } } = {}
	for _, joint in ipairs(all) do
		kids[joint.p0] = kids[joint.p0] or {}
		table.insert(kids[joint.p0], joint)
	end
	local function down(part: Instance)
		seen[part] = 1
		for _, joint in ipairs(kids[part] or {}) do
			if seen[joint.p1] == 1 then
				table.insert(problems, { text = "A loop through " .. joint.p1.Name, show = { joint.inst } })
			elseif not seen[joint.p1] then
				down(joint.p1)
			end
		end
		seen[part] = 2
	end
	for part in pairs(kids) do
		if not seen[part] then
			down(part)
		end
	end
	local root = model.PrimaryPart
	if not root then
		local first = model:FindFirstChild("HumanoidRootPart", true) or (all[1] and all[1].p0)
		if first and first:IsA("BasePart") then
			table.insert(problems, { text = "No main part", show = { first }, fixed = first.Name .. " is its main part now.", fix = function()
				model.PrimaryPart = first
			end })
		end
	elseif bones == 0 then
		local connected = {}
		for _, part in ipairs(root:GetConnectedParts(true)) do
			connected[part] = true
		end
		for _, joint in ipairs(all) do -- an AnimationConstraint doesn't count as connected
			if joint.kind == "constraint" then
				connected[joint.p0], connected[joint.p1] = true, true
			end
		end
		for _, part in ipairs(model:GetDescendants()) do
			if part:IsA("BasePart") and part ~= root and not connected[part] then
				table.insert(problems, { text = part.Name .. " is loose", show = { part } })
			end
		end
	end
	table.sort(problems, function(problemA, problemB)
		return problemA.text < problemB.text
	end)
	return problems
end

return Joints
