--!strict
-- The Avatar card: load a Roblox user's avatar (or a plain rig), look at it, spawn it, put it in a ViewportFrame or
-- send it to Blender; its second page is a library of plain rigs and the avatars loaded lately.

local RunService = game:GetService("RunService")
local Selection = game:GetService("Selection")

local UI = require(script.Parent.UI)
local Avatar = require(script.Parent.Avatar)
local C = UI.C

local AvatarTab = {}

export type Deps = {
	say: (string, boolean?) -> (),
	setting: (string, any) -> any,
	save: (string, any) -> (),
	record: (string, () -> ()) -> boolean, -- one undo step; false if it failed (and said why)
	sendRig: (Model) -> (),
	visible: () -> boolean,
}
type Recent = { name: string, kind: string }

local function corner(parent: Instance, radius: number)
	local uiCorner = Instance.new("UICorner")
	uiCorner.CornerRadius = UDim.new(0, radius)
	uiCorner.Parent = parent
end

-- A 3D view of a rig that turns slowly; drag it to turn it by hand.
local function view(parent: Instance, visible: () -> boolean)
	local viewport = Instance.new("ViewportFrame")
	viewport.Size = UDim2.fromScale(1, 1)
	viewport.BackgroundColor3 = C.bar
	viewport.Ambient = Color3.fromRGB(165, 165, 175)
	viewport.LightColor = Color3.new(1, 1, 1)
	viewport.LightDirection = Vector3.new(-0.6, -1, -0.8)
	corner(viewport, 6)
	viewport.Parent = parent
	local world = Instance.new("WorldModel")
	world.Parent = viewport
	local camera = Instance.new("Camera")
	camera.Parent = viewport
	viewport.CurrentCamera = camera
	local note = UI.text(viewport, "", { color = C.dim, align = Enum.TextXAlignment.Center, wrap = true })
	note.AnchorPoint = Vector2.new(0.5, 0.5)
	note.Position = UDim2.fromScale(0.5, 0.5)
	note.Size = UDim2.new(1, -16, 0, 0)
	local shown: Model? = nil
	local angle, lastX, rest = 0, nil :: number?, 0
	viewport.InputBegan:Connect(function(input)
		if input.UserInputType == Enum.UserInputType.MouseButton1 then
			lastX = input.Position.X
		end
	end)
	viewport.InputChanged:Connect(function(input)
		if lastX and input.UserInputType == Enum.UserInputType.MouseMovement then
			angle -= (input.Position.X - lastX) * 0.015
			lastX = input.Position.X
		end
	end)
	local function release()
		if lastX then
			lastX, rest = nil, 2 -- stay put for a moment, then turn on
		end
	end
	viewport.InputEnded:Connect(function(input)
		if input.UserInputType == Enum.UserInputType.MouseButton1 then
			release()
		end
	end)
	viewport.MouseLeave:Connect(release)
	RunService.Heartbeat:Connect(function(delta)
		if shown and visible() and viewport.AbsoluteSize.X > 0 then
			if lastX == nil then
				if rest > 0 then
					rest -= delta
				else
					angle += delta * 0.6
				end
			end
			Avatar.frame(camera, shown, angle)
		end
	end)
	return {
		frame = viewport,
		note = function(text: string)
			note.Text = text
		end,
		show = function(model: Model?)
			world:ClearAllChildren()
			shown = nil
			angle = 0
			if model then
				local copy = model:Clone()
				copy:PivotTo(CFrame.identity)
				copy.Parent = world
				shown = copy
				note.Text = ""
				Avatar.frame(camera, copy, 0)
			end
		end,
	}
end

local LIBRARY = {
	{ label = "R15 block", kind = "R15" },
	{ label = "R6 block", kind = "R6" },
	{ label = "R15 dummy", kind = "R15", color = Color3.fromRGB(163, 162, 165) },
	{ label = "R6 dummy", kind = "R6", color = Color3.fromRGB(163, 162, 165) },
}

