--!strict
-- Small widget kit: the same colours, sizes, font and icons as the Blender side's HUD (rig_kit/hud.py).

local UI = {}

-- The colours to pick from, the same four as the Blender side's HUD: background, darker wells, buttons, hover, lines,
-- text, softer text, dim text, the accent, text on the accent, the chosen one of several.
UI.THEMES = {
	{ id = "Gray", hex = "1d1e20 131415 323437 424448 404246 f7f7f8 d2d3d6 a0a2a7 f1f1f3 17181a 505257" },
	{ id = "Orchid", hex = "211a28 17121c 382d44 493b58 473a55 f8f1fd dacce5 aa98b8 d19af5 25093a 5a476c" },
	{ id = "Yellow", hex = "201e18 151410 35322a 454135 433f34 fbf8ec ddd8c7 aca590 f0c945 221b03 5b533b" },
	{ id = "Red", hex = "231a1a 181111 3a2b2b 4b3838 493737 fbf1ef dfcdca b49b98 c9665f 1d0504 614544" },
}

local function palette(hex: string): { [string]: Color3 }
	local h = {}
	for code in string.gmatch(hex, "%x+") do
		table.insert(h, Color3.fromHex(code))
	end
	local bg, well, btn, hot, line, text, soft, dim, accent, on, sel = table.unpack(h)
	local named: { { any } } = {
		{ "bg", bg }, { "bar", well }, { "line", line }, { "field", btn:Lerp(bg, 0.35) }, { "fieldLine", line },
		{ "btn", btn }, { "btnLine", hot }, { "btnText", soft }, { "main", accent }, { "mainLine", accent:Lerp(text, 0.25) },
		{ "mainText", on }, { "segOn", sel }, { "segOnLine", sel:Lerp(text, 0.12) }, { "segOnText", text },
		{ "segText", dim }, { "onTrack", accent }, { "onLine", accent:Lerp(text, 0.25) }, { "knob", text },
		{ "text", text }, { "label", soft:Lerp(dim, 0.5) }, { "dim", dim }, { "row", btn:Lerp(hot, 0.5) }, { "sel", sel },
		{ "accent", accent }, { "good", Color3.fromHex("8fd493") }, { "bad", Color3.fromHex("f5978c") },
	}
	-- every name gets a colour of its own, a step of blue apart where two would match: setTheme finds names by colour
	local out, used = {}, {}
	for _, pair in ipairs(named) do
		local c: Color3 = pair[2]
		local r, g, b = math.round(c.R * 255), math.round(c.G * 255), math.round(c.B * 255)
		local step = if b > 127 then -1 else 1
		c = Color3.fromRGB(r, g, b)
		while used[c:ToHex()] do
			b += step
			c = Color3.fromRGB(r, g, b)
		end
		used[c:ToHex()] = true
		out[pair[1]] = c
	end
	return out
end

local function themeOf(id: string): { [string]: Color3 }
	for _, t in ipairs(UI.THEMES) do
		if t.id == id then
			return palette(t.hex)
		end
	end
	return palette(UI.THEMES[1].hex)
end

UI.C = themeOf("Gray")

local PAINTED = { -- class, the colour properties the plugin sets on it
	{ "GuiObject", { "BackgroundColor3" } },
	{ "TextLabel", { "TextColor3" } },
	{ "TextButton", { "TextColor3" } },
	{ "TextBox", { "TextColor3", "PlaceholderColor3" } },
	{ "ImageLabel", { "ImageColor3" } },
	{ "ImageButton", { "ImageColor3" } },
	{ "ScrollingFrame", { "ScrollBarImageColor3" } },
	{ "UIStroke", { "Color" } },
	{ "Path2D", { "Color3" } },
}

-- Switch colours: what is built from now on uses them, and everything already under root changes over.
function UI.setTheme(id: string, root: Instance?)
	local names: { [string]: string } = {}
	for name, color in pairs(UI.C) do
		names[color:ToHex()] = name
	end
	for name, color in pairs(themeOf(id)) do
		UI.C[name] = color
	end
	if not root then
		return
	end
	local all = root:GetDescendants()
	table.insert(all, root)
	for _, inst in ipairs(all) do
		for _, row in ipairs(PAINTED) do
			if inst:IsA(row[1] :: string) and not inst:GetAttribute("Fixed") then
				for _, prop in ipairs(row[2] :: { string }) do
					local name = names[((inst :: any)[prop] :: Color3):ToHex()]
					if name then
						(inst :: any)[prop] = UI.C[name]
					end
				end
			end
		end
	end
end

