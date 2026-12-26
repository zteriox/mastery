--!strict
-- Poses for the finger hands: how every joint stands for a ready pose, a hand this far closed, one finger, and back again
-- from joints to that. The same sums as the drivers of Mastery's hands in Blender (rig_kit/hands.py), whose numbers are
-- in HandsNumbers. A joint's stand is its Motor6D's Transform: nothing at all is a hand in its arm.

local Numbers = require((script.Parent :: any).HandsNumbers) :: any

export type Hand = { [string]: { number } } -- degrees from relaxed. A finger: close, sideways, bend. The thumb: in, across, its tip

local HandsPose = {}

HandsPose.FINGERS = { "Index", "Middle", "Ring", "Pinky" }
HandsPose.THUMB = "Thumb"
HandsPose.POSES = { "Open", "Relaxed", "Fist", "Point", "Grip", "Peace" }

local ALL = { "Index", "Middle", "Ring", "Pinky", "Thumb" }
local LEAST, ASIDE = -25, 30 -- how far a finger opens, and goes sideways
local SPREAD = 0 -- all the fingers' shares together, to tell a hand's spread from them
local thumbLow, thumbHigh = { 0, 0, 0 }, { 0, 0, 0 } -- as far as the ready poses take it: past that it goes through the fingers
for _, finger in ipairs(HandsPose.FINGERS) do
	SPREAD += Numbers.closes[finger][3] ^ 2
end
for _, pose in pairs(Numbers.poses) do
	for index, value in ipairs(pose.Thumb) do
		thumbLow[index], thumbHigh[index] = math.min(thumbLow[index], value), math.max(thumbHigh[index], value)
	end
end

local function copy(hand: Hand): Hand
	local new = {}
	for finger, values in pairs(hand) do
		new[finger] = table.clone(values)
	end
	return new
end

local function shifted(at: CFrame, by: number): CFrame
	return at.Rotation + at.Position * by
end

function HandsPose.ready(name: string): Hand
	return copy(Numbers.poses[name])
end

-- { joint name = how it stands } for one hand. size: its arm's, against a two studs long one.
function HandsPose.joints(hand: Hand, side: string, size: number): { [string]: CFrame }
	local way, found = if side == "Right" then 1 else -1, {}
	local function put(finger: string, number: number, stand: CFrame)
		local name = side .. "Hand" .. finger .. number
		found[name] = shifted(Numbers.inside[name], size):Inverse() * stand
	end
	for _, finger in ipairs(HandsPose.FINGERS) do
		local close, sideways, bend = table.unpack(hand[finger])
		local closes = Numbers.closes[finger]
		close = math.rad(math.clamp(close, LEAST, closes[1]))
		put(finger, 1, CFrame.Angles(0, 0, math.rad(math.clamp(sideways, -ASIDE, ASIDE)) * -way) * CFrame.Angles(math.rad(math.clamp(bend, Numbers.back, Numbers.forward)), 0, 0))
		put(finger, 2, CFrame.Angles(close, 0, 0))
		put(finger, 3, CFrame.Angles(close * closes[2], 0, 0))
	end
	local over, across, tip = table.unpack(hand.Thumb)
	put("Thumb", 1, CFrame.Angles(0, 0, math.rad(across) * way) * CFrame.Angles(math.rad(over), 0, 0))
	put("Thumb", 2, CFrame.Angles(math.rad(tip), 0, 0))
	return found
end

-- The hand these joints make, and whether it is out of its arm. A pose made by hand comes as near as the bands get.
function HandsPose.read(stands: { [string]: CFrame }, side: string, size: number): (Hand, boolean)
	local way, hand, out = if side == "Right" then 1 else -1, {} :: Hand, false
	local function turned(finger: string, number: number): (number, number)
		local name = side .. "Hand" .. finger .. number
		local stand = stands[name] or CFrame.new()
		out = out or not stand:FuzzyEq(CFrame.new(), 1e-3)
		local x, _, z = (shifted(Numbers.inside[name], size) * stand):ToEulerAngles(Enum.RotationOrder.ZYX)
		return math.deg(x), math.deg(z)
	end
	for _, finger in ipairs(HandsPose.FINGERS) do
		local bend, sideways = turned(finger, 1)
		hand[finger] = { (turned(finger, 2)), sideways * -way, bend }
	end
	local over, across = turned("Thumb", 1)
	hand.Thumb = { over, across * way, (turned("Thumb", 2)) }
	return if out then hand else HandsPose.ready("Relaxed"), out
