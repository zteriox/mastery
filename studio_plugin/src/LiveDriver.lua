--!strict
--!native
-- A Driver made with Mastery, in Blender (Driver > To Studio) or in Studio: one handle that moves many pieces, moved by your code
-- while the game runs. From a LocalScript, or any script for one that only has to look right on the server:
--
--     local driver = require(model.Drivers["Rocks driver"])
--     local handle = driver.start(model)
--     handle.up = 1                        -- from -1 to 1: where you had the yellow handle, 1 is as far as it goes
--     handle.side = 0.5
--     handle.settings["Speed"] = 2         -- what the card had, by the names in DATA below
--     handle.Stop()                        -- everything back where it was
--
-- To let rocks react to a player, set it from how far they are, every frame or a few times a second:
--
--     handle.up = math.clamp(1 - (root.Position - model:GetPivot().Position).Magnitude / 20, 0, 1)
--
-- The handle glides to where you put it: handle.glide is about how many seconds that takes, 0 is at once.
-- Loose parts have to be anchored. In a place with StreamingEnabled, set the model's ModelStreamingMode to Persistent, so
-- all its pieces are there. Starting it again on the same model ends the one that was running.

local RunService = game:GetService("RunService")

export type Handle = { side: number, up: number, glide: number, settings: { [string]: number }, Stop: () -> () }
type Piece = { name: string, part: boolean, stands: CFrame, pose: (...number) -> (number, number, number, number, number, number, number) }

local sin, cos, tan, clamp = math.sin, math.cos, math.tan, math.clamp
local function smoothstep(low: number, high: number, x: number): number
	local t = clamp((x - low) / (high - low), 0, 1)
	return t * t * (3 - 2 * t)
end

local DATA: any = nil --@data

local LiveDriver = {}
local running: { [Instance]: () -> () } = {}

local function plain(name: string): string
	return (string.gsub(string.lower(name), "[^%w]", ""))
end

-- What each piece is here: a Bone, a part on a joint, or a loose part or model. By its name in the driver,
-- which Mastery leaves on a piece as an attribute when others have the same name.
local function find(model: Instance): ({ [string]: Instance }, { [Instance]: Instance })
	local found, rank, joints = {}, {}, {}
	local function offer(name: string, thing: Instance, how: number)
		for _, key in ipairs({ name, plain(name) }) do
			if (rank[key] or 0) < how then
				found[key], rank[key] = thing, how
			end
		end
	end
	for _, thing in ipairs(model:GetDescendants()) do
		local mark = thing:GetAttribute("MasteryPiece")
		if type(mark) == "string" then
			offer(mark, thing, 5)
		end
		if thing:IsA("Bone") then
			offer(thing.Name, thing, 4)
		elseif thing:IsA("Motor6D") and thing.Part1 then
			joints[thing.Part1] = thing
			offer(thing.Part1.Name, thing.Part1, 3)
		elseif thing:IsA("AnimationConstraint") and thing.Attachment1 and thing.Attachment1.Parent then
			joints[thing.Attachment1.Parent] = thing
			offer(thing.Attachment1.Parent.Name, thing.Attachment1.Parent, 3)
		elseif thing:IsA("BasePart") then
			offer(thing.Name, thing, 2)
		elseif thing:IsA("Model") then
			offer(thing.Name, thing, 1)
		end
	end
	return found, joints
end

-- Where a part on joints is when nothing plays.
local function atRest(thing: Instance, joints: { [Instance]: Instance }, known: { [Instance]: CFrame }): CFrame
	if known[thing] then
		return known[thing]
	end
	local joint: any = joints[thing]
	local place = (thing :: BasePart).CFrame
	known[thing] = place -- (a ring of joints ends here)
	if joint and joint:IsA("Motor6D") and joint.Part0 then
		place = atRest(joint.Part0, joints, known) * joint.C0 * joint.C1:Inverse()
	elseif joint and joint:IsA("AnimationConstraint") and joint.Attachment0 and joint.Attachment0.Parent then
		place = atRest(joint.Attachment0.Parent, joints, known) * joint.Attachment0.CFrame * joint.Attachment1.CFrame:Inverse()
	end
	known[thing] = place
	return place
end

