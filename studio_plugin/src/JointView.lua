--!strict
-- The joints of a rig drawn over the 3D view, and the mouse on them: a dot per joint with a line to what holds it, arrows or
-- rings on the one that is picked, spots to snap to, and a part bent by dragging (Try it).
-- Everything is found on screen (how near the mouse is, in pixels), so the dots are as easy to hit from far away.
-- It tells its owner what happened (the on… functions) and changes nothing in the place itself, but for a bend, which it
-- takes back.

local UserInputService = game:GetService("UserInputService")
local RunService = game:GetService("RunService")
local Dial = require(script.Parent.Dial)
local Joints = require(script.Parent.Joints)

local View = {}
View.__index = View

local DOT, NEAR = 11, 14 -- pixels: how big a dot is, and how near the mouse has to be
local ARM, HIT = 78, 11 -- pixels: how long an arrow is, and how near its line
local AXES = { { Vector3.xAxis, Dial.RED }, { Vector3.yAxis, Dial.GREEN }, { Vector3.zAxis, Dial.BLUE } }
local STEP = 0.05 -- the studs a move goes in, as a turn does in Dial.STEP; Shift lets go of both

export type Calls = {
	onJoint: (Joints.Joint?) -> (),
	onPart: (BasePart?, boolean) -> (),
	onSpot: (Vector3) -> (), -- the click a pick was waiting for
	onHolder: (BasePart) -> (),
	onDrag: (CFrame, boolean) -> (), -- where the joint is dragged to; true: let go
	onMode: () -> (), -- R
}

function View.new(parent: Instance, colors: { [string]: Color3 }, calls: Calls)
	local self = setmetatable({}, View)
	self.calls, self.C = calls, colors
	local folder = Instance.new("Folder")
	folder.Name = "Joints"
	folder.Parent = parent
	self.folder = folder
	self.on, self.names, self.welds = false, false, false
	self.mode = "move"
	self.wait = "" -- "spot" or "holder": the next click is one of those
	self.try = false
	self.model = nil :: Instance?
	self.joints = {} :: { Joints.Joint }
	self.cur = nil :: Joints.Joint?
	self.mate = nil :: Joints.Joint? -- its other side, when both move
	self.parts = {} :: { BasePart }
	self.draws = {} :: { [string]: any }
	self.used = {} :: { [string]: boolean }
	self.mouse = Vector2.new(-1000, -1000)
	self.drag = nil :: any
	self.spot = nil :: Vector3?
	self.links = {} :: { RBXScriptConnection }
	self.dial = Dial.new(self, "dial")
	return self
end

------------------------------------------------------------------------------------------------ drawing
-- One drawn thing, kept from frame to frame under its key.
function View:_draw(key: string, class: string): any
	self.used[key] = true
	local drawn = self.draws[key]
	if not drawn then
		drawn = Instance.new(class)
		drawn.Archivable = false
		if drawn:IsA("HandleAdornment") then
			drawn.Adornee = workspace.Terrain
			drawn.AlwaysOnTop = true
		end
		drawn.Parent = self.folder
		self.draws[key] = drawn
	end
	return drawn
end

function View:_line(key: string, from: Vector3, to: Vector3, color: Color3, pixels: number, order: number)
	local long = (to - from).Magnitude
	if long < 1e-3 then
		return
	end
	local drawn = self:_draw(key, "CylinderHandleAdornment")
	drawn.CFrame = CFrame.lookAt((from + to) / 2, to, if math.abs((to - from).Unit.Y) > 0.99 then Vector3.xAxis else Vector3.yAxis)
	drawn.Height, drawn.Radius = long, self:_size((from + to) / 2, pixels) / 2
	drawn.Color3, drawn.ZIndex = color, order
end

function View:_dot(key: string, at: Vector3, color: Color3, pixels: number, order: number)
	local drawn = self:_draw(key, "SphereHandleAdornment")
	drawn.CFrame, drawn.Radius, drawn.Color3, drawn.ZIndex = CFrame.new(at), self:_size(at, pixels) / 2, color, order
