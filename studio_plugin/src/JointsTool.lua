--!strict
-- The Joints card: what is picked decides what it shows. A joint: where it is, what holds it. Parts: join them.
-- Nothing: the rig, and what is worth fixing on it. While it is open the 3D view is its own (JointView.lua).

local Selection = game:GetService("Selection")
local History = game:GetService("ChangeHistoryService")
local UI = require(script.Parent.UI)
local Icons = require(script.Parent.Icons)
local Rig = require(script.Parent.Rig)
local Joints = require(script.Parent.Joints)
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
	local tool = hud:tool("joints", "Joints", Icons.joints, 2)
	local model: Model? = nil
	local cur: Joints.Joint? = nil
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

	-- Read the joints again: the list, the one that is picked, its other side.
	local function read()
		view.model = model
		view.joints = if model then Joints.all(model) else {}
		if cur then
			cur = if cur.inst.Parent and model and cur.inst:IsDescendantOf(model) then Joints.of(cur.inst) else nil
		end
		view.cur = cur
		view.mate = if cur and model and both then Joints.partner(model, cur) else nil
		view.parts = if cur then {} else picked
	end

	-- A change to the picked joint (and its other side), as one undo step.
	local function change(name: string, at: (Joints.Joint) -> CFrame, carry: boolean): boolean
		local j, m = cur, model
		if not j or not m then
			return false
		end
		if not Joints.editable(j) then
			deps.say("A skinned rig's bones can't be moved here: that would bend its mesh.", true)
			return false
		end
		deps.still()
		local mate = view.mate :: Joints.Joint?
		local centre = Joints.centre(m)
		first[j.inst] = first[j.inst] or Joints.save(j)
		if mate then
			first[mate.inst] = first[mate.inst] or Joints.save(mate)
			twins[j.inst], twins[mate.inst] = mate.inst, j.inst
		end
		return deps.record(name, function()
			local was = Joints.where(j)
			local to = at(j)
			Joints.place(j, to, carry)
			if mate and centre then
				Joints.place(mate, Joints.mirrored(centre, was, to, Joints.where(mate)), carry)
			end
		end)
	end

	local function modelFor(inst: Instance?): Model?
		if not inst or Rig.isPluginGui(inst) then
			return nil
		end
		local m = Rig.modelOf(inst)
		if m then
			return m
		end
		m = if inst:IsA("Model") then inst :: Model else inst:FindFirstAncestorWhichIsA("Model")
		return if m and not m:IsA("WorldRoot") then m else nil
	end

	-- Take over what is selected in Studio.
	local function follow()
		local list = Selection:Get()
		local j: Joints.Joint? = nil
		local parts: { BasePart } = {}
		local where: Instance? = nil
		for _, s in ipairs(list) do
			if not Rig.isPluginGui(s) then
				where = where or s
				j = j or Joints.of(s)
				if s:IsA("BasePart") and not s:IsA("Terrain") then
					table.insert(parts, s)
				end
			end
		end
		local m = modelFor(where)
		if #parts == 1 and not j and m then -- one part: its joint is what there is to change
			j = Joints.holding(m, parts[1])
		end
		if (cur and cur.inst) ~= (j and j.inst) or #parts ~= #picked then
			calm()
			deps.say("") -- what was said was about something else
		end
		model = m or (if #parts > 0 then nil elseif model and model.Parent then model else deps.model())
		cur, picked = j, if j then {} else parts
		refresh()
	end

	local function warnAnims()
		local m = model
		local n = if m then #Rig.saved(m) else 0
		if n > 0 and cur and Joints.editable(cur) and cur.kind ~= "weld" then
			deps.say(string.format("%s has %d saved animation%s. Moving its joints changes how %s looks.", (m :: Model).Name, n,
				if n == 1 then "" else "s", if n == 1 then "it" else "they") , false)
		end
	end

	view = JointView.new(deps.gui, C, {
		onJoint = function(j)
			if j then
				choose({ j.inst })
				calm()
				deps.say("")
				cur, picked = j, {}
				refresh()
				warnAnims()
			end
		end,
		onPart = function(part, more)
			local list: { Instance } = {}
			if more then
				for _, p in ipairs(picked) do
					table.insert(list, p)
				end
				if cur and cur.p1:IsA("BasePart") and #picked == 0 then
					table.insert(list, cur.p1) -- the part clicked first showed its joint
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
			if change("joint to a spot", function(j)
				return CFrame.new(at) * Joints.where(j).Rotation
			end, bring) then
				deps.say((cur :: Joints.Joint).p1.Name .. " turns there now.")
			end
			refresh()
		end,
		onHolder = function(part)
			view.wait = ""
			local j, m = cur, model
			if j and m then
				deps.still()
				first[j.inst] = first[j.inst] or Joints.save(j)
				if deps.record("hold " .. j.p1.Name .. " by " .. part.Name, function()
					Joints.holdBy(m, j, part)
				end) then
					deps.changed()
					deps.say(part.Name .. " holds " .. j.p1.Name .. " now.")
				end
			end
			refresh()
		end,
		onDrag = function(to, done)
			local j, m = cur, model
			if not j or not m then
				return
			end
			local d = view.held
			if not d then -- the first move: what to come back to
				deps.still()
				d = { a = Joints.save(j), b = if view.mate then Joints.save(view.mate) else nil }
				view.held = d
			end
			Joints.restore(j, d.a)
			if view.mate and d.b then
				Joints.restore(view.mate, d.b)
			end
			local from = Joints.where(j)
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
					Joints.place(j, to, bring)
					local centre = Joints.centre(m)
					if view.mate and centre then
						Joints.place(view.mate, Joints.mirrored(centre, from, to, Joints.where(view.mate)), bring)
					end
				end)
				if not ok then
					Joints.restore(j, d.a)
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
		local j = cur
		if not j then
			return
		end
		calm()
		deps.still()
		if deps.record("remove joint", function()
			j.inst.Parent = nil
		end) then
			cur = nil
			choose(if j.p1:IsA("BasePart") then { j.p1 } else {})
			deps.changed()
			deps.say(j.p1.Name .. " is loose now. Ctrl+Z puts the joint back.")
			follow()
		end
	end)

	local function spot(id: string)
		calm()
		if change("joint to the " .. id, function(j)
			return Joints.spot(j, id)
		end, bring) then
			deps.say(string.format("%s turns at its %s now.", (cur :: Joints.Joint).p1.Name, id))
		end
		refresh()
	end
	local a, b = UI.row(placeSec, 2), UI.row(placeSec, 2)
	UI.button(a, "Top", function()
		spot("top")
	end)
	UI.button(a, "Middle", function()
		spot("middle")
	end)
	UI.button(b, "Bottom", function()
		spot("bottom")
	end)
	UI.button(b, "A spot", function()
		setTry(false)
		view.wait = "spot"
		deps.say("Click where it should turn. It catches corners, edges and middles.")
	end)
	undoBtn = UI.button(placeSec, "Undo my changes to it", function()
		local j = cur
		if not j then
			return
		end
		calm()
		deps.still()
		local list = { j }
		local twin = twins[j.inst] and Joints.of(twins[j.inst]) -- even when the two are held by different parts by now
		if both and twin and twin.inst.Parent then
			table.insert(list, twin)
		end
		if deps.record("joint as it was", function()
			for _, x in ipairs(list) do
				if first[x.inst] then
					Joints.restore(x, first[x.inst])
				end
			end
		end) then
			for _, x in ipairs(list) do
				first[x.inst] = nil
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
			cur = Joints.of(made[1])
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
		for _, r in ipairs(rows) do
			r:Destroy()
		end
		rows = {}
		local list = if model then Joints.problems(model) else {}
		fixBlock.title.Text = if #list > 0 then "Worth fixing · " .. #list else "Worth fixing"
		if #list == 0 then
			table.insert(rows, UI.text(fixSec, if model then "Nothing found." else "Select a rig or a model.", { color = C.dim }))
		end
		for i, p in ipairs(list) do
			if i > 5 then
				table.insert(rows, UI.text(fixSec, "And " .. (#list - 5) .. " more.", { color = C.dim }))
				break
			end
			local row = UI.item(fixSec, p.text, if p.fix then "Fix" else "Show", false, function()
				if p.fix then
					if deps.record("fix " .. p.text, p.fix) then
						deps.changed()
						deps.say(p.fixed or "Fixed.")
					end
					refresh()
				else
					choose(p.show)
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
		local j = cur
		local joint, parts = j ~= nil, j == nil and #picked > 0
		hud:show(holdBlock, joint)
		hud:show(placeBlock, joint)
		hud:show(workBlock, joint)
		hud:show(joinBlock, parts)
		hud:show(kindBlock, parts)
		hud:show(rigBlock, not joint and not parts)
		hud:show(fixBlock, not joint and not parts)
		if j then
			holdBlock.title.Text = string.format("%s, held by %s", j.p1.Name, j.p0.Name)
			local can = Joints.editable(j)
			removeBtn.Visible = can
			holderBtn.Visible = can and j.kind ~= "constraint" -- newer R15 rigs keep their parts' order
			hud:show(placeBlock, can)
			local old = first[j.inst]
			undoBtn.Visible = can and old ~= nil and not Joints.same(old, Joints.save(j))
		elseif parts then
			joinBlock.title.Text = if #picked > 1 then "Join " .. names(picked) else picked[1].Name
			firstLine.Text = if #picked > 1 then picked[1].Name .. " holds the rest" else "Shift+click more to join"
		else
			local n = 0
			for _, x in ipairs(view.joints) do
				n += if x.kind ~= "weld" then 1 else 0
			end
			rigLine.Text = if model then tostring(n) .. " on " .. model.Name else "none"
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
						model, cur, picked = nil, nil, {}
						refresh()
					elseif model and tostring(#Joints.all(model)) ~= lastList or cur and not cur.inst.Parent then
						refresh()
					end
				end
			end
		end)
	end
	for _, e in ipairs({ History.OnUndo, History.OnRedo }) do
		e:Connect(function()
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

	local out = {}
	function out.open(on: boolean)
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
			if not cur and #picked == 0 then
				deps.say("Click a dot to change a joint, or parts to join them.")
			end
		else
			setTry(false)
			view:show(false)
			deps.plugin:Deactivate()
		end
	end
	function out.close()
		view:stop()
		view.folder:Destroy()
	end
	out.view = view
	return out
end

return Tool
