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
	local colors = {}
	for code in string.gmatch(hex, "%x+") do
		table.insert(colors, Color3.fromHex(code))
	end
	local bg, well, btn, hot, line, text, soft, dim, accent, on, sel = table.unpack(colors)
	local named: { { any } } = {
		{ "bg", bg }, { "bar", well }, { "line", line }, { "field", btn:Lerp(bg, 0.35) }, { "fieldLine", line },
		{ "btn", btn }, { "btnLine", hot }, { "btnText", soft }, { "main", accent }, { "mainLine", accent:Lerp(text, 0.25) },
		{ "mainText", on }, { "segOn", sel }, { "segOnLine", sel:Lerp(text, 0.12) }, { "segOnText", text },
		{ "segText", dim }, { "onTrack", accent }, { "onLine", accent:Lerp(text, 0.25) }, { "knob", text },
		{ "text", text }, { "label", soft:Lerp(dim, 0.5) }, { "dim", dim }, { "row", btn:Lerp(hot, 0.5) }, { "sel", sel },
		{ "accent", accent }, { "good", Color3.fromHex("8fd493") }, { "bad", Color3.fromHex("f5978c") },
	}
	-- every name gets a colour of its own, a step of blue apart where two would match: setTheme finds names by colour
	local byName, used = {}, {}
	for _, pair in ipairs(named) do
		local color: Color3 = pair[2]
		local red, green, blue = math.round(color.R * 255), math.round(color.G * 255), math.round(color.B * 255)
		local step = if blue > 127 then -1 else 1
		color = Color3.fromRGB(red, green, blue)
		while used[color:ToHex()] do
			blue += step
			color = Color3.fromRGB(red, green, blue)
		end
		used[color:ToHex()] = true
		byName[pair[1]] = color
	end
	return byName
end

local function themeOf(id: string): { [string]: Color3 }
	for _, theme in ipairs(UI.THEMES) do
		if theme.id == id then
			return palette(theme.hex)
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

local function corner(parent: Instance, radius: number)
	local uiCorner = Instance.new("UICorner")
	uiCorner.CornerRadius = UDim.new(0, radius)
	uiCorner.Parent = parent
end
UI.corner = corner

local function stroke(parent: Instance, color: Color3): UIStroke
	local uiStroke = Instance.new("UIStroke")
	uiStroke.Color = color
	uiStroke.ApplyStrokeMode = Enum.ApplyStrokeMode.Border
	uiStroke.Parent = parent
	return uiStroke
end
UI.stroke = stroke

function UI.list(parent: Instance, gap: number, horizontal: boolean?): UIListLayout
	local layout = Instance.new("UIListLayout")
	layout.Padding = UDim.new(0, gap)
	layout.SortOrder = Enum.SortOrder.LayoutOrder
	layout.FillDirection = if horizontal then Enum.FillDirection.Horizontal else Enum.FillDirection.Vertical
	layout.Parent = parent
	return layout
end

function UI.pad(parent: Instance, x: number, y: number)
	local padding = Instance.new("UIPadding")
	padding.PaddingLeft, padding.PaddingRight = UDim.new(0, x), UDim.new(0, x)
	padding.PaddingTop, padding.PaddingBottom = UDim.new(0, y), UDim.new(0, y)
	padding.Parent = parent
end

local order = 0
local function nextOrder(): number
	order += 1
	return order
end

function UI.frame(parent: Instance, height: number?, color: Color3?): Frame
	local frame = Instance.new("Frame")
	frame.BackgroundColor3 = color or C.bg
	frame.BackgroundTransparency = if color then 0 else 1
	frame.BorderSizePixel = 0
	frame.Size = if height then UDim2.new(1, 0, 0, height) else UDim2.new(1, 0, 0, 0)
	frame.AutomaticSize = if height then Enum.AutomaticSize.None else Enum.AutomaticSize.Y
	frame.LayoutOrder = nextOrder()
	frame.Parent = parent
	return frame
end

