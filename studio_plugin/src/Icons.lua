--!strict
-- The dock's icons: strokes in a 24 x 24 box, y down (UI.icon draws them). Roblox shapes where one fits: the R6 body, the
-- head with its stud. The Blender side has the same body and the same line shapes in rig_kit/dock_icons.py: change both.
type Point = { number }

local function arc(cx: number, cy: number, r: number, a0: number, a1: number): { Point }
	local n = math.max(3, math.floor(math.abs(a1 - a0) / 15))
	local out = {}
	for i = 0, n do
		local a = math.rad(a0 + (a1 - a0) * i / n)
		table.insert(out, { cx + r * math.cos(a), cy + r * math.sin(a) })
	end
	return out
end

-- A line with its corners rounded by r (less where a side is short).
local function rounded(pts: { Point }, r: number, closed: boolean?): { Point }
	local n = #pts
	local out: { Point } = {}
	for i, p in ipairs(pts) do
		if not closed and (i == 1 or i == n) then
			table.insert(out, p)
			continue
		end
		local x, y = p[1], p[2]
		local from, to = pts[(i - 2) % n + 1], pts[i % n + 1]
		local ax, ay, bx, by = from[1] - x, from[2] - y, to[1] - x, to[2] - y
		local la, lb = math.sqrt(ax * ax + ay * ay), math.sqrt(bx * bx + by * by)
		local d = math.min(r, la / 2, lb / 2)
		for step = 0, 4 do
			local t = step / 4
			local a, c = (1 - t) ^ 2 * d / la, t * t * d / lb
			table.insert(out, { x + ax * a + bx * c, y + ay * a + by * c })
		end
	end
	if closed then -- a little past the start, so the join closes
		table.insert(out, out[1])
		table.insert(out, out[2])
	end
	return out
end

local function box(x0: number, y0: number, x1: number, y1: number, r: number): { Point }
	return rounded({ { x0, y0 }, { x1, y0 }, { x1, y1 }, { x0, y1 } }, r, true)
end

-- Points along the sword (from its guard to the tip) and across it.
local function sword(pts: { Point }): { Point }
	local out = {}
	for _, p in ipairs(pts) do
		table.insert(out, { 9 + (p[1] + p[2]) * 0.7071, 15 - (p[1] - p[2]) * 0.7071 })
	end
	return out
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
