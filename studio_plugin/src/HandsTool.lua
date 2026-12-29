--!strict
-- Fingers for who animates in Studio: the same bands on the hands as Mastery's in Blender (zter, 2026-12-26), one round the
-- arm's end for the whole hand and one round each finger, that are pulled in the view, and ready poses on the Hands card.
-- A pose goes on the hands and is keyed in the animation that is open in Moon Animator or Eclipse.

local RunService = game:GetService("RunService")
local UserInputService = game:GetService("UserInputService")
local Animators = require(script.Parent.Animators)
local Dial = require(script.Parent.Dial)
local Hands = require(script.Parent.Hands)
local HandsNumbers = require(script.Parent.HandsNumbers) :: any
local HandsPose = require(script.Parent.HandsPose)
local JointView = require(script.Parent.JointView)
local UI = require(script.Parent.UI)

local Tool = {}

local CUFF, CUFF_UP = 1.1, 0.1 -- the whole hand's band: how wide against the arm, and how many studs up from its end
local NEAR = 10 -- pixels: how near a band the mouse has to be
local STARTS = 5 -- pixels: a pull is a pull from here on, and by then it is clear which way
local PULLS = { close = 1 / 125, spread = 0.2 } -- what a pixel gives: of a fist, degrees
local MOVE, MOST = 225, 1.5 -- the bend a stud of moving gives, as in Blender (rig_kit/hands.py), and a pixel at most, from far off
local BEHIND = 3 -- a band this many pixels closer to the mouse is picked before one a stud nearer to the eye
local ARROW = 70 -- pixels, at least
local COLORS = { -- Blender's own for them: as it is, and with the mouse on it
	Right = { Color3.fromHex("c81414"), Color3.fromHex("ff5a4d") },
	Left = { Color3.fromHex("2f62e0"), Color3.fromHex("5ec1ef") },
}
local WAYS = { bend = Dial.RED, spread = Dial.GREEN, out = Dial.BLUE } -- the arrows: to the palm, along the row, up the arm
local SAYS = { close = "%s closed", spread = "%s sideways", bend = "%s bent", view = "%s turned", free = "%s turned" }
local DOES = { close = "close", spread = "sideways", bend = "bend", out = "in and out of the arm", view = "turn as you look at it", free = "turn freely" }
local WHOLE = "Whole hand"
local LINES = {} -- the names of a band's four lines
for i = 1, 12 do
	LINES[i] = { i .. "a", i .. "b", i .. "c", i .. "d" }
end

type Finger = { joint: Motor6D, c0: CFrame, c1: CFrame, stand: CFrame, side: string, size: number }
-- bends: a part and its joint's place on it, whose back a bend goes to; joint: its own, on its holder; glow: 0 to 1, how lit it is
type Band = { side: string, finger: string?, holder: BasePart, at: CFrame, wide: number, deep: number, shown: boolean, glow: number, size: number, bends: { any }?, joint: CFrame? }

