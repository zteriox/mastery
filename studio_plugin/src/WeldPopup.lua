--!strict
-- The Sword card's "Weld to" page: weapon and target previews side by side (as in Eclipse's binder), the rig's parts
-- and bones as a list (hands and arms first), Alt+click in the viewport to pick instead, a "Hold as a sword" and an
-- Animatable switch, then Weld to grip / Weld in place.

local Selection = game:GetService("Selection")

local UI = require(script.Parent.UI)
local Weld = require(script.Parent.Weld)
local Rig = require(script.Parent.Rig)
local C = UI.C

local WeldPopup = {}
WeldPopup.__index = WeldPopup

export type Deps = {
	say: (string, boolean?) -> (),
	onWeld: (weapon: Instance, target: Instance, snap: boolean, animatable: boolean, rig: Model?, sword: any,
		name: string) -> (),
	handle: (Instance?) -> string?, -- the name of the handle part a weld to this makes; nil = no handle
}

local function corner(p: Instance, r: number)
	local c = Instance.new("UICorner")
	c.CornerRadius = UDim.new(0, r)
	c.Parent = p
end

-- A 3D preview: a ViewportFrame showing a copy of inst, framed to fit.
local function viewport(parent: Instance): ViewportFrame
	local vf = Instance.new("ViewportFrame")
	vf.Size = UDim2.fromScale(1, 1)
	vf.BackgroundColor3 = C.bar
	vf.Ambient = Color3.fromRGB(170, 170, 175)
	vf.LightColor = Color3.fromRGB(255, 255, 255)
	vf.LightDirection = Vector3.new(-1, -1, -1)
	corner(vf, 6)
	vf.Parent = parent
	local cam = Instance.new("Camera")
	cam.FieldOfView = 30
	cam.Parent = vf
	vf.CurrentCamera = cam
	return vf
end

local function show(vf: ViewportFrame, inst: Instance?)
	for _, c in ipairs(vf:GetChildren()) do
		if not c:IsA("Camera") then
			c:Destroy()
		end
	end
	if not inst then
		return
	end
	if inst:IsA("Bone") then
		local p = inst.Parent
		while p and not p:IsA("BasePart") do
			p = p.Parent
		end
		inst = p
		if not inst then
			return
		end
	end
	local src = inst :: Instance
	local parts = Weld.parts(src)
	if #parts == 0 then
		return
	end
	local holder = Instance.new("Model")
	for _, p in ipairs(parts) do
		local ok, copy = pcall(function()
			local was = p.Archivable
			p.Archivable = true
			local c = p:Clone()
			p.Archivable = was
			for _, d in ipairs(c:GetChildren()) do
				if not (d:IsA("DataModelMesh") or d:IsA("Decal") or d:IsA("SurfaceAppearance")) then
					d:Destroy()
				end
			end
			return c
		end)
		if ok and copy then
			copy.Anchored = true
			copy.Parent = holder
		end
	end
	holder.Parent = vf
	local cf, size = holder:GetBoundingBox()
	local r = math.max(size.Magnitude / 2, 0.1)
	local cam = vf.CurrentCamera :: Camera
	local dir = (cf.Rotation * Vector3.new(1, 0.6, 1.4)).Unit
	cam.CFrame = CFrame.lookAt(cf.Position + dir * r / math.tan(math.rad(15)) * 1.05, cf.Position)
end

function WeldPopup.new(hud: any, tool: any, deps: Deps)
	local self = setmetatable({}, WeldPopup)
	self.deps = deps
	self.hud, self.tool = hud, tool
	self.opened = false
	self.weapon = nil :: Instance?
	self.rig = nil :: Model?
	self.rigs = {} :: { Model }
	self.target = nil :: Instance?
	self.animatable = false
	self.shape = nil :: any -- the weapon as measured (Sword.Shape)
	self.sword = false -- Weld to grip holds it as a sword
	self.rows = {} :: { [Instance]: Instance }

	local function card(title: string): (ViewportFrame, any)
		local f, block = hud:block(tool, title, UI.TALL, "weld")
		return viewport(UI.frame(f, UI.TALL)), block
	end
	self.weaponView, self.weaponHead = card("Weapon")
	self.targetView, self.targetHead = card("To")

	-- the rig, and its parts
	local pick = hud:block(tool, "Pick where", 280, "weld")
	self.setRigText = UI.dropdown(pick, "No rig in the workspace", function()
		local names = {}
		for i, r in ipairs(self.rigs) do
			names[i] = string.format("%d. %s", i, r.Name)
		end
		return names
	end, function(label)
		local i = tonumber(string.match(label, "^(%d+)%."))
		if i and self.rigs[i] then
			self:useRig(self.rigs[i])
		end
	end)
	self.list = UI.scroll(pick, 2, 21, 2 * UI.ROW + UI.GAP)

	local how = hud:block(tool, "How", 210, "weld")
	self.setSword = UI.switch(how, "Hold as a sword", false, function(on)
		self.sword = on
		self:refreshHint()
	end)
	self.setAnimatable, self.animRow = UI.switch(how, "Animatable (Motor6D)", false, function(on)
		self.animatable = on
		self:refreshHint()
	end)
	self.nameBox = UI.field(how, "", "Joint name in animations")
	local act = hud:block(tool, "Weld it", 140, "weld")
	UI.button(act, "Weld to grip", function()
		self:go(true)
	end, "main")
	UI.button(act, "Weld in place", function()
		self:go(false)
	end)
	UI.button(act, "Back", function()
		self:close()
	end)

	Selection.SelectionChanged:Connect(function()
		if not self:isOpen() then
			return
		end
		local s = Selection:Get()[1]
		if not s or Rig.isPluginGui(s) or (self.weapon and (s == self.weapon or s:IsDescendantOf(self.weapon :: Instance))) then
			return
		end
		if s:IsA("BasePart") or s:IsA("Bone") then
			local rig = Rig.modelOf(s)
			if rig and rig ~= self.rig then
				self:useRig(rig)
			end
			self:pick(Weld.bodyPart(s))
		elseif s:IsA("Model") and Rig.isRig(s) and s ~= self.rig then
			self:useRig(s :: Model)
		end
	end)
	return self
