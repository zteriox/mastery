--!strict
-- The dock over Studio's 3D view and the open tool's card: the same layout as the Blender side's HUD (rig_kit/hud.py).
-- The dock lies along the bottom or top of the view and stands up beside a side wall: dragging it decides (_sideAt),
-- by the mouse near an edge or by the dock itself being pushed against one. It then swings round as one piece about the
-- spot that is held (_swing, _pose): a spring, so it starts and stops softly and can be turned back halfway.
-- A card is blocks three rows high that sit side by side and go on the next line when the view is narrow.
-- Any corner of a card resizes it (_size), as in Blender: narrower, its blocks go on more lines, down to one tall column
-- whose blocks stretch to its width; they glide there. One width for every tool (CardW); pulled out all the way, the
-- card finds its own width again.

local RunService = game:GetService("RunService")
local TweenService = game:GetService("TweenService")

local Logo = require(script.Parent.Logo)
local UI = require(script.Parent.UI)
local C = UI.C

local Hud = {}
Hud.__index = Hud

-- the sizes of rig_kit/hud.py
local DOCK_H, SLOT, SLOT_H, SLOT_GAP, SPLIT = 74, 48, 58, 5, 18 -- a tile: its icon over its name
local OPEN_W, OPEN_H, RISE, CARD_GAP = 60, 66, 9, 18
local PAD_X, PAD_T, PAD_B, TITLE_H, CARD_MIN = 20, 16, 20, 44, 520
local LABEL_H, BLOCK_GAP, LINE_GAP = 26, 30, 14
local REST = 18 -- the gap between the dock and the edge it belongs to
local NEAR = 90 -- a drag this close to an edge of the view turns the dock to lie along it
local PUSH = 24 -- ...and so does pushing the dock itself this far against the edge,
local REACH = 0.28 -- with the mouse no further from it than this part of the view
local CORNER = 60 -- in a corner, how much nearer one edge must be than the other to win
local SPRING = 20 -- how quickly the dock swings (1 / s); no overshoot at any value
local SWUNG, STILL = 5.4 / SPRING, 9 / SPRING -- as good as there (3% left: the card comes), and really there
local CARD_TIME, CLOSE_TIME = 0.28, 0.22 -- a card fades and slides in from its tool, and back to it when it closes
local FADE_M = 16 -- room round the card in its fade, for its notch
local GRIP, MIN_W = 18, 180 -- a card's corner that resizes it; the narrowest a card is asked to be
local QUICK = TweenInfo.new(0.24, Enum.EasingStyle.Quint, Enum.EasingDirection.Out) -- tiles rise and settle softly
-- the dock folded to one tool (zter, 2026-12-20; rig_kit/hud.py fold(): change both): the tile at its end
local FOLD_SLOT = 32
local LOGO_SLOT = 62 -- folded, the logo is the whole dock: this long (SLOT_H square, its gaps)
local FOLD_ICON = { { { 9, 5 }, { 16, 12 }, { 9, 19 } } } -- folded: one arrow along it, opens it out
local UNFOLD_ICON = { { { 15, 5 }, { 8, 12 }, { 15, 19 } } } -- open: the arrow back, folds it up
-- the logo's tile (Draco / zter, 2026-12-20): the open tool in every theme, and a folded dock's arrow is the logo
local YELLOW, DARK = Color3.fromHex("#f0c945"), Color3.fromHex("#1a1a1a")
local UserInputService = game:GetService("UserInputService")
local CoreGui = game:GetService("CoreGui")

type Box = { x: number, y: number, w: number, h: number }
type Place = { box: Box, k: number, long: number, turn: number }
type Pose = { turn: number, k: number, x: number, y: number } -- turn: 0 lies, 1 stands; x, y its middle
export type Block = { frame: Frame, body: Frame, title: TextLabel, width: number, page: string?, shown: boolean }

local function holder(parent: Instance, name: string): Frame
	local frame = Instance.new("Frame")
	frame.Name = name
	frame.BackgroundTransparency = 1
	frame.BorderSizePixel = 0
	frame.Parent = parent
	return frame
end

