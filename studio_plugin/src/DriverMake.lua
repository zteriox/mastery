--!strict
-- A Driver made in Studio (zter, 2026-12-26): one handle that moves many pieces. What Blender's does is formulas on every
-- piece (rig_kit/driver.py), and this writes the same ones from the pieces picked here, in the order DriverFile takes: so a
-- driver from either side runs in a game by the same script. A change to what a recipe does has to be made on both sides;
-- test_studio_driver_make.luau compares them.
-- Only the logic: DriverStage.lua shows it, DriverTool.lua is the card.

local Joints = require(script.Parent.Joints)
local Rig = require(script.Parent.Rig)
local Hands = require(script.Parent.Hands)

export type Piece = {
	key: string, -- its name in the driver
	tag: boolean, -- others here have the same name: saving marks it with its key
	thing: Instance, -- the Bone, the part a joint holds, the loose part or the Model
	kind: string, -- "bone", "motor", "constraint", "part", "model"
	joint: Joints.Joint?,
	c0: CFrame, c1: CFrame, -- a joint's two sides at rest; for a loose one c0 is where it is
	stand: CFrame, -- how it is posed, from its rest
	own: CFrame, -- where it is now: its joint, or its middle
	head: Vector3, tail: Vector3,
	above: number?, -- the piece it hangs on
	chance: { number }, -- RISE: when, how high, where in its bob, the turn's axis and size
}
export type Spec = {
	recipe: string, sort: string, order: string, way: string, ease: string,
	side: Vector3, up: Vector3, step: number,
	settings: { [string]: number }, -- by the names on the card
	first: { CFrame }?, last: { CFrame }?, -- Record: how each piece stands
}

local DriverMake = {}

DriverMake.FPS = 30
DriverMake.PIECE, DriverMake.MADE = "MasteryPiece", "MasteryDriver" -- attributes: on a piece its key, on a saved script what it was made from

-- { name, on the card, start value, lowest, highest }
DriverMake.SETTINGS = {
	BEND = { { "Bend", "Bends", 0.75, -2, 2 }, { "Curl", "Curls", 0.6, 0, 2 }, { "Tip delay", "Tip delay", 0.45, 0, 1 },
		{ "Wave", "Sways", 0.25, 0, 2 }, { "Speed", "Speed", 1, 0, 5 } },
	WAVE = { { "Size", "Up waves", 1, 0, 3 }, { "Slide", "Side slides", 0.5, -2, 2 }, { "Tip delay", "Tip delay", 0.6, 0, 2 },
		{ "Wave", "By itself", 0.25, 0, 2 }, { "Speed", "Speed", 1, 0, 5 } },
	RISE = { { "Height", "Up lifts", 0.6, 0, 2 }, { "Spread", "Side spreads", 0.5, -1, 2 }, { "Spin", "Spin", 0.4, 0, 1 },
		{ "One by one", "One by one", 0.35, 0, 1.5 }, { "Float", "Float", 0.16, 0, 1 } },
	RECORD = {},
} :: { [string]: { { any } } }
-- the short names in the formulas -> the settings
local WORDS: { [string]: { [string]: string } } = {
	BEND = { b = "Bend", c = "Curl", l = "Tip delay", w = "Wave", v = "Speed" },
	WAVE = { z = "Size", q = "Slide", l = "Tip delay", w = "Wave", v = "Speed" },
	RISE = { z = "Height", p = "Spread", r = "Spin", g = "One by one", o = "Float" },
	RECORD = {},
}
-- how far the handle goes, in its own steps: { side, up }
local REACH = { BEND = { { -2, 2 }, { -2, 2 } }, WAVE = { { -2, 2 }, { 0, 2 } }, RISE = { { -1, 2 }, { 0, 2 } } } :: { [string]: { { number } } }

function DriverMake.reach(spec: Spec): { { number } }
	if spec.recipe == "RECORD" then
		return if spec.way == "UP" then { { 0, 0 }, { 0, 2 } } else { { 0, 2 }, { 0, 0 } }
	end
	return REACH[spec.recipe]
end

