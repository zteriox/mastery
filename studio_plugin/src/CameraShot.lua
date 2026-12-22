--!strict
-- A camera move made in Blender, sent by Mastery (Camera > Send to Studio). From a LocalScript:
--
--     local shot = require(rig.CameraShots["Finisher camera"])
--     local playing = shot.play(character)          -- the character it is seen from, a part, or a CFrame
--     local playing = shot.play(character, track)   -- or in step with an AnimationTrack that is playing
--     playing.Ended:Wait()                          -- playing.Stop() ends it early
--
-- The player's camera goes back to how it was at the end.

local DATA: any = nil --@data

local RunService = game:GetService("RunService")
local Shot = {}

export type Playing = { Stop: () -> (), Ended: RBXScriptSignal }

-- Where the camera is at this moment, from the character's root part, and its field of view.
-- A key is { time, x, y, z, qx, qy, qz, qw, field of view, 1 for a cut }.
function Shot.at(seconds: number, data: any?): (CFrame, number)
	local keys = (data or DATA).keys
	local low, high = 1, #keys
	while high - low > 1 do
		local middle = (low + high) // 2
		if keys[middle][1] <= seconds then
			low = middle
		else
			high = middle
		end
	end
	local from, to = keys[low], keys[high]
	if seconds >= to[1] then
		from = to
	end
	local start = CFrame.new(from[2], from[3], from[4], from[5], from[6], from[7], from[8])
	if from == to or to[10] == 1 or seconds <= from[1] then
		return start, from[9]
	end
	local part = (seconds - from[1]) / (to[1] - from[1])
	return start:Lerp(CFrame.new(to[2], to[3], to[4], to[5], to[6], to[7], to[8]), part), from[9] + (to[9] - from[9]) * part
end

function Shot.length(): number
	return DATA.length
end

-- The CFrame it is seen from, now.
function Shot.origin(from: any, data: any?): CFrame
	if typeof(from) == "CFrame" then
		return from
	elseif from:IsA("BasePart") then
		return from.CFrame
	end
	local root = from:FindFirstChild((data or DATA).part) or from.PrimaryPart
	return if root and root:IsA("BasePart") then root.CFrame else from:GetPivot()
end

-- One at a time, whichever script they are in: a new one ends the one that is running, which gives the camera back first.
local NAME = "MasteryCameraShot"
function Shot.play(from: any, track: AnimationTrack?): Playing
	if shared[NAME] then
		shared[NAME]()
	end
	local camera = workspace.CurrentCamera :: Camera
	local before = { camera.CameraType, camera.CFrame, camera.FieldOfView, camera.FieldOfViewMode } :: { any }
	local ended = Instance.new("BindableEvent")
	local time, over = 0, false
	local origin = Shot.origin(from)
	local function stop()
		if over then
			return
		end
		over = true
		shared[NAME] = nil
		RunService:UnbindFromRenderStep(NAME)
		camera.CameraType, camera.CFrame, camera.FieldOfView, camera.FieldOfViewMode = table.unpack(before)
		task.defer(function() -- (it can be over at once: whoever started it has to be able to wait for it)
			ended:Fire()
		end)
	end
	local function step(delta: number)
		if track then
			if not track.IsPlaying then
				return stop()
			end
			time = track.TimePosition
		else
			time += delta
			if time > DATA.length then
				return stop()
			end
		end
		if typeof(from) ~= "CFrame" and (from :: Instance).Parent then -- a character that is gone: stays where it was
			origin = Shot.origin(from)
		end
		local seen, fov = Shot.at(time)
		camera.CFrame, camera.FieldOfView = origin * seen, fov
	end
	camera.CameraType, camera.FieldOfViewMode = Enum.CameraType.Scriptable, Enum.FieldOfViewMode.Vertical
	shared[NAME] = stop
	RunService:BindToRenderStep(NAME, Enum.RenderPriority.Camera.Value + 1, step)
	step(0)
	return { Stop = stop, Ended = ended.Event }
end

return Shot