function Hud.new(gui: any, setting: (string, any) -> any, save: (string, any) -> ())
	local self = setmetatable({}, Hud)
	self.save = save
	local kept = setting("HudAt", {}) :: any
	self.x, self.y = kept.x or setting("HudX", 0) :: number, kept.y or setting("HudY", 0) :: number
	self.side = kept.side or "" :: string -- "" lying, "L" or "R" standing at that wall
	-- the swing: what is left of the way for turn, k, x, y (of the held spot) and how fast that changes, at the time start
	self.swing = nil :: any
	self.lean = nil :: any -- the side the open tile leaves the dock on: { way (1 up / right, -1 down / left), off, vel, start }
	self.leanNow = false
	self.running = false
	self.placed = nil :: any -- what _place gave the last layout
	self.until_ = 0 -- when everything is still again
	self.cardStart = -1 -- when the card began to slide in
	self.cardAt = nil :: any -- where it belongs, and the direction it comes from
	self.tools = {} :: { any } -- what a card shows; each belongs to a tile
	self.tiles = {} :: { any } -- what the dock shows: tools for the same job share one (zter, 2026-12-22; hud.py TILES)
	self.openId = "" :: string
	self.down = false
	self.queued = false
	self.dragging = false
	self.noteText, self.noteBad = "", false
	self.onOpen = nil :: ((string) -> ())?
	self.viewHolds = nil :: (() -> boolean)? -- whether the mouse is on something drawn there that isn't the open tool's
	self.isBackground = nil :: ((Vector3) -> boolean)? -- whether nothing is at a spot of the view
	self.onPage = nil :: ((string, string) -> ())?
	self.cardW = tonumber(setting("CardW", 0)) or 0 -- how wide a corner made the cards (inside); 0: their own width
	self.sizing = nil :: any -- a corner being held
	self.glide = false -- the next layout moves the blocks smoothly
	-- folded: the dock down to its logo; pick: the tool its logo brings back; tool: the one that was open. One setting,
	-- saved once everything is still (_keep): every save stops Studio for a moment
	local dockKept = setting("Dock", nil) :: any
	if type(dockKept) ~= "table" then -- from 0.19.1 and before
		dockKept = { folded = setting("DockFolded", false) == true, pick = setting("DockPick", ""), tool = setting("Tool", "") }
	end
	self.folded = dockKept.folded == true
	self.pick = tostring(dockKept.pick or "")
	self.lastTool = if self.folded then "" else tostring(dockKept.tool or "") -- for the plugin to open at the start
	self.lastPages = {} :: { [string]: string } -- tile -> its tool used last
	if type(dockKept.pages) == "table" then
		for tile, tool in pairs(dockKept.pages) do
			self.lastPages[tostring(tile)] = tostring(tool)
		end
	end
	self.kept = { folded = self.folded, pick = self.pick, tool = self.lastTool, pages = table.clone(self.lastPages) }
	self.fold = { target = if self.folded then 1 else 0, off = 0, vel = 0, start = -1e9 } -- how folded, on the dock's spring

	local root = holder(gui, "Root")
	root.Size = UDim2.fromScale(1, 1)
	self.root = root
	self.scale = Instance.new("UIScale")
	self.scale.Scale = setting("HudSize", 1)
	self.scale.Parent = root

	local dock = Instance.new("TextButton") -- a button, so clicks on it don't reach the place
	dock.Name = "Dock"
	dock.Text = ""
	dock.AutoButtonColor = false
	dock.BackgroundTransparency = 1
	dock.BorderSizePixel = 0
	dock.ZIndex = 2
	dock.Parent = root
	self.dock = dock
	self.plate = self:_plate(dock, 15, C.bg) -- what is seen of it, and what turns
	self.plateStroke = UI.stroke(self.plate, C.line)
	self.dockScale = Instance.new("UIScale") -- narrow views get a smaller dock
	self.dockScale.Parent = dock

	local fade = Instance.new("CanvasGroup") -- the card fades in and out as one
	fade.Name = "Fade"
	fade.BackgroundTransparency = 1
	fade.BorderSizePixel = 0
	fade.Visible = false
	fade.Parent = root
	self.fade = fade
	local card = holder(fade, "Card")
	card.Position = UDim2.fromOffset(FADE_M, FADE_M)
	card.Visible = false
	self.card = card
	self.closingAt = nil :: number? -- when the open card began to go
	self.shownId = "" -- the tool whose card shows, also while it goes
	local notch = Instance.new("Frame")
	notch.BackgroundColor3 = C.bg
	notch.BorderSizePixel = 0
	notch.Size = UDim2.fromOffset(14, 14)
	notch.AnchorPoint = Vector2.new(0.5, 0.5)
	notch.Rotation = 45
	UI.stroke(notch, C.line)
	notch.Parent = card
	self.notch = notch
	local face = Instance.new("TextButton")
	face.Name = "Face"
	face.Text = ""
	face.AutoButtonColor = false
	face.BackgroundColor3 = C.bg
	face.BorderSizePixel = 0
	face.Size = UDim2.fromScale(1, 1)
	face.ZIndex = 2
	UI.corner(face, 12)
	UI.stroke(face, C.line)
	face.Parent = card
	self.face = face
	self.grips = {}
	for _, right in ipairs({ false, true }) do
		for _, top in ipairs({ false, true }) do
			self:_grip(right, top)
		end
	end
	local patch = Instance.new("Frame") -- opens the card's edge where the notch joins it
	patch.BackgroundColor3 = C.bg
	patch.BorderSizePixel = 0
	patch.AnchorPoint = Vector2.new(0.5, 0.5)
	patch.Size = UDim2.fromOffset(17, 3)
	patch.ZIndex = 3
	patch.Parent = card
	self.patch = patch

	-- the title row's right side: what is being edited, and the Blender link
	self.what = UI.text(face, "", { color = C.btnText, align = Enum.TextXAlignment.Right })
	self.led = Instance.new("Frame")
	self.led.Size = UDim2.fromOffset(8, 8)
	self.led.BorderSizePixel = 0
	UI.corner(self.led, 4)
	self.ledRing = UI.stroke(self.led, C.dim)
	self.led.Parent = face
	self.link = UI.text(face, "", { color = C.btnText, align = Enum.TextXAlignment.Right })
	self.note = UI.text(face, "", { color = C.dim, wrap = true })
	self.note.LineHeight = 1.25

	-- what just happened, when no card is open to show it
	local toast = Instance.new("TextLabel")
	toast.BackgroundColor3 = C.bar
	toast.BorderSizePixel = 0
	toast.FontFace = UI.FONT
	toast.TextSize = 14
	toast.TextColor3 = C.text
	toast.TextWrapped = true
	toast.AutomaticSize = Enum.AutomaticSize.XY
	toast.Visible = false
	toast.ZIndex = 4
	UI.corner(toast, 6)
	UI.stroke(toast, C.line)
	UI.pad(toast, 12, 8)
	local most = Instance.new("UISizeConstraint")
	most.MaxSize = Vector2.new(520, 200)
	most.Parent = toast
	toast.Parent = root
	self.toast = toast
	self.toastAt = 0

	-- a hovered tool's name
	local tip = Instance.new("TextLabel")
	tip.BackgroundColor3 = C.bar
	tip.BorderSizePixel = 0
	tip.FontFace = UI.FONT
	tip.TextSize = 14
	tip.TextColor3 = C.text
	tip.AutomaticSize = Enum.AutomaticSize.X
	tip.Size = UDim2.fromOffset(0, 27)
	tip.Visible = false
	tip.ZIndex = 5
	UI.corner(tip, 5)
	UI.stroke(tip, C.line)
	UI.pad(tip, 10, 0)
	tip.Parent = root
	self.tip = tip

	local layer = holder(root, "Layer")
	layer.Size = UDim2.fromScale(1, 1)
	layer.ZIndex = 10
	self.layer = layer
	UI.layer = layer
	UI.scale = function()
		return self.scale.Scale
	end

	local foldButton = Instance.new("TextButton") -- the dock's end: fold it up, open it out
	foldButton.Name = "Fold"
	foldButton.Text = ""
	foldButton.AutoButtonColor = false
	foldButton.BackgroundTransparency = 1
	foldButton.BorderSizePixel = 0
	foldButton.ZIndex = 2
	foldButton.Parent = dock
	self.foldPlate = self:_plate(foldButton, 8, C.btn)
	self.foldPlate.BackgroundTransparency = 1
	self.foldButton = foldButton
	local logo = Instance.new("ImageLabel")
	logo.Name = "Logo"
	logo.BackgroundTransparency = 1
	logo.AnchorPoint = Vector2.new(0.5, 0.5)
	logo.Position = UDim2.fromScale(0.5, 0.5)
	logo.Size = UDim2.fromOffset(26, 26)
	logo.ZIndex = 3
	logo.Parent = foldButton
	Logo.draw(logo)
	self.foldLogo = logo
	self.foldIcons = {}
	for name, strokes in pairs({ fold = FOLD_ICON, unfold = UNFOLD_ICON, foldUp = FOLD_ICON, unfoldUp = UNFOLD_ICON }) do
		local icon = holder(foldButton, name)
		icon.AnchorPoint = Vector2.new(0.5, 0.5)
		icon.Position = UDim2.fromScale(0.5, 0.5)
		icon.Size = UDim2.fromOffset(18, 18)
		icon.ZIndex = 2
		if name:sub(-2) == "Up" then -- a standing dock: the arrows point along it
			local turned = {}
			for _, stroke in ipairs(strokes) do
				local line = {}
				for _, point in ipairs(stroke) do
					table.insert(line, { point[2], point[1] })
				end
				table.insert(turned, line)
			end
			strokes = turned
		end
		self.foldIcons[name] = { holder = icon, paint = UI.icon(icon, strokes, C.btnText, 1.7) }
	end
	foldButton.MouseEnter:Connect(function()
		self.foldHot = true
		self:_draw(true)
	end)
	foldButton.MouseLeave:Connect(function()
		self.foldHot = false
		self:_draw(true)
	end)
	foldButton.Activated:Connect(function()
		if (self.logoClicked and os.clock() - self.logoClicked < 0.3) or self.logoMoved then
			return -- the logo's press already opened it, or it was dragged, not clicked
		end
		local wasFolded = self.folded
		self:setFolded(not wasFolded)
		self.peek = wasFolded -- opened out by its logo: a click on the background folds it again
		if wasFolded then
			self:_reopen()
		end
	end)
	UserInputService.InputBegan:Connect(function(input) -- a click off a folded dock and its card closes the tool
		if (input.UserInputType == Enum.UserInputType.MouseButton1 or input.UserInputType == Enum.UserInputType.MouseButton2)
			and ((self.folded and self.openId ~= "") or self.peek) and not self:_over(input.Position) and not self:holds(input) then
			if self.openId ~= "" then
				self:open("")
			end
			if self.peek then
				self:setFolded(true) -- opened by its arrow: back to one tile
			end
		end
	end)

	self:_drag(dock)
	self:_drag(face)
	self:_drag(foldButton)
	self.gui = gui
	gui:GetPropertyChangedSignal("AbsoluteSize"):Connect(function()
		UI.closeMenus()
		self:layout()
	end)
	self.note:GetPropertyChangedSignal("TextBounds"):Connect(function()
		self:queue()
	end)
	for _, label in ipairs({ self.what, self.link }) do
		label:GetPropertyChangedSignal("TextBounds"):Connect(function()
			self:queue()
		end)
	end
	return self
end

-- The face of the dock or a tile, filling it. Only this turns: Studio draws no icon (Path2D) inside anything that is turned.
function Hud:_plate(parent: GuiObject, corner: number, color: Color3): Frame
	local frame = Instance.new("Frame")
	frame.Name = "Plate"
	frame.AnchorPoint = Vector2.new(0.5, 0.5)
	frame.Position = UDim2.fromScale(0.5, 0.5)
	frame.Size = UDim2.fromScale(1, 1)
	frame.BackgroundColor3 = color
	frame.BorderSizePixel = 0
	UI.corner(frame, corner)
	frame.Parent = parent
	return frame
end

-- A corner of the card: a small bow along it, seen when the mouse is there; the two right ones are always there, faintly.
function Hud:_grip(right: boolean, top: boolean)
	local button = Instance.new("TextButton")
	button.Name = "Grip"
	button.Text = ""
	button.AutoButtonColor = false
	button.BackgroundTransparency = 1
	button.Size = UDim2.fromOffset(GRIP, GRIP)
	button.AnchorPoint = Vector2.new(if right then 1 else 0, if top then 0 else 1)
	button.ZIndex = 6
	button.Parent = self.card
	local bow = holder(button, "Bow")
	bow.Size = UDim2.fromScale(1, 1)
	local sideX, sideY, radius = if right then 1 else -1, if top then -1 else 1, 7
	local middleX, middleY = if right then GRIP - 5 - radius else 5 + radius, if top then 5 + radius else GRIP - 5 - radius
	local points = {}
	for i = 0, 6 do
		local angle = i / 12 * math.pi
		table.insert(points, { middleX + sideX * radius * math.cos(angle), middleY + sideY * radius * math.sin(angle) })
	end
	local paint = UI.icon(bow, { points }, C.dim, 1.5, GRIP)
	local item = { button = button, right = right, top = top, paint = paint, pic = bow, hot = false }
	local function show()
		local held = self.sizing and self.sizing.grip == item
		bow.Visible = right or item.hot or held
		paint(if item.hot or held then C.accent else C.line)
		for _, path in ipairs(bow:GetChildren()) do
			if path:IsA("Path2D") then
				path.Thickness = if item.hot or held then 2.5 else 1.5
			end
		end
	end
	item.show = show
	show()
	button.MouseEnter:Connect(function()
		item.hot = true
		show()
	end)
	button.MouseLeave:Connect(function()
		item.hot = false
		show()
	end)
	button.InputBegan:Connect(function(input)
		if input.UserInputType == Enum.UserInputType.MouseButton1 then
			self:_size(item, input)
		end
	end)
	table.insert(self.grips, item)
