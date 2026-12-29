--!strict
-- Where the finger hands go on an arm that isn't a plain block, and how large they are: felt out with rays on the mesh
-- that shows the arm, a sculpted one welded to an unseen block or the arm itself. (Roblox opens a mesh only for its
-- owner; rays work on anyone's.) rig_kit/hands.py (fit) does the same in Blender: change both, or a clip made there
-- doesn't fit here. What is found is kept on the arm (Hands.add), and a game finds it there.

local CoreGui = game:GetService("CoreGui")

local Fit = {}

export type Seat = { at: Vector3, size: number, look: BasePart } -- at, size: against an arm two studs long

local RAYS = 64 -- round the arm, at each height
local SUNK = 0.10 -- how deep a finger starts in the arm
local SAME = 0.05 -- an arm that ends this close to a plain block's end counts as one
local THUMB_X, THUMB_IN = -0.272, 0.43 -- where a thumb is, and how far to its side one goes that is in the arm
local ROW_WIDE, ROW_OUT = 0.445, 0.45 -- how far the row of fingers goes to its sides, and to the knuckle side

-- x, y, z (in the hand's axes, from the end of a plain arm) and size.
-- lowest: where the arm's mesh begins; cut: the points round it at a height, in those axes; reach: how far it goes out
-- along x or y at a height, where the other one is at this place, nil beside it
function Fit.fit(lowest: number, cut: (number) -> { Vector2 }, reach: ("X" | "Y", number, number) -> number?): (number, number, number, number)
	local function wide(section: { Vector2 }): (Vector2, Vector2)
		local low, high = Vector2.one * math.huge, Vector2.one * -math.huge
		for _, point in ipairs(section) do
			low, high = low:Min(point), high:Max(point)
		end
		return low, high
	end
	local cuts, widest = {}, Vector2.zero
	for step = 0, 49 do
		local height = lowest + 0.001 + 0.02 * step
		local section = cut(height)
		if #section > 2 then
			local low, high = wide(section)
			table.insert(cuts, { height = height, wide = high - low })
			widest = widest:Max(high - low)
		end
	end
	if #cuts == 0 then
		return 0, 0, 0, 1
	end
	local ends = cuts[1].height -- a point or a loose bit below the wrist is not the end: that is where the arm has half its width
	for _, row in ipairs(cuts) do
		if row.wide.X >= widest.X / 2 and row.wide.Y >= widest.Y / 2 then
			ends = row.height
			break
		end
	end
	local wrist = cut(ends + SUNK) -- where the fingers stand in it
	if #wrist < 3 then
		return 0, 0, 0, 1
	end
	local low, high = wide(wrist)
	local middle, whole = (low.X + high.X) / 2, math.min(high.X - low.X, high.Y - low.Y)
	local x, y, size = middle, high.Y - whole / 2, whole
	-- whether a hand this large, this far to the palm, is all in the arm; and how far back it is
	local function fits(large: number, spot: number): number?
		local function all(along: "X" | "Y", place: number, way: number): number?
			local least = math.huge
			for up = 0, 9 do
				local height = ends + SUNK + up / 10 * large
				local one, other = reach(along, height, place - way), reach(along, height, place + way)
				if not one or not other then
					return nil
				end
				least = math.min(least, one, other)
			end
			return least
		end
		local thumb = all("Y", spot + THUMB_X * large, 0.14 * large)
		if not thumb then
			return nil
		end
		local back = math.min(high.Y - large / 2, thumb - THUMB_IN * large)
		local row = all("X", back, ROW_WIDE * large)
		return if row and row - ROW_OUT * large >= spot - 0.01 then back else nil
	end
	local done = false
	for step = 0, 20 do -- as large as goes in, then as little to the palm as goes
		for aside = 0, 10 do
			local large = whole * (1 - 0.02 * step)
			local spot = middle - 0.02 * aside * large
			local back = fits(large, spot)
			if back then
				x, y, size, done = spot, back, large, true
				break
			end
		end
		if done then
			break
		end
	end
	if math.max(math.abs(x), math.abs(y), math.abs(ends)) <= SAME and math.abs(size - 1) <= SAME * 2 then
		return 0, 0, 0, 1
	end
	return x, y, ends, size
end

-- What shows an arm: a mesh on it that is named after it, or else itself; on an unseen arm the largest mesh that lies on it.
function Fit.shown(arm: BasePart): BasePart
	local best, rank = arm, if arm.Transparency < 1 then 2 else 0
	local volume = 0
	for _, joint in ipairs((arm.Parent :: Instance):GetDescendants()) do
		if joint:IsA("WeldConstraint") or joint:IsA("JointInstance") then
			local part = if joint.Part0 == arm then joint.Part1 elseif joint.Part1 == arm then joint.Part0 else nil
			if part and part:IsA("MeshPart") and part.Transparency < 1 then
				local spot = arm.CFrame:PointToObjectSpace(part.Position) / arm.Size
				local named = string.find(string.lower(part.Name), string.lower(arm.Name), 1, true) ~= nil
				local own = if named then 3 elseif math.max(math.abs(spot.X), math.abs(spot.Y), math.abs(spot.Z)) < 0.5 then 1 else -1
				local large = part.Size.X * part.Size.Y * part.Size.Z
				if own > rank or own == rank and large > volume then
					best, rank, volume = part, own, large
				end
			end
		end
	end
	return best
end

-- An arm's seat, or nil on a plain block. Yields until the mesh's shape is there.
function Fit.seat(arm: BasePart): Seat?
	local part = Fit.shown(arm)
	if not part:IsA("MeshPart") then
		return nil
	end
	local unit, way = arm.Size.Y / 2, if string.sub(arm.Name, 1, 1) == "R" then 1 else -1
	local world = Instance.new("WorldModel") -- a world of its own, with only a copy of the mesh, at the arm's place
	world.Name, world.Archivable = "MasteryHandsFit", false
	local copy = part:Clone()
	copy:ClearAllChildren()
	copy.Anchored, copy.CanQuery, copy.CFrame = true, true, arm.CFrame:ToObjectSpace(part.CFrame)
	copy.CollisionFidelity = Enum.CollisionFidelity.PreciseConvexDecomposition
	copy.Parent = world
	world.Parent = CoreGui
	local lowest, middle = math.huge, copy.Position
	for index = 0, 7 do
		local corner = copy.CFrame * (copy.Size * Vector3.new(index % 2 - 0.5, index // 2 % 2 - 0.5, index // 4 - 0.5))
		lowest = math.min(lowest, corner.Y / unit + 1)
	end
	local far = copy.Size.Magnitude + middle.Magnitude
	-- (hand's axes to the arm's, and back)
	local function reach(along: "X" | "Y", height: number, place: number): number?
		local up = (height - 1) * unit
		local from = if along == "X" then Vector3.new(way * far, up, -place * unit) else Vector3.new(way * place * unit, up, -far)
		local hit = world:Raycast(from, if along == "X" then Vector3.xAxis * -2 * way * far else Vector3.zAxis * 2 * far)
		return if not hit then nil elseif along == "X" then hit.Position.X * way / unit else -hit.Position.Z / unit
	end
	local function at(height: number): { Vector2 }
		local points, from = {}, Vector3.new(middle.X, (height - 1) * unit, middle.Z)
		for index = 1, RAYS do
			local angle = index / RAYS * math.pi * 2
			local out = Vector3.new(math.cos(angle), 0, math.sin(angle)) * far
			local hit = world:Raycast(from + out, -out)
			if hit then
				table.insert(points, Vector2.new(hit.Position.X * way, -hit.Position.Z) / unit)
			end
		end
		return points
	end
	local ok, x, y, z, size = pcall(function(): (number, number, number, number)
		local ends = os.clock() + 2
		while #at((middle.Y / unit) + 1) == 0 and os.clock() < ends do
			task.wait()
		end
		return Fit.fit(lowest, at, reach)
	end)
	world:Destroy()
	if not ok then
		error(x, 0)
	end
	if part == arm and size == 1 and x == 0 and y == 0 and z == 0 then
		return nil
	end
	return { at = Vector3.new(x * way, z, -y), size = size, look = part }
end

-- Both arms' seats, for Hands.add. Yields.
function Fit.seats(model: Instance): { [string]: Seat }
	local found: { [string]: Seat } = {}
	for _, name in ipairs({ "Left Arm", "Right Arm" }) do
		local arm = model:FindFirstChild(name)
		if arm and arm:IsA("BasePart") then
			local seat = Fit.seat(arm)
			if seat then
				found[name] = seat
			end
		end
	end
	return found
end

return Fit
