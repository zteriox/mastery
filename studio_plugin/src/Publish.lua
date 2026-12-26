--!strict
-- Every saved animation of a rig to Roblox at once, and the same animation again under the ID it has: the scripts of the
-- game go on working. The IDs are on the clips and, by name, in a script on the rig, AnimationIds, which a game can
-- require: local ids = require(rig.AnimationIds)   animation.AnimationId = ids.Slash
-- A clip that was deleted and saved again under its name gets its ID back from there.

local Publish = {}

Publish.MODULE = "AnimationIds"
local ID, SENT = "MasteryId", "MasterySent"
Publish.MARKS = { ID, SENT }

export type Entry = { clip: KeyframeSequence, name: string, id: string?, how: string, print: string } -- how: "new", "changed" or "same"

------------------------------------------------------------------------------------------------ the list on the rig
function Publish.write(ids: { [string]: string }): string
	local names = {}
	for name in pairs(ids) do
		table.insert(names, name)
	end
	table.sort(names)
	local lines = { "-- The animations of this rig on Roblox. Mastery writes this list when it publishes.", "return {" }
	for _, name in ipairs(names) do
		table.insert(lines, string.format("\t[%q] = \"rbxassetid://%s\",", name, ids[name]))
	end
	table.insert(lines, "}\n")
	return table.concat(lines, "\n")
end

function Publish.read(source: string): { [string]: string }
	local ids = {}
	for name, id in string.gmatch(source, '%["(.-)"%] = "rbxassetid://(%d+)",\n') do
		ids[(string.gsub(name, "\\(.)", "%1"))] = id
	end
	return ids
end

function Publish.ids(model: Instance): { [string]: string }
	local module = model:FindFirstChild(Publish.MODULE)
	return if module and module:IsA("ModuleScript") then Publish.read((module :: any).Source) else {}
end

local function keep(model: Instance, ids: { [string]: string })
	local module = model:FindFirstChild(Publish.MODULE)
	if not module then
		module = Instance.new("ModuleScript")
		;(module :: Instance).Name = Publish.MODULE
		;(module :: Instance).Parent = model
	end
	(module :: any).Source = Publish.write(ids)
end

------------------------------------------------------------------------------------------------ what there is to do
-- A clip in a few letters: the same as long as it plays the same.
local function printOf(clip: KeyframeSequence): string
	local lines = { tostring(clip.Loop), clip.Priority.Name }
	local keyframes = clip:GetKeyframes()
	table.sort(keyframes, function(one, other)
		return (one :: Keyframe).Time < (other :: Keyframe).Time
	end)
	for _, keyframe in ipairs(keyframes) do
		local own = {}
		for _, inst in ipairs(keyframe:GetDescendants()) do
			if inst:IsA("Pose") then
				local numbers = {}
				for index, number in ipairs({ inst.CFrame:GetComponents() }) do
					numbers[index] = string.format("%.4f", number + 0)
				end
				table.insert(own, table.concat({ inst.Name, inst.Weight, inst.EasingStyle.Name, inst.EasingDirection.Name, table.concat(numbers, ",") }, " "))
			elseif inst:IsA("NumberPose") then
				table.insert(own, inst.Name .. " " .. string.format("%.4f", inst.Value))
			elseif inst:IsA("KeyframeMarker") then
				table.insert(own, "!" .. inst.Name .. " " .. inst.Value)
			end
		end
		table.sort(own)
		table.insert(lines, string.format("%.4f", (keyframe :: Keyframe).Time) .. table.concat(own, "\n"))
	end
	local text = table.concat(lines, "\n")
	local one, two = 5381, 52711
	for from = 1, #text, 4096 do
		for _, byte in ipairs({ string.byte(text, from, from + 4095) }) do
			one, two = (one * 33 + byte) % 4294967296, (two * 65599 + byte) % 4294967296
		end
	end
	return string.format("%08x%08x", one, two)
end

function Publish.plan(model: Instance, clips: { KeyframeSequence }): { Entry }
	local ids = Publish.ids(model)
	local taken: { [string]: KeyframeSequence } = {} -- a copied clip has its first one's ID on it; that one keeps it
	for _, clip in ipairs(clips) do
		local id = clip:GetAttribute(ID)
		if type(id) == "string" and (not taken[id] or (ids[clip.Name] == id and ids[taken[id].Name] ~= id)) then
			taken[id] = clip
		end
	end
	local entries: { Entry } = {}
	for _, clip in ipairs(clips) do
		local id = clip:GetAttribute(ID)
		if type(id) ~= "string" or taken[id] ~= clip then
			id = ids[clip.Name]
			if id and taken[id] then
				id = nil
			elseif id then
				taken[id] = clip
			end
		end
		local print = printOf(clip)
		table.insert(entries, { clip = clip, name = clip.Name, id = id :: string?, print = print,
			how = if not id then "new" elseif clip:GetAttribute(ID) == id and clip:GetAttribute(SENT) == print then "same" else "changed" })
	end
	return entries
end

-- A clip that was renamed is under its new name in the list too; the old one stays, as a script may still ask for it.
-- -> whether anything was missing
function Publish.list(model: Instance, entries: { Entry }): boolean
	local ids, missing = Publish.ids(model), false
	for _, entry in ipairs(entries) do
		if entry.id and entry.how == "same" and ids[entry.name] ~= entry.id then
			ids[entry.name], missing = entry.id, true
		end
	end
	if missing then
		keep(model, ids)
	end
	return missing
