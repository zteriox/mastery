--!strict
-- Blocky body for an R6 rig: its parts as sharp blocks, clothes and all, like the Blocky look in Blender.
--
-- Roblox draws an R6 body part with rounded edges of its own. Any mesh on the part stops that, and its Brick mesh is a
-- plain sharp box of the part's size. Roblox then leaves the clothes off that part, so they go back on by hand: a shirt
-- or pants is one template picture with a fixed spot for every face of every part (the same on every R6 shirt), and a
-- Texture on each face shows just its spot of it (StudsPerTile: the whole picture scaled to the face, OffsetStuds: moved
-- to the spot). Pants under the shirt, a t-shirt on top; the body colour shows where the clothes are clear. Nothing is
-- uploaded, so it works for anyone's avatar.

local Blocky = {}

local TEMPLATE = Vector2.new(585, 559) -- pixels: the shirt and pants templates

-- Where each face of a part is on the template, in pixels: x, y, width, height.
type Spot = { x: number, y: number, w: number, h: number }
local function spot(x: number, y: number, w: number, h: number): Spot
	return { x = x, y = y, w = w, h = h }
end
local TORSO: { [Enum.NormalId]: Spot } = {
	[Enum.NormalId.Front] = spot(231, 74, 128, 128),
	[Enum.NormalId.Back] = spot(427, 74, 128, 128),
	[Enum.NormalId.Right] = spot(165, 74, 64, 128),
	[Enum.NormalId.Left] = spot(361, 74, 64, 128),
	[Enum.NormalId.Top] = spot(231, 8, 128, 64),
	[Enum.NormalId.Bottom] = spot(231, 204, 128, 64),
}
local RIGHT_LIMB: { [Enum.NormalId]: Spot } = { -- the right arm on a shirt, the right leg on pants
	[Enum.NormalId.Left] = spot(19, 355, 64, 128),
	[Enum.NormalId.Back] = spot(85, 355, 64, 128),
	[Enum.NormalId.Right] = spot(151, 355, 64, 128),
	[Enum.NormalId.Front] = spot(217, 355, 64, 128),
	[Enum.NormalId.Top] = spot(217, 289, 64, 64),
	[Enum.NormalId.Bottom] = spot(217, 485, 64, 64),
}
local LEFT_LIMB: { [Enum.NormalId]: Spot } = {
	[Enum.NormalId.Front] = spot(308, 355, 64, 128),
	[Enum.NormalId.Left] = spot(374, 355, 64, 128),
	[Enum.NormalId.Back] = spot(440, 355, 64, 128),
	[Enum.NormalId.Right] = spot(506, 355, 64, 128),
	[Enum.NormalId.Top] = spot(308, 289, 64, 64),
	[Enum.NormalId.Bottom] = spot(308, 485, 64, 64),
}
-- part -> its spots, and whether the shirt (arms, torso) and the pants (legs, torso) reach it
local PARTS: { [string]: { spots: { [Enum.NormalId]: Spot }, shirt: boolean, pants: boolean } } = {
	Torso = { spots = TORSO, shirt = true, pants = true },
	["Right Arm"] = { spots = RIGHT_LIMB, shirt = true, pants = false },
	["Left Arm"] = { spots = LEFT_LIMB, shirt = true, pants = false },
	["Right Leg"] = { spots = RIGHT_LIMB, shirt = false, pants = true },
	["Left Leg"] = { spots = LEFT_LIMB, shirt = false, pants = true },
}
local TAG = "MasteryBlocky" -- on what this module adds, so it can come off again

-- The face's size in studs, across (U) and down (V), as a Texture lays it out.
local function faceSize(size: Vector3, face: Enum.NormalId): Vector2
	if face == Enum.NormalId.Front or face == Enum.NormalId.Back then
		return Vector2.new(size.X, size.Y)
	elseif face == Enum.NormalId.Left or face == Enum.NormalId.Right then
		return Vector2.new(size.Z, size.Y)
	end
	return Vector2.new(size.X, size.Z)
end

local function texture(part: BasePart, face: Enum.NormalId, image: string, at: Spot, layer: number)
	local studs = faceSize(part.Size, face)
	local perPixel = Vector2.new(studs.X / at.w, studs.Y / at.h)
	local made = Instance.new("Texture")
	made.Name = "Blocky " .. face.Name
	made.Face, made.Texture, made.ZIndex = face, image, layer
	made.StudsPerTileU, made.StudsPerTileV = TEMPLATE.X * perPixel.X, TEMPLATE.Y * perPixel.Y
	made.OffsetStudsU, made.OffsetStudsV = at.x * perPixel.X, at.y * perPixel.Y
	made:SetAttribute(TAG, true)
	made.Parent = part
end

function Blocky.isOn(model: Model): boolean
	local torso = model:FindFirstChild("Torso")
	return torso ~= nil and torso:FindFirstChild("Blocky Mesh") ~= nil
end

-- R6 only (R15 bodies are meshes of their own). -> how many parts were made blocky
function Blocky.apply(model: Model): number
	if Blocky.isOn(model) then
		return 0
	end
	local shirt = model:FindFirstChildOfClass("Shirt")
	local pants = model:FindFirstChildOfClass("Pants")
	local graphic = model:FindFirstChildOfClass("ShirtGraphic")
	local count = 0
	for name, info in pairs(PARTS) do
		local part = model:FindFirstChild(name)
		if not (part and part:IsA("BasePart")) then
			continue
		end
		for _, child in ipairs(part:GetChildren()) do
			if child:IsA("DataModelMesh") then
				child:Destroy() -- an old mesh would win over the Brick
			end
		end
		local mesh = Instance.new("SpecialMesh")
		mesh.Name, mesh.MeshType = "Blocky Mesh", Enum.MeshType.Brick
		mesh:SetAttribute(TAG, true)
		mesh.Parent = part
		for face, at in pairs(info.spots) do
			if info.pants and pants and pants.PantsTemplate ~= "" then
				texture(part, face, pants.PantsTemplate, at, 1)
			end
			if info.shirt and shirt and shirt.ShirtTemplate ~= "" then
				texture(part, face, shirt.ShirtTemplate, at, 2)
			end
		end
		if name == "Torso" and graphic and graphic.Graphic ~= "" then
			local decal = Instance.new("Decal")
			decal.Name, decal.Face, decal.Texture, decal.ZIndex = "Blocky T-Shirt", Enum.NormalId.Front, graphic.Graphic, 3
			decal:SetAttribute(TAG, true)
			decal.Parent = part
		end
		count += 1
	end
	for _, child in ipairs(model:GetChildren()) do
		if child:IsA("CharacterMesh") then
			child:Destroy() -- a package would reshape the parts again
		end
	end
	return count
end

-- Back to Roblox's own rounded parts.
function Blocky.remove(model: Model)
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:GetAttribute(TAG) then
			descendant:Destroy()
		end
	end
end

return Blocky