end

-- Call fn with the mouse's last place once a frame: a quick mouse moves many times in one, and each laid all out again.
-- Returns what to call with each place, and what to call at the end (the last place counts).
local function framed(fn: (Vector3) -> ()): ((Vector3) -> (), () -> ())
	local at: Vector3? = nil
	local beat: RBXScriptConnection? = nil
	local function run()
		if beat then
			beat:Disconnect()
			beat = nil
		end
		local last = at
		at = nil
		if last then
			fn(last)
		end
	end
	return function(position: Vector3)
		at = position
		beat = beat or RunService.Heartbeat:Connect(run)
	end, run
end

-- Hold a corner: the card's width keeps to the mouse. A card in the middle over its dock grows on both sides, so its
-- corner goes half as far as its width.
function Hud:_size(grip: any, input: InputObject)
	local mouseX = self:_mouse(input.Position)
	local cardWidth = self.card.Size.X.Offset
	local middle = self.side == "" and math.abs(self.fade.Position.X.Offset + FADE_M + cardWidth / 2 - (self.dockAt.x + self.dockAt.w / 2)) < 2
	local resize = { grip = grip, was = self.cardW, w = cardWidth - 2 * PAD_X, mx = mouseX, most = self.cardMost or CARD_MIN,
		way = (if grip.right then 1 else -1) * (if middle then 2 else 1) }
	self.sizing = resize
	for _, otherGrip in ipairs(self.grips) do
		otherGrip.show()
	end
	local sheet = Instance.new("TextButton")
	sheet.Text = ""
	sheet.AutoButtonColor = false
	sheet.BackgroundTransparency = 1
	sheet.Size = UDim2.fromScale(1, 1)
	sheet.ZIndex = 20
	sheet.Parent = self.root
	local follow, last = framed(function(position)
		local width = resize.w + (self:_mouse(position) - resize.mx) * resize.way
		self.cardW = if width >= resize.most then 0 else math.max(MIN_W, width) -- out all the way: its own width, for every tool
		self.glide = true
		self:layout()
	end)
	sheet.InputChanged:Connect(function(moved)
		if moved.UserInputType == Enum.UserInputType.MouseMovement then
			follow(moved.Position)
		end
	end)
	local function stop()
		if sheet.Parent then
			last()
			sheet:Destroy()
			self.sizing = nil
			for _, otherGrip in ipairs(self.grips) do
				otherGrip.show()
			end
			self.save("CardW", self.cardW)
			self.glide = true
			self:layout()
		end
	end
	sheet.InputEnded:Connect(function(up)
		if up.UserInputType == Enum.UserInputType.MouseButton1 then
			stop()
		end
	end)
	input.Changed:Connect(function()
		if input.UserInputState == Enum.UserInputState.End then
			stop()
		end
	end)
end

-- Drag the HUD by the dock or the top of the card. A sheet over the whole view follows the mouse meanwhile.
function Hud:_drag(handle: GuiObject)
	handle.InputBegan:Connect(function(input)
		if input.UserInputType ~= Enum.UserInputType.MouseButton1 then
			return
		end
		if handle == self.face and (input.Position.Y - handle.AbsolutePosition.Y) / self:_s() > PAD_T + 36 then
			return
		end
		if handle == self.foldButton and not self.folded then
			return -- the arrow: a click only; folded, the logo is held to move the dock
		end
		for _, tile in ipairs(self.tiles) do
			if tile.hot and handle == self.dock then
				return -- a click on a tile
			end
		end
		for _, tool in ipairs(self.tools) do
			local box = tool.pageBox
			if (handle == self.face and box and tool.id == self.openId
				and input.Position.X >= box.AbsolutePosition.X and input.Position.X <= box.AbsolutePosition.X + box.AbsoluteSize.X) then
				return -- a click on a page
			end
		end
		local drag = self:_grab(self:_mouse(input.Position))
		self.dragging = true -- no names of the tools that pass under the mouse
		local sheet = Instance.new("TextButton")
		sheet.Text = ""
		sheet.AutoButtonColor = false
		sheet.BackgroundTransparency = 1
		sheet.Size = UDim2.fromScale(1, 1)
		sheet.ZIndex = 20
		sheet.Parent = self.root
		local pressedAt, moved = input.Position, false
		local follow, last = framed(function(position)
			self:_dragTo(drag, self:_mouse(position))
		end)
		sheet.InputChanged:Connect(function(change)
			if change.UserInputType == Enum.UserInputType.MouseMovement then
				moved = moved or (change.Position - pressedAt).Magnitude > 4
				if moved and handle == self.foldButton then
					self.logoMoved = true -- its button's click on the release is not one, whichever comes first
				end
				if moved or handle ~= self.foldButton then
					follow(change.Position)
				end
			end
		end)
		local function stop()
			if sheet.Parent then
				last()
				sheet:Destroy()
				self.dragging = false
				self:_settle()
				if handle == self.foldButton and moved then
					task.delay(0.2, function()
						self.logoMoved = false
					end)
				end
				if handle == self.foldButton and not moved and self.folded then
					self.logoClicked = os.clock()
					self:setFolded(false) -- a click on the logo, not a drag: the dock opens out
					self.peek = true
					self:_reopen()
				end
			end
		end
		sheet.InputEnded:Connect(function(up)
			if up.UserInputType == Enum.UserInputType.MouseButton1 then
				stop()
			end
		end)
		input.Changed:Connect(function()
			if input.UserInputState == Enum.UserInputState.End then
				stop()
			end
		end)
	end)
end

function Hud:_mouse(position: Vector3): (number, number)
	local inRoot = (Vector2.new(position.X, position.Y) - self.root.AbsolutePosition) / self:_s()
	return inRoot.X, inRoot.Y
end

-- { edge of the view: how far the mouse is from it }, { edge: how close counts as near }
function Hud:_walls(mouseX: number, mouseY: number): ({ [string]: number }, { [string]: number })
	local viewW, viewH = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local nearX, nearY = math.min(NEAR, viewW * 0.2), math.min(NEAR, viewH * 0.2)
	return { L = mouseX, R = viewW - mouseX, T = mouseY, B = viewH - mouseY }, { L = nearX, R = nearX, T = nearY, B = nearY }
end

-- What a drag remembers: the spot on the dock that is held (none: held by its card), and where it began.
function Hud:_grab(mouseX: number, mouseY: number): any
	local dockBox: Box = self.dockAt
	local drag = { offX = dockBox.x - mouseX, offY = dockBox.y - mouseY, from = self:_walls(mouseX, mouseY), left = {} } :: any
	if mouseX >= dockBox.x and mouseX <= dockBox.x + dockBox.w and mouseY >= dockBox.y and mouseY <= dockBox.y + dockBox.h then
		local acrossX, acrossY = (mouseX - dockBox.x) / dockBox.w, (mouseY - dockBox.y) / dockBox.h
		drag.along, drag.across = if self.side ~= "" then acrossY else acrossX, if self.side ~= "" then acrossX else 1 - acrossY
	end
	return drag
end

-- { edge: how far the dock sticks out from the mouse towards it }
function Hud:_held(drag: any): { [string]: number }
	local dockBox: Box = self:_place().box
	if not drag.along then
		return { L = -drag.offX, R = dockBox.w + drag.offX, T = -drag.offY, B = dockBox.h + drag.offY }
	elseif self.side ~= "" then
		return { L = drag.across * dockBox.w, R = (1 - drag.across) * dockBox.w, T = drag.along * dockBox.h, B = (1 - drag.along) * dockBox.h }
	end
	return { L = drag.along * dockBox.w, R = (1 - drag.along) * dockBox.w, T = (1 - drag.across) * dockBox.h, B = drag.across * dockBox.h }
end

-- Which way the dock goes with the mouse here, and the edge that turned it. An edge turns it when the mouse is near, or
-- when the dock itself is pushed against it. In a corner the clearly nearer edge wins; near none, or with no clear
-- winner, it stays as it is. An edge the drag began beside only counts once the mouse has left it, or goes for it.
function Hud:_sideAt(drag: any, mouseX: number, mouseY: number): (string, string?)
	local viewW, viewH = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local distance, near = self:_walls(mouseX, mouseY)
	local held = self:_held(drag)
	local meant = {} :: { [string]: boolean }
	for edge, dist in pairs(distance) do
		local pushed = math.min(held[edge] - PUSH, REACH * (if edge == "L" or edge == "R" then viewW else viewH))
		if dist > math.max(near[edge], pushed) then
			drag.left[edge] = true
		else
			meant[edge] = drag.left[edge] or drag.from[edge] - dist > 20
		end
	end
	local function wins(edge: string, otherA: string, otherB: string): boolean
		return meant[edge] and (distance[otherA] > near[otherA] or distance[edge] + CORNER <= distance[otherA]) and (distance[otherB] > near[otherB] or distance[edge] + CORNER <= distance[otherB])
	end
	local past = mouseX - viewW / 2
	local half = if past < 0 then "L" else "R"
	if self.side ~= "" then
		local edge = if wins("B", "L", "R") then "B" elseif wins("T", "L", "R") then "T" else nil
		if edge then
			return "", edge
		end
		return if math.abs(past) < 20 then self.side else half, nil -- at the wall on the mouse's half of the view
	end
	if math.abs(past) >= 20 and wins(half, "B", "T") then
		return half, half
	end
	return "", nil
