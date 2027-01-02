--!strict
-- Mastery for Roblox Studio: the Studio half of Mastery's Roblox panel in Blender.
-- Sync: pick a Blender armature, pull its animation (or live sync it), preview it on the selected rig,
--       send a Studio animation back to Blender.
-- Anim: play it (scrub, reverse, loop, speed), pick which bones it moves, save it under the rig's AnimSaves,
--       publish it or every clip at once, open a .rbxanim or pasted text.
--       Hit: which frames of it reach a player in front. Blend: two saved clips together, as the game mixes them.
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
local CameraShot = require(script.CameraShot)
local CameraFile = require(script.CameraFile)
local DriverFile = require(script.DriverFile)
local DriverTool = require(script.DriverTool)
local Weld = require(script.Weld)
local WeldPopup = require(script.WeldPopup)
local Dress = require(script.Dress)
local Split = require(script.Split)
local Hands = require(script.Hands)
local HandsFit = require(script.HandsFit)
local HandsTool = require(script.HandsTool)
local Sword = require(script.Sword)
local AvatarTab = require(script.AvatarTab)
local JointsTool = require(script.JointsTool)
local HitTool = require(script.HitTool)
local HitCheck = require(script.HitCheck)
local BlendTool = require(script.BlendTool)
local Publish = require(script.Publish)
local Credits = require(script.Credits)

UI.setTheme(tostring(plugin:GetSetting("RigKit_Theme") or "Gray"))
local C = UI.C
local PRIORITY = {
	Idle = Enum.AnimationPriority.Idle,
	Movement = Enum.AnimationPriority.Movement,
	Action = Enum.AnimationPriority.Action,
	Core = Enum.AnimationPriority.Core,
}

-- What is still to be saved. All plugins that are files on this computer share one settings file, and Studio stops
-- while it writes the whole of it: with Eclipse Animator's backups in it (11 MB on zter's, 2026-12-22) that was a
-- freeze after every tool opened and every move of the dock. So nothing is saved while someone works.
local unsaved: { [string]: any } = {}
local lastInput = os.clock()
local function setting(key: string, default: any): any
	if unsaved[key] ~= nil then
		return unsaved[key]
	end
	local ok, value = pcall(function()
		return plugin:GetSetting("RigKit_" .. key)
	end)
	if ok and value ~= nil then
		return value
	end
	return default
end
local function save(key: string, value: any)
	unsaved[key] = value
end
local function saveNow()
	local list = unsaved
	unsaved = {}
	for key, value in pairs(list) do
		pcall(function()
			local kept = plugin:GetSetting("RigKit_" .. key)
			if type(value) == "table" or kept ~= value then
				plugin:SetSetting("RigKit_" .. key, value)
			end
		end)
	end
end
UserInputService.WindowFocusReleased:Connect(saveNow)
for _, signal in ipairs({ UserInputService.InputBegan, UserInputService.InputChanged }) do
	signal:Connect(function()
		lastInput = os.clock()
	end)
end
task.spawn(function() -- or once the mouse and keys have rested for a while
	while task.wait(5) do
		if next(unsaved) and os.clock() - lastInput > 10 then
			saveNow()
		end
	end
end)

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

-- the tools; the dock's tiles come at the end of this file, once every card is filled
local syncTool = hud:tool("sync", "Sync")
local playTool = hud:tool("play", "Play")
local saveTool = hud:tool("save", "Save")
local swordTool = hud:tool("sword", "Sword")
local rigTool = hud:tool("rig", "Rig")
local handTool = hud:tool("hands", "Hands")
local avatarTool = hud:tool("avatar", "Avatar")
local setupTool = hud:tool("setup", "Setup")

-- One undo step. Returns false, with the reason shown, when fn fails.
local function record(name: string, fn: () -> ()): (boolean, string?)
	local id = History:TryBeginRecording("Mastery: " .. name)
	local ok, err = pcall(fn)
	if id then
		History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
			else Enum.FinishRecordingOperation.Cancel)
	end
	if not ok then
		local why = (tostring(err):gsub("^.-:%d+: ", ""))
		say(why, true)
		return false, why
	end
	return true
end

