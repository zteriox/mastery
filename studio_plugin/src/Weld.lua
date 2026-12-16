--!strict
-- Welding a weapon (a Tool, accessory, model or part) to a rig: the logic behind the Rig tab's weld popup.
-- The flow follows Eclipse's binder: pick what to weld, pick the part it goes on, then weld it snapped to the
-- grip or where it is. A WeldConstraint by default; "animatable" makes a Motor6D instead (and moves the weapon
-- into the rig, so Blender can animate it); a Bone target (skinned rigs) gets a RigidConstraint, since a
-- WeldConstraint can only join parts.
-- With a handle (WeldOptions.handle) the weapon isn't joined to the arm itself: arm -> Motor6D -> an invisible part with
-- a name of your own -> WeldConstraint -> weapon. Animations move that part by its name, as a Handle bone in Blender.

local Rig = require(script.Parent.Rig)
local Sword = require(script.Parent.Sword)

local Weld = {}

local PRIORITY = { "RightHand", "Right Arm", "LeftHand", "Left Arm", "UpperTorso", "Torso", "LowerTorso", "Head",
	"HumanoidRootPart" }
local RANK = {}
for i, n in ipairs(PRIORITY) do
	RANK[n] = i
end

-- A character's own parts, R6 and R15.
Weld.BODY = { HumanoidRootPart = true, Head = true, Torso = true, UpperTorso = true, LowerTorso = true } :: { [string]: boolean }
for _, side in ipairs({ "Left", "Right" }) do
	for _, limb in ipairs({ " Arm", " Leg", "Hand", "Foot", "LowerArm", "UpperArm", "LowerLeg", "UpperLeg" }) do
		Weld.BODY[side .. limb] = true
	end
end

-- On a handle. "weld": made here, and gone when its weapon comes off. "joint": made for a bone from Blender
-- (Rig:addJoint), so it stays, and a weapon welded to it needs no other handle.
local HANDLE = "RigKitHandle"

local function isOurs(x: Instance?): boolean
	return x ~= nil and x:GetAttribute(HANDLE) == "weld"
end

-- What to weld, from a selected instance: a part climbs to its Tool / accessory / non-rig model.
function Weld.weaponOf(inst: Instance?): Instance?
	-- (the Workspace is a Model too, and never the weapon: a loose part in it stands for itself)
	if not inst or inst:IsA("WorldRoot") or inst:IsA("Terrain") or Rig.isPluginGui(inst) then
		return nil
	end
	if isOurs(inst) and inst:IsA("BasePart") then -- a handle stands for the weapon on it
		for _, j in ipairs(inst:GetJoints()) do
			if j:IsA("WeldConstraint") then
				local other = if j.Part0 == inst then j.Part1 else j.Part0
				return if other and not isOurs(other) then Weld.weaponOf(other) else nil
			end
		end
		return nil
	end
	if inst:IsA("BasePart") then
		local up = inst.Parent
		if up and up:GetAttribute("RigKitOutfit") then
			return inst -- a piece of an auto-welded outfit moves on its own
		end
		if up and (up:IsA("Tool") or up:IsA("Accoutrement")
			or (up:IsA("Model") and not up:IsA("WorldRoot") and not Rig.isRig(up))) then
			return up
		end
		return inst
	end
	if inst:IsA("Tool") or inst:IsA("Accoutrement") or inst:IsA("Model") then
		return inst
	end
	return nil
end

function Weld.parts(w: Instance): { BasePart }
	local out = {}
	if w:IsA("BasePart") then
		table.insert(out, w)
	end
	for _, d in ipairs(w:GetDescendants()) do
		if d:IsA("BasePart") then
			table.insert(out, d)
		end
	end
	return out
end

-- The part the weld goes on: a Tool's Handle, a model's PrimaryPart (or Handle, or biggest part).
function Weld.mainPart(w: Instance): BasePart?
	if w:IsA("BasePart") then
		return w
	end
	local handle = w:FindFirstChild("Handle")
	if (w:IsA("Tool") or w:IsA("Accoutrement")) and handle and handle:IsA("BasePart") then
		return handle
	end
	if w:IsA("Model") and w.PrimaryPart then
		return w.PrimaryPart
	end
	if handle and handle:IsA("BasePart") then
		return handle
	end
	local best, size = nil, -1
	for _, p in ipairs(Weld.parts(w)) do
		local v = p.Size.X * p.Size.Y * p.Size.Z
		if v > size then
			best, size = p, v
		end
	end
	return best
