--!strict
-- Finger hands for an R6 rig, the same as Mastery's in Blender: 14 solid pieces on each arm, on Motor6Ds with Roblox's
-- own joint names. At rest a hand is inside its arm, so the rig is a plain R6 until an animation that has fingers plays;
-- as that fades in or out the hand comes out or goes back by itself. The pieces are solids that came with the plugin
-- (hands/make.luau), so nothing is uploaded. This module also goes into a game, beside the pieces (HandsGame.lua).

local Hands = {}

local FOLDER = "Finger Hands"
local ARMS = { "Left Arm", "Right Arm" }
local LOOKS = { "Color", "Material", "MaterialVariant", "Reflectance", "Transparency", "CastShadow" }
-- On an arm that isn't a plain block (HandsFit.lua finds them): where its end is from a block's and how large the hand is,
-- against an arm two studs long, and the part and colour it looks like
local AT, SIZE, LOOK = "MasteryHandAt", "MasteryHandSize", "MasteryHandLook"
-- From Blender: the colour a hand was given there, or the one spot of its arm's texture that all of it shows
local COLOR, SPOT = "MasteryHandColor", "MasteryHandSpot"
local SKIN, WIDE = "Mastery Skin", 2000 -- the textures on a piece, so large that a piece only shows the one spot
-- The middle of an arm's end on a shirt, the same on every R6 shirt (Blocky.lua)
local SHIRT = { ["Right Arm"] = Vector2.new(249 / 585, 517 / 559), ["Left Arm"] = Vector2.new(340 / 585, 517 / 559) }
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

-- Where a hand is on its arm, and how large.
function Hands.seat(arm: BasePart): (CFrame, number)
	local size = sizeOf(arm)
	local at: Vector3 = arm:GetAttribute(AT) or Vector3.zero
	return CFrame.new((at - Vector3.yAxis) * size), size * (arm:GetAttribute(SIZE) or 1)
end

-- Where the joint of a piece is at rest: its C0 and its C1.
local function rest(name: string, seat: CFrame, size: number): (CFrame, CFrame)
	local pieces = (script.Parent :: any).Pieces
	local piece = pieces[name]
	local holder = pieces:FindFirstChild(piece:GetAttribute("Holder"))
	local from = if holder then scaled(holder:GetAttribute("Joint"), size) else seat -- on the arm's end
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
					local seat, size = Hands.seat(arm)
					local c0, c1 = rest(piece.Name, seat, size)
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

-- What an arm looks like: itself, or the mesh that shows it.
local function shown(arm: BasePart): BasePart
	local name = arm:GetAttribute(LOOK)
	local part = if name then (arm.Parent :: Instance):FindFirstChild(name, true) else nil
	return if part and part:IsA("BasePart") then part else arm
end

-- The picture that covers an arm, and the spot of it that its hand shows; nil for an arm with only a colour.
local function skin(arm: BasePart, from: BasePart): (string?, Vector2?)
	if from:IsA("MeshPart") then
		local surface = from:FindFirstChildOfClass("SurfaceAppearance")
		local picture, spot = if surface then surface.ColorMap else from.TextureID, arm:GetAttribute(SPOT)
		if picture ~= "" and spot then
			return picture, spot
		end
		return nil, nil
	end
	local shirt = (arm.Parent :: Instance):FindFirstChildOfClass("Shirt")
	if shirt and shirt.ShirtTemplate ~= "" then
		return shirt.ShirtTemplate, SHIRT[arm.Name]
	end
	return nil, nil
end

local function wear(arm: BasePart, pieces: { BasePart })
	local from, color = shown(arm), arm:GetAttribute(COLOR)
	local picture: string?, spot: Vector2? = nil, nil
	if not color then
		picture, spot = skin(arm, from)
	end
	for _, piece in ipairs(pieces) do
		for _, look in ipairs(LOOKS) do
			(piece :: any)[look] = (from :: any)[look]
		end
		piece.Color = color or piece.Color
		for _, face in ipairs(Enum.NormalId:GetEnumItems()) do
			local name = SKIN .. " " .. face.Name
			local texture = piece:FindFirstChild(name) :: Texture?
			if picture and spot then
				local made = texture or Instance.new("Texture")
				made.Name, made.Face, made.Texture, made.Transparency = name, face, picture, from.Transparency
				made.StudsPerTileU, made.StudsPerTileV = WIDE, WIDE
				made.OffsetStudsU, made.OffsetStudsV = spot.X * WIDE, spot.Y * WIDE
				made.Parent = piece
			elseif texture then
				texture.Parent = nil
			end
		end
	end
end