function UI.text(parent: Instance, text: string, opts: { size: number?, color: Color3?, wrap: boolean?,
	align: Enum.TextXAlignment?, width: UDim? }?): TextLabel
	local options = opts or {}
	local label = Instance.new("TextLabel")
	label.BackgroundTransparency = 1
	label.Text = text
	label.FontFace = FONT
	label.TextSize = options.size or SIZE
	label.TextColor3 = options.color or C.text
	label.TextXAlignment = options.align or Enum.TextXAlignment.Left
	label.TextWrapped = options.wrap or false
	label.Size = UDim2.new(options.width or UDim.new(1, 0), UDim.new(0, if options.wrap then 0 else UI.ROW))
	label.AutomaticSize = if options.wrap then Enum.AutomaticSize.Y else Enum.AutomaticSize.None
	label.TextTruncate = if options.wrap then Enum.TextTruncate.None else Enum.TextTruncate.AtEnd
	label.LayoutOrder = nextOrder()
	label.Parent = parent
	return label
end

function UI.hint(parent: Instance, text: string): TextLabel
	local label = UI.text(parent, text, { color = C.dim, wrap = true })
	label.LineHeight = 1.25
	return label
end

-- An icon drawn as the Blender side draws it: strokes in a box 24 wide (or `box`), y down, filling parent. A stroke is a list of
-- points, or { circle = { x, y, r } }. Returns a function that recolours it.
export type Stroke = { { number } } | { circle: { number } }
function UI.icon(parent: Instance, strokes: { any }, color: Color3, width: number, box: number?): ((Color3) -> ())
	local scale = 1 / (box or 24) -- in parts of the parent, so icons grow with the HUD
	local paths: { any } = {}
	for _, entry in ipairs(strokes) do
		local shape = {}
		if entry.circle then
			local circleX, circleY, radius = entry.circle[1], entry.circle[2], entry.circle[3]
			for i = 0, 16 do
				local angle = i / 16 * math.pi * 2
				table.insert(shape, { circleX + radius * math.cos(angle), circleY + radius * math.sin(angle) })
			end
		else
			shape = entry
		end
		local points = {}
		for _, point in ipairs(shape) do
			table.insert(points, Path2DControlPoint.new(UDim2.fromScale(point[1] * scale, point[2] * scale)))
		end
		local path = Instance.new("Path2D")
		path.Thickness = width
		path.Color3 = color
		path:SetControlPoints(points)
		path.Parent = parent
		table.insert(paths, path)
	end
	return function(newColor: Color3)
		for _, point in ipairs(paths) do
			point.Color3 = newColor
		end
	end
end

-- Lighter while the mouse is on it. on() says whether it is the chosen one, whose colour stays.
local function hover(button: GuiButton, idle: () -> Color3, hot: () -> Color3)
	button.MouseEnter:Connect(function()
		button.BackgroundColor3 = hot()
	end)
	button.MouseLeave:Connect(function()
		button.BackgroundColor3 = idle()
	end)
end
UI.hover = hover

local function plain(button: TextButton, text: string)
	button.AutoButtonColor = false
	button.Text = text
	button.FontFace = FONT
	button.TextSize = SIZE
	button.TextTruncate = Enum.TextTruncate.AtEnd
	button.LayoutOrder = nextOrder()
end

-- A button. kind "main" is the one in the accent colour: at most one on a card.
function UI.button(parent: Instance, text: string, onClick: () -> (), kind: string?): TextButton
	local button = Instance.new("TextButton")
	plain(button, text)
	local main = kind == "main"
	button.TextColor3 = if main then C.mainText else C.text
	button.BackgroundColor3 = if main then C.main else C.btn
	button.Size = UDim2.new(1, 0, 0, UI.ROW)
	corner(button, 6)
	hover(button, function()
		return if main then C.main else C.btn
	end, function()
		return if main then C.mainLine else C.btnLine
	end)
	button.Parent = parent
	button.Activated:Connect(onClick)
	return button
end

-- A button that can't be pressed now stays where it is, faint.
function UI.enable(button: TextButton, on: boolean)
	button.Interactable = on
	button.TextTransparency = if on then 0 else 0.6
	button.BackgroundTransparency = if on then 0 else 0.5
end

-- Several equal-width children in one row.
function UI.row(parent: Instance, count: number): Frame
	local frame = UI.frame(parent, UI.ROW)
	local grid = Instance.new("UIGridLayout")
	grid.CellPadding = UDim2.fromOffset(UI.GAP, 0)
	grid.CellSize = UDim2.new(1 / count, -math.ceil(UI.GAP * (count - 1) / count), 1, 0)
	grid.SortOrder = Enum.SortOrder.LayoutOrder
	grid.Parent = frame
	return frame
end