end

-- The part an attachment or part belongs to.
local function partOf(x: Instance?): BasePart?
	while x and not x:IsA("BasePart") do
		x = x.Parent
	end
	return x :: BasePart?
end

-- Joints and constraints between the weapon and anything outside it: { joint, inside, outside }.
function Weld.outsideJoints(w: Instance): { any }
	local inside = {}
	for _, p in ipairs(Weld.parts(w)) do
		inside[p] = true
	end
	local out, seen = {}, {}
	for p in pairs(inside) do
		for _, j in ipairs(p:GetJoints()) do
			if not seen[j] then
				seen[j] = true
				local a: BasePart?, b: BasePart?
				if j:IsA("JointInstance") or j:IsA("WeldConstraint") then
					a, b = (j :: any).Part0, (j :: any).Part1
				elseif j:IsA("Constraint") then
					a, b = partOf((j :: any).Attachment0), partOf((j :: any).Attachment1)
				end
				if a and b then
					if inside[a] and not inside[b] then
						table.insert(out, { joint = j, inside = a, outside = b })
					elseif inside[b] and not inside[a] then
						table.insert(out, { joint = j, inside = b, outside = a })
					end
				end
			end
		end
	end
	return out
end

local function gripAttachment(part: Instance): Attachment?
	local best: Attachment? = nil
	for _, c in ipairs(part:GetChildren()) do
		if c:IsA("Attachment") and not c:IsA("Bone") and string.find(c.Name, "GripAttachment$") then
			if not best or string.find(c.Name, "^Right") then
				best = c
			end
		end
	end
	return best
end

-- Where a weapon is held on a target: its grip attachment (RightGripAttachment...), else the part / bone itself.
-- Roblox holds tools turned -90° about X. R15's grip attachment has that turn in it, R6's does not (it adds the turn
-- when a tool is equipped), so R6 arms get it here; accessories match attachment to attachment, with no turn.
function Weld.targetFrame(target: Instance, w: Instance?): CFrame
	if target:IsA("Bone") then
		return target.WorldCFrame
	end
	local att = gripAttachment(target)
	if att and (target.Name == "Right Arm" or target.Name == "Left Arm") and not (w and w:IsA("Accoutrement"))
		and att.CFrame.UpVector.Y > 0.99 then
		return att.WorldCFrame * CFrame.Angles(math.rad(-90), 0, 0)
	end
	return if att then att.WorldCFrame else (target :: BasePart).CFrame
end

-- The weapon's own grip: a Tool's Grip, a Grip / GripAttachment attachment, else its main part.
function Weld.weaponFrame(w: Instance, main: BasePart): CFrame
	if w:IsA("Tool") then
		return main.CFrame * w.Grip
	end
	for _, d in ipairs(w:GetDescendants()) do
		if d:IsA("Attachment") and (d.Name == "Grip" or string.find(d.Name, "GripAttachment$")) then
			return d.WorldCFrame
		end
	end
	return main.CFrame
end

-- Rigs in the workspace (not the weapon itself), nearest first.
function Weld.rigs(w: Instance): { Model }
	local out = {}
	local from = Weld.mainPart(w)
	for _, d in ipairs(workspace:GetDescendants()) do
		-- (a rig the weapon already sits in counts: re-welding an animatable weapon)
		if d:IsA("Model") and d ~= w and not d:IsDescendantOf(w) and Rig.isRig(d) then
			table.insert(out, d)
		end
	end
	if from then
		local p = from.Position
		table.sort(out, function(a, b)
			return (a:GetPivot().Position - p).Magnitude < (b:GetPivot().Position - p).Magnitude
		end)
	end
	return out
end

-- A piece of an auto-welded outfit (Dress) stands for the body part it is welded to.
function Weld.bodyPart(inst: Instance): Instance
	if inst.Parent and inst.Parent:GetAttribute("RigKitOutfit") then
		local w = inst:FindFirstChild("RigKitWeld")
		if w and w:IsA("WeldConstraint") and w.Part0 and w.Part0 ~= inst then
			return w.Part0
		end
	end
	return inst
