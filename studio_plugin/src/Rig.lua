--!strict
-- The rig as Blender sees it: a tree of channels (Motor6D parts, AnimationConstraints and Bones) from the
-- model's PrimaryPart (or the part that holds the rest), and the conversions between Blender's animation JSON and a KeyframeSequence.
-- Same rules as RBXMonkey's Studio plugin, so animations made with either open in the other:
--   * a channel is named after its part (Motor6D / AnimationConstraint) or its Bone;
--   * a pose's CFrame is the joint transform Blender sent, unchanged (a custom rig's bones: fitted to this rig, Rig:fit);
--   * a part with no key at a time but keyed children gets a Weight-0 pose, missing keys stay missing;
--   * on a deform (Bone) rig the PrimaryPart pose is a structural root marked BlenderAnimationsStructuralRoot.

local Publish = require(script.Parent.Publish)

local Rig = {}
Rig.__index = Rig

export type Node = {
	inst: Instance,
	name: string,
	parent: Node?,
	children: { Node },
	poses: { [number]: { cf: CFrame, style: string, dir: string } },
	joint: Instance?,
	isBone: boolean,
}

local function newNode(inst: Instance, parent: Node?, joint: Instance?): Node
	return { inst = inst, name = inst.Name, parent = parent, children = {}, poses = {}, joint = joint,
		isBone = inst:IsA("Bone") }
end

local function jointParts(joint: Instance): (Instance?, Instance?)
	if joint:IsA("Motor6D") then
		return (joint :: Motor6D).Part0, (joint :: Motor6D).Part1
	elseif joint:IsA("AnimationConstraint") then
		local attachment0, attachment1 = (joint :: AnimationConstraint).Attachment0, (joint :: AnimationConstraint).Attachment1
		return attachment0 and attachment0.Parent, attachment1 and attachment1.Parent
	end
	return nil, nil
end

-- Its own joint or bone: one that isn't in a model inside it. (A folder of rigs is no rig, nor is a sword a rig holds.)
local function ownJoint(model: Instance): boolean
	for _, descendant in ipairs((model :: any):QueryDescendants("Motor6D, AnimationConstraint, Bone")) do
		if descendant:FindFirstAncestorWhichIsA("Model") == model then
			return true
		end
	end
	return false
end

-- A custom rig often has no PrimaryPart: then its joints say that it is one.
function Rig.isRig(model: Instance?): boolean
	if model == nil or not model:IsA("Model") or model:IsA("WorldRoot") then
		return false
	end
	local brain = model:FindFirstChildOfClass("Humanoid") or model:FindFirstChildOfClass("AnimationController")
	if (model :: Model).PrimaryPart then
		return brain ~= nil or model:FindFirstChildWhichIsA("Motor6D", true) ~= nil or ownJoint(model)
	end
	if not ownJoint(model) then
		return false
	end
	local above = model.Parent
	while not brain and above and above ~= workspace and above ~= game do -- a part of a bigger rig
		if above:IsA("Model") and (above:FindFirstChildOfClass("Humanoid") or above:FindFirstChildOfClass("AnimationController")) then
			return false
		end
		above = above.Parent
	end
	return true
end

-- The part a rig is built from: its PrimaryPart, or the one that holds the most of it.
function Rig.rootOf(model: Model): BasePart?
	local named = model.PrimaryPart or model:FindFirstChild("HumanoidRootPart")
	if named and named:IsA("BasePart") then
		return named
	end
	local kids: { [Instance]: { Instance } } = {}
	local held: { [Instance]: boolean } = {}
	local order: { Instance } = {}
	for _, descendant in ipairs(model:GetDescendants()) do
		local parent, child = jointParts(descendant)
		if descendant:IsA("Bone") then
			parent, child = descendant.Parent, descendant
		end
		if parent and child then
			if not kids[parent] then
				kids[parent] = {}
				table.insert(order, parent)
			end
			table.insert(kids[parent], child)
			held[child] = true
		end
	end
	local best, most = nil, 0
	for _, top in ipairs(order) do
		if top:IsA("BasePart") and not held[top] then
			local seen, todo, count = { [top] = true }, { top }, 0
			while #todo > 0 do
				count += 1
				for _, child in ipairs(kids[table.remove(todo) :: Instance] or {}) do
					if not seen[child] then
						seen[child] = true
						table.insert(todo, child)
					end
				end
			end
			if count > most then
				best, most = top, count
			end
		end
	end
	return (best or model:FindFirstChildWhichIsA("BasePart", true)) :: BasePart?
