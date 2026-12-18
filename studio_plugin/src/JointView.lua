--!strict
-- The joints of a rig drawn over the 3D view, and the mouse on them: a dot per joint with a line to what holds it, arrows or
-- rings on the one that is picked, spots to snap to, and a part bent by dragging (Try it).
-- Everything is found on screen (how near the mouse is, in pixels), so the dots are as easy to hit from far away.
-- It tells its owner what happened (the on… functions) and changes nothing in the place itself, but for a bend, which it
-- takes back.

local UserInputService = game:GetService("UserInputService")
local RunService = game:GetService("RunService")
local Joints = require(script.Parent.Joints)

local View = {}
View.__index = View

local DOT, NEAR = 11, 14 -- pixels: how big a dot is, and how near the mouse has to be
local ARM, HIT = 78, 11 -- pixels: how long an arrow is, and how near its line
local AXES = { { Vector3.xAxis, Color3.fromHex("f5978c") }, { Vector3.yAxis, Color3.fromHex("8fd493") }, { Vector3.zAxis, Color3.fromHex("86b6f2") } }
local STEP, TURN = 0.05, math.rad(5) -- studs and degrees a drag goes in; Shift lets go of them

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
	local f = Instance.new("Folder")
	f.Name = "Joints"
	f.Parent = parent
	self.folder = f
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
	return self
end

------------------------------------------------------------------------------------------------ drawing
-- One drawn thing, kept from frame to frame under its key.
function View:_draw(key: string, class: string): any
	self.used[key] = true
	local d = self.draws[key]
	if not d then
		d = Instance.new(class)
		d.Archivable = false
		if d:IsA("HandleAdornment") then
			d.Adornee = workspace.Terrain
			d.AlwaysOnTop = true
		end
		d.Parent = self.folder
		self.draws[key] = d
	end
	return d
end

function View:_line(key: string, a: Vector3, b: Vector3, color: Color3, px: number, order: number)
	local long = (b - a).Magnitude
	if long < 1e-3 then
		return
	end
	local d = self:_draw(key, "CylinderHandleAdornment")
	d.CFrame = CFrame.lookAt((a + b) / 2, b, if math.abs((b - a).Unit.Y) > 0.99 then Vector3.xAxis else Vector3.yAxis)
	d.Height, d.Radius = long, self:_size((a + b) / 2, px) / 2
	d.Color3, d.ZIndex = color, order
end

function View:_dot(key: string, at: Vector3, color: Color3, px: number, order: number)
	local d = self:_draw(key, "SphereHandleAdornment")
	d.CFrame, d.Radius, d.Color3, d.ZIndex = CFrame.new(at), self:_size(at, px) / 2, color, order
end

-- How many studs px pixels are at a place.
function View:_size(at: Vector3, px: number): number
	local cam = workspace.CurrentCamera
	local deep = math.max(0.1, cam.CFrame:PointToObjectSpace(at).Z * -1)
	return px * 2 * deep * math.tan(math.rad(cam.FieldOfView) / 2) / math.max(1, cam.ViewportSize.Y)
end

-- A place on screen, in the same pixels as the mouse; nil behind the camera.
function View:_screen(at: Vector3): Vector2?
	local p = workspace.CurrentCamera:WorldToViewportPoint(at)
	return if p.Z > 0 then Vector2.new(p.X, p.Y) else nil
end

local function toLine(p: Vector2, a: Vector2, b: Vector2): number
	local d = b - a
	local t = if d.Magnitude > 1e-3 then math.clamp((p - a):Dot(d) / d:Dot(d), 0, 1) else 0
	return (p - (a + d * t)).Magnitude
end

function View:_ring(at: CFrame, axis: Vector3, r: number): { Vector3 }
	local u = if math.abs(axis.X) > 0.5 then Vector3.yAxis else Vector3.xAxis
	local v = axis:Cross(u)
	local out = {}
	for i = 0, 32 do
		local a = i / 32 * math.pi * 2
		table.insert(out, at * ((u * math.cos(a) + v * math.sin(a)) * r))
	end
	return out
end

-- The arrow or ring under the mouse: 1 to 3.
function View:_handle(): number?
	local cur = self.cur
	if not cur or not Joints.editable(cur) or self.wait ~= "" or self.try then
		return nil
	end
	local at = Joints.where(cur)
	local r = self:_size(at.Position, ARM)
	local best, near = nil, HIT
	for i, a in ipairs(AXES) do
		local d = math.huge
		if self.mode == "move" then
			local p, q = self:_screen(at * (a[1] * r * 0.25)), self:_screen(at * (a[1] * r * 1.15))
			d = if p and q then toLine(self.mouse, p, q) else math.huge
		else
			local pts = self:_ring(at, a[1], r)
			for k = 1, #pts - 1 do
				local p, q = self:_screen(pts[k]), self:_screen(pts[k + 1])
				if p and q then
					d = math.min(d, toLine(self.mouse, p, q))
				end
			end
		end
		if d < near then
			best, near = i, d
		end
	end
	return best
