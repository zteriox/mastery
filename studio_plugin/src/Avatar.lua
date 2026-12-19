--!strict
-- Makes rigs to animate: a Roblox user's avatar or a plain one, R6 or R15, put in front of the camera or into a
-- ViewportFrame.

local Players = game:GetService("Players")
local Blocky = require(script.Parent.Blocky)
local StarterGui = game:GetService("StarterGui")

local Avatar = {}

export type Options = { accessories: boolean?, clothing: boolean?, blocky: boolean?, color: Color3? }

local PLAIN = Color3.fromRGB(222, 188, 153) -- a blank avatar is black
local BODY = { "Head", "Torso", "LeftArm", "RightArm", "LeftLeg", "RightLeg" }

local function describe(username: string): HumanoidDescription
	if username == "" then
		return Instance.new("HumanoidDescription")
	end
	local ok, id = pcall(function()
		return Players:GetUserIdFromNameAsync(username)
	end)
	assert(ok and id, "No Roblox user called " .. username .. ".")
	local describedOk, desc = pcall(function()
		return Players:GetHumanoidDescriptionFromUserIdAsync(id)
	end)
	assert(describedOk, "Could not load " .. username .. "'s avatar: " .. tostring(desc))
	return desc
end

-- A rig that is not in the place yet. username "" = the plain rig. Yields.
function Avatar.make(username: string, kind: string, opts: Options): Model
	local desc = describe(username)
	if opts.blocky then
		for _, prop in ipairs(BODY) do
			(desc :: any)[prop] = 0
		end
	end
	if opts.accessories == false then
		desc:SetAccessories({}, true)
		for _, prop in ipairs({ "Hat", "Hair", "Face", "Neck", "Shoulders", "Front", "Back", "Waist" }) do
			(desc :: any)[prop .. "Accessory"] = ""
		end
	end
	if opts.clothing == false then
		desc.Shirt, desc.Pants, desc.GraphicTShirt = 0, 0, 0
	end
	local color = opts.color or (if username == "" then PLAIN else nil)
	if color then
		for _, prop in ipairs(BODY) do
			(desc :: any)[prop .. "Color"] = color
		end
	end
	local ok, model = pcall(function()
		return Players:CreateHumanoidModelFromDescriptionAsync(desc,
			if kind == "R6" then Enum.HumanoidRigType.R6 else Enum.HumanoidRigType.R15)
	end)
	assert(ok, "Roblox could not build the rig: " .. tostring(model))
	model.Name = if username ~= "" then username else kind .. " Rig"
	local humanoid = model:FindFirstChildOfClass("Humanoid")
	if humanoid then
		humanoid.DisplayDistanceType = Enum.HumanoidDisplayDistanceType.None -- no name over a rig you animate
	end
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:IsA("BasePart") then
			descendant.Locked = false -- they come locked, so nothing in Studio can click them
		elseif descendant:IsA("BaseScript") then
			descendant.Enabled = false
		end
	end
	if opts.blocky and kind == "R6" then
		Blocky.apply(model) -- Roblox rounds an R6 body's edges; Blender's Blocky look doesn't
	end
	local root = model:FindFirstChild("HumanoidRootPart")
	if root and root:IsA("BasePart") then
		root.Anchored = true
	end
	return model
end

local function freeName(parent: Instance, base: string): string
	local name, number = base, 2
	while parent:FindFirstChild(name) do
		name = base .. " " .. number
		number += 1
	end
	return name
end

-- Which way a spawned rig looks: the side of the ground's grid that is nearest to the camera, never at a slant.
-- grid: the ground part's turn (the Baseplate's lines), or the world's.
function Avatar.facing(toward: Vector3, grid: CFrame?): Vector3
	local rotation = (grid or CFrame.identity).Rotation
	local best, bestDot = Vector3.zAxis, -math.huge
	for _, axis in ipairs({ rotation.LookVector, -rotation.LookVector, rotation.RightVector, -rotation.RightVector }) do
		local flat = Vector3.new(axis.X, 0, axis.Z)
		if flat.Magnitude > 0.5 and flat.Unit:Dot(toward) > bestDot then
			best, bestDot = flat.Unit, flat.Unit:Dot(toward)
		end
	end
	return best
end

