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

type Box = { x: number, y: number, w: number, h: number }
type Place = { box: Box, k: number, long: number, turn: number }
type Pose = { turn: number, k: number, x: number, y: number } -- turn: 0 lies, 1 stands; x, y its middle
export type Block = { frame: Frame, body: Frame, title: TextLabel, width: number, page: string?, shown: boolean }

local function holder(parent: Instance, name: string): Frame
	local f = Instance.new("Frame")
	f.Name = name
	f.BackgroundTransparency = 1
	f.BorderSizePixel = 0
	f.Parent = parent
	return f
end

function Hud.new(gui: any, setting: (string, any) -> any, save: (string, any) -> ())
	local self = setmetatable({}, Hud)
	self.save = save
	local at = setting("HudAt", {}) :: any
	self.x, self.y = at.x or setting("HudX", 0) :: number, at.y or setting("HudY", 0) :: number
	self.side = at.side or "" :: string -- "" lying, "L" or "R" standing at that wall
	-- the swing: what is left of the way for turn, k, x, y (of the held spot) and how fast that changes, at the time start
	self.swing = nil :: any
	self.lean = nil :: any -- the side the open tile leaves the dock on: { way (1 up / right, -1 down / left), off, vel, start }
	self.leanNow = false
	self.running = false
	self.placed = nil :: any -- what _place gave the last layout
	self.until_ = 0 -- when everything is still again
	self.cardStart = -1 -- when the card began to slide in
	self.cardAt = nil :: any -- where it belongs, and the direction it comes from
	self.tools = {} :: { any }
	self.openId = "" :: string
	self.down = false
	self.queued = false
	self.dragging = false
	self.noteText, self.noteBad = "", false
	self.onOpen = nil :: ((string) -> ())?
	self.cardW = tonumber(setting("CardW", 0)) or 0 -- how wide a corner made the cards (inside); 0: their own width
	self.sizing = nil :: any -- a corner being held
	self.glide = false -- the next layout moves the blocks smoothly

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
	UI.stroke(self.plate, C.line)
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

	self:_drag(dock)
	self:_drag(face)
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
	local f = Instance.new("Frame")
	f.Name = "Plate"
	f.AnchorPoint = Vector2.new(0.5, 0.5)
	f.Position = UDim2.fromScale(0.5, 0.5)
	f.Size = UDim2.fromScale(1, 1)
	f.BackgroundColor3 = color
	f.BorderSizePixel = 0
	UI.corner(f, corner)
	f.Parent = parent
	return f
end

-- A corner of the card: a small bow along it, seen when the mouse is there; the two right ones are always there, faintly.
function Hud:_grip(right: boolean, top: boolean)
	local g = Instance.new("TextButton")
	g.Name = "Grip"
	g.Text = ""
	g.AutoButtonColor = false
	g.BackgroundTransparency = 1
	g.Size = UDim2.fromOffset(GRIP, GRIP)
	g.AnchorPoint = Vector2.new(if right then 1 else 0, if top then 0 else 1)
	g.ZIndex = 6
	g.Parent = self.card
	local pic = holder(g, "Bow")
	pic.Size = UDim2.fromScale(1, 1)
	local sx, sy, r = if right then 1 else -1, if top then -1 else 1, 7
	local cx, cy = if right then GRIP - 5 - r else 5 + r, if top then 5 + r else GRIP - 5 - r
	local pts = {}
	for i = 0, 6 do
		local a = i / 12 * math.pi
		table.insert(pts, { cx + sx * r * math.cos(a), cy + sy * r * math.sin(a) })
	end
	local paint = UI.icon(pic, { pts }, C.dim, 1.5, GRIP)
	local item = { button = g, right = right, top = top, paint = paint, pic = pic, hot = false }
	local function show()
		local held = self.sizing and self.sizing.grip == item
		pic.Visible = right or item.hot or held
		paint(if item.hot or held then C.accent else C.line)
		for _, p in ipairs(pic:GetChildren()) do
			if p:IsA("Path2D") then
				p.Thickness = if item.hot or held then 2.5 else 1.5
			end
		end
	end
	item.show = show
	show()
	g.MouseEnter:Connect(function()
		item.hot = true
		show()
	end)
	g.MouseLeave:Connect(function()
		item.hot = false
		show()
	end)
	g.InputBegan:Connect(function(input)
		if input.UserInputType == Enum.UserInputType.MouseButton1 then
			self:_size(item, input)
		end
	end)
	table.insert(self.grips, item)
end

