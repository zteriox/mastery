--!strict
-- Welding a weapon (a Tool, accessory, model or part) to a rig: the logic behind the Rig tab's weld popup.
-- The flow follows Eclipse's binder: pick what to weld, pick the part it goes on, then weld it snapped to the
-- grip or where it is. A WeldConstraint by default; "animatable" makes a Motor6D instead (and moves the weapon
-- into the rig, so Blender can animate it); a Bone target (skinned rigs) gets a RigidConstraint, since a
-- WeldConstraint can only join parts.
-- With a handle (WeldOptions.handle) the weapon isn't joined to the arm itself: arm -> Motor6D -> an invisible part with
-- a name of your own -> WeldConstraint -> weapon. Animations move that part by its name, as a Handle bone in Blender.

local Rig = require(script.Parent.Rig)
local Hands = require(script.Parent.Hands)
local Sword = require(script.Parent.Sword)

local Weld = {}

local PRIORITY = { "RightHand", "Right Arm", "LeftHand", "Left Arm", "UpperTorso", "Torso", "LowerTorso", "Head",
	"HumanoidRootPart" }
local RANK = {}
for i, partName in ipairs(PRIORITY) do
	RANK[partName] = i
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

local function isOurs(inst: Instance?): boolean
	return inst ~= nil and inst:GetAttribute(HANDLE) == "weld"
end

-- What to weld, from a selected instance: a part climbs to its Tool / accessory / non-rig model.
function Weld.weaponOf(inst: Instance?): Instance?
	-- (the Workspace is a Model too, and never the weapon: a loose part in it stands for itself)
	if not inst or inst:IsA("WorldRoot") or inst:IsA("Terrain") or Rig.isPluginGui(inst) then
		return nil
	end
	if isOurs(inst) and inst:IsA("BasePart") then -- a handle stands for the weapon on it
		for _, joint in ipairs(inst:GetJoints()) do
			if joint:IsA("WeldConstraint") then
				local other = if joint.Part0 == inst then joint.Part1 else joint.Part0
				return if other and not isOurs(other) then Weld.weaponOf(other) else nil
			end
		end
		return nil
	end
	if inst:IsA("BasePart") then
		local parent = inst.Parent
		if parent and parent:GetAttribute("RigKitOutfit") then
			return inst -- a piece of an auto-welded outfit moves on its own
		end
		if parent and (parent:IsA("Tool") or parent:IsA("Accoutrement")
			or (parent:IsA("Model") and not parent:IsA("WorldRoot") and not Rig.isRig(parent))) then
			return parent
		end
		return inst
	end
	if inst:IsA("Tool") or inst:IsA("Accoutrement") or inst:IsA("Model") then
		return inst
	end
	return nil
end

function Weld.parts(weapon: Instance): { BasePart }
	local parts = {}
	if weapon:IsA("BasePart") then
		table.insert(parts, weapon)
	end
	for _, descendant in ipairs(weapon:GetDescendants()) do
		if descendant:IsA("BasePart") then
			table.insert(parts, descendant)
		end
	end
	return parts
end

-- The part the weld goes on: a Tool's Handle, a model's PrimaryPart (or Handle, or biggest part).
function Weld.mainPart(weapon: Instance): BasePart?
	if weapon:IsA("BasePart") then
		return weapon
	end
	local handle = weapon:FindFirstChild("Handle")
	if (weapon:IsA("Tool") or weapon:IsA("Accoutrement")) and handle and handle:IsA("BasePart") then
		return handle
	end
	if weapon:IsA("Model") and weapon.PrimaryPart then
		return weapon.PrimaryPart
	end
	if handle and handle:IsA("BasePart") then
		return handle
	end
	local best, size = nil, -1
	for _, part in ipairs(Weld.parts(weapon)) do
		local volume = part.Size.X * part.Size.Y * part.Size.Z
		if volume > size then
			best, size = part, volume
		end
	end
	return best
end

-- The part an attachment or part belongs to.
local function partOf(inst: Instance?): BasePart?
	while inst and not inst:IsA("BasePart") do
		inst = inst.Parent
	end
	return inst :: BasePart?