end

-- What a weapon can go on in a rig: { inst, tag } with hands and arms first, then the rest, then bones.
function Weld.targets(rig: Model, w: Instance?): { any }
	local parts, bones = {}, {}
	local own = if w then Weld.handleOf(w) else nil
	for _, d in ipairs(rig:GetDescendants()) do
		if d ~= own and not (w and (d == w or d:IsDescendantOf(w))) and Weld.bodyPart(d) == d then
			if d:IsA("BasePart") then
				table.insert(parts, { inst = d, tag = if gripAttachment(d) then "grip" else "" })
			elseif d:IsA("Bone") then
				table.insert(bones, { inst = d, tag = "bone" })
			end
		end
	end
	local function key(e): (number, string)
		local n = e.inst.Name
		local r = RANK[n] or 100
		if e.tag == "grip" then
			r = math.min(r, 50)
		elseif r == 100 and (string.find(n, "Hand") or string.find(n, "Arm")) then
			r = 60
		end
		return r, n
	end
	local function sort(list)
		table.sort(list, function(a, b)
			local ra, na = key(a)
			local rb, nb = key(b)
			if ra ~= rb then
				return ra < rb
			end
			return na < nb
		end)
	end
	sort(parts)
	sort(bones)
	for _, b in ipairs(bones) do
		table.insert(parts, b)
	end
	return parts
end

local function motorOf(handle: Instance): Motor6D?
	for _, j in ipairs(if handle:IsA("BasePart") then handle:GetJoints() else {}) do
		if j:IsA("Motor6D") and j.Part1 == handle then
			return j
		end
	end
	return nil
end

-- The handle made for a weapon here, if it has one.
function Weld.handleOf(w: Instance): Instance?
	for _, e in ipairs(Weld.outsideJoints(w)) do
		local x = if e.joint:IsA("RigidConstraint") then e.joint.Attachment0 else e.outside
		if isOurs(x) then
			return x
		end
	end
	return nil
end

-- Take the weapon off whatever it is welded to outside itself, and its handle with it (but not keep, or one that
-- something else is on too). -> number of joints removed.
function Weld.unweld(w: Instance, keep: Instance?): number
	local n = 0
	local handle = Weld.handleOf(w)
	for _, e in ipairs(Weld.outsideJoints(w)) do
		local j = e.joint
		if j:IsA("Constraint") then
			for _, a in ipairs({ (j :: any).Attachment0, (j :: any).Attachment1 }) do
				if a and a.Name == "RigKitGrip" and a:IsDescendantOf(w) then
					a.Parent = nil
				end
			end
		end
		-- Parent = nil, not Destroy(): a destroyed instance can't be brought back, so Ctrl+Z couldn't undo it
		j.Parent = nil
		n += 1
	end
	if handle and handle ~= keep then
		local motor = motorOf(handle)
		local used = if handle:IsA("Bone") then #handle:GetConstraints() > 0
			else #(handle :: BasePart):GetJoints() > (if motor then 1 else 0)
		if not used then
			if motor then
				motor.Parent = nil
			end
			handle.Parent = nil
		end
	end
	w:SetAttribute("RigKitHeld", nil)
	return n
end

-- Take the weapon off and out of the rig, and anchor it where it is. -> number of joints removed.
function Weld.detach(w: Instance): number
	local held = Weld.heldBy(w)
	local n = Weld.unweld(w)
	local rig = if held then Rig.modelOf(held) else nil
	if n > 0 then
		for _, p in ipairs(Weld.parts(w)) do
			p.Anchored = true
		end
		if rig and w:IsDescendantOf(rig) then
			w.Parent = rig.Parent
		end
	end
	return n
end