-- Hold a corner: the card's width keeps to the mouse. A card in the middle over its dock grows on both sides, so its
-- corner goes half as far as its width.
function Hud:_size(grip: any, input: InputObject)
	local mx = self:_mouse(input.Position)
	local cw = self.card.Size.X.Offset
	local middle = self.side == "" and math.abs(self.fade.Position.X.Offset + FADE_M + cw / 2 - (self.dockAt.x + self.dockAt.w / 2)) < 2
	local d = { grip = grip, was = self.cardW, w = cw - 2 * PAD_X, mx = mx, most = self.cardMost or CARD_MIN,
		way = (if grip.right then 1 else -1) * (if middle then 2 else 1) }
	self.sizing = d
	for _, g in ipairs(self.grips) do
		g.show()
	end
	local sheet = Instance.new("TextButton")
	sheet.Text = ""
	sheet.AutoButtonColor = false
	sheet.BackgroundTransparency = 1
	sheet.Size = UDim2.fromScale(1, 1)
	sheet.ZIndex = 20
	sheet.Parent = self.root
	sheet.InputChanged:Connect(function(moved)
		if moved.UserInputType == Enum.UserInputType.MouseMovement then
			local w = d.w + (self:_mouse(moved.Position) - d.mx) * d.way
			self.cardW = if w >= d.most then 0 else math.max(MIN_W, w) -- out all the way: its own width, for every tool
			self.glide = true
			self:layout()
		end
	end)
	local function stop()
		if sheet.Parent then
			sheet:Destroy()
			self.sizing = nil
			for _, g in ipairs(self.grips) do
				g.show()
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
		for _, t in ipairs(self.tools) do
			local box = t.pageBox
			if (t.hot and handle == self.dock) or (handle == self.face and box and t.id == self.openId
				and input.Position.X >= box.AbsolutePosition.X and input.Position.X <= box.AbsolutePosition.X + box.AbsoluteSize.X) then
				return -- a click on a tool or a page
			end
		end
		local d = self:_grab(self:_mouse(input.Position))
		self.dragging = true -- no names of the tools that pass under the mouse
		local sheet = Instance.new("TextButton")
		sheet.Text = ""
		sheet.AutoButtonColor = false
		sheet.BackgroundTransparency = 1
		sheet.Size = UDim2.fromScale(1, 1)
		sheet.ZIndex = 20
		sheet.Parent = self.root
		sheet.InputChanged:Connect(function(moved)
			if moved.UserInputType == Enum.UserInputType.MouseMovement then
				self:_dragTo(d, self:_mouse(moved.Position))
			end
		end)
		local function stop()
			if sheet.Parent then
				sheet:Destroy()
				self.dragging = false
				self:_settle()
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

function Hud:_mouse(at: Vector3): (number, number)
	local p = (Vector2.new(at.X, at.Y) - self.root.AbsolutePosition) / self:_s()
	return p.X, p.Y
end

-- { edge of the view: how far the mouse is from it }, { edge: how close counts as near }
function Hud:_walls(mx: number, my: number): ({ [string]: number }, { [string]: number })
	local vw, vh = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local nx, ny = math.min(NEAR, vw * 0.2), math.min(NEAR, vh * 0.2)
	return { L = mx, R = vw - mx, T = my, B = vh - my }, { L = nx, R = nx, T = ny, B = ny }
end

-- What a drag remembers: the spot on the dock that is held (none: held by its card), and where it began.
function Hud:_grab(mx: number, my: number): any
	local b: Box = self.dockAt
	local d = { offX = b.x - mx, offY = b.y - my, from = self:_walls(mx, my), left = {} } :: any
	if mx >= b.x and mx <= b.x + b.w and my >= b.y and my <= b.y + b.h then
		local u, v = (mx - b.x) / b.w, (my - b.y) / b.h
		d.along, d.across = if self.side ~= "" then v else u, if self.side ~= "" then u else 1 - v
	end
	return d
end

-- { edge: how far the dock sticks out from the mouse towards it }
function Hud:_held(d: any): { [string]: number }
	local b: Box = self:_place().box
	if not d.along then
		return { L = -d.offX, R = b.w + d.offX, T = -d.offY, B = b.h + d.offY }
	elseif self.side ~= "" then
		return { L = d.across * b.w, R = (1 - d.across) * b.w, T = d.along * b.h, B = (1 - d.along) * b.h }
	end
	return { L = d.along * b.w, R = (1 - d.along) * b.w, T = (1 - d.across) * b.h, B = d.across * b.h }
end

