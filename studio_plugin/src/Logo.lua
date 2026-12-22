--!strict
-- The Mastery logo, drawn for the size it is shown at, so its edges are smooth (Draco, 2026-12-22: "it has like
-- pixels"): the dock stretched the toolbar's 32 px picture to twice its size. The same shapes as LOGO_LINES in
-- rig_kit/hud.py, from logo/mastery-icon.svg in its box of 100: change both.
local AssetService = game:GetService("AssetService")

local Logo = {}
local SMALL = "rbxassetid://126257493034151" -- logo/mastery-icon-32.png: where Studio can't draw one
local YELLOW = { 240, 201, 69 }
local LINES = {
	{ { 25, 60, 25, 23, 50, 43, 75, 23, 75, 60 }, { 203, 159, 34 }, 12 },
	{ { 25, 70, 25, 35, 50, 55, 75, 35, 75, 70 }, { 138, 108, 20 }, 12 },
	{ { 25, 78, 25, 47, 50, 67, 75, 47, 75, 78 }, YELLOW, 18 },
	{ { 25, 78, 25, 47, 50, 67, 75, 47, 75, 78 }, { 34, 27, 3 }, 12 },
}

-- size x size pixels, RGBA; each pixel is covered by as much as a line's edge passes over it.
function Logo.pixels(size: number): buffer
	local pixels, unit = buffer.create(size * size * 4), size / 100
	for row = 0, size - 1 do
		local y = (row + 0.5) / unit
		local outY = math.abs(y - 50) - 28
		for column = 0, size - 1 do
			local x = (column + 0.5) / unit
			local red, green, blue = YELLOW[1], YELLOW[2], YELLOW[3]
			for _, line in ipairs(LINES) do
				local points: { number }, color: { number }, half: number = line[1] :: any, line[2] :: any, (line[3] :: any) / 2
				local nearest = math.huge -- squared
				for i = 1, #points - 3, 2 do
					local x0, y0 = points[i], points[i + 1]
					local spanX, spanY = points[i + 2] - x0, points[i + 3] - y0
					local along = math.clamp(((x - x0) * spanX + (y - y0) * spanY) / (spanX * spanX + spanY * spanY), 0, 1)
					local awayX, awayY = x - x0 - along * spanX, y - y0 - along * spanY
					nearest = math.min(nearest, awayX * awayX + awayY * awayY)
				end
				local cover = math.clamp((half - math.sqrt(nearest)) * unit + 0.5, 0, 1)
				red += (color[1] - red) * cover
				green += (color[2] - green) * cover
				blue += (color[3] - blue) * cover
			end
			local outX = math.abs(x - 50) - 28 -- the tile: its corners rounded by 22
			local outside = math.sqrt(math.max(outX, 0) ^ 2 + math.max(outY, 0) ^ 2) + math.min(math.max(outX, outY), 0) - 22
			local at = (row * size + column) * 4
			buffer.writeu8(pixels, at, math.round(red))
			buffer.writeu8(pixels, at + 1, math.round(green))
			buffer.writeu8(pixels, at + 2, math.round(blue))
			buffer.writeu8(pixels, at + 3, math.round(math.clamp(0.5 - outside * unit, 0, 1) * 255))
		end
	end
	return pixels
end

-- Keep the label's picture at twice its size on screen (also sharp where Windows enlarges Studio). While the dock grows
-- or shrinks the last one is scaled; the new one comes when it stands still.
function Logo.draw(label: ImageLabel)
	label.Image = SMALL
	local drawn: { [number]: any }, count, asked = {}, 0, 0
	local function now()
		local size = math.min(math.round(label.AbsoluteSize.X) * 2, 1024)
		if size < 8 then
			return
		end
		local picture = drawn[size]
		if not picture then
			local ok, made = pcall(function()
				local image = (AssetService :: any):CreateEditableImage({ Size = Vector2.new(size, size) })
				image:WritePixelsBuffer(Vector2.zero, Vector2.new(size, size), Logo.pixels(size))
				return image
			end)
			if not ok or not made then
				return -- the picture it has stays
			end
			picture = made
		end
		(label :: any).ImageContent = (Content :: any).fromObject(picture)
		if not drawn[size] then
			if count >= 6 then -- sizes it was dragged through
				for _, old in pairs(drawn) do
					old:Destroy()
				end
				drawn, count = {}, 0
			end
			drawn[size], count = picture, count + 1
		end
	end
	label:GetPropertyChangedSignal("AbsoluteSize"):Connect(function()
		asked += 1
		local mine = asked
		task.delay(0.08, function()
			if mine == asked and label.Parent then
				now()
			end
		end)
	end)
	now()
end

return Logo
