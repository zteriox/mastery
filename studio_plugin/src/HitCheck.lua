--!strict
-- Hit check, the measuring: the way a blade, a fist or a claw goes through an animation, and when it is in a player who
-- stands somewhere in front. Read off the rig itself, so it is where Roblox puts it, and between the frames too: a fast
-- blade goes from one side of a player to the other in one.

local HitCheck = {}

local STEPS = 4 -- how many times a frame is looked at
local FURTHEST = 30 -- studs, how far out its reach is looked for

type Box = { cf: CFrame, half: Vector3 }
export type Hitter = { label: string, parts: { BasePart }, bone: Bone? }
export type Sample = {
	length: number,
	times: { number },
	halves: { Vector3 }, -- of each box of the hitter
	places: { { CFrame } }, -- each time, where each box is, seen from the rig's root
	tips: { Vector3 }, -- and where its far end is
	floor: number, -- how far under the root the floor is
}

local BODY = {}
for word in string.gmatch("Head,Torso,Left Arm,Right Arm,Left Leg,Right Leg,HumanoidRootPart,UpperTorso,LowerTorso,LeftUpperArm,LeftLowerArm,"
	.. "LeftHand,RightUpperArm,RightLowerArm,RightHand,LeftUpperLeg,LeftLowerLeg,LeftFoot,RightUpperLeg,RightLowerLeg,RightFoot", "[^,]+") do
	BODY[word] = true
end
-- likely ones first in the list
local FIRST = { "Right Arm", "Left Arm", "RightHand", "LeftHand", "Right Leg", "Left Leg", "RightFoot", "LeftFoot", "Head" }

-- a player as big as an R6 one, around its middle: { name, where, size }
HitCheck.PLAYER = {
	{ "head", Vector3.new(0, 1.5, 0), Vector3.new(1.2, 1, 1.2) }, { "body", Vector3.zero, Vector3.new(2, 2, 1) },
	{ "arm", Vector3.new(-1.5, 0, 0), Vector3.new(1, 2, 1) }, { "arm", Vector3.new(1.5, 0, 0), Vector3.new(1, 2, 1) },
	{ "leg", Vector3.new(-0.5, -2, 0), Vector3.new(1, 2, 1) }, { "leg", Vector3.new(0.5, -2, 0), Vector3.new(1, 2, 1) },
} :: { any }

-- What on this rig can hit: the things it holds, then its own parts and bones. A thing with a part called Hitbox hits
-- with that one alone.
function HitCheck.hitters(rig: any): { Hitter }
	local model: Model = rig.model
	local person = model:FindFirstChild("Head") ~= nil and (model:FindFirstChild("Torso") or model:FindFirstChild("UpperTorso")) ~= nil
	local groups: { [Instance]: { BasePart } }, order = {}, {}
	local function add(part: BasePart)
		if part:FindFirstAncestorWhichIsA("Accoutrement") or (rig.byInst[part] and (BODY[part.Name] or not person)) then
			return
		end
		local top: Instance = part
		local above = part.Parent
		while above and above ~= model and above ~= workspace do
			if above:IsA("Model") or above:IsA("Tool") or above:IsA("BasePart") then
				if above:IsA("BasePart") and (BODY[above.Name] and above.Parent == model) then
					break
				end
				top = above
			end
			above = above.Parent
		end
		if not groups[top] then
			groups[top] = {}
			table.insert(order, top)
		end
		table.insert(groups[top], part)
	end
	local seen: { [Instance]: boolean } = {}
	for _, part in ipairs(model:GetDescendants()) do
		if part:IsA("BasePart") then
			seen[part] = true
			add(part)
		end
	end
	for inst in pairs(rig.byInst) do -- joined to it, but kept somewhere else
		if inst:IsA("BasePart") then
			for _, part in ipairs(inst:GetConnectedParts(true)) do
				if not seen[part] and not part.Anchored then
					seen[part] = true
					add(part)
				end
			end
		end
	end
	local found: { Hitter } = {}
	for _, top in ipairs(order) do
		local boxes, shown = {}, {}
		for _, part in ipairs(groups[top]) do
			if string.find(string.lower(part.Name), "hitbox") then
				table.insert(boxes, part)
			elseif part.Transparency < 1 then
				table.insert(shown, part)
			end
		end
		local parts = if #boxes > 0 then boxes else shown
		if #parts > 0 then
			table.insert(found, { label = top.Name, parts = parts })
		end
	end
	local own: { any } = {}
	for index, channel in ipairs(rig:channels()) do
		local node = rig.byName[channel.name]
		table.insert(own, { place = table.find(FIRST, channel.name) or 100 + index,
			hitter = { label = channel.name, parts = if node.isBone then {} else { node.inst }, bone = if node.isBone then node.inst else nil } })
	end
	table.sort(own, function(one, other)
		return one.place < other.place
	end)
	for _, entry in ipairs(own) do
		table.insert(found, entry.hitter)
	end
	return found
