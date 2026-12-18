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

local function partOf(a: Instance?): BasePart?
	while a and not a:IsA("BasePart") do
		a = a.Parent
	end
	return a :: BasePart?
end

-- One joint, or nil when inst isn't one that holds two things.
function Joints.of(inst: Instance?): Joint?
	if not inst then
		return nil
	end
	if inst:IsA("Motor6D") or inst:IsA("Weld") then
		local j = inst :: JointInstance
		if j.Part0 and j.Part1 and j.Part0 ~= j.Part1 then
			return { inst = inst, kind = if inst:IsA("Motor6D") then "motor" else "weld", p0 = j.Part0 :: Instance, p1 = j.Part1 :: Instance }
		end
	elseif inst:IsA("AnimationConstraint") then
		local c = inst :: AnimationConstraint
		local a, b = partOf(c.Attachment0), partOf(c.Attachment1)
		if a and b and a ~= b then
			return { inst = inst, kind = "constraint", p0 = a, p1 = b }
		end
	elseif inst:IsA("Bone") and inst.Parent and (inst.Parent:IsA("Bone") or inst.Parent:IsA("BasePart")) then
		return { inst = inst, kind = "bone", p0 = inst.Parent, p1 = inst }
	end
	return nil
end

function Joints.all(model: Instance): { Joint }
	local out = {}
	for _, d in ipairs(model:GetDescendants()) do
		local j = Joints.of(d)
		if j then
			table.insert(out, j)
		end
	end
	return out
end

-- The joint that holds a part: the one that can be animated first.
function Joints.holding(model: Instance, part: Instance): Joint?
	local best: Joint? = nil
	for _, j in ipairs(Joints.all(model)) do
		if j.p1 == part and (not best or best.kind == "weld") then
			best = j
		end
	end
	return best
end

-- Where a joint is: the spot its part turns around.
function Joints.where(j: Joint): CFrame
	if j.kind == "bone" then
		return (j.inst :: Bone).TransformedWorldCFrame
	elseif j.kind == "constraint" then
		return ((j.inst :: AnimationConstraint).Attachment0 :: Attachment).WorldCFrame
	end
	return (j.p0 :: BasePart).CFrame * (j.inst :: JointInstance).C0
end

function Joints.editable(j: Joint): boolean
	return j.kind ~= "bone"
end

-- Everything a joint's place is made of, to put it back.
export type Saved = { p0: Instance, p1: Instance, a: CFrame, b: CFrame, parent: Instance? }
function Joints.save(j: Joint): Saved
	if j.kind == "constraint" then
		local c = j.inst :: AnimationConstraint
		return { p0 = j.p0, p1 = j.p1, a = (c.Attachment0 :: Attachment).CFrame, b = (c.Attachment1 :: Attachment).CFrame, parent = j.inst.Parent }
	end
	local w = j.inst :: JointInstance
	return { p0 = j.p0, p1 = j.p1, a = w.C0, b = w.C1, parent = j.inst.Parent }
end

function Joints.restore(j: Joint, s: Saved)
	if j.kind == "constraint" then
		local c = j.inst :: AnimationConstraint
		;(c.Attachment0 :: Attachment).CFrame = s.a
		;(c.Attachment1 :: Attachment).CFrame = s.b
		return
	end
	local w = j.inst :: JointInstance
	if w.Part0 ~= s.p0 then
		w.Part0 = s.p0 :: BasePart
		j.p0 = s.p0
		w.Parent = s.parent
	end
	w.C0, w.C1 = s.a, s.b
end

function Joints.same(a: Saved, b: Saved): boolean
	return a.p0 == b.p0 and a.p1 == b.p1 and a.a:FuzzyEq(b.a, 1e-4) and a.b:FuzzyEq(b.b, 1e-4)
end

