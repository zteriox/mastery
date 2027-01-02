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

local function request(self: any, method: string, path: string, body: string?, accept: string?, rig: string?): (boolean, any)
	local ok, response = pcall(function()
		return HttpService:RequestAsync({
			Url = string.format("http://localhost:%d%s", self.port, path),
			Method = method :: any,
			Body = body,
			Headers = if body then { ["Content-Type"] = "application/json", ["Accept"] = accept or "application/json" }
				else { ["Accept"] = accept or "application/json", ["X-Mastery-Rig"] = rig },
			Compress = Enum.HttpCompression.None,
		})
	end)
	if not ok then
		return false, tostring(response)
	end
	if not response.Success then
		local message = response.StatusMessage
		local parsedOk, parsed = pcall(HttpService.JSONDecode, HttpService, response.Body)
		if parsedOk and type(parsed) == "table" and parsed.message then
			message = parsed.message
		end
		return false, string.format("%d %s", response.StatusCode, tostring(message))
	end
	return true, response.Body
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

-- clip: one of the rig's other animations, by name; without it, the open one.
function Connection:fetch(armature: string, rest: any?, clip: string?): (boolean, any)
	local path = "/export_animation/" .. HttpService:UrlEncode(armature)
	local ok, body
	if clip then
		path ..= "?clip=" .. HttpService:UrlEncode(clip)
		ok, body = request(self, "POST", path, HttpService:JSONEncode({ target_bone_rest = rest }), "application/octet-stream")
	elseif rest then
		ok, body = request(self, "POST", path, HttpService:JSONEncode({ target_bone_rest = rest }), "application/octet-stream")
	else
		ok, body = request(self, "GET", path, nil, "application/octet-stream")
	end
	if not ok then
		return false, body
	end
	local decodedOk, data = pcall(Connection.decode, body)
	if not decodedOk then
		return false, "could not read Blender's animation: " .. tostring(data)
	end
	return true, data
end

-- What Blender's Copy to clipboard copied last, as text: a text box here cuts a long paste short.
function Connection:copied(): (boolean, string)
	return request(self, "GET", "/copied", nil, "application/octet-stream")
end

function Connection:send(armature: string, animation: any): (boolean, string?)
	local ok, body = request(self, "POST", "/import_animation?armature=" .. HttpService:UrlEncode(armature),
		HttpService:JSONEncode(animation))
	if not ok then
		return false, body
	end
	local read, answer = pcall(HttpService.JSONDecode, HttpService, body)
	return true, if read and type(answer) == "table" and type(answer.note) == "string" then answer.note else nil
end

-- Before a rig: which of its meshes and images Roblox won't give Blender (small: the images it has a small picture of). nil and why: it can't say (an older Mastery, or no answer).
function Connection:missing(bytes: string): ({ meshes: { string }, images: { string }, small: { string }? }?, string?)
	local ok, body = request(self, "POST", "/rig_missing", bytes)
	if not ok then
		return nil, tostring(body)
	end
	return HttpService:JSONDecode(body), nil
end

-- One of those, as RigSend.lua read it. kind: "mesh" | "image"
function Connection:sendPiece(kind: string, id: string, bytes: string): (boolean, string?)
	return request(self, "POST", "/rig_piece?kind=" .. kind .. "&id=" .. HttpService:UrlEncode(id), bytes)
end

-- The file Studio exports the missing parts to (RigSend.fetch): Blender looks for it, and says how that went.
-- nil: this Blender has no such thing (an older Mastery), or it isn't there.
function Connection:partsWatch(): { parts: number }?
	local ok, body = request(self, "GET", "/parts_watch")
	return if ok then HttpService:JSONDecode(body) else nil
end

function Connection:partsState(): { waiting: boolean, names: { string }, problem: string }?
	local ok, body = request(self, "GET", "/parts_state")
	return if ok then HttpService:JSONDecode(body) else nil
end

-- Send a rig: bytes is its .rbxm. -> { armature, bones, boxes, locked } as Blender named it.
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
-- (an older Mastery, or RBXMonkey). rig: is anything selected here? With two Studios open, the one with a rig gets it.
function Connection:outbox(rig: boolean): { any }?
	local ok, body = request(self, "GET", "/rigkit_outbox", nil, nil, if rig then "1" else "0")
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

	local function applyEnvelope(envelope: any): boolean
		if envelope.type == "animation_full" and type(envelope.animation) == "table" then
			snapshot = envelope.animation
		elseif envelope.type == "animation_delta" and snapshot and envelope.base_hash == revision then
			local byTime: { [string]: any } = {}
			for _, keyframe in ipairs(snapshot.kfs) do
				byTime[string.format("%.6f", keyframe.t)] = keyframe
			end
			for _, time in ipairs(envelope.remove or {}) do
				byTime[if type(time) == "string" then time else string.format("%.6f", time)] = nil
			end
			for _, keyframe in ipairs(envelope.upsert or {}) do
				byTime[string.format("%.6f", keyframe.t)] = keyframe
			end
			local list = {}
			for _, keyframe in pairs(byTime) do
				table.insert(list, keyframe)
			end
			table.sort(list, function(first, second) return first.t < second.t end)
			snapshot.kfs = list
			for key, value in pairs(envelope) do
				if key ~= "type" and key ~= "base_hash" and key ~= "hash" and key ~= "upsert" and key ~= "remove" then
					snapshot[key] = value
				end
			end
		else
			return false
		end
		revision = envelope.hash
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
				local ok, update = self:status(armature, last)
				if token ~= self._live then
					break
				end
				if ok and type(update) == "table" and update.has_update and update.hash ~= last then
					local fetchedOk, data = self:fetch(armature, getRest())
					if fetchedOk and token == self._live then
						last = update.hash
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
		local parsedOk, incoming = pcall(HttpService.JSONDecode, HttpService, message)
		if not parsedOk or type(incoming) ~= "table" then
			return
		end
		if incoming.type == "animation_changed" then
			if incoming.armature == armature and type(incoming.hash) == "string" then
				pending = incoming.hash
				drain()
			end
		elseif incoming.type == "sync_payload" or incoming.type == "sync_error" then
			if incoming.request_id ~= waitingId then
				return
			end
			inFlight, waitingId = false, nil
			local applied = false
			if incoming.type == "sync_payload" and type(incoming.data) == "string" then
				local decodedOk, envelope = pcall(function()
					return HttpService:JSONDecode(Inflate.zlib(Inflate.base64(incoming.data)))
				end)
				if decodedOk and type(envelope) == "table" and applyEnvelope(envelope) then
					applied = true
					onAnimation(snapshot)
				end
			else
				warn("[Mastery] live sync:", incoming.message or incoming.error or "error")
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
	for _, connection in ipairs(self._conns) do
		connection:Disconnect()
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