end

-- Joints and constraints between the weapon and anything outside it: { joint, inside, outside }.
function Weld.outsideJoints(weapon: Instance): { any }
	local inside = {}
	for _, part in ipairs(Weld.parts(weapon)) do
		inside[part] = true
	end
	local found, seen = {}, {}
	for part in pairs(inside) do
		for _, joint in ipairs(part:GetJoints()) do
			if not seen[joint] then
				seen[joint] = true
				local partA: BasePart?, partB: BasePart?
				if joint:IsA("JointInstance") or joint:IsA("WeldConstraint") then
					partA, partB = (joint :: any).Part0, (joint :: any).Part1
				elseif joint:IsA("Constraint") then
					partA, partB = partOf((joint :: any).Attachment0), partOf((joint :: any).Attachment1)
				end
				if partA and partB then
					if inside[partA] and not inside[partB] then
						table.insert(found, { joint = joint, inside = partA, outside = partB })
					elseif inside[partB] and not inside[partA] then
						table.insert(found, { joint = joint, inside = partB, outside = partA })
					end
				end
			end
		end
	end
	return found
end

local function gripAttachment(part: Instance): Attachment?
	local best: Attachment? = nil
	for _, child in ipairs(part:GetChildren()) do
		if child:IsA("Attachment") and not child:IsA("Bone") and string.find(child.Name, "GripAttachment$") then
			if not best or string.find(child.Name, "^Right") then
				best = child
			end
		end
	end
	return best
end

-- Where a weapon is held on a target: its grip attachment (RightGripAttachment...), else the part / bone itself.
-- Roblox holds tools turned -90° about X. R15's grip attachment has that turn in it, R6's does not (it adds the turn
-- when a tool is equipped), so R6 arms get it here; accessories match attachment to attachment, with no turn.
function Weld.targetFrame(target: Instance, weapon: Instance?): CFrame
	if target:IsA("Bone") then
		return target.WorldCFrame
	end
	local grip = gripAttachment(target)
	if grip and (target.Name == "Right Arm" or target.Name == "Left Arm") and not (weapon and weapon:IsA("Accoutrement"))
		and grip.CFrame.UpVector.Y > 0.99 then
		return grip.WorldCFrame * CFrame.Angles(math.rad(-90), 0, 0)
	end
	return if grip then grip.WorldCFrame else (target :: BasePart).CFrame
end

-- The weapon's own grip: a Tool's Grip, a Grip / GripAttachment attachment, else its main part.
function Weld.weaponFrame(weapon: Instance, main: BasePart): CFrame
	if weapon:IsA("Tool") then
		return main.CFrame * weapon.Grip
	end
	for _, descendant in ipairs(weapon:GetDescendants()) do
		if descendant:IsA("Attachment") and (descendant.Name == "Grip" or string.find(descendant.Name, "GripAttachment$")) then
			return descendant.WorldCFrame
		end
	end
	return main.CFrame
end

-- Rigs in the workspace (not the weapon itself), nearest first.
function Weld.rigs(weapon: Instance): { Model }
	local found = {}
	local from = Weld.mainPart(weapon)
	for _, descendant in ipairs(Rig.every(workspace, "Model")) do
		-- (a rig the weapon already sits in counts: re-welding an animatable weapon)
		if descendant:IsA("Model") and descendant ~= weapon and not descendant:IsDescendantOf(weapon) and Rig.isRig(descendant) then
			table.insert(found, descendant)
		end
	end
	if from then
		local weaponAt = from.Position
		table.sort(found, function(first, second)
			return (first:GetPivot().Position - weaponAt).Magnitude < (second:GetPivot().Position - weaponAt).Magnitude
		end)
	end
	return found
end

-- A piece of an auto-welded outfit (Dress) stands for the body part it is welded to.
function Weld.bodyPart(inst: Instance): Instance
	if inst.Parent and inst.Parent:GetAttribute("RigKitOutfit") then
		local weld = inst:FindFirstChild("RigKitWeld")
		if weld and weld:IsA("WeldConstraint") and weld.Part0 and weld.Part0 ~= inst then
			return weld.Part0
		end
	end
	return inst
