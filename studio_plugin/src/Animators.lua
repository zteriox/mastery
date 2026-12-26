--!strict
-- The animation someone has open in Moon Animator 2 or Eclipse: poses joints there and keys them at its playhead, the way
-- those two do it themselves, so that their own Undo, easing and export work on it. Moon poses a joint by its C1 and shares
-- its windows in _G.MoonGlobal: dragging a handle there calls AddToTracks. Eclipse poses by C0 and has an API for plugins.

export type Animator = {
	name: string,
	lost: boolean, -- it doesn't know these joints: they came on the rig after the animation was opened
	rest: (joint: Instance) -> (CFrame?, CFrame?), -- a joint's own C0 and C1, where it has moved them
	now: () -> number, -- where its playhead is, in seconds
	pose: (stands: Stands, dragging: boolean?) -> (), -- shows it, without a key; dragging: a key comes when the mouse is let go
	key: (stands: Stands) -> (), -- poses and keys it
	id: any?, -- which animation, where it keeps in it that the boxes are away
	handles: ((shown: boolean) -> ())?, -- its own boxes on the fingers
	letGo: (() -> ())?, -- nothing selected in it
	picked: (() -> boolean)?, -- whether something is
	fade: ((gone: number) -> ())?, -- its arrows, 1 for out of sight: where it can't be told to let go
	arrows: (() -> (Vector3?, number?))?, -- where those are, and how far they reach
	turning: (() -> boolean?)?, -- whether its handles turn (or move), where one key switches them
	switch: (() -> ())?, -- from the one to the other
	stay: (() -> ())?, -- ends the turn its R began: that key has the selected part follow the mouse there
}
export type Stands = { { joint: any, c0: CFrame, c1: CFrame, stand: CFrame } } -- joint: a Motor6D, or a Bone in Moon. c0, c1: its own, at rest

local Hands = require(script.Parent.Hands)

local Animators = {}

