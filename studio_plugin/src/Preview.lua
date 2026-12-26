--!strict
-- Plays a KeyframeSequence, or several together, on a rig in edit mode: registers each as a temporary clip, loads it on
-- the rig's Animator and puts the Animator at a time of our own every frame, so speed, reverse, loop and scrubbing all
-- work the same way. Stopping puts every joint back at rest.

local RunService = game:GetService("RunService")
local ClipProvider = game:GetService("AnimationClipProvider")

local Preview = {}
Preview.__index = Preview

-- a time -> for every animation, the time it is at and its weight
export type Places = (number) -> { { number } }

function Preview.new()
	local self = setmetatable({}, Preview)
	self.model = nil :: Model?
	self.animator = nil :: Animator?
	self.track = nil :: AnimationTrack? -- the first of them
	self.tracks = {} :: { AnimationTrack }
	self.lengths = {} :: { number }
	self.places = nil :: Places? -- where each one is and how much it weighs; nil: a single animation
	self.length = 0
	self.time = 0
	self.playing = false
	self.back = false -- playing in reverse
	self.speed = 1
	self.loop = true
	self.onTick = nil :: ((number, number, boolean, boolean) -> ())?
	self._beat = nil :: RBXScriptConnection?
	return self
end

local function animatorOf(model: Model): Animator?
	local host: Instance? = model:FindFirstChildOfClass("Humanoid") or model:FindFirstChildOfClass("AnimationController")
	if not host then
		local controller = Instance.new("AnimationController")
		controller.Name = "AnimationController"
		controller.Parent = model
		host = controller
	end
	local animator = (host :: Instance):FindFirstChildOfClass("Animator")
	if not animator then
		animator = Instance.new("Animator")
		;(animator :: Animator).Parent = host
	end
	return animator
end

local function restJoints(model: Model?)
	if not model then
		return
	end
	for _, descendant in ipairs(model:GetDescendants()) do
		if descendant:IsA("Motor6D") or descendant:IsA("Bone") or descendant:IsA("AnimationConstraint") then
			(descendant :: any).Transform = CFrame.identity
		end
	end
end

function Preview:_tick()
	if self.onTick then
		self.onTick(self.time, self.length, self.playing, self.back)
	end
end

-- Pose the rig at self.time. The tracks themselves never run (speed 0): a track that steps past its end is stopped for
-- good by Roblox, which long frames in a Studio left in the background do.
function Preview:_show()
	local animator = self.animator
	if not self.track or not animator then
		return
	end
	local places = if self.places then self.places(self.time) else nil
	for index, track in ipairs(self.tracks) do
		local time, weight = self.time, 1
		if places then
			time, weight = places[index][1], places[index][2]
		end
		if weight <= 0 then
			if track.IsPlaying then
				track:Stop(0)
			end
			continue
		end
		if not track.IsPlaying then
			track:Play(0, weight, 0)
		elseif places then
			track:AdjustWeight(weight, 0)
		end
		track.TimePosition = math.clamp(time, 0, math.max(0, self.lengths[index] - 1e-3))
	end
	animator:StepAnimations(0)
end

function Preview.lengthOf(sequence: KeyframeSequence): number
	local length = 0
	for _, keyframe in ipairs(sequence:GetKeyframes()) do
		length = math.max(length, (keyframe :: Keyframe).Time)
	end
	return length
end

-- Load kfs on model and start playing (keeps the time and play / pause when `keepTime` and the rig is the same).
function Preview:load(model: Model, sequence: KeyframeSequence, keepTime: boolean?)
	self:_load(model, { sequence }, nil, Preview.lengthOf(sequence), keepTime)
end

-- Several at once, as Roblox mixes them: places says where each one is at a time of the whole.
function Preview:loadTogether(model: Model, sequences: { KeyframeSequence }, places: Places, length: number, keepTime: boolean?)
	self:_load(model, sequences, places, length, keepTime)
end