end

-- What a weapon can go on in a rig: { inst, tag } with hands and arms first, then the rest, then bones.
function Weld.targets(rig: Model, weapon: Instance?): { any }
	local parts, bones = {}, {}
	local ownHandle = if weapon then Weld.handleOf(weapon) else nil
	for _, descendant in ipairs(rig:GetDescendants()) do
		if descendant ~= ownHandle and not (weapon and (descendant == weapon or descendant:IsDescendantOf(weapon))) and Weld.bodyPart(descendant) == descendant then
			if descendant:IsA("BasePart") then
				table.insert(parts, { inst = descendant, tag = if gripAttachment(descendant) then "grip" else "" })
			elseif descendant:IsA("Bone") then
				table.insert(bones, { inst = descendant, tag = "bone" })
			end
		end
	end
	local function key(entry): (number, string)
		local name = entry.inst.Name
		local rank = RANK[name] or 100
		if entry.tag == "grip" then
			rank = math.min(rank, 50)
		elseif rank == 100 and (string.find(name, "Hand") or string.find(name, "Arm")) then
			rank = 60
		end
		return rank, name
	end
	local function sort(list)
		table.sort(list, function(first, second)
			local rankA, nameA = key(first)
			local rankB, nameB = key(second)
			if rankA ~= rankB then
				return rankA < rankB
			end
			return nameA < nameB
		end)
	end
	sort(parts)
	sort(bones)
	for _, second in ipairs(bones) do
		table.insert(parts, second)
	end
	return parts
end

local function motorOf(handle: Instance): Motor6D?
	for _, joint in ipairs(if handle:IsA("BasePart") then handle:GetJoints() else {}) do
		if joint:IsA("Motor6D") and joint.Part1 == handle then
			return joint
		end
	end
	return nil
end

-- The handle made for a weapon here, if it has one.
function Weld.handleOf(weapon: Instance): Instance?
	for _, entry in ipairs(Weld.outsideJoints(weapon)) do
		local holder = if entry.joint:IsA("RigidConstraint") then entry.joint.Attachment0 else entry.outside
		if isOurs(holder) then
			return holder
		end
	end
	return nil
end

-- Take the weapon off whatever it is welded to outside itself, and its handle with it (but not keep, or one that
-- something else is on too). -> number of joints removed.
function Weld.unweld(weapon: Instance, keep: Instance?): number
	local removed = 0
	local handle = Weld.handleOf(weapon)
	for _, entry in ipairs(Weld.outsideJoints(weapon)) do
		local joint = entry.joint
		if joint:IsA("Constraint") then
			for _, attachment in ipairs({ (joint :: any).Attachment0, (joint :: any).Attachment1 }) do
				if attachment and attachment.Name == "RigKitGrip" and attachment:IsDescendantOf(weapon) then
					attachment.Parent = nil
				end
			end
		end
		-- Parent = nil, not Destroy(): a destroyed instance can't be brought back, so Ctrl+Z couldn't undo it
		joint.Parent = nil
		removed += 1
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
	weapon:SetAttribute("RigKitHeld", nil)
	return removed
end

-- Take the weapon off and out of the rig, and anchor it where it is. -> number of joints removed.
function Weld.detach(weapon: Instance): number
	local held = Weld.heldBy(weapon)
	local removed = Weld.unweld(weapon)
	local rig = if held then Rig.modelOf(held) else nil
	if removed > 0 then
		for _, part in ipairs(Weld.parts(weapon)) do
			part.Anchored = true
		end
		if rig and weapon:IsDescendantOf(rig) then
			weapon.Parent = rig.Parent
		end
	end
	return removed
end

