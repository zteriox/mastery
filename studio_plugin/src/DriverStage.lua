--!strict
-- A driver shown while it is made (zter, 2026-12-26). The pieces in the place are never touched, or a save in the middle of
-- it would keep them bent: a copy of them stands in their place, which no file keeps, and they are only drawn see-through.
-- (Studio doesn't draw a Motor6D's Transform while editing, so the copy is posed by its joints' own numbers.)

local CollectionService = game:GetService("CollectionService")
local DriverMake = require(script.Parent.DriverMake)
local Joints = require(script.Parent.Joints)

local Stage = {}
Stage.__index = Stage

-- The descendants of a thing that a copy of it has too, in the same order.
function Stage.kept(root: Instance): { Instance }
	local found = { root }
	local function go(at: Instance)
		for _, child in ipairs(at:GetChildren()) do
			if child.Archivable then
				table.insert(found, child)
				go(child)
			end
		end
	end
	go(root)
	return found
end

local function drawn(inst: Instance): boolean
	return inst:IsA("BasePart") or inst:IsA("Decal")
end

function Stage.new(home: Instance?, pieces: { DriverMake.Piece })
	local self = setmetatable({}, Stage)
	self.pieces = pieces
	self.folder = Instance.new("Folder")
	self.folder.Name, self.folder.Archivable = "MasteryDriver", false
	self.hidden = {} :: { any }
	self.copies = {} :: { any }
	local roots: { Instance } = {}
	if pieces[1].joint then
		roots = { home :: Instance }
	else
		for i, piece in ipairs(pieces) do
			roots[i] = piece.thing
		end
	end
	local twin: { [Instance]: Instance }, motors: { [Instance]: Motor6D } = {}, {}
	for _, root in ipairs(roots) do
		local was = root.Archivable
		root.Archivable = true
		local copy = root:Clone()
		root.Archivable = was
		local own, copied = Stage.kept(root), Stage.kept(copy)
		for i, inst in ipairs(own) do
			assert(copied[i] and copied[i].ClassName == inst.ClassName, "Studio could not copy " .. root.Name)
			twin[inst] = copied[i]
			if drawn(inst) then
				table.insert(self.hidden, inst)
			end
		end
		for _, inst in ipairs(copied) do
			for _, tag in ipairs(CollectionService:GetTags(inst)) do
				CollectionService:RemoveTag(inst, tag)
			end
			if drawn(inst) then
				(inst :: any).LocalTransparencyModifier = 0
			end
			if inst:IsA("BasePart") then
				inst.Locked = true -- (a click in the view doesn't select it)
			elseif inst:IsA("Motor6D") then -- (what Eclipse left on it: the copy isn't one to put back)
				inst:SetAttribute("EclipseRigRestC0", nil)
				inst:SetAttribute("EclipseAnimatorDefaultC0", nil)
			elseif inst:IsA("Humanoid") then
				inst.DisplayDistanceType = Enum.HumanoidDisplayDistanceType.None
			end
		end
		for _, inst in ipairs(copied) do
			local joint = if inst:IsA("AnimationConstraint") then Joints.of(inst) else nil
			if joint then -- (nothing moves one of these while editing)
				local hinge = inst :: AnimationConstraint
				local motor = Instance.new("Motor6D")
				motor.C0, motor.C1 = (hinge.Attachment0 :: Attachment).CFrame, (hinge.Attachment1 :: Attachment).CFrame
				motor.Part0, motor.Part1 = joint.p0 :: BasePart, joint.p1 :: BasePart
				motor.Parent = joint.p1
				motors[inst] = motor
			end
			if inst:IsA("AnimationConstraint") or inst:IsA("LuaSourceContainer") or inst:IsA("Sound") or inst:IsA("LayerCollector")
				or inst:IsA("BodyColors") then -- (that one would paint over the colours the parts have now)
				inst:Destroy()
			end
		end
		copy.Parent = self.folder
	end
	self.by = {} :: { [Instance]: number } -- a copied part -> its piece
	for i, piece in ipairs(pieces) do
		local entry: any = { thing = twin[piece.thing] }
		self.by[entry.thing] = i
		if piece.joint then
			entry.p0, entry.joint = twin[piece.joint.p0], motors[twin[piece.joint.inst]] or twin[piece.joint.inst]
			entry.joint.Transform = CFrame.identity
			if piece.kind ~= "bone" then
				entry.joint.C1 = piece.c1
			end
		elseif piece.kind == "model" then
			entry.pivot = piece.c0:ToObjectSpace((entry.thing :: Model):GetPivot())
		end
		self.copies[i] = entry
	end
	self.folder.Parent = workspace.CurrentCamera
	for _, inst in ipairs(self.hidden) do
		inst.LocalTransparencyModifier = 1
	end
	return self
end

-- How every piece stands, from its rest, in the order of the pieces.
function Stage:show(stands: { CFrame })
	local parts, places = {}, {}
	for i, piece in ipairs(self.pieces) do
		local entry, stand = self.copies[i], stands[i]
		if piece.kind == "motor" or piece.kind == "constraint" then
			entry.joint.C0 = piece.c0 * stand
		elseif piece.kind == "bone" then
			entry.joint.CFrame = piece.c0 * stand
		elseif piece.kind == "model" then
			entry.thing:PivotTo(piece.c0 * stand * entry.pivot)
		else
			table.insert(parts, entry.thing)
			table.insert(places, piece.c0 * stand)
		end
	end
	if #parts > 0 then
		workspace:BulkMoveTo(parts, places, Enum.BulkMoveMode.FireCFrameChanged)
	end
end

-- Where a piece's rest is now, with what it hangs on.
function Stage:base(i: number): CFrame
	local piece, entry = self.pieces[i], self.copies[i]
	if not piece.joint then
		return piece.c0
	end
	local holder = if entry.p0:IsA("Bone") then entry.p0.TransformedWorldCFrame else entry.p0.CFrame
	return holder * piece.c0
end

-- The piece a copied part belongs to.
function Stage:pieceOf(part: Instance): number?
	local at: Instance? = part
	while at and at ~= self.folder do
		if self.by[at] then
			return self.by[at]
		end
		at = at.Parent
	end
	return nil
end

function Stage:close()
	self.folder:Destroy()
	for _, inst in ipairs(self.hidden) do
		inst.LocalTransparencyModifier = 0
	end
	self.hidden = {}
end

return Stage