end

-- Fingers bent back are less than 0, a thumb over the fingers is more than 1.
local function closing(hand: Hand, finger: string?): number
	if finger == HandsPose.THUMB then
		return hand.Thumb[2] / Numbers.thumbCloses[2]
	elseif finger then
		return hand[finger][1] / Numbers.closes[finger][1]
	end
	local least = 1
	for _, each in ipairs(HandsPose.FINGERS) do
		local close = hand[each][1]
		least = math.min(least, if close > Numbers.closes[each][1] - 0.1 then 1 else close / Numbers.full) -- (as far as it goes: closed)
	end
	return least
end

-- How closed, 0 to 1: the least of its fingers', or one's.
function HandsPose.closed(hand: Hand, finger: string?): number
	return math.clamp(closing(hand, finger), 0, 1)
end

-- The same hand (or one of its fingers), closed this far. What the fingers do beside each other stays.
function HandsPose.close(hand: Hand, to: number, finger: string?): Hand
	local new, by = copy(hand), to - closing(hand, finger)
	for _, each in ipairs(if finger then { finger } else ALL) do
		local values = new[each]
		if each == HandsPose.THUMB then
			for index, value in ipairs(values) do
				local low, high = thumbLow[index], thumbHigh[index]
				local past = value < low or value > high -- (put further by hand: it stays so)
				values[index] = value + Numbers.thumbCloses[index] * by
				values[index] = if past then values[index] else math.clamp(values[index], low, high)
			end
		elseif finger then
			values[1] = to * Numbers.closes[each][1]
		else
			values[1] = math.clamp(values[1] + Numbers.full * by, LEAST, Numbers.closes[each][1])
		end
	end
	return new
end

-- The same hand (or one of its fingers) turned this much more, as pulling a band does. close: of a fist; spread: degrees
-- sideways; bend: degrees where a finger joins the arm, or the thumb's tip.
function HandsPose.turn(hand: Hand, way: string, by: number, finger: string?): Hand
	if way == "close" then
		local now = closing(hand, finger)
		return HandsPose.close(hand, math.clamp(now + by, math.min(now, LEAST / Numbers.full), math.max(now, 1)), finger)
	elseif way == "spread" then
		return HandsPose.fan(hand, math.clamp(HandsPose.spread(hand, finger) + by, -ASIDE, ASIDE), finger)
	end
	local new = copy(hand)
	for _, each in ipairs(if finger then { finger } else HandsPose.FINGERS) do
		local low, high = if each == HandsPose.THUMB then -60 else Numbers.back, if each == HandsPose.THUMB then 90 else Numbers.forward
		new[each][3] = math.clamp(new[each][3] + by, low, high)
	end
	return new
end

-- How far the whole hand is bent where it joins the arm: what its fingers have in common.
function HandsPose.bent(hand: Hand): number
	local least, most = math.huge, -math.huge
	for _, each in ipairs(HandsPose.FINGERS) do
		least, most = math.min(least, hand[each][3]), math.max(most, hand[each][3])
	end
	return if least > 0 then least elseif most < 0 then most else 0
end

-- How spread in degrees, or how far sideways one finger is, or the thumb out from the hand.
function HandsPose.spread(hand: Hand, finger: string?): number
	if finger == HandsPose.THUMB then
		return -hand.Thumb[1]
	elseif finger then
		return hand[finger][2]
	end
	local sum = 0
	for _, each in ipairs(HandsPose.FINGERS) do
		sum += hand[each][2] * Numbers.closes[each][3]
	end
	return sum / SPREAD
end

function HandsPose.fan(hand: Hand, to: number, finger: string?): Hand
	local new, by = copy(hand), to - HandsPose.spread(hand, finger)
	if finger == HandsPose.THUMB then
		new.Thumb[1] = -to
	elseif finger then
		new[finger][2] = to
	else
		for _, each in ipairs(HandsPose.FINGERS) do
			new[each][2] = math.clamp(new[each][2] + Numbers.closes[each][3] * by, -ASIDE, ASIDE)
		end
	end
	return new
end

return HandsPose