end

-- The boxes of a hitter as it is now. A bone's box goes from it to the next bone.
local function boxesOf(hitter: Hitter): { Box }
	local bone = hitter.bone
	if bone then
		local child = bone:FindFirstChildOfClass("Bone")
		local along = if child then child.Position else Vector3.zero
		local long = math.max(along.Magnitude, 0.5)
		local cf = if along.Magnitude > 0.05
			then CFrame.lookAt(along / 2, along, if math.abs(along.Unit.Y) > 0.99 then Vector3.xAxis else Vector3.yAxis) else CFrame.identity
		return { { cf = (bone :: any).TransformedWorldCFrame * cf, half = Vector3.new(0.25, 0.25, long / 2) } }
	end
	local found = {}
	for _, part in ipairs(hitter.parts) do
		table.insert(found, { cf = part.CFrame, half = part.Size / 2 })
	end
	return found
end

local function pivotOf(rig: any, hitter: Hitter): Vector3 -- where it turns: what is furthest from here is its tip
	local bone = hitter.bone
	if bone then
		return (bone :: any).TransformedWorldCFrame.Position
	end
	local part = hitter.parts[1]
	local node = rig.byInst[part]
	local joint = node and node.joint
	if joint and joint:IsA("Motor6D") then
		return (part.CFrame * (if joint.Part1 == part then joint.C1 else joint.C0)).Position
	elseif joint and joint:IsA("AnimationConstraint") then
		local mine = if joint.Attachment1 and joint.Attachment1.Parent == part then joint.Attachment1 else joint.Attachment0
		return mine.WorldPosition
	end
	local near, nearest = rig.root.inst.Position, math.huge -- a thing it holds: the rig's nearest part holds it
	for inst in pairs(rig.byInst) do
		if inst:IsA("BasePart") and inst ~= part and inst ~= rig.root.inst then
			for _, own in ipairs(hitter.parts) do
				local gap = (own:GetClosestPointOnSurface(inst.Position) - inst.Position).Magnitude
				if gap < nearest then
					near, nearest = inst.Position, gap
				end
			end
		end
	end
	return near
end

-- How far under the rig's root its floor is.
local function floorOf(rig: any): number
	local root = rig.root.inst :: BasePart
	local humanoid = rig.model:FindFirstChildOfClass("Humanoid")
	if humanoid and root.Name == "HumanoidRootPart" then
		local leg = rig.model:FindFirstChild("Left Leg")
		return root.Size.Y / 2 + humanoid.HipHeight + (if leg and leg:IsA("BasePart") then leg.Size.Y else 0)
	end
	local lowest = root.Position.Y - root.Size.Y / 2
	for inst in pairs(rig.byInst) do
		if inst:IsA("BasePart") then
			local cf, half = inst.CFrame, inst.Size / 2
			lowest = math.min(lowest, cf.Position.Y - math.abs(cf.XVector.Y) * half.X - math.abs(cf.YVector.Y) * half.Y - math.abs(cf.ZVector.Y) * half.Z)
		end
	end
	return root.Position.Y - lowest