local libraryShown: () -> () -- set by the Avatar card
-- the rig everything works on: whatever is selected, or one picked here from the rigs in the place
local rigsHere: { Model } = {}
local rigPick = hud:block(rigTool, "Rig", 220)
local showRig = UI.dropdown(rigPick, "Select a rig", function()
	rigsHere = {}
	local names = {}
	for _, descendant in ipairs(Rig.every(workspace, "Model")) do
		if not descendant:IsA("WorldRoot") and Rig.isRig(descendant) then
			table.insert(rigsHere, descendant :: Model)
			table.insert(names, string.format("%d. %s", #rigsHere, descendant.Name))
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
local followed: () -> () -- the rig or what it plays changed: Hit and Blend look again
local fillBones: ({ any }, { [string]: boolean }) -> ()
local setKeys: ({ number }, number) -> ()
local refreshHeld: () -> ()
local setArmatureText: (string) -> ()

-- The armature Mastery made from this rig (sending it names it so), if Blender has it: To / From Blender then mean
-- the rig that is selected.
local function followArmature()
	local want = state.model and "__" .. state.model.Name .. "_Armature"
	for _, armature in ipairs(conn.armatures) do
		if armature.name == want and state.armature ~= want then
			if state.live then
				return -- a running sync stays on what it was started with
			end
			state.armature = want
			save("Armature", want)
			setArmatureText(want :: string)
		end
	end
end

-- The bones as the list shows them: the 28 joints of a pair of hands go by their arms.
local function boneRows(): { any }
	if not state.rig or not Hands.of(state.model) then
		return if state.rig then state.rig:channels() else {}
	end
	local rows = {}
	for _, row in ipairs(state.rig:channels()) do
		if not Hands.isFinger(row.name) then
			table.insert(rows, row)
		end
	end
	return rows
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
	rigParts.Text = if state.rig then tostring(#boneRows()) else "none"
	showStatus()
	followArmature()
	refreshHeld()
	fillBones(boneRows(), state.off)
	refreshSaved()
	followed()
end

-- Read the rig again after its joints changed, keeping the loaded animation.
local function reloadRig()
	local model, source, off, picked = state.model, state.source, state.off, state.picked
	useModel(nil)
	useModel(model)
	state.source, state.off, state.picked = source, off, picked
	fillBones(boneRows(), off)
	refreshSaved()
end

-- An animation with fingers, for an R6 that has none: its hands go on first, unless they were taken off it.
-- Returns what to say about it.
local NO_LOOK = " Its hands are plain: this animation is from another rig. Give the hands a colour in Blender (Hand Colour) and bring it in again."
local function giveHands(model: Model, data: any): string
	if Hands.of(model) or not Hands.wanted(data) then
		if type(data) == "table" and data.hand_looks then
			return if Hands.paint(model, data.hand_looks) then NO_LOOK else "" -- (hands put on here don't know their arm's texture)
		end
		return ""
	elseif not Hands.fits(model) then
		return " Its fingers are left out: hands go on an R6 rig."
	elseif Hands.takenOff(model) then
		return " Its fingers are left out: the hands were taken off (Rig › Hands)."
	end
	local seats, plain = HandsFit.seats(model), false
	if not record("hands on " .. model.Name, function()
		Hands.add(model, nil, seats)
		plain = Hands.paint(model, data.hand_looks)
	end) then
		return ""
	end
	if model == state.model then
		reloadRig()
	end
	return " It got hands for the fingers." .. if plain then NO_LOOK else ""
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

-- The Joints tool shares Rig's tile; it is made here because it needs the rig functions above.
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
	local sequence = if next(state.off) then Rig.withBones(state.source, Hands.off(state.model, state.off)) else state.source
	sequence.Loop = state.loop
	sequence.Priority = PRIORITY[state.priority] or Enum.AnimationPriority.Action
	state.current = sequence
	local ok, err = pcall(function()
		preview:load(state.model :: Model, sequence, keepTime)
	end)
	if not ok then
		say("Preview failed: " .. tostring(err), true)
		return
	end
	local times = {}
	local hands = Hands.of(state.model)
	for _, keyframe in ipairs(sequence:GetKeyframes()) do
		if not (hands and Hands.only(keyframe)) then
			table.insert(times, (keyframe :: Keyframe).Time)
		end
	end
	preview.loop = state.loop -- (Blend has its own)
	setKeys(times, preview.length)
	followed()
end

-- What is loaded is the one animation, not two of them together (the Blend page).
local function single(): boolean
	return preview.track ~= nil and preview.places == nil
end

local function play(sequence: KeyframeSequence, keepTime: boolean?)
	state.source = sequence
	if state.picked then -- (a click on a saved one sets it after this)
		state.picked = nil
		refreshSaved()
	end
	playSource(keepTime)
end

local function loadData(data: any, keepTime: boolean?): (boolean, string)
	if not needRig() then
		return false, ""
	end
	local more = giveHands(state.model, data)
	local ok, matched = pcall(function()
		return state.rig:load(data)
	end)
	if not ok then
		say("Could not read the animation: " .. tostring(matched), true)
		return false, ""
	end
	if matched == 0 then
		say("None of the animation's bones are on " .. state.model.Name .. ".", true)
		return false, ""
	end
	local info = type(data) == "table" and data.export_info
	state.fps = type(info) == "table" and tonumber(info.fps) or 60
	play(state.rig:toKeyframeSequence(state.loop, PRIORITY[state.priority]), keepTime)
	return true, more
end

------------------------------------------------------------------------------------------------ Sync
local linkBlock = hud:block(syncTool, "Blender", 160)
local sync = hud:block(syncTool, "Its armature", 230)
local moveBlock = hud:block(syncTool, "The animation", 170)
setArmatureText = UI.dropdown(sync, state.armature or "Connect first", function()
	local names = {}
	if conn.connected then
		conn:connect()
		for _, armature in ipairs(conn.armatures) do
			table.insert(names, armature.name)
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
	local loaded, more = loadData(data)
	if loaded then
		say(string.format("Loaded %s (%.1fs).%s", state.armature :: string, state.rig.length, more))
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
	local sequence = state.current
	if not sequence or not state.rig then
		say("Play an animation first (From Blender or a saved one).", true)
		return
	end
	local data = Rig.serialize(sequence, state.rig.isDeform)
	if not data then
		say("This animation has no poses.", true)
		return
	end
	if state.bake then
		if not single() then
			playSource()
		end
		if not preview:wait() or not single() then -- a track poses nothing until Roblox has read it
			say("The animation didn't load. Play it once, then send it again.", true)
			return
		end
		local names = {}
		for _, keyframe in ipairs(data.kfs) do
			for name in pairs(keyframe.kf) do
				names[name] = true
			end
		end
		local events = data.events
		data = preview:bake(state.rig, names, conn.fps)
		data.events = events
	end
	local ok, note = conn:send(state.armature :: string, data) -- note: what went wrong, or what Blender has to say
	say(if ok then string.format("Sent to %s (%d keyframes). %s", state.armature :: string, #data.kfs, note or "") else tostring(note), not ok)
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
local function ready(quiet: boolean?): boolean
	if single() then
		return true
	end
	if state.source and state.model then
		playSource()
		return single()
	end
	if quiet then
		return false
	end
	say("Nothing to play yet: From Blender, a saved animation, or Open .rbxanim.", true)
	return false
end

local player = UI.player(playTab, state.loop, {
	press = function(back)
		local fresh = not single()
		if ready() and not (fresh and not back) then -- loading already started it forwards
			preview:press(back)
		end
	end,
	seek = function(seconds)
		if single() then
			preview:seek(seconds)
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
		for _, sequence in ipairs({ state.source, state.current }) do
			(sequence :: KeyframeSequence).Loop = on
		end
	end,
})
setKeys = player.setKeys
-- Through Blender's camera: the view follows the last camera move sent, in step with the animation
local throughCamera: any = nil -- its data, while the switch is on
local throughOf: Model? = nil -- the rig it is on
local dropCamera: () -> () -- the switch goes off (set with it)
local viewBefore: { any }? = nil
local function leaveCamera()
	local camera = workspace.CurrentCamera
	if viewBefore and camera then
		camera.CFrame, camera.FieldOfView, camera.FieldOfViewMode = table.unpack(viewBefore)
	end
	viewBefore = nil
end
local function lookThrough(seconds: number)
	local camera = workspace.CurrentCamera
	if throughCamera and throughOf ~= state.model then
		dropCamera()
	end
	if not throughCamera or not camera or not preview.track or not state.model then
		return leaveCamera()
	end
	viewBefore = viewBefore or { camera.CFrame, camera.FieldOfView, camera.FieldOfViewMode }
	local seen, fov = CameraShot.at(seconds, throughCamera)
	camera.FieldOfViewMode = Enum.FieldOfViewMode.Vertical
	camera.CFrame, camera.FieldOfView = CameraShot.origin(state.model, throughCamera) * seen, fov
end
-- Hit and Blend: pages of the same tile, in files of their own
local hit = HitTool.new({
	hud = hud, gui = gui, preview = preview, say = say,
	rig = function()
		return state.rig
	end,
	sequence = function()
		return if state.model then state.current or state.source else nil
	end,
	fps = function()
		return state.fps
	end,
	ready = function(loud: boolean?)
		return ready(not loud)
	end,
	mark = function(seconds: number, frame: number)
		for _, sequence in ipairs({ state.source :: any, if state.current ~= state.source then state.current else nil }) do
			HitCheck.mark(sequence, seconds, "hit")
		end
		local clip = state.picked
		if clip and clip.Parent then
			record("hit event on " .. clip.Name, function()
				HitCheck.mark(clip, seconds, "hit")
			end)
			say(string.format("%s has a hit event on frame %d.", clip.Name, frame))
		else
			say(string.format("A hit event is on frame %d. Save it to the rig to keep it.", frame))
		end
	end,
})
local blend = BlendTool.new({
	hud = hud, preview = preview, say = say, record = record,
	model = function()
		return state.model
	end,
	rig = function()
		return state.rig
	end,
	saved = function()
		return if state.model then Rig.saved(state.model) else {}
	end,
	changed = function()
		refreshSaved()
	end,
})
followed = function()
	if not gui.Enabled then
		return
	elseif hud.openId == "hit" then
		hit.follow()
	elseif hud.openId == "blend" and state.model and not state.source then
		blend.open(true)
	end
end
preview.onTick = function(seconds, length, playing, back)
	if preview.places then
		blend.tick(seconds, length, playing, back)
	else
		blend.stopped()
		player.set(seconds, length, playing, back, state.fps)
		hit.tick(seconds)
	end
	lookThrough(seconds)
end
player.set(0, 0, false, false, 60)

local showSpeed: (number) -> ()
local showSteps: (string) -> ()
local function setSpeed(value: number)
	preview.speed = value
	showSpeed(value)
	showSteps(string.format("%g", value))
end
showSpeed = UI.slider(speedBlock, "Speed", 0.05, 2, 0.05, 1, "%.2fx", setSpeed)
showSteps = UI.segments(speedBlock, { { id = "0.1", label = "0.1x" }, { id = "0.25", label = "0.25x" },
	{ id = "0.5", label = "0.5x" }, { id = "1", label = "1x" }, { id = "2", label = "2x" } }, "1", function(id)
	setSpeed(tonumber(id) :: number)
end)
UI.switch(speedBlock, "Save at this speed too", false, function(on)
	state.bakeSpeed = on
end)

local lastShot: ModuleScript? = nil -- the camera move Blender sent last
local showThrough: (boolean) -> ()
local function readCamera(): boolean -- the last one sent to this rig
	local folder = state.model and state.model:FindFirstChild("CameraShots")
	local shot: Instance? = if lastShot and folder and lastShot.Parent == folder then lastShot else nil
	if folder and not shot then
		for _, child in ipairs(folder:GetChildren()) do
			shot = if child:IsA("ModuleScript") then child else shot
		end
	end
	local ok, data = pcall(function()
		return CameraFile.read((shot :: ModuleScript).Source)
	end)
	throughCamera, throughOf = if ok then data else nil, state.model
	return throughCamera ~= nil
end
dropCamera = function()
	throughCamera = nil
	showThrough(false)
end
showThrough = UI.switch(speedBlock, "Through Blender's camera", false, function(on)
	throughCamera = nil
	if not on then
		return lookThrough(0)
	end
	if not readCamera() then
		showThrough(false)
		return say("No camera on this rig yet. In Blender: Camera, Send to Studio.", true)
	end
	if ready() then
		lookThrough(preview.time)
	end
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
	if model and model.Parent then
		Rig.untouched(model)
	end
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

-- So does a click on the empty background of the 3D view (the sky, the terrain, the Baseplate or anything locked; not
-- a rig, not a drag of a selection box or the camera, not Mastery's dock): every rig in the place stops and stands as
-- if nothing had touched it, at once. Studio's own Select tool marks such a click as taken, so that doesn't count;
-- what is under the mouse does. While an animation is open in Eclipse that click is how you let go of a bone there,
-- so its pose stays.
local pressed = nil :: { at: Vector3, selected: Instance?, held: boolean }?
-- Whether a GUI under the mouse takes the click: a button or a panel that shows (in a ScreenGui that is on, every
-- ancestor visible), not a layer over the whole view (some plugins keep an opaque one in a ScreenGui that is off).
local function takesClick(object: GuiObject, view: Vector2): boolean
	if not (object:IsA("GuiButton") or object.BackgroundTransparency < 1) then
		return false
	end
	if object.AbsoluteSize.X >= view.X * 0.9 and object.AbsoluteSize.Y >= view.Y * 0.9 then
		return false
	end
	local inst: Instance? = object
	while inst and not inst:IsA("LayerCollector") do
		if inst:IsA("GuiObject") and not inst.Visible then
			return false
		end
		inst = inst.Parent
	end
	return inst ~= nil and (inst :: LayerCollector).Enabled
end
local function isBackground(screenAt: Vector3, rigs: { Model }): boolean
	local view = workspace.CurrentCamera.ViewportSize
	for _, object in ipairs(CoreGui:GetGuiObjectsAtPosition(screenAt.X, screenAt.Y)) do
		if takesClick(object, view) then
			return false -- the dock, a card, another plugin's buttons
		end
	end
	local ray = workspace.CurrentCamera:ViewportPointToRay(screenAt.X, screenAt.Y)
	local hit = workspace:Raycast(ray.Origin, ray.Direction * 10000)
	if not hit then
		return true
	end
	local part = hit.Instance :: BasePart
	if not (part:IsA("Terrain") or part.Name == "Baseplate" or part.Locked) then
		return false
	end
	for _, rig in ipairs(rigs) do
		if part:IsDescendantOf(rig) then
			return false
		end
	end
	return true
end
hud.isBackground = function(at)
	return isBackground(at, Rig.allIn(workspace))
end
handTool.inView = true -- (the rig is picked in the view, and the playhead is moved in Moon or Eclipse)
UserInputService.InputBegan:Connect(function(input)
	if input.UserInputType == Enum.UserInputType.MouseButton1 then
		pressed = { at = input.Position, selected = Selection:Get()[1], held = hud:holds(input) }
	end
end)
UserInputService.InputEnded:Connect(function(input)
	local from = pressed
	if input.UserInputType ~= Enum.UserInputType.MouseButton1 or not from then
		return
	end
	pressed = nil
	if from.held or (input.Position - from.at).Magnitude > 5 then
		return
	end
	local rigs = Rig.allIn(workspace)
	if not isBackground(from.at, rigs) or Rig.eclipseEditing(CoreGui) then
		return
	end
	preview:stop()
	local function rest()
		for _, rig in ipairs(rigs) do
			Rig.untouched(rig)
		end
	end
	local posed = false
	for _, rig in ipairs(rigs) do
		posed = posed or next(Rig.leftPosed(rig)) ~= nil
	end
	if posed then
		record("reset pose", rest) -- a C0 Eclipse left comes back with Ctrl+Z
	else
		rest() -- nothing an undo step would bring back
	end
	task.defer(rest) -- once more after this frame: another plugin may still have drawn its pose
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

hud:pages(saveTool, { { id = "keep", label = "Save" }, { id = "publish", label = "Publish" }, { id = "bring", label = "Bring in" } }, "keep")
local saveTab = hud:block(saveTool, "This animation", 260, "keep")
local nameBox = UI.field(saveTab, "", "Animation name")
local showPriority = UI.segments(saveTab, { { id = "Idle", label = "Idle" }, { id = "Movement", label = "Move" },
	{ id = "Action", label = "Action" }, { id = "Core", label = "Core" } }, state.priority, function(id)
	state.priority = id
	save("Priority", id)
	for _, sequence in ipairs({ state.source, state.current }) do
		(sequence :: KeyframeSequence).Priority = PRIORITY[id]
	end
end)
UI.hint(saveTab, "Which one wins when two play at once: Action over Move, Move over Idle, Idle over Core. Saving is the same.")

local function animSaves(model: Model): Instance
	local folder = model:FindFirstChild("AnimSaves")
	if not folder then
		folder = Instance.new("ObjectValue") -- what Roblox's Animation Editor uses
		;(folder :: Instance).Name = "AnimSaves"
		;(folder :: Instance).Parent = model
	end
	return folder :: Instance
end

local function uniqueName(folder: Instance, base: string): string
	local nameNow, number = base, 1
	while folder:FindFirstChild(nameNow) do
		nameNow = base .. "_" .. number
		number += 1
	end
	return nameNow
end

local function savedCopy(): KeyframeSequence?
	if not state.current or not state.model then
		say("Play an animation first.", true)
		return nil
	end
	local sequence = (state.current :: KeyframeSequence):Clone()
	sequence.Loop = state.loop
	sequence.Priority = PRIORITY[state.priority]
	local base = if nameBox.Text ~= "" then nameBox.Text else (state.armature or "Animation")
	sequence.Name = uniqueName(animSaves(state.model :: Model), base)
	if state.bakeSpeed and preview.speed ~= 1 then
		Rig.retime(sequence, preview.speed)
	end
	return sequence
end

local saveRow = UI.row(saveTab, 2)
UI.button(saveRow, "Save to rig", function()
	local id = History:TryBeginRecording("Mastery: save animation")
	local sequence = savedCopy()
	if sequence then
		sequence.Parent = animSaves(state.model :: Model)
		say("Saved " .. sequence.Name .. " under " .. (state.model :: Model).Name .. ".AnimSaves.")
		refreshSaved()
	end
	if id then
		History:FinishRecording(id, Enum.FinishRecordingOperation.Commit)
	end
end, "main")
UI.button(saveRow, "Publish…", function()
	local sequence = savedCopy()
	if not sequence then
		return
	end
	sequence.Parent = animSaves(state.model :: Model)
	local before = Selection:Get()
	Selection:Set({ sequence })
	local ok, err = pcall(function()
		plugin:SaveSelectedToRoblox()
	end)
	Selection:Set(before)
	refreshSaved()
	say(if ok then "Kept " .. sequence.Name .. " in AnimSaves; finish the upload in Roblox's dialog." else tostring(err), not ok)
end)

local savedBlock, savedHead = hud:block(saveTool, "Saved on this rig", 250, "keep")
local savedList = UI.scroll(savedBlock, 1)
local savedNone = UI.hint(savedBlock, "Nothing saved on this rig yet.")
local savedTools, savedToolsBlock = hud:block(saveTool, "The one you picked", 230, "keep")

local refreshList = function() end -- the Publish page's (set with it)
refreshSaved = function()
	for _, child in ipairs(savedList:GetChildren()) do
		if child:IsA("GuiObject") then
			child:Destroy()
		end
	end
	local items = if state.model then Rig.saved(state.model) else {}
	if not table.find(items, state.picked :: any) then
		state.picked = nil
	end
	savedHead.title.Text = "Saved on this rig · " .. #items
	savedList.Visible, savedNone.Visible = #items > 0, #items == 0
	hud:show(savedToolsBlock, state.picked ~= nil)
	refreshList()
	for _, sequence in ipairs(items) do
		local length = 0
		for _, keyframe in ipairs(sequence:GetKeyframes()) do
			length = math.max(length, (keyframe :: Keyframe).Time)
		end
		UI.item(savedList, sequence.Name, string.format("%.1fs%s", length, if sequence.Loop then " · loop" else ""), sequence == state.picked, function()
			state.loop, preview.loop = sequence.Loop, sequence.Loop
			player.setLoop(sequence.Loop)
			nameBox.Text = sequence.Name
			for key, value in pairs(PRIORITY) do
				if value == sequence.Priority then
					state.priority = key
					showPriority(key)
				end
			end
			-- bones it was saved without show as off, and can be turned back on
			state.off = Rig.bonesOff(sequence)
			fillBones(boneRows(), state.off)
			state.fps = 60
			play(Rig.withBones(sequence, {}))
			say("Playing " .. sequence.Name .. ".")
			state.picked = sequence
			refreshSaved()
		end)
	end
end

-- every clip at once
local publishRow, publishHead = hud:block(saveTool, "Every clip, in one go", 270, "publish")
local publishList = hud:block(saveTool, "What goes", 270, "publish")
local idsRow = hud:block(saveTool, "Their IDs", 250, "publish")
local publishing = false
local publishAll: TextButton
local publishTo = UI.text(publishRow, "", { color = C.dim })
local publishNote = UI.text(publishRow, "", { color = C.dim, wrap = true })
local goes = UI.scroll(publishList, 1)
local function refreshPublish()
	if publishing or hud.openId ~= "save" or saveTool.page ~= "publish" then
		return
	end
	for _, child in ipairs(goes:GetChildren()) do
		if child:IsA("GuiObject") then
			child:Destroy()
		end
	end
	local model = state.model
	local entries = if model then Publish.plan(model, Rig.saved(model)) else {}
	local counts = { new = 0, changed = 0, same = 0 }
	for _, entry in ipairs(entries) do
		counts[entry.how] += 1
		UI.item(goes, entry.name, if entry.how == "same" then "up to date" else entry.how, entry.how ~= "same", function()
			say(if entry.id then entry.name .. " is rbxassetid://" .. entry.id else entry.name .. " gets its ID when it is published.")
		end)
	end
	publishHead.title.Text = "Every clip, in one go"
	publishAll.Text = if #entries == 0 then "Nothing saved yet"
		elseif counts.new + counts.changed == 0 then "All up to date"
		elseif counts.changed == 0 then string.format("Publish %d new", counts.new)
		elseif counts.new == 0 then string.format("Publish %d changed", counts.changed)
		else string.format("Publish %d new, %d changed", counts.new, counts.changed)
	publishNote.Text = "Sent again, a clip keeps its ID."
	task.spawn(function()
		local _, whose = Publish.owner()
		publishTo.Text = "They go to " .. whose .. "."
	end)
end
local function publishEvery(send: Publish.Send?)
	local model = state.model
	if publishing or not needRig() or not model then
		return
	end
	local entries = Publish.plan(model, Rig.saved(model))
	local listed = Publish.list(model, entries)
	local waiting = 0
	for _, entry in ipairs(entries) do
		waiting += if entry.how == "same" then 0 else 1
	end
	if waiting == 0 then
		say(if #entries == 0 then "Save an animation on this rig first." elseif listed then "The list has the new names now." else "Every clip is up to date.", #entries == 0)
		return
	end
	if not send then
		say("This Studio can't do that yet. Update it, or publish them one by one under Save.", true)
		return
	end
	publishing = true
	local ok, made, changed, failed = pcall(function()
		return Publish.run(model, entries, send, (Publish.owner()), task.wait, function(text)
			publishAll.Text = text
		end)
	end)
	publishing = false
	refreshPublish()
	if not ok then
		say("Publishing stopped: " .. tostring(made), true)
		return
	end
	local done = {}
	if made > 0 then
		table.insert(done, made .. " new")
	end
	if changed > 0 then
		table.insert(done, changed .. " changed")
	end
	local text = if #done > 0 then "Published " .. table.concat(done, ", ") .. "." else ""
	if #failed == 1 or (#failed > 0 and #done == 0) then
		text ..= string.format(" Not %s: %s", failed[1][1], failed[1][2])
	elseif #failed > 1 then
		text ..= string.format(" %d didn't go, %s first: %s", #failed, failed[1][1], failed[1][2])
	end
	say(text, #failed > 0)
end
publishAll = UI.button(publishRow, "Publish", function()
	publishEvery(Publish.roblox())
end, "main")
publishAll.LayoutOrder = 0
UI.text(idsRow, "In a script on the rig: AnimationIds.", { color = C.dim })
local idsButtons = UI.row(idsRow, 2)
UI.button(idsButtons, "Select it", function()
	local module = state.model and state.model:FindFirstChild(Publish.MODULE)
	if module then
		Selection:Set({ module })
	else
		say("It is made the first time you publish.", true)
	end
end)
UI.button(idsButtons, "Forget them", function()
	local model = state.model
	if model and not publishing and record("forget the animation IDs", function()
		Publish.forget(model, Rig.saved(model))
	end) then
		say("The next time every clip gets a new ID. Ctrl+Z brings these back.")
		refreshPublish()
	end
end)
UI.text(idsRow, "Forget them on a rig that came from someone else.", { color = C.dim, wrap = true })
hud.onPage, refreshList = refreshPublish, refreshPublish

-- what can be done with the saved animation last clicked
local function pickedTool(parent: Instance, label: string, action: (KeyframeSequence) -> ())
	UI.button(parent, label, function()
		local sequence = state.picked
		if sequence and sequence.Parent then
			action(sequence)
		else
			refreshSaved()
		end
	end)
end
local toolRow = UI.row(savedTools, 2)
pickedTool(toolRow, "To Blender", function()
	toBlender()
end)
pickedTool(toolRow, "Select it", function(sequence)
	Selection:Set({ sequence })
end)
local toolRow2 = UI.row(savedTools, 2)
pickedTool(toolRow2, "Publish…", function(sequence)
	local before = Selection:Get()
	Selection:Set({ sequence })
	local ok, err = pcall(function()
		plugin:SaveSelectedToRoblox()
	end)
	Selection:Set(before)
	say(if ok then "Finish the upload of " .. sequence.Name .. " in Roblox's dialog." else tostring(err), not ok)
end)
pickedTool(toolRow2, "Delete", function(sequence)
	local name = sequence.Name
	if record("delete animation " .. name, function()
		sequence.Parent = nil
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

-- Save several clips at once, as one undo step. clips: { name, loop, priority, get = () -> its animation }.
-- Returns what to say, and whether something is wrong with it. One that fails doesn't stop the rest.
local function saveClips(model: Model, clips: { any }): (string, boolean)
	local made, failed, why, more = {}, {}, "", ""
	for _, clip in ipairs(clips) do
		local ok, err = pcall(function()
			local data = clip.get()
			more = if more == "" then giveHands(model, data) else more
			local rig = Rig.new(model)
			assert(rig:load(data) > 0, "none of its bones are on " .. model.Name)
			local sequence = rig:toKeyframeSequence(clip.loop == true, PRIORITY[clip.priority] or Enum.AnimationPriority.Action)
			sequence.Name = tostring(clip.name)
			table.insert(made, sequence)
		end)
		if not ok then
			table.insert(failed, tostring(clip.name))
			why = (tostring(err):gsub("^.-:%d+: ", ""))
		end
	end
	if #made > 0 then
		local saved = record(string.format("save %d clips", #made), function()
			local folder = animSaves(model)
			for _, sequence in ipairs(made) do
				sequence.Name = uniqueName(folder, sequence.Name)
				sequence.Parent = folder
			end
		end)
		if not saved then
			return "Studio could not save them.", true
		end
	end
	if model == state.model then
		refreshSaved()
	end
	local text = string.format("Saved %d clips on %s.%s", #made, model.Name, more)
	if #failed > 0 then
		text ..= string.format(" Not %s: %s", table.concat(failed, ", "), why)
	end
	return text, #failed > 0
end

local bringRow = hud:block(saveTool, "From a file or the place", 190, "bring")
local pastePanel = hud:block(saveTool, "Or paste it", 260, "bring")
local fbxRow = hud:block(saveTool, "FBX", 190, "bring")
UI.button(bringRow, "Use selected", function()
	local sequence = Selection:Get()[1]
	if not sequence or not sequence:IsA("KeyframeSequence") then
		say("Select a KeyframeSequence in the Explorer first.", true)
		return
	end
	if needRig() then
		nameBox.Text = sequence.Name
		state.fps = 60
		play(Rig.withBones(sequence, {}))
		say("Playing " .. sequence.Name .. ". Save to rig keeps a copy.")
	end
end)

local function isR6(model: Model): boolean
	local humanoid = model:FindFirstChildOfClass("Humanoid")
	return humanoid ~= nil and humanoid.RigType == Enum.HumanoidRigType.R6
end
local pasteBox = UI.field(pastePanel, "", "Paste animation text here", 2 * UI.ROW + UI.GAP)
pasteBox.MultiLine = true
pasteBox.TextWrapped = true
pasteBox.TextYAlignment = Enum.TextYAlignment.Top
-- text: what was pasted; "" for what Blender copied last. A text box cuts a long paste short (at 16384 characters, and
-- an animation with fingers is ten times that), so Blender is asked for the whole of it.
local pasting = false
local function paste(text: string)
	if pasting or not needRig() then
		return
	end
	pasting = true
	local start = (string.gsub(text, "%s", ""))
	local ok, data = false, nil :: any
	if start ~= "" then
		ok, data = pcall(Connection.decode, text)
	end
	local problem = "That text is not an animation."
	if not ok then
		local there, whole = conn:copied()
		if there and string.sub(whole, 1, #start) == start then
			ok, data = pcall(Connection.decode, whole)
		elseif start == "" then
			problem = "Nothing came from Blender. Press Copy to clipboard there first (Mastery › Roblox › Animation)."
		elseif #start > 16000 then
			problem = "Studio cut that text short. Copy it again in Blender and leave Blender open, or use Save .rbxanim there and Open a file… here."
		end
	end
	pasting = false
	if not ok then
		say(problem, true)
		return
	end
	local loaded, more = loadData(data)
	if loaded then
		pasteBox.Text = ""
		say("Pasted on " .. (state.model :: Model).Name .. "." .. more .. " Save to rig keeps it.")
	end
end
UI.button(pastePanel, "Paste from Blender", function()
	paste("")
end)
UI.hint(pastePanel, "The last animation you copied there. Text pasted in the box loads by itself.")
local pastedBefore = 0
pasteBox:GetPropertyChangedSignal("Text"):Connect(function()
	local length = #pasteBox.Text
	if length - pastedBefore > 40 then -- pasted, not typed
		task.defer(paste, pasteBox.Text)
	end
	pastedBefore = length
end)
UI.button(bringRow, "Open a file…", function()
	local ok, file = pcall(function()
		return StudioService:PromptImportFile({ "rbxanim", "json", "txt" })
	end)
	if not ok or not file then
		return
	end
	local decoded, data = pcall(Connection.decode, (file :: File):GetBinaryContents())
	if not decoded then
		say("That file is not an animation.", true)
		return
	end
	if type(data) == "table" and type(data.clips) == "table" then -- Blender's Every clip to a file
		if needRig() then
			for _, clip in ipairs(data.clips) do
				clip.get = function()
					return clip.animation
				end
			end
			say(saveClips(state.model :: Model, data.clips))
		end
		return
	end
	local loaded, more = loadData(data)
	if loaded then
		nameBox.Text = string.gsub((file :: File).Name, "%.%w+$", "")
		say("Loaded " .. (file :: File).Name .. "." .. more)
	end
end)

-- Roblox's own FBX prompts: an animation for this rig, or a whole rig (its meshes are uploaded by Roblox).
UI.button(fbxRow, "FBX animation…", function()
	if not needRig() then
		return
	end
	local model = state.model :: Model
	local ok, sequence = pcall(function()
		return plugin:ImportFbxAnimationAsync(model, not isR6(model))
	end)
	if not ok or not sequence then
		say("No FBX animation came in: " .. (tostring(sequence):gsub("^.-:%d+: ", "")), true)
		return
	end
	record("import FBX animation", function()
		sequence.Name = uniqueName(animSaves(model), if sequence.Name == "ImportedAnimation" then "FBX animation" else sequence.Name)
		sequence.Parent = animSaves(model)
	end)
	refreshSaved()
	say("Saved " .. sequence.Name .. " on " .. model.Name .. "; click it to play.")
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
local handSec = hud:block(handTool, "Hands", 220)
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
local missing: { model: Model?, locked: { any } } = { locked = {} } -- the rig sent last, and what Blender has blocks for

-- Build this rig's armature in Blender, over the Studio link. The copy is moved, never the rig in the place.
local function sendRig(model: Model)
	local RigSend = require(script.RigSend) -- (the main script is short of locals)
	if not conn.connected then
		connect()
		if not conn.connected then
			return
		end
	end
	preview:stop()
	say("Sending " .. model.Name .. " to Blender…")
	local ok, bytes = pcall(function()
		local wasArchivable = model.Archivable
		model.Archivable = true
		local copy = model:Clone()
		model.Archivable = wasArchivable
		for _, descendant in ipairs(copy:GetDescendants()) do
			if descendant.Name == "AnimSaves" or descendant:IsA("BaseScript") then
				descendant:Destroy()
			end
		end
		Hands.remove(copy) -- Blender has its own, with controls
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
	-- Roblox gives Blender few of the newer meshes, as it asks without an account. Studio opens the ones that are yours.
	local _, problems = RigSend.send(conn, bytes, function(done, all)
		say(string.format("Sending %s to Blender… mesh or image %d of %d", model.Name, done, all))
	end)
	local sent, result = conn:sendRig(model.Name, bytes)
	if not sent then
		say("Blender did not take it: " .. tostring(result), true)
		return
	end
	missing.model, missing.locked = model, if type(result.locked) == "table" then result.locked else {}
	if not result.armature then
		say("Blender imported " .. model.Name .. ", but it has no joints, so there is no armature." .. RigSend.lockedNote(result, problems) .. RigSend.picturesNote(result), true)
		return
	end
	conn:connect()
	state.armature = result.armature
	save("Armature", result.armature)
	setArmatureText(result.armature)
	say(string.format("%s is in Blender as %s (%d bones), picked in Sync.%s", model.Name, result.armature, result.bones, RigSend.lockedNote(result, problems) .. RigSend.picturesNote(result)))
end

UI.button(blenderSec, "Send rig to Blender", function()
	if needRig() then
		sendRig(state.model :: Model)
	end
end, "main")
UI.button(blenderSec, "Get missing parts", function()
	if not needRig() then
		return
	end
	local model = state.model :: Model
	if missing.model ~= model then -- not sent yet: that comes first, and says what is missing
		sendRig(model)
	elseif #missing.locked == 0 then
		say("Nothing of " .. model.Name .. " is missing in Blender. Boxes on it? Send the rig again.")
	end
	if missing.model == model and #missing.locked > 0 and require(script.RigSend).fetch(conn, model, missing.locked, say) then
		missing.locked = {}
	end
end)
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
	local hands = Hands.of(model) -- (Blender has its own, with controls)
	if hands then
		hands.Parent = nil
	end
	local exported = saveSelection(model, model.Name)
	if hands then
		hands.Parent = model
	end
	if exported then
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
		for _, armature in ipairs(conn.armatures) do
			if armature.name == state.armature then
				for _, bone in ipairs(armature.bones or {}) do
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
	local restAt = ok and rest[bone]
	if not restAt then
		say("Blender did not say where " .. bone .. " is: " .. tostring(rest), true)
		return
	end
	local made: Instance? = nil
	if record("add joint " .. bone, function()
		made = state.rig:addJoint(bone, restAt.parent or "", CFrame.new(table.unpack(restAt.relative)))
	end) then
		reloadRig()
		Selection:Set({ made :: Instance })
		say("Added " .. bone .. " on " .. tostring(restAt.parent) .. ". Weld a prop to it with Weld to….")
	end
end)

UI.hint(jointSec, "A prop or handle bone needs a joint here to be animated.")

-- Finger hands: on the selected rig, and on every character of the game.
UI.button(handSec, "Put hands on this rig", function()
	if not needRig() then
		return
	end
	local model = state.model :: Model
	if Hands.of(model) then
		say(model.Name .. " has hands already.")
	elseif not Hands.fits(model) then
		say("Hands go on an R6 rig: " .. model.Name .. " has no Left Arm and Right Arm.", true)
	else
		local seats = HandsFit.seats(model)
		if record("hands on " .. model.Name, function()
			Hands.add(model, nil, seats)
		end) then
			reloadRig()
			say("The hands are in " .. model.Name .. "'s arms. They come out when an animation with fingers plays.")
		end
	end
end)
UI.button(handSec, "Take them off", function()
	if not needRig() then
		return
	end
	local model = state.model :: Model
	if not Hands.of(model) then
		say(model.Name .. " has no hands on.")
		return
	end
	preview:stop()
	if record("hands off " .. model.Name, function()
		Hands.remove(model)
	end) then
		reloadRig()
		say("Took the hands off " .. model.Name .. ".")
	end
end)
UI.button(handSec, "Put them in my game", function()
	local home = game:GetService("ServerScriptService")
	if home:FindFirstChild("Finger Hands") then
		say("They are in your game already: Finger Hands in ServerScriptService.")
		return
	end
	local ok, why = record("hands in the game", function()
		local made = Instance.new("Script")
		made.Name, made.Source = "Finger Hands", script.HandsGame.Source
		script.Hands:Clone().Parent = made
		script.Pieces:Clone().Parent = made
		made.Parent = home
	end)
	say(if ok then "Every R6 character in your game gets hands now: Finger Hands in ServerScriptService." else "Studio could not add them: " .. tostring(why), not ok)
end)
UI.hint(handSec, "R6 only. A hand stays in its arm until an animation has fingers.")

local fingers = HandsTool.new({
	hud = hud, tool = handTool, gui = gui, core = CoreGui, say = say, needRig = needRig, setting = setting, save = save,
	model = function()
		return state.model
	end,
	editing = function()
		return Rig.eclipseEditing(CoreGui)
	end,
	still = function()
		preview:stop()
	end,
})
hud.viewHolds = fingers.holds

local hideBody = setting("HideBody", true) :: boolean
UI.button(dressSec, "Auto-weld to R6", function()
	local sources, rig = {}, nil :: Model?
	for _, picked in ipairs(Selection:Get()) do
		if Rig.isPluginGui(picked) then
			continue
		elseif Dress.isR6(picked) then
			rig = picked :: Model
		elseif picked:IsA("Model") or picked:IsA("Folder") or picked:IsA("BasePart") then
			if picked:FindFirstChildOfClass("Humanoid") then
				say(picked.Name .. " is already a rig, and not an R6 one.", true)
				return
			end
			table.insert(sources, picked)
		end
	end
	if #sources == 0 then
		say("Select the character model (and an R6 rig too, to use that one).", true)
		return
	end
	if not rig then
		local parentModel = Rig.modelOf(sources[1].Parent)
		rig = if Dress.isR6(parentModel) then parentModel else nil
	end
	preview:stop()
	local name = sources[1].Name
	local id = History:TryBeginRecording("Mastery: auto-weld " .. name)
	local ok, result = pcall(Dress.run, sources, rig, hideBody)
	if id then
		History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
			else Enum.FinishRecordingOperation.Cancel)
	end
	if not ok then
		say((tostring(result):gsub("^.-:%d+: ", "")), true)
		return
	end
	local function names(list: { BasePart }): string
		local listed = {}
		for index, entry in ipairs(list) do
			listed[index] = entry.Name
		end
		return table.concat(listed, ", ")
	end
	local lines = { string.format("Welded %d pieces to %s.", #result.pieces, if result.built then "a new R6 rig" else result.rig.Name) }
	if #result.loose > 0 then
		table.insert(lines, "Not on the body, left loose: " .. names(result.loose) .. " (Weld to… puts it in a hand).")
	end
	if #result.unsure > 0 then
		table.insert(lines, "Check: " .. names(result.unsure) .. ".")
	end
	local spans = {}
	for _, piece in ipairs(result.pieces) do
		if piece.spans then
			table.insert(spans, string.format("%s is one mesh over both %s", piece.part.Name, piece.spans))
		end
	end
	if #spans > 0 then
		table.insert(lines, table.concat(spans, "; ") .. (if #spans == 1 then ", so it" else ", so they") .. " can't move with them. Press Split left / right.")
	end
	for _, note in ipairs(result.notes) do
		table.insert(lines, "Note: " .. note .. ".")
	end
	Selection:Set({ result.rig })
	useModel(result.rig)
	if result.loose[1] and #spans == 0 then
		Selection:Set({ result.loose[1] }) -- so Weld to… is the next click
	end
	say(table.concat(lines, " "), #result.unsure > 0 or #result.notes > 0 or #spans > 0)
end)
UI.switch(dressSec, "Hide the rig's body under it", hideBody, function(on)
	hideBody = on
	save("HideBody", on)
end)
UI.text(dressSec, "Select the model first.", { color = C.dim })

local splitting = false
UI.button(dressSec, "Split left / right", function()
	if splitting then
		say("Still splitting…")
		return
	end
	local rig, only = nil :: Model?, {}
	for _, picked in ipairs(Selection:Get()) do
		local at: Instance? = picked
		while at and not Dress.isR6(at) do
			at = at.Parent
		end
		rig = rig or at :: Model?
		if picked ~= at then
			only[picked] = true
			for _, inside in ipairs(picked:GetDescendants()) do
				only[inside] = true
			end
		end
	end
	if not rig then
		say("Auto-weld the character first, then select its rig, or the sleeves or trousers on it.", true)
		return
	end
	local model = rig :: Model
	preview:stop()
	local found = Dress.spanning(model, if next(only) then only else nil)
	if #found == 0 then
		say("No mesh here covers both arms or both legs.", true)
		return
	end
	splitting = true
	say("Splitting " .. tostring(#found) .. (if #found == 1 then " mesh…" else " meshes…"))
	local jobs, whole = {}, {}
	local ok, problem = pcall(function()
		for _, item in ipairs(found) do
			local job = Split.make(item.part, model, item.kind)
			if job then
				table.insert(jobs, job)
			else
				table.insert(whole, item.part.Name)
			end
		end
	end)
	splitting = false
	local names, pieces = {}, {}
	if #jobs > 0 then -- one that failed does not undo the ones before it: those are uploaded
		local id = History:TryBeginRecording("Mastery: split left / right")
		for _, job in ipairs(jobs) do
			Split.place(job, model)
			table.insert(names, job.part.Name)
			table.move(job.pieces, 1, #job.pieces, #pieces + 1, pieces)
		end
		if id then
			History:FinishRecording(id, Enum.FinishRecordingOperation.Commit)
		end
		Selection:Set(pieces)
	end
	local lines = {}
	if #names > 0 then
		table.insert(lines, "Split " .. table.concat(names, ", ") .. " into " .. #pieces .. " pieces, each on its own limb.")
	end
	if #whole > 0 then
		table.insert(lines, table.concat(whole, ", ") .. " has nothing to split.")
	end
	if not ok then
		table.insert(lines, (tostring(problem):gsub("^.-:%d+: ", "")))
	end
	say(table.concat(lines, " "), not ok)
end)
UI.hint(dressSec, "For sleeves or trousers in one mesh. Uploads the pieces to your account, as importing does.")

local weaponLine: TextLabel -- set below

local function weaponParts(weapon: Instance): { [Instance]: boolean }
	local set = {}
	if weapon:IsA("BasePart") then
		set[weapon] = true
	end
	for _, descendant in ipairs(weapon:GetDescendants()) do
		if descendant:IsA("BasePart") then
			set[descendant] = true
		end
	end
	return set
end

-- The joints that hold the weapon to the rig: { joint, rigPart, weaponPart }.
local function grips(weapon: Instance): { any }
	local found = {}
	if not state.model then
		return found
	end
	local parts = weaponParts(weapon)
	local seen = {}
	for _, searched in ipairs({ state.model :: Instance, weapon }) do
		for _, joint in ipairs(searched:GetDescendants()) do
			if not seen[joint] and (joint:IsA("Motor6D") or joint:IsA("Weld") or joint:IsA("WeldConstraint")) then
				seen[joint] = true
				local part0, part1 = (joint :: any).Part0, (joint :: any).Part1
				if part0 and part1 then
					if parts[part0] and not parts[part1] and part1:IsDescendantOf(state.model) then
						table.insert(found, { joint = joint, rigPart = part1, weaponPart = part0 })
					elseif parts[part1] and not parts[part0] and part0:IsDescendantOf(state.model) then
						table.insert(found, { joint = joint, rigPart = part0, weaponPart = part1 })
					end
				end
			end
		end
	end
	return found
end

local function showWeapon(weapon: Instance)
	local weaponGrips = grips(weapon)
	local outside = Weld.outsideJoints(weapon)
	weaponLine.Text = if #weaponGrips > 0 then weapon.Name .. " → " .. weaponGrips[1].rigPart.Name
		elseif #outside > 0 then weapon.Name .. " → " .. outside[1].outside.Name
		else weapon.Name
end

-- The handle's name as a weld is told it: nil without one.
local handleBox: TextBox -- set below
local function handleArg(): string?
	return if state.handle then handleBox.Text else nil
end
-- ", on Handle", for what a weld says it did
local function onHandle(weapon: Instance): string
	local handle = Weld.handleOf(weapon)
	if not handle then
		return ""
	end
	local typed = string.match(handleBox.Text, "^%s*(.-)%s*$")
	return ", on the invisible part " .. handle.Name
		.. (if typed ~= "" and handle.Name ~= typed then " (this rig already has a " .. typed .. ")" else "")
end

local weldPopup
weldPopup = WeldPopup.new(hud, swordTool, {
	handle = function(target)
		return if state.handle then Weld.handleName(target or workspace, handleBox.Text) else nil
	end,
	say = function(text, bad)
		say(text, bad)
	end,
	onWeld = function(weapon, target, snap, animatable, rig, sword, name)
		preview:stop()
		local id = History:TryBeginRecording("Mastery: weld " .. weapon.Name)
		local ok, joint
		if sword then
			ok, joint = pcall(Weld.holdSword, weapon, target, sword, animatable, rig, state.light, name, handleArg())
		else
			ok, joint = pcall(Weld.weld, weapon, target, { snap = snap, animatable = animatable, rig = rig, light = state.light,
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
		state.weapon = weapon
		showWeapon(weapon)
		weldPopup:close()
		if animatable or state.handle then
			reloadRig() -- it is a channel of the rig now
		end
		refreshHeld()
		Selection:Set({ weapon })
		say(string.format("Welded %s to %s (%s%s)%s.", weapon.Name, target.Name, (joint :: Instance).ClassName,
			if sword then ", held as a sword" elseif snap then ", snapped to the grip" else ", in place", onHandle(weapon)))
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
	local weapon = Weld.weaponOf(inst)
	if not weapon or weapon:FindFirstChildOfClass("Humanoid")
		or (weapon:IsA("BasePart") and (weapon.Locked or (Weld.BODY[weapon.Name] and Rig.modelOf(weapon) ~= nil))) then
		return nil
	end
	return weapon
end

-- The same, for a sword that is one piece of a bigger model: the piece itself, not the model. + its shape
local function clickedSword(inst: Instance?): (Instance?, Sword.Shape?)
	local weapon = clickedWeapon(inst)
	if not weapon then
		return nil, nil
	end
	local shape = Weld.shape(weapon)
	if weapon ~= inst and (inst :: Instance):IsA("BasePart") and not (shape and shape.long and Weld.oneThing(weapon)) then
		local ownWeapon = Weld.shape(inst :: Instance)
		if ownWeapon and ownWeapon.long then
			return inst, ownWeapon
		end
	end
	return weapon, shape
end

-- -> true when it is in the hand (or can't be, and the reason is shown); false to keep waiting for a click
local function holdSword(weapon: Instance, shape: Sword.Shape?): boolean
	if not shape or not shape.long then
		say(weapon.Name .. " isn't shaped like a sword. Click another, or use Weld to… with Hold as a sword on.", true)
		return false
	end
	local rig = if state.model and state.model.Parent and state.model ~= weapon then state.model else Weld.rigs(weapon)[1]
	if not rig then
		say("No rig in the workspace to hold it.", true)
		return true
	end
	local hand = Sword.hand(rig, state.hand)
	if not hand or hand:IsDescendantOf(weapon) then
		weldPopup:open(weapon, rig, state.animatable)
		say("Found no " .. string.lower(state.hand) .. " hand on " .. rig.Name .. "; pick the part.", true)
		return true
	end
	preview:stop()
	local _, heldBefore = Weld.heldBy(weapon) -- one already on a Motor6D stays animatable
	local animatable = (heldBefore or state.animatable) and not hand:IsA("Bone")
	local id = History:TryBeginRecording("Mastery: hold " .. weapon.Name)
	local ok, joint, oneEdge = pcall(Weld.holdSword, weapon, hand, shape, animatable, rig, state.light, nil, handleArg())
	if id then
		History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
			else Enum.FinishRecordingOperation.Cancel)
	end
	if not ok then
		say((tostring(joint):gsub("^.-:%d+: ", "")), true)
		return true
	end
	state.weapon = weapon
	showWeapon(weapon)
	if (animatable or state.handle) and rig == state.model then
		reloadRig()
	end
	refreshHeld()
	local lines = { string.format("%s is in %s's %s%s.", weapon.Name, rig.Name, hand.Name, onHandle(weapon)) }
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
	local weapon, shape = clickedSword(Selection:Get()[1])
	if weapon then
		if holdSword(weapon, shape) then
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
	local weapon, shape = clickedSword(inst)
	if not weapon then
		say(inst.Name .. " is not a weapon; click the sword.", true)
	elseif holdSword(weapon, shape) then
		wait(false)
	end
end)

weaponLine = UI.pair(holdSec, "Picked", "none", 50)

local function turnButton(parent: Instance, label: string, how: string, done: string)
	UI.button(parent, label, function()
		-- the sword last put in a hand, unless another held one is selected
		local selected, weapon = Selection:Get()[1], state.weapon
		if not weapon or not weapon.Parent or (selected and selected ~= weapon and not selected:IsDescendantOf(weapon)) then
			local other = clickedSword(selected)
			weapon = if other and Weld.heldBy(other) then other else weapon
		end
		if not weapon or not weapon.Parent then
			say("Select the sword to turn.", true)
			return
		end
		preview:stop()
		local id = History:TryBeginRecording("Mastery: " .. string.lower(label) .. " " .. weapon.Name)
		local ok, err = pcall(Weld.turnHeld, weapon, how)
		if id then
			History:FinishRecording(id, if ok then Enum.FinishRecordingOperation.Commit
				else Enum.FinishRecordingOperation.Cancel)
		end
		say(if ok then weapon.Name .. done else (tostring(err):gsub("^.-:%d+: ", "")), not ok)
	end)
end
turnButton(turnSec, "Flip ends", "ends", " is held by its other end.")
turnButton(turnSec, "Flip edge", "edge", "'s edge faces the other way.")
turnButton(turnSec, "Turn 90°", "quarter", " turned 90° in the hand.")

local weldRow = UI.row(propSec, 2)
UI.button(weldRow, "Weld to…", function()
	local picked = Selection:Get()[1]
	local weapon = clickedSword(picked) or Weld.weaponOf(picked)
	if not weapon then
		say("Select the weapon (a tool, model or part) first.", true)
		return
	end
	if Rig.isRig(weapon) and weapon:FindFirstChildOfClass("Humanoid") then
		say("That is a rig; select the weapon.", true)
		return
	end
	state.weapon = weapon
	showWeapon(weapon)
	weldPopup:open(weapon, state.model, state.animatable)
end)
UI.button(weldRow, "Unweld", function()
	local weapon = Weld.weaponOf(Selection:Get()[1]) or state.weapon
	if not weapon or not weapon.Parent then
		say("Select the weapon to unweld.", true)
		return
	end
	local count = 0
	local handle = Weld.handleOf(weapon)
	preview:stop()
	record("unweld " .. weapon.Name, function()
		count = Weld.detach(weapon)
	end)
	if state.rig and (handle or state.rig.byName[(Weld.mainPart(weapon) :: BasePart).Name]) then
		reloadRig()
	end
	refreshHeld()
	showWeapon(weapon)
	say(if count > 0 then string.format("Took %s off the rig (%d joint%s).", weapon.Name, count, if count == 1 then "" else "s")
		else weapon.Name .. " was not welded to anything.")
end)

local weaponRow = UI.row(propSec, 2)
UI.button(weaponRow, "Pick selected", function()
	local selected = Selection:Get()[1]
	if not selected then
		say("Select the weapon in the Explorer first.", true)
		return
	end
	local weapon: Instance = selected
	if weapon:IsA("BasePart") then
		local parentModel = weapon.Parent
		if parentModel and (parentModel:IsA("Tool") or parentModel:IsA("Accoutrement") or (parentModel:IsA("Model") and not parentModel:IsA("WorldRoot")))
			and parentModel ~= state.model then
			weapon = parentModel
		end
	end
	if weapon == state.model then
		say("That is the rig; select the weapon.", true)
		return
	end
	state.weapon = weapon
	showWeapon(weapon)
end)
UI.button(weaponRow, "Export .rbxm", function()
	local weapon = state.weapon
	if not weapon or not weapon.Parent then
		say("Pick a weapon first.", true)
		return
	end
	local wasArchivable = weapon.Archivable
	weapon.Archivable = true
	local copy = weapon:Clone()
	weapon.Archivable = wasArchivable
	for _, descendant in ipairs(copy:GetDescendants()) do
		if descendant:IsA("Humanoid") or descendant:IsA("AnimationController") then
			descendant:Destroy()
		end
	end
	-- the grip travels as attributes, read by the .rbxm importer in Blender (RBXMonkey's names)
	local weaponGrips = grips(weapon)
	copy:SetAttribute("BlenderGripCount", tostring(#weaponGrips))
	copy:SetAttribute("BlenderGripVersion", "1")
	local function comps(cframe: CFrame): string
		local list = { cframe:GetComponents() }
		for index, component in ipairs(list) do
			list[index] = string.format("%.6g", component)
		end
		return table.concat(list, ",")
	end
	for i, entry in ipairs(weaponGrips) do
		local joint = entry.joint
		local c0, c1
		if joint:IsA("WeldConstraint") then
			c0, c1 = entry.rigPart.CFrame:ToObjectSpace(entry.weaponPart.CFrame), CFrame.identity
		elseif joint.Part0 == entry.rigPart then
			c0, c1 = joint.C0, joint.C1
		else
			c0, c1 = joint.C1, joint.C0
		end
		local prefix = string.format("BlenderGrip%d_", i - 1)
		copy:SetAttribute(prefix .. "Root", entry.weaponPart.Name)
		copy:SetAttribute(prefix .. "Bone", entry.rigPart.Name)
		copy:SetAttribute(prefix .. "JointType", joint.ClassName)
		copy:SetAttribute(prefix .. "JointName", joint.Name)
		copy:SetAttribute(prefix .. "C0", comps(c0))
		copy:SetAttribute(prefix .. "C1", comps(c1))
	end
	copy.Parent = workspace
	local ok = saveSelection(copy, weapon.Name)
	copy:Destroy()
	if ok then
		say(string.format("Exported %s.rbxm with %d grip(s).", weapon.Name, #weaponGrips))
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
	for _, child in ipairs(heldList:GetChildren()) do
		if child:IsA("GuiObject") then
			child:Destroy()
		end
	end
	local items = if state.model then Weld.held(state.model) else {}
	heldBlock.title.Text = "Held by this rig · " .. #items
	hud:show(heldBlock, #items > 0)
	for _, entry in ipairs(items) do
		UI.item(heldList, entry.item.Name, entry.target.Name .. (if entry.animatable then " · animatable" else ""), state.weapon == entry.item, function()
			state.weapon = entry.item
			showWeapon(entry.item)
			Selection:Set({ entry.item })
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
hud:pages(setupTool, { { id = "setup", label = "Setup" }, { id = "keys", label = "Shortcuts" }, { id = "credits", label = "Credits" } }, "setup")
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

local howKeys = hud:block(setupTool, "Set your own keys", 300, "keys")
for _, step in ipairs({ "1. File > Advanced > Customize Shortcuts.", "2. Type Mastery in its search box.", "3. Click beside an action and press your keys." }) do
	UI.hint(howKeys, step).TextColor3 = C.text
end
local whatKeys = hud:block(setupTool, "What can have one", 250, "keys")
for _, line in ipairs({ "Each tool: opens its card, or closes it.", "The dock: shows or hides it.", "Play or pause the animation." }) do
	UI.hint(whatKeys, line)
end

for _, entry in ipairs(Credits) do
	local credit = hud:block(setupTool, entry.name, 220, "credits")
	UI.text(credit, entry.who, { wrap = true })
	UI.hint(credit, entry.where)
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
		for _, armature in ipairs(conn.armatures) do
			if armature.name == state.armature then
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
	for _, descendant in ipairs(Rig.every(workspace, "Model")) do
		if descendant.Name == name and Rig.isRig(descendant) then
			return descendant :: Model
		end
	end
	return nil
end

local function doSave(ask: any, model: Model): string
	local rig = Rig.new(model)
	local ok, data = conn:fetch(ask.armature, rig:restCalibration())
	assert(ok, "could not read the animation: " .. tostring(data))
	local more = giveHands(model, data)
	rig = Rig.new(model) -- with its hands
	assert(rig:load(data) > 0, "none of its bones are on " .. model.Name)
	local sequence = rig:toKeyframeSequence(ask.loop == true, PRIORITY[ask.priority] or Enum.AnimationPriority.Action)
	assert(record("save " .. ask.name, function()
		sequence.Name = uniqueName(animSaves(model), ask.name)
		sequence.Parent = animSaves(model)
	end), "Studio could not save it")
	if model == state.model then
		refreshSaved()
	end
	return string.format("Saved %s on %s.%s", sequence.Name, model.Name, more)
end

local function doClips(ask: any, model: Model): (string, boolean)
	local rest = Rig.new(model):restCalibration()
	for _, clip in ipairs(ask.clips) do
		clip.get = function()
			local ok, data = conn:fetch(ask.armature, rest or {}, clip.action)
			assert(ok, "could not read it: " .. tostring(data))
			return data
		end
	end
	return saveClips(model, ask.clips)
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

-- A script something is kept in: a ModuleScript in a folder on the model. also: what is saved with it, in the same undo step.
local function saveModule(model: Instance, folderName: string, name: string, source: string, also: ((ModuleScript) -> ())?): ModuleScript
	local module = Instance.new("ModuleScript")
	local ok, why = record("save " .. name, function()
		module.Source = source
		local folder = model:FindFirstChild(folderName)
		if not folder then
			folder = Instance.new("Folder")
			;(folder :: Instance).Name = folderName
			;(folder :: Instance).Parent = model
		end
		module.Name = uniqueName(folder :: Instance, name)
		module.Parent = folder
		if also then
			also(module)
		end
	end)
	assert(ok, "Studio could not save it: " .. tostring(why))
	return module
end

-- Sent again it gets a new name, and nothing is overwritten: say which one the game's scripts still use.
local function older(module: ModuleScript, name: string): string
	return if module.Name == name then "" else string.format(" Your scripts still use %s until you change the name in them.", name)
end

local function doCamera(ask: any, model: Model): string
	local source = CameraFile.write(script.CameraShot.Source, ask.shot)
	assert(#source < 199000, "the camera's move is too long for one script. Send it in parts, with a shorter frame range")
	local shot = saveModule(model, "CameraShots", ask.name, source)
	lastShot = shot
	if throughCamera and throughOf == model then -- looking through the one before
		readCamera()
	end
	return string.format("Saved %s in %s's CameraShots.%s", shot.Name, model.Name, older(shot, ask.name))
end

local function doDriver(ask: any, model: Instance): string
	local source = DriverFile.write(script.LiveDriver.Source, ask.driver)
	assert(#source < 199000, "it has too many pieces for one script. Make two drivers of it")
	local module = saveModule(model, "Drivers", ask.name, source)
	return string.format("Saved %s in %s's Drivers. Its first lines say how to use it.%s", module.Name, model.Name, older(module, ask.name))
end

-- Where a driver goes: the rig its pieces are on, or for loose parts the model or folder they are in.
local function driverHome(rig: Model?): Instance?
	local picked: Instance? = Selection:Get()[1]
	local model = state.model
	if not picked or model and model.Parent and (picked == model or picked:IsDescendantOf(model)) then
		return rig
	end
	local at: Instance? = picked
	while at and at ~= workspace and at ~= game do
		if (at:IsA("Model") or at:IsA("Folder")) and at.Name ~= "Drivers" and at.Name ~= "CameraShots" then
			return at
		end
		at = at.Parent
	end
	return if picked:IsDescendantOf(workspace) then nil else rig
end

local drivers = DriverTool.new({
	hud = hud, gui = gui, core = CoreGui, plugin = plugin, say = say, record = record, saveModule = saveModule,
	still = function()
		preview:stop()
	end,
})

local ASKED: { [string]: any } = { camera = doCamera, driver = doDriver, save = doSave, joints = doJoints, clips = doClips }
local polling = 0
pollBlender = function()
	polling += 1
	local mine = polling
	task.spawn(function()
		while mine == polling and conn.connected and gui.Enabled do
			local asks = conn:outbox(state.model ~= nil or #Selection:Get() > 0)
			if not asks then
				return
			end
			for _, ask in ipairs(asks) do
				local model: any = rigFor(ask.armature)
				local ok, text, bad = false, "Select the rig in Studio first, then press it again.", false
				if ask.type == "driver" then
					model = driverHome(model)
					text = "Select the rig, or the Model or Folder the pieces are in, in Studio first. Then press it again."
				end
				if not ASKED[ask.type] then
					text = "This Studio has an older Mastery. Update its plugin, then press it again."
				elseif model then
					ok, text, bad = pcall(ASKED[ask.type] :: any, ask, model)
					text, ok = (tostring(text):gsub("^.-:%d+: ", "")), ok and not bad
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
	hit.open(gui.Enabled and hud.openId == "hit")
	drivers.open(gui.Enabled and hud.openId == "driver")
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
local function setShown(on: boolean)
	gui.Enabled = on
	shown()
	task.delay(1, function() -- a save stops Studio for a moment: not while the dock comes up
		if gui.Enabled == on then
			save("Shown", on)
		end
	end)
end
toggle.Click:Connect(function()
	setShown(not gui.Enabled)
end)

-- Shortcuts (zter, 2026-12-22). A plugin offers actions; the keys are each person's, set in Studio's own Customize
-- Shortcuts window. The ids stay the same for ever: Studio keeps the keys under them.
local function action(id: string, name: string, says: string, run: () -> ())
	local ok, made = pcall(function()
		return plugin:CreatePluginAction("Mastery_" .. id, "Mastery: " .. name, says, ICON, true)
	end)
	if ok then
		made.Triggered:Connect(function()
			if RunService:IsEdit() then
				run()
			end
		end)
	else
		warn("[Mastery] no shortcut for " .. name .. ": " .. tostring(made))
	end
end
action("dock", "Show or hide", "Show or hide Mastery's dock", function()
	setShown(not gui.Enabled)
end)
for _, entry in ipairs({ { "sync", "Sync" }, { "play", "Play" }, { "save", "Save" }, { "sword", "Sword" }, { "rig", "Rig" },
	{ "joints", "Joints" }, { "driver", "Driver" }, { "hit", "Hit" }, { "blend", "Blend" }, { "avatar", "Avatar" }, { "setup", "Setup" } }) do
	action(entry[1], entry[2], "Open Mastery's " .. entry[2] .. " card, or close it", function()
		if gui.Enabled and hud.openId == entry[1] then
			hud:summon(entry[1]) -- closes it
			return
		end
		if not gui.Enabled then
			setShown(true)
		end
		if hud.openId ~= entry[1] then
			hud:summon(entry[1])
		end
	end)
end
action("playpause", "Play or pause", "Play or pause the animation loaded in Mastery", function()
	local fresh = not single()
	if gui.Enabled and ready() and not fresh then -- loading already started it
		preview:press(false)
	end
end)
hud.onOpen = function(id)
	joints.open(id == "joints" and gui.Enabled)
	hit.open(id == "hit" and gui.Enabled)
	blend.open(id == "blend" and gui.Enabled)
	drivers.open(id == "driver" and gui.Enabled)
	refreshPublish()
	if id == "avatar" and libraryShown then
		libraryShown()
	end
	if id ~= "sword" then
		wait(false)
		weldPopup:close()
	end
end
plugin.Unloading:Connect(function()
	saveNow()
	conn:disconnect()
	preview:stop()
	joints.close()
	hit.close()
	drivers.close()
	fingers.close()
	gui:Destroy()
end)

showConnection()
refreshSaved()
refreshHeld()
-- the dock, as on the Blender side: tools for the same job share a tile (zter, 2026-12-22)
hud:tile("sync", "Sync", "Sync", Icons.sync, 1, { syncTool })
hud:tile("anim", "Anim", "Animation", Icons.play, 1, { playTool, hit.tool, blend.tool, saveTool })
hud:tile("sword", "Sword", "Sword", Icons.sword, 2, { swordTool })
hud:tile("rig", "Rig", "Rig", Icons.rig, 2, { rigTool, joints.tool, handTool, avatarTool })
hud:tile("driver", "Driver", "Driver", Icons.driver, 2, { drivers.tool })
hud:tile("setup", "Setup", "Setup", Icons.setup, 3, { setupTool })
hud:open(hud.lastTool)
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
