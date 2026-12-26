-- The pieces of the finger hands as solids, cut from blocks after Spec.lua. Solids are kept in the place or plugin itself, so
-- nobody has to upload a mesh or own one. Run once, in a test Studio, after hands_spec.py:
--   place: python tests/studio_window/scratch.py x.rbxlx studio_plugin/hands/Spec.lua studio_plugin/hands/make.luau
--   Edit:  require(game.ServerStorage.T.make)(require(game.ServerStorage.T.Spec)).Parent = game.ServerStorage
--   then save the place, and: python studio_plugin/hands_take.py x.rbxlx        -> writes hands/Pieces.rbxmx, for build.py
local Geometry = game:GetService("GeometryService")

local BIG = 16 -- cut that much larger: Studio drops slivers, and the clipped edges are 0.02 studs

local function block(size: Vector3, at: CFrame): Part
	local part = Instance.new("Part")
	part.Size, part.CFrame, part.Anchored = size, at, true
	return part
end

local function cut(solid: any): PartOperation
	local low, high = Vector3.one * math.huge, Vector3.one * -math.huge
	for _, point in solid.points do
		low, high = low:Min(point * BIG), high:Max(point * BIG)
	end
	local size = high - low
	local base, long = block(size, CFrame.new((low + high) / 2)), size.Magnitude * 1.5
	local cutters = {}
	for _, side in solid.sides do
		local point, out = side[1] * BIG, side[2]
		local flat = math.max(math.abs(out.X), math.abs(out.Y), math.abs(out.Z)) > 0.99999 -- a side of the block already
		if not flat then
			local up = if math.abs(out.Y) > 0.9 then Vector3.xAxis else Vector3.yAxis
			table.insert(cutters, block(Vector3.one * long, CFrame.lookAt(point, point + out, up) * CFrame.new(0, 0, -long / 2)))
		end
	end
	return Geometry:SubtractAsync(base, cutters, { SplitApart = false })[1]
end

return function(spec: any): Folder
	local folder = Instance.new("Folder")
	folder.Name = "Pieces"
	for _, row in spec do
		local made: any = cut(row.solids[1])
		if row.solids[2] then
			made = Geometry:UnionAsync(made, { cut(row.solids[2]) }, { SplitApart = false })[1]
		end
		made.Name = row.name
		made.Size /= BIG
		made:SetAttribute("Holder", row.parent) -- the piece or arm it hangs on
		made:SetAttribute("Rest", row.rest) -- its joint in the arm, from the holder's joint (or the middle of the arm's end)
		made:SetAttribute("Joint", (made.CFrame.Rotation + made.CFrame.Position / BIG):Inverse()) -- its joint, in the piece
		made.CFrame = CFrame.identity
		made.UsePartColor, made.SmoothingAngle = true, 0
		made.Anchored, made.Massless = false, true
		made.CanCollide, made.CanTouch, made.CanQuery = false, false, false
		made.CollisionFidelity = Enum.CollisionFidelity.Box
		made.Parent = folder
	end
	return folder
end