end

-- Put the dock where the mouse holds it. When it was pushed against an edge and turned there, it is already at that edge
-- and waits for the mouse to catch up, or to go back.
function Hud:_follow(drag: any, mouseX: number, mouseY: number)
	local viewW, viewH = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local dockBox: Box = self:_place().box
	local x, y = mouseX + drag.offX, mouseY + drag.offY
	if drag.along then
		local standing = self.side ~= ""
		x = mouseX - (if standing then drag.across else drag.along) * dockBox.w
		y = mouseY - (if standing then drag.along else 1 - drag.across) * dockBox.h
	end
	local edge = drag.ahead
	if edge then
		local gap = if edge == "L" then x elseif edge == "R" then viewW - x - dockBox.w elseif edge == "T" then y else viewH - y - dockBox.h
		if gap <= REST then
			drag.ahead = nil
		elseif edge == "L" or edge == "R" then
			x = if edge == "L" then REST else viewW - REST - dockBox.w
		else
			y = if edge == "T" then REST else viewH - REST - dockBox.h
		end
	end
	self.x, self.y = self:_stored({ x = x, y = y, w = dockBox.w, h = dockBox.h })
end

function Hud:_dragTo(drag: any, mouseX: number, mouseY: number)
	local side, edge = self:_sideAt(drag, mouseX, mouseY)
	local distance, near = self:_walls(mouseX, mouseY)
	if edge then
		if not drag.along then
			drag.along, drag.across = 0.5, 0.5 -- held by the card, which goes elsewhere: the dock comes to the mouse
		end
		drag.from, drag.left, drag.turned = distance, {}, distance[edge]
		drag.ahead = if distance[edge] > near[edge] then edge else nil
	elseif drag.ahead and distance[drag.ahead] > drag.turned + PUSH then
		drag.ahead = nil -- pulled away again: back to the mouse
	elseif side == self.side then
		self:_follow(drag, mouseX, mouseY)
		self:layout()
		return
	end
	local hold = Vector2.new(((drag.along or 0.5) - 0.5) * self:_place().long, ((drag.across or 0.5) - 0.5) * DOCK_H)
	self:_swing(function()
		self.side = side
		self:_follow(drag, mouseX, mouseY)
	end, hold)
end

-- A place for the dock as it is remembered: from the middle of the edge it belongs to, y up.
function Hud:_stored(dockBox: Box): (number, number)
	local viewW, viewH = self.root.Size.X.Offset, self.root.Size.Y.Offset
	if self.side ~= "" then
		return (if self.side == "L" then dockBox.x else viewW - dockBox.x - dockBox.w) - REST, viewH / 2 - dockBox.y - dockBox.h / 2
	end
	return dockBox.x + dockBox.w / 2 - viewW / 2, viewH - dockBox.y - dockBox.h - REST
end

-- A critically damped spring after t seconds: what is left of the way, and its speed.
local function spring(offset: number, velocity: number, seconds: number): (number, number)
	if seconds >= STILL then
		return 0, 0
	end
	local carry, decay = velocity + SPRING * offset, math.exp(-SPRING * math.max(seconds, 0))
	return (offset + carry * seconds) * decay, (velocity - SPRING * carry * seconds) * decay
end

-- From the dock's middle to a spot on it (X along it, Y across it towards its card) when it has turned this far.
local function spotAt(turn: number, scale: number, spot: Vector2): (number, number)
	local cosTurn, sinTurn = math.cos(turn * math.pi / 2), math.sin(turn * math.pi / 2)
	return scale * (spot.X * cosTurn + spot.Y * sinTurn), scale * (spot.X * sinTurn - spot.Y * cosTurn)
end

-- Where the dock belongs.
function Hud:_place(): Place
	local viewW, viewH = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local margin = 4
	local function within(value: number, size: number, view: number): number
		return math.clamp(value, margin, math.max(margin, view - margin - size))
	end
	local long, group, folded = 20 + self:_foldSlot(), nil, self:_folded()
	for _, tile in ipairs(self.tiles) do -- folding: the tiles going away take less of it
		long += (SLOT + SLOT_GAP) * self:_weight(tile, folded) + (if group and tile.group ~= group then SPLIT * (1 - folded) else 0)
		group = tile.group
	end
	local standing, left = self.side ~= "", self.side == "L"
	local scale = math.clamp(((if standing then viewH else viewW) - 2 * margin) / long, 0.3, 1)
	local box: Box
	if standing then
		local dockW, dockH = DOCK_H * scale, long * scale
		box = { x = within(if left then REST + self.x else viewW - REST - self.x - dockW, dockW, viewW),
			y = within(viewH / 2 - self.y - dockH / 2, dockH, viewH), w = dockW, h = dockH }
	else
		local dockW, dockH = long * scale, DOCK_H * scale
		box = { x = within(viewW / 2 + self.x - dockW / 2, dockW, viewW), y = within(viewH - REST - self.y - dockH, dockH, viewH), w = dockW, h = dockH }
	end
	return { box = box, k = scale, long = long, turn = if standing then 1 else 0 }
end

-- The dock as it is drawn now: in its place, or on the way there.
function Hud:_pose(place: Place): Pose
	local dockBox = place.box
	local x, y = dockBox.x + dockBox.w / 2, dockBox.y + dockBox.h / 2
	local swing = self.swing
	local seconds = if swing then os.clock() - swing.start else STILL
	if seconds >= STILL then
		return { turn = place.turn, k = place.k, x = x, y = y }
	end
	local turn, scale = place.turn + spring(swing.off.turn, swing.vel.turn, seconds), place.k + spring(swing.off.k, swing.vel.k, seconds)
	local heldX, heldY = spotAt(place.turn, place.k, swing.hold)
	local heldNowX, heldNowY = spotAt(turn, scale, swing.hold)
	x += heldX + spring(swing.off.x, swing.vel.x, seconds) - heldNowX
	y += heldY + spring(swing.off.y, swing.vel.y, seconds) - heldNowY
	-- no end of it leaves the view on the way
	local absCos, absSin = math.abs(math.cos(turn * math.pi / 2)), math.abs(math.sin(turn * math.pi / 2))
	local halfW, halfH = (absCos * place.long + absSin * DOCK_H) * scale / 2 + 4, (absSin * place.long + absCos * DOCK_H) * scale / 2 + 4
	local viewW, viewH = self.root.Size.X.Offset, self.root.Size.Y.Offset
	x = if viewW > 2 * halfW then math.clamp(x, halfW, viewW - halfW) else viewW / 2
	y = if viewH > 2 * halfH then math.clamp(y, halfH, viewH - halfH) else viewH / 2
	return { turn = turn, k = scale, x = x, y = y }
end

-- Run change(), which gives the dock another place, and have it swing there from where it is drawn now. hold: the spot
-- on it that keeps to the mouse, from its middle (along it, across it).
function Hud:_swing(change: () -> (), hold: Vector2)
	local now, swing = os.clock(), self.swing
	local from: Pose = self:_pose(self:_place())
	local velocity = { turn = 0, k = 0, x = 0, y = 0 }
	if swing then
		for name in pairs(velocity) do
			local _, speed = spring(swing.off[name], swing.vel[name], now - swing.start)
			velocity[name] = speed
		end
	end
	change()
	local target: Place = self:_place()
	local dockBox = target.box
	local heldX, heldY = spotAt(from.turn, from.k, hold)
	local targetHeldX, targetHeldY = spotAt(target.turn, target.k, hold)
	local turned = from.turn ~= target.turn
	local newSwing = { start = now, hold = hold, vel = velocity, card = not turned, off = { turn = from.turn - target.turn, k = from.k - target.k,
		x = from.x + heldX - (dockBox.x + dockBox.w / 2 + targetHeldX), y = from.y + heldY - (dockBox.y + dockBox.h / 2 + targetHeldY) } }
	self.swing = newSwing
	self:layout()
	self:_run(STILL)
end

-- Draw every frame for this long.
function Hud:_run(seconds: number)
	self.until_ = math.max(self.until_, os.clock() + seconds)
	if self.running then
		return
	end
	self.running = true
	task.defer(function() -- after the caller has started its glides, or this frame would put them there at once
		while self.gui.Parent do
			local swing = self.swing
			if swing and not swing.card and os.clock() - swing.start >= SWUNG then
				swing.card = true
				self:layout(true) -- its card slides in
			end
			if swing and os.clock() - swing.start >= STILL then
				self.swing = nil
			end
			if self.folding and os.clock() - self.fold.start >= STILL then
				self.folding = false
			end
			if os.clock() >= self.until_ then
				break
			end
			if self.folding then
				self:_slide() -- the dock's length changes while it folds: place it again every frame
			else
				self:_draw(false)
			end
			RunService.Heartbeat:Wait()
		end
		self.running = false
		local folded = self.folding
		self.folding = false
		if self.gui.Parent then
			if folded then
				self:layout()
			else
				self:_draw(false)
			end
		end
	end)
