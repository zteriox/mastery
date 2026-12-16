--!strict
-- The rig as Blender sees it: a tree of channels (Motor6D parts, AnimationConstraints and Bones) from the
-- model's PrimaryPart, and the conversions between Blender's animation JSON and a KeyframeSequence.
-- Same rules as RBXMonkey's Studio plugin, so animations made with either open in the other:
--   * a channel is named after its part (Motor6D / AnimationConstraint) or its Bone;
--   * a pose's CFrame is the joint transform Blender sent, unchanged;
--   * a part with no key at a time but keyed children gets a Weight-0 pose, missing keys stay missing;
--   * on a deform (Bone) rig the PrimaryPart pose is a structural root marked BlenderAnimationsStructuralRoot.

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

local function jointParts(j: Instance): (Instance?, Instance?)
	if j:IsA("Motor6D") then
		return (j :: Motor6D).Part0, (j :: Motor6D).Part1
	elseif j:IsA("AnimationConstraint") then
		local a0, a1 = (j :: AnimationConstraint).Attachment0, (j :: AnimationConstraint).Attachment1
		return a0 and a0.Parent, a1 and a1.Parent
	end
	return nil, nil
end

function Rig.isRig(model: Instance?): boolean
	return model ~= nil and model:IsA("Model") and (model :: Model).PrimaryPart ~= nil
		and (model:FindFirstChildOfClass("Humanoid") ~= nil or model:FindFirstChildOfClass("AnimationController") ~= nil
			or model:FindFirstChildWhichIsA("Motor6D", true) ~= nil)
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
	local cur = inst
	while cur and cur ~= game and cur ~= workspace do
		if Rig.isRig(cur) then
			return cur :: Model
		end
		cur = cur.Parent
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
	for _, d in ipairs(model:GetDescendants()) do
		if d:IsA("Bone") then
			table.insert(bones, d)
		elseif d:IsA("Motor6D") or d:IsA("AnimationConstraint") then
			local p0, p1 = jointParts(d)
			for _, p in ipairs({ p0, p1 }) do
				if p then
					joints[p] = joints[p] or {}
					table.insert(joints[p], d)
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
	local root: Instance = model.PrimaryPart :: BasePart
	local climbed = { [root] = true }
	local up: Instance? = root
	while up do
		root, up = up, nil
		for _, j in ipairs(joints[root] or {}) do
			local p0, p1 = jointParts(j)
			if j:IsA("Motor6D") and p1 == root and p0 and not climbed[p0] and p0:IsDescendantOf(model) then
				climbed[p0] = true
				up = p0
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
		table.sort(list, function(a, b) return a.Name < b.Name end)
		for _, j in ipairs(list) do
			local p0, p1 = jointParts(j)
			-- Motor6D: parent is Part0; AnimationConstraint: either side
			local other = if p0 == node.inst then p1 elseif j:IsA("AnimationConstraint") and p1 == node.inst then p0 else nil
			if other and not seen[other] and other:IsDescendantOf(model) then
				seen[other] = true
				local child = newNode(other, node, j)
				table.insert(node.children, child)
				add(child)
				table.insert(queue, child)
			end
		end
	end

	-- bones hang off a part in the tree, or off another bone
	local pending = bones
	for _ = 1, #bones + 1 do
		local left = {}
		for _, b in ipairs(pending) do
			local parentNode = b.Parent and self.byInst[b.Parent]
			if parentNode then
				local child = newNode(b, parentNode, nil)
				table.insert(parentNode.children, child)
				add(child)
			else
				table.insert(left, b)
			end
		end
		if #left == 0 or #left == #pending then
			for _, b in ipairs(left) do
				warn("[Mastery] bone has no rig part above it:", b:GetFullName())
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
	self.length = 0
end

function Rig:channelCount(): number
	local n = 0
	for _ in pairs(self.byName) do
		n += 1
	end
	return n - 1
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
	local matched = 0
	for _, kf in ipairs(data.kfs) do
		if type(kf) ~= "table" or type(kf.t) ~= "number" then
			continue
		end
		local t = kf.t * scale
		if type(kf.kf) == "table" then
			for name, pose in pairs(kf.kf) do
				if type(name) ~= "string" or string.sub(name, -7) == "_deform" then
					continue
				end
				local node = self.byName[name]
				local c, style, dir = poseParts(pose)
				if node and type(c) == "table" and #c >= 12 then
					local n = table.create(12, 0)
					for i = 1, 12 do
						n[i] = tonumber(c[i]) or 0
					end
					for axis = 0, 2 do -- unit rotation columns, like RBXMonkey
						local x, y, z = n[4 + axis], n[7 + axis], n[10 + axis]
						local len = math.sqrt(x * x + y * y + z * z)
						if len > 1e-4 then
							n[4 + axis], n[7 + axis], n[10 + axis] = x / len, y / len, z / len
						else
							n[4 + axis], n[7 + axis], n[10 + axis] = axis == 0 and 1 or 0, axis == 1 and 1 or 0, axis == 2 and 1 or 0
						end
					end
					node.poses[t] = { cf = CFrame.new(table.unpack(n)), style = tostring(style), dir = tostring(dir) }
					matched += 1
				end
			end
		end
		if type(kf.fc) == "table" then
			for control, v in pairs(kf.fc) do
				local value = if type(v) == "number" then v elseif type(v) == "table" then (v.value or v[1]) else nil
				if type(control) == "string" and type(value) == "number" then
					self.faceControls[control] = self.faceControls[control] or {}
					self.faceControls[control][t] = value
				end
			end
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

