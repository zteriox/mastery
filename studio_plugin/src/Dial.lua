--!strict
-- The gizmo a thing is turned with in the view, as Blender and Eclipse have it (zter, 2026-12-26): of each ring only the
-- half that faces you, a pale circle round them all that turns it as you look at it, two dots to a ring for when it is seen
-- from its side, and the ball inside, that rolls under the mouse. The one that is pulled is alone and whole, with the slice
-- it went filled in.
-- It draws with a JointView's pen and says how far the mouse turned it. Its owner says where it is, and does the turning.

local Dial = {}
Dial.__index = Dial

-- Blender's colours for them; pale is the circle's.
Dial.RED, Dial.GREEN, Dial.BLUE = Color3.fromHex("ff3352"), Color3.fromHex("8bdc00"), Color3.fromHex("2890ff")
Dial.STEP = math.rad(5) -- what a turn snaps to
local PALE = Color3.fromHex("e6e6e6")
local OUTSIDE = 1.2 -- how wide the pale circle is, against the rings
local NEAR = 10 -- pixels: how near a ring the mouse has to be
local BEHIND = 3 -- a ring this many pixels closer to the mouse is picked before one a stud nearer to the eye
local EDGE = 0.3 -- a ring seen more from its side than this is pulled along, not round
local BACK = 0.05 -- how far past its middle a ring is still seen: one that faces you is whole
local RING, CIRCLE = 32, 48 -- the lines a ring is made of, and the pale circle
local ORDER = 6
local FULL = 2 * math.pi

-- axis: what it turns about; dot: where in it its dots are, straight off the axis. Both as the world has them.
export type Ring = { id: string, axis: Vector3, dot: Vector3, color: Color3 }
type Held = { id: string, axis: Vector3, at: Vector3, from: Vector2, start: Vector3, last: number, round: number, turned: number, along: Vector2?, color: Color3 }

function Dial.new(pen: any, name: string)
	local self = setmetatable({}, Dial)
	self.pen, self.name = pen, name
	self.at, self.wide, self.rings = Vector3.zero, 1, {} :: { Ring }
	self.held = nil :: Held?
	self.alone, self.clock = 0, os.clock() -- how far the others have gone, 0 to 1
	self.arcs = {} :: { [string]: any } -- the names of each one's lines, and what they were last made for
	return self
end

-- Where it is now. One that is pulled stays where it was taken hold of.
function Dial:stand(at: Vector3, wide: number, rings: { Ring })
	if not self.held then
		self.at, self.wide, self.rings = at, wide, rings
	end
end

-- How far it reaches, the pale circle and all.
function Dial:reach(): number
	return self.wide * OUTSIDE
end

local function toEye(at: Vector3): Vector3
	return (workspace.CurrentCamera.CFrame.Position - at).Unit
end

-- A ring's own place: facing along its axis, with the middle of the half that is seen on its X; and how much is seen, in radians
-- to both sides of that.
local function facing(at: Vector3, axis: Vector3): (CFrame, number)
	local eye = toEye(at)
	local near = eye - axis * eye:Dot(axis)
	local tilt = near.Magnitude
	if tilt < 1e-3 then
		near = axis:Cross(if math.abs(axis.Y) > 0.9 then Vector3.xAxis else Vector3.yAxis)
	end
	return CFrame.fromMatrix(at, near.Unit, axis:Cross(near.Unit), axis), if tilt <= BACK then math.pi else math.acos(-BACK / tilt)
end

-- How far round an axis the mouse is, from the way that is 0; nil when the ring is seen exactly from its side.
local function angleOf(at: Vector3, axis: Vector3, zero: Vector3, mouse: Vector2): number?
	local ray = workspace.CurrentCamera:ViewportPointToRay(mouse.X, mouse.Y)
	local straight = ray.Direction:Dot(axis)
	if math.abs(straight) < 0.02 then
		return nil
	end
	local spot = ray.Origin + ray.Direction * ((at - ray.Origin):Dot(axis) / straight) - at
	return math.atan2(spot:Dot(axis:Cross(zero)), spot:Dot(zero))
end