-- What a rig holds: { item, target, animatable }. Welds made here, and Motor6Ds to parts a character doesn't have;
-- not accessories, nor the clothes of an auto-welded outfit.
function Weld.held(rig: Model): { any }
	local out, seen = {}, {}
	local standard = rig:FindFirstChild("Torso") ~= nil or rig:FindFirstChild("UpperTorso") ~= nil
	for _, p in ipairs(rig:GetDescendants()) do
		if p:IsA("BasePart") then
			for _, j in ipairs(p:GetJoints()) do
				local q: BasePart? = nil
				if j:IsA("JointInstance") or j:IsA("WeldConstraint") then
					local a, b = (j :: any).Part0, (j :: any).Part1
					q = if a == p then b else a
				elseif j:IsA("RigidConstraint") then
					q = partOf(j.Attachment1)
				end
				local item = if q and not isOurs(q) then Weld.weaponOf(q) else nil
				if item and not seen[item] and (item:GetAttribute("RigKitHeld") ~= nil
					or (standard and j:IsA("Motor6D") and j.Part1 == q and not Weld.BODY[(q :: BasePart).Name])) then
					local target, animatable = Weld.heldBy(item)
					if target and target:IsDescendantOf(rig) then
						seen[item] = true
						table.insert(out, { item = item, target = target, animatable = animatable })
					end
				end
			end
		end
	end
	table.sort(out, function(a, b)
		return a.item.Name < b.item.Name
	end)
	return out
end

-- A name no other channel of the rig has: animations find a part by its name, so two "Handle"s would share one.
local function freeName(rig: Model, base: string, own: Instance): string
	local taken = {}
	for inst in pairs(Rig.new(rig).byInst) do
		if inst ~= own then
			taken[inst.Name] = true
		end
	end
	local name, i = base, 2
	while taken[name] do
		name = base .. i
		i += 1
	end
	return name
end

-- goal: where the weapon's main part goes (world space), instead of snapping grip to grip.
-- light: no weight and no collisions, so it never pushes the character. name: the channel an animatable weapon gets.
-- handle: put an invisible handle part of this name between them ("" = Handle, HandleL on a left arm); it is always
-- animatable, whatever animatable says.
export type WeldOptions = { snap: boolean, animatable: boolean, rig: Model?, goal: CFrame?, light: boolean?, name: string?,
	handle: string? }

function Weld.handleName(target: Instance, typed: string): string
	local name = string.match(typed, "^%s*(.-)%s*$") :: string
	if name ~= "" then
		return name
	end
	return if string.find(target.Name, "^[Ll]eft") or string.find(target.Name, "[%._ ][Ll]$") then "HandleL" else "Handle"
end

-- The handle for w on target: a small see-through cube where the hand grips, turned like the arm. A bone gets a bone.
local function makeHandle(w: Instance, main: BasePart, target: Instance, rig: Model?, opts: WeldOptions): Instance
	local name = Weld.handleName(target, opts.handle :: string)
	if rig then
		name = freeName(rig, name, target)
	end
	local hand, fist = Sword.handFrame(target, rig)
	local isHand = target:IsA("Bone") or gripAttachment(target) ~= nil or string.find(target.Name, "Arm$") ~= nil
		or string.find(target.Name, "Hand$") ~= nil
	local at = if isHand or opts.goal then hand.Position
		elseif opts.snap then Weld.targetFrame(target, w).Position
		else Weld.weaponFrame(w, main).Position
	if target:IsA("Bone") then
		local b = Instance.new("Bone")
		b.Name = name
		b.CFrame = CFrame.new(target.WorldCFrame:PointToObjectSpace(at))
		b:SetAttribute(HANDLE, "weld")
		b.Parent = target
		return b
	end
	local t = target :: BasePart
	local p = Instance.new("Part")
	p.Name = name
	p.Size = Vector3.one * math.clamp(fist * 0.26, 0.1, 0.5)
	p.Transparency = 1
	p.CastShadow, p.Massless = false, true
	p.CanCollide, p.CanTouch, p.CanQuery = false, false, false
	p.CFrame = t.CFrame.Rotation + at
	p:SetAttribute(HANDLE, "weld")
	p.Parent = rig or t.Parent
	local mo = Instance.new("Motor6D")
	mo.Name = name
	mo.Part0, mo.Part1 = t, p
	mo.C0 = t.CFrame:ToObjectSpace(p.CFrame)
	mo.Parent = t
	return p
end