------------------------------------------------------------------------------------------------ the pieces
local function plain(name: string): string
	return (string.gsub(string.lower(name), "[^%w]", ""))
end

-- A joint's two sides as it is in the file, whatever an animator has posed it to. rest: what the open one knows of it.
function DriverMake.rest(joint: Joints.Joint, rest: ((Instance) -> (CFrame?, CFrame?))?): (CFrame, CFrame)
	if joint.kind == "bone" then
		return (joint.inst :: Bone).CFrame, CFrame.identity
	elseif joint.kind == "constraint" then
		local constraint = joint.inst :: AnimationConstraint
		return (constraint.Attachment0 :: Attachment).CFrame, (constraint.Attachment1 :: Attachment).CFrame
	end
	local motor = joint.inst :: Motor6D
	local c0: any, c1: any
	if rest then
		c0, c1 = rest(motor)
	end
	c0 = c0 or motor:GetAttribute("EclipseRigRestC0") or motor:GetAttribute("EclipseAnimatorDefaultC0") -- (Rig.leftPosed)
	return if typeof(c0) == "CFrame" then c0 else motor.C0, c1 or motor.C1
end

-- Where a joint is and how it stands now, from its rest.
function DriverMake.stands(joint: Joints.Joint, c0: CFrame, c1: CFrame): (CFrame, CFrame)
	if joint.kind == "bone" then
		local bone = joint.inst :: Bone
		return bone.TransformedWorldCFrame, bone.Transform
	end
	local own = (joint.p1 :: BasePart).CFrame * c1
	return own, ((joint.p0 :: BasePart).CFrame * c0):ToObjectSpace(own)
end

local function movable(joint: Joints.Joint?): boolean
	return joint ~= nil and joint.kind ~= "weld"
end

-- The far end of a part from its joint, along its longest way.
local function farEnd(part: BasePart, from: Vector3): Vector3
	local offset, half = part.CFrame:PointToObjectSpace(from), part.Size / 2
	local best, most = Vector3.yAxis, 0
	for _, axis in ipairs({ Vector3.yAxis, Vector3.xAxis, Vector3.zAxis }) do
		local off = -offset:Dot(axis)
		local long = math.abs(off) + half:Dot(axis)
		if long > most + 1e-3 then
			best, most = axis * (if off < 0 then -1 else 1), long
		end
	end
	return from + part.CFrame:VectorToWorldSpace(best) * most
end

local function middleOf(points: { Vector3 }): Vector3
	local sum = Vector3.zero
	for _, point in ipairs(points) do
		sum += point
	end
	return sum / #points
end

-- The nearest thing round all of these that a script can be kept in; nil when that is the whole place.
local function around(things: { Instance }, parts: boolean): Instance?
	local at = things[1].Parent
	while at and at ~= workspace and at ~= game do
		if at:IsA("Model") or at:IsA("Folder") or parts and at:IsA("BasePart") then
			local all = true
			for _, thing in ipairs(things) do
				all = all and (thing == at or thing:IsDescendantOf(at))
			end
			if all then
				return at
			end
		end
		at = at.Parent
	end
	return nil
end