-- Put a copy on the ground in front of the camera, facing the camera along the ground's grid, beside any rig that
-- already stands there.
function Avatar.spawn(template: Model): Model
	local spawned = template:Clone()
	spawned.Name = freeName(workspace, spawned.Name)
	local rigs = {}
	for _, descendant in ipairs(workspace:GetDescendants()) do
		if descendant:IsA("Humanoid") and descendant.Parent then
			table.insert(rigs, descendant.Parent)
		end
	end
	spawned.Parent = workspace -- first: an R15 body settles into its size once it is in the place
	local ground, others = RaycastParams.new(), OverlapParams.new()
	ground.FilterDescendantsInstances = { spawned, table.unpack(rigs) }
	others.FilterType = Enum.RaycastFilterType.Include
	others.FilterDescendantsInstances = rigs

	local camera = workspace.CurrentCamera :: Camera
	local look = camera.CFrame.LookVector
	local back = Vector3.new(-look.X, 0, -look.Z)
	back = if back.Magnitude < 0.01 then Vector3.zAxis else back.Unit
	local spot = camera.CFrame.Position + look * 12
	for _ = 1, 12 do
		local hit = workspace:Raycast(Vector3.new(spot.X, camera.CFrame.Y + 50, spot.Z), Vector3.new(0, -1000, 0), ground)
		local floor = hit and hit.Instance:IsA("BasePart") and not hit.Instance:IsA("Terrain") and (hit.Instance :: BasePart).CFrame
		spawned:PivotTo(CFrame.lookAt(Vector3.zero, Avatar.facing(back, floor or nil)) + spot)
		local boxFrame, size = spawned:GetBoundingBox()
		spawned:PivotTo(spawned:GetPivot() + Vector3.new(0, (if hit then hit.Position.Y else 0) + size.Y / 2 - boxFrame.Y, 0))
		if #rigs == 0 or #workspace:GetPartBoundsInBox(spawned:GetBoundingBox(), size, others) == 0 then
			break
		end
		spot += camera.CFrame.RightVector * 5
	end
	return spawned
end

-- Aim a camera at a model from its front, turned by angle.
function Avatar.frame(camera: Camera, model: Model, angle: number)
	local boxFrame, size = model:GetBoundingBox()
	camera.FieldOfView = 30
	local distance = math.max(size.Y, size.X * 0.9) / 2 / math.tan(math.rad(15)) * 1.3
	local direction = (model:GetPivot().Rotation * CFrame.Angles(0, angle, 0)).LookVector
	camera.CFrame = CFrame.lookAt(boxFrame.Position + direction * distance + Vector3.new(0, size.Y * 0.08, 0), boxFrame.Position)
end

-- Put a copy in the ViewportFrame `selected` is (in), or in a new one under StarterGui. -> the frame, whether new
function Avatar.viewport(template: Model, selected: Instance?): (ViewportFrame, boolean)
	local viewport: ViewportFrame? = if selected and selected:IsA("ViewportFrame") then selected
		elseif selected then selected:FindFirstAncestorOfClass("ViewportFrame") else nil
	local made = viewport == nil
	if not viewport then
		local gui = Instance.new("ScreenGui")
		gui.Name = freeName(StarterGui, "ViewportRig")
		gui.ResetOnSpawn = false
		gui.Parent = StarterGui
		local newFrame = Instance.new("ViewportFrame")
		newFrame.Name = "Viewport"
		newFrame.AnchorPoint = Vector2.new(0.5, 0.5)
		newFrame.Position = UDim2.fromScale(0.5, 0.5)
		newFrame.Size = UDim2.fromOffset(320, 320)
		newFrame.BackgroundColor3 = Color3.fromRGB(35, 36, 40)
		newFrame.BackgroundTransparency = 0.2
		newFrame.Ambient = Color3.fromRGB(170, 170, 180)
		newFrame.LightColor = Color3.new(1, 1, 1)
		newFrame.LightDirection = Vector3.new(-1, -1, -1)
		newFrame.Parent = gui
		viewport = newFrame
	end
	local frame = viewport :: ViewportFrame
	local world = frame:FindFirstChildOfClass("WorldModel")
	if not world then
		world = Instance.new("WorldModel")
		;(world :: WorldModel).Parent = frame
	end
	local copy = template:Clone()
	copy:PivotTo(CFrame.identity)
	copy.Parent = world
	local camera = frame.CurrentCamera
	if not camera or not camera:IsDescendantOf(frame) then
		camera = Instance.new("Camera")
		;(camera :: Camera).Parent = frame
		frame.CurrentCamera = camera
	end
	Avatar.frame(camera :: Camera, copy, 0)
	return frame, made
end

return Avatar