end

function WeldPopup:refreshHint()
	local t = self.target
	local handle = self.deps.handle(t)
	self.animRow.Visible = handle == nil -- a handle always is
	self.nameBox.Visible = self.animatable and handle == nil
	local how = if t and t:GetAttribute("RigKitHandle") then t.Name .. " is a handle already, so it goes straight onto it."
		elseif handle then "Makes " .. handle .. ", an invisible part on a Motor6D, and welds the weapon to it."
		elseif t and t:IsA("Bone") then "A bone takes a RigidConstraint (a WeldConstraint only joins parts)."
		elseif self.animatable then "Animatable makes a Motor6D and moves the weapon into the rig, so Blender can animate it."
		else "Uses a WeldConstraint."
	if not self:isOpen() then
		return
	end
	self.deps.say((if self.sword then "To grip turns it so the fist is on the handle, blade forward, edge down; "
		else "To grip snaps it into the hand's grip; ") .. "in place keeps it where it is. " .. how)
end

function WeldPopup:pick(target: Instance?)
	self.target = target
	self.targetHead.title.Text = if target then "To " .. target.Name else "To…"
	show(self.targetView, target)
	for _, row in ipairs(self.list:GetChildren()) do
		if row:IsA("TextButton") then
			local mine = self.rows ~= nil and self.rows[row] == target
			row.BackgroundTransparency = if mine then 0 else 1
			row.BackgroundColor3 = if mine then C.segOn else C.row
		end
	end
	self:refreshHint()
end

function WeldPopup:useRig(rig: Model?)
	self.rig = rig
	self.setRigText(if rig then rig.Name else "No rig in the workspace")
	self.rows = {}
	for _, c in ipairs(self.list:GetChildren()) do
		if c:IsA("TextButton") then
			c:Destroy()
		end
	end
	if not rig then
		self:pick(nil)
		return
	end
	local first: Instance? = nil
	for i, e in ipairs(Weld.targets(rig, self.weapon)) do
		local b = Instance.new("TextButton")
		b.AutoButtonColor = false
		b.Text = ""
		b.BackgroundColor3 = C.row
		b.BackgroundTransparency = 1
		b.LayoutOrder = i
		corner(b, 3)
		b.AutoButtonColor = false
		local n = UI.text(b, e.inst.Name)
		n.Position = UDim2.fromOffset(8, 0)
		n.Size = UDim2.new(1, if e.tag ~= "" then -54 else -10, 0, 21)
		if e.tag ~= "" then
			local tag = UI.text(b, e.tag, { color = C.dim, align = Enum.TextXAlignment.Right })
			tag.Position = UDim2.new(1, -48, 0, 0)
			tag.Size = UDim2.fromOffset(42, 21)
		end
		b.Parent = self.list
		self.rows[b] = e.inst
		b.MouseEnter:Connect(function()
			if self.target ~= e.inst then
				b.BackgroundTransparency = 0.5
			end
		end)
		b.MouseLeave:Connect(function()
			if self.target ~= e.inst then
				b.BackgroundTransparency = 1
			end
		end)
		b.Activated:Connect(function()
			self:pick(e.inst)
		end)
		first = first or e.inst
	end
	self:pick(first)
end

function WeldPopup:open(weapon: Instance, preferRig: Model?, animatable: boolean)
	self.animatable = animatable
	self.setAnimatable(animatable)
	local main = Weld.mainPart(weapon)
	self.nameBox.Text = if main and main.Name ~= "Handle" then main.Name else weapon.Name
	self.weapon = weapon
	self.weaponHead.title.Text = weapon.Name
	self.opened = true
	self.hud:setPage(self.tool, "weld")
	self.hud:open(self.tool.id)
	show(self.weaponView, weapon)
	-- on by itself for a long thin weapon nobody set a grip on
	self.shape = Weld.shape(weapon)
	self.sword = self.shape ~= nil and self.shape.long and not Weld.hasGrip(weapon)
	self.setSword(self.sword)
	self.rigs = Weld.rigs(weapon)
	if preferRig and preferRig ~= weapon and table.find(self.rigs, preferRig) then
		table.remove(self.rigs, table.find(self.rigs, preferRig) :: number)
		table.insert(self.rigs, 1, preferRig)
	end
	self:useRig(self.rigs[1])
	if not self.rigs[1] then
		self.deps.say("No rig in the workspace to weld to.", true)
	end
end

function WeldPopup:close()
	if self.opened then
		self.opened = false
		self.hud:setPage(self.tool, "hold")
		self.deps.say("")
	end
	show(self.weaponView, nil)
	show(self.targetView, nil)
end

function WeldPopup:isOpen(): boolean
	return self.opened and self.tool.page == "weld"
end

function WeldPopup:go(snap: boolean)
	if not self.weapon or not self.weapon.Parent then
		self.deps.say("The weapon is gone; select it again.", true)
		self:close()
		return
	end
	if not self.target or not self.target.Parent then
		self.deps.say("Pick where to weld it: a part in the list, or Alt+click one.", true)
		return
	end
	self.deps.onWeld(self.weapon :: Instance, self.target :: Instance, snap, self.animatable, self.rig,
		if snap and self.sword then self.shape else nil, self.nameBox.Text)
end

return WeldPopup
