-- Finger hands for every R6 character in this game. Made by Mastery (Rig > Hands). It is a Script in ServerScriptService,
-- with Hands.lua and the pieces inside it.
-- A character looks like it always did until an animation with fingers from Blender plays on it: its hands come out of
-- the arms for that, and go back after. Delete this script to take them out of the game.

local Players = game:GetService("Players")
local Hands = require(script.Hands)

-- A dead character's joints and welds are broken, over and over: the pieces stay on their arm by a constraint, or they
-- would drop out of it.
local function keepOn(character, folder)
	for _, piece in folder:GetChildren() do
		local arm = character:FindFirstChild(if string.sub(piece.Name, 1, 4) == "Left" then "Left Arm" else "Right Arm")
		if arm then
			local onArm, onPiece = Instance.new("Attachment"), Instance.new("Attachment")
			onArm.CFrame = arm.CFrame:ToObjectSpace(piece.CFrame)
			onArm.Parent, onPiece.Parent = arm, piece
			local hold = Instance.new("RigidConstraint")
			hold.Attachment0, hold.Attachment1 = onArm, onPiece
			hold.Parent = piece
		end
	end
end

local function dress(character)
	if not Hands.fits(character) then
		return
	end
	local folder = Hands.add(character, true)
	local humanoid = character:FindFirstChildOfClass("Humanoid")
	if humanoid then
		humanoid.Died:Connect(function()
			if humanoid.BreakJointsOnDeath then
				keepOn(character, folder)
			end
		end)
	end
end

local function welcome(player)
	player.CharacterAdded:Connect(dress)
	if player.Character then
		dress(player.Character)
	end
end

Players.PlayerAdded:Connect(welcome)
for _, player in Players:GetPlayers() do
	welcome(player)
end