end

-- The rig model an instance belongs to (itself, or the nearest ancestor that is a rig).
-- Other plugins' own GUI (CoreGui) holds models too, e.g. desktop-pet avatars: never treat those as the user's.
function Rig.isPluginGui(inst: Instance): boolean
	local ok, inside = pcall(function()
		return inst:IsDescendantOf(game:GetService("CoreGui"))
	end)
	return ok and inside
end

function Rig.modelOf(inst: Instance?): Model?
	if inst and Rig.isPluginGui(inst) then
		return nil
	end
	local current = inst
	while current and current ~= game and current ~= workspace do
		if Rig.isRig(current) then
			return current :: Model
		end
		current = current.Parent
	end
	return nil
end

function Rig.new(model: Model)
	local self = setmetatable({}, Rig)
	self.model = model
	self.byName = {} :: { [string]: Node }
	self.byInst = {} :: { [Instance]: Node }
	self.isDeform = false
	self.faceControls = {} :: { [string]: { [number]: number } }
	self.length = 0

	local joints: { [Instance]: { Instance } } = {}
	local bones: { Bone } = {}
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:IsA("Bone") then
			table.insert(bones, descendant)
		elseif descendant:IsA("Motor6D") or descendant:IsA("AnimationConstraint") then
			local part0, part1 = jointParts(descendant)
			for _, part in ipairs({ part0, part1 }) do
				if part then
					joints[part] = joints[part] or {}
					table.insert(joints[part], descendant)
				end
			end
		end
	end
	self.isDeform = #bones > 0

	local function add(node: Node)
		self.byInst[node.inst] = node
		if self.byName[node.name] == nil or (node.isBone and not self.byName[node.name].isBone) then
			self.byName[node.name] = node
		end
	end

	-- the top of the joint tree: an R6 avatar's PrimaryPart is its Head, with every joint above it
	local root: Instance = Rig.rootOf(model) :: BasePart
	local climbed = { [root] = true }
	local above: Instance? = root
	while above do
		root, above = above, nil
		for _, joint in ipairs(joints[root] or {}) do
			local part0, part1 = jointParts(joint)
			if joint:IsA("Motor6D") and part1 == root and part0 and not climbed[part0] and part0:IsDescendantOf(model) then
				climbed[part0] = true
				above = part0
				break
			end
		end
	end
	self.root = newNode(root, nil, nil)
	add(self.root)
	local queue = { self.root }
	local seen: { [Instance]: boolean } = { [root] = true }
	while #queue > 0 do
		local node = table.remove(queue, 1) :: Node
		local list = joints[node.inst] or {}
		table.sort(list, function(first, second) return first.Name < second.Name end)
		for _, joint in ipairs(list) do
			local part0, part1 = jointParts(joint)
			-- Motor6D: parent is Part0; AnimationConstraint: either side
			local other = if part0 == node.inst then part1 elseif joint:IsA("AnimationConstraint") and part1 == node.inst then part0 else nil
			if other and not seen[other] and other:IsDescendantOf(model) then
				seen[other] = true
				local child = newNode(other, node, joint)
				table.insert(node.children, child)
				add(child)
				table.insert(queue, child)
			end
		end
	end

	-- a skinned part held by a weld (a cape, or the whole body on a HumanoidRootPart) has bones but no joint of its own
	for _, bone in ipairs(bones) do
		local part = bone.Parent
		if part and part:IsA("BasePart") and not self.byInst[part] then
			local child = newNode(part, self.root, nil)
			table.insert(self.root.children, child)
			add(child)
		end
	end

	-- bones hang off a part in the tree, or off another bone
	local pending = bones
	for _ = 1, #bones + 1 do
		local left = {}
		for _, second in ipairs(pending) do
			local parentNode = second.Parent and self.byInst[second.Parent]
			if parentNode then
				local child = newNode(second, parentNode, nil)
				table.insert(parentNode.children, child)
				add(child)
			else
				table.insert(left, second)
			end
		end
		if #left == 0 or #left == #pending then
			for _, second in ipairs(left) do
				warn("[Mastery] bone has no rig part above it:", second:GetFullName())
			end
			break
		end
		pending = left
	end
	return self