local C = UI.C
-- Inter, the font Blender's interface uses; Medium here looks as Blender draws its regular on a dark ground
local FONT = Font.new("rbxassetid://12187365364", Enum.FontWeight.Medium)
local SIZE = 14
UI.FONT = FONT
UI.ROW, UI.GAP = 30, 8 -- a widget row and the space under it
UI.TALL = 3 * UI.ROW + 2 * UI.GAP -- what fills a block
UI.layer = nil :: Frame? -- over everything: open menus go here
UI.scale = function(): number -- the HUD's size
	return 1
end

local function corner(parent: Instance, r: number)
	local c = Instance.new("UICorner")
	c.CornerRadius = UDim.new(0, r)
	c.Parent = parent
end
UI.corner = corner

local function stroke(parent: Instance, color: Color3): UIStroke
	local s = Instance.new("UIStroke")
	s.Color = color
	s.ApplyStrokeMode = Enum.ApplyStrokeMode.Border
	s.Parent = parent
	return s
end
UI.stroke = stroke

function UI.list(parent: Instance, gap: number, horizontal: boolean?): UIListLayout
	local l = Instance.new("UIListLayout")
	l.Padding = UDim.new(0, gap)
	l.SortOrder = Enum.SortOrder.LayoutOrder
	l.FillDirection = if horizontal then Enum.FillDirection.Horizontal else Enum.FillDirection.Vertical
	l.Parent = parent
	return l
end

function UI.pad(parent: Instance, x: number, y: number)
	local p = Instance.new("UIPadding")
	p.PaddingLeft, p.PaddingRight = UDim.new(0, x), UDim.new(0, x)
	p.PaddingTop, p.PaddingBottom = UDim.new(0, y), UDim.new(0, y)
	p.Parent = parent
end

local order = 0
local function nextOrder(): number
	order += 1
	return order
end

function UI.frame(parent: Instance, height: number?, color: Color3?): Frame
	local f = Instance.new("Frame")
	f.BackgroundColor3 = color or C.bg
	f.BackgroundTransparency = if color then 0 else 1
	f.BorderSizePixel = 0
	f.Size = if height then UDim2.new(1, 0, 0, height) else UDim2.new(1, 0, 0, 0)
	f.AutomaticSize = if height then Enum.AutomaticSize.None else Enum.AutomaticSize.Y
	f.LayoutOrder = nextOrder()
	f.Parent = parent
	return f
end

function UI.text(parent: Instance, text: string, opts: { size: number?, color: Color3?, wrap: boolean?,
	align: Enum.TextXAlignment?, width: UDim? }?): TextLabel
	local o = opts or {}
	local t = Instance.new("TextLabel")
	t.BackgroundTransparency = 1
	t.Text = text
	t.FontFace = FONT
	t.TextSize = o.size or SIZE
	t.TextColor3 = o.color or C.text
	t.TextXAlignment = o.align or Enum.TextXAlignment.Left
	t.TextWrapped = o.wrap or false
	t.Size = UDim2.new(o.width or UDim.new(1, 0), UDim.new(0, if o.wrap then 0 else UI.ROW))
	t.AutomaticSize = if o.wrap then Enum.AutomaticSize.Y else Enum.AutomaticSize.None
	t.TextTruncate = if o.wrap then Enum.TextTruncate.None else Enum.TextTruncate.AtEnd
	t.LayoutOrder = nextOrder()
	t.Parent = parent
	return t
end

function UI.hint(parent: Instance, text: string): TextLabel
	local t = UI.text(parent, text, { color = C.dim, wrap = true })
	t.LineHeight = 1.25
	return t
end

-- An icon drawn as the Blender side draws it: strokes in a box 24 wide (or `box`), y down, filling parent. A stroke is a list of
-- points, or { circle = { x, y, r } }. Returns a function that recolours it.
export type Stroke = { { number } } | { circle: { number } }
function UI.icon(parent: Instance, strokes: { any }, color: Color3, width: number, box: number?): ((Color3) -> ())
	local k = 1 / (box or 24) -- in parts of the parent, so icons grow with the HUD
	local paths: { any } = {}
	for _, st in ipairs(strokes) do
		local pts = {}
		if st.circle then
			local x, y, r = st.circle[1], st.circle[2], st.circle[3]
			for i = 0, 16 do
				local a = i / 16 * math.pi * 2
				table.insert(pts, { x + r * math.cos(a), y + r * math.sin(a) })
			end
		else
			pts = st
		end
		local points = {}
		for _, p in ipairs(pts) do
			table.insert(points, Path2DControlPoint.new(UDim2.fromScale(p[1] * k, p[2] * k)))
		end
		local path = Instance.new("Path2D")
		path.Thickness = width
		path.Color3 = color
		path:SetControlPoints(points)
		path.Parent = parent
		table.insert(paths, path)
	end
	return function(c: Color3)
		for _, p in ipairs(paths) do
			p.Color3 = c
		end
	end