local function moon(gui: Instance, model: Model, joint: Instance): Animator?
	local window = (_G :: any).MoonGlobal.Windows.MoonAnimator
	local layers = window.g_e.LayerSystem
	if not window.Visible or not layers.CurrentFile then
		return nil
	end
	local tracks, here = {}, false
	for _, container in ipairs(layers.LayerHandler.LayerContainer.Objects) do
		local item = container.ItemObject
		if item and item.Path and item.Path.Item == model and item.RigContainer then
			here = true
			for _, track in pairs(item.RigMap) do
				tracks[track.Target] = track
			end
		end
	end
	if not here then
		return nil
	end
	local function pose(stands: Stands, _dragging: boolean?)
		layers.PlaybackHandler:Stop()
		for _, each in ipairs(stands) do
			if each.joint:IsA("Bone") then
				each.joint.Transform = each.stand
			else
				each.joint.C0, each.joint.C1 = each.c0, each.c1 * each.stand:Inverse()
			end
		end
	end
	local info: any = gui:FindFirstChild("MoonAnimatorEffects") -- (it says its mode by the mouse, and nowhere else)
	for _, name in ipairs({ "CursorInfo", "Info", "Mode", "Label" }) do
		info = info and info:FindFirstChild(name)
	end
	return {
		name = "Moon Animator",
		turning = function()
			return if info then string.find(info.Text, "Rotation", 1, true) ~= nil else nil
		end,
		switch = function()
			(_G :: any).MoonGlobal.Input.Actions.ChangePRS.func()
		end,
		lost = tracks[joint] == nil,
		id = tracks[joint],
		handles = function(shown)
			-- (all of them: Moon keeps it in the saved file, so who put one away isn't known after opening it again)
			for target, track in pairs(tracks) do
				if Hands.has(target) and track.HandleHidden == shown then
					track:SetHandleHidden(not shown)
				end
			end
		end,
		letGo = function()
			layers.SelectionHandler:DeselectAll()
		end,
		picked = function()
			for _, track in pairs(tracks) do
				if track.selected then
					return true
				end
			end
			return false
		end,
		rest = function(of)
			local track = tracks[of]
			return nil, if track and of:IsA("Motor6D") and typeof(track.defaultValue) == "CFrame" then track.defaultValue else nil
		end,
		now = function()
			return layers.SliderFrame / layers.FPS
		end,
		pose = pose,
		key = function(stands)
			pose(stands)
			local mine = {}
			for _, each in ipairs(stands) do
				table.insert(mine, tracks[each.joint])
			end
			window.DoCompositeAction("AddToTracks", { Tracks = mine })
		end,
	}
end

-- Eclipse's arrows that are faded here: how clear it had them, and how clear they were made.
local faded: { [HandleAdornment]: { number } } = setmetatable({}, { __mode = "k" }) :: any

local function eclipse(gui: Instance, model: Model, joint: Instance): Animator?
	local home = gui:FindFirstChild("EclipseAnimatorAPI")
	for _, session in ipairs(if home then home:GetChildren() else {}) do
		local function ask(action: string, request: any?): any
			local answer = (session :: BindableFunction):Invoke(action, request)
			if type(answer) ~= "table" or not answer.ok then
				error(if type(answer) == "table" then tostring(answer.error) else "no answer", 0)
			end
			return answer.result
		end
		local open, tracks = pcall(ask, "ListTracks") -- (an error when no animation is open in it)
		local here, known = false, false
		for _, track in ipairs(if open then tracks else {}) do
			here = here or track.Rig == model
			known = known or track.Target == joint
		end
		if here then
			return {
				name = "Eclipse",
				lost = not known or not joint:IsA("Motor6D"),
				rest = function(of)
					local c0 = of:GetAttribute("EclipseRigRestC0") or of:GetAttribute("EclipseAnimatorDefaultC0")
					return if typeof(c0) == "CFrame" then c0 else nil, nil
				end,
				now = function()
					return ask("GetCurrentFrame").Time
				end,
				handles = function(shown)
					-- (they are markers it draws in the camera, each with the part it is for)
					for _, bones in ipairs(workspace.CurrentCamera:GetChildren()) do
						for _, bone in ipairs(bones:GetChildren()) do
							local box, part = bone:FindFirstChild("PartHandle") :: any, bone:FindFirstChild("EclipseSourcePart") :: any
							if box and part and part.Value and part.Value:IsDescendantOf(model) and Hands.has(part.Value) then
								box.Visible = shown
							end
						end
					end
				end,
				fade = function(gone)
					local axis = workspace.CurrentCamera:FindFirstChild("_EclipseAnimator_Axis")
					for _, piece in ipairs(if axis then axis:GetDescendants() else {}) do
						if piece:IsA("HandleAdornment") then
							local was = faded[piece]
							if was and math.abs(piece.Transparency - was[2]) > 0.0002 then
								was = nil -- Eclipse did something with it since
							end
							if piece.Transparency >= 1 then -- (put away by Eclipse itself: 0.999 at most here, to tell the two apart)
								faded[piece] = nil
							elseif was or gone > 0 then
								local own = if was then was[1] else piece.Transparency
								piece.Transparency = own + (0.999 - own) * gone
								faded[piece] = if gone > 0 then { own, piece.Transparency } else nil
							end
						end
					end
				end,
				arrows = function()
					local axis = workspace.CurrentCamera:FindFirstChild("_EclipseAnimator_Axis")
					if axis and axis:IsA("Model") then
						local at, size = axis:GetBoundingBox()
						return at.Position, size.Magnitude / 2
					end
					return nil, nil
				end,
				stay = function()
					-- (selecting another part ends it, and nothing has moved. It takes one at a time: of several the first stays)
					local parts, other = {}, nil
					for _, bones in ipairs(workspace.CurrentCamera:GetChildren()) do
						for _, bone in ipairs(bones:GetChildren()) do
							local part = bone:FindFirstChild("EclipseSourcePart") :: any
							if part and part.Value and bone:GetAttribute("EclipseHandleSelected") then
								parts[part.Value] = true
							end
						end
					end
					local was
					for _, track in ipairs(tracks) do
						if typeof(track.Target) == "Instance" and track.Target:IsA("Motor6D") then
							if not parts[track.Target.Part1] then
								other = other or track.Target
							else
								was = was or track.Target
							end
						end
					end
					if was and other then
						ask("Select", { Target = other })
						ask("Select", { Target = was })
					end
				end,
				pose = function(stands, dragging)
					for _, each in ipairs(stands) do
						if dragging then -- by its C1: a C0 that moves while the mouse is down is one more step in its Undo
							each.joint.C1 = each.c1 * (each.joint.C0:Inverse() * each.c0 * each.stand):Inverse()
						else
							each.joint.C0, each.joint.C1 = each.c0 * each.stand, each.c1
						end
					end
				end,
				key = function(stands)
					for _, each in ipairs(stands) do
						each.joint.C1 = each.c1
					end
					local frame, steps = math.round(ask("GetCurrentFrame").Frame), {}
					for _, each in ipairs(stands) do
						table.insert(steps, { Action = "SetKeyframe", Request = { Target = each.joint, Frame = frame, Value = each.c0 * each.stand } })
					end
					ask("Batch", { Actions = steps }) -- (one step for its Undo)
				end,
			}
		end
	end
	return nil
end

-- What has this rig open, if anything. joint: one of those to pose. gui: CoreGui.
function Animators.of(gui: Instance, model: Model, joint: Instance): Animator?
	for _, find in ipairs({ function()
		return moon(gui, model, joint)
	end, function()
		return eclipse(gui, model, joint)
	end }) do
		local ok, found = pcall(find) -- (either may not be there, or be a version that works another way)
		if ok and found then
			return found
		end
	end
	return nil
end

return Animators