-- Which way the dock goes with the mouse here, and the edge that turned it. An edge turns it when the mouse is near, or
-- when the dock itself is pushed against it. In a corner the clearly nearer edge wins; near none, or with no clear
-- winner, it stays as it is. An edge the drag began beside only counts once the mouse has left it, or goes for it.
function Hud:_sideAt(d: any, mx: number, my: number): (string, string?)
	local vw, vh = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local far, near = self:_walls(mx, my)
	local held = self:_held(d)
	local meant = {} :: { [string]: boolean }
	for e, dist in pairs(far) do
		local pushed = math.min(held[e] - PUSH, REACH * (if e == "L" or e == "R" then vw else vh))
		if dist > math.max(near[e], pushed) then
			d.left[e] = true
		else
			meant[e] = d.left[e] or d.from[e] - dist > 20
		end
	end
	local function wins(e: string, a: string, b: string): boolean
		return meant[e] and (far[a] > near[a] or far[e] + CORNER <= far[a]) and (far[b] > near[b] or far[e] + CORNER <= far[b])
	end
	local past = mx - vw / 2
	local half = if past < 0 then "L" else "R"
	if self.side ~= "" then
		local e = if wins("B", "L", "R") then "B" elseif wins("T", "L", "R") then "T" else nil
		if e then
			return "", e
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
function Hud:_follow(d: any, mx: number, my: number)
	local vw, vh = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local b: Box = self:_place().box
	local x, y = mx + d.offX, my + d.offY
	if d.along then
		local standing = self.side ~= ""
		x = mx - (if standing then d.across else d.along) * b.w
		y = my - (if standing then d.along else 1 - d.across) * b.h
	end
	local e = d.ahead
	if e then
		local gap = if e == "L" then x elseif e == "R" then vw - x - b.w elseif e == "T" then y else vh - y - b.h
		if gap <= REST then
			d.ahead = nil
		elseif e == "L" or e == "R" then
			x = if e == "L" then REST else vw - REST - b.w
		else
			y = if e == "T" then REST else vh - REST - b.h
		end
	end
	self.x, self.y = self:_stored({ x = x, y = y, w = b.w, h = b.h })
end

function Hud:_dragTo(d: any, mx: number, my: number)
	local side, edge = self:_sideAt(d, mx, my)
	local far, near = self:_walls(mx, my)
	if edge then
		if not d.along then
			d.along, d.across = 0.5, 0.5 -- held by the card, which goes elsewhere: the dock comes to the mouse
		end
		d.from, d.left, d.turned = far, {}, far[edge]
		d.ahead = if far[edge] > near[edge] then edge else nil
	elseif d.ahead and far[d.ahead] > d.turned + PUSH then
		d.ahead = nil -- pulled away again: back to the mouse
	elseif side == self.side then
		self:_follow(d, mx, my)
		self:layout()
		return
	end
	local hold = Vector2.new(((d.along or 0.5) - 0.5) * self:_place().long, ((d.across or 0.5) - 0.5) * DOCK_H)
	self:_swing(function()
		self.side = side
		self:_follow(d, mx, my)
	end, hold)
end

-- A place for the dock as it is remembered: from the middle of the edge it belongs to, y up.
function Hud:_stored(b: Box): (number, number)
	local vw, vh = self.root.Size.X.Offset, self.root.Size.Y.Offset
	if self.side ~= "" then
		return (if self.side == "L" then b.x else vw - b.x - b.w) - REST, vh / 2 - b.y - b.h / 2
	end
	return b.x + b.w / 2 - vw / 2, vh - b.y - b.h - REST
end

-- A critically damped spring after t seconds: what is left of the way, and its speed.
local function spring(off: number, vel: number, t: number): (number, number)
	if t >= STILL then
		return 0, 0
	end
	local c, e = vel + SPRING * off, math.exp(-SPRING * math.max(t, 0))
	return (off + c * t) * e, (vel - SPRING * c * t) * e
end

-- From the dock's middle to a spot on it (X along it, Y across it towards its card) when it has turned this far.
local function spotAt(turn: number, k: number, spot: Vector2): (number, number)
	local c, s = math.cos(turn * math.pi / 2), math.sin(turn * math.pi / 2)
	return k * (spot.X * c + spot.Y * s), k * (spot.X * s - spot.Y * c)
end

-- Where the dock belongs.
function Hud:_place(): Place
	local vw, vh = self.root.Size.X.Offset, self.root.Size.Y.Offset
	local edge = 4
	local function within(v: number, size: number, view: number): number
		return math.clamp(v, edge, math.max(edge, view - edge - size))
	end
	local long, group = 20 - SLOT_GAP, nil
	for _, t in ipairs(self.tools) do
		long += SLOT + SLOT_GAP + (if group and t.group ~= group then SPLIT else 0)
		group = t.group
	end
	local standing, left = self.side ~= "", self.side == "L"
	local k = math.clamp(((if standing then vh else vw) - 2 * edge) / long, 0.3, 1)
	local box: Box
	if standing then
		local dw, dh = DOCK_H * k, long * k
		box = { x = within(if left then REST + self.x else vw - REST - self.x - dw, dw, vw),
			y = within(vh / 2 - self.y - dh / 2, dh, vh), w = dw, h = dh }
	else
		local dw, dh = long * k, DOCK_H * k
		box = { x = within(vw / 2 + self.x - dw / 2, dw, vw), y = within(vh - REST - self.y - dh, dh, vh), w = dw, h = dh }
	end
	return { box = box, k = k, long = long, turn = if standing then 1 else 0 }