-- Put a joint at a place in the world. Its part stays where it is, or comes along.
function Joints.place(j: Joint, at: CFrame, bring: boolean)
	assert(Joints.editable(j), "A skinned rig's bones can't be moved here: that would bend its mesh.")
	at = at:Orthonormalize()
	if j.kind == "constraint" then
		local c = j.inst :: AnimationConstraint
		local a, b = (j.p0 :: BasePart).CFrame:ToObjectSpace(at), (j.p1 :: BasePart).CFrame:ToObjectSpace(at)
		local on = c.Enabled
		c.Enabled = false
		;(c.Attachment0 :: Attachment).CFrame = a
		if not bring then
			(c.Attachment1 :: Attachment).CFrame = b
		end
		c.Enabled = on
		return
	end
	local w, p0, p1 = j.inst :: JointInstance, j.p0 :: BasePart, j.p1 :: BasePart
	local stays = p1.CFrame
	if bring then
		local to = at * w.C1:Inverse()
		w.C0 = p0.CFrame:ToObjectSpace(at)
		if not p1.CFrame:FuzzyEq(to, 1e-3) then -- an anchored part doesn't follow its joint
			Joints.carry(j, stays, to)
		end
	else
		-- both at once, as far as the part can tell: it has not moved
		w.Enabled = false
		w.C0, w.C1 = p0.CFrame:ToObjectSpace(at), stays:ToObjectSpace(at)
		w.Enabled = true
	end
end

-- Move a held part, and what it holds, by hand.
function Joints.carry(j: Joint, from: CFrame, to: CFrame)
	local model = j.p1:FindFirstAncestorWhichIsA("Model") or j.p1.Parent
	local shift = to * from:Inverse()
	for part in pairs(Joints.under(model :: Instance, j.p1)) do
		if part:IsA("BasePart") and part.Anchored then
			part.CFrame = shift * part.CFrame
		end
	end
end

-- A part and everything that hangs on it: { [part]: true }
function Joints.under(model: Instance, part: Instance): { [Instance]: boolean }
	local kids: { [Instance]: { Instance } } = {}
	for _, j in ipairs(Joints.all(model)) do
		kids[j.p0] = kids[j.p0] or {}
		table.insert(kids[j.p0], j.p1)
	end
	local out: { [Instance]: boolean }, todo = {}, { part }
	while #todo > 0 do
		local p = table.remove(todo) :: Instance
		if not out[p] then
			out[p] = true
			for _, k in ipairs(kids[p] or {}) do
				table.insert(todo, k)
			end
		end
	end
	return out
end

------------------------------------------------------------------------------------------------ places on a part
-- The part's own direction closest to up, and half its size that way.
local function upOf(p: BasePart): (Vector3, number)
	local best, dot, half = Vector3.yAxis, -1, 0
	for _, a in ipairs({ { Vector3.xAxis, p.Size.X }, { Vector3.yAxis, p.Size.Y }, { Vector3.zAxis, p.Size.Z } }) do
		for _, s in ipairs({ 1, -1 }) do
			local d = p.CFrame:VectorToWorldSpace(a[1] * s).Y
			if d > dot + 1e-4 then
				best, dot, half = a[1] * s, d, a[2] / 2
			end
		end
	end
	return best, half
end

-- "top", "middle" or "bottom" of the held part, turned as the joint is now.
function Joints.spot(j: Joint, which: string): CFrame
	local p = j.p1 :: BasePart
	local up, half = upOf(p)
	local k = if which == "top" then half elseif which == "bottom" then -half else 0
	return CFrame.new(p.CFrame * (up * k)) * Joints.where(j).Rotation
end

-- Corners, middles of edges and of faces, and the middle, in the world.
function Joints.corners(p: BasePart): { Vector3 }
	local out = {}
	for x = -1, 1 do
		for y = -1, 1 do
			for z = -1, 1 do
				table.insert(out, p.CFrame * (Vector3.new(x, y, z) * p.Size / 2))
			end
		end
	end
	return out
end

-- Where a new joint goes: the end of a long part that is nearer to what holds it (the top one if both are), else its middle.
local function firstPlace(holder: BasePart, p: BasePart): CFrame
	local s = p.Size
	local long = math.max(s.X, s.Y, s.Z)
	local mid = s.X + s.Y + s.Z - long - math.min(s.X, s.Y, s.Z)
	if long < mid * 1.3 then
		return p.CFrame
	end
	local axis = if long == s.Y then Vector3.yAxis elseif long == s.X then Vector3.xAxis else Vector3.zAxis
	local function far(v: Vector3): number
		local l = holder.CFrame:PointToObjectSpace(v)
		local h = holder.Size / 2
		return (l - l:Max(-h):Min(h)).Magnitude
	end
	local a, b = p.CFrame * (axis * long / 2), p.CFrame * (-axis * long / 2)
	local da, db = far(a), far(b)
	local at = if math.abs(da - db) < 0.05 * long then (if a.Y >= b.Y then a else b) elseif da < db then a else b
	return CFrame.new(at) * p.CFrame.Rotation
