--!strict
-- Plays a KeyframeSequence on a rig in edit mode: registers it as a temporary clip, loads it on the rig's
-- Animator and puts the Animator at a time of our own every frame, so speed, reverse, loop and scrubbing all work
-- the same way. Stopping puts every joint back at rest.

local RunService = game:GetService("RunService")
local ClipProvider = game:GetService("AnimationClipProvider")

local Preview = {}
Preview.__index = Preview

function Preview.new()
	local self = setmetatable({}, Preview)
	self.model = nil :: Model?
	self.animator = nil :: Animator?
	self.track = nil :: AnimationTrack?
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
		local ac = Instance.new("AnimationController")
		ac.Name = "AnimationController"
		ac.Parent = model
		host = ac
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
	for _, d in ipairs(model:GetDescendants()) do
		if d:IsA("Motor6D") or d:IsA("Bone") or d:IsA("AnimationConstraint") then
			(d :: any).Transform = CFrame.identity
		end
	end
end

function Preview:_tick()
	if self.onTick then
		self.onTick(self.time, self.length, self.playing, self.back)
	end
end

-- Pose the rig at self.time. The track itself never runs (speed 0): a track that steps past its end is stopped for
-- good by Roblox, which long frames in a Studio left in the background do.
function Preview:_show()
	local track, animator = self.track, self.animator
	if not track or not animator then
		return
	end
	if not track.IsPlaying then
		track:Play(0, 1, 0)
	end
	track.TimePosition = math.clamp(self.time, 0, math.max(0, self.length - 1e-3))
	animator:StepAnimations(0)
end

-- Load kfs on model and start playing (keeps the time and play / pause when `keepTime` and the rig is the same).
function Preview:load(model: Model, kfs: KeyframeSequence, keepTime: boolean?)
	local keep = keepTime and self.track and self.model == model
	local at = if keep then self.time else 0
	local playing = if keep then self.playing else true
	local back = if keep then self.back else false
	self:stop()
	self.model = model
	self.animator = animatorOf(model)
	local anim = Instance.new("Animation")
	anim.AnimationId = ClipProvider:RegisterAnimationClip(kfs)
	local track = (self.animator :: Animator):LoadAnimation(anim)
	track.Looped = true
	self.track = track
	local len = 0
	for _, kf in ipairs(kfs:GetKeyframes()) do
		len = math.max(len, (kf :: Keyframe).Time)
	end
	self.length = len
	self.time = math.min(at, len)
	self.playing, self.back = playing, back
	self:_show()
	self._beat = RunService.Heartbeat:Connect(function(dt)
		self:_step(dt)
	end)
end

function Preview:_step(dt: number)
	if self.playing then
		local t = self.time + dt * self.speed * (if self.back then -1 else 1)
		if self.length <= 0 then
			t = 0
		elseif t < 0 or t >= self.length then
			if self.loop then
				t %= self.length
			else
				t = math.clamp(t, 0, self.length)
				self.playing = false
			end
		end
		self.time = t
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
function Preview:seek(t: number)
	if self.track then
		self.playing = false
		self.time = math.clamp(t, 0, self.length)
		self:_show()
		self:_tick()
	end
end

-- The loaded animation as one key per frame, read off the rig itself, so easing comes out as Roblox plays it.
-- names: the channels to read. -> Blender's animation JSON
function Preview:bake(rig: any, names: { [string]: boolean }, fps: number): any
	local was = self.time
	local frames = {}
	local n = math.max(1, math.round(self.length * fps))
	for i = 0, n do
		self.time = math.min(i / fps, self.length)
		self:_show()
		local state = {}
		for name in pairs(names) do
			local node = rig.byName[name]
			local joint = node and (if node.isBone then node.inst else node.joint)
			if joint then
				state[name] = { components = { (joint :: any).Transform:GetComponents() }, easingStyle = "Linear",
					easingDirection = "Out" }
			end
		end
		table.insert(frames, { t = self.time, kf = state })
	end
	self.time = was
	self:_show()
	return { t = self.length, kfs = frames, is_deform_rig = rig.isDeform, is_deform_bone_rig = rig.isDeform }
end

function Preview:stop()
	if self._beat then
		self._beat:Disconnect()
		self._beat = nil
	end
	if self.track then
		self.track:Stop(0)
		self.track:Destroy()
		self.track = nil
	end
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