-- What is picked, as pieces. One rig, model or folder means what is in it; one bone means it and those that hang on it.
-- -> the pieces and what they are in (nil: loose in the place), or nil and why not.
function DriverMake.gather(picked: { Instance }, rest: ((Instance) -> (CFrame?, CFrame?))?): ({ Piece }?, Instance?, string)
	if #picked == 0 then
		return nil, nil, "Select what the handle should move: parts, models, a rig's parts or its bones."
	end
	local held: { [Instance]: Joints.Joint } = {} -- by what is held
	local looked: { [Instance]: boolean } = {}
	local function look(root: Instance): { Joints.Joint }
		local found = {}
		for _, joint in ipairs(Joints.all(root)) do
			if movable(joint) then
				held[joint.p1] = held[joint.p1] or joint
				if not Hands.has(joint.inst) then
					table.insert(found, joint)
				end
			end
		end
		return found
	end
	local things: { Instance } = {}
	local only = picked[1]
	if #picked == 1 and not only:IsA("Bone") then
		local inside = look(only)
		if #inside > 0 then
			for _, joint in ipairs(inside) do
				if joint.kind == "bone" or not only:IsA("BasePart") then -- (a torso holds the joints of its limbs, and is only itself)
					table.insert(things, joint.p1)
				end
			end
		elseif only:IsA("Model") or only:IsA("Folder") then
			for _, child in ipairs(only:GetChildren()) do
				if child:IsA("BasePart") or child:IsA("Model") then
					table.insert(things, child)
				end
			end
			if #things < 2 then
				things = if only:IsA("Model") then { only } else things
			end
		end
	elseif #picked == 1 then
		things = { only }
		for _, descendant in ipairs(only:GetDescendants()) do
			if descendant:IsA("Bone") then
				table.insert(things, descendant)
			end
		end
	end
	if #things == 0 then
		for _, thing in ipairs(picked) do
			if (thing:IsA("BasePart") or thing:IsA("Model") or thing:IsA("Bone")) and not thing:IsA("Terrain") and not thing:IsA("WorldRoot") then
				table.insert(things, thing)
			end
		end
	end

	local chosen, jointed, loose = {}, 0, 0
	for _, thing in ipairs(things) do
		chosen[thing] = true
	end
	local own: { Instance } = {}
	for _, thing in ipairs(things) do
		local top = Rig.modelOf(thing) or thing:FindFirstAncestorWhichIsA("Model")
		if top and not looked[top] and not thing:IsA("Model") then
			looked[top] = true
			look(top)
		end
		local above = thing.Parent
		while not thing:IsA("Bone") and above and not (chosen[above] and above:IsA("Model")) do
			above = above.Parent
		end
		if thing:IsA("Bone") or not above then -- (else it goes with the model it is in)
			table.insert(own, thing)
		end
	end
	local pieces: { Piece } = {}
	local all: { Instance } = {}
	for _, thing in ipairs(own) do
		local joint = if thing:IsA("Bone") then Joints.of(thing) else held[thing]
		if joint then
			jointed += 1
			local c0, c1 = DriverMake.rest(joint, rest)
			local at, stand = DriverMake.stands(joint, c0, c1)
			table.insert(pieces, { key = thing.Name, tag = false, thing = thing, kind = joint.kind, joint = joint, c0 = c0, c1 = c1,
				stand = stand, own = at, head = at.Position, tail = at.Position, chance = {} })
			table.insert(all, joint.p0)
		elseif thing:IsA("Bone") then
			return nil, nil, thing.Name .. " hangs on nothing."
		else
			local isModel = thing:IsA("Model")
			if not isModel and Rig.modelOf(thing) then
				return nil, nil, thing.Name .. " isn't on a joint of its own, so it can't move by itself."
			elseif isModel and Rig.isRig(thing) and (thing:FindFirstChildOfClass("Humanoid") or thing:FindFirstChildOfClass("AnimationController")) then
				return nil, nil, "Select one rig by itself, or the parts of it that should move."
			end
			loose += 1
			local at, size
			if isModel then
				local middle, extents = (thing :: Model):GetBoundingBox()
				at, size = CFrame.new(middle.Position), extents
			else
				at, size = (thing :: BasePart).CFrame, (thing :: BasePart).ExtentsSize
			end
			table.insert(pieces, { key = thing.Name, tag = false, thing = thing, kind = if isModel then "model" else "part", c0 = at, c1 = CFrame.identity,
				stand = CFrame.identity, own = at, head = at.Position, tail = at.Position + Vector3.yAxis * math.max(size.Y, 1e-3) / 4, chance = {} })
		end
		table.insert(all, thing)
	end
	if #pieces == 0 then
		return nil, nil, "Nothing in there can move: select parts, models or bones."
	elseif jointed > 0 and loose > 0 then
		return nil, nil, "Some of these are on joints and some are loose. Make a driver for each."
	end
	local home = around(all, jointed > 0)
	if jointed > 0 then
		if not home then
			return nil, nil, "Put these parts in one Model first."
		end
		home = Rig.modelOf(home) or home
	end

	-- what hangs on what, and where each ends
	local index: { [Instance]: number }, below: { [Instance]: { Vector3 } } = {}, {}
	for i, piece in ipairs(pieces) do
		index[piece.thing] = i
	end
	for i, piece in ipairs(pieces) do
		local joint = piece.joint
		local at = if joint then joint.p0 else nil
		local seen: { [Instance]: boolean } = {}
		while at and not index[at] and not seen[at] do
			seen[at] = true
			local more = if at:IsA("Bone") then Joints.of(at) else held[at]
			at = if more then more.p0 else nil
		end
		piece.above = if at and index[at] ~= i then index[at] else nil
	end
	for _, piece in ipairs(pieces) do
		if piece.kind == "bone" then
			below[piece.thing] = {}
			for _, child in ipairs(piece.thing:GetChildren()) do
				if child:IsA("Bone") then
					table.insert(below[piece.thing], child.TransformedWorldCFrame.Position)
				end
			end
		end
	end
	for _, piece in ipairs(pieces) do
		if piece.kind == "bone" then
			local parent = piece.thing.Parent :: Instance
			if #below[piece.thing] > 0 then
				piece.tail = middleOf(below[piece.thing])
			elseif parent:IsA("Bone") then
				piece.tail = piece.head * 2 - parent.TransformedWorldCFrame.Position
			end
		elseif piece.joint then
			piece.tail = farEnd(piece.thing :: BasePart, piece.head)
		end
		if (piece.tail - piece.head).Magnitude < 1e-3 then
			piece.tail = piece.head + Vector3.yAxis
		end
	end

	-- names: one the game can't mix up with another piece of this model
	local count: { [string]: number }, kept: { [string]: number } = {}, {}
	for _, thing in ipairs(if home then home:GetDescendants() else own) do
		if thing:IsA("BasePart") or thing:IsA("Bone") or thing:IsA("Model") then
			count[plain(thing.Name)] = (count[plain(thing.Name)] or 0) + 1
			local mark = thing:GetAttribute(DriverMake.PIECE)
			if type(mark) == "string" then
				kept[mark] = (kept[mark] or 0) + 1
			end
		end
	end
	local used: { [string]: boolean } = {}
	for _, piece in ipairs(pieces) do
		local mark = piece.thing:GetAttribute(DriverMake.PIECE)
		if type(mark) == "string" and kept[mark] == 1 then
			piece.key = mark
			used[mark] = true
		elseif count[plain(piece.key)] > 1 then
			local number = 1
			while used[piece.key .. " " .. number] or kept[piece.key .. " " .. number] or count[plain(piece.key .. " " .. number)] do
				number += 1
			end
			piece.key, piece.tag = piece.key .. " " .. number, true
			used[piece.key] = true
		end
	end
	for _, piece in ipairs(pieces) do
		piece.chance = DriverMake.chance(piece.key)
	end
	return pieces, home, ""