function LiveDriver.start(model: Instance): Handle
	if running[model] then
		running[model]() -- its pieces go back first, or where they are now would count as where they rest
	end
	local found, joints = find(model)
	local known: { [Instance]: CFrame } = {}
	local moving, missing, free = {}, {}, 0
	for _, piece in ipairs(DATA.pieces :: { Piece }) do
		local thing = found[piece.name] or found[plain(piece.name)]
		if not thing then
			table.insert(missing, piece.name)
			continue
		end
		local joint: any = joints[thing]
		local entry: any = { piece = piece, thing = thing, joint = joint }
		if thing:IsA("Bone") then
			entry.spot = thing.WorldCFrame -- (without what an animation adds)
			entry.isBone = true
		elseif joint then
			entry.spot = atRest(thing, joints, known) * (if joint:IsA("Motor6D") then joint.C1 else joint.Attachment1.CFrame)
		elseif thing:IsA("Model") then
			local middle = thing:GetBoundingBox()
			entry.spot, entry.pivot = CFrame.new(middle.Position), CFrame.new(middle.Position):ToObjectSpace(thing:GetPivot())
		else
			entry.spot = (thing :: BasePart).CFrame
			free += if (thing :: BasePart).Anchored then 0 else 1
		end
		table.insert(moving, entry)
	end
	assert(#moving > 0, "none of the pieces of " .. DATA.name .. " are in " .. model:GetFullName())
	if #missing > 0 then
		warn(string.format("[%s] %d pieces are not in %s: %s", DATA.name, #missing, model.Name, table.concat(missing, ", ", 1, math.min(#missing, 5))))
	end
	if free > 0 then
		warn(string.format("[%s] %d parts are not anchored, so they will fall.", DATA.name, free))
	end

	-- a rig that never was in Studio: turn and size it like the pieces here, by where they all are
	local sizes, turn, count, here, there = 1 / DATA.stud, 0, 0, Vector3.zero, Vector3.zero
	for _, entry in ipairs(moving) do
		if not entry.piece.part then
			count += 1
			here += entry.spot.Position
			there += entry.piece.stands.Position
		end
	end
	if count > 1 then
		here, there = here / count, there / count
		local along, across, far, was = 0, 0, 0, 0
		for _, entry in ipairs(moving) do
			if not entry.piece.part then
				local a, b = entry.piece.stands.Position - there, entry.spot.Position - here
				along += a.X * b.X + a.Z * b.Z
				across += a.Z * b.X - a.X * b.Z
				was += a:Dot(a)
				far += b:Dot(b)
			end
		end
		if was > 1e-6 and far > 1e-6 then
			sizes = math.sqrt(far / was)
			if math.abs(along) + math.abs(across) > 1e-3 * far / sizes then
				turn = math.atan2(across, along)
			end
		end
	end
	for _, entry in ipairs(moving) do
		local stands: CFrame = entry.piece.stands
		local seen: CFrame -- the piece's bone in Blender, from what moves here
		if entry.piece.part and (entry.isBone or entry.joint) then
			seen = if entry.isBone then stands else (if entry.joint:IsA("Motor6D") then entry.joint.C1 else entry.joint.Attachment1.CFrame):Inverse() * stands
		elseif entry.piece.part then
			seen = stands
		else
			seen = entry.spot.Rotation:Inverse() * CFrame.Angles(0, turn, 0) * stands.Rotation
		end
		entry.seen, entry.back = seen, seen:Inverse()
		entry.size = if entry.piece.part then 1 / DATA.stud else sizes
	end

	local handle = { side = 0, up = 0, glide = 0.15, settings = {} } :: any
	for _, setting in pairs(DATA.settings) do
		handle.settings[setting[1]] = setting[2]
	end
	local words = table.create(#DATA.words, 0)
	local side, up, frame, still = 0, 0, 0, false
	local parts: { BasePart }, places: { CFrame } = {}, {}
	local reach, step = DATA.reach, DATA.step

	local function pose()
		table.clear(parts)
		table.clear(places)
		local s = clamp(side * 2, reach[1][1], reach[1][2]) * step
		local h = clamp(up * 2, reach[2][1], reach[2][2]) * step
		for _, entry in ipairs(moving) do
			local x, y, z, qw, qx, qy, qz = entry.piece.pose(frame, s, h, table.unpack(words))
			local size = entry.size
			local change = entry.seen * CFrame.new(x * size, y * size, z * size, qx, qy, qz, qw) * entry.back
			if entry.isBone then
				entry.thing.Transform = change
			elseif entry.joint then
				entry.joint.Transform = change
			elseif entry.pivot then
				entry.thing:PivotTo(entry.spot * change * entry.pivot)
			else
				table.insert(parts, entry.thing)
				table.insert(places, entry.spot * change)
			end
		end
		if #parts > 0 then
			workspace:BulkMoveTo(parts, places, Enum.BulkMoveMode.FireCFrameChanged)
		end
	end

	-- after the Animator, before physics; a piece the driver has is the driver's
	local function update(delta: number)
		frame += delta * DATA.fps
		local pull = if handle.glide > 0 then 1 - math.exp(-3 * delta / handle.glide) else 1
		local newSide, newUp, changed = side + (handle.side - side) * pull, up + (handle.up - up) * pull, false
		for i, word in ipairs(DATA.words) do
			local value = handle.settings[DATA.settings[word][1]]
			changed = changed or words[i] ~= value
			words[i] = value
		end
		still = still and not changed and math.abs(newSide - side) + math.abs(newUp - up) < 1e-5
		side, up = newSide, newUp
		if still and not DATA.moves and #parts == #moving then
			return -- loose parts that stay where they were put
		end
		still = true
		pose()
	end
	local beat = RunService.PreSimulation:Connect(update)
	handle.Update = update -- (the tests move the time themselves)
	local over = false
	local gone: RBXScriptConnection
	function handle.Stop()
		if over then
			return
		end
		over = true
		beat:Disconnect()
		gone:Disconnect()
		running[model] = nil
		for _, entry in ipairs(moving) do
			if entry.isBone then
				entry.thing.Transform = CFrame.identity
			elseif entry.joint then
				entry.joint.Transform = CFrame.identity
			elseif entry.pivot then
				entry.thing:PivotTo(entry.spot * entry.pivot)
			else
				entry.thing.CFrame = entry.spot
			end
		end
	end
	running[model] = handle.Stop
	gone = model.Destroying:Connect(handle.Stop)
	return handle
end

return LiveDriver