end

-- Follow it through the animation the preview has loaded.
function HitCheck.sample(preview: any, rig: any, hitter: Hitter, fps: number): Sample
	local root = rig.root.inst :: BasePart
	local times = {}
	local count = math.clamp(math.ceil(preview.length * fps * STEPS), 1, 6000)
	for index = 0, count do
		table.insert(times, preview.length * index / count)
	end
	local places, pivots, halves, floor = {}, {}, {}, 0
	preview:visit(times, function()
		local from, now = root.CFrame, {}
		for index, box in ipairs(boxesOf(hitter)) do
			now[index], halves[index] = from:ToObjectSpace(box.cf), box.half
		end
		if #places == 0 then
			floor = floorOf(rig)
			local pivot = from:PointToObjectSpace(pivotOf(rig, hitter)) -- it stays where it is on the hitter
			pivots[1] = (now[1] :: CFrame):PointToObjectSpace(pivot)
		end
		table.insert(places, now)
	end)
	-- its far end: the middle of the side that is furthest from where it turns, the way the whole of it lies
	local pivot, middle, weight = places[1][1] * pivots[1], Vector3.zero, 0
	for index, half in ipairs(halves) do
		local size = half.X * half.Y * half.Z
		middle, weight = middle + places[1][index].Position * size, weight + size
	end
	local along = middle / math.max(weight, 1e-9) - pivot
	local best, tipBox, tipAt = -math.huge, 1, Vector3.zero
	for index, half in ipairs(halves) do
		for _, axis in ipairs({ Vector3.xAxis, Vector3.yAxis, Vector3.zAxis }) do
			for _, way in ipairs({ -1, 1 }) do
				local at = axis * half * way
				local out = places[1][index] * at - pivot
				local far = if along.Magnitude > 0.05 then out:Dot(along.Unit) else out.Magnitude
				if far > best + 1e-4 then
					best, tipBox, tipAt = far, index, at
				end
			end
		end
	end
	local tips = {}
	for index, now in ipairs(places) do
		tips[index] = now[tipBox] * tipAt
	end
	return { length = preview.length, times = times, halves = halves, places = places, tips = tips, floor = floor }
end

-- How fast its tip goes at most, in studs a second.
function HitCheck.speed(sample: Sample): number
	local fastest = 0
	for index = 2, #sample.tips do
		fastest = math.max(fastest, (sample.tips[index] - sample.tips[index - 1]).Magnitude / math.max(sample.times[index] - sample.times[index - 1], 1e-4))
	end
	return fastest
end

-- Whether two boxes touch (the fifteen directions one could pass between them).
local function touch(one: CFrame, half: Vector3, other: CFrame, otherHalf: Vector3): boolean
	local gap = other.Position - one.Position
	local reach = half.Magnitude + otherHalf.Magnitude
	if gap:Dot(gap) > reach * reach then
		return false
	end
	local first, second = { one.XVector, one.YVector, one.ZVector }, { other.XVector, other.YVector, other.ZVector }
	local function apart(axis: Vector3): boolean
		local size = axis.Magnitude
		if size < 1e-4 then
			return false
		end
		return math.abs(gap:Dot(axis)) > half.X * math.abs(first[1]:Dot(axis)) + half.Y * math.abs(first[2]:Dot(axis))
			+ half.Z * math.abs(first[3]:Dot(axis)) + otherHalf.X * math.abs(second[1]:Dot(axis))
			+ otherHalf.Y * math.abs(second[2]:Dot(axis)) + otherHalf.Z * math.abs(second[3]:Dot(axis))
	end
	for index = 1, 3 do
		if apart(first[index]) or apart(second[index]) then
			return false
		end
	end
	for _, axis in ipairs(first) do
		for _, across in ipairs(second) do
			if apart(axis:Cross(across)) then
				return false
			end
		end
	end
	return true