end

-- Lighter while the mouse is on it. on() says whether it is the chosen one, whose colour stays.
local function hover(b: GuiButton, idle: () -> Color3, hot: () -> Color3)
	b.MouseEnter:Connect(function()
		b.BackgroundColor3 = hot()
	end)
	b.MouseLeave:Connect(function()
		b.BackgroundColor3 = idle()
	end)
end
UI.hover = hover

local function plain(b: TextButton, text: string)
	b.AutoButtonColor = false
	b.Text = text
	b.FontFace = FONT
	b.TextSize = SIZE
	b.TextTruncate = Enum.TextTruncate.AtEnd
	b.LayoutOrder = nextOrder()
end

-- A button. kind "main" is the one in the accent colour: at most one on a card.
function UI.button(parent: Instance, text: string, onClick: () -> (), kind: string?): TextButton
	local b = Instance.new("TextButton")
	plain(b, text)
	local main = kind == "main"
	b.TextColor3 = if main then C.mainText else C.text
	b.BackgroundColor3 = if main then C.main else C.btn
	b.Size = UDim2.new(1, 0, 0, UI.ROW)
	corner(b, 6)
	hover(b, function()
		return if main then C.main else C.btn
	end, function()
		return if main then C.mainLine else C.btnLine
	end)
	b.Parent = parent
	b.Activated:Connect(onClick)
	return b
end

-- Several equal-width children in one row.
function UI.row(parent: Instance, count: number): Frame
	local f = UI.frame(parent, UI.ROW)
	local g = Instance.new("UIGridLayout")
	g.CellPadding = UDim2.fromOffset(UI.GAP, 0)
	g.CellSize = UDim2.new(1 / count, -math.ceil(UI.GAP * (count - 1) / count), 1, 0)
	g.SortOrder = Enum.SortOrder.LayoutOrder
	g.Parent = f
	return f
end

-- "Label value" line; returns the value label.
function UI.pair(parent: Instance, label: string, value: string, labelWidth: number): TextLabel
	local f = UI.frame(parent, UI.ROW)
	UI.text(f, label, { color = C.dim, width = UDim.new(0, labelWidth) })
	local v = UI.text(f, value, { width = UDim.new(1, -labelWidth) })
	v.Position = UDim2.fromOffset(labelWidth, 0)
	return v
end

-- An on/off switch with a label; the whole row clicks. Returns a setter.
function UI.switch(parent: Instance, label: string, value: boolean, onChange: (boolean) -> ()): ((boolean) -> (), GuiObject)
	local f = Instance.new("TextButton")
	plain(f, "")
	f.BackgroundTransparency = 1
	f.Size = UDim2.new(1, 0, 0, UI.ROW)
	f.Parent = parent
	local name = UI.text(f, label, { color = C.btnText, width = UDim.new(1, -40) })
	local track = Instance.new("Frame")
	track.BorderSizePixel = 0
	track.Size = UDim2.fromOffset(32, 18)
	track.Position = UDim2.new(1, -32, 0.5, -9)
	corner(track, 9)
	local ring = stroke(track, C.line)
	local knob = Instance.new("Frame")
	knob.Size = UDim2.fromOffset(12, 12)
	knob.BorderSizePixel = 0
	corner(knob, 6)
	knob.Parent = track
	track.Parent = f
	local on = value
	local function show(v: boolean)
		on = v
		track.BackgroundColor3 = if v then C.onTrack else C.bar
		ring.Color = if v then C.onTrack else C.line
		knob.BackgroundColor3 = if v then C.mainText else C.dim
		knob.Position = UDim2.fromOffset(if v then 17 else 3, 3)
	end
	show(on)
	f.MouseEnter:Connect(function()
		name.TextColor3 = C.text
	end)
	f.MouseLeave:Connect(function()
		name.TextColor3 = C.btnText
	end)
	f.Activated:Connect(function()
		show(not on)
		onChange(on)
	end)
	return show, f
end