local function buildPose(self: any, node: Node, t: number): Pose?
	local kids = {}
	for _, child in ipairs(node.children) do
		local p = buildPose(self, child, t)
		if p then
			table.insert(kids, p)
		end
	end
	local key = node.poses[t]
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
	for _, p in ipairs(kids) do
		p.Parent = pose
	end
	return pose
end

-- A KeyframeSequence of what was loaded: one Keyframe per keyed time.
function Rig:toKeyframeSequence(loop: boolean, priority: Enum.AnimationPriority): KeyframeSequence
	local kfs = Instance.new("KeyframeSequence")
	kfs.Loop = loop
	kfs.Priority = priority
	local hum = self.model:FindFirstChildOfClass("Humanoid")
	if hum then
		kfs.AuthoredHipHeight = hum.HipHeight
	end
	local times: { [number]: boolean } = { [0] = true }
	for _, node in pairs(self.byInst) do
		for t in pairs(node.poses) do
			times[t] = true
		end
	end
	for _, line in pairs(self.faceControls) do
		for t in pairs(line) do
			times[t] = true
		end
	end
	local sorted = {}
	for t in pairs(times) do
		table.insert(sorted, t)
	end
	table.sort(sorted)
	for _, t in ipairs(sorted) do
		local kf = Instance.new("Keyframe")
		kf.Time = t
		local pose = buildPose(self, self.root, t)
		if pose then
			pose.Parent = kf
		end
		local folder: Folder? = nil
		for control, line in pairs(self.faceControls) do
			if line[t] ~= nil then
				if not folder then
					folder = Instance.new("Folder")
					;(folder :: Folder).Name = "FaceControls"
				end
				local np = Instance.new("NumberPose")
				np.Name = control
				np.Value = line[t]
				np.Parent = folder
			end
		end
		if folder then
			local head: Instance? = nil
			for _, d in ipairs(kf:GetDescendants()) do
				if d:IsA("Pose") and d.Name == "Head" then
					head = d
					break
				end
			end
			if not head then
				local hp = Instance.new("Pose")
				hp.Name = "Head"
				hp.Weight = 0
				hp.Parent = kf
				head = hp
			end
			folder.Parent = head
		end
		kf.Parent = kfs
	end
	return kfs
end