-- What a rig holds: { item, target, animatable }. Welds made here, and Motor6Ds to parts a character doesn't have;
-- not accessories, nor the clothes of an auto-welded outfit, nor finger hands.
function Weld.held(rig: Model): { any }
	local found, seen = {}, {}
	local standard = rig:FindFirstChild("Torso") ~= nil or rig:FindFirstChild("UpperTorso") ~= nil
	for _, part in ipairs(rig:GetDescendants()) do
		if part:IsA("BasePart") then
			for _, joint in ipairs(part:GetJoints()) do
				local other: BasePart? = nil
				if joint:IsA("JointInstance") or joint:IsA("WeldConstraint") then
					local part0, part1 = (joint :: any).Part0, (joint :: any).Part1
					other = if part0 == part then part1 else part0
				elseif joint:IsA("RigidConstraint") then
					other = partOf(joint.Attachment1)
				end
				local item = if other and not isOurs(other) and not Hands.has(other) then Weld.weaponOf(other) else nil
				if item and not seen[item] and (item:GetAttribute("RigKitHeld") ~= nil
					or (standard and joint:IsA("Motor6D") and joint.Part1 == other and not Weld.BODY[(other :: BasePart).Name])) then
					local target, animatable = Weld.heldBy(item)
					if target and target:IsDescendantOf(rig) then
						seen[item] = true
						table.insert(found, { item = item, target = target, animatable = animatable })
					end
				end
			end
		end
	end
	table.sort(found, function(part0, part1)
		return part0.item.Name < part1.item.Name
	end)
	return found
end

-- A name no other channel of the rig has: animations find a part by its name, so two "Handle"s would share one.
local function freeName(rig: Model, base: string, ownInst: Instance): string
	local taken = {}
	for inst in pairs(Rig.new(rig).byInst) do
		if inst ~= ownInst then
			taken[inst.Name] = true
		end
	end
	local name, number = base, 2
	while taken[name] do
		name = base .. number
		number += 1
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
local function makeHandle(weapon: Instance, main: BasePart, target: Instance, rig: Model?, opts: WeldOptions): Instance
	local name = Weld.handleName(target, opts.handle :: string)
	if rig then
		name = freeName(rig, name, target)
	end
	local hand, fist = Sword.handFrame(target, rig)
	local isHand = target:IsA("Bone") or gripAttachment(target) ~= nil or string.find(target.Name, "Arm$") ~= nil
		or string.find(target.Name, "Hand$") ~= nil
	local handleAt = if isHand or opts.goal then hand.Position
		elseif opts.snap then Weld.targetFrame(target, weapon).Position
		else Weld.weaponFrame(weapon, main).Position
	if target:IsA("Bone") then
		local bone = Instance.new("Bone")
		bone.Name = name
		bone.CFrame = CFrame.new(target.WorldCFrame:PointToObjectSpace(handleAt))
		bone:SetAttribute(HANDLE, "weld")
		bone.Parent = target
		return bone
	end
	local targetPart = target :: BasePart
	local part = Instance.new("Part")
	part.Name = name
	part.Size = Vector3.one * math.clamp(fist * 0.26, 0.1, 0.5)
	part.Transparency = 1
	part.CastShadow, part.Massless = false, true
	part.CanCollide, part.CanTouch, part.CanQuery = false, false, false
	part.CFrame = targetPart.CFrame.Rotation + handleAt
	part:SetAttribute(HANDLE, "weld")
	part.Parent = rig or targetPart.Parent
	local motor = Instance.new("Motor6D")
	motor.Name = name
	motor.Part0, motor.Part1 = targetPart, part
	motor.C0 = targetPart.CFrame:ToObjectSpace(part.CFrame)
	motor.Parent = targetPart
	return part
end

