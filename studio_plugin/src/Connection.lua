--!strict
-- Talks to Mastery's Roblox server in Blender (same protocol as RBXMonkey's add-on):
--   HTTP  http://localhost:<port>        list_armatures, export_animation, animation_status, import_animation,
--                                        get_bone_rest, and Mastery's own: import_rig (a rig as .rbxm bytes),
--                                        rigkit_outbox (what Blender wants done here), rigkit_said (the answer)
--   WS    ws://localhost:<port+1>/live_sync   hello -> animation_changed -> sync_request -> sync_payload
-- Live sync uses the WebSocket when Studio has one, and polls animation_status otherwise.

local HttpService = game:GetService("HttpService")
local Inflate = require(script.Parent.Inflate)

local Connection = {}
Connection.__index = Connection

export type Armature = { name: string, num_bones: number?, has_animation: boolean?, frame_range: { number }?,
	bones: { string }?, bone_hierarchy: { [string]: string }? }

function Connection.new(port: number)
	local self = setmetatable({}, Connection)
	self.port = port
	self.connected = false
	self.armatures = {} :: { Armature }
	self.fps = 30
	self.mode = "off" -- "off" | "websocket" | "polling"
	self._live = 0 -- bumps to stop old live loops
	self._client = nil :: any
	self._conns = {} :: { RBXScriptConnection }
	return self
end

local function request(self: any, method: string, path: string, body: string?, accept: string?): (boolean, any)
	local ok, res = pcall(function()
		return HttpService:RequestAsync({
			Url = string.format("http://localhost:%d%s", self.port, path),
			Method = method :: any,
			Body = body,
			Headers = if body then { ["Content-Type"] = "application/json", ["Accept"] = accept or "application/json" }
				else { ["Accept"] = accept or "application/json" },
			Compress = Enum.HttpCompression.None,
		})
	end)
	if not ok then
		return false, tostring(res)
	end
	if not res.Success then
		local msg = res.StatusMessage
		local okj, err = pcall(HttpService.JSONDecode, HttpService, res.Body)
		if okj and type(err) == "table" and err.message then
			msg = err.message
		end
		return false, string.format("%d %s", res.StatusCode, tostring(msg))
	end
	return true, res.Body
end

-- Text from Blender or a file: plain JSON, zlib bytes, or base64 of zlib bytes.
function Connection.decode(text: string): any
	local ok, value = pcall(HttpService.JSONDecode, HttpService, text)
	if ok then
		return value
	end
	local raw = text
	local first = string.byte(text, 1)
	if not (first == 0x78) then
		raw = Inflate.base64((string.gsub(text, "%s", "")))
	end
	return HttpService:JSONDecode(Inflate.zlib(raw))
end

function Connection:connect(): (boolean, string?)
	local ok, body = request(self, "GET", "/list_armatures")
	if not ok then
		self.connected = false
		return false, body
	end
	local data = HttpService:JSONDecode(body)
	self.connected = true
	self.armatures = data.armatures or {}
	self.current = data.current
	self.fps = tonumber(data.fps) or 30
	return true, nil
end

function Connection:disconnect()
	self:stopLive()
	self.connected = false
	self.armatures = {}
end

function Connection:fetch(armature: string, rest: any?): (boolean, any)
	local path = "/export_animation/" .. HttpService:UrlEncode(armature)
	local ok, body
	if rest then
		ok, body = request(self, "POST", path, HttpService:JSONEncode({ target_bone_rest = rest }), "application/octet-stream")
	else
		ok, body = request(self, "GET", path, nil, "application/octet-stream")
	end
	if not ok then
		return false, body
	end
	local okd, data = pcall(Connection.decode, body)
	if not okd then
		return false, "could not read Blender's animation: " .. tostring(data)
	end
	return true, data
end

function Connection:send(armature: string, animation: any): (boolean, string?)
	local ok, body = request(self, "POST", "/import_animation?armature=" .. HttpService:UrlEncode(armature),
		HttpService:JSONEncode(animation))
	if not ok then
		return false, body
	end
	return true, nil
end

-- Send a rig: bytes is its .rbxm. -> { armature, bones } as Blender named it.
function Connection:sendRig(name: string, bytes: string): (boolean, any)
	local ok, body = request(self, "POST", "/import_rig?name=" .. HttpService:UrlEncode(name), bytes)
	if not ok then
		if string.find(tostring(body), "^404") then
			return false, "This Blender has an older Mastery; restart Blender to load the new one."
		end
		return false, body
	end
	return true, HttpService:JSONDecode(body)
end

-- What Blender's Save to Studio / Send joints buttons asked for since last time. nil: this Blender has no such thing
-- (an older Mastery, or RBXMonkey).
function Connection:outbox(): { any }?
	local ok, body = request(self, "GET", "/rigkit_outbox")
	if not ok then
		return if string.find(tostring(body), "^404") then nil else {}
	end
	return HttpService:JSONDecode(body)
end

-- Tell Blender's HUD how it went.
function Connection:said(text: string, bad: boolean)
	request(self, "POST", "/rigkit_said", HttpService:JSONEncode({ text = text, bad = bad }))
end

-- Where an armature's bones rest: { [bone] = { relative = CFrame numbers from its parent, parent } }
function Connection:boneRest(armature: string): (boolean, any)
	local ok, body = request(self, "GET", "/get_bone_rest/" .. HttpService:UrlEncode(armature))
	if not ok then
		return false, body
	end
	return true, HttpService:JSONDecode(body).bone_poses
end