end

-- How many studs px pixels are at a place.
function View:_size(at: Vector3, pixels: number): number
	local camera = workspace.CurrentCamera
	local deep = math.max(0.1, camera.CFrame:PointToObjectSpace(at).Z * -1)
	return pixels * 2 * deep * math.tan(math.rad(camera.FieldOfView) / 2) / math.max(1, camera.ViewportSize.Y)
end

-- A place on screen, in the same pixels as the mouse; nil behind the camera.
function View:_screen(at: Vector3): Vector2?
	local projected = workspace.CurrentCamera:WorldToViewportPoint(at)
	return if projected.Z > 0 then Vector2.new(projected.X, projected.Y) else nil
end

local function toLine(point: Vector2, from: Vector2, to: Vector2): number
	local span = to - from
	local along = if span.Magnitude > 1e-3 then math.clamp((point - from):Dot(span) / span:Dot(span), 0, 1) else 0
	return (point - (from + span * along)).Magnitude
end
View.toLine = toLine

-- Whether a window (of Eclipse, of Moon) lies over a spot of the view. but: what doesn't count.
function View.covered(core: any, spot: Vector2, but: Instance): boolean
	local wide = workspace.CurrentCamera.ViewportSize.X * 0.9 -- (not a layer's own: one that is off keeps the size it had)
	for _, thing in ipairs(core:GetGuiObjectsAtPosition(spot.X, spot.Y)) do
		-- (what is as wide as the view is some plugin's empty layer)
		if thing ~= but and thing.AbsoluteSize.X < wide and (thing.Active or thing.BackgroundTransparency < 1) then
			return true
		end
	end
	return false
end

-- The three rings a turned thing has: about its own axes.
function View.rings(at: CFrame): { Dial.Ring }
	return {
		{ id = "x", axis = at.XVector, dot = at.ZVector, color = Dial.RED },
		{ id = "y", axis = at.YVector, dot = at.XVector, color = Dial.GREEN },
		{ id = "z", axis = at.ZVector, dot = at.YVector, color = Dial.BLUE },
	}
end

-- The arrow under the mouse, 1 to 3, or what of the rings is.
function View:_handle(): (number | string)?
	local current = self.cur
	if not current or not Joints.editable(current) or self.wait ~= "" or self.try then
		return nil
	end
	local at = Joints.where(current)
	local radius = self:_size(at.Position, ARM)
	if self.mode == "turn" then
		self.dial:stand(at.Position, radius, View.rings(at))
		local on = self.dial:find(self.mouse)
		local other = if on == "free" then self:_under() else nil -- (a joint's dot in the ball is still that joint's)
		return if other and other.inst ~= current.inst then nil else on
	end
	local best, near = nil, HIT
	for i, axisEntry in ipairs(AXES) do
		local fromScreen, toScreen = self:_screen(at * (axisEntry[1] * radius * 0.25)), self:_screen(at * (axisEntry[1] * radius * 1.15))
		local distance = if fromScreen and toScreen then toLine(self.mouse, fromScreen, toScreen) else math.huge
		if distance < near then
			best, near = i, distance
		end
	end
	return best
end

function View:_shows(joint: Joints.Joint): boolean
	return joint.kind ~= "weld" or self.welds or self.cur ~= nil and self.cur.inst == joint.inst
end

function View:_under(): Joints.Joint?
	local best, near = nil, NEAR
	for _, joint in ipairs(self.joints) do
		if joint.inst.Parent and self:_shows(joint) then
			local onScreen = self:_screen(Joints.where(joint).Position)
			local distance = if onScreen then (onScreen - self.mouse).Magnitude else math.huge
			if distance < near then
				best, near = joint, distance
			end
		end
	end
	return best
end

-- The part under the mouse, and where on it. Only the rig's own parts when inside is given.
function View:_hit(inside: Instance?): (BasePart?, Vector3?)
	local ray = workspace.CurrentCamera:ViewportPointToRay(self.mouse.X, self.mouse.Y)
	local params = RaycastParams.new()
	if inside then
		params.FilterType = Enum.RaycastFilterType.Include
		params.FilterDescendantsInstances = { inside }
	end
	local hit = workspace:Raycast(ray.Origin, ray.Direction * 10000, params)
	if hit and hit.Instance:IsA("BasePart") and not hit.Instance:IsA("Terrain") then
		return hit.Instance, hit.Position
	end
	return nil, nil
end

-- Where a click would put the joint: a corner, edge or middle of the part when the mouse is near one, else right there.
function View:_snap(): Vector3?
	local part, at = self:_hit(self.model)
	if not part or not at then
		return nil
	end
	local best, near = at, 12
	for _, corner in ipairs(Joints.corners(part)) do
		local onScreen = self:_screen(corner)
		local distance = if onScreen then (onScreen - self.mouse).Magnitude else math.huge
		if distance < near then
			best, near = corner, distance
		end
	end
	return best
end

function View:_frame()
	self.used = {}
	local C = self.C
	local over = if self.drag or self.wait ~= "" or self.try then nil else self:_under()
	for i, joint in ipairs(self.joints) do
		if not (joint.inst.Parent and joint.p0.Parent and joint.p1.Parent) or not self:_shows(joint) then
			continue
		end
		local at = Joints.where(joint).Position
		local mine = self.cur ~= nil and self.cur.inst == joint.inst
		local also = self.mate ~= nil and self.mate.inst == joint.inst
		local color = if mine then C.text elseif joint.kind == "weld" then C.dim else C.accent
		local from = if joint.p0:IsA("Bone") then (joint.p0 :: Bone).TransformedWorldCFrame.Position else (joint.p0 :: BasePart).Position
		for _, other in ipairs(self.joints) do -- from the joint of what holds it, so a limb reads as a chain
			if other.p1 == joint.p0 and other.kind ~= "weld" and joint.kind ~= "weld" then
				from = Joints.where(other).Position
				break
			end
		end
		self:_line("line" .. i, from, at, color, 2, 1)
		self:_dot("dot" .. i, at, color, if mine or also then DOT + 4 elseif over == joint then DOT + 5 else DOT, 2)
		if also then
			self:_dot("core" .. i, at, C.mainText, DOT - 3, 3)
		end
		if self.names or over == joint or mine then
			self:_label("name" .. i, at, joint.p1.Name, if mine then C.text else C.accent, false)
		end
	end
	local current = self.cur
	if current and current.inst.Parent and Joints.editable(current) and self.wait == "" and not self.try then
		local at = Joints.where(current)
		local radius = self:_size(at.Position, ARM)
		local hot = if self.drag then self.drag.axis else self:_handle()
		if not self.drag or hot == 1 then
			self:_sides(at.Position, if self.mode == "turn" then self.dial:reach() else radius)
		end
		if self.mode == "turn" then
			self.dial:stand(at.Position, radius, View.rings(at))
			self.dial:draw(1, hot)
		else
			for i, axisEntry in ipairs(AXES) do
				if self.drag and hot ~= i then
					continue
				end
				local color = if hot == i then C.text else axisEntry[2]
				self:_line("arm" .. i, at * (axisEntry[1] * radius * 0.12), at * (axisEntry[1] * radius), color, if hot == i then 5 else 3.5, 4)
				local tip = self:_draw("tip" .. i, "ConeHandleAdornment")
				local dir = at:VectorToWorldSpace(axisEntry[1])
				tip.CFrame = CFrame.lookAt(at * (axisEntry[1] * radius), at * (axisEntry[1] * radius * 2), if math.abs(dir.Y) > 0.99 then Vector3.xAxis else Vector3.yAxis)
				tip.Height, tip.Radius, tip.Color3, tip.ZIndex = radius * 0.2, radius * 0.075, color, 4
			end
		end
	end
	self.spot = nil
	if self.wait == "spot" then
		self.spot = self:_snap()
		if self.spot then
			self:_dot("spot", self.spot, C.good, DOT + 2, 5)
		end
	end
	local function outline(key: string, part: Instance, color: Color3)
		local highlight = self:_draw(key, "Highlight")
		highlight.Adornee, highlight.FillTransparency, highlight.OutlineColor = part, 1, color
	end
	for i, part in ipairs(self.parts) do
		if part.Parent and i <= 24 then
			outline("part" .. i, part, if i == 1 then C.accent else C.text)
		end
	end
	if self.wait == "holder" then
		local part = self:_hit(self.model)
		if part then
			outline("holder", part, C.good)
		end
	elseif self.try and current and current.p1:IsA("BasePart") then
		outline("try", current.p1, C.accent)
	end
	for key, drawn in pairs(self.draws) do
		if not self.used[key] then
			drawn:Destroy()
			self.draws[key] = nil
		end
	end
end

-- Text at a place in the world: beside it (a joint's name) or on it (middle).
-- tag: a dark tag around the text (fill, its colour), so it reads on any body.
function View:_label(key: string, at: Vector3, text: string, color: Color3, middle: boolean, tag: Color3?)
	local billboard = self:_draw(key, "BillboardGui")
	if not billboard:FindFirstChild("T") then
		billboard.AlwaysOnTop, billboard.LightInfluence = true, 0
		billboard.Size = if tag then UDim2.fromOffset(52, 20) else UDim2.fromOffset(180, 18)
		billboard.StudsOffset, billboard.SizeOffset = Vector3.zero, if middle then Vector2.zero else Vector2.new(0.56, 0)
		local label = Instance.new("TextLabel")
		label.Name, label.BackgroundTransparency, label.Size = "T", 1, UDim2.fromScale(1, 1)
		label.TextXAlignment = if middle then Enum.TextXAlignment.Center else Enum.TextXAlignment.Left
		label.TextSize, label.FontFace, label.TextStrokeTransparency = if tag then 12 else 14, Font.fromName("Inter"), if tag then 1 else 0.4
		if tag then
			label.BackgroundTransparency = 0.05
			local uiCorner = Instance.new("UICorner")
			uiCorner.CornerRadius = UDim.new(0, 10)
			uiCorner.Parent = label
		end
		label.Parent = billboard
		local anchor = Instance.new("Attachment")
		anchor.Name, anchor.Archivable = "MasteryJoint", false
		anchor.Parent = workspace.Terrain
		billboard.Adornee = anchor
		billboard.Destroying:Connect(function()
			anchor:Destroy()
		end)
	end
	billboard.Adornee.WorldPosition = at
	billboard.T.Text, billboard.T.TextColor3 = text, color
	if tag then
		billboard.T.BackgroundColor3 = tag
	end
end

-- Which way the character faces, around the picked joint: its own front, back, left and right, flat.
function View:_sides(at: Vector3, radius: number)
	local root = self.model and Joints.centre(self.model)
	if not root then
		return
	end
	local front = Vector3.new(root.LookVector.X, 0, root.LookVector.Z)
	front = if front.Magnitude > 0.1 then front.Unit else Vector3.new(0, 0, -1)
	local right = front:Cross(Vector3.yAxis)
	for _, side in ipairs({ { "Front", front }, { "Back", -front }, { "Left", -right }, { "Right", right } }) do
		local ahead = side[1] == "Front"
		self:_line("side" .. side[1], at + side[2] * radius * 1.06, at + side[2] * radius * 1.42, if ahead then self.C.accent else self.C.dim, 2, 4)
		self:_label("sideText" .. side[1], at + side[2] * radius * 1.62, side[1], if ahead then self.C.mainText else self.C.text, true,
			if ahead then self.C.accent else self.C.bg)
	end
end

------------------------------------------------------------------------------------------------ the mouse
-- How far along an axis the mouse is.
function View:_along(at: CFrame, axis: Vector3): number?
	local ray = workspace.CurrentCamera:ViewportPointToRay(self.mouse.X, self.mouse.Y)
	local origin, direction, worldAxis = ray.Origin, ray.Direction, at:VectorToWorldSpace(axis)
	local offset = origin - at.Position
	local cosine = direction:Dot(worldAxis)
	local denominator = 1 - cosine * cosine
	return if denominator > 1e-4 then (offset:Dot(worldAxis) - cosine * offset:Dot(direction)) / denominator else nil
end

-- A place turned as the rings say, about its own middle.
function View.turned(at: CFrame, turn: Vector3): CFrame
	return if turn.Magnitude > 1e-6 then CFrame.fromAxisAngle(turn.Unit, turn.Magnitude) * at.Rotation + at.Position else at
end

function View:_press()
	local current = self.cur
	if self.wait == "spot" then
		if self.spot then
			self.calls.onSpot(self.spot)
		end
		return
	elseif self.wait == "holder" then
		local part = self:_hit(self.model)
		if part then
			self.calls.onHolder(part)
		end
		return
	elseif self.try and current then
		self:_bend(current)
		return
	end
	local axis = self:_handle()
	if current and axis then
		local at = Joints.where(current)
		if self.mode == "turn" then
			self.dial:grab(axis, self.mouse)
			self.drag = { axis = axis, at = at, to = at, turn = true }
			return
		end
		local from = self:_along(at, AXES[axis][1])
		if from then
			self.drag = { axis = axis, at = at, from = from, to = at }
		end
		return
	end
	self:_pick()
end

function View:_pick()
	local joint = self:_under()
	if joint then
		self.calls.onJoint(joint)
		return
	end
	local part = self:_hit(nil)
	if part and part.Locked then -- the Baseplate and the like are the background, but Roblox locks every part of a body it makes
		local model = part:FindFirstAncestorWhichIsA("Model")
		if not (model and (model:FindFirstChildWhichIsA("Humanoid") or model:FindFirstChildWhichIsA("AnimationController")
			or model:FindFirstChildWhichIsA("Motor6D", true) or model:FindFirstChildWhichIsA("AnimationConstraint", true))) then
			part = nil
		end
	end
	self.calls.onPart(part, UserInputService:IsKeyDown(Enum.KeyCode.LeftShift) or UserInputService:IsKeyDown(Enum.KeyCode.RightShift)
		or UserInputService:IsKeyDown(Enum.KeyCode.LeftControl))
end

function View:_moved()
	local drag = self.drag
	if not drag then
		return
	end
	if drag.bend then
		local mouseMove = self.mouse - drag.mouse
		local camera = workspace.CurrentCamera.CFrame
		local turn = CFrame.fromAxisAngle(camera.UpVector, mouseMove.X * 0.012) * CFrame.fromAxisAngle(camera.RightVector, mouseMove.Y * 0.012)
		self:_turn(drag, turn)
		return
	end
	local free = UserInputService:IsKeyDown(Enum.KeyCode.LeftShift) or UserInputService:IsKeyDown(Enum.KeyCode.RightShift)
	if drag.turn then
		drag.to = View.turned(drag.at, self.dial:turn(self.mouse, if free then nil else Dial.STEP))
		self.calls.onDrag(drag.to, false)
		return
	end
	local axis = AXES[drag.axis][1]
	local now = self:_along(drag.at, axis)
	if not now then
		return
	end
	local amount = now - drag.from
	amount = if free then amount else math.round(amount / STEP) * STEP
	drag.to = drag.at * CFrame.new(axis * amount)
	self.calls.onDrag(drag.to, false)
end

function View:_release()
	local drag = self.drag
	self.drag = nil
	local clicked = self.dial:clicked(self.mouse)
	self.dial:drop()
	if drag and drag.bend then
		self:_turn(drag, nil)
	elseif drag then
		self.calls.onDrag(if clicked then drag.at else drag.to, true)
		if clicked then
			self:_pick()
		end
	end
end

-- Try it: the part turns about its joint while the button is down. The joint's own numbers are used for that (Studio
-- doesn't show a Motor6D's Transform while editing) and put back after.
function View:_bend(joint: Joints.Joint)
	local drag: any = { bend = true, joint = joint, mouse = self.mouse, at = Joints.where(joint) }
	if joint.kind == "bone" then
		drag.was = (joint.inst :: Bone).CFrame
	elseif joint.kind == "constraint" then
		drag.was = ((joint.inst :: AnimationConstraint).Attachment0 :: Attachment).CFrame
	else
		drag.was = (joint.inst :: JointInstance).C0
	end
	self.drag = drag
end

function View:_turn(drag: any, turn: CFrame?)
	local joint: Joints.Joint = drag.joint
	if not joint.inst.Parent then
		return
	end
	local at: CFrame = drag.at
	local about = if turn then CFrame.new(at.Position) * turn * CFrame.new(-at.Position) else CFrame.identity
	if joint.kind == "bone" then
		local bone = joint.inst :: Bone
		local parentFrame = if joint.p0:IsA("Bone") then (joint.p0 :: Bone).WorldCFrame else (joint.p0 :: BasePart).CFrame
		bone.CFrame = if turn then parentFrame:ToObjectSpace(about * (parentFrame * drag.was)) else drag.was
	elseif joint.kind == "constraint" then
		local attachment, p0 = (joint.inst :: AnimationConstraint).Attachment0 :: Attachment, joint.p0 :: BasePart -- (moving the part itself drags the whole rig)
		attachment.CFrame = if turn then p0.CFrame:ToObjectSpace(about * (p0.CFrame * drag.was)) else drag.was
	else
		local jointInst, p0 = joint.inst :: JointInstance, joint.p0 :: BasePart
		jointInst.C0 = if turn then p0.CFrame:ToObjectSpace(about * (p0.CFrame * drag.was)) else drag.was
	end
end

------------------------------------------------------------------------------------------------ on and off
function View:show(on: boolean)
	if on == self.on then
		return
	end
	self.on = on
	if not on then
		self:stop()
		for _, connection in ipairs(self.links) do
			connection:Disconnect()
		end
		self.links = {}
		self.folder:ClearAllChildren()
		self.draws = {}
		return
	end
	local function at(input: InputObject)
		self.mouse = Vector2.new(input.Position.X, input.Position.Y)
	end
	table.insert(self.links, UserInputService.InputBegan:Connect(function(input, taken)
		if input.UserInputType == Enum.UserInputType.MouseButton1 and not taken then
			at(input)
			self:_press()
		elseif input.KeyCode == Enum.KeyCode.R and not taken then
			self.calls.onMode()
		elseif input.KeyCode == Enum.KeyCode.Escape then
			self:stop()
		end
	end))
	table.insert(self.links, UserInputService.InputChanged:Connect(function(input)
		if input.UserInputType == Enum.UserInputType.MouseMovement then
			at(input)
			self:_moved()
		end
	end))
	table.insert(self.links, UserInputService.InputEnded:Connect(function(input)
		if input.UserInputType == Enum.UserInputType.MouseButton1 then
			self:_release()
		end
	end))
	table.insert(self.links, RunService.RenderStepped:Connect(function()
		self:_frame()
	end))
end

-- Let go of everything that is going on: a drag goes back to where it began.
function View:stop()
	local drag = self.drag
	self.drag = nil
	self.dial:drop()
	if drag and drag.bend then
		self:_turn(drag, nil)
	elseif drag then
		self.calls.onDrag(drag.at, true)
	end
	self.wait = ""
end

return View
