--!strict
-- Hit check (shares Anim's tile): a player stands in front of the rig, and you see which frames of the animation reach it.
-- Drawn over the view only: nothing is put in the place, but for the event when you press that button.

local HitCheck = require(script.Parent.HitCheck)
local UI = require(script.Parent.UI)

local HitTool = {}

local RED, PALE, YELLOW = Color3.fromHex("ff5a4d"), Color3.fromHex("cfd8e6"), UI.HIT
local AUTO = "The fastest part"

-- deps: hud, gui, preview, say, record, rig() -> its Rig, ready() -> bool (the animation is loaded, not another preview),
-- sequence() -> what plays, fps(), mark(time) -> puts the event on it
function HitTool.new(deps: any): any
	local C = UI.C
	local hud, preview = deps.hud, deps.preview
	local tool = hud:tool("hit", "Hit")
	local self: any = { tool = tool }

	local picked = nil :: string? -- the label of what hits; nil: found by itself
	local away, side, more = 4, 0, 0
	local on = false
	local sample = nil :: HitCheck.Sample?
	local sampleOf, sampleRig = nil :: any, nil :: any
	local spans, hits = {}, {} :: { [number]: boolean }
	local busy = false

	------------------------------------------------------------------------------------------------ drawing
	local folder = Instance.new("Folder")
	folder.Name = "HitCheck"
	folder.Parent = deps.gui
	local function adornment(class: string): any
		local made = Instance.new(class) :: any
		made.Archivable = false
		made.Adornee = workspace.Terrain
		made.Visible = false
		made.Parent = folder
		return made
	end
	local body, blade = {}, {} :: { any }
	for index, piece in ipairs(HitCheck.PLAYER) do
		body[index] = adornment("BoxHandleAdornment")
		body[index].Size, body[index].Color3 = piece[3] - Vector3.one * 0.03, PALE
		body[index].Transparency = 0.25
	end
	local path, struck = adornment("WireframeHandleAdornment"), adornment("WireframeHandleAdornment")
	for order, line in ipairs({ path, struck }) do
		line.AlwaysOnTop, line.ZIndex, line.Thickness = true, order, if order == 1 then 3 else 6
	end
	path.Color3, struck.Color3 = Color3.new(1, 1, 1), YELLOW

	local function hide()
		for _, inst in ipairs(folder:GetChildren()) do
			(inst :: any).Visible = false
		end
	end

	local function root(): CFrame
		return (sampleRig.root.inst :: BasePart).CFrame
	end

	local function showAt(seconds: number) -- the player and the hitter as they are now
		if not on or not sample or sampleRig ~= deps.rig() then
			return hide()
		end
		local index = math.clamp(math.round(seconds / math.max(sample.length, 1e-3) * (#sample.times - 1)) + 1, 1, #sample.times)
		local from, player = root(), HitCheck.stand(sample, away, side)
		local struckNow = if hits[index] then HitCheck.at(sample, index, player, more) else {}
		for number, piece in ipairs(HitCheck.PLAYER) do
			body[number].CFrame = from * player * CFrame.new(piece[2])
			body[number].Color3 = if struckNow[number] then RED else PALE
			body[number].Visible = true
		end
		for number, cf in ipairs(sample.places[index]) do
			blade[number] = blade[number] or adornment("BoxHandleAdornment")
			local box = blade[number]
			box.CFrame, box.Size = from * cf, (sample.halves[number] + Vector3.one * more) * 2
			box.Color3, box.Transparency = if hits[index] then RED else YELLOW, 0.5
			box.Visible = true
		end
		for number = #sample.places[index] + 1, #blade do
			blade[number].Visible = false
		end
		-- (lines are drawn from the adornment's own place, so they go along when the rig is moved)
		path.CFrame, struck.CFrame = from, from
		path.Visible, struck.Visible = true, true
	end

	local function drawPath()
		path:Clear()
		struck:Clear()
		if not sample then
			return
		end
		local plain, yellow = {}, {}
		for index = 2, #sample.tips do
			local list = if hits[index] or hits[index - 1] then yellow else plain
			table.insert(list, sample.tips[index - 1])
			table.insert(list, sample.tips[index])
		end
		for line, points in pairs({ [path] = plain, [struck] = yellow }) do
			if #points > 0 then
				line:AddLines(points)
			end
		end
	end

	------------------------------------------------------------------------------------------------ the card
	local whatBlock = hud:block(tool, "What hits", 230)
	local whoBlock = hud:block(tool, "Who stands there", 240)
	local whenBlock, whenHead = hud:block(tool, "When it hits", 330)
	local strip, result, markButton

	local function describe()
		if not sample then
			result.Text = "Play an animation first, then come back here."
			markButton.Visible = false
			return
		end
		local fps = deps.fps()
		local reach = HitCheck.reach(sample, side, more)
		local far = if reach then string.format("It reaches %.1f studs.", reach) else "It reaches nobody on that side."
		if #spans == 0 then
			result.Text = "Misses. " .. far
		else
			local parts = {}
			for index, span in ipairs(spans) do
				if index > 3 then
					table.insert(parts, "…")
					break
				end
				local first, last = math.ceil(span[1] * fps - 0.01), math.floor(span[2] * fps + 0.01)
				table.insert(parts, if last > first then string.format("%d to %d", first, last) else tostring(math.max(first, 0)))
			end
			result.Text = string.format("Hits on frame %s. %s", table.concat(parts, ", "), far)
		end
		markButton.Visible = #spans > 0
	end

	local function measure() -- where the player stands or how big the hitter is changed
		spans, hits = {}, {}
		if sample then
			spans, hits = HitCheck.spans(sample, HitCheck.stand(sample, away, side), more)
			strip.set(spans, sample.length)
			strip.at(preview.time)
		else
			strip.set({}, 0)
		end
		drawPath()
		describe()
		showAt(preview.time)
	end

	local function hitterFor(rig: any): HitCheck.Hitter?
		local list = HitCheck.hitters(rig)
		if picked then
			for _, hitter in ipairs(list) do
				if hitter.label == picked then
					return hitter
				end
			end
			picked = nil -- it isn't on this rig
		end
		local first = list[1]
		if first and not first.bone and not rig.byInst[first.parts[1]] then
			return first -- what it holds
		end
		local best, fastest = first, 0
		for _, hitter in ipairs(list) do
			local speed = HitCheck.speed(HitCheck.sample(preview, rig, hitter, 8))
			if speed > fastest + 0.01 then
				best, fastest = hitter, speed
			end
		end
		return best
	end

	local showHitter: (string) -> ()
	local function follow() -- the animation, the rig or the hitter changed
		if not on or busy then
			return
		end
		local rig, sequence = deps.rig(), deps.sequence()
		if not rig or not sequence or not deps.ready() then
			sample, sampleOf, sampleRig = nil, nil, nil
			showHitter(picked or AUTO)
			return measure()
		end
		busy = true
		task.spawn(function()
			local ok, err = pcall(function()
				if preview:wait() and deps.sequence() == sequence and deps.rig() == rig then
					local hitter = hitterFor(rig)
					sample = if hitter then HitCheck.sample(preview, rig, hitter, deps.fps()) else nil
					sampleOf, sampleRig = sequence, rig
					showHitter(if hitter then hitter.label else AUTO)
				end
			end)
			busy = false
			if not ok then
				sample, sampleOf, sampleRig = nil, sequence, rig -- (not again by itself)
				deps.say("Could not follow it: " .. tostring(err), true)
			end
			measure()
			if on and (deps.sequence() ~= sampleOf or deps.rig() ~= sampleRig) then
				follow() -- another one came while this one was measured
			end
		end)
	end
	self.follow = follow

	showHitter = UI.dropdown(whatBlock, AUTO, function()
		local names, rig = { AUTO }, deps.rig()
		for _, hitter in ipairs(if rig then HitCheck.hitters(rig) else {}) do
			if not table.find(names, hitter.label) then
				table.insert(names, hitter.label)
			end
		end
		return names
	end, function(name)
		picked = if name == AUTO then nil else name
		follow()
	end)
	UI.slider(whatBlock, "Bigger", 0, 3, 0.1, 0, "%.1f", function(value)
		more = value
		measure()
	end)
	UI.text(whatBlock, "Bigger: as your game's hitbox is.", { color = C.dim })
	UI.slider(whoBlock, "Away", 1, 15, 0.25, away, "%.2f", function(value)
		away = value
		measure()
	end)
	UI.slider(whoBlock, "Side", -8, 8, 0.25, side, "%.2f", function(value)
		side = value
		measure()
	end)
	UI.text(whoBlock, "Studs, from middle to middle.", { color = C.dim })
	strip = UI.strip(whenBlock, function(seconds)
		if deps.ready() then
			preview:seek(seconds)
		end
	end)
	result = UI.text(whenBlock, "", { wrap = true })
	local row = UI.row(whenBlock, 2)
	UI.button(row, "Play or pause", function()
		local fresh = preview.track == nil
		if deps.ready(true) then
			if fresh then
				follow() -- loading already started it
			else
				preview:press(false)
			end
		end
	end)
	markButton = UI.button(row, "Add a hit event", function()
		if sample and spans[1] then
			local fps = deps.fps()
			local frame = math.ceil(spans[1][1] * fps - 0.01)
			deps.mark(math.min(frame / fps, sample.length), frame)
		end
	end, "main")
	self.head = whenHead

	function self.tick(seconds: number)
		if on then
			strip.at(seconds)
			showAt(seconds)
		end
	end
	function self.open(yes: boolean)
		if on ~= yes then
			on = yes
			if on then
				follow()
			else
				hide()
			end
		end
	end
	function self.close()
		folder:Destroy()
	end
	describe()
	return self
end

return HitTool