end

function Hud:_s(): number
	return self.scale.Scale
end

-- Remember where the dock really is, so dragging past an edge leaves no slack.
function Hud:_settle()
	self.x, self.y = self:_stored(self.dockAt)
	local kept = { x = self.x, y = self.y, side = self.side }
	self.saving = kept
	task.delay(0.4, function() -- Studio stops for a moment to write a setting: not while the dock still moves
		if self.saving == kept then
			self.save("HudAt", kept)
		end
	end)
end

-- 0 open .. 1 folded to one tool, on its way there.
function Hud:_folded(): number
	local fold = self.fold
	return math.clamp(fold.target + (spring(fold.off, fold.vel, os.clock() - fold.start)), 0, 1)
end

-- The one tool a folded dock shows: the open one, else the one last used or scrolled to.
function Hud:shownTool(): string
	for _, id in ipairs({ self.openId, self.pick }) do
		for _, tool in ipairs(self.tools) do
			if tool.id == id and id ~= "" then
				return id
			end
		end
	end
	return if self.tools[1] then self.tools[1].id else ""
end

-- How much of its place on the dock a tool takes: 1, or less while it folds away.
function Hud:_weight(_tool: any, folded: number): number
	return 1 - folded -- folded, the dock is the logo alone: every tool goes
end

-- How long the fold tile's place is now: the arrow's, growing to the logo's as the dock folds.
function Hud:_foldSlot(): number
	return FOLD_SLOT + self:_folded() * (LOGO_SLOT - FOLD_SLOT)
end

-- Fold the dock down to the tool in use, or open it out again: it glides there.
function Hud:setFolded(folded: boolean)
	local now, fold = os.clock(), self.fold
	local offset, velocity = spring(fold.off, fold.vel, now - fold.start)
	local target = if folded then 1 else 0
	if folded and self.openId ~= "" then
		self:open("") -- folded, no tool is open
	end
	self.fold = { target = target, off = fold.target + offset - target, vel = velocity, start = now }
	self.folded = folded
	self.peek = false
	self:_keep()
	self.folding = true
	self:layout()
	self:_run(STILL)
end

-- Opened out from the logo: the tool that was open before the dock folded comes back.
function Hud:_reopen()
	if self.openId == "" and self.pick ~= "" then
		for _, tool in ipairs(self.tools) do
			if tool.id == self.pick then
				self:open(self.pick)
				return
			end
		end
	end
end