end

------------------------------------------------------------------------------------------------ both sides
local function swapped(name: string): string?
	for _, pair in ipairs(MIRROR) do
		for i = 1, 2 do
			local a, b = pair[i], pair[3 - i]
			local s, e = string.find(name, a, 1, true)
			if s and (#a > 2 or e == #name) then
				return string.sub(name, 1, s - 1) .. b .. string.sub(name, e :: number + 1)
			end
		end
	end
	return nil
end
Joints.swapped = swapped

-- The same joint on the other side, or nil for one in the middle.
function Joints.partner(model: Instance, j: Joint): Joint?
	local want = swapped(j.p1.Name)
	if not want then
		return nil
	end
	local from = swapped(j.p0.Name) or j.p0.Name
	for _, o in ipairs(Joints.all(model)) do
		if o.kind == j.kind and o.p1.Name == want and o.p0.Name == from then
			return o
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
function Joints.mirrored(centre: CFrame, a: CFrame, b: CFrame, p: CFrame): CFrame
	local d = centre:ToObjectSpace(b * a:Inverse() * centre)
	local x, y, z, r00, r01, r02, r10, r11, r12, r20, r21, r22 = d:GetComponents()
	local flipped = CFrame.new(-x, y, z, r00, -r01, -r02, -r10, r11, r12, -r20, r21, r22)
	return centre * flipped * centre:Inverse() * p
end

------------------------------------------------------------------------------------------------ joining
-- Whether a is held, directly or not, by b.
local function heldBy(model: Instance, a: Instance, b: Instance): boolean
	return Joints.under(model, b)[a] == true
end

-- The model these parts are in together; a new one around them when there is none.
local function home(parts: { BasePart }): Model
	local m = parts[1]:FindFirstAncestorWhichIsA("Model")
	while m and not m:IsA("WorldRoot") do
		local all = true
		for _, p in ipairs(parts) do
			all = all and p:IsDescendantOf(m :: Model)
		end
		if all then
			return m :: Model
		end
		m = (m :: Model):FindFirstAncestorWhichIsA("Model")
	end
	local new = Instance.new("Model")
	new.Name = "Rig"
	new.Parent = parts[1].Parent
	for _, p in ipairs(parts) do
		p.Parent = new
	end
	return new
end

-- Join parts where they are. chain: each to the one before, else all to the first. stiff: they can't be animated apart.
-- Says what it can't do before it changes anything. -> the joints made, their model
function Joints.join(parts: { BasePart }, chain: boolean, stiff: boolean): ({ Instance }, Model)
	assert(#parts >= 2, "Select at least two parts. Hold Shift to pick more.")
	local about: Instance = parts[1]:FindFirstAncestorWhichIsA("Model") or workspace
	while about ~= workspace and not (function()
		for _, p in ipairs(parts) do
			if not p:IsDescendantOf(about) then
				return false
			end
		end
		return true
	end)() do
		about = about:FindFirstAncestorWhichIsA("Model") or workspace
	end
	for i = 2, #parts do
		local p, holder = parts[i], if chain then parts[i - 1] else parts[1]
		if about ~= workspace then
			local j = Joints.holding(about, p)
			assert(not j, string.format("%s is already held by %s. Click its joint to change that.", p.Name, if j then j.p0.Name else ""))
			assert(not heldBy(about, holder, p), string.format("%s already hangs on %s, so it can't hold it too.", holder.Name, p.Name))
		end
	end
	local model = home(parts)
	if not model.PrimaryPart then
		model.PrimaryPart = (model:FindFirstChild("HumanoidRootPart") :: BasePart?) or parts[1]
	end
	local made = {}
	for i = 2, #parts do
		local p, holder = parts[i], if chain then parts[i - 1] else parts[1]
		local at = firstPlace(holder, p)
		local j = Instance.new(if stiff then "Weld" else "Motor6D") :: JointInstance
		j.Name = p.Name
		j.Part0, j.Part1 = holder, p
		j.C0, j.C1 = holder.CFrame:ToObjectSpace(at), p.CFrame:ToObjectSpace(at)
		j.Parent = holder
		p.Anchored = false
		table.insert(made, j)
	end
	return made, model
end

-- Let another part hold this one. Nothing moves.
function Joints.holdBy(model: Instance, j: Joint, part: BasePart)
	assert(j.kind == "motor" or j.kind == "weld", "This kind of rig keeps its joints between the parts it came with.")
	assert(part ~= j.p1, "A part can't hold itself.")
	assert(not heldBy(model, part, j.p1), string.format("%s hangs on %s, so it can't hold it.", part.Name, j.p1.Name))
	local w = j.inst :: JointInstance
	local at, inside = Joints.where(j), w.Parent == j.p0
	w.Enabled = false
	w.Part0 = part
	w.C0 = part.CFrame:ToObjectSpace(at)
	w.Enabled = true
	if inside then
		w.Parent = part
	end
	j.p0 = part
end

------------------------------------------------------------------------------------------------ what is wrong
export type Problem = { text: string, show: { Instance }, fix: (() -> ())?, fixed: string? }

function Joints.problems(model: Model): { Problem }
	local out: { Problem } = {}
	local all = Joints.all(model)
	local holders: { [Instance]: { Joint } } = {}
	local animated: { [string]: { Instance } } = {}
	local bones = 0
	for _, j in ipairs(all) do
		if j.kind == "bone" then
			bones += 1
		else
			holders[j.p1] = holders[j.p1] or {}
			table.insert(holders[j.p1], j)
			if j.kind ~= "weld" then
				animated[j.p1.Name] = animated[j.p1.Name] or {}
				if not table.find(animated[j.p1.Name], j.p1) then
					table.insert(animated[j.p1.Name], j.p1)
				end
			end
		end
	end
	for _, d in ipairs(model:GetDescendants()) do
		if d:IsA("Motor6D") and not ((d :: Motor6D).Part0 and (d :: Motor6D).Part1) then
			table.insert(out, { text = "A joint with a missing part", show = { d }, fixed = "Removed the empty joint.", fix = function()
				d.Parent = nil
			end })
		end
	end
	for p, list in pairs(holders) do
		if #list > 1 then
			local show = {}
			for _, j in ipairs(list) do
				table.insert(show, j.inst)
			end
			table.insert(out, { text = p.Name .. " has " .. #list .. " joints", show = show })
		end
		if list[1].kind ~= "weld" and (p :: BasePart).Anchored then
			table.insert(out, { text = p.Name .. " is anchored", show = { p }, fixed = p.Name .. " can move now.", fix = function()
				(p :: BasePart).Anchored = false
			end })
		end
	end
	for name, parts in pairs(animated) do
		if #parts > 1 then
			table.insert(out, { text = #parts .. " parts named " .. name, show = parts })
		end
	end
	local seen: { [Instance]: number } = {} -- 1: on the way down, 2: done
	local kids: { [Instance]: { Joint } } = {}
	for _, j in ipairs(all) do
		kids[j.p0] = kids[j.p0] or {}
		table.insert(kids[j.p0], j)
	end
	local function down(p: Instance)
		seen[p] = 1
		for _, j in ipairs(kids[p] or {}) do
			if seen[j.p1] == 1 then
				table.insert(out, { text = "A loop through " .. j.p1.Name, show = { j.inst } })
			elseif not seen[j.p1] then
				down(j.p1)
			end
		end
		seen[p] = 2
	end
	for p in pairs(kids) do
		if not seen[p] then
			down(p)
		end
	end
	local root = model.PrimaryPart
	if not root then
		local first = model:FindFirstChild("HumanoidRootPart", true) or (all[1] and all[1].p0)
		if first and first:IsA("BasePart") then
			table.insert(out, { text = "No main part", show = { first }, fixed = first.Name .. " is its main part now.", fix = function()
				model.PrimaryPart = first
			end })
		end
	elseif bones == 0 then
		local on = {}
		for _, p in ipairs(root:GetConnectedParts(true)) do
			on[p] = true
		end
		for _, j in ipairs(all) do -- an AnimationConstraint doesn't count as connected
			if j.kind == "constraint" then
				on[j.p0], on[j.p1] = true, true
			end
		end
		for _, p in ipairs(model:GetDescendants()) do
			if p:IsA("BasePart") and p ~= root and not on[p] then
				table.insert(out, { text = p.Name .. " is loose", show = { p } })
			end
		end
	end
	table.sort(out, function(a, b)
		return a.text < b.text
	end)
	return out
end

return Joints
