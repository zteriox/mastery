--!strict
-- Blend (shares Anim's tile): two of the rig's saved animations together, as the game would play them: a slash on top of
-- a walk, or an idle that goes over into a run. Shows which one moves each part, and changes what decides it: the
-- priority, which is on the clip.

local Blend = require(script.Parent.Blend)
local Preview = require(script.Parent.Preview)
local UI = require(script.Parent.UI)

local BlendTool = {}

local PRIORITIES = { { id = "Idle", label = "Idle" }, { id = "Movement", label = "Move" }, { id = "Action", label = "Action" }, { id = "Core", label = "Core" } }

-- deps: hud, preview, say, record, model(), rig(), saved() -> its clips, changed() (a clip's priority), loop
function BlendTool.new(deps: any): any
	local C = UI.C
	local hud, preview = deps.hud, deps.preview
	local tool = hud:tool("blend", "Blend")
	local self: any = { tool = tool, on = false } -- on: this is what the preview is playing

	local under, over = nil :: KeyframeSequence?, nil :: KeyframeSequence?
	local into, fade, loop = false, 0.1, true
	local function alive(clip: KeyframeSequence?): KeyframeSequence?
		return if clip and table.find(deps.saved(), clip) then clip else nil
	end

	local clipBlock = hud:block(tool, "Two saved clips", 230)
	local howBlock = hud:block(tool, "How", 250)
	local timeBlock = hud:block(tool, "Timeline", 340)
	local whoBlock, whoHead = hud:block(tool, "Who moves what", 240)

	local load: (boolean?) -> ()
	local showUnder, showOver, showUnderPriority, showOverPriority
	local function names(): { string }
		local list = {}
		for index, clip in ipairs(deps.saved()) do
			table.insert(list, index .. ". " .. clip.Name)
		end
		if #list == 0 then
			deps.say("Save two animations on this rig first.", true)
		end
		return list
	end
	local function clipOf(label: string): KeyframeSequence?
		return deps.saved()[tonumber(string.match(label, "^(%d+)%.")) or 0]
	end
	showUnder = UI.dropdown(clipBlock, "Under: pick one", names, function(label)
		under = clipOf(label)
		load()
	end)
	showOver = UI.dropdown(clipBlock, "On top: pick one", names, function(label)
		over = clipOf(label)
		load()
	end)

	UI.segments(howBlock, { { id = "top", label = "Once on top" }, { id = "into", label = "One into other" } }, "top", function(id)
		into = id == "into"
		load(true)
	end)
	UI.slider(howBlock, "Fade", 0, 1, 0.05, fade, "%.2fs", function(value)
		fade = value
		load(true)
	end)
	UI.text(howBlock, "0.10 is what Play() does by itself.", { color = C.dim })

	local player = UI.player(timeBlock, loop, {
		press = function(back)
			if self.on then
				preview:press(back)
			else
				load()
			end
		end,
		seek = function(seconds)
			if self.on then
				preview:seek(seconds)
			end
		end,
		ends = function(last)
			if self.on then
				preview:seek(if last then preview.length else 0)
			end
		end,
		loop = function(yes)
			loop = yes
			if self.on then
				preview.loop = yes
			end
		end,
	})
	local note = UI.text(timeBlock, "", { color = C.dim })
	player.set(0, 0, false, false, 60)

	local function priority(which: () -> KeyframeSequence?): (string) -> ()
		return function(id)
			local clip = which()
			if clip and clip.Priority.Name ~= id then
				deps.record("priority of " .. clip.Name, function()
					clip.Priority = (Enum.AnimationPriority :: any)[id]
				end)
				deps.say(clip.Name .. " is saved as " .. id .. " now.")
				deps.changed()
			end
			load(true)
		end
	end
	local rankBlock = hud:block(tool, "Priority, in the same order", 290)
	showUnderPriority = UI.segments(rankBlock, PRIORITIES, "Movement", priority(function()
		return alive(under)
	end))
	showOverPriority = UI.segments(rankBlock, PRIORITIES, "Action", priority(function()
		return alive(over)
	end))
	UI.text(rankBlock, "The higher one takes a part both move.", { color = C.dim })

	local list = UI.scroll(whoBlock, 1, 22)
	local function showWho()
		for _, child in ipairs(list:GetChildren()) do
			if child:IsA("GuiObject") then
				child:Destroy()
			end
		end
		whoHead.title.Text = "Who moves what"
		note.Text = ""
		local low, high, rig = alive(under), alive(over), deps.rig()
		if not (low and high and rig) then
			return
		end
		local channels = {}
		for _, channel in ipairs(rig:channels()) do
			table.insert(channels, channel.name)
		end
		local counts = { under = 0, over = 0, both = 0, none = 0 }
		for _, entry in ipairs(Blend.winners(low, high, into, channels)) do
			counts[entry.who] += 1
			local line = Instance.new("Frame")
			line.BackgroundTransparency = 1
			line.Parent = list
			local nameLabel = UI.text(line, entry.name, {})
			nameLabel.Size = UDim2.new(0.5, 0, 1, 0)
			local who = UI.text(line, if entry.who == "over" then high.Name elseif entry.who == "under" then low.Name
				elseif entry.who == "both" then "half each" else "goes to rest",
				{ color = if entry.who == "over" then C.accent elseif entry.who == "under" then C.btnText else Color3.fromHex("f5978c"),
					align = Enum.TextXAlignment.Right })
			who.Size, who.Position = UDim2.new(0.5, -8, 1, 0), UDim2.fromScale(0.5, 0)
		end
		note.Text = if not into and counts.over == 0 and counts.both == 0 then high.Name .. " never shows: its priority is too low."
			elseif counts.both > 0 then "The same priority: Roblox mixes them half and half."
			elseif into and counts.none > 0 then string.format("%d parts go to rest: %s doesn't key them.", counts.none, high.Name)
			else ""
	end

	load = function(keepTime: boolean?)
		local model, low, high = deps.model(), alive(under), alive(over)
		showUnder((if into then "From: " else "Under: ") .. (if low then low.Name else "pick one"))
		showOver((if into then "To: " else "On top: ") .. (if high then high.Name else "pick one"))
		if low then
			showUnderPriority(low.Priority.Name)
		end
		if high then
			showOverPriority(high.Priority.Name)
		end
		showWho()
		if not (model and low and high) then
			if self.on then
				preview:stop()
			end
			return
		end
		local length, places, starts, ends = Blend.plan(Preview.lengthOf(low), Preview.lengthOf(high), into, fade)
		local ok, err = pcall(function()
			preview:loadTogether(model, { low, high }, places, length, keepTime and self.on)
		end)
		if not ok then
			deps.say("Preview failed: " .. tostring(err), true)
			return
		end
		self.on = true
		preview.loop = loop
		player.setKeys({ starts, ends }, length)
	end

	-- the first two that make sense: something that moves about, and the one that was picked or the highest
	local function guess()
		local clips = deps.saved()
		under, over = alive(under), alive(over)
		if #clips < 2 then
			return
		end
		local sorted = table.clone(clips)
		local function rank(clip: KeyframeSequence): number -- a walk rather than an idle under it
			return if clip.Priority == Enum.AnimationPriority.Movement then -1 else Blend.rank(clip.Priority)
		end
		table.sort(sorted, function(one, other)
			return rank(one) < rank(other)
		end)
		if not over then
			over = if sorted[#sorted] ~= under then sorted[#sorted] else sorted[1]
		end
		if not under then
			under = if sorted[1] ~= over then sorted[1] else sorted[2]
		end
	end

	function self.tick(seconds: number, length: number, playing: boolean, back: boolean)
		if self.on then
			player.set(seconds, length, playing, back, 60)
		end
	end
	function self.stopped() -- the preview plays something else, or nothing
		if self.on then
			self.on = false
			player.set(0, 0, false, false, 60)
		end
	end
	function self.open(yes: boolean)
		if yes then
			guess()
			load()
			if #deps.saved() < 2 then
				note.Text = "Save two animations on this rig first."
			end
		elseif self.on then
			preview:stop()
		end
	end
	return self
end

return BlendTool