-- deps: hud, tool, gui, core, say, needRig() -> bool, model() -> Model?, editing() -> bool (Eclipse has one open), still(),
-- setting(key, default), save(key, value)
function Tool.new(deps: any): any
	local hud, say = deps.hud, deps.say
	local handSide = "Both"
	local showClose: (number) -> (), showSpread: (number) -> ()

	-- The hands' joints and what has them open; nil (and why, said) when the pose has nowhere to go.
	local function openHands(side: string): (Animators.Animator?, { Finger })
		if not deps.needRig() then
			return nil, {}
		end
		local model = deps.model() :: Model
		local fingers = Hands.joints(model, if side == "Both" then nil else side)
		if #fingers == 0 then
			say(if Hands.fits(model) then "Put hands on " .. model.Name .. " first." else "Hands go on an R6 rig.", true)
			return nil, {}
		end
		local animator = Animators.of(deps.core, model, fingers[1].joint)
		if not animator then
			say(if deps.editing() and not deps.core:FindFirstChild("EclipseAnimatorAPI")
				then "This Eclipse is too old for other plugins to key in: update it in Manage Plugins."
				else "Open " .. model.Name .. " in Moon Animator or Eclipse first. The keys go in there.", true)
		elseif animator.lost then
			say(animator.name .. " doesn't know the hands yet: save, close the animation there and open it again.", true)
			return nil, {}
		end
		deps.still()
		return animator, fingers
	end

	-- { Left = the hand it makes now, … }, and which of them are out of their arm
	local function handsNow(fingers: { Finger }): ({ [string]: HandsPose.Hand }, { [string]: boolean })
		local stands, sizes, hands, out = {}, {}, {}, {}
		for _, each in ipairs(fingers) do
			stands[each.joint.Name], sizes[each.side] = each.stand, each.size
		end
		for side, size in pairs(sizes) do
			hands[side], out[side] = HandsPose.read(stands, side, size)
		end
		return hands, out
	end

	-- hands: nil puts them in the arms; out: how far out of them, 1 when not said
	local function standAs(fingers: { Finger }, hands: { [string]: HandsPose.Hand }?, out: number?)
		local made: { [string]: { [string]: CFrame } } = {}
		for _, each in ipairs(fingers) do
			if hands then
				made[each.side] = made[each.side] or HandsPose.joints(hands[each.side], each.side, each.size)
			end
			each.stand = if hands then CFrame.new():Lerp(made[each.side][each.joint.Name], out or 1) else CFrame.new()
		end
	end

	local function keyHands(animator: Animators.Animator, fingers: { Finger }, what: string)
		local ok, why = pcall(animator.key, fingers)
		if ok and animator.letGo then
			pcall(animator.letGo) -- (or Moon's own rings are all over the hand)
		end
		say(if ok then what .. ", keyed in " .. animator.name .. "." else animator.name .. " could not key it: " .. (tostring(why):gsub("^.-:%d+: ", "")), not ok)
	end

	-- A slider or a band poses while it is dragged and keys when it is let go: one key, one step to undo.
	local drag: { animator: Animators.Animator, fingers: { Finger }, hands: { [string]: HandsPose.Hand }, out: { [string]: boolean } }?
	local slides: { [string]: number } = { Left = 0, Right = 0 } -- how far the big bands are moved to the palm: with the bend, in degrees
	local function begin(side: string, finger: string?): boolean
		local animator, fingers = openHands(side)
		if animator then
			local hands, out = handsNow(fingers)
			local moved = {}
			for _, each in ipairs(fingers) do
				if not finger or string.find(each.joint.Name, "Hand" .. finger, 1, true) then
					table.insert(moved, each)
				end
			end
			drag = { animator = animator, fingers = moved, hands = hands, out = out }
		end
		return animator ~= nil
	end
	local function show(change: (HandsPose.Hand) -> HandsPose.Hand, out: number?)
		if drag then
			local hands = {}
			for side, hand in pairs(drag.hands) do
				hands[side] = change(hand)
				slides[side] = HandsPose.bent(hands[side])
			end
			standAs(drag.fingers, hands, out)
			pcall(drag.animator.pose, drag.fingers, true)
		end
	end
	local function finish(what: string)
		if drag then
			keyHands(drag.animator, drag.fingers, what)
		end
		drag = nil
	end

	------------------------------------------------------------------------------------------------ in the view
	local pen = JointView.new(deps.gui, UI.C, {} :: any)
	pen.folder.Name = "Bands"
	local dial = Dial.new(pen, "dial") -- the rings, as Blender's bands turn; R goes from the arrows to them and back
	-- What the mouse takes hold of is a clear button under it: a press in the view itself also reaches Moon and Eclipse.
	local sheet, hold = Instance.new("ScreenGui"), Instance.new("TextButton")
	sheet.Name, sheet.Archivable, sheet.DisplayOrder, sheet.Enabled = "RigKitHands", false, 1, false -- (over Eclipse's 0)
	hold.Text, hold.BackgroundTransparency, hold.AutoButtonColor, hold.Selectable = "", 1, false, false
	hold.AnchorPoint, hold.Size = Vector2.new(0.5, 0.5), UDim2.fromOffset(24, 24)
	hold.Parent, sheet.Parent = sheet, deps.core

	local wanted = deps.setting("HandBands", true) :: boolean
	local bands: { Band }, on: Folder? = {}, nil -- on: the hands they are drawn on
	local animated: Animators.Animator? = nil -- its own handles on the fingers are put away while the bands show
	local mouse = Vector2.new(-1000, -1000)
	local under: Band?, arrow: string? = nil, nil -- the mouse is on it, or on this arrow of it
	local picked: Band?, lit: Band? = nil, nil -- the one clicked, that has the arrows; lit: the last that had them, while they go
	local grown = 0 -- how far the arrows are out, 0 to 1
	local seen, leaving = 0, false -- how much there is to see of it all, 0 to 1; on its way out
	local dimmed = 0 -- how far the animator's own arrows are faded, for a band that is in use
	local theirs = false -- something is selected in the animator, and its handles are up
	local given: any = nil -- the animation that has its own boxes back
	local turning, ringed = false, false -- it is rings that a band has now, not arrows; the ones that are drawn
	local slid: { [string]: number } = { Left = 0, Right = 0 } -- where the big bands are drawn, on their way to slides
	-- up, aside, palm: on screen, a stud into the arm, along the row of fingers to the thumb, and the way a bend goes
	local pull: { band: Band, from: Vector2, up: Vector2, aside: Vector2, palm: Vector2, stud: number, start: string?, way: string?, by: number,
		ring: { close: Vector3, spread: Vector3 }? }? = nil -- ring: it is turned, and what it closes and spreads about
	local links: { RBXScriptConnection } = {}

	local function armOf(band: Band): BasePart
		return if band.finger then (on :: any).Parent[band.side .. " Arm"] else band.holder
	end
	-- Where a bend moves it: a finger along its own swing, the whole hand to the body.
	local function palm(band: Band): Vector3
		if band.bends then
			return -(band.bends[1].CFrame * band.bends[2]).LookVector
		end
		return band.holder.CFrame.RightVector * (if band.side == "Right" then -1 else 1)
	end
	local function middle(band: Band): CFrame
		local at = band.holder.CFrame * band.at
		return if band.finger then at else at + palm(band) * (slid[band.side] / MOVE * band.size)
	end
	local function corners(band: Band): { Vector3 }
		local at, x, z = middle(band), band.wide / 2, band.deep / 2
		return { at * Vector3.new(-x, 0, -z), at * Vector3.new(x, 0, -z), at * Vector3.new(x, 0, z), at * Vector3.new(-x, 0, z) }
	end

	local function add(side: string, finger: string?, holder: BasePart, at: CFrame, wide: number, deep: number, size: number, bends: { any }?, joint: CFrame?)
		table.insert(bands, { side = side, finger = finger, holder = holder, at = at, wide = wide, deep = deep, shown = finger == nil, glow = 0, size = size, bends = bends, joint = joint })
	end
	-- An arrow's two ends. The big band has one along its arm as well, that puts the hand in it and takes it out.
	local function ends(band: Band, way: string): (Vector3, Vector3)
		local from = middle(band).Position
		local long = math.max(pen:_size(from, ARROW), if band.finger then 0 else band.wide * 0.75) * grown
		return from, from + (if way == "bend" then palm(band) elseif way == "spread" then armOf(band).CFrame.LookVector else armOf(band).CFrame.UpVector) * long
	end
	-- What it closes about, and spreads about. The thumb closes across the hand, not down.
	local function axesOf(band: Band): (Vector3, Vector3)
		local out = if band.side == "Right" then 1 else -1
		if not band.joint then
			return band.holder.CFrame.LookVector * out, band.holder.CFrame.RightVector
		end
		local joint = band.holder.CFrame * band.joint
		if band.finger == HandsPose.THUMB then
			return joint.ZVector * out, -joint.XVector
		end
		return joint.XVector, joint.ZVector * -out
	end
	-- The rings go where the band is. (A hand has no third one, as in Blender: turning about itself is the arm's.)
	local function standDial(band: Band)
		local from = middle(band).Position
		local close, spread = axesOf(band)
		dial:stand(from, math.max(pen:_size(from, ARROW), if band.finger then 0 else band.wide * 0.75) * grown,
			{ { id = "close", axis = close, dot = spread, color = Dial.RED }, { id = "spread", axis = spread, dot = close:Cross(spread), color = Dial.GREEN } })
	end
	-- How much of a turn a degree of a ring gives: the joint turns as far as the ring.
	local function fistOf(finger: string?): number
		return if finger == HandsPose.THUMB then HandsNumbers.thumbCloses[2] elseif finger then HandsNumbers.closes[finger][1] else HandsNumbers.full
	end
	local function has(band: Band, way: string): boolean
		return band.shown and (if way == "out" then band.finger == nil else true)
	end

	-- What a pull does, from which way it goes on screen: into the arm closes, along the row of fingers spreads, to the palm
	-- bends. The first few pixels decide, so a hand that closes doesn't spread by accident. An arrow does its own.
	local function pulled()
		local now = pull
		if not now then
			return
		end
		local by = mouse - now.from
		local ring = now.ring
		if ring then
			if by.Magnitude >= STARTS then
				now.way = now.start
			end
			local held = UserInputService:IsKeyDown(Enum.KeyCode.LeftControl) or UserInputService:IsKeyDown(Enum.KeyCode.RightControl)
			local turned = dial:turn(mouse, if held then Dial.STEP else nil)
			if now.way then
				now.by = math.deg(turned.Magnitude)
				local close, spread = math.deg(turned:Dot(ring.close)), math.deg(turned:Dot(ring.spread))
				show(function(hand)
					local new = if math.abs(close) > 0.01 then HandsPose.turn(hand, "close", close / fistOf(now.band.finger), now.band.finger) else hand
					return if math.abs(spread) > 0.01 then HandsPose.turn(new, "spread", spread, now.band.finger) else new
				end)
			end
			return
		end
		if not now.way then
			if by.Magnitude < STARTS then
				return
			end
			local up, aside, bend = math.abs(by:Dot(now.up)), math.abs(by:Dot(now.aside)), math.abs(by:Dot(now.palm))
			now.way = now.start or if up >= math.max(aside, bend) then "close" elseif bend > aside then "bend" else "spread"
		end
		local way = now.way :: string
		local along = if way == "bend" then now.palm elseif way == "spread" then now.aside else now.up
		if along.Magnitude < now.stud * 0.15 then
			along = now.up -- (it goes straight at you)
		end
		local pixels = by:Dot(along.Unit)
		if way == "out" then
			local out = if drag and drag.out[now.band.side] then 1 else 0
			now.by = math.clamp(out - pixels / (now.stud * now.band.size), 0, 1)
			show(function(hand)
				return hand
			end, now.by)
			return
		end
		now.by = pixels * (if way == "bend" then math.min(MOVE / (now.stud * now.band.size), MOST) else PULLS[way])
		show(function(hand)
			return HandsPose.turn(hand, way, now.by, now.band.finger)
		end)
	end

	local function press()
		local band = under
		if not band or pull then
			return
		end
		picked = band
		if not begin(band.side, band.finger) then
			return
		end
		if drag and drag.animator.letGo then
			pcall(drag.animator.letGo) -- (what was selected there has its own handles in the way)
		end
		local from = middle(band).Position
		local start = pen:_screen(from)
		local function onScreen(way: Vector3): Vector2
			local to = pen:_screen(from + way * 0.25)
			return if start and to then (to - start) * 4 else Vector2.zero
		end
		local arm = armOf(band).CFrame
		local stud, up = 1 / pen:_size(from, 1), onScreen(arm.UpVector)
		pull = { band = band, from = mouse, by = 0, stud = stud,
			up = if up.Magnitude < stud * 0.15 then Vector2.new(0, -stud) else up, aside = onScreen(arm.LookVector), palm = onScreen(palm(band)),
			start = arrow or if UserInputService:IsKeyDown(Enum.KeyCode.LeftControl) or UserInputService:IsKeyDown(Enum.KeyCode.RightControl) then "bend" else nil }
		if arrow and ringed then
			local close, spread = axesOf(band)
			dial:grab(arrow, mouse)
			pull.ring = { close = close, spread = spread }
		end
	end
	hold.InputBegan:Connect(function(input)
		if input.UserInputType == Enum.UserInputType.MouseButton1 then
			mouse = Vector2.new(input.Position.X, input.Position.Y)
			press()
		end
	end)

	local function release()
		local now = pull
		pull = nil
		dial:drop()
		if not now or not now.way then
			drag = nil -- a click: nothing to key
		elseif now.way == "out" and drag then
			-- in or out, nothing between: a hand half out of its arm is no pose to go on from
			local was, out = drag.out[now.band.side], now.by >= 0.5
			standAs(drag.fingers, if out then drag.hands else nil)
			if out == was then
				pcall(drag.animator.pose, drag.fingers, true)
				drag = nil
			else
				finish(if out then "Out of the arm" else "In the arm")
			end
		else
			finish(if now.way == "spread" and not now.band.finger then "Fingers spread" else string.format(SAYS[now.way :: string], now.band.finger or WHOLE))
		end
	end

	-- What the mouse is on: an arrow or a ring before a band, and a band before the ball inside the rings.
	local function find(): (Band?, string?)
		local best: Band?, way: string?, near = nil, nil, math.huge
		local ball = false
		local eye = workspace.CurrentCamera.CFrame.Position
		local function try(band: Band, from: Vector3, to: Vector3, of: string?)
			local a, b = pen:_screen(from), pen:_screen(to)
			local distance = if a and b then JointView.toLine(mouse, a, b) else math.huge
			local far = distance + (from - eye).Magnitude * BEHIND
			if distance < NEAR and far < near then
				best, way, near = band, of, far
			end
		end
		if picked and grown > 0.5 then
			local on = if ringed then dial:find(mouse) else nil
			ball = on == "free"
			if on and not ball then
				best, way = picked, on
			end
			for of in pairs(if ringed then {} :: any else WAYS) do
				if has(picked, of) then
					local from, to = ends(picked, of)
					try(picked, from:Lerp(to, 0.25), to, of)
				end
			end
		end
		for _, band in ipairs(if best then {} else bands) do
			if band.shown and band.holder.Parent then
				local spots = corners(band)
				for i = 1, 4 do
					try(band, spots[i], spots[i % 4 + 1])
				end
			end
		end
		if ball and not best then
			best, way = picked, "free"
		end
		if best and JointView.covered(deps.core, mouse, hold) then
			return nil, nil
		end
		return best, way
	end

	local putAway: () -> ()
	local function frame(passed: number)
		local function towards(now: number, goal: number, speed: number): number -- (soft at its end)
			local next = now + (goal - now) * math.min(1, passed * speed)
			return if math.abs(goal - next) < 0.01 then goal else next
		end
		seen = towards(seen, if leaving then 0 else 1, 14)
		if leaving and seen == 0 then
			putAway()
			return
		end
		mouse = UserInputService:GetMouseLocation()
		if pull then
			pulled()
		elseif leaving then
			under, arrow = nil, nil
		else
			under, arrow = find()
		end
		if animated and animated.fade and animated.arrows then
			-- (near the mouse they show: what can't be seen could still be grabbed)
			local use = not leaving and (pull or under or picked)
			if use and not pull and not under then
				local at, reach = animated.arrows()
				local spot = if at then pen:_screen(at) else nil
				use = not (spot and (mouse - spot).Magnitude < (reach :: number) / pen:_size(at :: Vector3, 1) + 30)
			end
			local next = towards(dimmed, if use then 1 else 0, 18)
			if next ~= dimmed or next > 0 then
				dimmed = next
				pcall(animated.fade, dimmed)
			end
		end
		for side, goal in pairs(slides) do
			slid[side] = towards(slid[side], goal, if pull then 60 else 14)
		end
		if picked and not picked.shown then
			picked = nil
		end
		if not pull and animated and animated.turning then
			local ok, now = pcall(animated.turning) -- (Moon's own R: the bands go along)
			turning = if ok and now ~= nil then now else turning
		end
		grown = towards(grown, if picked and picked == lit and turning == ringed then 1 else 0, 18)
		if grown == 0 then
			lit, ringed = picked, turning
		end
		for i, band in ipairs(bands) do
			local hot = band == under or band == picked
			band.glow = towards(band.glow, if hot then 1 else 0, 18)
			local spots = if band.shown then corners(band) else nil
			for k = 1, 4 do
				local key = LINES[i][k]
				if spots then
					local color = COLORS[band.side][1]:Lerp(COLORS[band.side][2], band.glow)
					pen:_line(key, spots[k], spots[k % 4 + 1], color, 3 + 2 * band.glow, if hot then 5 else 4)
				end
				if pen.draws[key] then
					pen.draws[key].Visible, pen.draws[key].Transparency = spots ~= nil, 1 - seen
				end
			end
		end
		for way, color in pairs(WAYS) do
			local there = lit ~= nil and not ringed and grown > 0.02 and has(lit :: Band, way)
			if there then
				local from, to = ends(lit :: Band, way)
				local hot = arrow == way or pull ~= nil and pull.way == way
				local tip = pen:_draw(way .. "Tip", "ConeHandleAdornment")
				color = if hot then color:Lerp(Color3.new(1, 1, 1), 0.45) else color
				pen:_line(way, from, to, color, if hot then 5 else 3, 6)
				tip.CFrame, tip.Color3, tip.ZIndex = CFrame.lookAlong(to, to - from), color, 6
				tip.Height, tip.Radius = pen:_size(to, 18), pen:_size(to, 6)
			end
			for _, key in ipairs({ way, way .. "Tip" }) do
				if pen.draws[key] then
					pen.draws[key].Visible, pen.draws[key].Transparency = there, 1 - seen * grown
				end
			end
		end
		if lit ~= nil and ringed and grown > 0.02 and (lit :: Band).shown then
			standDial(lit :: Band)
			dial:draw(seen * grown, arrow)
		else
			dial:hide()
		end
		sheet.Enabled = under ~= nil
		if under then
			local corner = sheet.AbsolutePosition
			hold.Position = UDim2.fromOffset(mouse.X - corner.X, mouse.Y - corner.Y)
			local does = if pull then pull.way else arrow
			local at = middle(under).Position
			local below = pen:_size(at, 20) -- (clear of the arrows, and of the rings)
			if ringed and under == lit then
				below += dial:reach()
			end
			at = (if ringed and under == lit then dial.at else at) - workspace.CurrentCamera.CFrame.UpVector * below
			local far = if pull and pull.ring and pull.way then string.format(", %d°", math.round(pull.by)) else ""
			pen:_label("name", at, (under.finger or WHOLE) .. (if does then ": " .. DOES[does] .. far elseif under == picked then (if turning then ", R to move" else ", R to turn") else ""), UI.C.text, false)
		end
		if pen.draws.name then
			pen.draws.name.Enabled = under ~= nil
		end
	end

	local function giveBack()
		if animated and animated.handles then
			pcall(animated.handles, true)
			if animated.fade then
				pcall(animated.fade, 0)
			end
			dimmed = 0
			given = animated.id
		end
		animated = nil
	end

	function putAway()
		release()
		giveBack()
		for _, link in ipairs(links) do
			link:Disconnect()
		end
		for _, drawn in pairs(pen.draws) do
			drawn:Destroy()
		end
		pen.draws = {}
		links, bands, on, under, arrow, picked, lit = {}, {}, nil, nil, nil, nil, nil
		grown, seen, leaving = 0, 0, false
		sheet.Enabled = false
	end

	local function bring(folder: Folder, fingers: { Finger })
		on = folder
		local byName = {}
		for _, each in ipairs(fingers) do
			byName[each.joint.Name] = each
		end
		for _, each in ipairs(fingers) do
			local band = HandsNumbers.bands[each.joint.Name]
			local piece = each.joint.Part1
			local bends = if string.find(each.joint.Name, "Thumb") then byName[each.side .. "HandThumb2"] else each -- (the thumb's tip)
			if band and piece then
				add(each.side, string.match(each.joint.Name, "Hand(%a+)"), piece, each.c1 * (band[1].Rotation + band[1].Position * each.size), band[2] * each.size, band[3] * each.size,
					each.size, { bends.joint.Part1, bends.c1 }, each.c1)
			end
		end
		for side in pairs(COLORS) do
			local arm = (folder.Parent :: any)[side .. " Arm"] :: BasePart
			local seat, large = Hands.seat(arm)
			local fits = large / (arm.Size.Y / 2)
			add(side, nil, arm, seat * CFrame.new(0, CUFF_UP * large, 0), CUFF * arm.Size.X * fits, CUFF * arm.Size.Z * fits, arm.Size.Y / 2)
		end
		table.insert(links, UserInputService.InputEnded:Connect(function(input)
			if input.UserInputType == Enum.UserInputType.MouseButton1 and pull then
				mouse = Vector2.new(input.Position.X, input.Position.Y)
				pulled()
				release()
			end
		end))
		-- Moon selects what an undo changed: its rings would come up over the bands.
		table.insert(links, UserInputService.InputBegan:Connect(function(input)
			if (input.KeyCode == Enum.KeyCode.Z or input.KeyCode == Enum.KeyCode.Y) and animated and animated.letGo and not theirs then
				task.delay(0.05, animated.letGo)
			end
		end))
		-- R: from arrows to rings and back. A band that was clicked takes it, or one under the mouse while nothing else is
		-- selected; any other time it is the animator's alone.
		table.insert(links, UserInputService.InputBegan:Connect(function(input)
			if input.KeyCode ~= Enum.KeyCode.R or pull or leaving or UserInputService:GetFocusedTextBox()
				or UserInputService:IsKeyDown(Enum.KeyCode.LeftControl) or UserInputService:IsKeyDown(Enum.KeyCode.RightControl) then
				return
			end
			local its = animated
			local band = picked or (if theirs or its and its.stay then nil else under)
			if not band then
				return
			end
			picked = band
			if its and its.turning and its.switch then
				local was = turning
				task.delay(0.05, function() -- (Moon switches by itself while its window has the keys)
					local ok, now = pcall(its.turning :: any)
					if ok and now == was then
						pcall(its.switch :: any)
					end
				end)
			else
				turning = not turning
				if its and its.stay then
					task.defer(pcall, its.stay)
				end
			end
		end))
		-- A click on anything else in the view is for the animator there, or for nothing: the arrows go.
		table.insert(links, UserInputService.InputBegan:Connect(function(input)
			if input.UserInputType == Enum.UserInputType.MouseButton1 and picked and not pull then
				mouse = Vector2.new(input.Position.X, input.Position.Y)
				if not find() and not JointView.covered(deps.core, mouse, hold) then
					picked = nil
				end
			end
		end))
		table.insert(links, RunService.RenderStepped:Connect(frame))
	end

	-- They are on the hands while an animation of the rig is open in Moon or Eclipse, and on the Hands card. The sliders follow
	-- the hands: a playhead that moves, an undo, a joint turned by hand.
	local function follow()
		local model = deps.model()
		local folder = if model and model.Parent and deps.gui.Enabled then Hands.of(model) else nil
		local card = hud.openId == "hands"
		local fingers = if folder and not (hud.openId == "driver" or hud.openId == "joints") then Hands.joints(model) else {}
		local animator = if #fingers > 0 then Animators.of(deps.core, model, fingers[1].joint) else nil
		if animator and animator.lost then
			animator = nil
		end
		if on and (not on.Parent or on ~= folder and folder) then
			putAway()
		end
		leaving = on ~= nil and (#fingers == 0 or not wanted or not (card or animator))
		if not on and #fingers > 0 and wanted and (card or animator) then
			bring(folder :: Folder, fingers)
		end
		if on and not leaving then
			if animated and not (animator and animator.name == animated.name) then
				giveBack() -- (from Moon to Eclipse, or the other way)
			end
			if animator and animator.handles then
				animated = animator
				pcall(animator.handles, false)
				theirs = animator.picked ~= nil and select(2, pcall(animator.picked)) == true
				if theirs and not pull then
					picked = nil -- something was selected there since
				end
			end
		else
			giveBack()
			if not wanted and animator and animator.id and animator.id ~= given then
				animated = animator -- (saved with its boxes away, when the bands were on)
				giveBack()
			end
		end
		if #fingers == 0 then
			return
		end
		local hands, out = handsNow(fingers)
		for _, band in ipairs(bands) do
			band.shown = band.finger == nil or out[band.side] == true
		end
		for side, hand in pairs(hands) do
			slides[side] = if out[side] then HandsPose.bent(hand) else 0
		end
		if card then
			local hand = hands[if handSide == "Left" then "Left" else "Right"]
			showClose(math.round(HandsPose.closed(hand) * 100))
			showSpread(math.round(HandsPose.spread(hand)))
		end
	end

	------------------------------------------------------------------------------------------------ the card
	local poseSec = hud:block(deps.tool, "Ready poses", 250)
	UI.segments(poseSec, { { id = "Left", label = "Left" }, { id = "Both", label = "Both" }, { id = "Right", label = "Right" } }, handSide, function(id)
		handSide = id
	end)
	local function poseHands(name: string?)
		local animator, fingers = openHands(handSide)
		if not animator then
			return
		end
		standAs(fingers, if name then { Left = HandsPose.ready(name), Right = HandsPose.ready(name) } else nil)
		keyHands(animator, fingers, name or "In the arm")
	end
	for first = 1, #HandsPose.POSES, 3 do
		local poseRow = UI.row(poseSec, 3)
		for index = first, first + 2 do
			UI.button(poseRow, HandsPose.POSES[index], function()
				poseHands(HandsPose.POSES[index])
			end)
		end
	end
	UI.button(poseSec, "In the arm", function()
		poseHands(nil)
	end)
	UI.hint(poseSec, "Each is a key at the playhead in Moon or Eclipse. Key In the arm, then a pose later: the hand comes out.")

	local wholeSec = hud:block(deps.tool, WHOLE, 220)
	local refused = false
	local function slider(label: string, low: number, high: number, format: string, change: (HandsPose.Hand, number) -> HandsPose.Hand): (number) -> ()
		return UI.slider(wholeSec, label, low, high, 1, 0, format, function(value)
			if not drag and not refused then
				refused = not begin(handSide) -- (said once, not at every move)
			end
			show(function(hand)
				return change(hand, value)
			end)
		end, function()
			finish(if label == "Close" then "Whole hand closed" else "Fingers spread")
			refused = false
		end)
	end
	showClose = slider("Close", 0, 100, "%d%%", function(hand, value)
		return HandsPose.close(hand, value / 100)
	end)
	showSpread = slider("Spread", -25, 25, "%d°", function(hand, value)
		return HandsPose.fan(hand, value)
	end)
	UI.switch(wholeSec, "Show the bands", wanted, function(yes)
		wanted = yes
		deps.save("HandBands", yes)
	end)
	local bandSec = hud:block(deps.tool, "The bands on the hand", 250)
	UI.hint(bandSec, "Pull one in the view. Up the arm closes, along the row goes sideways, to the palm bends.")
	UI.hint(bandSec, "Click one for arrows. Red bends, green goes sideways. Blue, on the big band, puts the hand in its arm.")
	UI.hint(bandSec, "R switches to rings and back. Red closes, green goes sideways, inside them it rolls freely. Ctrl: 5° at a time. In Moon it is Moon's own R.")
	UI.hint(bandSec, "Letting go keys it. A click elsewhere is Moon's or Eclipse's again.")

	task.spawn(function()
		while deps.gui.Parent do
			task.wait(0.25)
			if not drag then
				local ok, why = pcall(follow)
				if not ok and on then
					warn("Mastery, the hands' bands: " .. tostring(why))
					pcall(putAway)
				end
			end
		end
	end)

	return {
		holds = function(): boolean -- a click in the view that is for a band
			return under ~= nil or pull ~= nil
		end,
		close = function()
			putAway()
			sheet:Destroy()
			pen.folder:Destroy()
		end,
	}
end

return Tool