end

function Rig:clear()
	for _, node in pairs(self.byInst) do
		node.poses = {}
	end
	self.faceControls = {}
	self.events = {} -- { t, name, value }: animation events put on the clip in Blender
	self.length = 0
end

function Rig:channelCount(): number
	local count = 0
	for _ in pairs(self.byName) do
		count += 1
	end
	return count - 1
end

local function poseParts(data: any): (any, string, string)
	if type(data) ~= "table" then
		return nil, "Linear", "Out"
	end
	if type(data[1]) == "table" then
		return data[1], data[2] or "Linear", data[3] or "Out"
	elseif data.components ~= nil then
		return data.components, data.easingStyle or "Linear", data.easingDirection or "Out"
	end
	return data, "Linear", "Out"
end

-- Ways a rig can face against how Blender wrote it. An FBX comes in turned round: first, for a straight pole of bones fits every way
local YAWS = { math.pi, 0, math.pi / 2, -math.pi / 2 }

-- Where this rig's bones differ from the rig the animation was made on: how many times bigger it is, and for each bone how
-- its axes are turned from the ones the poses are written in. rest: { [bone]: { parent, cf } }, from Blender.
function Rig:fit(rest: any): (number, { [string]: CFrame })
	local turns: { [string]: CFrame } = {}
	if type(rest) ~= "table" then
		return 1, turns
	end
	local here: { [string]: CFrame } = {} -- every bone at rest, from the root part
	local function walk(node: Node, above: CFrame)
		local joint, place = node.joint, above
		if node.isBone then
			place = above * (node.inst :: Bone).CFrame
			if self.byName[node.name] == node then
				here[node.name] = place
			end
		elseif joint and joint:IsA("Motor6D") then
			place = above * (joint :: Motor6D).C0 * (joint :: Motor6D).C1:Inverse()
		elseif node.parent and node.inst:IsA("BasePart") and self.root.inst:IsA("BasePart") then
			place = (self.root.inst :: BasePart).CFrame:ToObjectSpace((node.inst :: BasePart).CFrame)
		end
		for _, child in ipairs(node.children) do
			walk(child, place)
		end
	end
	walk(self.root, CFrame.identity)

	local there: { [string]: CFrame } = {}
	local names: { string } = {}
	for name, entry in pairs(rest) do
		local cf = type(entry) == "table" and entry.cf
		if here[name] and type(cf) == "table" and #cf == 12 then
			there[name] = CFrame.new(table.unpack(cf))
			table.insert(names, name)
		end
	end
	local ratios: { number } = {}
	for _, name in ipairs(names) do
		local parent, up = rest[name].parent, (self.byName[name] :: Node).parent
		if parent and there[parent] and up and up.isBone and up.name == parent then
			local far = (there[name].Position - there[parent].Position).Magnitude
			local own = (here[name].Position - here[parent].Position).Magnitude
			if far > 1e-3 and own > 1e-3 then
				table.insert(ratios, own / far)
			end
		end
	end
	if #ratios == 0 then
		return 1, turns
	end
	table.sort(ratios)
	local size = ratios[math.ceil(#ratios / 2)]
	if math.abs(size - 1) < 0.005 then
		size = 1
	end

	-- the axes only when it is the same rig in the same rest pose: its bones lie where they lay in Blender
	local middleHere, middleThere = Vector3.zero, Vector3.zero
	for _, name in ipairs(names) do
		middleHere += here[name].Position / #names
		middleThere += there[name].Position / #names
	end
	local spread, best, facing = 0, math.huge, CFrame.identity
	for _, name in ipairs(names) do
		spread += (here[name].Position - middleHere).Magnitude / #names
	end
	for _, yaw in ipairs(YAWS) do
		local turn, off = CFrame.Angles(0, yaw, 0), 0
		for _, name in ipairs(names) do
			off += (turn * ((there[name].Position - middleThere) * size) - (here[name].Position - middleHere)).Magnitude / #names
		end
		if off < best - spread * 0.001 then
			best, facing = off, turn
		end
	end
	if best > spread * 0.03 then
		return size, turns
	end
	for _, name in ipairs(names) do
		local turn = (facing * there[name].Rotation):Inverse() * here[name].Rotation
		local _, angle = turn:ToAxisAngle()
		if math.abs(angle) > 0.005 then
			turns[name] = turn
		end
	end
	return size, turns
end

-- Load Blender's animation JSON (already decoded). Returns how many poses matched a channel.
function Rig:load(data: any): number
	assert(type(data) == "table" and type(data.kfs) == "table" and type(data.t) == "number", "not an animation")
	self:clear()
	local scale = 1
	local info = data.export_info
	if type(info) == "table" and info.time_unit == "frames" and tonumber(info.fps) then
		scale = 1 / tonumber(info.fps)
	end
	self.length = data.t * scale
	local size, turns = self:fit(data.rest)
	local matched = 0
	for _, keyframe in ipairs(data.kfs) do
		if type(keyframe) ~= "table" or type(keyframe.t) ~= "number" then
			continue
		end
		local time = keyframe.t * scale
		if type(keyframe.kf) == "table" then
			for name, pose in pairs(keyframe.kf) do
				if type(name) ~= "string" or string.sub(name, -7) == "_deform" then
					continue
				end
				local node = self.byName[name]
				local components, style, dir = poseParts(pose)
				if node and type(components) == "table" and #components >= 12 then
					local numbers = table.create(12, 0)
					for index = 1, 12 do
						numbers[index] = tonumber(components[index]) or 0
					end
					for axis = 0, 2 do -- unit rotation columns, like RBXMonkey
						local colX, colY, colZ = numbers[4 + axis], numbers[7 + axis], numbers[10 + axis]
						local length = math.sqrt(colX * colX + colY * colY + colZ * colZ)
						if length > 1e-4 then
							numbers[4 + axis], numbers[7 + axis], numbers[10 + axis] = colX / length, colY / length, colZ / length
						else
							numbers[4 + axis], numbers[7 + axis], numbers[10 + axis] = axis == 0 and 1 or 0, axis == 1 and 1 or 0, axis == 2 and 1 or 0
						end
					end
					local cf = CFrame.new(table.unpack(numbers))
					if size ~= 1 and node.isBone then
						cf = cf.Rotation + cf.Position * size
					end
					local turn = node.isBone and turns[name]
					if turn then
						cf = turn:Inverse() * cf * turn
					end
					node.poses[time] = { cf = cf, style = tostring(style), dir = tostring(dir) }
					matched += 1
				end
			end
		end
		if type(keyframe.fc) == "table" then
			for control, raw in pairs(keyframe.fc) do
				local value = if type(raw) == "number" then raw elseif type(raw) == "table" then (raw.value or raw[1]) else nil
				if type(control) == "string" and type(value) == "number" then
					self.faceControls[control] = self.faceControls[control] or {}
					self.faceControls[control][time] = value
				end
			end
		end
	end
	for _, event in ipairs(if type(data.events) == "table" then data.events else {}) do
		if type(event) == "table" and type(event.t) == "number" and type(event.name) == "string" and event.name ~= "" then
			table.insert(self.events, { t = event.t * scale, name = event.name, value = tostring(event.value or "") })
		end
	end
	return matched
end

local function enumOr(enum: any, name: string, default: EnumItem): EnumItem
	local ok, item = pcall(function()
		return enum:FromName(name)
	end)
	return if ok and item then item else default
end

local function buildPose(self: any, node: Node, time: number): Pose?
	local kids = {}
	for _, child in ipairs(node.children) do
		local childPose = buildPose(self, child, time)
		if childPose then
			table.insert(kids, childPose)
		end
	end
	local key = node.poses[time]
	if not key and #kids == 0 then
		return nil
	end
	local pose = Instance.new("Pose")
	pose.Name = node.name
	pose.Weight = if key then 1 else 0
	if self.isDeform and node.parent == nil and not node.isBone then
		pose:SetAttribute("BlenderAnimationsStructuralRoot", true)
	end
	if key then
		pose.CFrame = key.cf
		pose.EasingStyle = enumOr(Enum.PoseEasingStyle, key.style, Enum.PoseEasingStyle.Linear) :: any
		pose.EasingDirection = enumOr(Enum.PoseEasingDirection, key.dir, Enum.PoseEasingDirection.Out) :: any
	end
	for _, childPose in ipairs(kids) do
		childPose.Parent = pose
	end
	return pose
end

-- A KeyframeSequence of what was loaded: one Keyframe per keyed time.
function Rig:toKeyframeSequence(loop: boolean, priority: Enum.AnimationPriority): KeyframeSequence
	local sequence = Instance.new("KeyframeSequence")
	sequence.Loop = loop
	sequence.Priority = priority
	local humanoid = self.model:FindFirstChildOfClass("Humanoid")
	if humanoid then
		sequence.AuthoredHipHeight = humanoid.HipHeight
	end
	local times: { [number]: boolean } = { [0] = true }
	for _, node in pairs(self.byInst) do
		for time in pairs(node.poses) do
			times[time] = true
		end
	end
	for _, line in pairs(self.faceControls) do
		for time in pairs(line) do
			times[time] = true
		end
	end
	local sorted = {}
	for time in pairs(times) do
		table.insert(sorted, time)
	end
	table.sort(sorted)
	for _, time in ipairs(sorted) do
		local keyframe = Instance.new("Keyframe")
		keyframe.Time = time
		local pose = buildPose(self, self.root, time)
		if pose then
			pose.Parent = keyframe
		end
		local folder: Folder? = nil
		for control, line in pairs(self.faceControls) do
			if line[time] ~= nil then
				if not folder then
					folder = Instance.new("Folder")
					;(folder :: Folder).Name = "FaceControls"
				end
				local numberPose = Instance.new("NumberPose")
				numberPose.Name = control
				numberPose.Value = line[time]
				numberPose.Parent = folder
			end
		end
		if folder then
			local head: Instance? = nil
			for _, descendant in ipairs(keyframe:GetDescendants()) do
				if descendant:IsA("Pose") and descendant.Name == "Head" then
					head = descendant
					break
				end
			end
			if not head then
				local headPose = Instance.new("Pose")
				headPose.Name = "Head"
				headPose.Weight = 0
				headPose.Parent = keyframe
				head = headPose
			end
			folder.Parent = head
		end
		keyframe.Parent = sequence
	end
	for _, event in ipairs(self.events) do -- on the keyframe at that time, or on one of its own without poses
		local home: Keyframe? = nil
		for _, keyframe in ipairs(sequence:GetKeyframes()) do
			if math.abs((keyframe :: Keyframe).Time - event.t) < 1e-4 then
				home = keyframe :: Keyframe
				break
			end
		end
		if not home then
			local own = Instance.new("Keyframe")
			own.Time = event.t
			own.Parent = sequence
			home = own
		end
		local marker = Instance.new("KeyframeMarker")
		marker.Name, marker.Value = event.name, event.value
		marker.Parent = home
	end
	return sequence
end

-- A KeyframeSequence as Blender's animation JSON (what POST /import_animation takes).
function Rig.serialize(sequence: KeyframeSequence, isDeform: boolean): any?
	local keyframes = sequence:GetKeyframes()
	table.sort(keyframes, function(first, second)
		return (first :: Keyframe).Time < (second :: Keyframe).Time
	end)
	if #keyframes == 0 then
		return nil
	end
	local start = (keyframes[1] :: Keyframe).Time
	local entries = {}
	for _, keyframe in ipairs(keyframes) do
		local state, face = {}, {}
		for _, descendant in ipairs(keyframe:GetDescendants()) do
			if descendant:IsA("Pose") then
				local root = isDeform and descendant:GetAttribute("BlenderAnimationsStructuralRoot") == true
				if not root and descendant.Weight > 0 then
					state[descendant.Name] = { components = { descendant.CFrame:GetComponents() }, easingStyle = descendant.EasingStyle.Name,
						easingDirection = descendant.EasingDirection.Name }
				end
			elseif descendant:IsA("NumberPose") then
				face[descendant.Name] = { value = descendant.Value, easingStyle = "Linear", easingDirection = "Out" }
			end
		end
		if next(state) or next(face) then
			local entry: any = { t = (keyframe :: Keyframe).Time - start, kf = state }
			if next(face) then
				entry.fc = face
			end
			table.insert(entries, entry)
		end
	end
	if #entries == 0 then
		return nil
	end
	local events = {}
	for _, keyframe in ipairs(keyframes) do
		for _, marker in ipairs((keyframe :: Keyframe):GetMarkers()) do
			table.insert(events, { t = (keyframe :: Keyframe).Time - start, name = marker.Name, value = (marker :: KeyframeMarker).Value })
		end
	end
	return { events = events, t = (keyframes[#keyframes] :: Keyframe).Time - start, kfs = entries, is_deform_rig = isDeform,
		is_deform_bone_rig = isDeform }
end

-- The rig's channels in tree order, for the bone list.
function Rig:channels(): { { name: string, depth: number, isBone: boolean } }
	local found, seen = {}, {}
	local function walk(node: Node, depth: number)
		if node.parent and not seen[node.name] then
			seen[node.name] = true
			table.insert(found, { name = node.name, depth = depth, isBone = node.isBone })
		end
		for _, child in ipairs(node.children) do
			walk(child, if node.parent then depth + 1 else depth)
		end
	end
	walk(self.root, 0)
	return found
end

-- A copy of an animation with some channels turned off (their poses weigh nothing). What a pose weighed before is
-- kept on it, so a saved animation can have its bones turned back on later.
local OFF = "RigKitOff"
function Rig.withBones(sequence: KeyframeSequence, off: { [string]: boolean }): KeyframeSequence
	local copy = sequence:Clone()
	for _, mark in ipairs(Publish.MARKS) do
		copy:SetAttribute(mark, nil) -- a copy isn't the animation that is on Roblox
	end
	for _, descendant in ipairs(copy:GetDescendants()) do
		if descendant:IsA("Pose") then
			local weightBefore = descendant:GetAttribute(OFF)
			local weight = if type(weightBefore) == "number" then weightBefore else descendant.Weight
			local isOff = off[descendant.Name] == true and weight > 0
			descendant.Weight = if isOff then 0 else weight
			descendant:SetAttribute(OFF, if isOff then weight else nil)
		end
	end
	return copy
end

-- The channels an animation was saved without.
function Rig.bonesOff(sequence: KeyframeSequence): { [string]: boolean }
	local off = {}
	for _, descendant in ipairs(sequence:GetDescendants()) do
		if descendant:IsA("Pose") and descendant:GetAttribute(OFF) ~= nil then
			off[descendant.Name] = true
		end
	end
	return off
end

-- Make an animation itself faster or slower.
function Rig.retime(sequence: KeyframeSequence, speed: number)
	for _, keyframe in ipairs(sequence:GetKeyframes()) do
		(keyframe :: Keyframe).Time /= speed
	end
end

-- What Blender uses to scale a deform rig's moves to this rig's bone lengths.
function Rig:restCalibration(): any?
	local bones, count = {}, 0
	for name, node in pairs(self.byName) do
		if node.isBone then
			local distance = (node.inst :: Bone).CFrame.Position.Magnitude
			if distance > 1e-4 then
				bones[name] = { parent = node.inst.Parent and node.inst.Parent.Name or nil, distance = distance }
				count += 1
			end
		end
	end
	if count == 0 then
		return nil
	end
	return { rig_name = self.model.Name, bone_count = count, bones = bones }
end

-- Add a joint that only exists in Blender so far (a prop's bone): a Bone on a skinned rig, else a small see-through
-- part on a Motor6D, ready to weld a prop to. cf is from its parent.
function Rig:addJoint(name: string, parentName: string, offset: CFrame): Instance
	local parent = self.byName[parentName]
	assert(parent, name .. " hangs off " .. parentName .. ", which this rig doesn't have; add that one first.")
	if parent.isBone then
		local bone = Instance.new("Bone")
		bone.Name = name
		bone.CFrame = offset
		bone:SetAttribute("RigKitHandle", "joint")
		bone.Parent = parent.inst
		return bone
	end
	local parentPart = parent.inst :: BasePart
	local part = Instance.new("Part")
	part.Name = name
	part.Size = Vector3.new(0.3, 0.3, 0.3)
	part.Color = Color3.fromRGB(91, 143, 192)
	part.Transparency = 0.5
	part.Massless = true
	part.CanCollide, part.CanTouch = false, false
	part.CFrame = parentPart.CFrame * offset
	part:SetAttribute("RigKitHandle", "joint") -- a weapon goes straight onto it (Weld.lua)
	part.Parent = self.model
	local motor = Instance.new("Motor6D")
	motor.Name = name
	motor.Part0, motor.Part1 = parentPart, part
	motor.C0 = offset
	motor.Parent = parentPart
	return part
end

-- The animations saved for a rig: under it, and where Roblox's Animation Editor keeps them now.
function Rig.saved(model: Model): { KeyframeSequence }
	local found = {}
	local function from(folder: Instance?)
		for _, child in ipairs(if folder then folder:GetChildren() else {}) do
			if child:IsA("KeyframeSequence") then
				table.insert(found, child)
			end
		end
	end
	from(model:FindFirstChild("AnimSaves"))
	local all = game:GetService("ServerStorage"):FindFirstChild("RBX_ANIMSAVES")
	for _, value in ipairs(if all then all:GetChildren() else {}) do
		if value:IsA("ObjectValue") and value.Value == model then
			from(value)
		end
	end
	return found
end

-- Eclipse Animator poses a rig by moving its joints themselves (C0, not Transform) and can leave it that way. It keeps
-- each joint's real C0 on it as an attribute: -> { [joint]: that C0 } for the joints that are off it now.
function Rig.leftPosed(model: Model): { [Motor6D]: CFrame }
	local posed = {}
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:IsA("Motor6D") then
			local rest = descendant:GetAttribute("EclipseRigRestC0") or descendant:GetAttribute("EclipseAnimatorDefaultC0")
			if typeof(rest) == "CFrame" and not descendant.C0:FuzzyEq(rest, 1e-4) then
				posed[descendant] = rest
			end
		end
	end
	return posed
end

-- Whether Eclipse has an animation open: its window shows, and not its home screen (the one with New animation).
function Rig.eclipseEditing(gui: Instance): boolean
	for _, screen in ipairs(gui:GetChildren()) do
		if screen:IsA("ScreenGui") and screen.Enabled and (string.find(screen.Name, "^Eclipse Editor") or string.find(screen.Name, "^Eclipse Animator")) then
			for _, descendant in ipairs(screen:GetDescendants()) do
				if descendant:IsA("TextLabel") and string.upper(descendant.Text) == "NEW ANIMATION" then
					local inst: Instance? = descendant
					while inst and inst ~= screen and not (inst:IsA("GuiObject") and not inst.Visible) do
						inst = inst.Parent
					end
					if inst == screen then
						return false
					end
				end
			end
			return true
		end
	end
	return false
end

-- A rig as if no one had touched it: every animation on it stopped, every joint at rest, and the C0s Eclipse moved
-- back. -> whether anything was off
function Rig.untouched(model: Model): boolean
	local changed = false
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:IsA("Animator") then
			for _, track in ipairs(descendant:GetPlayingAnimationTracks()) do
				track:Stop(0)
				changed = true
			end
			pcall(function()
				descendant:StepAnimations(0) -- in Edit, a stopped track lets go only on the next step
			end)
		end
	end
	for joint, c0 in pairs(Rig.leftPosed(model)) do
		joint.C0 = c0
		changed = true
	end
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:IsA("Motor6D") or descendant:IsA("Bone") or descendant:IsA("AnimationConstraint") then
			local joint = descendant :: any
			if joint.Transform ~= CFrame.identity then
				joint.Transform = CFrame.identity
				changed = true
			end
		end
	end
	return changed
end

-- Everything of these classes in a place. Studio searches itself: a list of every object, gone through here, takes
-- several times as long, which a big place feels at each click.
function Rig.every(root: Instance, classes: string): { Instance }
	return (root :: any):QueryDescendants(classes)
end

-- Every rig in a place: what has a Humanoid or an AnimationController.
function Rig.allIn(root: Instance): { Model }
	local found = {}
	for _, brain in ipairs(Rig.every(root, "Humanoid, AnimationController")) do
		if brain.Parent and brain.Parent:IsA("Model") then
			table.insert(found, brain.Parent :: Model)
		end
	end
	return found
end

-- Put every joint back at rest (after a preview).
function Rig:rest()
	for _, descendant in ipairs(self.model:GetDescendants()) do
		if descendant:IsA("Motor6D") or descendant:IsA("Bone") or descendant:IsA("AnimationConstraint") then
			(descendant :: any).Transform = CFrame.identity
		end
	end
end

return Rig
