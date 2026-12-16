--!strict
-- Who made what this plugin is built on, for the Setup card's Credits page. The whole list, with the Blender side's, is in
-- rig_kit/credits.py: change both.
export type Credit = { name: string, who: string, where: string }

return {
	{ name = "RBXMonkey", who = "by Cautioned",
		where = "How this plugin and Blender talk, and its rules for animations. It started from Den_S's Blender animation plugin." },
	{ name = "Roblox Blender Link", who = "by Draco",
		where = "The ideas for avatars, props in a hand and the list of saved animations." },
	{ name = "Eclipse Animator", who = "by riftkuro",
		where = "Weld to…: its steps and the two previews." },
	{ name = "Motion Path Pro", who = "by Hamdi Amer",
		where = "The look of the dock, through Mastery for Blender." },
	{ name = "puff, from zlib", who = "by Mark Adler",
		where = "Unpacking the animations Blender sends." },
} :: { Credit }
