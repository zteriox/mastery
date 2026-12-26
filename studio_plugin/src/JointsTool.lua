--!strict
-- The Joints card: what is picked decides what it shows. A joint: where it is, what holds it. Parts: join them.
-- Nothing: the rig, and what is worth fixing on it. While it is open the 3D view is its own (JointView.lua).

local Selection = game:GetService("Selection")
local History = game:GetService("ChangeHistoryService")
local UI = require(script.Parent.UI)
local Icons = require(script.Parent.Icons)
local Rig = require(script.Parent.Rig)
local Joints = require(script.Parent.Joints)
local Hands = require(script.Parent.Hands)
local JointView = require(script.Parent.JointView)

local Tool = {}

export type Deps = {
	plugin: any,
	gui: Instance,
	say: (string, boolean?) -> (),
	record: (string, () -> ()) -> boolean,
	setting: (string, any) -> any,
	save: (string, any) -> (),
	model: () -> Model?, -- the rig the other tools work on
	still: () -> (), -- stop a preview: a joint is read at rest
	changed: () -> (), -- the rig's joints are other ones now
}

local function names(list: { BasePart }): string
	return if #list == 1 then list[1].Name else #list .. " parts"
end

function Tool.new(hud: any, deps: Deps)
	local C = UI.C
	local tool = hud:tool("joints", "Joints")
	local model: Model? = nil
	local current: Joints.Joint? = nil
	local picked: { BasePart } = {}
	local both, bring = deps.setting("JointBoth", true) :: boolean, false
	local stiff = false
	local first = setmetatable({}, { __mode = "k" }) :: { [Instance]: Joints.Saved } -- each joint as it was before the first change
	local twins = setmetatable({}, { __mode = "k" }) :: { [Instance]: Instance } -- the other side that was changed along
	local busy = false -- the selection is being set from here
	local isOpen = false
	local view: any

	-- a joint
	local holdSec, holdBlock = hud:block(tool, "Its joint", 250)
	local showMode = UI.segments(holdSec, { { id = "move", label = "Move" }, { id = "turn", label = "Turn" } }, "move", function(id)
		view.mode = id
	end)
	local holderBtn: TextButton, removeBtn: TextButton
	local placeSec, placeBlock = hud:block(tool, "Put the joint at", 200)
	local workSec, workBlock = hud:block(tool, "While you work", 190)
	-- parts
	local joinSec, joinBlock = hud:block(tool, "Join them", 220)
	local kindSec, kindBlock = hud:block(tool, "So they can", 200)
	-- nothing
	local rigSec, rigBlock = hud:block(tool, "This rig", 210)
	local fixSec, fixBlock = hud:block(tool, "Worth fixing", 270)

	local undoBtn: TextButton, tryBtn: TextButton, firstLine: TextLabel, rigLine: TextLabel
	local refresh: () -> ()

	local function setTry(on: boolean)
		view:stop()
		view.try = on
		tryBtn.Text = if on then "Stop trying" else "Try it"
	end

	local function choose(list: { Instance })
		busy = true
		Selection:Set(list)
		busy = false
	end

	-- What is under way ends: a pick, a bend.
	local function calm()
		if view.try or view.wait ~= "" then
			setTry(false)
		end
	end

	-- A rig's joints, without the 28 of its finger hands.
	local function jointsOf(rig: Model): { Joints.Joint }
		local found = {}
		for _, joint in ipairs(Joints.all(rig)) do
			if not Hands.has(joint.inst) then
				table.insert(found, joint)
			end
		end
		return found
	end

	-- Read the joints again: the list, the one that is picked, its other side.
	local function read()
		view.model = model
		view.joints = if model then jointsOf(model) else {}
		if current then
			current = if current.inst.Parent and model and current.inst:IsDescendantOf(model) then Joints.of(current.inst) else nil
		end
		view.cur = current
		view.mate = if current and model and both then Joints.partner(model, current) else nil
		view.parts = if current then {} else picked
	end

	-- A change to the picked joint (and its other side), as one undo step.
	local function change(name: string, at: (Joints.Joint) -> CFrame, carry: boolean): boolean
		local joint, rig = current, model
		if not joint or not rig then
			return false
		end
		if not Joints.editable(joint) then
			deps.say("A skinned rig's bones can't be moved here: that would bend its mesh.", true)
			return false
		end
		deps.still()
		local mate = view.mate :: Joints.Joint?
		local centre = Joints.centre(rig)
		first[joint.inst] = first[joint.inst] or Joints.save(joint)
		if mate then
			first[mate.inst] = first[mate.inst] or Joints.save(mate)
			twins[joint.inst], twins[mate.inst] = mate.inst, joint.inst
		end
		return deps.record(name, function()
			local was = Joints.where(joint)
			local to = at(joint)
			Joints.place(joint, to, carry)
			if mate and centre then
				Joints.place(mate, Joints.mirrored(centre, was, to, Joints.where(mate)), carry)
			end
		end)
	end

	local function modelFor(inst: Instance?): Model?
		if not inst or Rig.isPluginGui(inst) then
			return nil
		end
		local rig = Rig.modelOf(inst)
		if rig then
			return rig
		end
		rig = if inst:IsA("Model") then inst :: Model else inst:FindFirstAncestorWhichIsA("Model")
		return if rig and not rig:IsA("WorldRoot") then rig else nil
	end

	-- Take over what is selected in Studio.
	local function follow()
		local list = Selection:Get()
		local joint: Joints.Joint? = nil
		local parts: { BasePart } = {}
		local where: Instance? = nil
		for _, item in ipairs(list) do
			if not Rig.isPluginGui(item) then
				where = where or item
				joint = joint or Joints.of(item)
				if item:IsA("BasePart") and not item:IsA("Terrain") then
					table.insert(parts, item)
				end
			end
		end
		local rig = modelFor(where)
		if #parts == 1 and not joint and rig then -- one part: its joint is what there is to change
			joint = Joints.holding(rig, parts[1])
		end
		if (current and current.inst) ~= (joint and joint.inst) or #parts ~= #picked then
			calm()
			deps.say("") -- what was said was about something else
		end
		model = rig or (if #parts > 0 then nil elseif model and model.Parent then model else deps.model())
		current, picked = joint, if joint then {} else parts
		refresh()
	end

	local function warnAnims()
		local rig = model
		local count = if rig then #Rig.saved(rig) else 0
		if count > 0 and current and Joints.editable(current) and current.kind ~= "weld" then
			deps.say(string.format("%s has %d saved animation%s. Moving its joints changes how %s looks.", (rig :: Model).Name, count,
				if count == 1 then "" else "s", if count == 1 then "it" else "they") , false)
		end
	end

	view = JointView.new(deps.gui, C, {
		onJoint = function(joint)
			if joint then
				choose({ joint.inst })
				calm()
				deps.say("")
				current, picked = joint, {}
				refresh()
				warnAnims()
			end
		end,
		onPart = function(part, more)
			local list: { Instance } = {}
			if more then
				for _, pickedPart in ipairs(picked) do
					table.insert(list, pickedPart)
				end
				if current and current.p1:IsA("BasePart") and #picked == 0 then
					table.insert(list, current.p1) -- the part clicked first showed its joint
				end
			end
			if part and (not more or not table.find(list, part)) then
				table.insert(list, part)
			elseif part then
				table.remove(list, table.find(list, part) :: number)
			end
			if not part and not more and model then
				list = { model }
			end
			choose(list)
			follow()
		end,
		onSpot = function(at)
			view.wait = ""
			if change("joint to a spot", function(joint)
				return CFrame.new(at) * Joints.where(joint).Rotation
			end, bring) then
				deps.say((current :: Joints.Joint).p1.Name .. " turns there now.")
			end
			refresh()
		end,
		onHolder = function(part)
			view.wait = ""
			local joint, rig = current, model
			if joint and rig then
				deps.still()
				first[joint.inst] = first[joint.inst] or Joints.save(joint)
				if deps.record("hold " .. joint.p1.Name .. " by " .. part.Name, function()
					Joints.holdBy(rig, joint, part)
				end) then
					deps.changed()
					deps.say(part.Name .. " holds " .. joint.p1.Name .. " now.")
				end
			end
			refresh()
		end,
		onDrag = function(to, done)
			local joint, rig = current, model
			if not joint or not rig then
				return
			end
			local held = view.held
			if not held then -- the first move: what to come back to
				deps.still()
				held = { a = Joints.save(joint), b = if view.mate then Joints.save(view.mate) else nil }
				view.held = held
			end
			Joints.restore(joint, held.a)
			if view.mate and held.b then
				Joints.restore(view.mate, held.b)
			end
			local from = Joints.where(joint)
			if done then
				view.held = nil
				if not from:FuzzyEq(to, 1e-4) then
					change(if view.mode == "move" then "move joint" else "turn joint", function()
						return to
					end, bring)
				end
				refresh()
			else
				local ok = pcall(function() -- only shown: letting go makes it one undo step
					Joints.place(joint, to, bring)
					local centre = Joints.centre(rig)
					if view.mate and centre then
						Joints.place(view.mate, Joints.mirrored(centre, from, to, Joints.where(view.mate)), bring)
					end
				end)
				if not ok then
					Joints.restore(joint, held.a)
				end
			end
		end,
		onMode = function()
			view.mode = if view.mode == "move" then "turn" else "move"
			showMode(view.mode)
		end,
	})

	------------------------------------------------------------------------------------------------ the card
	holderBtn = UI.button(holdSec, "Hold it by another part", function()
		setTry(false)
		view.wait = "holder"
		deps.say("Click the part that should hold it. Esc to leave it.")
	end)
	removeBtn = UI.button(holdSec, "Remove", function()
		local joint = current
		if not joint then
			return
		end
		calm()
		deps.still()
		if deps.record("remove joint", function()
			joint.inst.Parent = nil
		end) then
			current = nil
			choose(if joint.p1:IsA("BasePart") then { joint.p1 } else {})
			deps.changed()
			deps.say(joint.p1.Name .. " is loose now. Ctrl+Z puts the joint back.")
			follow()
		end
	end)

	local function spot(id: string)
		calm()
		if change("joint to the " .. id, function(joint)
			return Joints.spot(joint, id)
		end, bring) then
			deps.say(string.format("%s turns at its %s now.", (current :: Joints.Joint).p1.Name, id))
		end
		refresh()
	end
	local topRow, bottomRow = UI.row(placeSec, 2), UI.row(placeSec, 2)
	UI.button(topRow, "Top", function()
		spot("top")
	end)
	UI.button(topRow, "Middle", function()
		spot("middle")
	end)
	UI.button(bottomRow, "Bottom", function()
		spot("bottom")
	end)
	UI.button(bottomRow, "A spot", function()
		setTry(false)
		view.wait = "spot"
		deps.say("Click where it should turn. It catches corners, edges and middles.")
	end)
	undoBtn = UI.button(placeSec, "Undo my changes to it", function()
		local joint = current
		if not joint then
			return
		end
		calm()
		deps.still()
		local list = { joint }
		local twin = twins[joint.inst] and Joints.of(twins[joint.inst]) -- even when the two are held by different parts by now
		if both and twin and twin.inst.Parent then
			table.insert(list, twin)
		end
		if deps.record("joint as it was", function()
			for _, changed in ipairs(list) do
				if first[changed.inst] then
					Joints.restore(changed, first[changed.inst])
				end
			end
		end) then
			for _, changed in ipairs(list) do
				first[changed.inst] = nil
			end
			deps.changed()
			deps.say("As it was before you changed it.")
		end
		refresh()
	end)

	UI.switch(workSec, "Both sides", both, function(on)
		both = on
		deps.save("JointBoth", on)
		refresh()
	end)
	UI.switch(workSec, "Bring the part too", bring, function(on)
		bring = on
	end)
	tryBtn = UI.button(workSec, "Try it", function()
		local on = not view.try
		deps.still()
		setTry(on)
		deps.say(if on then "Drag in the view to bend it. Let go and it is back." else "")
	end, "main")

	local function join(chain: boolean)
		deps.still()
		local made, home
		if deps.record(if stiff then "weld parts" else "join parts", function()
			made, home = Joints.join(picked, chain, stiff)
		end) then
			model, picked = home, {}
			current = Joints.of(made[1])
			choose({ made[1] })
			deps.changed()
			deps.say(string.format("Joined %d part%s.%s", #made, if #made == 1 then "" else "s",
				if stiff then " They move as one." else " Try it, or move where it turns."))
			refresh()
		end
	end
	UI.button(joinSec, "All to the first one", function()
		join(false)
	end, "main")
	UI.button(joinSec, "One after the other", function()
		join(true)
	end)
	firstLine = UI.text(joinSec, "", { color = C.dim })
	UI.segments(kindSec, { { id = "move", label = "Animate" }, { id = "stiff", label = "Stay stiff" } }, "move", function(id)
		stiff = id == "stiff"
	end)
	UI.hint(kindSec, "Nothing moves: they are joined where they are.")

	rigLine = UI.pair(rigSec, "Joints", "none", 52)
	UI.switch(rigSec, "Show names", false, function(on)
		view.names = on
	end)
	UI.switch(rigSec, "Show stiff welds", false, function(on)
		view.welds = on
	end)

	local rows: { GuiObject } = {}
	local function showProblems()
		for _, oldRow in ipairs(rows) do
			oldRow:Destroy()
		end
		rows = {}
		local list = if model then Joints.problems(model) else {}
		fixBlock.title.Text = if #list > 0 then "Worth fixing · " .. #list else "Worth fixing"
		if #list == 0 then
			table.insert(rows, UI.text(fixSec, if model then "Nothing found." else "Select a rig or a model.", { color = C.dim }))
		end
		for i, pickedPart in ipairs(list) do
			if i > 5 then
				table.insert(rows, UI.text(fixSec, "And " .. (#list - 5) .. " more.", { color = C.dim }))
				break
			end
			local row = UI.item(fixSec, pickedPart.text, if pickedPart.fix then "Fix" else "Show", false, function()
				if pickedPart.fix then
					if deps.record("fix " .. pickedPart.text, pickedPart.fix) then
						deps.changed()
						deps.say(pickedPart.fixed or "Fixed.")
					end
					refresh()
				else
					choose(pickedPart.show)
					follow()
				end
			end)
			row.Size = UDim2.new(1, 0, 0, UI.ROW)
			table.insert(rows, row)
		end
	end

	local lastList = ""
	refresh = function()
		read()
		local joint = current
		local hasJoint, hasParts = joint ~= nil, joint == nil and #picked > 0
		hud:show(holdBlock, hasJoint)
		hud:show(placeBlock, hasJoint)
		hud:show(workBlock, hasJoint)
		hud:show(joinBlock, hasParts)
		hud:show(kindBlock, hasParts)
		hud:show(rigBlock, not hasJoint and not hasParts)
		hud:show(fixBlock, not hasJoint and not hasParts)
		if joint then
			holdBlock.title.Text = string.format("%s, held by %s", joint.p1.Name, joint.p0.Name)
			local canEdit = Joints.editable(joint)
			removeBtn.Visible = canEdit
			holderBtn.Visible = canEdit and joint.kind ~= "constraint" -- newer R15 rigs keep their parts' order
			hud:show(placeBlock, canEdit)
			local before = first[joint.inst]
			undoBtn.Visible = canEdit and before ~= nil and not Joints.same(before, Joints.save(joint))
		elseif hasParts then
			joinBlock.title.Text = if #picked > 1 then "Join " .. names(picked) else picked[1].Name
			firstLine.Text = if #picked > 1 then picked[1].Name .. " holds the rest" else "Shift+click more to join"
		else
			local count = 0
			for _, changed in ipairs(view.joints) do
				count += if changed.kind ~= "weld" then 1 else 0
			end
			rigLine.Text = if model then tostring(count) .. " on " .. model.Name else "none"
			showProblems()
		end
		lastList = tostring(#view.joints)
		hud:queue()
	end

	-- The place can change under it: undo, a paste, another plugin.
	local function watch()
		local mine = {}
		view.watch = mine
		task.spawn(function()
			while isOpen and view.watch == mine do
				task.wait(0.4)
				if isOpen and not view.drag then
					if model and not model.Parent then
						model, current, picked = nil, nil, {}
						refresh()
					elseif model and tostring(#jointsOf(model)) ~= lastList or current and not current.inst.Parent then
						refresh()
					end
				end
			end
		end)
	end
	for _, signal in ipairs({ History.OnUndo, History.OnRedo }) do
		signal:Connect(function()
			if isOpen then
				refresh()
			end
		end)
	end
	Selection.SelectionChanged:Connect(function()
		if isOpen and not busy then
			follow()
		end
	end)

	local api = {}
	function api.open(on: boolean)
		if on == isOpen then
			return
		end
		isOpen = on
		if on then
			deps.still()
			deps.plugin:Activate(true) -- clicks in the view are for the joints, not for Studio's own tools
			view:show(true)
			follow()
			watch()
			if not current and #picked == 0 then
				deps.say("Click a dot to change a joint, or parts to join them.")
			end
		else
			setTry(false)
			view:show(false)
			deps.plugin:Deactivate()
		end
	end
	function api.close()
		view:stop()
		view.folder:Destroy()
	end
	api.view, api.tool = view, tool
	tool.inView = true
	tool.holds = function()
		return view.wait ~= "" or view.try or view:_handle() ~= nil or view:_under() ~= nil
	end
	return api
end

return Tool