-- Weld w to target (a part or a bone). Replaces any weld it already has to the outside, joins its own loose
-- parts to its main part and unanchors it. -> the new joint.
function Weld.weld(w: Instance, target: Instance, opts: WeldOptions): Instance
	local main = Weld.mainPart(w)
	assert(main, "Nothing to weld: " .. w.Name .. " has no parts.")
	assert(target ~= w and not target:IsDescendantOf(w), "Pick a part of the rig, not of " .. w.Name .. ".")
	local isBone = target:IsA("Bone")
	assert(isBone or target:IsA("BasePart"), "Weld to a part or a bone.")
	assert(opts.handle or not (isBone and opts.animatable), "A Motor6D needs a part; pick a part, or turn Animatable off.")
	local m = main :: BasePart

	local rig = opts.rig or Rig.modelOf(target)
	local onHandle = target:GetAttribute(HANDLE) ~= nil -- the target is a handle already
	local handle: Instance? = nil
	if opts.handle and not onHandle and Weld.heldBy(w) == target then
		handle = Weld.handleOf(w) -- the one it has on this arm stays, and its animations with it
	end
	Weld.unweld(w, handle)
	local parts = Weld.parts(w)
	if opts.snap or opts.goal then
		local delta = if opts.goal then opts.goal * m.CFrame:Inverse()
			else Weld.targetFrame(target, w) * Weld.weaponFrame(w, m):Inverse()
		local goal = {}
		for _, p in ipairs(parts) do
			goal[p] = delta * p.CFrame
		end
		for _, p in ipairs(parts) do
			p.CFrame = goal[p] -- absolute, so parts already welded together end up right too
		end
	end
	-- loose parts of the weapon follow its main part
	local joined = {}
	for _, p in ipairs(m:GetConnectedParts(true)) do
		joined[p] = true
	end
	for _, p in ipairs(parts) do
		if p ~= m and not joined[p] then
			local wc = Instance.new("WeldConstraint")
			wc.Name = "RigKitWeld"
			wc.Part0, wc.Part1 = m, p
			wc.Parent = p
			for _, q in ipairs(p:GetConnectedParts(true)) do
				joined[q] = true
			end
		end
	end
	for _, p in ipairs(parts) do
		p.Anchored = false
		if opts.light then
			p.Massless, p.CanCollide = true, false
		end
	end
	w:SetAttribute("RigKitHeld", target.Name)
	if handle then
		local name = Weld.handleName(target, opts.handle :: string)
		if name ~= handle.Name and rig then
			handle.Name = freeName(rig, name, handle)
			local motor = motorOf(handle)
			if motor then
				motor.Name = handle.Name
			end
		end
	elseif opts.handle and not onHandle then
		handle = makeHandle(w, m, target, rig, opts)
	end
	local hold: Instance = handle or target

	local joint: Instance
	if isBone then
		local att = Instance.new("Attachment")
		att.Name = "RigKitGrip"
		att.Parent = m
		att.WorldCFrame = (hold :: Bone).WorldCFrame
		local rc = Instance.new("RigidConstraint")
		rc.Name = "RigKitWeld"
		rc.Attachment0, rc.Attachment1 = hold :: Bone, att
		rc.Parent = m
		joint = rc
	elseif opts.animatable and not opts.handle then
		local t = target :: BasePart
		if rig and not w:IsA("Tool") then -- (a Tool's part has to stay "Handle")
			m.Name = freeName(rig, if opts.name and opts.name ~= "" then opts.name else m.Name, m)
		end
		local mo = Instance.new("Motor6D")
		mo.Name = m.Name
		mo.Part0, mo.Part1 = t, m
		mo.C0 = t.CFrame:ToObjectSpace(m.CFrame)
		mo.C1 = CFrame.identity
		mo.Parent = t
		joint = mo
		if rig and not w:IsDescendantOf(rig) then
			w.Parent = rig
		end
	else
		local wc = Instance.new("WeldConstraint")
		wc.Name = "RigKitWeld"
		wc.Part0, wc.Part1 = hold :: BasePart, m
		wc.Parent = m
		joint = wc
		if opts.handle and rig and not w:IsDescendantOf(rig) then
			w.Parent = rig
		end
	end
	return joint
end

------------------------------------------------------------------------------------------------ swords
-- Whether whoever made the weapon already set how it is held.
function Weld.hasGrip(w: Instance): boolean
	if w:IsA("Tool") then
		return w.Grip ~= CFrame.identity
	end
	for _, d in ipairs(w:GetDescendants()) do
		if d:IsA("Attachment") and (d.Name == "Grip" or string.find(d.Name, "GripAttachment$")) then
			return true
		end
	end
	return false
end

-- Whether a model's parts all touch, i.e. it is one object and not a group of things standing apart.
function Weld.oneThing(w: Instance): boolean
	local boxes = {}
	for _, p in ipairs(Weld.parts(w)) do
		local cf, s = p.CFrame, p.Size / 2
		local h = cf.XVector:Abs() * s.X + cf.YVector:Abs() * s.Y + cf.ZVector:Abs() * s.Z + Vector3.one * 0.05
		table.insert(boxes, { lo = cf.Position - h, hi = cf.Position + h })
	end
	local reached, queue = { [1] = true }, { 1 }
	local n = math.min(#boxes, 1)
	while #queue > 0 do
		local a = boxes[table.remove(queue) :: number]
		for i, b in ipairs(boxes) do
			local shared = if a then a.hi:Min(b.hi) - a.lo:Max(b.lo) else -Vector3.one
			if not reached[i] and shared.X >= 0 and shared.Y >= 0 and shared.Z >= 0 then
				reached[i] = true
				n += 1
				table.insert(queue, i)
			end
		end
	end
	return n == #boxes
end

function Weld.shape(w: Instance): Sword.Shape?
	local main, parts = Weld.mainPart(w), Weld.parts(w)
	if not main or #parts > 80 then -- a map or a whole character, not a weapon
		return nil
	end
	return Sword.shape(parts, main)
end

-- Weld w into a hand the way a sword is held. -> the joint, and whether the blade has one clear cutting edge
function Weld.holdSword(w: Instance, target: Instance, shape: Sword.Shape, animatable: boolean, rig: Model?,
	light: boolean?, name: string?, handle: string?): (Instance, boolean)
	local hand, fist = Sword.handFrame(target, rig)
	local hold, oneEdge = shape.holdAt(fist)
	return Weld.weld(w, target, { snap = false, animatable = animatable, rig = rig, goal = hand * hold:Inverse(),
		light = light, name = name, handle = handle }), oneEdge
end

-- What w is welded to: the part or bone (not the handle between them), and whether by a Motor6D.
function Weld.heldBy(w: Instance): (Instance?, boolean)
	for _, e in ipairs(Weld.outsideJoints(w)) do
		if e.joint:IsA("RigidConstraint") then
			local bone = (e.joint :: RigidConstraint).Attachment0
			return if isOurs(bone) then (bone :: Attachment).Parent else bone, false
		end
		if isOurs(e.outside) then
			local motor = motorOf(e.outside)
			return if motor then motor.Part0 else nil, true
		end
		return e.outside, e.joint:IsA("Motor6D")
	end
	return nil, false
end

-- Correct a held sword: "ends" holds it by its other end, "edge" turns the blade over, "quarter" turns it 90°.
-- Works from where the sword is now, so it stays right after Ctrl+Z or a move by hand.
function Weld.turnHeld(w: Instance, how: string): Instance
	local target, animatable = Weld.heldBy(w)
	assert(target, w.Name .. " is not in a hand yet; use Hold sword first.")
	local main = Weld.mainPart(w) :: BasePart
	local rig = Rig.modelOf(target)
	local hand, fist = Sword.handFrame(target, rig)
	local goal
	if how == "ends" then
		local shape = Weld.shape(w)
		assert(shape, "Nothing to measure on " .. w.Name .. ".")
		local usual = shape.holdAt(fist)
		local forward = (main.CFrame * usual).LookVector:Dot(hand.LookVector) > 0
		goal = hand * shape.holdAt(fist, forward):Inverse()
	else
		local roll = CFrame.Angles(0, 0, math.rad(if how == "edge" then 180 else 90))
		goal = hand * roll * hand:Inverse() * main.CFrame
	end
	local handle = Weld.handleOf(w)
	return Weld.weld(w, target, { snap = false, animatable = animatable, rig = rig, goal = goal,
		handle = if handle then handle.Name else nil })
end

return Weld