local function piecesOn(folder: Instance, arm: BasePart): { BasePart }
	local found = {}
	for _, piece in ipairs(folder:GetChildren()) do
		if piece:IsA("BasePart") and string.sub(piece.Name, 1, 4) == string.sub(arm.Name, 1, 4) then
			table.insert(found, piece)
		end
	end
	return found
end

local function keep(arm: BasePart, seat: any)
	arm:SetAttribute(AT, if seat then seat.at else nil)
	arm:SetAttribute(SIZE, if seat then seat.size else nil)
	arm:SetAttribute(LOOK, if seat and seat.look ~= arm then seat.look.Name else nil)
	arm:SetAttribute(COLOR, nil)
	arm:SetAttribute(SPOT, nil)
end

-- follow: the hands keep to what their arm looks like (in a game: a character gets its skin after it is there)
-- seats: HandsFit's, for arms that aren't plain blocks; without, what an earlier time left on the arms counts
function Hands.add(model: Model, follow: boolean?, seats: { [string]: any }?): Folder
	local old = Hands.of(model)
	if old then
		return old
	end
	local folder = Instance.new("Folder")
	folder.Name = FOLDER
	local pieces = ((script.Parent :: any).Pieces :: Folder):Clone()
	for _, arm in ipairs(armsOf(model)) do
		if seats then
			keep(arm, seats[arm.Name])
		end
		local seat, size = Hands.seat(arm)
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
			joint.C0, joint.C1 = rest(piece.Name, seat, size)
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
			local function again()
				if arm.Parent and folder.Parent then
					wear(arm, own)
				end
			end
			for _, look in ipairs(LOOKS) do
				shown(arm):GetPropertyChangedSignal(look):Connect(again)
			end
			local function shirt(child: Instance)
				if child:IsA("Shirt") then
					child:GetPropertyChangedSignal("ShirtTemplate"):Connect(again)
					again()
				end
			end
			for _, child in ipairs(model:GetChildren()) do
				shirt(child)
			end
			model.ChildAdded:Connect(shirt)
			model.ChildRemoved:Connect(function(child)
				if child:IsA("Shirt") then
					again()
				end
			end)
		end
	end
	pieces:Destroy()
	model:SetAttribute(TAKEN_OFF, nil)
	folder.Parent = model
	return folder
end

-- Whether an arm from Blender is this one: its mesh is as large, however its axes lie. nil: Blender didn't say.
local function same(arm: BasePart, size: any): boolean?
	if type(size) ~= "table" or #size ~= 3 then
		return nil
	end
	local one, other = table.clone(size), shown(arm).Size / sizeOf(arm)
	local two = { other.X, other.Y, other.Z }
	table.sort(one)
	table.sort(two)
	for index = 1, 3 do
		if math.abs(one[index] - two[index]) > 0.03 * two[index] then
			return false
		end
	end
	return true
end

-- What the hands look like in Blender: { [arm's name] = { color = { red, green, blue } } }, each up to 1, or
-- { spot = { x, y } } on the arm's texture (Studio shows that, but can't tell which spot it is), or {}: as the arm.
-- An animation can come from another rig: its spot is some other place on this arm's texture (black cloth, once). So a
-- spot only counts from an arm of the same size, and one that is there stays.
-- -> whether a hand is left without the look of its arm's texture
function Hands.paint(model: Model, looks: any): boolean
	local folder, plain = Hands.of(model), false
	for _, arm in ipairs(if folder and type(looks) == "table" then armsOf(model) else {}) do
		local look = looks[arm.Name]
		if type(look) == "table" then
			local color = if type(look.color) == "table" and #look.color == 3 then Color3.new(look.color[1], look.color[2], look.color[3]) else nil
			local spot = if type(look.spot) == "table" and #look.spot == 2 then Vector2.new(look.spot[1], look.spot[2]) else nil
			local had = arm:GetAttribute(SPOT)
			if same(arm, look.size) == false then
				spot = nil
				color = if had then arm:GetAttribute(COLOR) else color or arm:GetAttribute(COLOR)
			end
			spot = had or spot
			if arm:GetAttribute(COLOR) ~= color or had ~= spot then
				arm:SetAttribute(COLOR, color)
				arm:SetAttribute(SPOT, spot)
				wear(arm, piecesOn(folder :: Folder, arm))
			end
			local from = shown(arm)
			if not color and not spot and from:IsA("MeshPart") and (from.TextureID ~= "" or from:FindFirstChildOfClass("SurfaceAppearance")) then
				plain = true
			end
		end
	end
	return plain
end

function Hands.remove(model: Model)
	local folder = Hands.of(model)
	if folder then
		for _, arm in ipairs(armsOf(model)) do
			keep(arm, nil)
		end
		folder.Parent = nil -- (not Destroy: Studio can't undo that for solids)
		model:SetAttribute(TAKEN_OFF, true)
	end
end

return Hands