end

------------------------------------------------------------------------------------------------ sending
export type Send = (KeyframeSequence, { [string]: any }) -> string -- to Roblox; returns where it is, or an error { Code, ... }

-- Roblox's own: AssetService:CreatePlatformContentAsync. nil in a Studio without it.
function Publish.roblox(): Send?
	local service = game:GetService("AssetService") :: any
	local has, method = pcall(function()
		return service.CreatePlatformContentAsync
	end)
	if not has or type(method) ~= "function" then
		return nil
	end
	return function(clip, options)
		return service:CreatePlatformContentAsync(clip, Enum.AssetType.Animation, options).Uri
	end
end

-- Whose they are: an animation only plays in the games of whoever has it, so a group's game needs the group's.
function Publish.owner(): ({ [string]: any }, string)
	if game.CreatorType == Enum.CreatorType.Group and game.CreatorId > 0 then
		local ok, info = pcall(function()
			return game:GetService("GroupService"):GetGroupInfoAsync(game.CreatorId)
		end)
		return { CreatorType = Enum.AssetCreatorType.Group, CreatorId = game.CreatorId }, if ok then info.Name else "group " .. game.CreatorId
	end
	return {}, "your account"
end

-- Errors after which none of the others would go through either.
local STOPS = { NotAllowed = true, UnsupportedContext = true }

function Publish.why(err: any): string
	if type(err) ~= "table" then
		return (string.gsub(tostring(err), "^.-:%d+: ", ""))
	end
	if err.Code == "NotAllowed" then
		return if err.Reason == "SettingOff" then "Studio doesn't let plugins upload yet. Turn on Allow Local Plugins To Create Assets in File › Studio Settings, then press it again."
			elseif err.Reason == "Prompted" then "Studio asks whether Mastery may upload. Press Allow there, then press this again."
			else "Studio doesn't let Mastery upload. Allow it in Manage Plugins, then press it again."
	elseif err.Code == "UnsupportedContext" then
		return "Studio can only upload while the game isn't running."
	elseif err.Code == "PermissionDenied" then
		return "it isn't yours to change. Forget the IDs gives this rig's clips new ones"
	elseif err.Code == "ContentRejected" then
		return "Roblox didn't accept it"
	end
	return tostring(err.Message or err.Code)
end

-- Send every entry that isn't the same as last time. wait and show are for the caller: a pause, and a line of progress.
-- -> how many are new, how many were changed, and { name = why } of those that didn't go
function Publish.run(model: Instance, entries: { Entry }, send: Send, owner: { [string]: any }, wait: (number) -> (), show: (string) -> ()): (number, number, { { string } })
	local made, changed, failed = 0, 0, {}
	local todo = {}
	for _, entry in ipairs(entries) do
		if entry.how ~= "same" then
			table.insert(todo, entry)
		end
	end
	for number, entry in ipairs(todo) do
		show(string.format("Publishing %s… %d of %d", entry.name, number, #todo))
		local copy = entry.clip:Clone()
		for _, mark in ipairs(Publish.MARKS) do
			copy:SetAttribute(mark, nil)
		end
		local options: { [string]: any } = {}
		if entry.id then
			options.UpdateTarget = "rbxassetid://" .. entry.id
		else
			options.Name = entry.name
			options.Description = "Made with Mastery"
			for key, value in pairs(owner) do
				options[key] = value
			end
		end
		local ok, result
		for try = 1, 4 do
			ok, result = pcall(send, copy, options)
			local err: any = result
			if ok or type(err) ~= "table" or try == 4 then
				break
			elseif err.Code == "RateLimited" then
				local rest = math.clamp(tonumber(err.RetryAfter) or 20, 1, 90)
				show(string.format("Roblox wants a pause of %d s; %d of %d are there.", math.ceil(rest), number - 1, #todo))
				wait(rest)
			elseif err.Code == "UploadFailed" and err.Retryable == true then -- (without that it may be there after all)
				wait(2)
			else
				break
			end
		end
		local id = ok and string.match(tostring(result), "(%d+)")
		if id then
			if entry.id then
				changed += 1
			else
				made += 1
			end
			-- at once, one by one: whatever happens to the next, this ID isn't lost
			entry.clip:SetAttribute(ID, id)
			entry.clip:SetAttribute(SENT, entry.print)
			entry.id, entry.how = id, "same"
			local ids = Publish.ids(model)
			ids[entry.name] = id
			keep(model, ids)
		else
			table.insert(failed, { entry.name, if ok then "Roblox gave no ID for it" else Publish.why(result) })
			if not ok and type(result) == "table" and STOPS[(result :: any).Code] then
				break
			end
		end
	end
	return made, changed, failed
end

-- New IDs next time, for a rig that came from someone else.
function Publish.forget(model: Instance, clips: { KeyframeSequence })
	for _, clip in ipairs(clips) do
		for _, mark in ipairs(Publish.MARKS) do
			clip:SetAttribute(mark, nil)
		end
	end
	local module = model:FindFirstChild(Publish.MODULE)
	if module then
		module.Parent = nil
	end
end

return Publish
