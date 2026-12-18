--!strict
-- Mastery for Roblox Studio: the Studio half of Mastery's Roblox panel in Blender.
-- Sync: pick a Blender armature, pull its animation (or live sync it), preview it on the selected rig,
--       send a Studio animation back to Blender.
-- Save: play it (scrub, reverse, loop, speed), pick which bones it moves, save it under the rig's AnimSaves,
--       publish it, open a .rbxanim or pasted text.
-- Rig:  send the rig to Blender (or export it as .rbxm), add joints made in Blender, auto-weld a character, put a
--       sword or prop in a hand.
-- Joints: the rig's joints in the view: move, turn, mirror, join parts, what is wrong with it.
-- Avatar: load a Roblox user's avatar or a plain rig, spawn it, put it in a ViewportFrame, send it to Blender.
-- Speaks the same protocol as RBXMonkey's Blender add-on (Mastery's Roblox server is built on it).
-- Everyone whose work this is built on: Credits.lua.

local Selection = game:GetService("Selection")
local History = game:GetService("ChangeHistoryService")
local StudioService = game:GetService("StudioService")
local SerializationService = game:GetService("SerializationService")

local RunService = game:GetService("RunService")
local UserInputService = game:GetService("UserInputService")
local UI = require(script.UI)
local Hud = require(script.Hud)
local Icons = require(script.Icons)
local Rig = require(script.Rig)
local Connection = require(script.Connection)
local Preview = require(script.Preview)
local Weld = require(script.Weld)
local WeldPopup = require(script.WeldPopup)
local Dress = require(script.Dress)
local Sword = require(script.Sword)
local AvatarTab = require(script.AvatarTab)
local JointsTool = require(script.JointsTool)
local Credits = require(script.Credits)

UI.setTheme(tostring(plugin:GetSetting("RigKit_Theme") or "Gray"))
local C = UI.C
local PRIORITY = {
	Idle = Enum.AnimationPriority.Idle,
	Movement = Enum.AnimationPriority.Movement,
	Action = Enum.AnimationPriority.Action,
	Core = Enum.AnimationPriority.Core,
}

local function setting(key: string, default: any): any
	local ok, v = pcall(function()
		return plugin:GetSetting("RigKit_" .. key)
	end)
	if ok and v ~= nil then
		return v
	end
	return default
end
local function save(key: string, v: any)
	pcall(function()
		plugin:SetSetting("RigKit_" .. key, v)
	end)
end

local state = {
	port = tonumber(setting("Port", 31337)) or 31337,
	armature = setting("Armature", nil) :: string?,
	live = false,
	loop = setting("Loop", true) :: boolean,
	priority = setting("Priority", "Action") :: string,
	name = "",
	toOrigin = setting("ToOrigin", true) :: boolean,
	model = nil :: Model?,
	rig = nil :: any,
	source = nil :: KeyframeSequence?, -- the loaded animation, whole
	current = nil :: KeyframeSequence?, -- the same without the bones turned off: what plays, saves and publishes
	off = {} :: { [string]: boolean }, -- bones turned off
	fps = 60,
	bakeSpeed = false, -- save at the preview's speed
	hand = setting("Hand", "Right") :: string,
	animatable = setting("Animatable", false) :: boolean, -- props go on a Motor6D, so animations can move them
	handle = setting("HandlePart", true) :: boolean, -- an invisible handle part goes between the arm and the weapon
	handleName = setting("HandleName", "") :: string, -- "" = Handle, HandleL on the left
	light = setting("LightProps", true) :: boolean, -- props get no weight and no collisions
	bake = setting("Bake", false) :: boolean, -- To Blender sends a key on every frame
	picked = nil :: KeyframeSequence?, -- the saved animation last clicked
	weapon = nil :: Instance?,
}
local conn = Connection.new(state.port)
local preview = Preview.new()
preview.loop = state.loop

------------------------------------------------------------------------------------------------ the HUD
local ICON = "rbxassetid://126257493034151" -- logo/mastery-icon-32.png, on zter's Roblox account
local toolbar = plugin:CreateToolbar("Mastery")
local toggle = toolbar:CreateButton("RigKitOpen", "Mastery: show or hide its dock over the 3D view", ICON, "Mastery")
toggle.ClickableWhenViewportHidden = true

local CoreGui = game:GetService("CoreGui")
local left = CoreGui:FindFirstChild("RigKit")
if left then
	left:Destroy() -- from before the plugin was reloaded
end
local gui = Instance.new("ScreenGui")
gui.Name = "RigKit"
gui.ZIndexBehavior = Enum.ZIndexBehavior.Sibling
gui.DisplayOrder = 50
gui.Archivable = false
gui.Enabled = setting("Shown", true) and RunService:IsEdit() -- it edits the place, so it stays away from a running game
gui.Parent = CoreGui

local hud = Hud.new(gui, setting, save)
local function say(text: string, bad: boolean?)
	hud:say(text, bad)
end

local syncTool = hud:tool("sync", "Sync", Icons.sync, 1)
local playTool = hud:tool("play", "Play", Icons.play, 1)
local saveTool = hud:tool("save", "Save", Icons.save, 1)
local swordTool = hud:tool("sword", "Sword", Icons.sword, 2)
local rigTool = hud:tool("rig", "Rig", Icons.rig, 2)
local jointsAt = #hud.tools + 1 -- the Joints tool goes here, once what it needs is there
local avatarTool = hud:tool("avatar", "Avatar", Icons.avatar, 2)
local setupTool = hud:tool("setup", "Setup", Icons.setup, 3)

-- One undo step. Returns false, with the reason shown, when fn fails.
local function record(name: string, fn: () -> ()): boolean
	local id = History:TryBeginRecording("Mastery: " .. name)
	local ok, err = pcall(fn)
	if id then
		History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
			else Enum.FinishRecordingOperation.Cancel)
	end
	if not ok then
		say((tostring(err):gsub("^.-:%d+: ", "")), true)
	end
	return ok
end