end

-- The dock as it is drawn now: in its place, or on the way there.
function Hud:_pose(place: Place): Pose
	local b = place.box
	local x, y = b.x + b.w / 2, b.y + b.h / 2
	local sw = self.swing
	local t = if sw then os.clock() - sw.start else STILL
	if t >= STILL then
		return { turn = place.turn, k = place.k, x = x, y = y }
	end
	local turn, k = place.turn + spring(sw.off.turn, sw.vel.turn, t), place.k + spring(sw.off.k, sw.vel.k, t)
	local hx, hy = spotAt(place.turn, place.k, sw.hold)
	local ox, oy = spotAt(turn, k, sw.hold)
	x += hx + spring(sw.off.x, sw.vel.x, t) - ox
	y += hy + spring(sw.off.y, sw.vel.y, t) - oy
	-- no end of it leaves the view on the way
	local c, s = math.abs(math.cos(turn * math.pi / 2)), math.abs(math.sin(turn * math.pi / 2))
	local hw, hh = (c * place.long + s * DOCK_H) * k / 2 + 4, (s * place.long + c * DOCK_H) * k / 2 + 4
	local vw, vh = self.root.Size.X.Offset, self.root.Size.Y.Offset
	x = if vw > 2 * hw then math.clamp(x, hw, vw - hw) else vw / 2
	y = if vh > 2 * hh then math.clamp(y, hh, vh - hh) else vh / 2
	return { turn = turn, k = k, x = x, y = y }
end

-- Run change(), which gives the dock another place, and have it swing there from where it is drawn now. hold: the spot
-- on it that keeps to the mouse, from its middle (along it, across it).
function Hud:_swing(change: () -> (), hold: Vector2)
	local now, sw = os.clock(), self.swing
	local was: Pose = self:_pose(self:_place())
	local vel = { turn = 0, k = 0, x = 0, y = 0 }
	if sw then
		for name in pairs(vel) do
			local _, v = spring(sw.off[name], sw.vel[name], now - sw.start)
			vel[name] = v
		end
	end
	change()
	local to: Place = self:_place()
	local b = to.box
	local px, py = spotAt(was.turn, was.k, hold)
	local qx, qy = spotAt(to.turn, to.k, hold)
	local turned = was.turn ~= to.turn
	local mine = { start = now, hold = hold, vel = vel, card = not turned, off = { turn = was.turn - to.turn, k = was.k - to.k,
		x = was.x + px - (b.x + b.w / 2 + qx), y = was.y + py - (b.y + b.h / 2 + qy) } }
	self.swing = mine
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
			local sw = self.swing
			if sw and not sw.card and os.clock() - sw.start >= SWUNG then
				sw.card = true
				self:layout(true) -- its card slides in
			end
			if sw and os.clock() - sw.start >= STILL then
				self.swing = nil
			end
			if os.clock() >= self.until_ then
				break
			end
			self:_draw(false)
			RunService.Heartbeat:Wait()
		end
		self.running = false
		if self.gui.Parent then
			self:_draw(false)
		end
	end)
end

function Hud:_s(): number
	return self.scale.Scale
end

-- Remember where the dock really is, so dragging past an edge leaves no slack.
function Hud:_settle()
	self.x, self.y = self:_stored(self.dockAt)
	local at = { x = self.x, y = self.y, side = self.side }
	self.saving = at
	task.delay(0.4, function() -- Studio stops for a moment to write a setting: not while the dock still moves
		if self.saving == at then
			self.save("HudAt", at)
		end
	end)
end

function Hud:reset()
	self.x, self.y, self.side = 0, 0, ""
	self.cardW = 0
	self.save("CardW", 0)
	self:setSize(1)
	self:layout()
	self:_settle()
end

function Hud:setSize(k: number)
	self.scale.Scale = k
	self.save("HudSize", k)
	self:queue()
end

