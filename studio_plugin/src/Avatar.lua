--!strict
-- Makes rigs to animate: a Roblox user's avatar or a plain one, R6 or R15, put in front of the camera or into a
-- ViewportFrame.

local Players = game:GetService("Players")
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
	local okd, desc = pcall(function()
		return Players:GetHumanoidDescriptionFromUserIdAsync(id)
	end)
	assert(okd, "Could not load " .. username .. "'s avatar: " .. tostring(desc))
	return desc
end

-- A rig that is not in the place yet. username "" = the plain rig. Yields.
function Avatar.make(username: string, kind: string, opts: Options): Model
	local desc = describe(username)
	if opts.blocky then
		for _, p in ipairs(BODY) do
			(desc :: any)[p] = 0
		end
	end
	if opts.accessories == false then
		desc:SetAccessories({}, true)
		for _, p in ipairs({ "Hat", "Hair", "Face", "Neck", "Shoulders", "Front", "Back", "Waist" }) do
			(desc :: any)[p .. "Accessory"] = ""
		end
	end
	if opts.clothing == false then
		desc.Shirt, desc.Pants, desc.GraphicTShirt = 0, 0, 0
	end
	local color = opts.color or (if username == "" then PLAIN else nil)
	if color then
		for _, p in ipairs(BODY) do
			(desc :: any)[p .. "Color"] = color
		end
	end
	local ok, model = pcall(function()
		return Players:CreateHumanoidModelFromDescriptionAsync(desc,
			if kind == "R6" then Enum.HumanoidRigType.R6 else Enum.HumanoidRigType.R15)
	end)
	assert(ok, "Roblox could not build the rig: " .. tostring(model))
	model.Name = if username ~= "" then username else kind .. " Rig"
	for _, d in ipairs(model:GetDescendants()) do
		if d:IsA("BasePart") then
			d.Locked = false -- they come locked, so nothing in Studio can click them
		elseif d:IsA("BaseScript") then
			d.Enabled = false
		end
	end
	local root = model:FindFirstChild("HumanoidRootPart")
	if root and root:IsA("BasePart") then
		root.Anchored = true
	end
	return model
end

local function freeName(parent: Instance, base: string): string
	local name, i = base, 2
	while parent:FindFirstChild(name) do
		name = base .. " " .. i
		i += 1
	end
	return name
end

-- Which way a spawned rig looks: the side of the ground's grid that is nearest to the camera, never at a slant.
-- grid: the ground part's turn (the Baseplate's lines), or the world's.
function Avatar.facing(toward: Vector3, grid: CFrame?): Vector3
	local r = (grid or CFrame.identity).Rotation
	local best, dot = Vector3.zAxis, -math.huge
	for _, axis in ipairs({ r.LookVector, -r.LookVector, r.RightVector, -r.RightVector }) do
		local flat = Vector3.new(axis.X, 0, axis.Z)
		if flat.Magnitude > 0.5 and flat.Unit:Dot(toward) > dot then
			best, dot = flat.Unit, flat.Unit:Dot(toward)
		end
	end
	return best
end

-- Put a copy on the ground in front of the camera, facing the camera along the ground's grid, beside any rig that
-- already stands there.
function Avatar.spawn(template: Model): Model
	local m = template:Clone()
	m.Name = freeName(workspace, m.Name)
	local rigs = {}
	for _, d in ipairs(workspace:GetDescendants()) do
		if d:IsA("Humanoid") and d.Parent then
			table.insert(rigs, d.Parent)
		end
	end
	m.Parent = workspace -- first: an R15 body settles into its size once it is in the place
	local ground, others = RaycastParams.new(), OverlapParams.new()
	ground.FilterDescendantsInstances = { m, table.unpack(rigs) }
	others.FilterType = Enum.RaycastFilterType.Include
	others.FilterDescendantsInstances = rigs

	local cam = workspace.CurrentCamera :: Camera
	local look = cam.CFrame.LookVector
	local back = Vector3.new(-look.X, 0, -look.Z)
	back = if back.Magnitude < 0.01 then Vector3.zAxis else back.Unit
	local at = cam.CFrame.Position + look * 12
	for _ = 1, 12 do
		local hit = workspace:Raycast(Vector3.new(at.X, cam.CFrame.Y + 50, at.Z), Vector3.new(0, -1000, 0), ground)
		local floor = hit and hit.Instance:IsA("BasePart") and not hit.Instance:IsA("Terrain") and (hit.Instance :: BasePart).CFrame
		m:PivotTo(CFrame.lookAt(Vector3.zero, Avatar.facing(back, floor or nil)) + at)
		local box, size = m:GetBoundingBox()
		m:PivotTo(m:GetPivot() + Vector3.new(0, (if hit then hit.Position.Y else 0) + size.Y / 2 - box.Y, 0))
		if #rigs == 0 or #workspace:GetPartBoundsInBox(m:GetBoundingBox(), size, others) == 0 then
			break
		end
		at += cam.CFrame.RightVector * 5
	end
	return m
end

-- Aim a camera at a model from its front, turned by angle.
function Avatar.frame(cam: Camera, model: Model, angle: number)
	local box, size = model:GetBoundingBox()
	cam.FieldOfView = 30
	local far = math.max(size.Y, size.X * 0.9) / 2 / math.tan(math.rad(15)) * 1.3
	local dir = (model:GetPivot().Rotation * CFrame.Angles(0, angle, 0)).LookVector
	cam.CFrame = CFrame.lookAt(box.Position + dir * far + Vector3.new(0, size.Y * 0.08, 0), box.Position)
end

-- Put a copy in the ViewportFrame `selected` is (in), or in a new one under StarterGui. -> the frame, whether new
function Avatar.viewport(template: Model, selected: Instance?): (ViewportFrame, boolean)
	local vf: ViewportFrame? = if selected and selected:IsA("ViewportFrame") then selected
		elseif selected then selected:FindFirstAncestorOfClass("ViewportFrame") else nil
	local made = vf == nil
	if not vf then
		local gui = Instance.new("ScreenGui")
		gui.Name = freeName(StarterGui, "ViewportRig")
		gui.ResetOnSpawn = false
		gui.Parent = StarterGui
		local f = Instance.new("ViewportFrame")
		f.Name = "Viewport"
		f.AnchorPoint = Vector2.new(0.5, 0.5)
		f.Position = UDim2.fromScale(0.5, 0.5)
		f.Size = UDim2.fromOffset(320, 320)
		f.BackgroundColor3 = Color3.fromRGB(35, 36, 40)
		f.BackgroundTransparency = 0.2
		f.Ambient = Color3.fromRGB(170, 170, 180)
		f.LightColor = Color3.new(1, 1, 1)
		f.LightDirection = Vector3.new(-1, -1, -1)
		f.Parent = gui
		vf = f
	end
	local frame = vf :: ViewportFrame
	local world = frame:FindFirstChildOfClass("WorldModel")
	if not world then
		world = Instance.new("WorldModel")
		;(world :: WorldModel).Parent = frame
	end
	local m = template:Clone()
	m:PivotTo(CFrame.identity)
	m.Parent = world
	local cam = frame.CurrentCamera
	if not cam or not cam:IsDescendantOf(frame) then
		cam = Instance.new("Camera")
		;(cam :: Camera).Parent = frame
		frame.CurrentCamera = cam
	end
	Avatar.frame(cam :: Camera, m, 0)
	return frame, made
end

return Avatar