end

function View:_shows(j: Joints.Joint): boolean
	return j.kind ~= "weld" or self.welds or self.cur ~= nil and self.cur.inst == j.inst
end

function View:_under(): Joints.Joint?
	local best, near = nil, NEAR
	for _, j in ipairs(self.joints) do
		if j.inst.Parent and self:_shows(j) then
			local p = self:_screen(Joints.where(j).Position)
			local d = if p then (p - self.mouse).Magnitude else math.huge
			if d < near then
				best, near = j, d
			end
		end
	end
	return best
end

-- The part under the mouse, and where on it. Only the rig's own parts when inside is given.
function View:_hit(inside: Instance?): (BasePart?, Vector3?)
	local ray = workspace.CurrentCamera:ViewportPointToRay(self.mouse.X, self.mouse.Y)
	local how = RaycastParams.new()
	if inside then
		how.FilterType = Enum.RaycastFilterType.Include
		how.FilterDescendantsInstances = { inside }
	end
	local hit = workspace:Raycast(ray.Origin, ray.Direction * 10000, how)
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
	for _, v in ipairs(Joints.corners(part)) do
		local p = self:_screen(v)
		local d = if p then (p - self.mouse).Magnitude else math.huge
		if d < near then
			best, near = v, d
		end
	end
	return best
end

function View:_frame()
	self.used = {}
	local C = self.C
	local over = if self.drag or self.wait ~= "" or self.try then nil else self:_under()
	for i, j in ipairs(self.joints) do
		if not (j.inst.Parent and j.p0.Parent and j.p1.Parent) or not self:_shows(j) then
			continue
		end
		local at = Joints.where(j).Position
		local mine = self.cur ~= nil and self.cur.inst == j.inst
		local also = self.mate ~= nil and self.mate.inst == j.inst
		local color = if mine then C.text elseif j.kind == "weld" then C.dim else C.accent
		local from = if j.p0:IsA("Bone") then (j.p0 :: Bone).TransformedWorldCFrame.Position else (j.p0 :: BasePart).Position
		for _, o in ipairs(self.joints) do -- from the joint of what holds it, so a limb reads as a chain
			if o.p1 == j.p0 and o.kind ~= "weld" and j.kind ~= "weld" then
				from = Joints.where(o).Position
				break
			end
		end
		self:_line("line" .. i, from, at, color, 2, 1)
		self:_dot("dot" .. i, at, color, if mine or also then DOT + 4 elseif over == j then DOT + 5 else DOT, 2)
		if also then
			self:_dot("core" .. i, at, C.mainText, DOT - 3, 3)
		end
		if self.names or over == j or mine then
			self:_label("name" .. i, at, j.p1.Name, if mine then C.text else C.accent, false)
		end
	end
	local cur = self.cur
	if cur and cur.inst.Parent and Joints.editable(cur) and self.wait == "" and not self.try then
		local at = Joints.where(cur)
		local r = self:_size(at.Position, ARM)
		local hot = if self.drag then self.drag.axis else self:_handle()
		for i, a in ipairs(AXES) do
			if self.drag and hot ~= i then
				continue
			end
			local color = if hot == i then C.text else a[2]
			if i == 1 then
				self:_sides(at.Position, r)
			end
			if self.mode == "move" then
				self:_line("arm" .. i, at * (a[1] * r * 0.12), at * (a[1] * r), color, if hot == i then 5 else 3.5, 4)
				local tip = self:_draw("tip" .. i, "ConeHandleAdornment")
				local dir = at:VectorToWorldSpace(a[1])
				tip.CFrame = CFrame.lookAt(at * (a[1] * r), at * (a[1] * r * 2), if math.abs(dir.Y) > 0.99 then Vector3.xAxis else Vector3.yAxis)
				tip.Height, tip.Radius, tip.Color3, tip.ZIndex = r * 0.2, r * 0.075, color, 4
			else
				local pts = self:_ring(at, a[1], r)
				for k = 1, #pts - 1 do
					self:_line("ring" .. i .. "." .. k, pts[k], pts[k + 1], color, if hot == i then 4.5 else 3, 4)
				end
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
	local function outline(key: string, p: Instance, color: Color3)
		local h = self:_draw(key, "Highlight")
		h.Adornee, h.FillTransparency, h.OutlineColor = p, 1, color
	end
	for i, p in ipairs(self.parts) do
		if p.Parent and i <= 24 then
			outline("part" .. i, p, if i == 1 then C.accent else C.text)
		end
	end
	if self.wait == "holder" then
		local p = self:_hit(self.model)
		if p then
			outline("holder", p, C.good)
		end
	elseif self.try and cur and cur.p1:IsA("BasePart") then
		outline("try", cur.p1, C.accent)
	end
	for key, d in pairs(self.draws) do
		if not self.used[key] then
			d:Destroy()
			self.draws[key] = nil
		end
	end
