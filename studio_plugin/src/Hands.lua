--!strict
-- Finger hands for an R6 rig, the same as Mastery's in Blender: 14 solid pieces on each arm, on Motor6Ds with Roblox's
-- own joint names. At rest a hand is inside its arm, so the rig is a plain R6 until an animation that has fingers plays;
-- as that fades in or out the hand comes out or goes back by itself. The pieces are solids that came with the plugin
-- (hands/make.luau), so nothing is uploaded. This module also goes into a game, beside the pieces (HandsGame.lua).

local Hands = {}

local FOLDER = "Finger Hands"
local ARMS = { "Left Arm", "Right Arm" }
local LOOKS = { "Color", "Material", "MaterialVariant", "Reflectance", "Transparency", "CastShadow" }
local TAKEN_OFF = "MasteryNoHands" -- on a rig whose hands were taken off: they don't come back by themselves

local function armsOf(model: Instance): { BasePart }
	local found = {}
	for _, name in ipairs(ARMS) do
		local arm = model:FindFirstChild(name)
		if arm and arm:IsA("BasePart") then
			table.insert(found, arm)
		end
	end
	return found
end

local function scaled(at: CFrame, by: number): CFrame
	return at.Rotation + at.Position * by
end

-- Its hands: the folder they are in.
function Hands.of(model: Instance): Folder?
	local folder = model:FindFirstChild(FOLDER)
	return if folder and folder:IsA("Folder") then folder else nil
end

function Hands.fits(model: Instance): boolean
	return #armsOf(model) == #ARMS
end

function Hands.takenOff(model: Instance): boolean
	return model:GetAttribute(TAKEN_OFF) == true
end

function Hands.isFinger(name: string): boolean
	return (script.Parent :: any).Pieces:FindFirstChild(name) ~= nil
end

-- A piece of a hand, or one of its joints.
function Hands.has(inst: Instance): boolean
	return inst:FindFirstAncestor(FOLDER) ~= nil
end

-- How long an arm is, against the two studs of an R6.
local function sizeOf(arm: BasePart): number
	return arm.Size.Y / 2
end

-- Where the joint of a piece is at rest: its C0 and its C1.
local function rest(name: string, size: number): (CFrame, CFrame)
	local pieces = (script.Parent :: any).Pieces
	local piece = pieces[name]
	local holder = pieces:FindFirstChild(piece:GetAttribute("Holder"))
	local from = if holder then scaled(holder:GetAttribute("Joint"), size) else CFrame.new(0, -size, 0) -- on the arm's end
	return from * scaled(piece:GetAttribute("Rest"), size), scaled(piece:GetAttribute("Joint"), size)
end

-- The joints of its hands: { joint, its C0 and C1 at rest, how it stands now }, for one side ("Left", "Right") or both.
function Hands.joints(model: Model, side: string?): { { joint: Motor6D, c0: CFrame, c1: CFrame, stand: CFrame, side: string, size: number } }
	local folder, found = Hands.of(model), {}
	for _, arm in ipairs(if folder then armsOf(model) else {}) do
		local own = string.match(arm.Name, "^%a+") :: string
		if not side or side == own then
			for _, piece in ipairs((folder :: Folder):GetChildren()) do
				local joint = piece:FindFirstChildOfClass("Motor6D")
				if joint and Hands.isFinger(piece.Name) and string.sub(piece.Name, 1, #own) == own then
					local size = sizeOf(arm)
					local c0, c1 = rest(piece.Name, size)
					table.insert(found, { joint = joint, c0 = c0, c1 = c1, stand = c0:Inverse() * joint.C0 * joint.C1:Inverse() * c1, side = own, size = size })
				end
			end
		end
	end
	return found
end

-- Whether an animation from Blender moves fingers.
function Hands.wanted(data: any): boolean
	for _, keyframe in ipairs(if type(data) == "table" and type(data.kfs) == "table" then data.kfs else {}) do
		for name in pairs(if type(keyframe) == "table" and type(keyframe.kf) == "table" then keyframe.kf else {}) do
			if type(name) == "string" and Hands.isFinger(name) then
				return true
			end
		end
	end
	return false
end

-- A keyframe that only fingers have: they get more of them than the body, so the timeline leaves those out.
function Hands.only(keyframe: Instance): boolean
	local fingers = false
	for _, pose in ipairs(keyframe:GetDescendants()) do
		if pose:IsA("Pose") and pose.Weight > 0 then
			if not Hands.isFinger(pose.Name) then
				return false
			end
			fingers = true
		end
	end
	return fingers and #(keyframe :: Keyframe):GetMarkers() == 0
end

-- An arm that is turned off takes its fingers with it: they aren't in the list of bones.
function Hands.off(model: Instance, off: { [string]: boolean }): { [string]: boolean }
	local folder = Hands.of(model)
	if not folder or not (off[ARMS[1]] or off[ARMS[2]]) then
		return off
	end
	local all = table.clone(off)
	for _, piece in ipairs(folder:GetChildren()) do
		all[piece.Name] = off[if string.sub(piece.Name, 1, 4) == "Left" then ARMS[1] else ARMS[2]]
	end
	return all
end

local function wear(arm: BasePart, pieces: { BasePart })
	for _, piece in ipairs(pieces) do
		for _, look in ipairs(LOOKS) do
			(piece :: any)[look] = (arm :: any)[look]
		end
	end
end

-- follow: the hands keep to what their arm looks like (in a game: a character gets its skin after it is there)
function Hands.add(model: Model, follow: boolean?): Folder
	local old = Hands.of(model)
	if old then
		return old
	end
	local folder = Instance.new("Folder")
	folder.Name = FOLDER
	local pieces = ((script.Parent :: any).Pieces :: Folder):Clone()
	for _, arm in ipairs(armsOf(model)) do
		local size = sizeOf(arm)
		local own, joints: { [string]: BasePart } = {}, { [arm.Name] = arm }
		local left = {}
		for _, piece in ipairs(pieces:GetChildren()) do
			if string.sub(piece.Name, 1, 4) == string.sub(arm.Name, 1, 4) then
				table.insert(left, piece :: any)
			end
		end
		table.sort(left, function(first, second) -- a finger's pieces from the arm on
			return first.Name < second.Name
		end)
		for _, piece in ipairs(left) do
			local holder = joints[piece:GetAttribute("Holder")]
			local joint = Instance.new("Motor6D")
			joint.Name = piece.Name
			joint.C0, joint.C1 = rest(piece.Name, size)
			joint.Part0, joint.Part1 = holder, piece
			piece.Size *= size
			piece.CFrame = holder.CFrame * joint.C0 * joint.C1:Inverse()
			for name in pairs(piece:GetAttributes()) do
				piece:SetAttribute(name, nil)
			end
			joint.Parent = piece
			joints[piece.Name] = piece
			table.insert(own, piece)
			piece.Parent = folder
		end
		wear(arm, own)
		if follow then
			for _, look in ipairs(LOOKS) do
				arm:GetPropertyChangedSignal(look):Connect(function()
					wear(arm, own)
				end)
			end
		end
	end
	pieces:Destroy()
	model:SetAttribute(TAKEN_OFF, nil)
	folder.Parent = model
	return folder
end

function Hands.remove(model: Model)
	local folder = Hands.of(model)
	if folder then
		folder.Parent = nil -- (not Destroy: Studio can't undo that for solids)
		model:SetAttribute(TAKEN_OFF, true)
	end
end

return Hands