-- What of it the mouse is on: a ring's id, "view" for the pale circle, "free" for the ball inside.
function Dial:find(mouse: Vector2): string?
	local pen, best, near = self.pen, nil :: string?, math.huge
	local eye = workspace.CurrentCamera.CFrame.Position
	for _, ring in ipairs(self.rings :: { Ring }) do
		local place, half = facing(self.at, ring.axis)
		local was: Vector2?, last = nil, nil :: Vector3?
		for i = 0, 24 do
			local angle = (i / 12 - 1) * half
			local point = place * (Vector3.new(math.cos(angle), math.sin(angle), 0) * self.wide)
			local spot = pen:_screen(point)
			if spot and was and last then
				local distance = pen.toLine(mouse, was, spot)
				local far = distance + (point - eye).Magnitude * BEHIND
				if distance < NEAR and far < near then
					best, near = ring.id, far
				end
			end
			was, last = spot, point
		end
	end
	if best then
		return best
	end
	for _, ring in ipairs(self.rings :: { Ring }) do
		for _, way in ipairs({ 1, -1 }) do
			local spot = pen:_screen(self.at + ring.dot * (way * self:reach()))
			local distance = if spot then (spot - mouse).Magnitude else math.huge
			if distance < NEAR and distance < near then
				best, near = ring.id, distance
			end
		end
	end
	local middle = pen:_screen(self.at)
	if best or not middle then
		return best
	end
	local out = (mouse - middle).Magnitude - self:reach() / pen:_size(self.at, 1)
	return if math.abs(out) < NEAR then "view" elseif out < 0 then "free" else nil
end

function Dial:grab(id: string, mouse: Vector2)
	local pen, eye = self.pen, toEye(self.at)
	local held: Held = { id = id, axis = eye, at = self.at, from = mouse, start = workspace.CurrentCamera.CFrame.RightVector, last = 0, round = 0, turned = 0, along = nil, color = PALE }
	for _, ring in ipairs(self.rings :: { Ring }) do
		if ring.id == id then
			held.axis, held.color = ring.axis, ring.color
		end
	end
	if id ~= "free" then
		local place = facing(self.at, held.axis)
		held.start = place.XVector
		held.last = angleOf(self.at, held.axis, held.start, mouse) or 0
		if math.abs(eye:Dot(held.axis)) < EDGE then
			-- from its side: along it where the mouse took hold, on the half that is nearer
			local near, where = math.huge, 0
			for i = -16, 16 do
				local angle = i / 32 * math.pi
				local out = place:VectorToWorldSpace(Vector3.new(math.cos(angle), math.sin(angle), 0)) * self.wide
				local spot, on = pen:_screen(self.at + out), pen:_screen(self.at + out + held.axis:Cross(out) * 0.1)
				local far = if spot then (spot - mouse).Magnitude else math.huge
				if spot and on and far < near and (on - spot).Magnitude > 0.1 then
					near, where, held.along = far, angle, (on - spot) * 10
				end
			end
			held.last = where
		end
		held.start = place:VectorToWorldSpace(Vector3.new(math.cos(held.last), math.sin(held.last), 0))
		if not held.along then
			held.last = 0 -- (from the start on)
		end
	end
	self.held = held
end

-- Whether letting go now is only a click, in the ball: that is for what lies in it.
function Dial:clicked(mouse: Vector2): boolean
	local held = self.held :: Held?
	return held ~= nil and held.id == "free" and (mouse - held.from).Magnitude < 4
end

function Dial:drop()
	self.held = nil
end

-- How far it is turned since it was taken hold of: about the vector's own way in the world, as many radians as it is long.
-- step: what it snaps to, if anything.
function Dial:turn(mouse: Vector2, step: number?): Vector3
	local held = self.held :: Held?
	if not held then
		return Vector3.zero
	end
	local by = mouse - held.from
	if held.id == "free" then
		local camera = workspace.CurrentCamera.CFrame
		return (camera.UpVector * by.X + camera.RightVector * by.Y) * (self.pen:_size(held.at, 1) / self.wide)
	elseif held.along then
		held.round = by:Dot(held.along) / held.along:Dot(held.along)
	else
		local now = angleOf(held.at, held.axis, held.start, mouse) or held.last
		held.round += (now - held.last + math.pi) % FULL - math.pi
		held.last = now
	end
	held.turned = if step then math.round(held.round / step) * step else held.round
	return held.axis * held.turned
end

