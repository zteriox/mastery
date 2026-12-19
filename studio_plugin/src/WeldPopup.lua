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

local function corner(parent: Instance, radius: number)
	local uiCorner = Instance.new("UICorner")
	uiCorner.CornerRadius = UDim.new(0, radius)
	uiCorner.Parent = parent
end

-- A 3D preview: a ViewportFrame showing a copy of inst, framed to fit.
local function viewport(parent: Instance): ViewportFrame
	local frame = Instance.new("ViewportFrame")
	frame.Size = UDim2.fromScale(1, 1)
	frame.BackgroundColor3 = C.bar
	frame.Ambient = Color3.fromRGB(170, 170, 175)
	frame.LightColor = Color3.fromRGB(255, 255, 255)
	frame.LightDirection = Vector3.new(-1, -1, -1)
	corner(frame, 6)
	frame.Parent = parent
	local camera = Instance.new("Camera")
	camera.FieldOfView = 30
	camera.Parent = frame
	frame.CurrentCamera = camera
	return frame
end

local function show(frame: ViewportFrame, inst: Instance?)
	for _, child in ipairs(frame:GetChildren()) do
		if not child:IsA("Camera") then
			child:Destroy()
		end
	end
	if not inst then
		return
	end
	if inst:IsA("Bone") then
		local part = inst.Parent
		while part and not part:IsA("BasePart") do
			part = part.Parent
		end
		inst = part
		if not inst then
			return
		end
	end
	local source = inst :: Instance
	local parts = Weld.parts(source)
	if #parts == 0 then
		return
	end
	local holder = Instance.new("Model")
	for _, part in ipairs(parts) do
		local ok, copy = pcall(function()
			local wasArchivable = part.Archivable
			part.Archivable = true
			local clone = part:Clone()
			part.Archivable = wasArchivable
			for _, inner in ipairs(clone:GetChildren()) do
				if not (inner:IsA("DataModelMesh") or inner:IsA("Decal") or inner:IsA("SurfaceAppearance")) then
					inner:Destroy()
				end
			end
			return clone
		end)
		if ok and copy then
			copy.Anchored = true
			copy.Parent = holder
		end
	end
	holder.Parent = frame
	local boxFrame, size = holder:GetBoundingBox()
	local radius = math.max(size.Magnitude / 2, 0.1)
	local camera = frame.CurrentCamera :: Camera
	local direction = (boxFrame.Rotation * Vector3.new(1, 0.6, 1.4)).Unit
	camera.CFrame = CFrame.lookAt(boxFrame.Position + direction * radius / math.tan(math.rad(15)) * 1.05, boxFrame.Position)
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
		local body, block = hud:block(tool, title, UI.TALL, "weld")
		return viewport(UI.frame(body, UI.TALL)), block
	end
	self.weaponView, self.weaponHead = card("Weapon")
	self.targetView, self.targetHead = card("To")

	-- the rig, and its parts
	local pick = hud:block(tool, "Pick where", 280, "weld")
	self.setRigText = UI.dropdown(pick, "No rig in the workspace", function()
		local names = {}
		for i, listedRig in ipairs(self.rigs) do
			names[i] = string.format("%d. %s", i, listedRig.Name)
		end
		return names
	end, function(label)
		local i = tonumber(string.match(label, "^(%d+)%."))
		if i and self.rigs[i] then
			self:useRig(self.rigs[i])
		end
	end)
	self.list = UI.scroll(pick, 2, 21, 2 * UI.ROW + UI.GAP)

	local howSec = hud:block(tool, "How", 210, "weld")
	self.setSword = UI.switch(howSec, "Hold as a sword", false, function(on)
		self.sword = on
		self:refreshHint()
	end)
	self.setAnimatable, self.animRow = UI.switch(howSec, "Animatable (Motor6D)", false, function(on)
		self.animatable = on
		self:refreshHint()
	end)
	self.nameBox = UI.field(howSec, "", "Joint name in animations")
	local weldSec = hud:block(tool, "Weld it", 140, "weld")
	UI.button(weldSec, "Weld to grip", function()
		self:go(true)
	end, "main")
	UI.button(weldSec, "Weld in place", function()
		self:go(false)
	end)
	UI.button(weldSec, "Back", function()
		self:close()
	end)

	Selection.SelectionChanged:Connect(function()
		if not self:isOpen() then
			return
		end
		local selected = Selection:Get()[1]
		if not selected or Rig.isPluginGui(selected) or (self.weapon and (selected == self.weapon or selected:IsDescendantOf(self.weapon :: Instance))) then
			return
		end
		if selected:IsA("BasePart") or selected:IsA("Bone") then
			local rig = Rig.modelOf(selected)
			if rig and rig ~= self.rig then
				self:useRig(rig)
			end
			self:pick(Weld.bodyPart(selected))
		elseif selected:IsA("Model") and Rig.isRig(selected) and selected ~= self.rig then
			self:useRig(selected :: Model)
		end
	end)
	return self
end

function WeldPopup:refreshHint()
	local target = self.target
	local handle = self.deps.handle(target)
	self.animRow.Visible = handle == nil -- a handle always is
	self.nameBox.Visible = self.animatable and handle == nil
	local sentence = if target and target:GetAttribute("RigKitHandle") then target.Name .. " is a handle already, so it goes straight onto it."
		elseif handle then "Makes " .. handle .. ", an invisible part on a Motor6D, and welds the weapon to it."
		elseif target and target:IsA("Bone") then "A bone takes a RigidConstraint (a WeldConstraint only joins parts)."
		elseif self.animatable then "Animatable makes a Motor6D and moves the weapon into the rig, so Blender can animate it."
		else "Uses a WeldConstraint."
	if not self:isOpen() then
		return
	end
	self.deps.say((if self.sword then "To grip turns it so the fist is on the handle, blade forward, edge down; "
		else "To grip snaps it into the hand's grip; ") .. "in place keeps it where it is. " .. sentence)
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
	for _, child in ipairs(self.list:GetChildren()) do
		if child:IsA("TextButton") then
			child:Destroy()
		end
	end
	if not rig then
		self:pick(nil)
		return
	end
	local first: Instance? = nil
	for i, entry in ipairs(Weld.targets(rig, self.weapon)) do
		local row = Instance.new("TextButton")
		row.AutoButtonColor = false
		row.Text = ""
		row.BackgroundColor3 = C.row
		row.BackgroundTransparency = 1
		row.LayoutOrder = i
		corner(row, 3)
		row.AutoButtonColor = false
		local label = UI.text(row, entry.inst.Name)
		label.Position = UDim2.fromOffset(8, 0)
		label.Size = UDim2.new(1, if entry.tag ~= "" then -54 else -10, 0, 21)
		if entry.tag ~= "" then
			local tag = UI.text(row, entry.tag, { color = C.dim, align = Enum.TextXAlignment.Right })
			tag.Position = UDim2.new(1, -48, 0, 0)
			tag.Size = UDim2.fromOffset(42, 21)
		end
		row.Parent = self.list
		self.rows[row] = entry.inst
		row.MouseEnter:Connect(function()
			if self.target ~= entry.inst then
				row.BackgroundTransparency = 0.5
			end
		end)
		row.MouseLeave:Connect(function()
			if self.target ~= entry.inst then
				row.BackgroundTransparency = 1
			end
		end)
		row.Activated:Connect(function()
			self:pick(entry.inst)
		end)
		first = first or entry.inst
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