end

-- How a piece rises, always the same for its name.
function DriverMake.chance(key: string): { number }
	local seed = 5381
	for i = 1, #key do
		seed = (seed * 33 + string.byte(key, i)) % 2147483647
	end
	local random = Random.new(seed)
	local function bell(): number -- as many ways each way
		return random:NextNumber() + random:NextNumber() + random:NextNumber() - 1.5
	end
	return { random:NextNumber(), random:NextNumber(0.7, 1.3), random:NextNumber(0, 6.28), bell(), bell(), bell(), random:NextNumber(1.6, 3) }
end

-- How many of them hang on none of the others.
function DriverMake.chains(pieces: { Piece }): number
	local count = 0
	for _, piece in ipairs(pieces) do
		count += if piece.above then 0 else 1
	end
	return count
end

------------------------------------------------------------------------------------------------ the handle
local function flat(vector: Vector3, up: Vector3): Vector3
	return vector - up * vector:Dot(up)
end

local function bounds(pieces: { Piece }): (Vector3, Vector3)
	local low, high = Vector3.one * math.huge, Vector3.one * -math.huge
	for _, piece in ipairs(pieces) do
		low, high = low:Min(piece.head):Min(piece.tail), high:Max(piece.head):Max(piece.tail)
	end
	return low, high
