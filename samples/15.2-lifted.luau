-- @unique.bobo tool https://discord.gg/jNwmQKfzPT

local localPlayer = game:GetService("Players").LocalPlayer
print("Script gestartet")
print("Spieler geladen")
local screenGui = Instance.new("ScreenGui")
screenGui.Name = "TestGui"
screenGui.ResetOnSpawn = false
screenGui.Parent = localPlayer:WaitForChild("PlayerGui")
print("ScreenGui erstellt")
local frame = Instance.new("Frame")
frame.Name = "MainFrame"
frame.Size = UDim2.new(0, 300, 0, 200)
frame.Position = UDim2.new(0.5, -150, 0.5, -100)
frame.BackgroundColor3 = Color3.new(0.11764705926179886, 0.11764705926179886, 0.11764705926179886)
frame.Parent = screenGui
print("Frame erstellt")
local textLabel = Instance.new("TextLabel")
textLabel.Name = "Title"
textLabel.Size = UDim2.new(1, 0, 0, 50)
textLabel.BackgroundTransparency = 1
textLabel.Text = "Test GUI"
textLabel.TextColor3 = Color3.new(1, 1, 1)
textLabel.TextSize = 24
textLabel.Font = Enum.Font.GothamBold
textLabel.Parent = frame
print("Label erstellt")
local textButton = Instance.new("TextButton")
textButton.Name = "ClickButton"
textButton.Size = UDim2.new(0, 200, 0, 50)
textButton.Position = UDim2.new(0.5, -100, 0, 100)
textButton.BackgroundColor3 = Color3.new(0, 0.47058823704719543, 1)
textButton.Text = "Speed 200"
textButton.TextColor3 = Color3.new(1, 1, 1)
textButton.TextSize = 18
textButton.Parent = frame
print("Button erstellt")
local geklickt = 0

textButton.MouseButton1Click:Connect(function()
	geklickt += 1
	textButton.Text = "Geklickt: " .. geklickt

	print("Button geklickt! Anzahl:", geklickt)
	;(localPlayer.Character or localPlayer.CharacterAdded:Wait()):WaitForChild("Humanoid").WalkSpeed = 200
	print("WalkSpeed auf 200 gesetzt")
end)

print("--- Children von MainFrame ---")

for i, child in ipairs(frame:GetChildren()) do
	print(i, child.Name, child.ClassName)
end

print("Script fertig")
