--!strict
-- The dock's icons: strokes in a 24 x 24 box, y down (UI.icon draws them). Roblox shapes where one fits: the R6 body, the
-- head with its stud. The Blender side has the same body and the same line shapes in rig_kit/dock_icons.py: change both.
type Point = { number }

local function arc(middleX: number, middleY: number, radius: number, startDeg: number, endDeg: number): { Point }
	local steps = math.max(3, math.floor(math.abs(endDeg - startDeg) / 15))
	local points = {}
	for i = 0, steps do
		local angle = math.rad(startDeg + (endDeg - startDeg) * i / steps)
		table.insert(points, { middleX + radius * math.cos(angle), middleY + radius * math.sin(angle) })
	end
	return points
end

-- A line with its corners rounded by r (less where a side is short).
local function rounded(points: { Point }, radius: number, closed: boolean?): { Point }
	local count = #points
	local line: { Point } = {}
	for i, point in ipairs(points) do
		if not closed and (i == 1 or i == count) then
			table.insert(line, point)
			continue
		end
		local x, y = point[1], point[2]
		local from, to = points[(i - 2) % count + 1], points[i % count + 1]
		local beforeX, beforeY, afterX, afterY = from[1] - x, from[2] - y, to[1] - x, to[2] - y
		local beforeLength, afterLength = math.sqrt(beforeX * beforeX + beforeY * beforeY), math.sqrt(afterX * afterX + afterY * afterY)
		local cut = math.min(radius, beforeLength / 2, afterLength / 2)
		for step = 0, 4 do
			local along = step / 4
			local startWeight, endWeight = (1 - along) ^ 2 * cut / beforeLength, along * along * cut / afterLength
			table.insert(line, { x + beforeX * startWeight + afterX * endWeight, y + beforeY * startWeight + afterY * endWeight })
		end
	end
	if closed then -- a little past the start, so the join closes
		table.insert(line, line[1])
		table.insert(line, line[2])
	end
	return line
end

local function box(x0: number, y0: number, x1: number, y1: number, radius: number): { Point }
	return rounded({ { x0, y0 }, { x1, y0 }, { x1, y1 }, { x0, y1 } }, radius, true)
end

-- Points along the sword (from its guard to the tip) and across it.
local function sword(points: { Point }): { Point }
	local placed = {}
	for _, point in ipairs(points) do
		table.insert(placed, { 9 + (point[1] + point[2]) * 0.7071, 15 - (point[1] - point[2]) * 0.7071 })
	end
	return placed
end
local pommel = sword({ { -6.9, 0 } })[1]

local Icons: { [string]: { any } } = {
	sync = {
		{ { 3.5, 7.5 }, { 20, 7.5 } },
		rounded({ { 16.5, 3.7 }, { 20.3, 7.5 }, { 16.5, 11.3 } }, 0.6),
		{ { 20.5, 16.5 }, { 4, 16.5 } },
		rounded({ { 7.5, 12.7 }, { 3.7, 16.5 }, { 7.5, 20.3 } }, 0.6),
	},
	play = { rounded({ { 6.5, 3.5 }, { 20, 12 }, { 6.5, 20.5 } }, 2, true) },
	save = {
		rounded({ { 3.5, 3.5 }, { 16.5, 3.5 }, { 20.5, 7.5 }, { 20.5, 20.5 }, { 3.5, 20.5 } }, 1.6, true),
		rounded({ { 8, 3.8 }, { 8, 8.5 }, { 15, 8.5 }, { 15, 3.8 } }, 1),
		rounded({ { 7, 20.2 }, { 7, 13.5 }, { 17, 13.5 }, { 17, 20.2 } }, 1),
	},
	sword = {
		rounded(sword({ { 0.3, -2 }, { 12.5, -2 }, { 16, 0 }, { 12.5, 2 }, { 0.3, 2 } }), 0.6),
		sword({ { 0, -5 }, { 0, 5 } }),
		sword({ { 0, 0 }, { -5.2, 0 } }),
		{ circle = { pommel[1], pommel[2], 1.5 } },
	},
	-- an R6 body: head, arms and torso and legs in one outline, the gap between the legs
	rig = {
		box(9.25, 1.5, 14.75, 6.5, 1.5),
		rounded({ { 4, 9 }, { 20, 9 }, { 20, 15.5 }, { 16, 15.5 }, { 16, 22 }, { 8, 22 }, { 8, 15.5 }, { 4, 15.5 } }, 1.2, true),
		{ { 12, 16 }, { 12, 22 } },
	},
	-- two bones on a joint
	joints = {
		{ circle = { 12, 12, 2.8 } },
		{ circle = { 4.6, 19.4, 2.1 } },
		{ circle = { 19.4, 4.6, 2.1 } },
		{ { 6.1, 17.9 }, { 10, 14 } },
		{ { 14, 10 }, { 17.9, 6.1 } },
		arc(12, 12, 8.6, 20, 70),
		arc(12, 12, 8.6, 200, 250),
	},
	-- a handle on the end of what it bends
	driver = {
		{ circle = { 17.5, 6.5, 3.2 } },
		{ { 4.5, 21.5 }, { 4.5, 15.5 }, { 4.8, 11.5 }, { 6, 8.6 }, { 8.2, 7.1 }, { 11, 6.6 }, { 14.3, 6.5 } },
		{ { 1.8, 21.5 }, { 7.2, 21.5 } },
	},
	-- a Roblox head: the stud on top, two eyes and the smile
	avatar = {
		box(3.5, 5.5, 20.5, 21.5, 4.5),
		rounded({ { 8, 5.5 }, { 8, 2.8 }, { 16, 2.8 }, { 16, 5.5 } }, 0.8),
		{ { 9, 10 }, { 9, 12.6 } },
		{ { 15, 10 }, { 15, 12.6 } },
		arc(12, 13, 4.2, 25, 155),
	},
	setup = {
		{ { 3, 7.5 }, { 6.4, 7.5 } },
		{ { 11.6, 7.5 }, { 21, 7.5 } },
		{ circle = { 9, 7.5, 2.6 } },
		{ { 3, 16.5 }, { 12.4, 16.5 } },
		{ { 17.6, 16.5 }, { 21, 16.5 } },
		{ circle = { 15, 16.5, 2.6 } },
	},
}

return Icons