------------------------------------------------------------------------------------------------ drawing
-- An arc, of short lines. (Roblox's own wire lines come out dark.) It is only made again when something of it changed: a
-- still view costs nothing.
function Dial:_arc(key: string, place: CFrame, half: number, wide: number, color: Color3, hot: boolean, clear: number, parts: number)
	local pen, camera = self.pen, workspace.CurrentCamera
	local arc = self.arcs[key]
	if not arc then
		arc = { names = {}, was = {} }
		for i = 1, parts do
			arc.names[i] = self.name .. key .. i
		end
		self.arcs[key] = arc
	end
	local gone, shows = 1 - clear * (if hot then 1 else 0.8), clear > 0.01
	local now: { any } = { place, half, wide, color, hot, gone, camera.CFrame, camera.ViewportSize, camera.FieldOfView, pen.draws[arc.names[1]] or false }
	local same = true
	for i, value in ipairs(now) do
		same = same and arc.was[i] == value
	end
	if not same and shows then
		local from: Vector3? = nil
		for i = 0, parts do
			local angle = (2 * i / parts - 1) * half
			local to = place * (Vector3.new(math.cos(angle), math.sin(angle), 0) * wide)
			if from then
				pen:_line(arc.names[i], from, to, color, if hot then 4 else 3, ORDER)
			end
			from = to
		end
		now[10] = pen.draws[arc.names[1]] or false
		arc.was = now
	end
	for _, name in ipairs(arc.names) do
		local drawn = pen.draws[name]
		if drawn then
			pen.used[name] = true
			drawn.Visible, drawn.Transparency = shows, gone
		end
	end
end

function Dial:_disc(key: string, place: CFrame, wide: number, angle: number, clear: number)
	local drawn = self.pen:_draw(self.name .. key, "CylinderHandleAdornment")
	drawn.CFrame, drawn.Radius, drawn.Height, drawn.Angle = place, wide, 0.001, angle
	drawn.Color3, drawn.ZIndex, drawn.Transparency, drawn.Visible = Color3.new(1, 1, 1), ORDER - 1, 1 - clear, clear > 0.01
end

-- shown: how much there is to see of it, 0 to 1; hot: what the mouse is on.
function Dial:draw(shown: number, hot: string?)
	local pen, name, held = self.pen, self.name, self.held :: Held?
	hot = if held then held.id else hot
	local now = os.clock()
	local goal = if held then 1 else 0
	self.alone += (goal - self.alone) * math.min(1, (now - self.clock) * 25)
	self.alone = if math.abs(goal - self.alone) < 0.01 then goal else self.alone
	self.clock = now
	local others = shown * (1 - self.alone)
	for _, ring in ipairs(self.rings :: { Ring }) do
		local mine = held ~= nil and held.id == ring.id
		local place, half = facing(self.at, ring.axis)
		self:_arc(ring.id, place, if mine then half + (math.pi - half) * self.alone else half, self.wide, ring.color, mine or hot == ring.id, if mine then shown else others, RING)
		for i, way in ipairs({ 1, -1 }) do
			local key = name .. ring.id .. "Dot" .. i
			pen:_dot(key, self.at + ring.dot * (way * self:reach()), ring.color, if hot == ring.id then 13 else 11, ORDER)
			local dot = pen.draws[key]
			dot.Transparency, dot.Visible = 1 - others * (if hot == ring.id then 1 else 0.8), others > 0.01
		end
	end
	local ball = hot == "free"
	local round = held ~= nil and (held.id == "view" or ball)
	self:_arc("view", facing(self.at, toEye(self.at)), math.pi, self:reach(), PALE, hot == "view" or round, if round then shown else others, CIRCLE)
	-- the ball, when the mouse is in it
	self:_disc("ball", facing(self.at, toEye(self.at)), self:reach(), 360, if ball then shown * 0.1 else 0)
	-- the slice it went, with a line at both ends
	local slice = held ~= nil and held.id ~= "free" and shown > 0.01
	if held and slice then
		local wide = if held.id == "view" then self:reach() else self.wide
		local to = CFrame.fromAxisAngle(held.axis, held.turned) * held.start
		local first = if held.turned < 0 then to else held.start
		self:_disc("slice", CFrame.fromMatrix(held.at, first, held.axis:Cross(first), held.axis), wide, math.min(360, math.deg(math.abs(held.turned))), shown * 0.3)
		pen:_line(name .. "From", held.at, held.at + held.start * wide, held.color, 1.5, ORDER)
		pen:_line(name .. "To", held.at, held.at + to * wide, held.color, 3.5, ORDER)
	end
	for _, key in ipairs({ "From", "To", "slice" }) do
		local drawn = pen.draws[name .. key]
		if drawn then
			drawn.Visible = slice
		end
	end
end

-- Out of sight, for who keeps what was drawn.
function Dial:hide()
	for key, drawn in pairs(self.pen.draws) do
		if string.sub(key, 1, #self.name) == self.name then
			drawn.Visible = false
		end
	end
end

return Dial