-- "Label value" line; returns the value label.
function UI.pair(parent: Instance, label: string, value: string, labelWidth: number): TextLabel
	local frame = UI.frame(parent, UI.ROW)
	UI.text(frame, label, { color = C.dim, width = UDim.new(0, labelWidth) })
	local valueLabel = UI.text(frame, value, { width = UDim.new(1, -labelWidth) })
	valueLabel.Position = UDim2.fromOffset(labelWidth, 0)
	return valueLabel
end

-- An on/off switch with a label; the whole row clicks. Returns a setter.
function UI.switch(parent: Instance, label: string, value: boolean, onChange: (boolean) -> ()): ((boolean) -> (), GuiObject)
	local row = Instance.new("TextButton")
	plain(row, "")
	row.BackgroundTransparency = 1
	row.Size = UDim2.new(1, 0, 0, UI.ROW)
	row.Parent = parent
	local name = UI.text(row, label, { color = C.btnText, width = UDim.new(1, -40) })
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
	track.Parent = row
	local on = value
	local function show(state: boolean)
		on = state
		track.BackgroundColor3 = if state then C.onTrack else C.bar
		ring.Color = if state then C.onTrack else C.line
		knob.BackgroundColor3 = if state then C.mainText else C.dim
		knob.Position = UDim2.fromOffset(if state then 17 else 3, 3)
	end
	show(on)
	row.MouseEnter:Connect(function()
		name.TextColor3 = C.text
	end)
	row.MouseLeave:Connect(function()
		name.TextColor3 = C.btnText
	end)
	row.Activated:Connect(function()
		show(not on)
		onChange(on)
	end)
	return show, row
end

-- Segmented choice, each piece as wide as its text needs. Returns a setter.
function UI.segments(parent: Instance, items: { { id: string, label: string } }, value: string,
	onPick: (string) -> ()): (string) -> ()
	local frame = UI.frame(parent, UI.ROW, C.bar)
	corner(frame, 6)
	UI.pad(frame, 3, 3)
	local layout = UI.list(frame, 0, true)
	layout.HorizontalFlex = Enum.UIFlexAlignment.Fill
	local buttons: { [string]: TextButton } = {}
	local chosen = value
	local function show(id: string)
		chosen = id
		for key, button in pairs(buttons) do
			button.BackgroundTransparency = if key == id then 0 else 1
			button.TextColor3 = if key == id then C.segOnText else C.segText
		end
	end
	for _, item in ipairs(items) do
		local button = Instance.new("TextButton")
		plain(button, item.label)
		button.TextTruncate = Enum.TextTruncate.None
		button.BackgroundColor3 = C.segOn
		button.AutomaticSize = Enum.AutomaticSize.X
		button.Size = UDim2.new(0, 0, 1, 0)
		UI.pad(button, 10, 0)
		corner(button, 4)
		button.Parent = frame
		buttons[item.id] = button
		button.MouseEnter:Connect(function()
			button.TextColor3 = C.segOnText
		end)
		button.MouseLeave:Connect(function()
			button.TextColor3 = if chosen == item.id then C.segOnText else C.segText
		end)
		button.Activated:Connect(function()
			show(item.id)
			onPick(item.id)
		end)
	end
	show(value)
	return show
end