-- The wheel over a folded dock: the next or previous tool (opened, if one is open).
function Hud:scrollTool(way: number)
	local tools = {} -- as they stand in the dock
	for _, tile in ipairs(self.tiles) do
		table.move(tile.tools, 1, #tile.tools, #tools + 1, tools)
	end
	local count = #tools
	if count == 0 then
		return
	end
	local now, at = self:shownTool(), 1
	for i, tool in ipairs(tools) do
		if tool.id == now then
			at = i
		end
	end
	self.pick = tools[(at - 1 + way) % count + 1].id
	self:_keep()
	if self.openId ~= "" then
		self:open(self.pick)
	else
		self:layout(true)
	end
end

-- Remember the dock once it has been still for a moment, and only if something changed: a save stops Studio for ~0.1 s,
-- which showed as a stutter while the dock opened. A dock opened from its logo still counts as folded.
function Hud:_keep()
	local mine = {}
	self.keeping = mine
	task.delay(1, function()
		if self.keeping ~= mine then
			return
		end
		local folded = self.folded or self.peek == true
		local now = { folded = folded, pick = self.pick, tool = if folded then "" else self.openId, pages = table.clone(self.lastPages) }
		local changed = now.folded ~= self.kept.folded or now.pick ~= self.kept.pick or now.tool ~= self.kept.tool
		for tile, tool in pairs(now.pages) do
			changed = changed or self.kept.pages[tile] ~= tool
		end
		if changed then
			self.kept = now
			self.save("Dock", now)
		end
	end)
end

-- Whether the mouse is on the dock, its card or a menu of theirs.
function Hud:_over(position: Vector3): boolean
	for _, object in ipairs(CoreGui:GetGuiObjectsAtPosition(position.X, position.Y)) do
		if object:IsDescendantOf(self.root) and (object:IsA("GuiButton") or object.BackgroundTransparency < 1) then
			local shown, inst: Instance? = true, object
			while inst and inst ~= self.root do
				if inst:IsA("GuiObject") and not inst.Visible then
					shown = false
				end
				inst = inst.Parent
			end
			if shown then
				return true
			end
		end
	end
	return false
end

-- Whether a click off the dock belongs to the open tool. One that works in the view (tool.inView) stays open for a turn of the
-- camera and a click on anything but the empty background; tool.holds tells it of what it draws there itself.
function Hud:holds(input: InputObject): boolean
	if self.viewHolds and self.viewHolds() then
		return true
	end
	for _, tool in ipairs(self.tools) do
		if tool.id == self.openId and tool.inView then
			return input.UserInputType == Enum.UserInputType.MouseButton2 or tool.holds ~= nil and tool.holds(input.Position)
				or self.isBackground ~= nil and not self.isBackground(input.Position)
		end
	end
	return false
end

function Hud:reset()
	self.x, self.y, self.side = 0, 0, ""
	self.cardW = 0
	self.save("CardW", 0)
	if self.folded then
		self:setFolded(false)
	end
	self:setSize(1)
	self:layout()
	self:_settle()
end

function Hud:setSize(scale: number)
	self.scale.Scale = scale
	self.save("HudSize", scale)
	self:queue()
end

-- A tool: a card to add blocks to. tile() puts it on the dock.
function Hud:tool(id: string, name: string)
	local content = holder(self.face, id)
	content.Size = UDim2.fromScale(1, 1)
	content.Visible = false
	local title = UI.text(content, name, { size = 22, width = UDim.new(0, 240) })
	title.Position = UDim2.fromOffset(PAD_X, PAD_T)
	title:GetPropertyChangedSignal("TextBounds"):Connect(function()
		self:queue() -- hidden text measures nothing, so a card is laid out again once it shows
	end)
	local entry: any = { id = id, name = name, content = content, title = title, blocks = {} :: { Block }, page = "", parts = nil :: any, tile = nil :: any }
	table.insert(self.tools, entry)
	return entry
end

-- The pages a tool has of its own; they become buttons beside its tile's name.
function Hud:pages(tool: any, items: { { id: string, label: string } }, value: string)
	tool.parts = items
	tool.page = value
end

-- A tile on the dock, for one tool or several that do the same job: each is a page button on every card of the tile, and
-- the tile opens on the one used last. group starts a new group when it differs from the one before. Call it once its
-- tools are built.
function Hud:tile(id: string, short: string, name: string, icon: any, group: number, tools: { any })
	local button = Instance.new("TextButton")
	button.Name = id
	button.Text = ""
	button.AutoButtonColor = false
	button.BackgroundTransparency = 1
	button.BorderSizePixel = 0
	button.Parent = self.dock
	local plate = self:_plate(button, 10, C.btn)
	plate.BackgroundTransparency = 1
	local smallIcon = holder(button, "Icon")
	smallIcon.AnchorPoint = Vector2.new(0.5, 0.5)
	smallIcon.Position = UDim2.new(0.5, 0, 0.5, -7)
	smallIcon.Size = UDim2.fromOffset(24, 24)
	smallIcon.ZIndex = 2
	local paint = UI.icon(smallIcon, icon, C.btnText, 1.7)
	local bigIcon = holder(button, "BigIcon")
	bigIcon.AnchorPoint = Vector2.new(0.5, 0.5)
	bigIcon.Position = UDim2.new(0.5, 0, 0.5, -7)
	bigIcon.Size = UDim2.fromOffset(27, 27)
	bigIcon.ZIndex = 2
	bigIcon.Visible = false
	UI.icon(bigIcon, icon, DARK, 2)
	local label = Instance.new("TextLabel") -- its name, always there
	label.Name = "Label"
	label.BackgroundTransparency = 1
	label.FontFace = UI.FONT
	label.TextSize = 11
	label.Text = short
	label.TextColor3 = C.btnText
	label.AnchorPoint = Vector2.new(0.5, 1)
	label.Position = UDim2.new(0.5, 0, 1, -7)
	label.Size = UDim2.new(1, 0, 0, 12)
	label.ZIndex = 2
	label.Parent = button
	local tile: any = { id = id, group = group, tools = tools, button = button, plate = plate, pic = smallIcon, big = bigIcon,
		paint = paint, label = label, hot = false }
	table.insert(self.tiles, tile)

	local items, goes = {}, {} :: { [string]: { tool: any, page: string } }
	for _, tool in ipairs(tools) do
		tool.tile = tile
		tool.title.Text = name
		for _, part in ipairs(tool.parts or { { id = "", label = tool.name } }) do
			local key = tool.id .. ":" .. part.id
			table.insert(items, { id = key, label = part.label })
			goes[key] = { tool = tool, page = part.id }
		end
	end
	if #items > 1 then
		for _, tool in ipairs(tools) do
			local box = holder(tool.content, "Pages")
			box.AutomaticSize = Enum.AutomaticSize.None
			box.Position = UDim2.fromOffset(PAD_X, PAD_T)
			tool.pageBox = box
			local show
			show = UI.segments(box, items, tool.id .. ":" .. tool.page, function(key)
				local to = goes[key]
				show(tool.id .. ":" .. tool.page) -- this card's own buttons stay on its own page
				self:setPage(to.tool, to.page)
				self:say("")
				self:open(to.tool.id)
			end)
			tool.showPage = show
		end
	end

	button.MouseEnter:Connect(function()
		tile.hot = true
		self:_draw(true)
	end)
	button.MouseLeave:Connect(function()
		tile.hot = false
		self:_draw(true)
	end)
	button.Activated:Connect(function()
		self:say("")
		local isOpen = self:_tileOf(self.openId) == tile
		if self.folded then -- on a folded dock its tile opens the dock out too, until a click on the background
			self:setFolded(false)
			self.peek = true
			if isOpen then
				return
			end
		end
		self:open(if isOpen then "" else self:_lastOf(tile))
	end)
	return tile
end

function Hud:_tileOf(id: string): any
	for _, tool in ipairs(self.tools) do
		if tool.id == id and id ~= "" then
			return tool.tile
		end
	end
	return nil
end

-- The tool a tile opens on: the one used last.
function Hud:_lastOf(tile: any): string
	for _, tool in ipairs(tile.tools) do
		if tool.id == self.lastPages[tile.id] then
			return tool.id
		end
	end
	return tile.tools[1].id
end

-- A tool's shortcut: open it, from a folded dock too, or close it again (and fold the dock it opened out).
function Hud:summon(id: string)
	self:say("")
	if self.openId ~= id then
		if self.folded then
			self:setFolded(false)
			self.peek = true
		end
		self:open(id)
	elseif self.peek then
		self:setFolded(true)
	else
		self:open("")
	end
end

function Hud:setPage(tool: any, id: string)
	tool.page = id
	if tool.showPage then
		tool.showPage(tool.id .. ":" .. id)
	end
	self:queue()
	if self.onPage then
		self.onPage(tool.id, id)
	end
end

-- A block of the tool's card: title over rows. Returns what to fill and the block (its title, and block:show()).
function Hud:block(tool: any, title: string, width: number, page: string?): (Frame, Block)
	local frame = holder(tool.content, "Block")
	local label = UI.text(frame, title, { color = C.dim })
	label.Position = UDim2.fromOffset(0, 0)
	label.Size = UDim2.new(1, 0, 0, 18)
	local body = holder(frame, "Body")
	body.Position = UDim2.fromOffset(0, LABEL_H)
	body.Size = UDim2.new(1, 0, 0, 0)
	body.AutomaticSize = Enum.AutomaticSize.Y
	UI.list(body, UI.GAP):GetPropertyChangedSignal("AbsoluteContentSize"):Connect(function()
		self:queue()
	end)
	local block: Block = { frame = frame, body = body, title = label, width = width, page = page, shown = true }
	table.insert(tool.blocks, block)
	return body, block
end

function Hud:show(block: Block, on: boolean)
	if block.shown ~= on then
		block.shown = on
		self:queue()
	end
end

-- A message: at the foot of the open card, or over the dock for a few seconds when none is open.
function Hud:say(text: string, bad: boolean?)
	self.noteText, self.noteBad = text, bad == true
	self.note.Text = text
	self.note.TextColor3 = if bad then C.bad else C.btnText
	self.toast.Text = text
	self.toast.TextColor3 = if bad then C.bad else C.text
	self.toastAt += 1
	self.toast.Visible = text ~= "" and self.openId == ""
	if self.toast.Visible then
		local mine = self.toastAt
		task.delay(6, function()
			if mine == self.toastAt then
				self.toast.Visible = false
			end
		end)
	end
	self:queue()
end

-- The title row's right side.
function Hud:status(what: string, link: string, on: boolean)
	self.what.Text = what
	self.link.Text = link
	self.led.BackgroundColor3 = C.good
	self.led.BackgroundTransparency = if on then 0 else 1
	self.ledRing.Color = if on then C.good else C.dim
	self:queue()
end

function Hud:open(id: string)
	if id == self.openId then
		return
	end
	UI.closeMenus()
	local was, tile = self:_tileOf(self.openId), self:_tileOf(id)
	self.openId = id
	if id ~= "" then
		self.pick = id -- a folded dock shows the tool last used
	end
	if tile then
		self.lastPages[tile.id] = id
	end
	self.tip.Visible = false
	self.toast.Visible = false
	if tile and tile == was then -- another page of the open card: it stays where it is
		self:layout()
	else
		self.leanNow = true -- the new tile rises on its side at once
		self:layout(true)
	end
	self:_keep()
	if self.onOpen then
		self.onOpen(id)
	end
end

function Hud:queue()
	if not self.queued then
		self.queued = true
		task.defer(function()
			self.queued = false
			self:layout()
		end)
	end
end

local moving = setmetatable({}, { __mode = "k" }) :: { [GuiObject]: { tween: Tween, goal: { [string]: any } } }

local function same(first: { [string]: any }, second: { [string]: any }): boolean
	for key, value in pairs(first) do
		if second[key] ~= value then
			return false
		end
	end
	for key in pairs(second) do
		if first[key] == nil then
			return false
		end
	end
	return true
end

local function go(inst: GuiObject, quick: boolean, goal: { [string]: any })
	local running = moving[inst]
	if running then
		local state = running.tween.PlaybackState
		if (state == Enum.PlaybackState.Playing or state == Enum.PlaybackState.Begin) and same(running.goal, goal) then
			return -- already on its way there: a redraw in the meantime leaves it gliding
		end
		running.tween:Cancel() -- or it would go on pulling to where this was meant to be before
		moving[inst] = nil
	end
	if quick then
		local tween = TweenService:Create(inst, QUICK, goal)
		moving[inst] = { tween = tween, goal = goal }
		tween:Play()
	else
		for key, value in pairs(goal) do
			(inst :: any)[key] = value
		end
	end
end

-- The dock's tiles: the open one leaves the dock, the hovered one lifts a little and shows its name. While the dock
-- turns (turn) or the open tile moves over to its other side (lean) they travel round its middle, which is the dock
-- button's top-left corner then; their faces turn, their icons stay upright.
function Hud:_tiles(quick: boolean, turn: number?, lean: number?)
	local alongDock, group = 10, nil
	local tipped = false
	local folded = self:_folded()
	local openTile, shownTile = self:_tileOf(self.openId), self:_tileOf(self:shownTool())
	for _, tile in ipairs(self.tiles) do
		if group and tile.group ~= group then
			alongDock += SPLIT * (1 - folded)
		end
		group = tile.group
		local weight = self:_weight(tile, folded)
		-- folding away: it slides in under its neighbour, and is gone before it is under it
		tile.button.Visible = weight > 0.35
		tile.button.Active = weight > 0.5
		local isOpen = tile == openTile
		local size, across = if isOpen then OPEN_W else SLOT, if isOpen then OPEN_H else SLOT_H
		local outward = 8 + (if isOpen then RISE elseif tile.hot and not self.dragging then 3 else 0)
		local farSide = DOCK_H - outward - across
		local along = alongDock + (SLOT * weight - size) / 2
		local tileBox: Box
		if turn and lean then
			local x, y = spotAt(turn, 1, Vector2.new(alongDock + SLOT * weight / 2 - self.placed.long / 2, lean * (outward + across / 2 - DOCK_H / 2)))
			tileBox = { x = x - size / 2, y = y - across / 2, w = size, h = across }
		elseif self.side ~= "" then
			tileBox = { x = if self.side == "L" then outward else farSide, y = along, w = across, h = size }
		else
			tileBox = { x = along, y = if self.down then outward else farSide, w = size, h = across }
		end
		tile.plate.Rotation = (turn or 0) * 90
		-- its face fades from one look to the next, so a tool that closes settles back softly
		go(tile.plate, quick and not turn, { BackgroundColor3 = if isOpen then YELLOW else C.btn,
			BackgroundTransparency = if isOpen or (tile.hot and not self.dragging) then 0 else 1 })
		tile.button.ZIndex = if isOpen then 4 elseif tile == shownTile then 3 else 2
		tile.pic.Visible, tile.big.Visible = not isOpen, isOpen
		tile.paint(if tile.hot and not self.dragging then C.text else C.btnText)
		go(tile.label, quick and not turn, { TextColor3 = if isOpen then DARK elseif tile.hot and not self.dragging then C.text else C.btnText })
		go(tile.button, quick and not turn and not self.folding, { Position = UDim2.fromOffset(tileBox.x, tileBox.y), Size = UDim2.fromOffset(tileBox.w, tileBox.h) })
		tile.centre = alongDock + SLOT * weight / 2
		alongDock += (SLOT + SLOT_GAP) * weight
	end
	self.tip.Visible = tipped -- the names are on the tiles now
	-- the fold tile, at the dock's end
	local foldAlong, foldAcross, standingNow = self:_foldSlot() - 4, SLOT_H, (turn ~= nil and turn > 0.5) or (turn == nil and self.side ~= "")
	self.plate.BackgroundTransparency = folded -- the dock's own plate goes: only the logo is left
	self.plateStroke.Transparency = folded
	local foldBox: Box
	if turn and lean then
		local x, y = spotAt(turn, 1, Vector2.new(alongDock + foldAlong / 2 - self.placed.long / 2, lean * (8 + foldAcross / 2 - DOCK_H / 2)))
		foldBox = { x = x - foldAlong / 2, y = y - foldAcross / 2, w = foldAlong, h = foldAcross }
	elseif self.side ~= "" then
		foldBox = { x = if self.side == "L" then 8 else DOCK_H - 8 - foldAcross, y = alongDock, w = foldAcross, h = foldAlong }
	else
		foldBox = { x = alongDock, y = if self.down then 8 else DOCK_H - 8 - foldAcross, w = foldAlong, h = foldAcross }
	end
	self.foldButton.Position, self.foldButton.Size = UDim2.fromOffset(foldBox.x, foldBox.y), UDim2.fromOffset(foldBox.w, foldBox.h)
	self.foldPlate.Rotation = (turn or 0) * 90
	go(self.foldPlate, quick and not turn, { BackgroundTransparency = if self.foldHot and not self.dragging then 0 else 1 })
	self.foldLogo.Visible = self.folded
	self.foldLogo.Size = UDim2.fromScale(if self.foldHot then 1 else 0.96, if self.foldHot then 1 else 0.96)
	self.foldLogo.SizeConstraint = if standingNow then Enum.SizeConstraint.RelativeXX else Enum.SizeConstraint.RelativeYY
	for name, icon in pairs(self.foldIcons) do
		icon.holder.Visible = not self.folded and name == "unfold" .. (if standingNow then "Up" else "")
		icon.paint(if self.foldHot and not self.dragging then C.text else C.btnText)
	end
end

-- Put the dock, its tiles and its card where they are right now. quick: the open tool or the hovered one just changed.
function Hud:_draw(quick: boolean)
	local place: Place = self.placed
	if not place then
		return
	end
	local now = os.clock()
	local way = if self.side == "R" or (self.side == "" and self.down) then -1 else 1
	local leanState = self.lean
	if not leanState or self.leanNow then
		leanState = { way = way, off = 0, vel = 0, start = -1 }
		self.lean, self.leanNow = leanState, false
	elseif leanState.way ~= way then
		local offset, velocity = spring(leanState.off, leanState.vel, now - leanState.start)
		leanState = { way = way, off = offset + leanState.way - way, vel = velocity, start = now }
		self.lean = leanState
		self.cardStart = now -- its card comes in again on the other side
		self:_run(STILL)
	end
	local lean = way + spring(leanState.off, leanState.vel, now - leanState.start)
	local pose: Pose = self:_pose(place)
	local dockBox = place.box
	local still = lean == way and (not self.swing or now - self.swing.start >= STILL)
	local scale = if still then place.k else pose.k
	self.dockScale.Scale = scale
	if still then
		self.plate.Rotation = 0
		self.plate.Position, self.plate.Size = UDim2.fromScale(0.5, 0.5), UDim2.fromScale(1, 1)
		self.dock.Size = UDim2.fromOffset(dockBox.w / scale, dockBox.h / scale)
		self.dock.Position = UDim2.fromOffset(dockBox.x, dockBox.y)
		self:_tiles(quick)
	else
		self.plate.Rotation = pose.turn * 90
		self.plate.Position, self.plate.Size = UDim2.new(), UDim2.fromOffset(place.long, DOCK_H)
		self.dock.Size = UDim2.new()
		self.dock.Position = UDim2.fromOffset(pose.x, pose.y)
		self:_tiles(false, pose.turn, lean)
	end
	local card = self.cardAt
	if card then
		local left, gone
		if self.closingAt then -- going back into its tool, faster as it goes
			local progress = math.clamp((now - self.closingAt) / CLOSE_TIME, 0, 1)
			local eased = progress * progress * (3 - 2 * progress) -- starts and ends softly
			left, gone = 8 * eased, eased
			if progress >= 1 then
				self:_hideCard()
				return
			end
		else -- coming out of it, slowing softly to a stop
			local eased = 1 - (1 - math.clamp((now - self.cardStart) / CARD_TIME, 0, 1)) ^ 4
			left, gone = 14 * (1 - eased), 1 - eased
		end
		self.fade.GroupTransparency = gone
		self.fade.Position = UDim2.fromOffset(card.x - card.away.X * left + pose.x - dockBox.x - dockBox.w / 2 - FADE_M,
			card.y - card.away.Y * left + pose.y - dockBox.y - dockBox.h / 2 - FADE_M)
	end
end

function Hud:_hideCard()
	self.closingAt = nil
	self.fade.Visible, self.card.Visible = false, false
	self.cardAt = nil
	for _, tool in ipairs(self.tools) do
		tool.content.Visible = tool.id == self.openId and self.openId ~= ""
	end
end

-- Put something small where cards open from the dock, this far along it.
function Hud:_beside(inst: GuiObject, along: number, gap: number)
	local dockBox: Box = self.dockAt
	if self.side ~= "" then
		local left = self.side == "L"
		inst.AnchorPoint = Vector2.new(if left then 0 else 1, 0.5)
		inst.Position = UDim2.fromOffset(if left then dockBox.x + dockBox.w + gap else dockBox.x - gap, dockBox.y + along)
	else
		inst.AnchorPoint = Vector2.new(0.5, if self.down then 0 else 1)
		inst.Position = UDim2.fromOffset(dockBox.x + along, if self.down then dockBox.y + dockBox.h + gap else dockBox.y - gap)
	end
end

-- Put everything in its place. quick: the open tool just changed, so its tile and card slide in.
function Hud:layout(quick: boolean?)
	local scale = self:_s()
	local viewW, viewH = self.gui.AbsoluteSize.X / scale, self.gui.AbsoluteSize.Y / scale
	if viewW < 50 or viewH < 50 then
		return
	end
	self.root.Size = UDim2.fromOffset(viewW, viewH)
	local margin = 4
	local function within(value: number, size: number, view: number): number
		return math.clamp(value, margin, math.max(margin, view - margin - size))
	end

	local place: Place = self:_place()
	self.placed = place
	local dock: Box = place.box
	local standing, left = self.side ~= "", self.side == "L"
	self.dockAt = dock

	local open: any = nil
	for _, tool in ipairs(self.tools) do
		if tool.id == self.openId then
			open = tool
		end
	end
	-- a card closed by its tool goes back into it; while the dock turns there is none
	local closing = not open and not self.swing and self.cardAt ~= nil and (self.closingAt ~= nil or (quick == true and self.card.Visible))
	for _, tool in ipairs(self.tools) do
		tool.content.Visible = if closing then tool.id == self.shownId else tool == open
	end
	if not open or (self.swing and not self.swing.card) then
		if closing then
			if not self.closingAt then
				self.closingAt = os.clock()
				self:_run(CLOSE_TIME + 0.05)
			end
		else
			self:_hideCard()
		end
		self.down = dock.y < viewH / 2
		self:_draw(quick == true)
		self:_beside(self.toast, (if standing then dock.h else dock.w) / 2, 14)
		return
	end

	-- the blocks, flowing onto more lines when they don't fit
	local room = viewW - 2 * margin
	if standing then -- its card opens beside it, into the view; a view too narrow for that has it over the dock
		local beside = (if left then viewW - margin - dock.x - dock.w else dock.x - margin) - CARD_GAP
		room = math.max(beside, math.min(room, 420))
	end
	local inner = room - 2 * PAD_X
	local shown: { Block } = {}
	for _, block in ipairs(open.blocks) do
		local visible = block.shown and (block.page == nil or block.page == open.page)
		block.frame.Visible = visible
		if visible then
			table.insert(shown, block)
		end
	end
	local function flow(limit: number): { any }
		local lines: { any } = { { blocks = {}, w = 0, h = 0 } }
		for _, block in ipairs(shown) do
			local blockW = math.min(block.width, inner)
			local line = lines[#lines]
			if #line.blocks > 0 and line.w + BLOCK_GAP + blockW > limit + 0.5 then
				line = { blocks = {}, w = 0, h = 0 }
				table.insert(lines, line)
			end
			line.w += blockW + (if #line.blocks > 0 then BLOCK_GAP else 0)
			line.h = math.max(line.h, LABEL_H + block.body.AbsoluteSize.Y / scale)
			table.insert(line.blocks, block)
		end
		return lines
	end
	local function high(lines: { any }): number
		local height = 0
		for index, line in ipairs(lines) do
			height += line.h + (if index > 1 then LINE_GAP else 0)
		end
		return height
	end

	-- the title row
	local title = open.content:FindFirstChildOfClass("TextLabel") :: TextLabel
	local head = title.TextBounds.X / scale
	if open.pageBox then
		local pagesW = 6
		for _, button in ipairs(open.pageBox:FindFirstChildOfClass("Frame"):GetChildren()) do
			if button:IsA("TextButton") then
				pagesW += button.TextBounds.X / scale + 24
			end
		end
		open.pageBox.Position = UDim2.fromOffset(PAD_X + head + 20, PAD_T)
		open.pageBox.Size = UDim2.fromOffset(pagesW, UI.ROW)
		head += 20 + pagesW
	end
	local linkW, whatW = self.link.TextBounds.X / scale, math.min(self.what.TextBounds.X / scale, 220)
	local side = linkW + 16 + (if whatW > 0 then whatW + 18 else 0)
	local narrow, oneLine = head, 0
	for index, block in ipairs(shown) do
		narrow = math.max(narrow, math.min(block.width, inner))
		oneLine += math.min(block.width, inner) + (if index > 1 then BLOCK_GAP else 0)
	end
	self.cardMost = math.max(CARD_MIN, oneLine, head + 30 + side)
	local lines: { any }
	local width
	if self.cardW > 0 then -- as narrow as a corner made it, but never narrower than its widest block, nor higher than the view
		local fitW = math.max(narrow, math.min(inner, self.cardW))
		local tall = (if standing then viewH else math.max(dock.y, viewH - dock.y - dock.h) - CARD_GAP) - 2 * margin - PAD_T - TITLE_H - PAD_B
		lines = flow(fitW)
		while fitW < inner and high(lines) > tall do
			fitW = math.min(inner, fitW + 10)
			lines = flow(fitW)
		end
		width = fitW
		if not self.sizing then
			width = math.min(inner, math.max(narrow, math.min(fitW, head + 30 + side)))
			for _, line in ipairs(lines) do
				width = math.max(width, line.w)
			end
		end
	else
		lines = flow(inner)
		width = math.max(CARD_MIN, head + 30 + side)
		for _, line in ipairs(lines) do
			width = math.max(width, line.w)
		end
		width = math.min(width, inner)
	end
	local column = self.cardW > 0 and #lines == #shown and #shown > 1 -- one block a line: they reach across the card
	local roomy = head + 30 + side <= width
	self.what.TextTransparency = if roomy then 0 else 1
	self.link.TextTransparency = if roomy then 0 else 1
	self.led.Visible = roomy
	self.link.Size = UDim2.fromOffset(220, UI.ROW) -- right-aligned, so only its right edge matters
	self.link.Position = UDim2.fromOffset(PAD_X + width - 220, PAD_T)
	self.led.Position = UDim2.fromOffset(PAD_X + width - linkW - 16, PAD_T + 11)
	self.what.Size = UDim2.fromOffset(220, UI.ROW)
	self.what.Position = UDim2.fromOffset(PAD_X + width - linkW - 16 - 18 - 220, PAD_T)

	local glide = self.glide and not quick
	self.glide = false
	local y = PAD_T + TITLE_H
	for index, line in ipairs(lines) do
		if index > 1 then
			y += LINE_GAP
		end
		local x = PAD_X
		for _, block in ipairs(line.blocks) do
			local blockW = if column then width else math.min(block.width, inner)
			local blockH = LABEL_H + block.body.AbsoluteSize.Y / scale
			go(block.frame, glide, { Position = UDim2.fromOffset(x, y), Size = UDim2.fromOffset(blockW, blockH) })
			x += blockW + BLOCK_GAP
		end
		y += line.h
	end
	self.note.Visible = self.noteText ~= ""
	if self.note.Visible then
		self.note.Position = UDim2.fromOffset(PAD_X, y + 14)
		self.note.Size = UDim2.fromOffset(width, 0)
		y += 14 + self.note.AbsoluteSize.Y / scale
	end
	local cardWidth, cardHeight = width + 2 * PAD_X, y + PAD_B

	-- up from the dock, unless there is no room there and more below; beside it when it stands, at the open tool
	local upRoom, downRoom = dock.y, viewH - dock.y - dock.h
	local need = math.max(260, cardHeight + CARD_GAP) + (if self.down then 24 else 0) -- once below it stays there a little longer
	self.down = upRoom < need and downRoom > upRoom
	local cardX, cardY, away = self:_cardSpot(open, cardWidth, cardHeight)
	self.cardSize = Vector2.new(cardWidth, cardHeight)
	self.card.Size = UDim2.fromOffset(cardWidth, cardHeight)
	self.fade.Size = UDim2.fromOffset(cardWidth + 2 * FADE_M, cardHeight + 2 * FADE_M)
	if self.closingAt or self:_tileOf(self.shownId) ~= open.tile then
		quick = true -- comes in again
	end
	self.closingAt, self.shownId = nil, open.id
	for _, grip in ipairs(self.grips) do
		grip.button.Position = UDim2.fromOffset(if grip.right then cardWidth else 0, if grip.top then 0 else cardHeight)
	end
	self.cardAt = { x = cardX, y = cardY, away = away }
	if quick then
		self.cardStart = os.clock()
		self:_run(CARD_TIME)
	end
	self.card.Visible, self.fade.Visible = true, true
	self:_draw(quick == true)
	self:_notch(open)
end

-- How far along the dock the middle of a tool is, now.
function Hud:_centre(open: any): number
	local folded, along, last = self:_folded(), 10, nil
	for _, tile in ipairs(self.tiles) do
		along += if last and tile.group ~= last then SPLIT * (1 - folded) else 0
		last = tile.group
		local weight = self:_weight(tile, folded)
		if tile == open.tile then
			return along + SLOT * weight / 2
		end
		along += (SLOT + SLOT_GAP) * weight
	end
	return along
end

-- Where the open tool's card goes by the dock as it is placed now, and the direction it comes from.
function Hud:_cardSpot(open: any, cardWidth: number, cardHeight: number): (number, number, Vector2)
	local viewW, viewH, margin = self.root.Size.X.Offset, self.root.Size.Y.Offset, 4
	local dock: Box = self.placed.box
	local cardX, cardY, away
	if self.side ~= "" then
		local left = self.side == "L"
		cardX = if left then dock.x + dock.w + CARD_GAP else dock.x - CARD_GAP - cardWidth
		cardY = dock.y + self:_centre(open) * self.placed.k - cardHeight / 2
		away = Vector2.new(if left then 1 else -1, 0)
	else
		cardX = dock.x + (dock.w - cardWidth) / 2
		cardY = if self.down then dock.y + dock.h + CARD_GAP else dock.y - CARD_GAP - cardHeight
		away = Vector2.new(0, if self.down then 1 else -1)
	end
	return math.clamp(cardX, margin, math.max(margin, viewW - margin - cardWidth)),
		math.clamp(cardY, margin, math.max(margin, viewH - margin - cardHeight)), away
end

-- The card's notch, at its tool.
function Hud:_notch(open: any)
	local dock: Box, card, size = self.placed.box, self.cardAt, self.cardSize
	local centre = self:_centre(open) * self.placed.k
	if self.side ~= "" then
		local left = self.side == "L"
		local notchX, notchY = if left then 0 else size.X, math.clamp(dock.y + centre - card.y, 24, size.Y - 24)
		self.notch.Position = UDim2.fromOffset(notchX, notchY)
		self.patch.Size = UDim2.fromOffset(3, 17)
		self.patch.Position = UDim2.fromOffset(if left then notchX + 1 else notchX - 1, notchY)
	else
		local notchX, notchY = math.clamp(dock.x + centre - card.x, 24, size.X - 24), if self.down then 0 else size.Y
		self.notch.Position = UDim2.fromOffset(notchX, notchY)
		self.patch.Size = UDim2.fromOffset(17, 3)
		self.patch.Position = UDim2.fromOffset(notchX, if self.down then notchY + 1 else notchY - 1)
	end
end

-- One frame of the dock folding or opening out: the dock and its card move, the card's inside stays as layout() left it.
function Hud:_slide()
	self.placed = self:_place()
	self.dockAt = self.placed.box
	if self.cardAt and self.cardSize and not self.closingAt and self.openId ~= "" then
		for _, tool in ipairs(self.tools) do
			if tool.id == self.openId then
				local x, y, away = self:_cardSpot(tool, self.cardSize.X, self.cardSize.Y)
				self.cardAt = { x = x, y = y, away = away }
				self:_notch(tool)
				break
			end
		end
	end
	self:_draw(false)
end

return Hud
