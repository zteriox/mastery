--!strict
-- Two animations at once, as Roblox mixes them: which of the two moves what, and where each is at a time.
-- What Roblox does (measured, 2026-12-24): a weight goes up in a straight line over the fade; an animation that ends holds its last
-- pose while it goes down over the same fade; the higher priority takes its weight and the lower ones get what is left.

local Blend = {}

local LEAD, TAIL = 0.5, 0.4 -- seconds of the lower one alone, before and after
-- Core is the lowest, whatever its number says
local RANK = { "Core", "Idle", "Movement", "Action", "Action2", "Action3", "Action4" }

function Blend.rank(priority: Enum.AnimationPriority): number
	return table.find(RANK, priority.Name) or 0
end

-- under and over: how long they are. into: over takes under's place, or it plays once on top of it.
-- -> how long the whole is, where each of the two is at a time of it with its weight, and when over starts and ends
function Blend.plan(under: number, over: number, into: boolean, fade: number): (number, (number) -> { { number } }, number, number)
	under, over = math.max(under, 1e-3), math.max(over, 1e-3)
	local lead = math.max(LEAD, if into then math.min(under, 2) else 0)
	local ends = lead + (if into then math.max(over, fade + 0.5) else over)
	local length = if into then ends else ends + fade + TAIL
	return length, function(time: number)
		local since = time - lead
		local up = if fade > 0 then math.clamp(since / fade, 0, 1) elseif since >= 0 then 1 else 0
		if into then
			return { { time % under, 1 - up }, { math.max(since, 0) % over, up } }
		end
		local down = if fade > 0 then math.clamp((time - ends) / fade, 0, 1) elseif time >= ends then 1 else 0
		return { { time % under, 1 }, { math.clamp(since, 0, over), math.min(up, 1 - down) } }
	end, lead, ends
end

local function moves(sequence: KeyframeSequence): { [string]: boolean }
	local found = {}
	for _, descendant in ipairs(sequence:GetDescendants()) do
		if descendant:IsA("Pose") and descendant.Weight > 0 then
			found[descendant.Name] = true
		end
	end
	return found
end

-- What moves each part while both play: { { name, who = "under" | "over" | "both" | "none" } }, in the order of names.
function Blend.winners(under: KeyframeSequence, over: KeyframeSequence, into: boolean, names: { string }): { { name: string, who: string } }
	local low, high = moves(under), moves(over)
	local lowRank, highRank = Blend.rank(under.Priority), Blend.rank(over.Priority)
	local found = {}
	for _, name in ipairs(names) do
		local who = nil :: string?
		if into then
			who = if high[name] then "over" elseif low[name] then "none" else nil
		elseif low[name] and high[name] then
			who = if highRank > lowRank then "over" elseif highRank < lowRank then "under" else "both"
		elseif low[name] or high[name] then
			who = if high[name] then "over" else "under"
		end
		if who then
			table.insert(found, { name = name, who = who })
		end
	end
	return found
end

return Blend