end

-- Text at a place in the world: beside it (a joint's name) or on it (middle).
-- tag: a dark tag around the text (fill, its colour), so it reads on any body.
function View:_label(key: string, at: Vector3, text: string, color: Color3, middle: boolean, tag: Color3?)
	local b = self:_draw(key, "BillboardGui")
	if not b:FindFirstChild("T") then
		b.AlwaysOnTop, b.LightInfluence = true, 0
		b.Size = if tag then UDim2.fromOffset(52, 20) else UDim2.fromOffset(180, 18)
		b.StudsOffset, b.SizeOffset = Vector3.zero, if middle then Vector2.zero else Vector2.new(0.56, 0)
		local t = Instance.new("TextLabel")
		t.Name, t.BackgroundTransparency, t.Size = "T", 1, UDim2.fromScale(1, 1)
		t.TextXAlignment = if middle then Enum.TextXAlignment.Center else Enum.TextXAlignment.Left
		t.TextSize, t.FontFace, t.TextStrokeTransparency = if tag then 12 else 14, Font.fromName("Inter"), if tag then 1 else 0.4
		if tag then
			t.BackgroundTransparency = 0.05
			local c = Instance.new("UICorner")
			c.CornerRadius = UDim.new(0, 10)
			c.Parent = t
		end
		t.Parent = b
		local a = Instance.new("Attachment")
		a.Name, a.Archivable = "MasteryJoint", false
		a.Parent = workspace.Terrain
		b.Adornee = a
		b.Destroying:Connect(function()
			a:Destroy()
		end)
	end
	b.Adornee.WorldPosition = at
	b.T.Text, b.T.TextColor3 = text, color
	if tag then
		b.T.BackgroundColor3 = tag
	end
end

-- Which way the character faces, around the picked joint: its own front, back, left and right, flat.
function View:_sides(at: Vector3, r: number)
	local root = self.model and Joints.centre(self.model)
	if not root then
		return
	end
	local front = Vector3.new(root.LookVector.X, 0, root.LookVector.Z)
	front = if front.Magnitude > 0.1 then front.Unit else Vector3.new(0, 0, -1)
	local right = front:Cross(Vector3.yAxis)
	for _, s in ipairs({ { "Front", front }, { "Back", -front }, { "Left", -right }, { "Right", right } }) do
		local ahead = s[1] == "Front"
		self:_line("side" .. s[1], at + s[2] * r * 1.06, at + s[2] * r * 1.42, if ahead then self.C.accent else self.C.dim, 2, 4)
		self:_label("sideText" .. s[1], at + s[2] * r * 1.62, s[1], if ahead then self.C.mainText else self.C.text, true,
			if ahead then self.C.accent else self.C.bg)
	end
end

------------------------------------------------------------------------------------------------ the mouse
-- How far along an axis the mouse is, or the angle round it.
function View:_along(at: CFrame, axis: Vector3): number?
	local ray = workspace.CurrentCamera:ViewportPointToRay(self.mouse.X, self.mouse.Y)
	local o, d, n = ray.Origin, ray.Direction, at:VectorToWorldSpace(axis)
	if self.mode == "move" then
		local w = o - at.Position
		local b = d:Dot(n)
		local den = 1 - b * b
		return if den > 1e-4 then (w:Dot(n) - b * w:Dot(d)) / den else nil
	end
	local facing = d:Dot(n)
	if math.abs(facing) < 0.02 then
		return nil
	end
	local p = at:PointToObjectSpace(o + d * ((at.Position - o):Dot(n) / facing))
	local u = if math.abs(axis.X) > 0.5 then Vector3.yAxis else Vector3.xAxis
	return math.atan2(p:Dot(axis:Cross(u)), p:Dot(u))
end

function View:_press()
	local cur = self.cur
	if self.wait == "spot" then
		if self.spot then
			self.calls.onSpot(self.spot)
		end
		return
	elseif self.wait == "holder" then
		local p = self:_hit(self.model)
		if p then
			self.calls.onHolder(p)
		end
		return
	elseif self.try and cur then
		self:_bend(cur)
		return
	end
	local axis = self:_handle()
	if cur and axis then
		local at = Joints.where(cur)
		local from = self:_along(at, AXES[axis][1])
		if from then
			self.drag = { axis = axis, at = at, from = from, to = at }
		end
		return
	end
	local j = self:_under()
	if j then
		self.calls.onJoint(j)
		return
	end
	local p = self:_hit(nil)
	if p and p.Locked then -- the Baseplate and the like are the background, but Roblox locks every part of a body it makes
		local m = p:FindFirstAncestorWhichIsA("Model")
		if not (m and (m:FindFirstChildWhichIsA("Humanoid") or m:FindFirstChildWhichIsA("AnimationController")
			or m:FindFirstChildWhichIsA("Motor6D", true) or m:FindFirstChildWhichIsA("AnimationConstraint", true))) then
			p = nil
		end
	end
	self.calls.onPart(p, UserInputService:IsKeyDown(Enum.KeyCode.LeftShift) or UserInputService:IsKeyDown(Enum.KeyCode.RightShift)
		or UserInputService:IsKeyDown(Enum.KeyCode.LeftControl))
end

function View:_moved()
	local d = self.drag
	if not d then
		return
	end
	if d.bend then
		local go = self.mouse - d.mouse
		local cam = workspace.CurrentCamera.CFrame
		local turn = CFrame.fromAxisAngle(cam.UpVector, go.X * 0.012) * CFrame.fromAxisAngle(cam.RightVector, go.Y * 0.012)
		self:_turn(d, turn)
		return
	end
	local axis = AXES[d.axis][1]
	local now = self:_along(d.at, axis)
	if not now then
		return
	end
	local by = now - d.from
	local free = UserInputService:IsKeyDown(Enum.KeyCode.LeftShift) or UserInputService:IsKeyDown(Enum.KeyCode.RightShift)
	if self.mode == "move" then
		by = if free then by else math.round(by / STEP) * STEP
		d.to = d.at * CFrame.new(axis * by)
	else
		by = (by + math.pi) % (2 * math.pi) - math.pi
		by = if free then by else math.round(by / TURN) * TURN
		d.to = d.at * CFrame.fromAxisAngle(axis, by)
	end
	self.calls.onDrag(d.to, false)
end

function View:_release()
	local d = self.drag
	self.drag = nil
	if d and d.bend then
		self:_turn(d, nil)
	elseif d then
		self.calls.onDrag(d.to, true)
	end
end

-- Try it: the part turns about its joint while the button is down. The joint's own numbers are used for that (Studio
-- doesn't show a Motor6D's Transform while editing) and put back after.
function View:_bend(j: Joints.Joint)
	local d: any = { bend = true, joint = j, mouse = self.mouse, at = Joints.where(j) }
	if j.kind == "bone" then
		d.was = (j.inst :: Bone).CFrame
	elseif j.kind == "constraint" then
		d.was = ((j.inst :: AnimationConstraint).Attachment0 :: Attachment).CFrame
	else
		d.was = (j.inst :: JointInstance).C0
	end
	self.drag = d
