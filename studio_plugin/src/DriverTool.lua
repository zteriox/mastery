--!strict
-- The Driver card: pick pieces, pick what a handle does to them, and pull it (zter, 2026-12-26). DriverMake.lua works out
-- what each piece does and DriverStage.lua shows it; for a rig that is open in Moon Animator or Eclipse the pose goes
-- there instead, and letting go of the handle keys it.

local HttpService = game:GetService("HttpService")
local RunService = game:GetService("RunService")
local Selection = game:GetService("Selection")
local UserInputService = game:GetService("UserInputService")
local Animators = require(script.Parent.Animators)
local Dial = require(script.Parent.Dial)
local DriverFile = require(script.Parent.DriverFile)
local DriverMake = require(script.Parent.DriverMake)
local DriverStage = require(script.Parent.DriverStage)
local JointView = require(script.Parent.JointView)
local Rig = require(script.Parent.Rig)
local UI = require(script.Parent.UI)

local Tool = {}

local LABEL = 88 -- how wide the names of the sliders are
local NEAR = 14 -- pixels: how near a dot a click has to be
local WIDE = 70 -- pixels: how wide the rings are
local YELLOW, PALE = Color3.fromHex("f5c02b"), Color3.fromHex("fff3c4")
local SAYS = {
	BEND = "The pieces bend and curl after the handle, and sway a little by themselves. For a tentacle, a tail, a chain.",
	WAVE = "A wave runs along them. Up makes it bigger, sideways slides it.",
	RISE = "They lift off one by one and spread out. For rocks, bricks, debris.",
	RECORD = "You pose the start and the end, and the handle goes between the two.",
}

type Current = {
	home: Instance?, pieces: { DriverMake.Piece }, spec: DriverMake.Spec, data: any,
	spot: Vector3, side: number, up: number, -- the handle: 1 is as far as it goes
	live: boolean, -- false: the poses of a Record one are being made
	free: { CFrame }, -- how the pieces stand meanwhile
	module: ModuleScript?, -- the script it was opened from
	stage: any, animator: Animators.Animator?,
}