-- Segmented choice, each piece as wide as its text needs. Returns a setter.
function UI.segments(parent: Instance, items: { { id: string, label: string } }, value: string,
	onPick: (string) -> ()): (string) -> ()
	local f = UI.frame(parent, UI.ROW, C.bar)
	corner(f, 6)
	UI.pad(f, 3, 3)
	local l = UI.list(f, 0, true)
	l.HorizontalFlex = Enum.UIFlexAlignment.Fill
	local buttons: { [string]: TextButton } = {}
	local now = value
	local function show(id: string)
		now = id
		for key, b in pairs(buttons) do
			b.BackgroundTransparency = if key == id then 0 else 1
			b.TextColor3 = if key == id then C.segOnText else C.segText
		end
	end
	for _, item in ipairs(items) do
		local b = Instance.new("TextButton")
		plain(b, item.label)
		b.TextTruncate = Enum.TextTruncate.None
		b.BackgroundColor3 = C.segOn
		b.AutomaticSize = Enum.AutomaticSize.X
		b.Size = UDim2.new(0, 0, 1, 0)
		UI.pad(b, 10, 0)
		corner(b, 4)
		b.Parent = f
		buttons[item.id] = b
		b.MouseEnter:Connect(function()
			b.TextColor3 = C.segOnText
		end)
		b.MouseLeave:Connect(function()
			b.TextColor3 = if now == item.id then C.segOnText else C.segText
		end)
		b.Activated:Connect(function()
			show(item.id)
			onPick(item.id)
		end)
	end
	show(value)
	return show
end

-- A text field.
function UI.field(parent: Instance, value: string, placeholder: string, height: number?): TextBox
	local t = Instance.new("TextBox")
	t.Text = value
	t.PlaceholderText = placeholder
	t.PlaceholderColor3 = C.dim
	t.ClearTextOnFocus = false
	t.ClipsDescendants = true
	t.FontFace = FONT
	t.TextSize = SIZE
	t.TextColor3 = C.text
	t.TextXAlignment = Enum.TextXAlignment.Left
	t.BackgroundColor3 = C.bar
	t.Size = UDim2.new(1, 0, 0, height or UI.ROW)
	t.LayoutOrder = nextOrder()
	corner(t, 6)
	local s = stroke(t, C.line)
	t.Focused:Connect(function()
		s.Color = C.accent
	end)
	t.FocusLost:Connect(function()
		s.Color = C.line
	end)
	UI.pad(t, 10, if height then 8 else 0)
	t.Parent = parent
	return t
end

local closeMenu: (() -> ())? = nil
function UI.closeMenus()
	if closeMenu then
		closeMenu()
	end
end