function Connection:status(armature: string, last: string?): (boolean, any)
	local ok, body = request(self, "GET", string.format("/animation_status?armature=%s&last_known_hash=%s",
		HttpService:UrlEncode(armature), HttpService:UrlEncode(last or "")))
	if not ok then
		return false, body
	end
	return true, HttpService:JSONDecode(body)
end

-- Live sync. onAnimation(data) gets a full animation each time Blender's changes; onMode(mode) reports
-- "websocket", "polling" or "off". getRest() gives the rig's bone rest calibration (or nil).
function Connection:startLive(armature: string, getRest: () -> any?, onAnimation: (any) -> (), onMode: (string) -> ())
	self:stopLive()
	self._live += 1
	local token = self._live
	local snapshot: any = nil -- last full animation, for deltas
	local revision = ""

	local function applyEnvelope(env: any): boolean
		if env.type == "animation_full" and type(env.animation) == "table" then
			snapshot = env.animation
		elseif env.type == "animation_delta" and snapshot and env.base_hash == revision then
			local byTime: { [string]: any } = {}
			for _, kf in ipairs(snapshot.kfs) do
				byTime[string.format("%.6f", kf.t)] = kf
			end
			for _, t in ipairs(env.remove or {}) do
				byTime[if type(t) == "string" then t else string.format("%.6f", t)] = nil
			end
			for _, kf in ipairs(env.upsert or {}) do
				byTime[string.format("%.6f", kf.t)] = kf
			end
			local list = {}
			for _, kf in pairs(byTime) do
				table.insert(list, kf)
			end
			table.sort(list, function(a, b) return a.t < b.t end)
			snapshot.kfs = list
			for k, v in pairs(env) do
				if k ~= "type" and k ~= "base_hash" and k ~= "hash" and k ~= "upsert" and k ~= "remove" then
					snapshot[k] = v
				end
			end
		else
			return false
		end
		revision = env.hash
		return true
	end

	local function startPolling()
		if token ~= self._live then
			return
		end
		self.mode = "polling"
		onMode("polling")
		task.spawn(function()
			local last = ""
			local wait = 0.1
			while token == self._live do
				local ok, st = self:status(armature, last)
				if token ~= self._live then
					break
				end
				if ok and type(st) == "table" and st.has_update and st.hash ~= last then
					local okf, data = self:fetch(armature, getRest())
					if okf and token == self._live then
						last = st.hash
						onAnimation(data)
					end
					wait = 0.1
				else
					wait = math.min(1, wait * 1.5)
				end
				task.wait(wait)
			end
		end)
	end

	if type((HttpService :: any).CreateWebStreamClient) ~= "function" then
		startPolling()
		return
	end
	local ok, client = pcall(function()
		return (HttpService :: any):CreateWebStreamClient(Enum.WebStreamClientType.WebSocket,
			{ Url = string.format("ws://localhost:%d/live_sync", self.port + 1) })
	end)
	if not ok or not client then
		startPolling()
		return
	end
	self._client = client
	local inFlight, pending, serial, waitingId = false, nil :: string?, 0, nil :: string?

	local function drain()
		if inFlight or not pending or self._client ~= client then
			return
		end
		local trigger = pending
		pending = nil
		serial += 1
		waitingId = tostring(serial)
		inFlight = true
		local sent = pcall(function()
			client:Send(HttpService:JSONEncode({ type = "sync_request", request_id = waitingId, trigger_hash = trigger,
				armature = armature, base_hash = revision, target_bone_rest = getRest() }))
		end)
		if not sent then
			inFlight, waitingId, pending = false, nil, trigger
		end
	end

	table.insert(self._conns, client.Opened:Connect(function()
		pcall(function()
			client:Send(HttpService:JSONEncode({ type = "hello", armature = armature }))
		end)
		self.mode = "websocket"
		onMode("websocket")
		pending = "open" -- pull the current animation right away
		drain()
	end))
	table.insert(self._conns, client.MessageReceived:Connect(function(message: string)
		local okm, msg = pcall(HttpService.JSONDecode, HttpService, message)
		if not okm or type(msg) ~= "table" then
			return
		end
		if msg.type == "animation_changed" then
			if msg.armature == armature and type(msg.hash) == "string" then
				pending = msg.hash
				drain()
			end
		elseif msg.type == "sync_payload" or msg.type == "sync_error" then
			if msg.request_id ~= waitingId then
				return
			end
			inFlight, waitingId = false, nil
			local applied = false
			if msg.type == "sync_payload" and type(msg.data) == "string" then
				local okd, env = pcall(function()
					return HttpService:JSONDecode(Inflate.zlib(Inflate.base64(msg.data)))
				end)
				if okd and type(env) == "table" and applyEnvelope(env) then
					applied = true
					onAnimation(snapshot)
				end
			else
				warn("[Mastery] live sync:", msg.message or msg.error or "error")
			end
			if not applied and revision ~= "" then
				revision = "" -- ask for a full one next time
				pending = pending or "resync"
			end
			drain()
		end
	end))
	local function fallBack()
		if self._client ~= client then
			return
		end
		self:_closeSocket()
		startPolling()
	end
	table.insert(self._conns, client.Error:Connect(fallBack))
	table.insert(self._conns, client.Closed:Connect(fallBack))
end

function Connection:_closeSocket()
	for _, c in ipairs(self._conns) do
		c:Disconnect()
	end
	table.clear(self._conns)
	local client = self._client
	self._client = nil
	if client then
		pcall(function()
			client:Close()
		end)
	end
end

function Connection:stopLive()
	self._live += 1
	self:_closeSocket()
	self.mode = "off"
end

return Connection