-- A text field.
function UI.field(parent: Instance, value: string, placeholder: string, height: number?): TextBox
	local box = Instance.new("TextBox")
	box.Text = value
	box.PlaceholderText = placeholder
	box.PlaceholderColor3 = C.dim
	box.ClearTextOnFocus = false
	box.ClipsDescendants = true
	box.FontFace = FONT
	box.TextSize = SIZE
	box.TextColor3 = C.text
	box.TextXAlignment = Enum.TextXAlignment.Left
	box.BackgroundColor3 = C.bar
	box.Size = UDim2.new(1, 0, 0, height or UI.ROW)
	box.LayoutOrder = nextOrder()
	corner(box, 6)
	local border = stroke(box, C.line)
	box.Focused:Connect(function()
		border.Color = C.accent
	end)
	box.FocusLost:Connect(function()
		border.Color = C.line
	end)
	UI.pad(box, 10, if height then 8 else 0)
	box.Parent = parent
	return box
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
	local button = Instance.new("TextButton")
	plain(button, "")
	button.BackgroundColor3 = C.btn
	button.Size = UDim2.new(1, 0, 0, UI.ROW)
	corner(button, 6)
	hover(button, function()
		return C.btn
	end, function()
		return C.btnLine
	end)
	button.Parent = parent
	local label = UI.text(button, text, { width = UDim.new(1, -40) })
	label.Position = UDim2.fromOffset(12, 0)
	local mark = Instance.new("Frame")
	mark.BackgroundTransparency = 1
	mark.Size = UDim2.fromOffset(12, 12)
	mark.Position = UDim2.new(1, -22, 0.5, -6)
	mark.Parent = button
	UI.icon(mark, { { { 5, 9 }, { 12, 16 }, { 19, 9 } } }, C.dim, 1.6)
	button.Activated:Connect(function()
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
		local menuHeight = math.min(#list, 8) * 28 + 8
		local position = (button.AbsolutePosition - layer.AbsolutePosition) / scale
		local tall = layer.AbsoluteSize.Y / scale
		local below = position.Y + UI.ROW + 4
		local menu = Instance.new("ScrollingFrame")
		menu.Name = "Menu"
		menu.BackgroundColor3 = C.bar
		menu.BorderSizePixel = 0
		menu.ScrollBarThickness = 4
		menu.ScrollBarImageColor3 = C.dim
		menu.CanvasSize = UDim2.new()
		menu.AutomaticCanvasSize = Enum.AutomaticSize.Y
		menu.Size = UDim2.fromOffset(button.AbsoluteSize.X / scale, menuHeight)
		menu.Position = UDim2.fromOffset(position.X, if below + menuHeight <= tall - 4 then below else math.max(4, position.Y - 4 - menuHeight))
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
			local option = Instance.new("TextButton")
			plain(option, name)
			option.TextColor3 = C.btnText
			option.TextXAlignment = Enum.TextXAlignment.Left
			option.BackgroundColor3 = C.btnLine
			option.BackgroundTransparency = 1
			option.Size = UDim2.new(1, 0, 0, 28)
			UI.pad(option, 8, 0)
			corner(option, 4)
			option.Parent = menu
			option.MouseEnter:Connect(function()
				option.BackgroundTransparency = 0
			end)
			option.MouseLeave:Connect(function()
				option.BackgroundTransparency = 1
			end)
			option.Activated:Connect(function()
				UI.closeMenus()
				if name ~= "(none)" then
					label.Text = name
					onPick(name)
				end
			end)
		end
		shade.Parent = layer
	end)
	return function(shownText: string)
		label.Text = shownText
		UI.closeMenus() -- its names may be another Blender's
	end
end

-- A slider with its value on the right. onDone runs once the drag is over; labelWidth is for longer names. Returns a setter.
function UI.slider(parent: Instance, label: string, low: number, high: number, step: number, value: number,
	format: string, onChange: (number) -> (), onDone: (() -> ())?, labelWidth: number?): (number) -> ()
	local f, named = UI.frame(parent, UI.ROW), labelWidth or 50
	UI.text(f, label, { color = C.dim, width = UDim.new(0, named) })
	local bar = Instance.new("TextButton")
	bar.Text = ""
	bar.AutoButtonColor = false
	bar.BackgroundTransparency = 1
	bar.Position = UDim2.fromOffset(named + 6, 0)
	bar.Size = UDim2.new(1, -(named + 6) - 50, 1, 0)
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
	local function show(current: number)
		local progress = math.clamp((current - low) / (high - low), 0, 1)
		knob.Position = UDim2.fromScale(progress, 0.5)
		fill.Size = UDim2.new(progress, 0, 0, 6)
		shown.Text = string.format(format, current)
	end
	show(value)
	-- A sheet over the whole view follows the mouse until the button is up: off the bar the drag goes on.
	bar.InputBegan:Connect(function(input)
		if input.UserInputType ~= Enum.UserInputType.MouseButton1 then
			return
		end
		local last: number? = nil
		local function at(mouseX: number)
			local progress = math.clamp((mouseX - bar.AbsolutePosition.X) / math.max(bar.AbsoluteSize.X, 1), 0, 1)
			local current = math.clamp(math.round((low + progress * (high - low)) / step) * step, low, high)
			if current ~= last then
				last = current
				show(current)
				onChange(current)
			end
		end
		local sheet = Instance.new("TextButton")
		sheet.Text = ""
		sheet.AutoButtonColor = false
		sheet.BackgroundTransparency = 1
		sheet.Size = UDim2.fromScale(1, 1)
		sheet.ZIndex = 100
		sheet.Parent = bar:FindFirstAncestorWhichIsA("LayerCollector")
		local function done(up: InputObject)
			if sheet.Parent then
				sheet:Destroy()
				at(up.Position.X) -- (a quick flick is let go past the last move)
				if onDone then
					onDone()
				end
			end
		end
		sheet.InputChanged:Connect(function(moved)
			if moved.UserInputType == Enum.UserInputType.MouseMovement then
				at(moved.Position.X)
			end
		end)
		sheet.InputEnded:Connect(function(up)
			if up.UserInputType == Enum.UserInputType.MouseButton1 then
				done(up)
			end
		end)
		input.Changed:Connect(function()
			if input.UserInputState == Enum.UserInputState.End then
				done(input)
			end
		end)
		at(input.Position.X)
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
	local function button(atX: number, icon: any, onClick: () -> ()): (TextButton, Frame, (Color3) -> ())
		local control = Instance.new("TextButton")
		plain(control, "")
		control.BackgroundColor3 = C.btn
		control.Size = UDim2.fromOffset(34, UI.ROW)
		control.Position = UDim2.fromOffset(atX, 0)
		corner(control, 6)
		hover(control, function()
			return C.btn
		end, function()
			return C.btnLine
		end)
		local iconFrame = Instance.new("Frame")
		iconFrame.BackgroundTransparency = 1
		iconFrame.Size = UDim2.fromOffset(16, 16)
		iconFrame.Position = UDim2.new(0.5, -8, 0.5, -8)
		iconFrame.Parent = control
		local paint = UI.icon(iconFrame, icon, C.btnText, 1.6)
		control.Parent = row
		control.Activated:Connect(onClick)
		return control, iconFrame, paint
	end
	local function pauseMark(control: TextButton): Frame
		local mark = Instance.new("Frame")
		mark.BackgroundTransparency = 1
		mark.Size = UDim2.fromOffset(16, 16)
		mark.Position = UDim2.new(0.5, -8, 0.5, -8)
		mark.Visible = false
		mark.Parent = control
		UI.icon(mark, ICON.pause, C.text, 2.4)
		return mark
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
	local function seekAt(atX: number)
		calls.seek(math.clamp((atX - bar.AbsolutePosition.X) / math.max(bar.AbsoluteSize.X, 1), 0, 1) * length)
	end
	bar.MouseButton1Down:Connect(function(atX)
		dragging = true
		seekAt(atX)
	end)
	bar.MouseMoved:Connect(function(atX)
		if dragging then
			seekAt(atX)
		end
	end)
	bar.MouseButton1Up:Connect(function()
		dragging = false
	end)
	bar.MouseLeave:Connect(function()
		dragging = false
	end)
	return {
		set = function(seconds: number, total: number, playing: boolean, back: boolean, fps: number)
			length = total
			local progress = if total > 0 then math.clamp(seconds / total, 0, 1) else 0
			fill.Size = UDim2.fromScale(progress, 1)
			head.Position = UDim2.new(progress, -math.round(progress * 2), 0, 0)
			time.Text = string.format("%.2f / %.2fs    frame %d", seconds, total, math.round(seconds * fps))
			local forward, reverse = playing and not back, playing and back
			playPause.Visible, playIcon.Visible = forward, not forward
			backPause.Visible, backIcon.Visible = reverse, not reverse
		end,
		setKeys = function(times: { number }, total: number)
			marks:ClearAllChildren()
			if total <= 0 or #times > 200 then -- a baked animation has a key every frame: marks would fill the bar
				return
			end
			for _, seconds in ipairs(times) do
				local keyMark = Instance.new("Frame") -- a diamond, as keys look in Blender
				keyMark.BorderSizePixel = 0
				keyMark.BackgroundColor3 = C.accent
				keyMark.AnchorPoint = Vector2.new(0.5, 0.5)
				keyMark.Size = UDim2.fromOffset(7, 7)
				keyMark.Rotation = 45
				keyMark.Position = UDim2.new(seconds / total, if seconds <= 0 then 6 elseif seconds >= total then -6 else 0, 0.5, 0)
				keyMark.ZIndex = 2
				keyMark.Parent = marks
			end
		end,
		setLoop = showLoop,
	}
end

UI.HIT = Color3.fromHex("f2c93f") -- the dock's yellow, in every theme

-- A bar of the whole animation with stretches of it marked; a click or drag on it goes there.
-- Returns { set = (spans, length), at = (seconds) }.
function UI.strip(parent: Instance, onSeek: (number) -> ())
	local bar = Instance.new("TextButton")
	plain(bar, "")
	bar.BackgroundColor3 = C.bar
	bar.Size = UDim2.new(1, 0, 0, UI.ROW)
	bar.ClipsDescendants = true
	corner(bar, 6)
	bar.Parent = parent
	local marks = Instance.new("Frame")
	marks.BackgroundTransparency = 1
	marks.Size = UDim2.fromScale(1, 1)
	marks.Parent = bar
	local head = Instance.new("Frame")
	head.BorderSizePixel = 0
	head.BackgroundColor3 = C.knob
	head.Size = UDim2.new(0, 2, 1, 0)
	head.ZIndex = 3
	head.Parent = bar
	local length, dragging = 0, false
	local function seekAt(atX: number)
		onSeek(math.clamp((atX - bar.AbsolutePosition.X) / math.max(bar.AbsoluteSize.X, 1), 0, 1) * length)
	end
	bar.MouseButton1Down:Connect(function(atX)
		dragging = true
		seekAt(atX)
	end)
	bar.MouseMoved:Connect(function(atX)
		if dragging then
			seekAt(atX)
		end
	end)
	for _, signal in ipairs({ bar.MouseButton1Up, bar.MouseLeave } :: { any }) do
		signal:Connect(function()
			dragging = false
		end)
	end
	return {
		set = function(spans: { { number } }, total: number)
			length = total
			marks:ClearAllChildren()
			for _, span in ipairs(spans) do
				local mark = Instance.new("Frame")
				mark.BorderSizePixel = 0
				mark.BackgroundColor3 = UI.HIT
				mark.Position = UDim2.fromScale(span[1] / math.max(total, 1e-3), 0)
				mark.Size = UDim2.new((span[2] - span[1]) / math.max(total, 1e-3), 3, 1, 0) -- (one frame is still seen)
				mark.Parent = marks
			end
		end,
		at = function(seconds: number)
			head.Position = UDim2.new(math.clamp(seconds / math.max(length, 1e-3), 0, 1), -1, 0, 0)
		end,
	}
end

-- A list that scrolls, filling a block: cols columns of rows `height` high. Returns the frame to put rows in.
function UI.scroll(parent: Instance, cols: number, height: number?, tall: number?): ScrollingFrame
	local list = Instance.new("ScrollingFrame")
	list.BackgroundTransparency = 1
	list.BorderSizePixel = 0
	list.ScrollBarThickness = 4
	list.ScrollBarImageColor3 = C.dim
	list.CanvasSize = UDim2.new()
	list.AutomaticCanvasSize = Enum.AutomaticSize.Y
	list.ScrollingDirection = Enum.ScrollingDirection.Y
	list.VerticalScrollBarInset = Enum.ScrollBarInset.ScrollBar
	list.Size = UDim2.new(1, 0, 0, tall or UI.TALL)
	list.LayoutOrder = nextOrder()
	local grid = Instance.new("UIGridLayout")
	grid.CellPadding = UDim2.fromOffset(UI.GAP, if height then 2 else UI.GAP)
	grid.CellSize = UDim2.new(1 / cols, -math.ceil(UI.GAP * (cols - 1) / cols), 0, height or UI.ROW)
	grid.SortOrder = Enum.SortOrder.LayoutOrder
	grid:GetPropertyChangedSignal("AbsoluteContentSize"):Connect(function() -- as tall as its rows, up to a block
		list.Size = UDim2.new(1, 0, 0, math.clamp(grid.AbsoluteContentSize.Y / UI.scale(), 0, tall or UI.TALL))
	end)
	grid.Parent = list
	list.Parent = parent
	return list
end

-- One row of a list: its name, a note at the right, marked when it is the one picked.
function UI.item(parent: Instance, name: string, note: string, on: boolean, onClick: () -> ()): TextButton
	local button = Instance.new("TextButton")
	plain(button, "")
	button.BackgroundColor3 = if on then C.sel else C.btn
	corner(button, 6)
	hover(button, function()
		return if on then C.sel else C.btn
	end, function()
		return if on then C.sel else C.btnLine
	end)
	button.Parent = parent
	local noteLabel = UI.text(button, note, { color = C.dim, align = Enum.TextXAlignment.Right, width = UDim.new(0, 170) })
	noteLabel.Position = UDim2.new(1, -182, 0, 0)
	local nameLabel = UI.text(button, name, { color = if on then C.text else C.btnText })
	nameLabel.Position = UDim2.fromOffset(12, 0)
	local function fit()
		nameLabel.Size = UDim2.new(1, -24 - (if note ~= "" then noteLabel.TextBounds.X / UI.scale() + 8 else 0), 0, UI.ROW)
	end
	noteLabel:GetPropertyChangedSignal("TextBounds"):Connect(fit)
	fit()
	button.Activated:Connect(onClick)
	return button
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
		for _, channel in ipairs(channels) do
			on += if off[channel.name] then 0 else 1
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
		for i, channel in ipairs(channels) do
			off[channel.name] = if isOff then true else nil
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
		for _, child in ipairs(box:GetChildren()) do
			if child:IsA("GuiObject") then
				child:Destroy()
			end
		end
		for i, channel in ipairs(list) do
			local row = Instance.new("TextButton")
			plain(row, "")
			row.BackgroundColor3 = C.btn
			row.BackgroundTransparency = 1
			row.LayoutOrder = i
			corner(row, 4)
			local check = Instance.new("Frame")
			check.BorderSizePixel = 0
			check.Size = UDim2.fromOffset(12, 12)
			check.Position = UDim2.fromOffset(5, 4)
			corner(check, 3)
			local border = stroke(check, C.line)
			check.Parent = row
			local name = UI.text(row, channel.name, { width = UDim.new(1, -26) })
			name.Position = UDim2.fromOffset(24, 0)
			name.Size = UDim2.new(1, -26, 0, 21)
			row.Parent = box
			local function show()
				local isOff = off[channel.name] == true
				check.BackgroundColor3 = if isOff then C.bar else C.onTrack
				border.Color = if isOff then C.line else C.onTrack
				name.TextColor3 = if isOff then C.dim else C.btnText
			end
			shows[i] = show
			show()
			local function apply()
				if paint ~= nil and (off[channel.name] == true) ~= paint then
					off[channel.name] = if paint then true else nil
					changed = true
					show()
				end
			end
			row.MouseButton1Down:Connect(function()
				paint = off[channel.name] ~= true
				apply()
			end)
			row.MouseEnter:Connect(function()
				row.BackgroundTransparency = 0
				apply()
			end)
			row.MouseLeave:Connect(function()
				row.BackgroundTransparency = 1
			end)
			row.MouseButton1Up:Connect(finish)
		end
		count()
	end
end

-- One dot per theme, in its own colour, with its name; the one in use is ringed.
function UI.themes(parent: Instance, value: string, onPick: (string) -> ())
	local frame = UI.frame(parent, 60)
	local rings: { [string]: UIStroke } = {}
	local function show(id: string)
		for key, ringStroke in pairs(rings) do
			ringStroke.Transparency = if key == id then 0 else 1
		end
	end
	for index, theme in ipairs(UI.THEMES) do
		local button = Instance.new("TextButton")
		plain(button, "")
		button.Name = theme.id
		button.BackgroundTransparency = 1
		button.Size = UDim2.new(1 / #UI.THEMES, 0, 1, 0)
		button.Position = UDim2.fromScale((index - 1) / #UI.THEMES, 0)
		local ring = Instance.new("Frame")
		ring.BackgroundTransparency = 1
		ring.Size = UDim2.fromOffset(32, 32)
		ring.Position = UDim2.new(0.5, -16, 0, 1)
		corner(ring, 16)
		rings[theme.id] = stroke(ring, C.text)
		ring.Parent = button
		local dot = Instance.new("Frame")
		dot:SetAttribute("Fixed", true) -- keeps its colour when the theme changes
		dot.BorderSizePixel = 0
		dot.BackgroundColor3 = if theme.id == "Gray" then Color3.fromHex("8f9196") else palette(theme.hex).accent
		dot.Size = UDim2.fromOffset(22, 22)
		dot.Position = UDim2.fromOffset(5, 5)
		corner(dot, 11)
		dot.Parent = ring
		local name = UI.text(button, theme.id, { color = C.btnText, align = Enum.TextXAlignment.Center })
		name.Position = UDim2.fromOffset(0, 34)
		name.Size = UDim2.new(1, 0, 0, 24)
		button.Parent = frame
		button.Activated:Connect(function()
			show(theme.id)
			onPick(theme.id)
		end)
	end
	show(value)
end

return UI