end
HitCheck.touch = touch

-- Where a player stands, seen from the rig's root: this far in front and to the side, feet on the same floor, facing it.
function HitCheck.stand(sample: Sample, away: number, side: number): CFrame
	return CFrame.new(side, 3 - sample.floor, -away) * CFrame.Angles(0, math.pi, 0)
end

-- What of the player it is in, at one of the times. more: studs the hitter is bigger on every side.
function HitCheck.at(sample: Sample, index: number, player: CFrame, more: number): { boolean }
	local found = {}
	for number, piece in ipairs(HitCheck.PLAYER) do
		found[number] = false
		for box, cf in ipairs(sample.places[index]) do
			if touch(cf, sample.halves[box] + Vector3.one * more, player * CFrame.new(piece[2]), piece[3] / 2) then
				found[number] = true
				break
			end
		end
	end
	return found
end

local function any(list: { boolean }): boolean
	return table.find(list, true) ~= nil
end

-- When it is in a player who stands there: { { from, to } } in seconds, and which times.
function HitCheck.spans(sample: Sample, player: CFrame, more: number): ({ { number } }, { [number]: boolean })
	local spans, on, open = {}, {}, nil :: { number }?
	for index, time in ipairs(sample.times) do
		if any(HitCheck.at(sample, index, player, more)) then
			on[index] = true
			if open then
				open[2] = time
			else
				open = { time, time }
				table.insert(spans, open :: { number })
			end
		else
			open = nil
		end
	end
	return spans, on
end

-- The furthest away a player to that side can stand and still be hit (nil: nowhere). To a twentieth of a stud.
function HitCheck.reach(sample: Sample, side: number, more: number): number?
	local furthest = nil :: number?
	for index in ipairs(sample.times) do
		local from = furthest or 0
		local hits = nil :: number?
		local away = math.min(FURTHEST, 3 - sample.tips[index].Z) -- nothing further than this can be
		for _, half in ipairs(sample.halves) do
			away = math.max(away, math.min(FURTHEST, 3 + half.Magnitude * 2 - sample.tips[index].Z))
		end
		while away > from do -- from far to near, until it touches
			if any(HitCheck.at(sample, index, HitCheck.stand(sample, away, side), more)) then
				hits = away
				break
			end
			away = if away - 0.25 > from then away - 0.25 elseif away > from + 0.05 then from + 0.05 else from
		end
		if hits then
			local near, far = hits :: number, (hits :: number) + 0.25
			while far - near > 0.05 do
				local middle = (near + far) / 2
				if any(HitCheck.at(sample, index, HitCheck.stand(sample, middle, side), more)) then
					near = middle
				else
					far = middle
				end
			end
			furthest = near
		end
	end
	return furthest
end

-- Put an event on an animation at a time; one put there before with this goes to the new place.
local MINE = "MasteryHit"
function HitCheck.mark(sequence: KeyframeSequence, time: number, name: string)
	local home = nil :: Keyframe?
	for _, keyframe in ipairs(sequence:GetKeyframes()) do
		for _, marker in ipairs((keyframe :: Keyframe):GetMarkers()) do
			if marker:GetAttribute(MINE) then
				marker.Parent = nil
			end
		end
		if #keyframe:GetChildren() == 0 and keyframe:GetAttribute(MINE) then
			keyframe.Parent = nil
		elseif math.abs((keyframe :: Keyframe).Time - time) < 1e-3 then
			home = keyframe :: Keyframe
		end
	end
	if not home then
		local own = Instance.new("Keyframe")
		own.Time = time
		own:SetAttribute(MINE, true)
		own.Parent = sequence
		home = own
	end
	local marker = Instance.new("KeyframeMarker")
	marker.Name = name
	marker:SetAttribute(MINE, true)
	marker.Parent = home
end

return HitCheck