end

function View:_turn(d: any, turn: CFrame?)
	local j: Joints.Joint = d.joint
	if not j.inst.Parent then
		return
	end
	local at: CFrame = d.at
	local about = if turn then CFrame.new(at.Position) * turn * CFrame.new(-at.Position) else CFrame.identity
	if j.kind == "bone" then
		local b = j.inst :: Bone
		local up = if j.p0:IsA("Bone") then (j.p0 :: Bone).WorldCFrame else (j.p0 :: BasePart).CFrame
		b.CFrame = if turn then up:ToObjectSpace(about * (up * d.was)) else d.was
	elseif j.kind == "constraint" then
		local a, p0 = (j.inst :: AnimationConstraint).Attachment0 :: Attachment, j.p0 :: BasePart -- (moving the part itself drags the whole rig)
		a.CFrame = if turn then p0.CFrame:ToObjectSpace(about * (p0.CFrame * d.was)) else d.was
	else
		local w, p0 = j.inst :: JointInstance, j.p0 :: BasePart
		w.C0 = if turn then p0.CFrame:ToObjectSpace(about * (p0.CFrame * d.was)) else d.was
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
		for _, c in ipairs(self.links) do
			c:Disconnect()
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
	local d = self.drag
	self.drag = nil
	if d and d.bend then
		self:_turn(d, nil)
	elseif d then
		self.calls.onDrag(d.at, true)
	end
	self.wait = ""
end

return View