local libraryShown: () -> () -- set by the Avatar card
-- the rig everything works on: whatever is selected, or one picked here from the rigs in the place
local rigsHere: { Model } = {}
local rigPick = hud:block(rigTool, "Rig", 220)
local showRig = UI.dropdown(rigPick, "Select a rig", function()
	rigsHere = {}
	local names = {}
	for _, d in ipairs(workspace:GetDescendants()) do
		if d:IsA("Model") and not d:IsA("WorldRoot") and Rig.isRig(d) then
			table.insert(rigsHere, d)
			table.insert(names, string.format("%d. %s", #rigsHere, d.Name))
			if #rigsHere >= 20 then
				break
			end
		end
	end
	return names
end, function(label)
	local model = rigsHere[tonumber(string.match(label, "^(%d+)%.")) or 0]
	if model and model.Parent then
		Selection:Set({ model }) -- the selection handler takes it from here
	end
end)

------------------------------------------------------------------------------------------------ rig pick
local function rigName(): string
	if not state.model then
		return "Select a rig"
	end
	return state.model.Name
end
local rigParts = UI.pair(rigPick, "Parts", "none", 46)
UI.text(rigPick, "Or click one in the Explorer.", { color = C.dim })

local blenderName = "Blender off"
local function showStatus()
	hud:status(if state.model then state.model.Name else "No rig", blenderName, conn.connected)
end

local refreshSaved: () -> () -- set below
local fillBones: ({ any }, { [string]: boolean }) -> ()
local setKeys: ({ number }, number) -> ()
local refreshHeld: () -> ()
local setArmatureText: (string) -> ()

-- The armature Mastery made from this rig (sending it names it so), if Blender has it: To / From Blender then mean
-- the rig that is selected.
local function followArmature()
	local want = state.model and "__" .. state.model.Name .. "_Armature"
	for _, a in ipairs(conn.armatures) do
		if a.name == want and state.armature ~= want then
			if state.live then
				return -- a running sync stays on what it was started with
			end
			state.armature = want
			save("Armature", want)
			setArmatureText(want :: string)
		end
	end
end

local function useModel(model: Model?)
	if model == state.model then
		return
	end
	preview:stop()
	state.model = model
	state.rig = nil
	state.source, state.current, state.off = nil, nil, {}
	setKeys({}, 0)
	if model then
		local ok, rig = pcall(Rig.new, model)
		if ok then
			state.rig = rig
		else
			say(tostring(rig), true)
		end
	end
	state.picked = nil
	showRig(rigName())
	rigParts.Text = if state.rig then tostring(state.rig:channelCount()) else "none"
	showStatus()
	followArmature()
	refreshHeld()
	fillBones(if state.rig then state.rig:channels() else {}, state.off)
	refreshSaved()
end

-- Read the rig again after its joints changed, keeping the loaded animation.
local function reloadRig()
	local model, source, off, picked = state.model, state.source, state.off, state.picked
	useModel(nil)
	useModel(model)
	state.source, state.off, state.picked = source, off, picked
	fillBones(if state.rig then state.rig:channels() else {}, off)
	refreshSaved()
end

Selection.SelectionChanged:Connect(function()
	for _, inst in ipairs(Selection:Get()) do
		local model = Rig.modelOf(inst)
		if model and model ~= state.weapon then
			useModel(model)
			return
		end
	end
end)

-- The Joints tool sits beside Rig on the dock; it is made here because it needs the rig functions above.
local joints = JointsTool.new(hud, {
	plugin = plugin, gui = gui, say = say, record = record, setting = setting, save = save,
	model = function()
		return state.model
	end,
	still = function()
		preview:stop()
	end,
	changed = reloadRig,
})
table.insert(hud.tools, jointsAt, table.remove(hud.tools) :: any)

local function needRig(): boolean
	if not state.rig then
		say("Select a rig in the Explorer first.", true)
		return false
	end
	return true
end

------------------------------------------------------------------------------------------------ playing
-- Play state.source without the bones that are off.
local function playSource(keepTime: boolean?)
	if not state.model or not state.source then
		return
	end
	local kfs = if next(state.off) then Rig.withBones(state.source, state.off) else state.source
	kfs.Loop = state.loop
	kfs.Priority = PRIORITY[state.priority] or Enum.AnimationPriority.Action
	state.current = kfs
	local ok, err = pcall(function()
		preview:load(state.model :: Model, kfs, keepTime)
	end)
	if not ok then
		say("Preview failed: " .. tostring(err), true)
		return
	end
	local times = {}
	for _, kf in ipairs(kfs:GetKeyframes()) do
		table.insert(times, (kf :: Keyframe).Time)
	end
	setKeys(times, preview.length)
end

local function play(kfs: KeyframeSequence, keepTime: boolean?)
	state.source = kfs
	playSource(keepTime)
end

local function loadData(data: any, keepTime: boolean?): boolean
	if not needRig() then
		return false
	end
	local ok, matched = pcall(function()
		return state.rig:load(data)
	end)
	if not ok then
		say("Could not read the animation: " .. tostring(matched), true)
		return false
	end
	if matched == 0 then
		say("None of the animation's bones are on " .. state.model.Name .. ".", true)
		return false
	end
	local info = type(data) == "table" and data.export_info
	state.fps = type(info) == "table" and tonumber(info.fps) or 60
	play(state.rig:toKeyframeSequence(state.loop, PRIORITY[state.priority]), keepTime)
	return true
end

------------------------------------------------------------------------------------------------ Sync
local linkBlock = hud:block(syncTool, "Blender", 160)
local sync = hud:block(syncTool, "Its armature", 230)
local moveBlock = hud:block(syncTool, "The animation", 170)
setArmatureText = UI.dropdown(sync, state.armature or "Connect first", function()
	local names = {}
	if conn.connected then
		conn:connect()
		for _, a in ipairs(conn.armatures) do
			table.insert(names, a.name)
		end
	end
	return names
end, function(name)
	state.armature = name
	save("Armature", name)
	if state.live then
		conn:stopLive()
		state.live = false
	end
end)

local setLive: (boolean) -> ()
local function startLive()
	if not (conn.connected and state.armature and needRig()) then
		if not conn.connected then
			say("Connect to Blender first.", true)
		elseif not state.armature then
			say("Pick an armature first.", true)
		end
		setLive(false)
		state.live = false
		return
	end
	state.live = true
	conn:startLive(state.armature :: string, function()
		return state.rig and state.rig:restCalibration()
	end, function(data)
		if state.live then
			loadData(data, true)
		end
	end, function(mode)
		if mode ~= "off" then
			say(if mode == "websocket" then "Live sync on." else "Live sync on (polling).")
		end
	end)
end
local showLink: (boolean) -> ()
local setConnected: (boolean) -> () -- set below
showLink = UI.switch(linkBlock, "Connect", false, function(on)
	setConnected(on)
end)
setLive = UI.switch(linkBlock, "Live sync", false, function(on)
	if on then
		startLive()
	else
		state.live = false
		conn:stopLive()
		say("Live sync off.")
	end
end)
UI.button(moveBlock, "From Blender", function()
	if not conn.connected then
		say("Connect to Blender first.", true)
		return
	end
	if not state.armature then
		say("Pick an armature first.", true)
		return
	end
	if not needRig() then
		return
	end
	say("Reading " .. state.armature .. "…")
	local ok, data = conn:fetch(state.armature :: string, state.rig:restCalibration())
	if not ok then
		say(tostring(data), true)
		return
	end
	if loadData(data) then
		say(string.format("Loaded %s (%.1fs).", state.armature :: string, state.rig.length))
	end
end, "main")
-- Send the loaded animation to the armature picked in Sync.
local function toBlender()
	if not conn.connected then
		say("Connect to Blender first.", true)
		return
	end
	if not state.armature then
		say("Pick an armature first.", true)
		return
	end
	local kfs = state.current
	if not kfs or not state.rig then
		say("Play an animation first (From Blender or a saved one).", true)
		return
	end
	local data = Rig.serialize(kfs, state.rig.isDeform)
	if not data then
		say("This animation has no poses.", true)
		return
	end
	if state.bake then
		if not preview.track then
			playSource()
		end
		local names = {}
		for _, kf in ipairs(data.kfs) do
			for name in pairs(kf.kf) do
				names[name] = true
			end
		end
		data = preview:bake(state.rig, names, conn.fps)
	end
	local ok, err = conn:send(state.armature :: string, data)
	say(if ok then string.format("Sent to %s (%d keyframes).", state.armature :: string, #data.kfs) else tostring(err), not ok)
end
UI.button(moveBlock, "To Blender", toBlender)
UI.switch(sync, "Send a key on every frame", state.bake, function(on)
	state.bake = on
	save("Bake", on)
end)

------------------------------------------------------------------------------------------------ player
local playTab = hud:block(playTool, "Timeline", 360)
local speedBlock = hud:block(playTool, "Speed", 260)
local boneBlock, boneHead = hud:block(playTool, "Bones", 260)

-- true when there is something to play; after Stop it loads the animation again
local function ready(): boolean
	if preview.track then
		return true
	end
	if state.source and state.model then
		playSource()
		return preview.track ~= nil
	end
	say("Nothing to play yet: From Blender, a saved animation, or Open .rbxanim.", true)
	return false
end

local player = UI.player(playTab, state.loop, {
	press = function(back)
		local fresh = preview.track == nil
		if ready() and not (fresh and not back) then -- loading already started it forwards
			preview:press(back)
		end
	end,
	seek = function(t)
		if preview.track then
			preview:seek(t)
		end
	end,
	ends = function(last)
		if ready() then
			preview:seek(if last then preview.length else 0)
		end
	end,
	loop = function(on)
		state.loop = on
		preview.loop = on
		save("Loop", on)
		for _, kfs in ipairs({ state.source, state.current }) do
			(kfs :: KeyframeSequence).Loop = on
		end
	end,
})
setKeys = player.setKeys
preview.onTick = function(t, len, playing, back)
	player.set(t, len, playing, back, state.fps)
end
player.set(0, 0, false, false, 60)

local showSpeed: (number) -> ()
local showSteps: (string) -> ()
local function setSpeed(v: number)
	preview.speed = v
	showSpeed(v)
	showSteps(string.format("%g", v))
end
showSpeed = UI.slider(speedBlock, "Speed", 0.05, 2, 0.05, 1, "%.2fx", setSpeed)
showSteps = UI.segments(speedBlock, { { id = "0.1", label = "0.1x" }, { id = "0.25", label = "0.25x" },
	{ id = "0.5", label = "0.5x" }, { id = "1", label = "1x" }, { id = "2", label = "2x" } }, "1", function(id)
	setSpeed(tonumber(id) :: number)
end)
UI.switch(speedBlock, "Save at this speed too", false, function(on)
	state.bakeSpeed = on
end)

local playRow = UI.row(playTab, 2)
UI.button(playRow, "Replay", function()
	if ready() then
		preview:replay()
	end
end)
-- Stop, and the rig back at rest, also from a pose Eclipse left in its joints (Ctrl+Z brings that one back). Eclipse
-- may still draw a few frames after the click that stops it, so for a moment whatever it sets is put back.
local resetting = 0
local function resetPose()
	preview:stop()
	local model = state.model
	if not model or not model.Parent or not next(Rig.leftPosed(model)) then
		return
	end
	local function rest(): boolean
		local posed = Rig.leftPosed(model)
		for joint, c0 in pairs(posed) do
			joint.C0 = c0
		end
		return next(posed) ~= nil
	end
	record("reset pose", function()
		rest()
	end)
	resetting += 1
	local mine, from, again = resetting, os.clock(), 0
	while mine == resetting and os.clock() - from < 0.6 do
		RunService.Heartbeat:Wait()
		again = if rest() then os.clock() else again
	end
	if mine == resetting and os.clock() - again < 0.1 then
		say("Eclipse Animator is still playing on " .. model.Name .. "; stop it there first.", true)
	end
end
UI.button(playRow, "Stop, reset pose", resetPose)

-- So does a click on the empty background of the 3D view: the sky, the terrain, the Baseplate or anything locked, but
-- not the rig, not a drag (a selection box, the camera), and not the dock or another plugin's buttons. While an
-- animation is open in Eclipse such a click is how you let go of a bone there, so its pose stays.
local pressed = nil :: { at: Vector3, selected: Instance? }?
local function isBackground(at: Vector3): boolean
	local ray = workspace.CurrentCamera:ViewportPointToRay(at.X, at.Y)
	local hit = workspace:Raycast(ray.Origin, ray.Direction * 10000)
	if not hit then
		return true
	end
	local p = hit.Instance :: BasePart
	return (p:IsA("Terrain") or p.Name == "Baseplate" or p.Locked)
		and not (state.model and p:IsDescendantOf(state.model))
end
UserInputService.InputBegan:Connect(function(input, taken)
	if input.UserInputType == Enum.UserInputType.MouseButton1 then
		pressed = if taken or not state.model then nil else { at = input.Position, selected = Selection:Get()[1] }
	end
end)
UserInputService.InputEnded:Connect(function(input)
	local from = pressed
	if input.UserInputType ~= Enum.UserInputType.MouseButton1 or not from then
		return
	end
	pressed = nil
	if (input.Position - from.at).Magnitude > 5 or not isBackground(from.at) then
		return
	end
	task.wait(0.05) -- Studio changes the selection after this
	local now = Selection:Get()[1]
	if now and now ~= from.selected and now.Name ~= "Baseplate" then
		return -- it picked something a ray can't hit
	end
	local model = state.model
	if preview.track then
		preview:stop()
	end
	if model and gui.Enabled and next(Rig.leftPosed(model)) and not Rig.eclipseEditing(CoreGui) then
		resetPose()
	end
end)

------------------------------------------------------------------------------------------------ Save
fillBones = UI.boneList(boneBlock, function(on, all)
	boneHead.title.Text = if all == 0 then "Bones" else string.format("Bones · %d of %d on", on, all)
end, function(off)
	state.off = off
	if state.source then
		playSource(true)
	end
end)

hud:pages(saveTool, { { id = "keep", label = "Save" }, { id = "bring", label = "Bring in" } }, "keep")
local saveTab = hud:block(saveTool, "This animation", 260, "keep")
local nameBox = UI.field(saveTab, "", "Animation name")
local showPriority = UI.segments(saveTab, { { id = "Idle", label = "Idle" }, { id = "Movement", label = "Move" },
	{ id = "Action", label = "Action" }, { id = "Core", label = "Core" } }, state.priority, function(id)
	state.priority = id
	save("Priority", id)
	for _, kfs in ipairs({ state.source, state.current }) do
		(kfs :: KeyframeSequence).Priority = PRIORITY[id]
	end
end)

local function animSaves(model: Model): Instance
	local f = model:FindFirstChild("AnimSaves")
	if not f then
		f = Instance.new("ObjectValue") -- what Roblox's Animation Editor uses
		;(f :: Instance).Name = "AnimSaves"
		;(f :: Instance).Parent = model
	end
	return f :: Instance
end

local function uniqueName(folder: Instance, base: string): string
	local nameNow, i = base, 1
	while folder:FindFirstChild(nameNow) do
		nameNow = base .. "_" .. i
		i += 1
	end
	return nameNow
end

local function savedCopy(): KeyframeSequence?
	if not state.current or not state.model then
		say("Play an animation first.", true)
		return nil
	end
	local kfs = (state.current :: KeyframeSequence):Clone()
	kfs.Loop = state.loop
	kfs.Priority = PRIORITY[state.priority]
	local base = if nameBox.Text ~= "" then nameBox.Text else (state.armature or "Animation")
	kfs.Name = uniqueName(animSaves(state.model :: Model), base)
	if state.bakeSpeed and preview.speed ~= 1 then
		Rig.retime(kfs, preview.speed)
	end
	return kfs
end

local saveRow = UI.row(saveTab, 2)
UI.button(saveRow, "Save to rig", function()
	local id = History:TryBeginRecording("Mastery: save animation")
	local kfs = savedCopy()
	if kfs then
		kfs.Parent = animSaves(state.model :: Model)
		say("Saved " .. kfs.Name .. " under " .. (state.model :: Model).Name .. ".AnimSaves.")
		refreshSaved()
	end
	if id then
		History:FinishRecording(id, Enum.FinishRecordingOperation.Commit)
	end
end, "main")
UI.button(saveRow, "Publish…", function()
	local kfs = savedCopy()
	if not kfs then
		return
	end
	kfs.Parent = animSaves(state.model :: Model)
	local before = Selection:Get()
	Selection:Set({ kfs })
	local ok, err = pcall(function()
		plugin:SaveSelectedToRoblox()
	end)
	Selection:Set(before)
	refreshSaved()
	say(if ok then "Kept " .. kfs.Name .. " in AnimSaves; finish the upload in Roblox's dialog." else tostring(err), not ok)
end)

local savedBlock, savedHead = hud:block(saveTool, "Saved on this rig", 250, "keep")
local savedList = UI.scroll(savedBlock, 1)
local savedNone = UI.hint(savedBlock, "Nothing saved on this rig yet.")
local savedTools, savedToolsBlock = hud:block(saveTool, "The one you picked", 230, "keep")

refreshSaved = function()
	for _, c in ipairs(savedList:GetChildren()) do
		if c:IsA("GuiObject") then
			c:Destroy()
		end
	end
	local items = if state.model then Rig.saved(state.model) else {}
	if not table.find(items, state.picked :: any) then
		state.picked = nil
	end
	savedHead.title.Text = "Saved on this rig · " .. #items
	savedList.Visible, savedNone.Visible = #items > 0, #items == 0
	hud:show(savedToolsBlock, state.picked ~= nil)
	for _, kfs in ipairs(items) do
		local len = 0
		for _, kf in ipairs(kfs:GetKeyframes()) do
			len = math.max(len, (kf :: Keyframe).Time)
		end
		UI.item(savedList, kfs.Name, string.format("%.1fs%s", len, if kfs.Loop then " · loop" else ""), kfs == state.picked, function()
			state.loop, preview.loop = kfs.Loop, kfs.Loop
			player.setLoop(kfs.Loop)
			nameBox.Text = kfs.Name
			for key, value in pairs(PRIORITY) do
				if value == kfs.Priority then
					state.priority = key
					showPriority(key)
				end
			end
			-- bones it was saved without show as off, and can be turned back on
			state.off = Rig.bonesOff(kfs)
			fillBones(if state.rig then state.rig:channels() else {}, state.off)
			state.fps = 60
			play(Rig.withBones(kfs, {}))
			say("Playing " .. kfs.Name .. ".")
			state.picked = kfs
			refreshSaved()
		end)
	end
end

-- what can be done with the saved animation last clicked
local function pickedTool(parent: Instance, label: string, act: (KeyframeSequence) -> ())
	UI.button(parent, label, function()
		local kfs = state.picked
		if kfs and kfs.Parent then
			act(kfs)
		else
			refreshSaved()
		end
	end)
end
local toolRow = UI.row(savedTools, 2)
pickedTool(toolRow, "To Blender", function()
	toBlender()
end)
pickedTool(toolRow, "Select it", function(kfs)
	Selection:Set({ kfs })
end)
local toolRow2 = UI.row(savedTools, 2)
pickedTool(toolRow2, "Publish…", function(kfs)
	local before = Selection:Get()
	Selection:Set({ kfs })
	local ok, err = pcall(function()
		plugin:SaveSelectedToRoblox()
	end)
	Selection:Set(before)
	say(if ok then "Finish the upload of " .. kfs.Name .. " in Roblox's dialog." else tostring(err), not ok)
end)
pickedTool(toolRow2, "Delete", function(kfs)
	local name = kfs.Name
	if record("delete animation " .. name, function()
		kfs.Parent = nil
	end) then
		say("Deleted " .. name .. ". Ctrl+Z brings it back.")
	end
	refreshSaved()
end)
-- an undo or the Animation Editor can change the list behind our back
for _, signal in ipairs({ History.OnUndo, History.OnRedo }) do
	signal:Connect(function()
		refreshSaved()
		refreshHeld()
		if state.model and state.rig and Rig.new(state.model):channelCount() ~= state.rig:channelCount() then
			reloadRig() -- a joint came back or went
		end
	end)
end

local bringRow = hud:block(saveTool, "From a file or the place", 190, "bring")
local pastePanel = hud:block(saveTool, "Or paste it", 260, "bring")
local fbxRow = hud:block(saveTool, "FBX", 190, "bring")
UI.button(bringRow, "Use selected", function()
	local kfs = Selection:Get()[1]
	if not kfs or not kfs:IsA("KeyframeSequence") then
		say("Select a KeyframeSequence in the Explorer first.", true)
		return
	end
	if needRig() then
		nameBox.Text = kfs.Name
		state.fps = 60
		play(Rig.withBones(kfs, {}))
		say("Playing " .. kfs.Name .. ". Save to rig keeps a copy.")
	end
end)

local function isR6(model: Model): boolean
	local hum = model:FindFirstChildOfClass("Humanoid")
	return hum ~= nil and hum.RigType == Enum.HumanoidRigType.R6
end
local pasteBox = UI.field(pastePanel, "", "Paste animation text here", 2 * UI.ROW + UI.GAP)
pasteBox.MultiLine = true
pasteBox.TextWrapped = true
pasteBox.TextYAlignment = Enum.TextYAlignment.Top
UI.button(pastePanel, "Load pasted", function()
	local ok, data = pcall(Connection.decode, pasteBox.Text)
	if not ok then
		say("That text is not an animation.", true)
		return
	end
	if loadData(data) then
		pasteBox.Text = ""
		say("Loaded the pasted animation.")
	end
end)
UI.button(bringRow, "Open a file…", function()
	local ok, file = pcall(function()
		return StudioService:PromptImportFile({ "rbxanim", "json", "txt" })
	end)
	if not ok or not file then
		return
	end
	local okd, data = pcall(Connection.decode, (file :: File):GetBinaryContents())
	if not okd then
		say("That file is not an animation.", true)
		return
	end
	if loadData(data) then
		nameBox.Text = string.gsub((file :: File).Name, "%.%w+$", "")
		say("Loaded " .. (file :: File).Name .. ".")
	end
end)

-- Roblox's own FBX prompts: an animation for this rig, or a whole rig (its meshes are uploaded by Roblox).
UI.button(fbxRow, "FBX animation…", function()
	if not needRig() then
		return
	end
	local model = state.model :: Model
	local ok, kfs = pcall(function()
		return plugin:ImportFbxAnimationAsync(model, not isR6(model))
	end)
	if not ok or not kfs then
		say("No FBX animation came in: " .. (tostring(kfs):gsub("^.-:%d+: ", "")), true)
		return
	end
	record("import FBX animation", function()
		kfs.Name = uniqueName(animSaves(model), if kfs.Name == "ImportedAnimation" then "FBX animation" else kfs.Name)
		kfs.Parent = animSaves(model)
	end)
	refreshSaved()
	say("Saved " .. kfs.Name .. " on " .. model.Name .. "; click it to play.")
end)
UI.button(fbxRow, "FBX rig…", function()
	local ok, model = pcall(function()
		return plugin:ImportFbxRigAsync(true)
	end)
	if not ok or not model then
		say("No FBX rig came in: " .. (tostring(model):gsub("^.-:%d+: ", "")) .. " File › Import 3D takes more kinds.", true)
		return
	end
	Selection:Set({ model })
	say("Imported " .. model.Name .. ".")
end)
UI.text(fbxRow, "Its meshes are uploaded.", { color = C.dim })

------------------------------------------------------------------------------------------------ Rig, Sword
local blenderSec = hud:block(rigTool, "To Blender", 190)
local jointSec = hud:block(rigTool, "Bones made in Blender", 220)
local dressSec = hud:block(rigTool, "Loose pieces", 220)
swordTool.page = "hold" -- its other page, "weld", is opened by Weld to…
local holdSec = hud:block(swordTool, "In the hand", 200, "hold")
local turnSec = hud:block(swordTool, "Turn it", 100, "hold")
local propSec = hud:block(swordTool, "Other ways", 224, "hold")
local ruleSec = hud:block(swordTool, "Every weld", 200, "hold")

local function saveSelection(inst: Instance, fileName: string): boolean
	local before = Selection:Get()
	Selection:Set({ inst })
	local ok, saved = pcall(function()
		return plugin:PromptSaveSelectionAsync(fileName)
	end)
	Selection:Set(before)
	if not ok then
		say("Export failed: " .. tostring(saved), true)
		return false
	end
	return saved == true
end

local connect: (boolean?) -> () -- set below

-- Build this rig's armature in Blender, over the Studio link. The copy is moved, never the rig in the place.
local function sendRig(model: Model)
	if not conn.connected then
		connect()
		if not conn.connected then
			return
		end
	end
	preview:stop()
	say("Sending " .. model.Name .. " to Blender…")
	local ok, bytes = pcall(function()
		local was = model.Archivable
		model.Archivable = true
		local copy = model:Clone()
		model.Archivable = was
		for _, d in ipairs(copy:GetDescendants()) do
			if d.Name == "AnimSaves" or d:IsA("BaseScript") then
				d:Destroy()
			end
		end
		if state.toOrigin then
			local pivot = copy:GetPivot()
			copy:PivotTo(CFrame.new(0, pivot.Position.Y, 0) * pivot.Rotation)
		end
		return buffer.tostring(SerializationService:SerializeInstancesAsync({ copy }))
	end)
	if not ok then
		say("Could not read the rig: " .. tostring(bytes), true)
		return
	end
	local sent, res = conn:sendRig(model.Name, bytes)
	if not sent then
		say("Blender did not take it: " .. tostring(res), true)
		return
	end
	if not res.armature then
		say("Blender imported " .. model.Name .. ", but it has no joints, so there is no armature.", true)
		return
	end
	conn:connect()
	state.armature = res.armature
	save("Armature", res.armature)
	setArmatureText(res.armature)
	say(string.format("%s is in Blender as %s (%d bones), picked in Sync.", model.Name, res.armature, res.bones))
end

UI.button(blenderSec, "Send rig to Blender", function()
	if needRig() then
		sendRig(state.model :: Model)
	end
end, "main")
UI.button(blenderSec, "Export rig .rbxm", function()
	if not needRig() then
		return
	end
	local model = state.model :: Model
	preview:stop()
	if state.toOrigin then
		local id = History:TryBeginRecording("Mastery: move rig to origin")
		local pivot = model:GetPivot()
		model:PivotTo(CFrame.new(0, pivot.Position.Y, 0) * pivot.Rotation)
		if id then
			History:FinishRecording(id, Enum.FinishRecordingOperation.Commit)
		end
	end
	if saveSelection(model, model.Name) then
		say("Exported " .. model.Name .. ".rbxm. In Blender: Mastery › Roblox › Import .rbxm.")
	end
end)

UI.switch(blenderSec, "Move to origin first", state.toOrigin, function(on)
	state.toOrigin = on
	save("ToOrigin", on)
end)

-- A bone made in Blender (a prop, a handle) has no joint here until it is added.
UI.dropdown(jointSec, "Add a joint for one…", function()
	local names = {}
	if not conn.connected then
		say("Connect to Blender first.", true)
	elseif needRig() then
		conn:connect()
		for _, a in ipairs(conn.armatures) do
			if a.name == state.armature then
				for _, bone in ipairs(a.bones or {}) do
					if not state.rig.byName[bone] then
						table.insert(names, bone)
					end
				end
			end
		end
		say(if #names == 0 then "Every bone of " .. tostring(state.armature) .. " is already on this rig."
			else "These bones are in " .. tostring(state.armature) .. " but not on this rig.")
	end
	return names
end, function(bone)
	local ok, rest = conn:boneRest(state.armature :: string)
	local at = ok and rest[bone]
	if not at then
		say("Blender did not say where " .. bone .. " is: " .. tostring(rest), true)
		return
	end
	local made: Instance? = nil
	if record("add joint " .. bone, function()
		made = state.rig:addJoint(bone, at.parent or "", CFrame.new(table.unpack(at.relative)))
	end) then
		reloadRig()
		Selection:Set({ made :: Instance })
		say("Added " .. bone .. " on " .. tostring(at.parent) .. ". Weld a prop to it with Weld to….")
	end
end)

UI.hint(jointSec, "A prop or handle bone needs a joint here to be animated.")

local hideBody = setting("HideBody", true) :: boolean
UI.button(dressSec, "Auto-weld to R6", function()
	local sources, rig = {}, nil :: Model?
	for _, s in ipairs(Selection:Get()) do
		if Rig.isPluginGui(s) then
			continue
		elseif Dress.isR6(s) then
			rig = s :: Model
		elseif s:IsA("Model") or s:IsA("Folder") or s:IsA("BasePart") then
			if s:FindFirstChildOfClass("Humanoid") then
				say(s.Name .. " is already a rig, and not an R6 one.", true)
				return
			end
			table.insert(sources, s)
		end
	end
	if #sources == 0 then
		say("Select the character model (and an R6 rig too, to use that one).", true)
		return
	end
	if not rig then
		local up = Rig.modelOf(sources[1].Parent)
		rig = if Dress.isR6(up) then up else nil
	end
	preview:stop()
	local name = sources[1].Name
	local id = History:TryBeginRecording("Mastery: auto-weld " .. name)
	local ok, res = pcall(Dress.run, sources, rig, hideBody)
	if id then
		History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
			else Enum.FinishRecordingOperation.Cancel)
	end
	if not ok then
		say((tostring(res):gsub("^.-:%d+: ", "")), true)
		return
	end
	local function names(list: { BasePart }): string
		local out = {}
		for i, p in ipairs(list) do
			out[i] = p.Name
		end
		return table.concat(out, ", ")
	end
	local lines = { string.format("Welded %d pieces to %s.", #res.pieces, if res.built then "a new R6 rig" else res.rig.Name) }
	if #res.loose > 0 then
		table.insert(lines, "Not on the body, left loose: " .. names(res.loose) .. " (Weld to… puts it in a hand).")
	end
	if #res.unsure > 0 then
		table.insert(lines, "Check: " .. names(res.unsure) .. ".")
	end
	for _, n in ipairs(res.notes) do
		table.insert(lines, "Note: " .. n .. ".")
	end
	Selection:Set({ res.rig })
	useModel(res.rig)
	if res.loose[1] then
		Selection:Set({ res.loose[1] }) -- so Weld to… is the next click
	end
	say(table.concat(lines, " "), #res.unsure > 0 or #res.notes > 0)
end)
UI.switch(dressSec, "Hide the rig's body under it", hideBody, function(on)
	hideBody = on
	save("HideBody", on)
end)
UI.text(dressSec, "Select the model first.", { color = C.dim })

local weaponLine: TextLabel -- set below

local function weaponParts(w: Instance): { [Instance]: boolean }
	local set = {}
	if w:IsA("BasePart") then
		set[w] = true
	end
	for _, d in ipairs(w:GetDescendants()) do
		if d:IsA("BasePart") then
			set[d] = true
		end
	end
	return set
end

-- The joints that hold the weapon to the rig: { joint, rigPart, weaponPart }.
local function grips(w: Instance): { any }
	local out = {}
	if not state.model then
		return out
	end
	local parts = weaponParts(w)
	local seen = {}
	for _, top in ipairs({ state.model :: Instance, w }) do
		for _, j in ipairs(top:GetDescendants()) do
			if not seen[j] and (j:IsA("Motor6D") or j:IsA("Weld") or j:IsA("WeldConstraint")) then
				seen[j] = true
				local p0, p1 = (j :: any).Part0, (j :: any).Part1
				if p0 and p1 then
					if parts[p0] and not parts[p1] and p1:IsDescendantOf(state.model) then
						table.insert(out, { joint = j, rigPart = p1, weaponPart = p0 })
					elseif parts[p1] and not parts[p0] and p0:IsDescendantOf(state.model) then
						table.insert(out, { joint = j, rigPart = p0, weaponPart = p1 })
					end
				end
			end
		end
	end
	return out
end

local function showWeapon(w: Instance)
	local g = grips(w)
	local outside = Weld.outsideJoints(w)
	weaponLine.Text = if #g > 0 then w.Name .. " → " .. g[1].rigPart.Name
		elseif #outside > 0 then w.Name .. " → " .. outside[1].outside.Name
		else w.Name
end

-- The handle's name as a weld is told it: nil without one.
local handleBox: TextBox -- set below
local function handleArg(): string?
	return if state.handle then handleBox.Text else nil
end
-- ", on Handle", for what a weld says it did
local function onHandle(w: Instance): string
	local h = Weld.handleOf(w)
	if not h then
		return ""
	end
	local typed = string.match(handleBox.Text, "^%s*(.-)%s*$")
	return ", on the invisible part " .. h.Name
		.. (if typed ~= "" and h.Name ~= typed then " (this rig already has a " .. typed .. ")" else "")
end

local weldPopup
weldPopup = WeldPopup.new(hud, swordTool, {
	handle = function(target)
		return if state.handle then Weld.handleName(target or workspace, handleBox.Text) else nil
	end,
	say = function(text, bad)
		say(text, bad)
	end,
	onWeld = function(w, target, snap, animatable, rig, sword, name)
		preview:stop()
		local id = History:TryBeginRecording("Mastery: weld " .. w.Name)
		local ok, joint
		if sword then
			ok, joint = pcall(Weld.holdSword, w, target, sword, animatable, rig, state.light, name, handleArg())
		else
			ok, joint = pcall(Weld.weld, w, target, { snap = snap, animatable = animatable, rig = rig, light = state.light,
				name = name, handle = handleArg() })
		end
		if id then
			History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
				else Enum.FinishRecordingOperation.Cancel)
		end
		if not ok then
			say((tostring(joint):gsub("^.-:%d+: ", "")), true)
			return
		end
		state.weapon = w
		showWeapon(w)
		weldPopup:close()
		if animatable or state.handle then
			reloadRig() -- it is a channel of the rig now
		end
		refreshHeld()
		Selection:Set({ w })
		say(string.format("Welded %s to %s (%s%s)%s.", w.Name, target.Name, (joint :: Instance).ClassName,
			if sword then ", held as a sword" elseif snap then ", snapped to the grip" else ", in place", onHandle(w)))
	end,
})

-- Hold sword: the selected weapon at once, or else the next thing clicked.
UI.segments(holdSec, { { id = "Right", label = "Right hand" }, { id = "Left", label = "Left hand" } }, state.hand,
	function(id)
		state.hand = id
		save("Hand", id)
	end)
local holdBtn: TextButton
local waiting = false
local function wait(on: boolean)
	waiting = on
	holdBtn.Text = if on then "Click the sword… (again: cancel)" else "Hold sword"
end

-- What a click on inst means as a weapon: nothing for a rig or one of its body parts.
local function clickedWeapon(inst: Instance?): Instance?
	local w = Weld.weaponOf(inst)
	if not w or w:FindFirstChildOfClass("Humanoid")
		or (w:IsA("BasePart") and (w.Locked or (Weld.BODY[w.Name] and Rig.modelOf(w) ~= nil))) then
		return nil
	end
	return w
end

-- The same, for a sword that is one piece of a bigger model: the piece itself, not the model. + its shape
local function clickedSword(inst: Instance?): (Instance?, Sword.Shape?)
	local w = clickedWeapon(inst)
	if not w then
		return nil, nil
	end
	local shape = Weld.shape(w)
	if w ~= inst and (inst :: Instance):IsA("BasePart") and not (shape and shape.long and Weld.oneThing(w)) then
		local own = Weld.shape(inst :: Instance)
		if own and own.long then
			return inst, own
		end
	end
	return w, shape
end

-- -> true when it is in the hand (or can't be, and the reason is shown); false to keep waiting for a click
local function holdSword(w: Instance, shape: Sword.Shape?): boolean
	if not shape or not shape.long then
		say(w.Name .. " isn't shaped like a sword. Click another, or use Weld to… with Hold as a sword on.", true)
		return false
	end
	local rig = if state.model and state.model.Parent and state.model ~= w then state.model else Weld.rigs(w)[1]
	if not rig then
		say("No rig in the workspace to hold it.", true)
		return true
	end
	local hand = Sword.hand(rig, state.hand)
	if not hand or hand:IsDescendantOf(w) then
		weldPopup:open(w, rig, state.animatable)
		say("Found no " .. string.lower(state.hand) .. " hand on " .. rig.Name .. "; pick the part.", true)
		return true
	end
	preview:stop()
	local _, was = Weld.heldBy(w) -- one already on a Motor6D stays animatable
	local animatable = (was or state.animatable) and not hand:IsA("Bone")
	local id = History:TryBeginRecording("Mastery: hold " .. w.Name)
	local ok, joint, oneEdge = pcall(Weld.holdSword, w, hand, shape, animatable, rig, state.light, nil, handleArg())
	if id then
		History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
			else Enum.FinishRecordingOperation.Cancel)
	end
	if not ok then
		say((tostring(joint):gsub("^.-:%d+: ", "")), true)
		return true
	end
	state.weapon = w
	showWeapon(w)
	if (animatable or state.handle) and rig == state.model then
		reloadRig()
	end
	refreshHeld()
	local lines = { string.format("%s is in %s's %s%s.", w.Name, rig.Name, hand.Name, onHandle(w)) }
	if not shape.sure then
		table.insert(lines, "Not sure which end is the handle: Flip ends if it is backwards.")
	elseif not oneEdge then
		table.insert(lines, "Both edges look alike.")
	end
	if shape.length < 1 or shape.length > 14 then
		table.insert(lines, string.format("It is %.2g studs long; check its scale.", shape.length))
	end
	say(table.concat(lines, " "), not shape.sure)
	return true
end

holdBtn = UI.button(holdSec, "Hold sword", function()
	if waiting then
		wait(false)
		say("")
		return
	end
	local w, shape = clickedSword(Selection:Get()[1])
	if w then
		if holdSword(w, shape) then
			return
		end
	else
		say("Click the sword in the viewport or the Explorer.")
	end
	wait(true)
end, "main")
Selection.SelectionChanged:Connect(function()
	local inst = Selection:Get()[1]
	if not waiting or not inst or Rig.isPluginGui(inst) then
		return
	end
	local w, shape = clickedSword(inst)
	if not w then
		say(inst.Name .. " is not a weapon; click the sword.", true)
	elseif holdSword(w, shape) then
		wait(false)
	end
end)

weaponLine = UI.pair(holdSec, "Picked", "none", 50)

local function turnButton(parent: Instance, label: string, how: string, done: string)
	UI.button(parent, label, function()
		-- the sword last put in a hand, unless another held one is selected
		local sel, w = Selection:Get()[1], state.weapon
		if not w or not w.Parent or (sel and sel ~= w and not sel:IsDescendantOf(w)) then
			local other = clickedSword(sel)
			w = if other and Weld.heldBy(other) then other else w
		end
		if not w or not w.Parent then
			say("Select the sword to turn.", true)
			return
		end
		preview:stop()
		local id = History:TryBeginRecording("Mastery: " .. string.lower(label) .. " " .. w.Name)
		local ok, err = pcall(Weld.turnHeld, w, how)
		if id then
			History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
				else Enum.FinishRecordingOperation.Cancel)
		end
		say(if ok then w.Name .. done else (tostring(err):gsub("^.-:%d+: ", "")), not ok)
	end)
end
turnButton(turnSec, "Flip ends", "ends", " is held by its other end.")
turnButton(turnSec, "Flip edge", "edge", "'s edge faces the other way.")
turnButton(turnSec, "Turn 90°", "quarter", " turned 90° in the hand.")

local weldRow = UI.row(propSec, 2)
UI.button(weldRow, "Weld to…", function()
	local picked = Selection:Get()[1]
	local w = clickedSword(picked) or Weld.weaponOf(picked)
	if not w then
		say("Select the weapon (a tool, model or part) first.", true)
		return
	end
	if Rig.isRig(w) and w:FindFirstChildOfClass("Humanoid") then
		say("That is a rig; select the weapon.", true)
		return
	end
	state.weapon = w
	showWeapon(w)
	weldPopup:open(w, state.model, state.animatable)
end)
UI.button(weldRow, "Unweld", function()
	local w = Weld.weaponOf(Selection:Get()[1]) or state.weapon
	if not w or not w.Parent then
		say("Select the weapon to unweld.", true)
		return
	end
	local n = 0
	local handle = Weld.handleOf(w)
	preview:stop()
	record("unweld " .. w.Name, function()
		n = Weld.detach(w)
	end)
	if state.rig and (handle or state.rig.byName[(Weld.mainPart(w) :: BasePart).Name]) then
		reloadRig()
	end
	refreshHeld()
	showWeapon(w)
	say(if n > 0 then string.format("Took %s off the rig (%d joint%s).", w.Name, n, if n == 1 then "" else "s")
		else w.Name .. " was not welded to anything.")
end)

local weaponRow = UI.row(propSec, 2)
UI.button(weaponRow, "Pick selected", function()
	local sel = Selection:Get()[1]
	if not sel then
		say("Select the weapon in the Explorer first.", true)
		return
	end
	local w: Instance = sel
	if w:IsA("BasePart") then
		local up = w.Parent
		if up and (up:IsA("Tool") or up:IsA("Accoutrement") or (up:IsA("Model") and not up:IsA("WorldRoot")))
			and up ~= state.model then
			w = up
		end
	end
	if w == state.model then
		say("That is the rig; select the weapon.", true)
		return
	end
	state.weapon = w
	showWeapon(w)
end)
UI.button(weaponRow, "Export .rbxm", function()
	local w = state.weapon
	if not w or not w.Parent then
		say("Pick a weapon first.", true)
		return
	end
	local was = w.Archivable
	w.Archivable = true
	local copy = w:Clone()
	w.Archivable = was
	for _, d in ipairs(copy:GetDescendants()) do
		if d:IsA("Humanoid") or d:IsA("AnimationController") then
			d:Destroy()
		end
	end
	-- the grip travels as attributes, read by the .rbxm importer in Blender (RBXMonkey's names)
	local g = grips(w)
	copy:SetAttribute("BlenderGripCount", tostring(#g))
	copy:SetAttribute("BlenderGripVersion", "1")
	local function comps(cf: CFrame): string
		local list = { cf:GetComponents() }
		for i, v in ipairs(list) do
			list[i] = string.format("%.6g", v)
		end
		return table.concat(list, ",")
	end
	for i, e in ipairs(g) do
		local j = e.joint
		local c0, c1
		if j:IsA("WeldConstraint") then
			c0, c1 = e.rigPart.CFrame:ToObjectSpace(e.weaponPart.CFrame), CFrame.identity
		elseif j.Part0 == e.rigPart then
			c0, c1 = j.C0, j.C1
		else
			c0, c1 = j.C1, j.C0
		end
		local p = string.format("BlenderGrip%d_", i - 1)
		copy:SetAttribute(p .. "Root", e.weaponPart.Name)
		copy:SetAttribute(p .. "Bone", e.rigPart.Name)
		copy:SetAttribute(p .. "JointType", j.ClassName)
		copy:SetAttribute(p .. "JointName", j.Name)
		copy:SetAttribute(p .. "C0", comps(c0))
		copy:SetAttribute(p .. "C1", comps(c1))
	end
	copy.Parent = workspace
	local ok = saveSelection(copy, w.Name)
	copy:Destroy()
	if ok then
		say(string.format("Exported %s.rbxm with %d grip(s).", w.Name, #g))
	end
end)

-- options for every weld above, then what the rig holds now
local _, animRow = UI.switch(ruleSec, "Animatable (Motor6D)", state.animatable, function(on)
	state.animatable = on
	save("Animatable", on)
end)
UI.switch(ruleSec, "No weight or collisions", state.light, function(on)
	state.light = on
	save("LightProps", on)
end)
local handleSec = hud:block(swordTool, "Handle", 200) -- on both pages
UI.switch(handleSec, "Invisible handle part", state.handle, function(on)
	state.handle = on
	save("HandlePart", on)
	handleBox.Visible, animRow.Visible = on, not on -- a handle always is animatable
	weldPopup:refreshHint()
end)
handleBox = UI.field(handleSec, state.handleName, "Name (Handle, HandleL)")
handleBox.Visible, animRow.Visible = state.handle, not state.handle
handleBox.FocusLost:Connect(function()
	if handleBox.Text ~= state.handleName then
		state.handleName = handleBox.Text
		save("HandleName", state.handleName)
	end
	weldPopup:refreshHint()
end)
local heldSec, heldBlock = hud:block(swordTool, "Held by this rig", 180, "hold")
local heldList = UI.scroll(heldSec, 1)

refreshHeld = function()
	for _, c in ipairs(heldList:GetChildren()) do
		if c:IsA("GuiObject") then
			c:Destroy()
		end
	end
	local items = if state.model then Weld.held(state.model) else {}
	heldBlock.title.Text = "Held by this rig · " .. #items
	hud:show(heldBlock, #items > 0)
	for _, e in ipairs(items) do
		UI.item(heldList, e.item.Name, e.target.Name .. (if e.animatable then " · animatable" else ""), state.weapon == e.item, function()
			state.weapon = e.item
			showWeapon(e.item)
			Selection:Set({ e.item })
			refreshHeld() -- marks it; Unweld takes it off
		end)
	end
end

------------------------------------------------------------------------------------------------ Avatar
libraryShown = AvatarTab.build(hud, avatarTool, {
	say = say,
	setting = setting,
	save = save,
	record = record,
	sendRig = sendRig,
	visible = function()
		return gui.Enabled and hud.openId == "avatar"
	end,
})

------------------------------------------------------------------------------------------------ Setup
hud:pages(setupTool, { { id = "setup", label = "Setup" }, { id = "credits", label = "Credits" } }, "setup")
UI.themes((hud:block(setupTool, "Colour", 260, "setup")), setting("Theme", "Gray"), function(id)
	UI.setTheme(id, gui)
	save("Theme", id)
end)
local sizeBlock = hud:block(setupTool, "Size and place", 230, "setup")
local sizes = { { id = "0.85", label = "85%" }, { id = "1", label = "100%" }, { id = "1.15", label = "115%" }, { id = "1.3", label = "130%" } }
local showSize = UI.segments(sizeBlock, sizes, string.format("%g", setting("HudSize", 1)), function(id)
	hud:setSize(tonumber(id) :: number)
end)
UI.button(sizeBlock, "Back to the bottom", function()
	hud:reset()
	showSize("1")
end)
local portBlock = hud:block(setupTool, "Blender's port", 120, "setup")
local portBox = UI.field(portBlock, tostring(state.port), "31337")

for _, c in ipairs(Credits) do
	local credit = hud:block(setupTool, c.name, 220, "credits")
	UI.text(credit, c.who, { wrap = true })
	UI.hint(credit, c.where)
end

------------------------------------------------------------------------------------------------ connect
local function showConnection()
	blenderName = if conn.connected then "Blender on" else "Blender off"
	showLink(conn.connected)
	showStatus()
end

local pollBlender: () -> () -- set below
connect = function(quiet: boolean?)
	local port = tonumber(portBox.Text)
	if port and port ~= state.port then
		state.port = port
		conn.port = port
		save("Port", port)
	end
	local ok, err = conn:connect()
	showConnection()
	if ok then
		local found = false
		for _, a in ipairs(conn.armatures) do
			if a.name == state.armature then
				found = true
			end
		end
		if not found then
			state.armature = conn.current or (conn.armatures[1] and conn.armatures[1].name)
		end
		setArmatureText(state.armature or "no armatures in Blender")
		followArmature()
		say(string.format("Connected. %d armature(s) in Blender.", #conn.armatures))
		pollBlender()
	elseif not quiet then
		say(string.format("Blender is not answering on port %d (%s). In Blender: Mastery › Roblox › Studio link.",
			state.port, tostring(err)), true)
	end
end

------------------------------------------------------------------------------------------------ asked for in Blender
-- The rig Blender means: the one selected here, else the one its armature was made from.
local function rigFor(armature: string): Model?
	if state.model and state.model.Parent then
		return state.model
	end
	local name = string.match(armature, "^__(.-)_Armature") or armature
	for _, d in ipairs(workspace:GetDescendants()) do
		if d.Name == name and d:IsA("Model") and Rig.isRig(d) then
			return d
		end
	end
	return nil
end

local function doSave(ask: any, model: Model): string
	local rig = Rig.new(model)
	local ok, data = conn:fetch(ask.armature, rig:restCalibration())
	assert(ok, "could not read the animation: " .. tostring(data))
	assert(rig:load(data) > 0, "none of its bones are on " .. model.Name)
	local kfs = rig:toKeyframeSequence(ask.loop == true, PRIORITY[ask.priority] or Enum.AnimationPriority.Action)
	assert(record("save " .. ask.name, function()
		kfs.Name = uniqueName(animSaves(model), ask.name)
		kfs.Parent = animSaves(model)
	end), "Studio could not save it")
	if model == state.model then
		refreshSaved()
	end
	return string.format("Saved %s on %s.", kfs.Name, model.Name)
end

local function doJoints(ask: any, model: Model): string
	local rig = Rig.new(model)
	local ok, rest = conn:boneRest(ask.armature)
	assert(ok, "Blender did not say where its bones are: " .. tostring(rest))
	local made, had = {}, 0
	assert(record("joints from Blender", function()
		for _, name in ipairs(ask.names) do
			if rig.byName[name] then
				had += 1
			elseif rest[name] then
				rig:addJoint(name, rest[name].parent or "", CFrame.new(table.unpack(rest[name].relative)))
				table.insert(made, name)
				rig = Rig.new(model) -- the next one may hang off it
			end
		end
	end), "Studio could not add them")
	if model == state.model then
		reloadRig()
	end
	return if #made > 0 then string.format("Added %s to %s.", table.concat(made, ", "), model.Name)
		else string.format("%s already has %s.", model.Name, if had == 1 then "it" else "them")
end

local polling = 0
pollBlender = function()
	polling += 1
	local mine = polling
	task.spawn(function()
		while mine == polling and conn.connected and gui.Enabled do
			local asks = conn:outbox()
			if not asks then
				return
			end
			for _, ask in ipairs(asks) do
				local model = rigFor(ask.armature)
				local ok, text = false, "Select the rig in Studio first, then press it again."
				if model then
					ok, text = pcall(if ask.type == "save" then doSave else doJoints, ask, model)
					text = (tostring(text):gsub("^.-:%d+: ", ""))
				end
				say("From Blender: " .. text, not ok)
				conn:said(text, not ok)
			end
			task.wait(1.5)
		end
	end)
end

setConnected = function(on: boolean)
	if not on then
		state.live = false
		setLive(false)
		conn:disconnect()
		showConnection()
		setArmatureText(state.armature or "Connect first")
		say("Disconnected.")
	else
		connect()
	end
end

local function shown()
	toggle:SetActive(gui.Enabled)
	joints.open(gui.Enabled and hud.openId == "joints")
	if gui.Enabled then
		if conn.connected then
			pollBlender()
		else
			task.spawn(connect, true)
		end
	else
		UI.closeMenus()
		wait(false)
		state.live = false
		setLive(false)
		conn:stopLive()
		preview:stop()
		weldPopup:close()
	end
end
toggle.Click:Connect(function()
	gui.Enabled = not gui.Enabled
	save("Shown", gui.Enabled)
	shown()
end)
hud.onOpen = function(id)
	joints.open(id == "joints" and gui.Enabled)
	if id == "avatar" and libraryShown then
		libraryShown()
	end
	if id ~= "sword" then
		wait(false)
		weldPopup:close()
	end
end
plugin.Unloading:Connect(function()
	conn:stopLive()
	preview:stop()
	joints.close()
	gui:Destroy()
end)

showConnection()
refreshSaved()
refreshHeld()
hud:open(setting("Tool", ""))
hud:layout()
for _, inst in ipairs(Selection:Get()) do
	local model = Rig.modelOf(inst)
	if model then
		useModel(model)
		break
	end
end
if gui.Enabled then
	shown()
end