-- A tool on the dock. group starts a new group when it differs from the one before. Returns it, to add blocks to.
function Hud:tool(id: string, name: string, icon: any, group: number)
	local tool = { id = id, name = name, icon = icon, group = group, blocks = {} :: { Block }, page = "", pages = nil :: any }
	local b = Instance.new("TextButton")
	b.Name = id
	b.Text = ""
	b.AutoButtonColor = false
	b.BackgroundTransparency = 1
	b.BorderSizePixel = 0
	b.Parent = self.dock
	local plate = self:_plate(b, 10, C.btn)
	plate.BackgroundTransparency = 1
	local pic = holder(b, "Icon")
	pic.AnchorPoint = Vector2.new(0.5, 0.5)
	pic.Position = UDim2.new(0.5, 0, 0.5, -7)
	pic.Size = UDim2.fromOffset(24, 24)
	pic.ZIndex = 2
	local paint = UI.icon(pic, icon, C.btnText, 1.7)
	local big = holder(b, "BigIcon")
	big.AnchorPoint = Vector2.new(0.5, 0.5)
	big.Position = UDim2.new(0.5, 0, 0.5, -7)
	big.Size = UDim2.fromOffset(27, 27)
	big.ZIndex = 2
	big.Visible = false
	UI.icon(big, icon, C.mainText, 2)
	local label = Instance.new("TextLabel") -- its name, always there
	label.Name = "Label"
	label.BackgroundTransparency = 1
	label.FontFace = UI.FONT
	label.TextSize = 11
	label.Text = name
	label.TextColor3 = C.btnText
	label.AnchorPoint = Vector2.new(0.5, 1)
	label.Position = UDim2.new(0.5, 0, 1, -7)
	label.Size = UDim2.new(1, 0, 0, 12)
	label.ZIndex = 2
	label.Parent = b
	local content = holder(self.face, id)
	content.Size = UDim2.fromScale(1, 1)
	content.Visible = false
	local title = UI.text(content, name, { size = 22, width = UDim.new(0, 240) })
	title.Position = UDim2.fromOffset(PAD_X, PAD_T)
	title:GetPropertyChangedSignal("TextBounds"):Connect(function()
		self:queue() -- hidden text measures nothing, so a card is laid out again once it shows
	end)
	local t: any = tool
	t.button, t.plate, t.pic, t.big, t.paint, t.content, t.hot, t.label = b, plate, pic, big, paint, content, false, label
	table.insert(self.tools, t)
	b.MouseEnter:Connect(function()
		t.hot = true
		self:_draw(true)
	end)
	b.MouseLeave:Connect(function()
		t.hot = false
		self:_draw(true)
	end)
	b.Activated:Connect(function()
		self:say("")
		self:open(if self.openId == id then "" else id)
	end)
	return t
end

-- Pages beside the tool's name. onPick(id) is told, e.g. to remember it.
function Hud:pages(t: any, items: { { id: string, label: string } }, value: string, onPick: ((string) -> ())?)
	local box = holder(t.content, "Pages")
	box.AutomaticSize = Enum.AutomaticSize.None
	box.Position = UDim2.fromOffset(PAD_X, PAD_T)
	t.page = value
	t.pageBox = box
	t.showPage = UI.segments(box, items, value, function(id)
		t.page = id
		self:layout()
		if onPick then
			onPick(id)
		end
	end)
end

function Hud:setPage(t: any, id: string)
	t.page = id
	if t.showPage then
		t.showPage(id)
	end
	self:queue()
end

-- A block of the tool's card: title over rows. Returns what to fill and the block (its title, and block:show()).
function Hud:block(t: any, title: string, width: number, page: string?): (Frame, Block)
	local f = holder(t.content, "Block")
	local label = UI.text(f, title, { color = C.dim })
	label.Position = UDim2.fromOffset(0, 0)
	label.Size = UDim2.new(1, 0, 0, 18)
	local body = holder(f, "Body")
	body.Position = UDim2.fromOffset(0, LABEL_H)
	body.Size = UDim2.new(1, 0, 0, 0)
	body.AutomaticSize = Enum.AutomaticSize.Y
	UI.list(body, UI.GAP):GetPropertyChangedSignal("AbsoluteContentSize"):Connect(function()
		self:queue()
	end)
	local block: Block = { frame = f, body = body, title = label, width = width, page = page, shown = true }
	table.insert(t.blocks, block)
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
	self.openId = id
	self.leanNow = true -- the new tile rises on its side at once
	self.tip.Visible = false
	self.toast.Visible = false
	self:layout(true)
	self.save("Tool", id)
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

local function same(a: { [string]: any }, b: { [string]: any }): boolean
	for k, v in pairs(a) do
		if b[k] ~= v then
			return false
		end
	end
	for k in pairs(b) do
		if a[k] == nil then
			return false
		end
	end
	return true
end

local function go(inst: GuiObject, quick: boolean, goal: { [string]: any })
	local old = moving[inst]
	if old then
		local state = old.tween.PlaybackState
		if (state == Enum.PlaybackState.Playing or state == Enum.PlaybackState.Begin) and same(old.goal, goal) then
			return -- already on its way there: a redraw in the meantime leaves it gliding
		end
		old.tween:Cancel() -- or it would go on pulling to where this was meant to be before
		moving[inst] = nil
	end
	if quick then
		local tween = TweenService:Create(inst, QUICK, goal)
		moving[inst] = { tween = tween, goal = goal }
		tween:Play()
	else
		for k, v in pairs(goal) do
			(inst :: any)[k] = v
		end
	end
end