-- Fills the card. Returns a function to call when it is shown (the library loads then, not at start).
function AvatarTab.build(hud: any, tool: any, deps: Deps): () -> ()
	local opts = {
		accessories = deps.setting("AvatarAccessories", true),
		clothing = deps.setting("AvatarClothing", true),
		blocky = deps.setting("AvatarBlocky", false),
	}
	local kind: string = deps.setting("AvatarKind", "R6")
	local recent: { Recent } = deps.setting("AvatarRecent", {})
	local loaded: Model? = nil
	local busy = false

	hud:pages(tool, { { id = "load", label = "Avatar" }, { id = "library", label = "Library" } }, "load")
	local loadSec = hud:block(tool, "Avatar", 210, "load")
	local wear = hud:block(tool, "Wearing", 160, "load")
	local look = hud:block(tool, "Preview", 150, "load")
	local useSec = hud:block(tool, "Use it", 260, "load")
	local nameBox = UI.field(loadSec, deps.setting("AvatarName", ""), "Username (blank: plain rig)")
	-- what is loaded no longer matches the form
	local function changed()
		loaded = nil
	end
	local showKind = UI.segments(loadSec, { { id = "R6", label = "R6" }, { id = "R15", label = "R15" } }, kind, function(id)
		kind = id
		deps.save("AvatarKind", id)
		changed()
	end)
	local function option(label: string, key: string, saved: string)
		UI.switch(wear, label, (opts :: any)[key], function(on)
			(opts :: any)[key] = on
			deps.save(saved, on)
			changed()
		end)
	end
	option("Accessories", "accessories", "AvatarAccessories")
	option("Clothing", "clothing", "AvatarClothing")
	option("Blocky body", "blocky", "AvatarBlocky")
	nameBox:GetPropertyChangedSignal("Text"):Connect(changed)

	local preview = view(UI.frame(look, UI.TALL), deps.visible)
	preview.note("Press Preview")

	local buildLibrary: () -> () -- set below

	local function load(): Model?
		if loaded then
			return loaded
		end
		if busy then
			return nil
		end
		busy = true
		local name = string.match(nameBox.Text, "^%s*(.-)%s*$") :: string
		deps.save("AvatarName", name)
		preview.show(nil)
		preview.note("Loading…")
		local ok, model = pcall(Avatar.make, name, kind, opts)
		busy = false
		if not ok then
			preview.note("Could not load it.")
			deps.say((tostring(model):gsub("^.-:%d+: ", "")), true)
			return nil
		end
		loaded = model
		preview.show(model)
		if name ~= "" then
			local list: { Recent } = { { name = name, kind = kind } }
			for _, entry in ipairs(recent) do
				if #list < 6 and not (string.lower(entry.name) == string.lower(name) and entry.kind == kind) then
					table.insert(list, entry)
				end
			end
			recent = list
			deps.save("AvatarRecent", list)
			buildLibrary()
		end
		return model
	end

	local function spawn(template: Model): Model?
		local made: Model? = nil
		if deps.record("spawn " .. template.Name, function()
			made = Avatar.spawn(template)
		end) and made then
			Selection:Set({ made })
			deps.say("Spawned " .. made.Name .. ".")
			return made
		end
		return nil
	end
	local function intoViewport(template: Model)
		local frame: ViewportFrame?, isNew = nil, false
		local selected = Selection:Get()[1]
		if deps.record("viewport rig " .. template.Name, function()
			frame, isNew = Avatar.viewport(template, selected)
		end) and frame then
			Selection:Set({ frame })
			deps.say(if isNew then "Made StarterGui." .. (frame.Parent :: Instance).Name .. " with " .. template.Name .. " in it."
				else "Put " .. template.Name .. " in " .. frame.Name .. ".")
		end
	end

	UI.button(loadSec, "Preview", function()
		changed()
		load()
	end)
	local row = UI.row(useSec, 2)
	UI.button(row, "Spawn", function()
		local rigModel = load()
		if rigModel then
			spawn(rigModel)
		end
	end, "main")
	UI.button(row, "Viewport rig", function()
		local rigModel = load()
		if rigModel then
			intoViewport(rigModel)
		end
	end)
	UI.button(useSec, "Spawn and send to Blender", function()
		local rigModel = load()
		local made = rigModel and spawn(rigModel)
		if made then
			deps.sendRig(made)
		end
	end)
	UI.text(useSec, "Viewport rig: in a ViewportFrame.", { color = C.dim })

	local shelf = hud:block(tool, "Plain rigs, and avatars you loaded", 620, "library")
	local grid = UI.scroll(shelf, 4, 190, 190)
	grid:ClearAllChildren()
	local layout = Instance.new("UIGridLayout")
	layout.CellPadding = UDim2.fromOffset(UI.GAP, UI.GAP)
	layout.CellSize = UDim2.new(0.25, -UI.GAP, 0, 190)
	layout.SortOrder = Enum.SortOrder.LayoutOrder
	layout.Parent = grid
	grid:GetPropertyChangedSignal("AbsoluteSize"):Connect(function()
		local cols = math.clamp(math.floor((grid.AbsoluteSize.X / UI.scale() + UI.GAP) / 136), 1, 4)
		layout.CellSize = UDim2.new(1 / cols, -math.ceil(UI.GAP * (cols - 1) / cols) - 1, 0, 190)
	end)

	local templates: { [string]: Model } = {}
	local cards: { [string]: boolean } = {}
	local shown = false
	local function card(key: string, label: string, i: number, make: () -> Model, pick: (() -> ())?)
		local cardFrame = Instance.new("Frame")
		cardFrame.Name = key
		cardFrame.BackgroundColor3 = C.bar
		cardFrame.BorderSizePixel = 0
		cardFrame.LayoutOrder = i
		corner(cardFrame, 8)
		UI.pad(cardFrame, 6, 6)
		cardFrame.Parent = grid
		local holder = Instance.new("Frame")
		holder.BackgroundTransparency = 1
		holder.Size = UDim2.new(1, 0, 1, -86)
		holder.Parent = cardFrame
		local picture = view(holder, deps.visible)
		picture.note("Loading…")
		local name = UI.text(cardFrame, label, { align = Enum.TextXAlignment.Center })
		name.Size = UDim2.new(1, 0, 0, 22)
		name.Position = UDim2.new(0, 0, 1, -84)
		local function get(): Model?
			if not templates[key] then
				local ok, rigModel = pcall(make)
				if not ok then
					picture.note("Could not load it.")
					deps.say((tostring(rigModel):gsub("^.-:%d+: ", "")), true)
					return nil
				end
				templates[key] = rigModel
			end
			return templates[key]
		end
		local function place(button: TextButton, offsetY: number)
			button.Position = UDim2.new(0, 0, 1, offsetY)
			button.Size = UDim2.new(1, 0, 0, 27)
		end
		place(UI.button(cardFrame, "Spawn", function()
			local rigModel = get()
			if rigModel then
				spawn(rigModel)
			end
		end), -60)
		place(UI.button(cardFrame, if pick then "Load it" else "Viewport", function()
			if pick then
				pick()
				return
			end
			local rigModel = get()
			if rigModel then
				intoViewport(rigModel)
			end
		end), -28)
		task.delay(0.3 + i % 100 * 0.05, function() -- one after the other, once the card has slid in
			local rigModel = cardFrame.Parent and get()
			if rigModel and cardFrame.Parent then
				picture.show(rigModel)
			end
		end)
	end

	buildLibrary = function()
		if not shown then
			return
		end
		local want: { [string]: boolean } = {}
		for i, entryData in ipairs(LIBRARY) do
			want[entryData.label] = true
			if not cards[entryData.label] then
				cards[entryData.label] = true
				card(entryData.label, entryData.label, i, function()
					return Avatar.make("", entryData.kind, { accessories = false, clothing = false, blocky = true, color = entryData.color })
				end)
			end
		end
		for i, entry in ipairs(recent) do
			local key = entry.name .. " · " .. entry.kind
			want[key] = true
			if not cards[key] then
				cards[key] = true
				card(key, key, 100 + i, function()
					return Avatar.make(entry.name, entry.kind, {})
				end, function()
					hud:setPage(tool, "load")
					nameBox.Text = entry.name
					kind = entry.kind
					showKind(entry.kind)
					deps.save("AvatarKind", entry.kind)
					changed()
					load()
				end)
			end
			local cardFrame = grid:FindFirstChild(key)
			if cardFrame and cardFrame:IsA("Frame") then
				cardFrame.LayoutOrder = 100 + i
			end
		end
		for key in pairs(table.clone(cards)) do -- fell off the recent list
			if not want[key] then
				cards[key] = nil
				local cardFrame = grid:FindFirstChild(key)
				if cardFrame then
					cardFrame:Destroy()
				end
			end
		end
	end

	return function()
		shown = true
		buildLibrary()
	end
end

return AvatarTab