-- A drop-down. options() is called each time it opens; its menu floats over the cards. Returns a function that sets
-- the shown text.
function UI.dropdown(parent: Instance, text: string, options: () -> { string }, onPick: (string) -> ()): (string) -> ()
	local b = Instance.new("TextButton")
	plain(b, "")
	b.BackgroundColor3 = C.btn
	b.Size = UDim2.new(1, 0, 0, UI.ROW)
	corner(b, 6)
	hover(b, function()
		return C.btn
	end, function()
		return C.btnLine
	end)
	b.Parent = parent
	local label = UI.text(b, text, { width = UDim.new(1, -40) })
	label.Position = UDim2.fromOffset(12, 0)
	local mark = Instance.new("Frame")
	mark.BackgroundTransparency = 1
	mark.Size = UDim2.fromOffset(12, 12)
	mark.Position = UDim2.new(1, -22, 0.5, -6)
	mark.Parent = b
	UI.icon(mark, { { { 5, 9 }, { 12, 16 }, { 19, 9 } } }, C.dim, 1.6)
	b.Activated:Connect(function()
		local layer = UI.layer
		if closeMenu or not layer then
			UI.closeMenus()
			return
		end
		local list = options()
		if #list == 0 then
			list = { "(none)" }
		end
		local scale = UI.scale()
		local shade = Instance.new("TextButton") -- a click anywhere else closes it
		shade.Text = ""
		shade.AutoButtonColor = false
		shade.BackgroundTransparency = 1
		shade.Size = UDim2.fromScale(1, 1)
		local h = math.min(#list, 8) * 28 + 8
		local at = (b.AbsolutePosition - layer.AbsolutePosition) / scale
		local tall = layer.AbsoluteSize.Y / scale
		local below = at.Y + UI.ROW + 4
		local menu = Instance.new("ScrollingFrame")
		menu.Name = "Menu"
		menu.BackgroundColor3 = C.bar
		menu.BorderSizePixel = 0
		menu.ScrollBarThickness = 4
		menu.ScrollBarImageColor3 = C.dim
		menu.CanvasSize = UDim2.new()
		menu.AutomaticCanvasSize = Enum.AutomaticSize.Y
		menu.Size = UDim2.fromOffset(b.AbsoluteSize.X / scale, h)
		menu.Position = UDim2.fromOffset(at.X, if below + h <= tall - 4 then below else math.max(4, at.Y - 4 - h))
		corner(menu, 6)
		stroke(menu, C.line)
		UI.pad(menu, 4, 4)
		UI.list(menu, 0)
		menu.Parent = shade
		closeMenu = function()
			closeMenu = nil
			shade:Destroy()
		end
		shade.Activated:Connect(UI.closeMenus)
		for _, name in ipairs(list) do
			local o = Instance.new("TextButton")
			plain(o, name)
			o.TextColor3 = C.btnText
			o.TextXAlignment = Enum.TextXAlignment.Left
			o.BackgroundColor3 = C.btnLine
			o.BackgroundTransparency = 1
			o.Size = UDim2.new(1, 0, 0, 28)
			UI.pad(o, 8, 0)
			corner(o, 4)
			o.Parent = menu
			o.MouseEnter:Connect(function()
				o.BackgroundTransparency = 0
			end)
			o.MouseLeave:Connect(function()
				o.BackgroundTransparency = 1
			end)
			o.Activated:Connect(function()
				UI.closeMenus()
				if name ~= "(none)" then
					label.Text = name
					onPick(name)
				end
			end)
		end
		shade.Parent = layer
	end)
	return function(t: string)
		label.Text = t
		UI.closeMenus() -- its names may be another Blender's
	end
end

-- A slider with its value on the right. Returns a setter.
function UI.slider(parent: Instance, label: string, lo: number, hi: number, step: number, value: number,
	format: string, onChange: (number) -> ()): (number) -> ()
	local f = UI.frame(parent, UI.ROW)
	UI.text(f, label, { color = C.dim, width = UDim.new(0, 50) })
	local bar = Instance.new("TextButton")
	bar.Text = ""
	bar.AutoButtonColor = false
	bar.BackgroundTransparency = 1
	bar.Position = UDim2.fromOffset(56, 0)
	bar.Size = UDim2.new(1, -56 - 50, 1, 0)
	bar.Parent = f
	local line = Instance.new("Frame")
	line.BorderSizePixel = 0
	line.BackgroundColor3 = C.bar
	line.AnchorPoint = Vector2.new(0, 0.5)
	line.Position = UDim2.fromScale(0, 0.5)
	line.Size = UDim2.new(1, 0, 0, 6)
	corner(line, 3)
	line.Parent = bar
	local fill = line:Clone()
	fill.BackgroundColor3 = C.accent
	fill.Parent = bar
	local knob = Instance.new("Frame")
	knob.BorderSizePixel = 0
	knob.BackgroundColor3 = C.knob
	knob.AnchorPoint = Vector2.new(0.5, 0.5)
	knob.Size = UDim2.fromOffset(14, 14)
	corner(knob, 7)
	knob.Parent = bar
	local shown = UI.text(f, "", { align = Enum.TextXAlignment.Right, width = UDim.new(0, 46) })
	shown.Position = UDim2.new(1, -46, 0, 0)
	local function show(v: number)
		local a = math.clamp((v - lo) / (hi - lo), 0, 1)
		knob.Position = UDim2.fromScale(a, 0.5)
		fill.Size = UDim2.new(a, 0, 0, 6)
		shown.Text = string.format(format, v)
	end
	show(value)
	local dragging = false
	local function at(x: number)
		local a = math.clamp((x - bar.AbsolutePosition.X) / math.max(bar.AbsoluteSize.X, 1), 0, 1)
		local v = math.clamp(math.round((lo + a * (hi - lo)) / step) * step, lo, hi)
		show(v)
		onChange(v)
	end
	bar.MouseButton1Down:Connect(function(x)
		dragging = true
		at(x)
	end)
	bar.MouseMoved:Connect(function(x)
		if dragging then
			at(x)
		end
	end)
	bar.MouseButton1Up:Connect(function()
		dragging = false
	end)
	bar.MouseLeave:Connect(function()
		dragging = false
	end)
	return show
end

export type PlayerCalls = {
	press: (back: boolean) -> (),
	seek: (number) -> (),
	ends: (last: boolean) -> (),
	loop: (boolean) -> (),
}

local ICON = {
	first = { { { 6, 5 }, { 6, 19 } }, { { 19, 5 }, { 9, 12 }, { 19, 19 }, { 19, 5 } } },
	last = { { { 18, 5 }, { 18, 19 } }, { { 5, 5 }, { 15, 12 }, { 5, 19 }, { 5, 5 } } },
	play = { { { 8, 4 }, { 19, 12 }, { 8, 20 }, { 8, 4 } } },
	back = { { { 16, 4 }, { 5, 12 }, { 16, 20 }, { 16, 4 } } },
	pause = { { { 8, 5 }, { 8, 19 } }, { { 16, 5 }, { 16, 19 } } },
	loop = { { { 17, 3 }, { 21, 7 }, { 17, 11 } }, { { 21, 7 }, { 5, 7 }, { 3, 9 }, { 3, 12 } },
		{ { 7, 21 }, { 3, 17 }, { 7, 13 } }, { { 3, 17 }, { 19, 17 }, { 21, 15 }, { 21, 12 } } },
}

-- The animation player: scrub bar with a mark per keyframe, then first / reverse / play / last / loop, and the time.
-- Returns { set, setKeys, setLoop }.
function UI.player(parent: Instance, loop: boolean, calls: PlayerCalls)
	local bar = Instance.new("TextButton")
	plain(bar, "")
	bar.BackgroundColor3 = C.bar
	bar.Size = UDim2.new(1, 0, 0, UI.ROW)
	bar.ClipsDescendants = true
	corner(bar, 6)
	bar.Parent = parent
	local fill = Instance.new("Frame")
	fill.BorderSizePixel = 0
	fill.BackgroundColor3 = C.sel
	fill.Size = UDim2.fromScale(0, 1)
	corner(fill, 6)
	fill.Parent = bar
	local marks = Instance.new("Frame")
	marks.BackgroundTransparency = 1
	marks.Size = UDim2.fromScale(1, 1)
	marks.ZIndex = 2
	marks.Parent = bar
	local head = Instance.new("Frame")
	head.BorderSizePixel = 0
	head.BackgroundColor3 = C.knob
	head.Size = UDim2.new(0, 2, 1, 0)
	head.ZIndex = 3
	head.Parent = bar

	local row = UI.frame(parent, UI.ROW)
	local function button(x: number, icon: any, onClick: () -> ()): (TextButton, Frame, (Color3) -> ())
		local b = Instance.new("TextButton")
		plain(b, "")
		b.BackgroundColor3 = C.btn
		b.Size = UDim2.fromOffset(34, UI.ROW)
		b.Position = UDim2.fromOffset(x, 0)
		corner(b, 6)
		hover(b, function()
			return C.btn
		end, function()
			return C.btnLine
		end)
		local i = Instance.new("Frame")
		i.BackgroundTransparency = 1
		i.Size = UDim2.fromOffset(16, 16)
		i.Position = UDim2.new(0.5, -8, 0.5, -8)
		i.Parent = b
		local paint = UI.icon(i, icon, C.btnText, 1.6)
		b.Parent = row
		b.Activated:Connect(onClick)
		return b, i, paint
	end
	local function pauseMark(b: TextButton): Frame
		local p = Instance.new("Frame")
		p.BackgroundTransparency = 1
		p.Size = UDim2.fromOffset(16, 16)
		p.Position = UDim2.new(0.5, -8, 0.5, -8)
		p.Visible = false
		p.Parent = b
		UI.icon(p, ICON.pause, C.text, 2.4)
		return p
	end
	button(0, ICON.first, function()
		calls.ends(false)
	end)
	local backBtn, backIcon = button(40, ICON.back, function()
		calls.press(true)
	end)
	local playBtn, playIcon = button(80, ICON.play, function()
		calls.press(false)
	end)
	button(120, ICON.last, function()
		calls.ends(true)
	end)
	local backPause, playPause = pauseMark(backBtn), pauseMark(playBtn)
	local looping = loop
	local loopBtn, paintLoop
	local function showLoop(on: boolean)
		looping = on
		loopBtn.BackgroundColor3 = if on then C.main else C.btn
		paintLoop(if on then C.mainText else C.dim)
	end
	local _
	loopBtn, _, paintLoop = button(160, ICON.loop, function()
		showLoop(not looping)
		calls.loop(looping)
	end)
	loopBtn.MouseLeave:Connect(function()
		showLoop(looping)
	end)
	showLoop(loop)
	local time = UI.text(row, "", { color = C.btnText, align = Enum.TextXAlignment.Right, width = UDim.new(1, -202) })
	time.Position = UDim2.fromOffset(202, 0)

	local length, dragging = 0, false
	local function seekAt(x: number)
		calls.seek(math.clamp((x - bar.AbsolutePosition.X) / math.max(bar.AbsoluteSize.X, 1), 0, 1) * length)
	end
	bar.MouseButton1Down:Connect(function(x)
		dragging = true
		seekAt(x)
	end)
	bar.MouseMoved:Connect(function(x)
		if dragging then
			seekAt(x)
		end
	end)
	bar.MouseButton1Up:Connect(function()
		dragging = false
	end)
	bar.MouseLeave:Connect(function()
		dragging = false
	end)
	return {
		set = function(t: number, len: number, playing: boolean, back: boolean, fps: number)
			length = len
			local a = if len > 0 then math.clamp(t / len, 0, 1) else 0
			fill.Size = UDim2.fromScale(a, 1)
			head.Position = UDim2.new(a, -math.round(a * 2), 0, 0)
			time.Text = string.format("%.2f / %.2fs    frame %d", t, len, math.round(t * fps))
			local forward, reverse = playing and not back, playing and back
			playPause.Visible, playIcon.Visible = forward, not forward
			backPause.Visible, backIcon.Visible = reverse, not reverse
		end,
		setKeys = function(times: { number }, len: number)
			marks:ClearAllChildren()
			if len <= 0 or #times > 200 then -- a baked animation has a key every frame: marks would fill the bar
				return
			end
			for _, t in ipairs(times) do
				local m = Instance.new("Frame") -- a diamond, as keys look in Blender
				m.BorderSizePixel = 0
				m.BackgroundColor3 = C.accent
				m.AnchorPoint = Vector2.new(0.5, 0.5)
				m.Size = UDim2.fromOffset(7, 7)
				m.Rotation = 45
				m.Position = UDim2.new(t / len, if t <= 0 then 6 elseif t >= len then -6 else 0, 0.5, 0)
				m.ZIndex = 2
				m.Parent = marks
			end
		end,
		setLoop = showLoop,
	}
end

-- A list that scrolls, filling a block: cols columns of rows `height` high. Returns the frame to put rows in.
function UI.scroll(parent: Instance, cols: number, height: number?, tall: number?): ScrollingFrame
	local s = Instance.new("ScrollingFrame")
	s.BackgroundTransparency = 1
	s.BorderSizePixel = 0
	s.ScrollBarThickness = 4
	s.ScrollBarImageColor3 = C.dim
	s.CanvasSize = UDim2.new()
	s.AutomaticCanvasSize = Enum.AutomaticSize.Y
	s.ScrollingDirection = Enum.ScrollingDirection.Y
	s.VerticalScrollBarInset = Enum.ScrollBarInset.ScrollBar
	s.Size = UDim2.new(1, 0, 0, tall or UI.TALL)
	s.LayoutOrder = nextOrder()
	local g = Instance.new("UIGridLayout")
	g.CellPadding = UDim2.fromOffset(UI.GAP, if height then 2 else UI.GAP)
	g.CellSize = UDim2.new(1 / cols, -math.ceil(UI.GAP * (cols - 1) / cols), 0, height or UI.ROW)
	g.SortOrder = Enum.SortOrder.LayoutOrder
	g:GetPropertyChangedSignal("AbsoluteContentSize"):Connect(function() -- as tall as its rows, up to a block
		s.Size = UDim2.new(1, 0, 0, math.clamp(g.AbsoluteContentSize.Y / UI.scale(), 0, tall or UI.TALL))
	end)
	g.Parent = s
	s.Parent = parent
	return s
end

-- One row of a list: its name, a note at the right, marked when it is the one picked.
function UI.item(parent: Instance, name: string, note: string, on: boolean, onClick: () -> ()): TextButton
	local b = Instance.new("TextButton")
	plain(b, "")
	b.BackgroundColor3 = if on then C.sel else C.btn
	corner(b, 6)
	hover(b, function()
		return if on then C.sel else C.btn
	end, function()
		return if on then C.sel else C.btnLine
	end)
	b.Parent = parent
	local n = UI.text(b, note, { color = C.dim, align = Enum.TextXAlignment.Right, width = UDim.new(0, 170) })
	n.Position = UDim2.new(1, -182, 0, 0)
	local t = UI.text(b, name, { color = if on then C.text else C.btnText })
	t.Position = UDim2.fromOffset(12, 0)
	local function fit()
		t.Size = UDim2.new(1, -24 - (if note ~= "" then n.TextBounds.X / UI.scale() + 8 else 0), 0, UI.ROW)
	end
	n:GetPropertyChangedSignal("TextBounds"):Connect(fit)
	fit()
	b.Activated:Connect(onClick)
	return b
end

export type Channel = { name: string, depth: number, isBone: boolean }

-- A checklist of the rig's bones / parts. Drag over the rows to switch several at once. onChange runs once a click or
-- drag is done; onCount gets (on, all) to show. Returns a function that fills it.
function UI.boneList(parent: Instance, onCount: (number, number) -> (), onChange: (off: { [string]: boolean }) -> ()
): ({ Channel }, { [string]: boolean }) -> ()
	local tools = UI.row(parent, 2)
	local box = UI.scroll(parent, 2, 21, 2 * UI.ROW + UI.GAP)

	local channels: { Channel } = {}
	local off: { [string]: boolean } = {}
	local shows: { () -> () } = {}
	local paint: boolean? = nil -- what a drag sets the rows to
	local changed = false
	local function count()
		local on = 0
		for _, c in ipairs(channels) do
			on += if off[c.name] then 0 else 1
		end
		onCount(on, #channels)
	end
	local function finish()
		paint = nil
		if changed then
			changed = false
			count()
			onChange(table.clone(off))
		end
	end
	local function all(isOff: boolean)
		for i, c in ipairs(channels) do
			off[c.name] = if isOff then true else nil
			shows[i]()
		end
		changed = true
		finish()
	end
	UI.button(tools, "All on", function()
		all(false)
	end)
	UI.button(tools, "All off", function()
		all(true)
	end)
	box.MouseLeave:Connect(finish)

	return function(list: { Channel }, offNow: { [string]: boolean })
		channels, off, shows = list, table.clone(offNow), {}
		paint, changed = nil, false
		for _, c in ipairs(box:GetChildren()) do
			if c:IsA("GuiObject") then
				c:Destroy()
			end
		end
		for i, c in ipairs(list) do
			local b = Instance.new("TextButton")
			plain(b, "")
			b.BackgroundColor3 = C.btn
			b.BackgroundTransparency = 1
			b.LayoutOrder = i
			corner(b, 4)
			local check = Instance.new("Frame")
			check.BorderSizePixel = 0
			check.Size = UDim2.fromOffset(12, 12)
			check.Position = UDim2.fromOffset(5, 4)
			corner(check, 3)
			local s = stroke(check, C.line)
			check.Parent = b
			local name = UI.text(b, c.name, { width = UDim.new(1, -26) })
			name.Position = UDim2.fromOffset(24, 0)
			name.Size = UDim2.new(1, -26, 0, 21)
			b.Parent = box
			local function show()
				local isOff = off[c.name] == true
				check.BackgroundColor3 = if isOff then C.bar else C.onTrack
				s.Color = if isOff then C.line else C.onTrack
				name.TextColor3 = if isOff then C.dim else C.btnText
			end
			shows[i] = show
			show()
			local function apply()
				if paint ~= nil and (off[c.name] == true) ~= paint then
					off[c.name] = if paint then true else nil
					changed = true
					show()
				end
			end
			b.MouseButton1Down:Connect(function()
				paint = off[c.name] ~= true
				apply()
			end)
			b.MouseEnter:Connect(function()
				b.BackgroundTransparency = 0
				apply()
			end)
			b.MouseLeave:Connect(function()
				b.BackgroundTransparency = 1
			end)
			b.MouseButton1Up:Connect(finish)
		end
		count()
	end
end

-- One dot per theme, in its own colour, with its name; the one in use is ringed.
function UI.themes(parent: Instance, value: string, onPick: (string) -> ())
	local f = UI.frame(parent, 60)
	local rings: { [string]: UIStroke } = {}
	local function show(id: string)
		for key, s in pairs(rings) do
			s.Transparency = if key == id then 0 else 1
		end
	end
	for i, t in ipairs(UI.THEMES) do
		local b = Instance.new("TextButton")
		plain(b, "")
		b.Name = t.id
		b.BackgroundTransparency = 1
		b.Size = UDim2.new(1 / #UI.THEMES, 0, 1, 0)
		b.Position = UDim2.fromScale((i - 1) / #UI.THEMES, 0)
		local ring = Instance.new("Frame")
		ring.BackgroundTransparency = 1
		ring.Size = UDim2.fromOffset(32, 32)
		ring.Position = UDim2.new(0.5, -16, 0, 1)
		corner(ring, 16)
		rings[t.id] = stroke(ring, C.text)
		ring.Parent = b
		local dot = Instance.new("Frame")
		dot:SetAttribute("Fixed", true) -- keeps its colour when the theme changes
		dot.BorderSizePixel = 0
		dot.BackgroundColor3 = if t.id == "Gray" then Color3.fromHex("8f9196") else palette(t.hex).accent
		dot.Size = UDim2.fromOffset(22, 22)
		dot.Position = UDim2.fromOffset(5, 5)
		corner(dot, 11)
		dot.Parent = ring
		local name = UI.text(b, t.id, { color = C.btnText, align = Enum.TextXAlignment.Center })
		name.Position = UDim2.fromOffset(0, 34)
		name.Size = UDim2.new(1, 0, 0, 24)
		b.Parent = f
		b.Activated:Connect(function()
			show(t.id)
			onPick(t.id)
		end)
	end
	show(value)
end

return UI