-- The dock's tiles: the open one leaves the dock, the hovered one lifts a little and shows its name. While the dock
-- turns (turn) or the open tile moves over to its other side (lean) they travel round its middle, which is the dock
-- button's top-left corner then; their faces turn, their icons stay upright.
function Hud:_tiles(quick: boolean, turn: number?, lean: number?)
	local at, group = 10, nil
	local tipped = false
	for i, t in ipairs(self.tools) do
		if group and t.group ~= group then
			at += SPLIT
		end
		group = t.group
		local on = t.id == self.openId
		local size, deep = if on then OPEN_W else SLOT, if on then OPEN_H else SLOT_H
		local out = 8 + (if on then RISE elseif t.hot and not self.dragging then 3 else 0)
		local far = DOCK_H - out - deep
		local along = at + (SLOT - size) / 2
		local box: Box
		if turn and lean then
			local x, y = spotAt(turn, 1, Vector2.new(at + SLOT / 2 - self.placed.long / 2, lean * (out + deep / 2 - DOCK_H / 2)))
			box = { x = x - size / 2, y = y - deep / 2, w = size, h = deep }
		elseif self.side ~= "" then
			box = { x = if self.side == "L" then out else far, y = along, w = deep, h = size }
		else
			box = { x = along, y = if self.down then out else far, w = size, h = deep }
		end
		t.plate.Rotation = (turn or 0) * 90
		-- its face fades from one look to the next, so a tool that closes settles back softly
		go(t.plate, quick and not turn, { BackgroundColor3 = if on then C.main else C.btn,
			BackgroundTransparency = if on or (t.hot and not self.dragging) then 0 else 1 })
		t.button.ZIndex = if on then 3 else 2
		t.pic.Visible, t.big.Visible = not on, on
		t.paint(if t.hot and not self.dragging then C.text else C.btnText)
		go(t.label, quick and not turn, { TextColor3 = if on then C.mainText elseif t.hot and not self.dragging then C.text else C.btnText })
		go(t.button, quick and not turn, { Position = UDim2.fromOffset(box.x, box.y), Size = UDim2.fromOffset(box.w, box.h) })
		t.centre = at + SLOT / 2
		at += SLOT + (if i < #self.tools then SLOT_GAP else 0)
	end
	self.tip.Visible = tipped -- the names are on the tiles now
end

-- Put the dock, its tiles and its card where they are right now. quick: the open tool or the hovered one just changed.
function Hud:_draw(quick: boolean)
	local place: Place = self.placed
	if not place then
		return
	end
	local now = os.clock()
	local way = if self.side == "R" or (self.side == "" and self.down) then -1 else 1
	local st = self.lean
	if not st or self.leanNow then
		st = { way = way, off = 0, vel = 0, start = -1 }
		self.lean, self.leanNow = st, false
	elseif st.way ~= way then
		local off, vel = spring(st.off, st.vel, now - st.start)
		st = { way = way, off = off + st.way - way, vel = vel, start = now }
		self.lean = st
		self.cardStart = now -- its card comes in again on the other side
		self:_run(STILL)
	end
	local lean = way + spring(st.off, st.vel, now - st.start)
	local pose: Pose = self:_pose(place)
	local b = place.box
	local still = lean == way and (not self.swing or now - self.swing.start >= STILL)
	local k = if still then place.k else pose.k
	self.dockScale.Scale = k
	if still then
		self.plate.Rotation = 0
		self.plate.Position, self.plate.Size = UDim2.fromScale(0.5, 0.5), UDim2.fromScale(1, 1)
		self.dock.Size = UDim2.fromOffset(b.w / k, b.h / k)
		self.dock.Position = UDim2.fromOffset(b.x, b.y)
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
			local c = math.clamp((now - self.closingAt) / CLOSE_TIME, 0, 1)
			local e = c * c * (3 - 2 * c) -- starts and ends softly
			left, gone = 8 * e, e
			if c >= 1 then
				self:_hideCard()
				return
			end
		else -- coming out of it, slowing softly to a stop
			local e = 1 - (1 - math.clamp((now - self.cardStart) / CARD_TIME, 0, 1)) ^ 4
			left, gone = 14 * (1 - e), 1 - e
		end
		self.fade.GroupTransparency = gone
		self.fade.Position = UDim2.fromOffset(card.x - card.away.X * left + pose.x - b.x - b.w / 2 - FADE_M,
			card.y - card.away.Y * left + pose.y - b.y - b.h / 2 - FADE_M)
	end
end

function Hud:_hideCard()
	self.closingAt = nil
	self.fade.Visible, self.card.Visible = false, false
	self.cardAt = nil
	for _, t in ipairs(self.tools) do
		t.content.Visible = t.id == self.openId and self.openId ~= ""
	end
end

-- Put something small where cards open from the dock, this far along it.
function Hud:_beside(inst: GuiObject, along: number, gap: number)
	local b: Box = self.dockAt
	if self.side ~= "" then
		local left = self.side == "L"
		inst.AnchorPoint = Vector2.new(if left then 0 else 1, 0.5)
		inst.Position = UDim2.fromOffset(if left then b.x + b.w + gap else b.x - gap, b.y + along)
	else
		inst.AnchorPoint = Vector2.new(0.5, if self.down then 0 else 1)
		inst.Position = UDim2.fromOffset(b.x + along, if self.down then b.y + b.h + gap else b.y - gap)
	end
end

-- Put everything in its place. quick: the open tool just changed, so its tile and card slide in.
function Hud:layout(quick: boolean?)
	local s = self:_s()
	local vw, vh = self.gui.AbsoluteSize.X / s, self.gui.AbsoluteSize.Y / s
	if vw < 50 or vh < 50 then
		return
	end
	self.root.Size = UDim2.fromOffset(vw, vh)
	local edge = 4
	local function within(v: number, size: number, view: number): number
		return math.clamp(v, edge, math.max(edge, view - edge - size))
	end

	local place: Place = self:_place()
	self.placed = place
	local dock: Box, k = place.box, place.k
	local standing, left = self.side ~= "", self.side == "L"
	self.dockAt = dock

	local open: any = nil
	for _, t in ipairs(self.tools) do
		if t.id == self.openId then
			open = t
		end
	end
	-- a card closed by its tool goes back into it; while the dock turns there is none
	local closing = not open and not self.swing and self.cardAt ~= nil and (self.closingAt ~= nil or (quick == true and self.card.Visible))
	for _, t in ipairs(self.tools) do
		t.content.Visible = if closing then t.id == self.shownId else t == open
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
		self.down = dock.y < vh / 2
		self:_draw(quick == true)
		self:_beside(self.toast, (if standing then dock.h else dock.w) / 2, 14)
		return
	end

	-- the blocks, flowing onto more lines when they don't fit
	local room = vw - 2 * edge
	if standing then -- its card opens beside it, into the view; a view too narrow for that has it over the dock
		local beside = (if left then vw - edge - dock.x - dock.w else dock.x - edge) - CARD_GAP
		room = math.max(beside, math.min(room, 420))
	end
	local inner = room - 2 * PAD_X
	local shown: { Block } = {}
	for _, b in ipairs(open.blocks) do
		local on = b.shown and (b.page == nil or b.page == open.page)
		b.frame.Visible = on
		if on then
			table.insert(shown, b)
		end
	end
	local function flow(limit: number): { any }
		local out: { any } = { { blocks = {}, w = 0, h = 0 } }
		for _, b in ipairs(shown) do
			local w = math.min(b.width, inner)
			local line = out[#out]
			if #line.blocks > 0 and line.w + BLOCK_GAP + w > limit + 0.5 then
				line = { blocks = {}, w = 0, h = 0 }
				table.insert(out, line)
			end
			line.w += w + (if #line.blocks > 0 then BLOCK_GAP else 0)
			line.h = math.max(line.h, LABEL_H + b.body.AbsoluteSize.Y / s)
			table.insert(line.blocks, b)
		end
		return out
	end
	local function high(ls: { any }): number
		local h = 0
		for i, line in ipairs(ls) do
			h += line.h + (if i > 1 then LINE_GAP else 0)
		end
		return h
	end

	-- the title row
	local title = open.content:FindFirstChildOfClass("TextLabel") :: TextLabel
	local head = title.TextBounds.X / s
	if open.pageBox then
		local pw = 6
		for _, b in ipairs(open.pageBox:FindFirstChildOfClass("Frame"):GetChildren()) do
			if b:IsA("TextButton") then
				pw += b.TextBounds.X / s + 24
			end
		end
		open.pageBox.Position = UDim2.fromOffset(PAD_X + head + 20, PAD_T)
		open.pageBox.Size = UDim2.fromOffset(pw, UI.ROW)
		head += 20 + pw
	end
	local linkW, whatW = self.link.TextBounds.X / s, math.min(self.what.TextBounds.X / s, 220)
	local side = linkW + 16 + (if whatW > 0 then whatW + 18 else 0)
	local narrow, oneLine = head, 0
	for i, b in ipairs(shown) do
		narrow = math.max(narrow, math.min(b.width, inner))
		oneLine += math.min(b.width, inner) + (if i > 1 then BLOCK_GAP else 0)
	end
	self.cardMost = math.max(CARD_MIN, oneLine, head + 30 + side)
	local lines: { any }
	local w
	if self.cardW > 0 then -- as narrow as a corner made it, but never narrower than its widest block, nor higher than the view
		local fit = math.max(narrow, math.min(inner, self.cardW))
		local tall = (if standing then vh else math.max(dock.y, vh - dock.y - dock.h) - CARD_GAP) - 2 * edge - PAD_T - TITLE_H - PAD_B
		lines = flow(fit)
		while fit < inner and high(lines) > tall do
			fit = math.min(inner, fit + 10)
			lines = flow(fit)
		end
		w = fit
		if not self.sizing then
			w = math.min(inner, math.max(narrow, math.min(fit, head + 30 + side)))
			for _, line in ipairs(lines) do
				w = math.max(w, line.w)
			end
		end
	else
		lines = flow(inner)
		w = math.max(CARD_MIN, head + 30 + side)
		for _, line in ipairs(lines) do
			w = math.max(w, line.w)
		end
		w = math.min(w, inner)
	end
	local column = self.cardW > 0 and #lines == #shown and #shown > 1 -- one block a line: they reach across the card
	local roomy = head + 30 + side <= w
	self.what.TextTransparency = if roomy then 0 else 1
	self.link.TextTransparency = if roomy then 0 else 1
	self.led.Visible = roomy
	self.link.Size = UDim2.fromOffset(220, UI.ROW) -- right-aligned, so only its right edge matters
	self.link.Position = UDim2.fromOffset(PAD_X + w - 220, PAD_T)
	self.led.Position = UDim2.fromOffset(PAD_X + w - linkW - 16, PAD_T + 11)
	self.what.Size = UDim2.fromOffset(220, UI.ROW)
	self.what.Position = UDim2.fromOffset(PAD_X + w - linkW - 16 - 18 - 220, PAD_T)

	local glide = self.glide and not quick
	self.glide = false
	local y = PAD_T + TITLE_H
	for i, line in ipairs(lines) do
		if i > 1 then
			y += LINE_GAP
		end
		local x = PAD_X
		for _, b in ipairs(line.blocks) do
			local bw = if column then w else math.min(b.width, inner)
			local h = LABEL_H + b.body.AbsoluteSize.Y / s
			go(b.frame, glide, { Position = UDim2.fromOffset(x, y), Size = UDim2.fromOffset(bw, h) })
			x += bw + BLOCK_GAP
		end
		y += line.h
	end
	self.note.Visible = self.noteText ~= ""
	if self.note.Visible then
		self.note.Position = UDim2.fromOffset(PAD_X, y + 14)
		self.note.Size = UDim2.fromOffset(w, 0)
		y += 14 + self.note.AbsoluteSize.Y / s
	end
	local cw, ch = w + 2 * PAD_X, y + PAD_B

	-- up from the dock, unless there is no room there and more below; beside it when it stands, at the open tool
	local upRoom, downRoom = dock.y, vh - dock.y - dock.h
	local need = math.max(260, ch + CARD_GAP) + (if self.down then 24 else 0) -- once below it stays there a little longer
	self.down = upRoom < need and downRoom > upRoom
	local centre, last = 10 + SLOT / 2, nil -- how far along the dock the open tool is
	for _, t in ipairs(self.tools) do
		centre += if last and t.group ~= last then SPLIT else 0
		last = t.group
		if t == open then
			break
		end
		centre += SLOT + SLOT_GAP
	end
	local x0, y0, away
	if standing then
		x0 = if left then dock.x + dock.w + CARD_GAP else dock.x - CARD_GAP - cw
		y0 = dock.y + centre * k - ch / 2
		away = Vector2.new(if left then 1 else -1, 0)
	else
		x0 = dock.x + (dock.w - cw) / 2
		y0 = if self.down then dock.y + dock.h + CARD_GAP else dock.y - CARD_GAP - ch
		away = Vector2.new(0, if self.down then 1 else -1)
	end
	x0, y0 = within(x0, cw, vw), within(y0, ch, vh)
	self.card.Size = UDim2.fromOffset(cw, ch)
	self.fade.Size = UDim2.fromOffset(cw + 2 * FADE_M, ch + 2 * FADE_M)
	if self.closingAt or self.shownId ~= open.id then
		quick = true -- comes in again
	end
	self.closingAt, self.shownId = nil, open.id
	for _, g in ipairs(self.grips) do
		g.button.Position = UDim2.fromOffset(if g.right then cw else 0, if g.top then 0 else ch)
	end
	self.cardAt = { x = x0, y = y0, away = away }
	if quick then
		self.cardStart = os.clock()
		self:_run(CARD_TIME)
	end
	self.card.Visible, self.fade.Visible = true, true
	self:_draw(quick == true)
	if standing then
		local nx, ny = if left then 0 else cw, math.clamp(dock.y + centre * k - y0, 24, ch - 24)
		self.notch.Position = UDim2.fromOffset(nx, ny)
		self.patch.Size = UDim2.fromOffset(3, 17)
		self.patch.Position = UDim2.fromOffset(if left then nx + 1 else nx - 1, ny)
	else
		local nx, ny = math.clamp(dock.x + centre * k - x0, 24, cw - 24), if self.down then 0 else ch
		self.notch.Position = UDim2.fromOffset(nx, ny)
		self.patch.Size = UDim2.fromOffset(17, 3)
		self.patch.Position = UDim2.fromOffset(nx, if self.down then ny + 1 else ny - 1)
	end
end

return Hud