-- deps: hud, gui, core (CoreGui), plugin, say, record, still() (stop a preview), saveModule(model, folder, name, source, also)
function Tool.new(deps: any): any
	local C = UI.C
	local hud = deps.hud
	local tool = hud:tool("driver", "Driver")
	local cur: Current? = nil
	local recipe, sort, order = "BEND", "CHAIN", "MID"
	local isOpen = false
	local grip: number? = nil -- the piece that is being posed
	local turning = true
	local mouse = Vector2.zero
	local pull: { grab: Vector3, moved: boolean }? = nil -- the handle is being dragged, held this far from its middle
	local dirty, clock = true, 0
	local refresh: () -> ()

	local function reason(why: any): string
		return (tostring(why):gsub("^.-:%d+: ", ""))
	end
	local function limits(spec: DriverMake.Spec): (number, number, number, number)
		local reach = DriverMake.reach(spec)
		return reach[1][1] / 2, reach[1][2] / 2, reach[2][1] / 2, reach[2][2] / 2
	end

	------------------------------------------------------------------------------------------------ what it does now
	local function compile(now: Current)
		now.data = DriverFile.read((script.Parent :: any).LiveDriver.Source, DriverMake.driver("Driver", now.spec, now.pieces))
		dirty = true
	end

	local function stands(now: Current, frame: number): { CFrame }
		if not now.live then
			return now.free
		end
		local words, made = {}, {}
		for i, word in ipairs(now.data.words) do
			words[i] = now.spec.settings[now.data.settings[word][1]]
		end
		local s, h = now.side * 2 * now.spec.step, now.up * 2 * now.spec.step
		for i, piece in ipairs(now.data.pieces) do
			local x, y, z, qw, qx, qy, qz = piece.pose(frame, s, h, table.unpack(words))
			made[i] = CFrame.new(x, y, z, qx, qy, qz, qw)
		end
		return made
	end

	-- The animation the rig is open in, when it is one that can take these joints.
	local function animatorOf(home: Instance?, pieces: { DriverMake.Piece }): Animators.Animator?
		if not home or not home:IsA("Model") or not pieces[1].joint then
			return nil
		end
		return Animators.of(deps.core, home, pieces[1].joint.inst :: any)
	end

	local function forAnimator(now: Current): Animators.Stands
		local frame = 0
		pcall(function()
			frame = (now.animator :: any).now() * DriverMake.FPS -- what sways by itself is where it would be then
		end)
		local list, made = {}, stands(now, frame)
		for i, piece in ipairs(now.pieces) do
			list[i] = { joint = (piece.joint :: any).inst, c0 = piece.c0, c1 = piece.c1, stand = made[i] }
		end
		return list
	end

	local function key()
		local now = cur
		if now and now.animator and now.live then
			local ok, why = pcall(now.animator.key, forAnimator(now))
			deps.say(if ok then string.format("Keyed %d pieces in %s.", #now.pieces, now.animator.name)
				else now.animator.name .. " could not key it: " .. reason(why), not ok)
		end
	end

	local gripPart = Instance.new("Part") -- what the arrows are on, in the stage's folder
	gripPart.Name, gripPart.Archivable, gripPart.Transparency = "MasteryGrip", false, 1
	gripPart.Anchored, gripPart.CanCollide, gripPart.CanQuery, gripPart.CanTouch, gripPart.Locked = true, false, false, false, true
	local function hide()
		local now = cur
		if pull and pull.moved then -- closed in the middle of a drag
			key()
		end
		if now and now.stage then
			gripPart.Parent = nil -- or it goes for good with the stage
			now.stage:close()
			now.stage = nil
			deps.plugin:Deactivate()
		end
		pull = nil
	end

	local function drop(why: string?)
		hide()
		cur, grip = nil, nil
		if why then
			deps.say(why, true)
		end
		refresh()
	end

	-- Show the driver: in the animation that has the rig open, else on a copy.
	local function show()
		local now = cur
		if not now or not isOpen then
			return
		end
		local animator = animatorOf(now.home, now.pieces)
		if animator and not animator.lost then
			hide()
			now.animator = animator
		else
			now.animator = nil
			if not now.stage then
				deps.still()
				local ok, made = pcall(DriverStage.new, now.home, now.pieces)
				if not ok then
					return drop(reason(made))
				end
				now.stage = made
				Selection:Set({}) -- (its outline would stay round the pieces that are only hidden)
				deps.plugin:Activate(true) -- clicks in the view are for the handle, not for Studio's own tools
			end
		end
		dirty = true
	end

	------------------------------------------------------------------------------------------------ in the view
	local pen = JointView.new(deps.gui, C, {} :: any)
	pen.folder.Name, pen.folder.Parent = "Driver", nil
	local dial = Dial.new(pen, "dial")
	local arrows = Instance.new("Handles")
	arrows.Visible, arrows.Color3, arrows.Parent, arrows.Adornee = false, YELLOW, pen.folder, gripPart
	local held: CFrame? = nil -- where the gripped piece was when a drag on it began
	local onArrow: any, onRing: string? = nil, nil -- the arrow or ring of it the mouse is on
	local over = false -- the mouse is on the handle

	local function place(now: Current): Vector3
		return now.spot + (now.spec.side * now.side + now.spec.up * now.up) * 2 * now.spec.step
	end

	-- Where a spot of the view is on the sheet the handle moves in.
	local function onSheet(now: Current, at: Vector3, screen: Vector2): Vector3?
		local ray = workspace.CurrentCamera:ViewportPointToRay(screen.X, screen.Y)
		local normal = now.spec.side:Cross(now.spec.up)
		local facing = ray.Direction:Dot(normal)
		return if math.abs(facing) > 0.03 then ray.Origin + ray.Direction * ((at - ray.Origin):Dot(normal) / facing) else nil
	end

	local showSide: (number) -> (), showUp: (number) -> ()
	local function move(now: Current, side: number, up: number, dragging: boolean?)
		local left, right, down, top = limits(now.spec)
		now.side, now.up = math.clamp(side, left, right), math.clamp(up, down, top)
		showSide(math.round(now.side * 100))
		showUp(math.round(now.up * 100))
		dirty = true
		if now.animator and now.live then
			pcall(now.animator.pose, forAnimator(now), dragging)
		end
	end

	local ball = pen:_draw("ball", "SphereHandleAdornment")
	ball.ZIndex, ball.Color3 = 8, YELLOW
	-- What the mouse takes hold of is a clear button over it: a press on the ball itself also reaches Eclipse, which then drags
	-- the bone that is selected there.
	local sheet, hold = Instance.new("ScreenGui"), Instance.new("TextButton")
	sheet.Name, sheet.Archivable, sheet.DisplayOrder, sheet.Enabled = "RigKitDriver", false, 1, false -- (over Eclipse's 0)
	hold.Text, hold.BackgroundTransparency, hold.AutoButtonColor, hold.Selectable = "", 1, false, false
	hold.AnchorPoint = Vector2.new(0.5, 0.5)
	hold.Parent, sheet.Parent = sheet, deps.core
	hold.MouseEnter:Connect(function()
		over = true
	end)
	hold.MouseLeave:Connect(function()
		over = false
	end)
	hold.InputBegan:Connect(function(input)
		local now = cur
		if now and now.live and input.UserInputType == Enum.UserInputType.MouseButton1 then
			local at = onSheet(now, now.spot, Vector2.new(input.Position.X, input.Position.Y))
			if at then
				pull = { grab = at - place(now), moved = false }
			else
				deps.say("Turn the view a little: from here the handle can't be seen going anywhere.", true)
			end
		end
	end)

	local function gripAt(now: Current): CFrame
		return now.stage:base(grip :: number) * now.free[grip :: number]
	end
	local function dragTo(change: CFrame)
		local now = cur
		if now and now.stage and grip and held then
			now.free[grip] = now.stage:base(grip):ToObjectSpace(held * change)
			dirty = true
		end
	end
	arrows.MouseButton1Down:Connect(function()
		local now = cur
		held = if now and now.stage and grip then gripAt(now) else nil
	end)
	arrows.MouseButton1Up:Connect(function()
		held = nil
	end)
	arrows.MouseEnter:Connect(function(which)
		onArrow = which
	end)
	arrows.MouseLeave:Connect(function(which)
		if onArrow == which then
			onArrow = nil
		end
	end)
	arrows.MouseDrag:Connect(function(face, distance)
		dragTo(CFrame.new(Vector3.FromNormalId(face) * distance))
	end)

	-- The piece whose dot is under the mouse.
	local function dotUnder(now: Current): number?
		local best: number?, near = nil, NEAR
		for i in ipairs(now.pieces) do
			local onScreen = pen:_screen((now.stage:base(i) * now.free[i]).Position)
			local distance = if onScreen then (onScreen - mouse).Magnitude else math.huge
			if distance < near then
				best, near = i, distance
			end
		end
		return best
	end
	local function ringUnder(now: Current): string?
		local on = if turning and grip and not now.live and now.stage then dial:find(mouse) else nil
		local other = if on == "free" then dotUnder(now) else nil -- (a dot in the ball is still that piece's)
		return if other and other ~= grip then nil else on
	end

	local pick: (Current) -> ()
	-- A click while the poses are made takes hold of a ring, or picks the piece to turn.
	local function press()
		local now = cur
		if not now or now.live or not now.stage or held then
			return
		end
		local on = ringUnder(now)
		if on then
			held = gripAt(now)
			dial:grab(on, mouse)
			return
		end
		pick(now)
	end
	function pick(now: Current)
		local best = dotUnder(now)
		if not best then
			local ray = workspace.CurrentCamera:ViewportPointToRay(mouse.X, mouse.Y)
			local params = RaycastParams.new()
			params.FilterType = Enum.RaycastFilterType.Include
			params.FilterDescendantsInstances = { now.stage.folder }
			local hit = workspace:Raycast(ray.Origin, ray.Direction * 10000, params)
			best = if hit then now.stage:pieceOf(hit.Instance) else nil
		end
		grip = best
	end

	-- Whether a window lies over a spot of the view. Only looked up with the mouse there.
	local function covered(spot: Vector2): boolean
		return (spot - mouse).Magnitude < 60 and JointView.covered(deps.core, mouse, hold)
	end

	-- A click in the view that is for this card, though there is nothing of the place under it.
	tool.inView = true
	tool.holds = function(at: Vector3): boolean
		local now, spot = cur, Vector2.new(at.X, at.Y)
		local function near(what: Vector3, pixels: number): boolean
			local onScreen = pen:_screen(what)
			return onScreen ~= nil and (onScreen - spot).Magnitude < pixels
		end
		if not now then
			return false
		elseif now.live then
			return near(place(now), 60)
		elseif grip and (onArrow or onRing) or held then
			return true
		end
		for i in ipairs(if now.stage then now.pieces else {}) do
			if near((now.stage:base(i) * now.free[i]).Position, 40) then
				return true
			end
		end
		return false
	end

	local dots = 0
	local function frame(delta: number)
		local now = cur
		pen.folder.Parent = if now and isOpen then deps.gui else nil
		if not now or not isOpen then
			gripPart.Parent, sheet.Enabled = nil, false
			arrows.Visible, onRing = false, nil
			dial:drop()
			dial:hide()
			return
		end
		if now.pieces[1].thing.Parent == nil then
			return drop("Its pieces are gone from the place.")
		end
		clock += delta
		if now.stage and (dirty or now.live and now.data.moves) then
			dirty = false
			now.stage:show(stands(now, clock * DriverMake.FPS))
		end
		ball.Visible = now.live
		sheet.Enabled = now.live
		local lines = { side = false, up = false, rest = now.live }
		if now.live then
			local at = place(now)
			local step, left, right, down, top = now.spec.step * 2, limits(now.spec)
			ball.CFrame, ball.Radius = CFrame.new(at), math.max(now.spec.step * 0.22, pen:_size(at, 9))
			ball.Color3 = if pull or over then PALE else YELLOW
			local spot = pen:_screen(at)
			sheet.Enabled = spot ~= nil and (pull ~= nil or not covered(spot))
			if spot then
				local corner = sheet.AbsolutePosition
				hold.Position = UDim2.fromOffset(spot.X - corner.X, spot.Y - corner.Y)
				local wide = 2 * ball.Radius / pen:_size(at, 1) + 4
				hold.Size = UDim2.fromOffset(wide, wide)
			end
			pen:_line("side", now.spot + now.spec.side * left * step, now.spot + now.spec.side * right * step, C.dim, 2, 1)
			pen:_line("up", now.spot + now.spec.up * down * step, now.spot + now.spec.up * top * step, C.dim, 2, 1)
			pen:_dot("rest", now.spot, C.dim, 7, 2)
			lines.side, lines.up = right > left, top > down -- (a recorded one goes one way only)
		end
		for name, shown in pairs(lines) do
			if pen.draws[name] then
				pen.draws[name].Visible = shown
			end
		end
		local posing = not now.live and now.stage ~= nil
		for i = 1, math.max(dots, #now.pieces) do
			local shown = posing and i <= #now.pieces
			if shown then
				pen:_dot("piece" .. i, (now.stage:base(i) * now.free[i]).Position, if i == grip then YELLOW else C.accent, 9, 5)
			end
			if pen.draws["piece" .. i] then
				pen.draws["piece" .. i].Visible = shown
			end
		end
		dots = #now.pieces
		local gripping = posing and grip ~= nil
		gripPart.Parent = if gripping then now.stage.folder else nil
		arrows.Visible = gripping and not turning
		if not held then
			dial:drop()
		end
		if gripping and turning then
			local at = gripAt(now)
			dial:stand(at.Position, pen:_size(at.Position, WIDE), JointView.rings(at))
			onRing = if held then onRing else ringUnder(now)
			dial:draw(1, onRing)
		else
			onRing = nil
			dial:hide()
		end
		if gripping then
			local at = gripAt(now)
			gripPart.CFrame, gripPart.Size = at, Vector3.one * math.max(pen:_size(at.Position, 60), 0.05)
		end
	end

	------------------------------------------------------------------------------------------------ the card
	local whatSec, whatBlock = hud:block(tool, "What should it do?", 270)
	UI.segments(whatSec, { { id = "BEND", label = "Bend" }, { id = "WAVE", label = "Wave" }, { id = "RISE", label = "Rise" }, { id = "RECORD", label = "Record" } },
		recipe, function(id)
			recipe = id
			refresh()
		end)
	local whatText = UI.hint(whatSec, "")
	local pickSec, pickBlock = hud:block(tool, "What should it move?", 270)
	local pickedText = UI.pair(pickSec, "Selected", "nothing", 70)
	local sortRow, orderRow = UI.frame(pickSec), UI.frame(pickSec)
	UI.segments(sortRow, { { id = "CHAIN", label = "Along the chain" }, { id = "GROUP", label = "All alike" } }, sort, function(id)
		sort = id
	end)
	UI.segments(orderRow, { { id = "MID", label = "Middle first" }, { id = "SIDE", label = "One side" }, { id = "RANDOM", label = "Random" } }, order, function(id)
		order = id
	end)
	local makeButton: TextButton
	local pickHint: TextLabel

	local handleSec, handleBlock = hud:block(tool, "The handle", 250)
	showSide = UI.slider(handleSec, "Side", -100, 100, 5, 0, "%d%%", function(value)
		if cur then
			move(cur, value / 100, cur.up, true)
		end
	end, function()
		key()
	end, LABEL)
	showUp = UI.slider(handleSec, "Up", -100, 100, 5, 0, "%d%%", function(value)
		if cur then
			move(cur, cur.side, value / 100, true)
		end
	end, function()
		key()
	end, LABEL)
	UI.button(handleSec, "Back to where it starts", function()
		if cur then
			move(cur, 0, 0)
			key()
		end
	end)
	local handleHint = UI.hint(handleSec, "")

	local setBlocks: { [string]: any }, setters = {}, {} :: { [string]: { [string]: (number) -> () } }
	local showOrder: (string) -> ()
	for _, kind in ipairs({ "BEND", "WAVE", "RISE" }) do
		local sec, block = hud:block(tool, "What it does", 270)
		setBlocks[kind], setters[kind] = block, {}
		if kind == "RISE" then
			showOrder = UI.segments(sec, { { id = "MID", label = "Middle first" }, { id = "SIDE", label = "One side" }, { id = "RANDOM", label = "Random" } }, "MID", function(id)
				if cur then
					cur.spec.order = id
					compile(cur)
					key()
				end
			end)
		end
		for _, setting in ipairs(DriverMake.SETTINGS[kind]) do
			setters[kind][setting[1]] = UI.slider(sec, setting[2], setting[4] * 100, setting[5] * 100, 5, setting[3] * 100, "%d%%", function(value)
				local now = cur
				if now then
					now.spec.settings[setting[1]] = value / 100
					dirty = true
					if now.animator then
						pcall(now.animator.pose, forAnimator(now), true)
					end
				end
			end, function()
				key()
			end, LABEL)
		end
	end

	local poseSec, poseBlock = hud:block(tool, "The two poses", 270)
	local setButtons: { [string]: TextButton }, seeButtons: { [string]: TextButton } = {}, {}
	local function posesOf(now: Current, which: string): { CFrame }?
		return if which == "first" then now.spec.first else now.spec.last
	end
	local function takeOver(now: Current, which: string)
		now.live = true
		grip = nil
		compile(now)
		local far = if which == "last" then 1 else 0
		move(now, if now.spec.way == "SIDE" then far else 0, if now.spec.way == "UP" then far else 0)
	end
	local function setPose(which: string)
		local now = cur
		if not now or now.live then
			return
		end
		local pose = {}
		for i, piece in ipairs(now.pieces) do
			if now.animator then -- posed over there
				pose[i] = select(2, DriverMake.stands(piece.joint :: any, piece.c0, piece.c1))
			else
				pose[i] = now.free[i]
			end
		end
		if which == "first" then
			now.spec.first = pose
		else
			now.spec.last = pose
		end
		if now.spec.first and now.spec.last then
			takeOver(now, which)
			deps.say("Pull the handle: it goes between the two poses.")
		else
			deps.say("Now pose the " .. (if which == "first" then "end" else "start") .. ".")
		end
		refresh()
	end
	local function seePose(which: string)
		local now = cur
		if not now then
			return
		end
		local pose = posesOf(now, which)
		if now.live then
			takeOver(now, which)
		elseif pose then
			now.free = table.clone(pose)
			dirty = true
			if now.animator then
				now.live = false
				pcall(now.animator.pose, forAnimator(now))
			end
		end
	end
	for _, each in ipairs({ { "first", "start" }, { "last", "end" } }) do
		local row = UI.row(poseSec, 2)
		setButtons[each[1]] = UI.button(row, "Set " .. each[2], function()
			setPose(each[1])
		end, "main")
		seeButtons[each[1]] = UI.button(row, "Show " .. each[2], function()
			seePose(each[1])
		end)
	end
	local againButton = UI.button(poseSec, "Pose them again", function()
		local now = cur
		if now and now.live then
			now.free = stands(now, 0)
			now.live = false
			dirty = true
			refresh()
		end
	end)
	local turnRow = UI.frame(poseSec)
	UI.segments(turnRow, { { id = "turn", label = "Turn" }, { id = "move", label = "Move" } }, "turn", function(id)
		turning = id == "turn"
	end)
	local poseHint = UI.hint(poseSec, "")
	local waySec, wayBlock = hud:block(tool, "The handle goes", 200)
	local showWay = UI.segments(waySec, { { id = "UP", label = "Up" }, { id = "SIDE", label = "Sideways" } }, "UP", function(id)
		local now = cur
		if now and now.spec.way ~= id then
			now.spec.way = id
			if now.live then
				compile(now)
				move(now, now.up, now.side)
			end
		end
	end)
	local showEase = UI.segments(waySec, { { id = "SOFT", label = "Soft" }, { id = "EVEN", label = "Even" } }, "SOFT", function(id)
		local now = cur
		if now then
			now.spec.ease = id
			if now.live then
				compile(now)
				move(now, now.side, now.up)
			end
		end
	end)

	local useSec, useBlock = hud:block(tool, "Use it", 230)
	local nameField = UI.field(useSec, "", "Its name")

	local function begin(now: Current)
		hide()
		cur, grip = now, nil
		local kind = now.spec.recipe
		for name, set in pairs(setters[kind] or {}) do
			set(now.spec.settings[name] * 100)
		end
		if kind == "RISE" then
			showOrder(now.spec.order)
		end
		showWay(now.spec.way)
		showEase(now.spec.ease)
		compile(now)
		show()
		now.side, now.up = 0, 0 -- (in an animation nothing moves until the handle does)
		showSide(0)
		showUp(0)
		refresh()
	end

	-- The joints' real rest, asked of the animation that has them posed.
	local function restOf(picked: { Instance }): ((Instance) -> (CFrame?, CFrame?))?
		local model = if picked[1] then Rig.modelOf(picked[1]) else nil
		local joint = if model then model:FindFirstChildWhichIsA("Motor6D", true) else nil
		local animator = if joint then Animators.of(deps.core, model :: Model, joint) else nil
		return if animator then animator.rest else nil
	end

	local function gather(): ({ DriverMake.Piece }?, Instance?, string)
		local picked = {}
		for _, thing in ipairs(Selection:Get()) do
			if thing:IsDescendantOf(workspace) then
				table.insert(picked, thing)
			end
		end
		return DriverMake.gather(picked, restOf(picked))
	end

	makeButton = UI.button(pickSec, "Make driver", function()
		local ok, why = pcall(function()
			local pieces, home, trouble = gather()
			if not pieces then
				deps.say(trouble, true)
				return
			end
			local spec = DriverMake.spec(pieces, recipe, if DriverMake.chains(pieces) < #pieces then sort else "GROUP", order, workspace.CurrentCamera.CFrame.RightVector)
			local free = {}
			for i, piece in ipairs(pieces) do
				free[i] = piece.stand
			end
			nameField.Text = (if home then home.Name else "Pieces") .. " driver"
			begin({ home = home, pieces = pieces, spec = spec, data = nil, spot = DriverMake.spot(spec, pieces), side = 0, up = 0, live = recipe ~= "RECORD",
				free = free, module = nil, stage = nil, animator = nil })
			if cur then
				deps.say(if recipe == "RECORD" then "Pose the start, then press Set start."
					else string.format("Drag the yellow handle: it moves %d pieces.", #pieces))
			end
		end)
		if not ok then
			drop(reason(why))
		end
	end, "main")
	pickHint = UI.hint(pickSec, "")

	-- one that was saved, to change it
	local saved: { ModuleScript } = {}
	local showSaved
	showSaved = UI.dropdown(pickSec, "Open a saved one", function()
		saved = {}
		local names = {}
		for _, inst in ipairs(Rig.every(workspace, "ModuleScript")) do
			local folder = inst.Parent
			if inst:GetAttribute(DriverMake.MADE) and folder and folder.Parent then
				table.insert(saved, inst :: ModuleScript)
				table.insert(names, string.format("%d. %s (%s)", #saved, inst.Name, folder.Parent.Name))
			end
		end
		return names
	end, function(label)
		showSaved("Open a saved one")
		local module = saved[tonumber(string.match(label, "^(%d+)%.")) or 0]
		local home = module and module.Parent and module.Parent.Parent
		if not home then
			return
		end
		local ok, why = pcall(function()
			local packed = HttpService:JSONDecode(module:GetAttribute(DriverMake.MADE) :: string)
			local spec, pieces, trouble = DriverMake.unpack(home, packed, restOf({ home }))
			assert(spec and pieces, trouble)
			nameField.Text = module.Name
			begin({ home = home, pieces = pieces, spec = spec, data = nil, spot = DriverMake.spot(spec, pieces), side = 0, up = 0, live = true,
				free = {}, module = module, stage = nil, animator = nil })
		end)
		if not ok then
			drop(reason(why))
		end
	end)

	UI.button(useSec, "Save as a script", function()
		local now = cur
		if not now then
			return
		elseif not now.live then
			deps.say("Set the start and the end first.", true)
			return
		end
		local name = string.match(nameField.Text, "^%s*(.-)%s*$") :: string
		name = if name == "" then "Driver" else name
		local ok, why = pcall(function()
			local source = DriverFile.write((script.Parent :: any).LiveDriver.Source, DriverMake.driver(name, now.spec, now.pieces))
			assert(#source < 199000, "It has too many pieces for one script. Make two drivers of it.")
			if now.home and not now.home:IsDescendantOf(workspace) then
				now.home = nil -- (the model a save made for them, undone)
			end
			local home, group = now.home, nil :: Model?
			if not home then -- loose in the place: a script finds its pieces in a model
				group = Instance.new("Model")
				;(group :: Model).Name = string.gsub(name, " driver$", "")
				home = group
			end
			local function also(module: ModuleScript)
				if group then
					group.Parent = workspace
				end
				for _, piece in ipairs(now.pieces) do
					if group then
						piece.thing.Parent = group
					end
					if piece.tag then
						piece.thing:SetAttribute(DriverMake.PIECE, piece.key)
					end
				end
				module:SetAttribute(DriverMake.MADE, HttpService:JSONEncode(DriverMake.pack(now.spec, now.pieces)))
			end
			local module = now.module
			if module and module.Parent and module:IsDescendantOf(home :: Instance) then
				local done, trouble = deps.record("save " .. name, function()
					module.Source = source
					module.Name = name
					also(module)
				end)
				assert(done, trouble)
			else
				module = deps.saveModule(home, "Drivers", name, source, also)
				now.home, now.module = home, module
				nameField.Text = (module :: ModuleScript).Name
			end
			local loose = 0
			for _, piece in ipairs(now.pieces) do
				for _, part in ipairs(if piece.joint then {} else { piece.thing, table.unpack(piece.thing:GetDescendants()) }) do
					loose += if part:IsA("BasePart") and not part.Anchored then 1 else 0
				end
			end
			deps.say(string.format("Saved %s in %s's Drivers. Its first lines say how to use it.%s", (module :: ModuleScript).Name, (home :: Instance).Name,
				if loose > 0 then string.format(" Anchor its parts: %d would fall in the game.", loose) else ""), loose > 0)
		end)
		if not ok then
			deps.say("Studio could not save it: " .. reason(why), true)
		end
	end, "main")
	local keyButton = UI.button(useSec, "Key it", key)
	UI.button(useSec, "Done with this one", function()
		local now = cur
		drop()
		deps.say("")
		if now then -- picked again, to make another of them
			local things = {}
			for i, piece in ipairs(now.pieces) do
				things[i] = piece.thing
			end
			Selection:Set(things)
		end
	end)
	local useHint = UI.hint(useSec, "")

	local function describe() -- what is selected
		local picked = Selection:Get()
		local pieces, _, trouble
		local ok, why = pcall(function()
			pieces, _, trouble = gather()
		end)
		if not ok then
			pieces, trouble = nil, reason(why)
		end
		local chains = if pieces then DriverMake.chains(pieces) else 0
		pickedText.Text = if not pieces then (if #picked == 0 then "nothing" else picked[1].Name .. (if #picked > 1 then " and more" else ""))
			else (if #pieces == 1 then "1 piece" else #pieces .. " pieces") .. (if chains < #pieces and chains == 1 then ", one chain" elseif chains < #pieces then ", " .. chains .. " chains" else "")
		sortRow.Visible = chains < #(pieces or {}) and (recipe == "BEND" or recipe == "WAVE")
		orderRow.Visible = recipe == "RISE"
		UI.enable(makeButton, pieces ~= nil)
		pickHint.Text = if pieces then "Adds one yellow handle beside them. The pieces themselves stay as they are." else trouble
	end

	function refresh()
		local now = cur
		whatText.Text = SAYS[recipe]
		hud:show(whatBlock, now == nil)
		hud:show(pickBlock, now == nil)
		hud:show(handleBlock, now ~= nil and now.live)
		for kind, block in pairs(setBlocks) do
			hud:show(block, now ~= nil and now.spec.recipe == kind)
		end
		local recording = now ~= nil and now.spec.recipe == "RECORD"
		hud:show(poseBlock, recording)
		hud:show(wayBlock, recording)
		hud:show(useBlock, now ~= nil)
		if not now then
			describe()
			return
		end
		local animator = now.animator
		handleHint.Text = if animator then "Letting go of it, or of a slider, keys the pose at the playhead in " .. animator.name .. "."
			else "Drag the yellow ball in the view. What you see is a copy, only while this card is open."
		keyButton.Visible = animator ~= nil and now.live
		if animator then
			keyButton.Text = "Key it in " .. animator.name
		end
		useHint.Text = if animator then "Or save it as a script, and your game moves the handle."
			else "In the game a script moves the handle. To key it instead, open the rig in Moon Animator or Eclipse."
		for which in pairs(setButtons) do
			UI.enable(setButtons[which], not now.live)
			UI.enable(seeButtons[which], posesOf(now, which) ~= nil)
		end
		againButton.Visible = now.live
		turnRow.Visible = not now.live and animator == nil
		poseHint.Text = if now.live then "The handle goes between these two."
			elseif animator then "Pose the rig in " .. animator.name .. ", then set it here."
			else "Click a dot or a piece, then pull its rings or arrows."
	end

	------------------------------------------------------------------------------------------------ on and off
	local function pullTo(to: Vector2)
		local now, went = cur, to ~= mouse
		mouse = to
		if held and dial.held then
			local step = UserInputService:IsKeyDown(Enum.KeyCode.LeftControl) or UserInputService:IsKeyDown(Enum.KeyCode.RightControl)
			dragTo(held:ToObjectSpace(JointView.turned(held, dial:turn(to, if step then Dial.STEP else nil))))
		end
		local spot = if pull and went and now then onSheet(now, now.spot, to) else nil
		if now and pull and spot then
			pull.moved = true
			local from = (spot - pull.grab - now.spot) / (2 * now.spec.step)
			move(now, from:Dot(now.spec.side), from:Dot(now.spec.up), true)
		end
	end
	local links: { RBXScriptConnection } = {}
	local api = { tool = tool }
	function api.open(on: boolean)
		if on == isOpen then
			return
		end
		isOpen = on
		if not on then
			hide()
			for _, link in ipairs(links) do
				link:Disconnect()
			end
			table.clear(links)
			frame(0)
			return
		end
		show()
		refresh()
		table.insert(links, Selection.SelectionChanged:Connect(function()
			if not cur then
				describe()
			end
		end))
		table.insert(links, UserInputService.InputBegan:Connect(function(input, taken)
			if input.UserInputType == Enum.UserInputType.MouseButton1 then
				mouse = Vector2.new(input.Position.X, input.Position.Y)
				if not taken then
					press()
				end
			end
		end))
		table.insert(links, UserInputService.InputChanged:Connect(function(input)
			if input.UserInputType == Enum.UserInputType.MouseMovement then
				pullTo(Vector2.new(input.Position.X, input.Position.Y))
			end
		end))
		table.insert(links, UserInputService.InputEnded:Connect(function(input)
			if input.UserInputType == Enum.UserInputType.MouseButton1 then
				pullTo(Vector2.new(input.Position.X, input.Position.Y)) -- (a quick flick is let go past the last move)
				local now = cur
				if held and now and dial:clicked(mouse) then
					dragTo(CFrame.identity)
					held = nil
					pick(now)
				end
				held = nil
				local moved = pull and pull.moved
				pull = nil
				if moved then -- (a click alone keys nothing)
					key()
				end
			end
		end))
		table.insert(links, RunService.RenderStepped:Connect(frame))
		local mine = links[1]
		task.spawn(function() -- an animation that is opened or closed meanwhile
			while isOpen and links[1] == mine do
				task.wait(1)
				local now = cur
				if isOpen and now and not pull and not held then
					local animator = animatorOf(now.home, now.pieces)
					local name = if animator and not animator.lost then animator.name else nil
					if name ~= (if now.animator then now.animator.name else nil) then
						show()
						refresh()
					end
				end
			end
		end)
	end
	function api.close()
		hide()
		cur = nil
		gripPart:Destroy()
		pen.folder:Destroy()
		sheet:Destroy()
	end
	api.now = function() -- (for the tests)
		return cur
	end
	refresh()
	return api
end

return Tool