-- A KeyframeSequence as Blender's animation JSON (what POST /import_animation takes).
function Rig.serialize(kfs: KeyframeSequence, isDeform: boolean): any?
	local keyframes = kfs:GetKeyframes()
	table.sort(keyframes, function(a, b)
		return (a :: Keyframe).Time < (b :: Keyframe).Time
	end)
	if #keyframes == 0 then
		return nil
	end
	local start = (keyframes[1] :: Keyframe).Time
	local out = {}
	for _, kf in ipairs(keyframes) do
		local state, face = {}, {}
		for _, d in ipairs(kf:GetDescendants()) do
			if d:IsA("Pose") then
				local root = isDeform and d:GetAttribute("BlenderAnimationsStructuralRoot") == true
				if not root and d.Weight > 0 then
					state[d.Name] = { components = { d.CFrame:GetComponents() }, easingStyle = d.EasingStyle.Name,
						easingDirection = d.EasingDirection.Name }
				end
			elseif d:IsA("NumberPose") then
				face[d.Name] = { value = d.Value, easingStyle = "Linear", easingDirection = "Out" }
			end
		end
		if next(state) or next(face) then
			local entry: any = { t = (kf :: Keyframe).Time - start, kf = state }
			if next(face) then
				entry.fc = face
			end
			table.insert(out, entry)
		end
	end
	if #out == 0 then
		return nil
	end
	return { t = (keyframes[#keyframes] :: Keyframe).Time - start, kfs = out, is_deform_rig = isDeform,
		is_deform_bone_rig = isDeform }
end

-- The rig's channels in tree order, for the bone list.
function Rig:channels(): { { name: string, depth: number, isBone: boolean } }
	local out, seen = {}, {}
	local function walk(node: Node, depth: number)
		if node.parent and not seen[node.name] then
			seen[node.name] = true
			table.insert(out, { name = node.name, depth = depth, isBone = node.isBone })
		end
		for _, child in ipairs(node.children) do
			walk(child, if node.parent then depth + 1 else depth)
		end
	end
	walk(self.root, 0)
	return out
end

-- A copy of an animation with some channels turned off (their poses weigh nothing). What a pose weighed before is
-- kept on it, so a saved animation can have its bones turned back on later.
local OFF = "RigKitOff"
function Rig.withBones(kfs: KeyframeSequence, off: { [string]: boolean }): KeyframeSequence
	local out = kfs:Clone()
	for _, d in ipairs(out:GetDescendants()) do
		if d:IsA("Pose") then
			local was = d:GetAttribute(OFF)
			local weight = if type(was) == "number" then was else d.Weight
			local isOff = off[d.Name] == true and weight > 0
			d.Weight = if isOff then 0 else weight
			d:SetAttribute(OFF, if isOff then weight else nil)
		end
	end
	return out
end

-- The channels an animation was saved without.
function Rig.bonesOff(kfs: KeyframeSequence): { [string]: boolean }
	local off = {}
	for _, d in ipairs(kfs:GetDescendants()) do
		if d:IsA("Pose") and d:GetAttribute(OFF) ~= nil then
			off[d.Name] = true
		end
	end
	return off
end

-- Make an animation itself faster or slower.
function Rig.retime(kfs: KeyframeSequence, speed: number)
	for _, kf in ipairs(kfs:GetKeyframes()) do
		(kf :: Keyframe).Time /= speed
	end
end

-- What Blender uses to scale a deform rig's moves to this rig's bone lengths.
function Rig:restCalibration(): any?
	local bones, count = {}, 0
	for name, node in pairs(self.byName) do
		if node.isBone then
			local d = (node.inst :: Bone).CFrame.Position.Magnitude
			if d > 1e-4 then
				bones[name] = { parent = node.inst.Parent and node.inst.Parent.Name or nil, distance = d }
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
function Rig:addJoint(name: string, parentName: string, cf: CFrame): Instance
	local parent = self.byName[parentName]
	assert(parent, name .. " hangs off " .. parentName .. ", which this rig doesn't have; add that one first.")
	if parent.isBone then
		local b = Instance.new("Bone")
		b.Name = name
		b.CFrame = cf
		b:SetAttribute("RigKitHandle", "joint")
		b.Parent = parent.inst
		return b
	end
	local at = parent.inst :: BasePart
	local p = Instance.new("Part")
	p.Name = name
	p.Size = Vector3.new(0.3, 0.3, 0.3)
	p.Color = Color3.fromRGB(91, 143, 192)
	p.Transparency = 0.5
	p.Massless = true
	p.CanCollide, p.CanTouch = false, false
	p.CFrame = at.CFrame * cf
	p:SetAttribute("RigKitHandle", "joint") -- a weapon goes straight onto it (Weld.lua)
	p.Parent = self.model
	local m = Instance.new("Motor6D")
	m.Name = name
	m.Part0, m.Part1 = at, p
	m.C0 = cf
	m.Parent = at
	return p
end

-- The animations saved for a rig: under it, and where Roblox's Animation Editor keeps them now.
function Rig.saved(model: Model): { KeyframeSequence }
	local out = {}
	local function from(folder: Instance?)
		for _, d in ipairs(if folder then folder:GetChildren() else {}) do
			if d:IsA("KeyframeSequence") then
				table.insert(out, d)
			end
		end
	end
	from(model:FindFirstChild("AnimSaves"))
	local all = game:GetService("ServerStorage"):FindFirstChild("RBX_ANIMSAVES")
	for _, v in ipairs(if all then all:GetChildren() else {}) do
		if v:IsA("ObjectValue") and v.Value == model then
			from(v)
		end
	end
	return out
end

-- Eclipse Animator poses a rig by moving its joints themselves (C0, not Transform) and can leave it that way. It keeps
-- each joint's real C0 on it as an attribute: -> { [joint]: that C0 } for the joints that are off it now.
function Rig.leftPosed(model: Model): { [Motor6D]: CFrame }
	local out = {}
	for _, d in ipairs(model:GetDescendants()) do
		if d:IsA("Motor6D") then
			local rest = d:GetAttribute("EclipseRigRestC0") or d:GetAttribute("EclipseAnimatorDefaultC0")
			if typeof(rest) == "CFrame" and not d.C0:FuzzyEq(rest, 1e-4) then
				out[d] = rest
			end
		end
	end
	return out
end

-- Whether Eclipse has an animation open: its window shows, and not its home screen (the one with New animation).
function Rig.eclipseEditing(gui: Instance): boolean
	for _, g in ipairs(gui:GetChildren()) do
		if g:IsA("ScreenGui") and g.Enabled and (string.find(g.Name, "^Eclipse Editor") or string.find(g.Name, "^Eclipse Animator")) then
			for _, d in ipairs(g:GetDescendants()) do
				if d:IsA("TextLabel") and string.upper(d.Text) == "NEW ANIMATION" then
					local x: Instance? = d
					while x and x ~= g and not (x:IsA("GuiObject") and not x.Visible) do
						x = x.Parent
					end
					if x == g then
						return false
					end
				end
			end
			return true
		end
	end
	return false
end

-- Put every joint back at rest (after a preview).
function Rig:rest()
	for _, d in ipairs(self.model:GetDescendants()) do
		if d:IsA("Motor6D") or d:IsA("Bone") or d:IsA("AnimationConstraint") then
			(d :: any).Transform = CFrame.identity
		end
	end
end

return Rig