-- Weld w to target (a part or a bone). Replaces any weld it already has to the outside, joins its own loose
-- parts to its main part and unanchors it. -> the new joint.
function Weld.weld(weapon: Instance, target: Instance, opts: WeldOptions): Instance
	local main = Weld.mainPart(weapon)
	assert(main, "Nothing to weld: " .. weapon.Name .. " has no parts.")
	assert(target ~= weapon and not target:IsDescendantOf(weapon), "Pick a part of the rig, not of " .. weapon.Name .. ".")
	local isBone = target:IsA("Bone")
	assert(isBone or target:IsA("BasePart"), "Weld to a part or a bone.")
	assert(opts.handle or not (isBone and opts.animatable), "A Motor6D needs a part; pick a part, or turn Animatable off.")
	local mainPart = main :: BasePart

	local rig = opts.rig or Rig.modelOf(target)
	local onHandle = target:GetAttribute(HANDLE) ~= nil -- the target is a handle already
	local handle: Instance? = nil
	if opts.handle and not onHandle and Weld.heldBy(weapon) == target then
		handle = Weld.handleOf(weapon) -- the one it has on this arm stays, and its animations with it
	end
	Weld.unweld(weapon, handle)
	local parts = Weld.parts(weapon)
	if opts.snap or opts.goal then
		local delta = if opts.goal then opts.goal * mainPart.CFrame:Inverse()
			else Weld.targetFrame(target, weapon) * Weld.weaponFrame(weapon, mainPart):Inverse()
		local goal = {}
		for _, part in ipairs(parts) do
			goal[part] = delta * part.CFrame
		end
		for _, part in ipairs(parts) do
			part.CFrame = goal[part] -- absolute, so parts already welded together end up right too
		end
	end
	-- loose parts of the weapon follow its main part
	local joined = {}
	for _, part in ipairs(mainPart:GetConnectedParts(true)) do
		joined[part] = true
	end
	for _, part in ipairs(parts) do
		if part ~= mainPart and not joined[part] then
			local weldConstraint = Instance.new("WeldConstraint")
			weldConstraint.Name = "RigKitWeld"
			weldConstraint.Part0, weldConstraint.Part1 = mainPart, part
			weldConstraint.Parent = part
			for _, connected in ipairs(part:GetConnectedParts(true)) do
				joined[connected] = true
			end
		end
	end
	for _, part in ipairs(parts) do
		part.Anchored = false
		if opts.light then
			part.Massless, part.CanCollide = true, false
		end
	end
	weapon:SetAttribute("RigKitHeld", target.Name)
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
		handle = makeHandle(weapon, mainPart, target, rig, opts)
	end
	local hold: Instance = handle or target

	local joint: Instance
	if isBone then
		local grip = Instance.new("Attachment")
		grip.Name = "RigKitGrip"
		grip.Parent = mainPart
		grip.WorldCFrame = (hold :: Bone).WorldCFrame
		local rigid = Instance.new("RigidConstraint")
		rigid.Name = "RigKitWeld"
		rigid.Attachment0, rigid.Attachment1 = hold :: Bone, grip
		rigid.Parent = mainPart
		joint = rigid
	elseif opts.animatable and not opts.handle then
		local targetPart = target :: BasePart
		if rig and not weapon:IsA("Tool") then -- (a Tool's part has to stay "Handle")
			mainPart.Name = freeName(rig, if opts.name and opts.name ~= "" then opts.name else mainPart.Name, mainPart)
		end
		local newMotor = Instance.new("Motor6D")
		newMotor.Name = mainPart.Name
		newMotor.Part0, newMotor.Part1 = targetPart, mainPart
		newMotor.C0 = targetPart.CFrame:ToObjectSpace(mainPart.CFrame)
		newMotor.C1 = CFrame.identity
		newMotor.Parent = targetPart
		joint = newMotor
		if rig and not weapon:IsDescendantOf(rig) then
			weapon.Parent = rig
		end
	else
		local weldConstraint = Instance.new("WeldConstraint")
		weldConstraint.Name = "RigKitWeld"
		weldConstraint.Part0, weldConstraint.Part1 = hold :: BasePart, mainPart
		weldConstraint.Parent = mainPart
		joint = weldConstraint
		if opts.handle and rig and not weapon:IsDescendantOf(rig) then
			weapon.Parent = rig
		end
	end
	return joint
end

------------------------------------------------------------------------------------------------ swords
-- Whether whoever made the weapon already set how it is held.
function Weld.hasGrip(weapon: Instance): boolean
	if weapon:IsA("Tool") then
		return weapon.Grip ~= CFrame.identity
	end
	for _, descendant in ipairs(weapon:GetDescendants()) do
		if descendant:IsA("Attachment") and (descendant.Name == "Grip" or string.find(descendant.Name, "GripAttachment$")) then
			return true
		end
	end
	return false
end

-- Whether a model's parts all touch, i.e. it is one object and not a group of things standing apart.
function Weld.oneThing(weapon: Instance): boolean
	local boxes = {}
	for _, part in ipairs(Weld.parts(weapon)) do
		local cframe, halfSize = part.CFrame, part.Size / 2
		local reach = cframe.XVector:Abs() * halfSize.X + cframe.YVector:Abs() * halfSize.Y + cframe.ZVector:Abs() * halfSize.Z + Vector3.one * 0.05
		table.insert(boxes, { lo = cframe.Position - reach, hi = cframe.Position + reach })
	end
	local reached, queue = { [1] = true }, { 1 }
	local reachedCount = math.min(#boxes, 1)
	while #queue > 0 do
		local box = boxes[table.remove(queue) :: number]
		for index, otherBox in ipairs(boxes) do
			local shared = if box then box.hi:Min(otherBox.hi) - box.lo:Max(otherBox.lo) else -Vector3.one
			if not reached[index] and shared.X >= 0 and shared.Y >= 0 and shared.Z >= 0 then
				reached[index] = true
				reachedCount += 1
				table.insert(queue, index)
			end
		end
	end
	return reachedCount == #boxes
end

function Weld.shape(weapon: Instance): Sword.Shape?
	local main, parts = Weld.mainPart(weapon), Weld.parts(weapon)
	if not main or #parts > 80 then -- a map or a whole character, not a weapon
		return nil
	end
	return Sword.shape(parts, main)
end

-- Weld w into a hand the way a sword is held. -> the joint, and whether the blade has one clear cutting edge
function Weld.holdSword(weapon: Instance, target: Instance, shape: Sword.Shape, animatable: boolean, rig: Model?,
	light: boolean?, name: string?, handle: string?): (Instance, boolean)
	local hand, fist = Sword.handFrame(target, rig)
	local hold, oneEdge = shape.holdAt(fist)
	return Weld.weld(weapon, target, { snap = false, animatable = animatable, rig = rig, goal = hand * hold:Inverse(),
		light = light, name = name, handle = handle }), oneEdge
end

-- What w is welded to: the part or bone (not the handle between them), and whether by a Motor6D.
function Weld.heldBy(weapon: Instance): (Instance?, boolean)
	for _, entry in ipairs(Weld.outsideJoints(weapon)) do
		if entry.joint:IsA("RigidConstraint") then
			local bone = (entry.joint :: RigidConstraint).Attachment0
			return if isOurs(bone) then (bone :: Attachment).Parent else bone, false
		end
		if isOurs(entry.outside) then
			local motor = motorOf(entry.outside)
			return if motor then motor.Part0 else nil, true
		end
		return entry.outside, entry.joint:IsA("Motor6D")
	end
	return nil, false
end

-- Correct a held sword: "ends" holds it by its other end, "edge" turns the blade over, "quarter" turns it 90°.
-- Works from where the sword is now, so it stays right after Ctrl+Z or a move by hand.
function Weld.turnHeld(weapon: Instance, how: string): Instance
	local target, animatable = Weld.heldBy(weapon)
	assert(target, weapon.Name .. " is not in a hand yet; use Hold sword first.")
	local main = Weld.mainPart(weapon) :: BasePart
	local rig = Rig.modelOf(target)
	local hand, fist = Sword.handFrame(target, rig)
	local goal
	if how == "ends" then
		local shape = Weld.shape(weapon)
		assert(shape, "Nothing to measure on " .. weapon.Name .. ".")
		local usual = shape.holdAt(fist)
		local forward = (main.CFrame * usual).LookVector:Dot(hand.LookVector) > 0
		goal = hand * shape.holdAt(fist, forward):Inverse()
	else
		local roll = CFrame.Angles(0, 0, math.rad(if how == "edge" then 180 else 90))
		goal = hand * roll * hand:Inverse() * main.CFrame
	end
	local handle = Weld.handleOf(weapon)
	return Weld.weld(weapon, target, { snap = false, animatable = animatable, rig = rig, goal = goal,
		handle = if handle then handle.Name else nil })
end

return Weld