end

local function most(vector: Vector3): number
	return math.max(vector.X, vector.Y, vector.Z)
end

-- A driver as it starts: sideways is the axis of the place nearest to the view's.
function DriverMake.spec(pieces: { Piece }, recipe: string, sort: string, order: string, viewRight: Vector3): Spec
	local side = if math.abs(viewRight.X) >= math.abs(viewRight.Z) then Vector3.xAxis * (if viewRight.X >= 0 then 1 else -1)
		else Vector3.zAxis * (if viewRight.Z >= 0 then 1 else -1)
	local low, high = bounds(pieces)
	local settings = {}
	for _, setting in ipairs(DriverMake.SETTINGS[recipe]) do
		settings[setting[1]] = setting[3]
	end
	return { recipe = recipe, sort = sort, order = order, way = "UP", ease = "SOFT", side = side, up = Vector3.yAxis,
		step = math.max(most(high - low), 1e-3) / 4, settings = settings }
end

-- Where the handle is when it does nothing: beside the pieces.
function DriverMake.spot(spec: Spec, pieces: { Piece }): Vector3
	local low, high = bounds(pieces)
	local middle, half, floor, edge = (low + high) / 2, 0, math.huge, 0
	for _, piece in ipairs(pieces) do
		for _, point in ipairs({ piece.head, piece.tail }) do
			half = math.max(half, math.abs((point - middle):Dot(spec.side)))
			floor = math.min(floor, (point - middle):Dot(spec.up))
		end
		if piece.thing:IsA("PVInstance") then -- (clear of the parts too: an animator's own handles are on them)
			local at: CFrame, size: Vector3
			if piece.thing:IsA("Model") then
				at, size = piece.thing:GetBoundingBox()
			else
				at, size = (piece.thing :: BasePart).CFrame, (piece.thing :: BasePart).Size
			end
			local own = at:VectorToObjectSpace(spec.side)
			edge = math.max(edge, (at.Position - middle):Dot(spec.side) + (math.abs(own.X) * size.X + math.abs(own.Y) * size.Y + math.abs(own.Z) * size.Z) / 2)
		end
	end
	return middle + spec.side * math.max(half + spec.step * 1.6, edge + spec.step) + spec.up * (floor + spec.step * 0.4)
end

------------------------------------------------------------------------------------------------ the formulas
local function quaternion(cf: CFrame): { number }
	local axis, angle = cf:ToAxisAngle()
	local sine = math.sin(angle / 2)
	return { math.cos(angle / 2), axis.X * sine, axis.Y * sine, axis.Z * sine }
end

-- "number+k*term…"
local function sum(number: number, terms: { { any } }): string
	local parts = { string.format("%.5g", number) }
	for _, term in ipairs(terms) do
		if math.abs(term[1]) > 1e-5 then
			table.insert(parts, string.format("%+.5g*%s", term[1], term[2]))
		end
	end
	return table.concat(parts)
end

-- The four channels of a turn, turned further about vectors of its own: each by what tan(half the angle) the term is.
local function turned(base: { number }, turns: { { any } }): { string }
	local terms: { { { any } } } = { {}, {}, {}, {} }
	for _, turn in ipairs(turns) do
		local v: Vector3 = turn[1]
		local w, x, y, z = base[1], base[2], base[3], base[4]
		for channel, factor in ipairs({ -(x * v.X + y * v.Y + z * v.Z), w * v.X + y * v.Z - z * v.Y, w * v.Y + z * v.X - x * v.Z, w * v.Z + x * v.Y - y * v.X }) do
			table.insert(terms[channel], { factor, turn[2] })
		end
	end
	return { sum(base[1], terms[1]), sum(base[2], terms[2]), sum(base[3], terms[3]), sum(base[4], terms[4]) }
end

local function tangent(angle: string): string
	return string.format("tan(clamp(%s,-2.8,2.8)/2)", angle)
end

local function unit(vector: Vector3, otherwise: Vector3): Vector3
	return if vector.Magnitude > 1e-6 then vector.Unit else otherwise
end

-- What each piece does: { first = { { name, formula } }, channels = x, y, z, qw, qx, qy, qz }, in the order of the pieces.
function DriverMake.formulas(spec: Spec, pieces: { Piece }): { { first: { { string } }, channels: { string } } }
	local found = {}
	local function still(piece: Piece): ({ string }, { number })
		local at, turn = piece.stand.Position, quaternion(piece.stand)
		return { sum(at.X, {}), sum(at.Y, {}), sum(at.Z, {}), sum(turn[1], {}), sum(turn[2], {}), sum(turn[3], {}), sum(turn[4], {}) }, turn
	end
	if spec.recipe == "RECORD" then
		local first, last = spec.first, spec.last
		local reach = string.format("%s*%.5g", if spec.way == "UP" then "h" else "s", 0.5 / spec.step)
		local go = if spec.ease == "SOFT" then "smoothstep(0,1," .. reach .. ")" else "clamp(" .. reach .. ",0,1)"
		for i, piece in ipairs(pieces) do
			local channels = still(piece)
			if first and last then
				local a, b = first[i], last[i]
				local from, to = quaternion(a), quaternion(b)
				local near = 0
				for channel = 1, 4 do
					near += from[channel] * to[channel]
				end
				local starts = { a.X, a.Y, a.Z, from[1], from[2], from[3], from[4] }
				local ends = { b.X, b.Y, b.Z, to[1], to[2], to[3], to[4] }
				for channel = 1, 7 do
					local goal = if channel > 3 and near < 0 then -ends[channel] else ends[channel] -- the short way round
					channels[channel] = sum(starts[channel], { { goal - starts[channel], "a1" } })
				end
			end
			found[i] = { first = { { "a1", go } }, channels = channels }
		end
		return found
	end

	local side, up = spec.side, spec.up
	local reach, facing = 1 / spec.step, side:Cross(up)
	local low, high = bounds(pieces)
	local middle, size, beat = (low + high) / 2, most(high - low), 3.3 / DriverMake.FPS
	local inChain = spec.sort == "CHAIN" and spec.recipe ~= "RISE"
	local depth, root, length, tip = {}, {}, {}, {}
	for i in ipairs(pieces) do -- how far down its chain each is, and how long that chain gets below it
		local line, at = { i }, i
		while pieces[at].above and #line <= #pieces do
			at = pieces[at].above :: number
			table.insert(line, at)
		end
		depth[i], root[i] = #line - 1, at
		for _, step in ipairs(line) do
			if (length[step] or 0) < #line then
				length[step], tip[step] = #line, i
			end
		end
	end
	local ranked, rank, far = {}, {}, 0
	for i, piece in ipairs(pieces) do
		ranked[i] = i
		far = math.max(far, flat(piece.head - middle, up).Magnitude)
	end
	table.sort(ranked, function(a, b)
		local first, second = pieces[a].head:Dot(side), pieces[b].head:Dot(side)
		return if math.abs(first - second) > 1e-4 then first < second else a < b
	end)
	for place, i in ipairs(ranked) do
		rank[i] = place - 1
	end
	far = if far > 1e-6 then far else 1
	local nearest = pieces[ranked[1]].head:Dot(side)
	local span = math.max(pieces[ranked[#ranked]].head:Dot(side) - nearest, 1e-6)

	for i, piece in ipairs(pieces) do
		local first: { { string } } = {}
		local channels, turn = still(piece)
		local inward = piece.own.Rotation:Inverse()
		local moves = piece.stand.Rotation * inward -- a way in the place, on the axes the piece moves along
		local count, place, along
		if inChain then
			count, place = length[root[i]], depth[i]
			along = unit(pieces[tip[root[i]]].tail - pieces[root[i]].head, up)
		else
			count, place = 1, rank[i] * 12 / math.max(#pieces - 1, 1)
			along = unit(piece.tail - piece.head, up)
		end
		local about = if math.abs(facing:Dot(along)) < 0.9 then facing else side -- pointing at the view: it bends the other way
		local across = unit(about:Cross(along), side) -- where a turn about it takes the tip
		local t = if inChain then (place + 1) / count else 1
		local function turns(list: { { any } })
			for channel, text in ipairs(turned(turn, list)) do
				channels[channel + 3] = text
			end
		end
		if spec.recipe == "BEND" then
			local stands = math.abs(across:Dot(side)) >= math.abs(across:Dot(up)) -- a tentacle that stands bends to the side, one that lies up
			local bend, curl = if stands then "s" else "h", if stands then "h" else "s"
			local way = if across:Dot(if stands then side else up) >= 0 then 1 else -1
			first[1] = { "a1", string.format("frame*%.4g*v-l*%.3g", beat, place) }
			first[2] = { "a2", tangent(string.format("%.4g*%s*b%+.4g*%s*c%+.4g*w*sin(a1)", way * 1.1 * reach / count, bend, way * 8.8 * t * t * reach / count, curl,
				0.44 * t / (if count > 16 then count / 16 else 1))) }
			first[3] = { "a3", string.format("tan(%.4g*w*cos(a1))", 0.12 * t) }
			turns({ { inward * about, "a2" }, { inward * across, "a3" } })
		elseif spec.recipe == "WAVE" then
			first[1] = { "a1", string.format("(h*%.4g*z+w)*sin(frame*%.4g*v-l*%.3g+s*%.4g*q)", reach * 0.5, beat, place, reach * 3) }
			if inChain then
				first[2] = { "a2", tangent(string.format("%.4g*a1", 0.5 * (0.3 + 0.7 * t) * math.min(1, 8 / count))) }
				turns({ { inward * about, "a2" } })
			elseif not piece.above then -- one that hangs on another goes with it
				local lift, at = moves * up * (size * 0.12), piece.stand.Position
				channels[1], channels[2], channels[3] = sum(at.X, { { lift.X, "a1" } }), sum(at.Y, { { lift.Y, "a1" } }), sum(at.Z, { { lift.Z, "a1" } })
			end
		elseif not piece.above then -- RISE
			local chance, out = piece.chance, flat(piece.head - middle, up)
			local delay = if spec.order == "MID" then out.Magnitude / far elseif spec.order == "SIDE" then (piece.head:Dot(side) - nearest) / span else chance[1]
			local lift, away, at = moves * up, moves * (out * reach), piece.stand.Position
			first[1] = { "a1", string.format("smoothstep(0,1,h*%.4g*(1+g)-g*%.3f)", reach * 0.5, delay) }
			first[2] = { "a2", string.format("a1*(%.5g*z+%.5g*o*sin(frame*%.4g+%.2f))", size * chance[2], size * 0.17, beat, chance[3]) }
			first[3] = { "a3", "a1*s*p" }
			first[4] = { "a4", tangent(string.format("a1*r*%.3f", chance[7])) }
			channels[1] = sum(at.X, { { lift.X, "a2" }, { away.X, "a3" } })
			channels[2] = sum(at.Y, { { lift.Y, "a2" }, { away.Y, "a3" } })
			channels[3] = sum(at.Z, { { lift.Z, "a2" }, { away.Z, "a3" } })
			turns({ { unit(Vector3.new(chance[4], chance[5], chance[6]), Vector3.yAxis), "a4" } })
		end
		found[i] = { first = first, channels = channels }
	end
	return found
end

-- What DriverFile writes a script from: as driver_send.py sends it.
function DriverMake.driver(name: string, spec: Spec, pieces: { Piece }): any
	local words, settings = {}, {}
	for word, setting in pairs(WORDS[spec.recipe]) do
		table.insert(words, word)
		settings[word] = { setting, spec.settings[setting] }
	end
	table.sort(words)
	local made = {}
	for i, formula in ipairs(DriverMake.formulas(spec, pieces)) do
		local piece = pieces[i]
		-- a joint is seen from its part, so a rig can stand anywhere; loose ones by where they all are
		local stands = if piece.kind == "part" or piece.kind == "model" then piece.c0 elseif piece.kind == "bone" then CFrame.identity else piece.c1
		made[i] = { name = piece.key, part = piece.joint ~= nil, stands = { stands:GetComponents() }, first = formula.first, channels = formula.channels }
	end
	return { name = name, fps = DriverMake.FPS, step = spec.step, stud = 1, moves = spec.recipe ~= "RECORD", reach = DriverMake.reach(spec),
		words = words, settings = settings, pieces = made }
end

------------------------------------------------------------------------------------------------ keeping what it was made from
local function listed(cf: CFrame): { number }
	local list = { cf:GetComponents() }
	for i, number in ipairs(list) do
		list[i] = math.round(number * 1e5) / 1e5
	end
	return list
end

-- What a saved script needs to be opened again: a table for JSON. Ways are kept as the first piece sees them, so a rig
-- that was turned since still bends the same way.
function DriverMake.pack(spec: Spec, pieces: { Piece }): any
	local seen = pieces[1].c0.Rotation
	if pieces[1].joint then
		seen = (pieces[1].own * pieces[1].stand:Inverse()).Rotation
	end
	local side, up = seen:Inverse() * spec.side, seen:Inverse() * spec.up
	local function poses(list: { CFrame }?): any
		if not list then
			return nil
		end
		local packed = {}
		for i, cf in ipairs(list) do
			packed[i] = listed(cf)
		end
		return packed
	end
	local keys, base = {}, {}
	for i, piece in ipairs(pieces) do
		keys[i], base[i] = piece.key, piece.stand
	end
	return { recipe = spec.recipe, sort = spec.sort, order = spec.order, way = spec.way, ease = spec.ease, step = spec.step, settings = spec.settings,
		side = { side.X, side.Y, side.Z }, up = { up.X, up.Y, up.Z }, keys = keys, base = poses(base), first = poses(spec.first), last = poses(spec.last) }
end

-- Opened again: its pieces as they are in this model now. -> nil and why when they are gone.
function DriverMake.unpack(home: Instance, packed: any, rest: ((Instance) -> (CFrame?, CFrame?))?): (Spec?, { Piece }?, string)
	local byKey: { [string]: Instance } = {}
	for _, thing in ipairs(home:GetDescendants()) do
		if thing:IsA("BasePart") or thing:IsA("Bone") or thing:IsA("Model") then
			byKey[thing.Name] = byKey[thing.Name] or thing
		end
	end
	for _, thing in ipairs(home:GetDescendants()) do
		local mark = thing:GetAttribute(DriverMake.PIECE)
		if type(mark) == "string" then
			byKey[mark] = thing
		end
	end
	local things = {}
	for _, key in ipairs(packed.keys) do
		if not byKey[key] then
			return nil, nil, key .. " isn't in " .. home.Name .. " any more. Make the driver again."
		end
		table.insert(things, byKey[key])
	end
	local pieces: { Piece }?, why
	if #things == 1 then -- (one alone would mean all that is in it)
		table.insert(things, workspace.Terrain)
	end
	pieces, _, why = DriverMake.gather(things, rest)
	if not pieces or #pieces ~= #packed.keys then
		return nil, nil, if why ~= "" then why else "Its pieces changed. Make the driver again."
	end
	local function poses(list: any): { CFrame }?
		if not list then
			return nil
		end
		local found = {}
		for i, numbers in ipairs(list) do
			found[i] = CFrame.new(table.unpack(numbers))
		end
		return found
	end
	for i, stand in ipairs(poses(packed.base) :: { CFrame }) do -- as they were when it was made, in this place
		local piece = pieces[i]
		if piece.joint then
			piece.own *= piece.stand:Inverse() * stand
			piece.stand = stand
		end
	end
	local seen = pieces[1].c0.Rotation
	if pieces[1].joint then
		seen = (pieces[1].own * pieces[1].stand:Inverse()).Rotation
	end
	return { recipe = packed.recipe, sort = packed.sort, order = packed.order, way = packed.way, ease = packed.ease, step = packed.step,
		settings = packed.settings, side = seen * Vector3.new(table.unpack(packed.side)), up = seen * Vector3.new(table.unpack(packed.up)),
		first = poses(packed.first), last = poses(packed.last) }, pieces, ""
end

return DriverMake