function Preview:_load(model: Model, sequences: { KeyframeSequence }, places: Places?, length: number, keepTime: boolean?)
	local keep = keepTime and self.track and self.model == model
	local startAt = if keep then self.time else 0
	local playing = if keep then self.playing else true
	local back = if keep then self.back else false
	self:stop()
	self.model = model
	self.animator = animatorOf(model)
	for _, sequence in ipairs(sequences) do
		local anim = Instance.new("Animation")
		anim.AnimationId = ClipProvider:RegisterAnimationClip(sequence)
		local track = (self.animator :: Animator):LoadAnimation(anim)
		track.Looped = true
		table.insert(self.tracks, track)
		table.insert(self.lengths, Preview.lengthOf(sequence))
	end
	self.track, self.places = self.tracks[1], places
	self.length = length
	self.time = math.min(startAt, length)
	self.playing, self.back = playing, back
	self:_show()
	self._beat = RunService.Heartbeat:Connect(function(delta)
		self:_step(delta)
	end)
end

function Preview:_step(delta: number)
	if self.playing then
		local time = self.time + delta * self.speed * (if self.back then -1 else 1)
		if self.length <= 0 then
			time = 0
		elseif time < 0 or time >= self.length then
			if self.loop then
				time %= self.length
			else
				time = math.clamp(time, 0, self.length)
				self.playing = false
			end
		end
		self.time = time
	end
	self:_show()
	self:_tick()
end

-- The play button, or the reverse one: pauses if it is already playing that way.
function Preview:press(back: boolean)
	if not self.track then
		return
	end
	if self.playing and self.back == back then
		self.playing = false
	else
		if back and self.time <= 1e-3 then
			self.time = self.length
		elseif not back and self.time >= self.length - 1e-3 then
			self.time = 0
		end
		self.back, self.playing = back, true
	end
	self:_tick()
end

function Preview:replay()
	if self.track then
		self.time, self.back, self.playing = 0, false, true
		self:_show()
		self:_tick()
	end
end

-- Go to a time and hold there.
function Preview:seek(time: number)
	if self.track then
		self.playing = false
		self.time = math.clamp(time, 0, self.length)
		self:_show()
		self:_tick()
	end
end

-- Put the rig at each of these times, call read there, and leave it where it was.
function Preview:visit(times: { number }, read: (number) -> ())
	local timeBefore = self.time
	for _, time in ipairs(times) do
		self.time = time
		self:_show()
		read(time)
	end
	self.time = timeBefore
	self:_show()
end

-- Wait until Roblox has read what was loaded: until then it poses nothing.
function Preview:wait(): boolean
	local since = os.clock()
	for _, track in ipairs(self.tracks) do
		while track.Length == 0 and os.clock() - since < 3 do
			task.wait()
			if not table.find(self.tracks, track) then
				return false -- something else was loaded meanwhile
			end
		end
	end
	return self.track ~= nil
end

-- The loaded animation as one key per frame, read off the rig itself, so easing comes out as Roblox plays it.
-- names: the channels to read. -> Blender's animation JSON
function Preview:bake(rig: any, names: { [string]: boolean }, fps: number): any
	local frames, times = {}, {}
	for frame = 0, math.max(1, math.round(self.length * fps)) do
		table.insert(times, math.min(frame / fps, self.length))
	end
	self:visit(times, function(time)
		local state = {}
		for name in pairs(names) do
			local node = rig.byName[name]
			local joint = node and (if node.isBone then node.inst else node.joint)
			if joint then
				state[name] = { components = { (joint :: any).Transform:GetComponents() }, easingStyle = "Linear",
					easingDirection = "Out" }
			end
		end
		table.insert(frames, { t = time, kf = state })
	end)
	return { t = self.length, kfs = frames, is_deform_rig = rig.isDeform, is_deform_bone_rig = rig.isDeform }
end

function Preview:stop()
	if self._beat then
		self._beat:Disconnect()
		self._beat = nil
	end
	for _, track in ipairs(self.tracks) do
		track:Stop(0)
		track:Destroy()
	end
	self.track, self.tracks, self.lengths, self.places = nil, {}, {}, nil
	if self.animator then
		pcall(function()
			(self.animator :: Animator):StepAnimations(0)
		end)
	end
	restJoints(self.model)
	self.playing = false
	self.time = 0
	self:_tick()
end

return Preview
