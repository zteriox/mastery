<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="logo/mastery-logo-on-dark.png">
    <img src="logo/mastery-logo-on-light.png" alt="Mastery" width="420">
  </picture>
</p>

<p align="center">Animation tools for Roblox rigs, in Blender and Roblox Studio.</p>

Mastery is two parts that work together:

- **The Blender add-on:** a dock of tools over the 3D view, for posing, animating and sending rigs to Roblox.
- **The Studio plugin:** the same kind of dock inside Roblox Studio. It takes animations from Blender, plays them on your rig and saves them.

Each part also works on its own. You need Blender 4.0 or newer.

[Install](#install) · [Connect Blender and Studio](#connect-blender-and-studio) · [The tools](#the-tools) · [Problems](#if-something-doesnt-work) · [Credits](#credits)

## Install

Get both files from the newest [release](../../releases/latest): `Mastery-Blender-<version>.zip` and `Mastery.rbxmx`.

Don't use the green **Code > Download ZIP** button. That zip is the source code, and Blender can't install it.

### Blender

1. Keep the Blender zip zipped.
2. Open **Edit > Preferences > Add-ons**. Click the small arrow at the top right, choose **Install from Disk**, and pick the zip. In Blender 4.0 and 4.1, use the **Install** button at the top instead.
3. Tick **Mastery** if it isn't on yet.

The dock shows up at the bottom of the 3D view. If you can't see it, press **N**, open the **Mastery** tab and turn on **Show HUD**.

To update, do the same steps with the new zip, then restart Blender. Don't remove the old version first.

### Roblox Studio

1. Close Studio.
2. Press **Win + R**, paste `%LOCALAPPDATA%\Roblox\Plugins` and press Enter. No such folder? In Studio, use **Plugins tab > Plugins Folder**.
3. Put `Mastery.rbxmx` in that folder.
4. Open Studio and a place. The **Mastery** button on the Plugins tab shows and hides the dock.

## Connect Blender and Studio

1. In Blender, open the **Roblox** tool and turn on **Connect**.
2. In Studio, open the **Sync** tool and press **Connect**. If Studio asks, let the plugin talk to localhost: that is your own PC.

### Your first animation

1. **Get a rig into Blender.** Roblox tool > **Rig** page: **New R6**, **New R15**, or **Import .rbxm** for your own rig.
2. **Animate it** in Pose Mode.
3. **Select the matching rig in Studio.**
4. **Send the animation.** In Blender, Roblox tool > **Animation** page > **Save to Studio…**. Or pull it from Studio's Sync tool, where live sync keeps the rig up to date while you work.

No connection? **Copy to clipboard** and **Save .rbxanim** get the animation across too, and **Export rig + animation** writes an FBX for Studio's 3D Importer.

## The tools

### In Blender

| Tool | What it does |
|---|---|
| **Rig** | Puts animation controls on a Roblox rig and switches limbs between FK and IK. The limb stays where it was on the frames you keyed; between them it follows its own curve. If a key pose would move, the switch is undone. A switch only works out that rig, so a big scene stays quick. R6 rigs with leg IK of their own get FK too. The head can inherit the torso's rotation or not, and each animation remembers which. |
| **R6 to R15** (Rig) | **Make it an R15** puts an R6 animation on an R15 rig, looking the same: every arm, leg and the head end up where they were, not only turned the same way. With an R15 selected too, it goes on that one. |
| **Bones** | Groups bones into collections you can show, hide and select. |
| **Pivot** | Gives a bone extra points to turn around: heel, toe, sword tip, a corner. |
| **Parent** | Changes what a bone or object follows partway through an animation, like a sword going from back to hand. |
| **Pose** | Resets a pose to rest (Alt+R and Alt+G in one), mirrors a pose or a whole animation, makes in-betweens that can go past a key, and slides arms out of the body, also while you pose. |
| **Pins** | Holds hands and feet where they are while you move the body, on R6, R15 and three-part limbs. Stops a planted foot sliding. |
| **Shelf** | Keeps poses with a picture. Put one on any rig, all of it or only the parts you picked, as strongly as you like. |
| **Hands** | Puts blocky fingers on an R6 rig. A band closes or spreads the whole hand, each finger has its own, and open, relaxed, fist, point, grip and peace are one click. **Grow out** makes them come out of the arms partway through an animation, and **Pull in** takes them back. They go to Studio with the animation: the plugin puts the hands on the rig there, and **Rig › Hands** puts them on every R6 character of your game. Animating in Studio instead? The same page poses the fingers in **Moon Animator** or **Eclipse**: ready poses, close and spread, keyed at the playhead there. |
| **Driver** | One yellow handle that moves many pieces: bend a tentacle, run a wave through it, lift a field of rocks, or go between two poses you record. It can go to Studio as a script, so your game moves the handle. You can also make one **in Studio**, on the plugin's **Driver** page: pick loose parts, a rig's limbs or bones, drag the handle, and save it as that script. With the rig open in **Moon Animator** or **Eclipse**, letting go of the handle keys the pose at the playhead there. |
| **Paths** | Draws the path a bone travels, and can colour it by speed. Drag its keys and handles right in the view. |
| **Onion** | Shows see-through ghosts of the poses around the current frame, and pins poses to compare. |
| **Layers** | Work on top of an animation: add a sway, a shake or a fix, then turn it down, off or away later. What is under it stays as it was. |
| **Shake** | Ready-made shakes for the body: strain, tremble, charge up, impact, rumble, shock and drift, on one limb, some or all, as strong and as fast as you want. Your keys stay as they are, and Roblox gets the shake. |
| **Keys** | Drag a bone's keys right on its graph. Draws how a move speeds up and slows down (or takes a preset: snap, overshoot, bounce) and gives it to many keys. Smooths curves, splits keys, makes stepped animation, and changes the frame rate without changing the timing. Makes a section longer, shorter or backwards. Staggers the parts of a chain, and closes a loop. **Drag** makes arms, a sword or a tail come after the body, swing past and settle, with few keys. **Holds** keeps a held pose drifting a little, so it isn't dead. |
| **Camera** | A camera rig for cutscenes, or the same rig at a character's eyes (first person), for the whole clip or part of it. Add real handheld shake, and set and key its field of view; it goes to Studio with the camera. The camera's move can go to Studio as a script that plays it. |
| **Library** | Saves clips to paste on other rigs. On a rig with other bones (a custom character, a creature, R15 from R6) it matches them up, and you can change any match. Saves whole rigs to add to any scene, and plays reference videos at real speed. |
| **Check** | Plays an animation on R6, R15 or a custom rig and lists what looks off: elbows, knees and wrists bent the wrong way, a wrung back, arms in the body, sliding feet, jolts, a loop that hitches. Click one to go to the frame, with the right control selected. |
| **Events** | Puts a name on a frame, like "hit". It arrives in Roblox as an animation event your scripts can listen to. |
| **Roblox** | Brings rigs in, custom ones too (**Send rig to Blender** in Studio brings your own meshes and textures along; press **Get missing parts** for a cape or belt somebody else made), sends one animation or every clip out, and links to Studio. **Split left / right** cuts sleeves or trousers made in one mesh, so each arm and leg can move its own. |

Tools for the same job share a tile, with pages at the top of the card. Every tool can have a shortcut, set in the **Mastery** tab of the N sidebar.

Drag the dock by an empty edge to move it. It stands up when it's near the left or right side, and stays where you leave it, also after a restart. Hold a corner of an open card to make it narrower: its parts stack up into one tall column. **Reset HUD** in the N sidebar puts everything back. The colour is in the **Mastery** tab of the N sidebar.

### In Roblox Studio

| Tool | What it does |
|---|---|
| **Sync** | Takes animations from Blender, once or live, and sends Studio animations back. |
| **Play** | Plays an animation on the rig: scrub, reverse, loop, change the speed. Click the empty background to stop and put the rig back at rest. |
| **Hit** | Stands a player in front of the rig and shows which frames of a swing reach them, and how far it reaches. One button puts a "hit" event on the first of those frames. |
| **Blend** | Plays two saved animations together, like a slash on top of a walk, and shows which one moves each part. Change the fade and the priority there. |
| **Save** | Saves the animation on the rig, with only the bones you want. |
| **Publish** | Sends every saved animation of a rig to Roblox in one go. Sent again, each keeps its ID, and a script on the rig lists them by name. |
| **Sword** | Puts a weapon in the hand with the right grip, or welds it to any part. |
| **Rig** | Sends a rig to Blender, and welds a character made of loose pieces onto an R6 rig. **Split left / right** cuts sleeves or trousers made in one mesh and welds each piece to its limb; it uploads the pieces to your account. |
| **Joints** | Shows a rig's joints on the model. Move or turn them, on both sides at once, join parts, bend one to try it, and find what is wrong with a rig. |
| **Avatar** | Loads a Roblox user's avatar, or a plain rig, to animate. |
| **Setup** | Colour, size, port and credits. |

In Studio, **Sync**, **Animation** (play, hit, blend, save, publish, bring in), **Sword**, **Rig** (rig, joints, avatar) and **Setup** are the tiles. Studio's dock works like Blender's: drag it anywhere, and hold a corner of an open card to resize it.

## How it works

- **The link stays on your PC.** Blender runs a small server on `localhost` (port 31337, and 31338 for live sync) while Connect is on, and Studio talks to it. It refuses anything sent by a web page.
- **Your rig stays a Roblox rig.** The controls sit on top of the rig's own bones, so names and rest pose don't change. **Remove controls** puts the animation back on the rig's own bones.
- **Exports don't touch your file.** The FBX export works on a throwaway copy.
- **The Roblox login is optional.** It's only needed to import private meshes. It's kept in memory and ends when Blender closes.

## If something doesn't work

- **The Roblox tool says another extension is on:** Mastery has RBXMonkey's tools built in. Turn the separate RBXMonkey extension off, then turn Mastery off and on.
- **Studio won't connect:** check that **Connect** is on in Blender first, and that the port is the same in both (Studio: **Setup**).
- **Save to Studio does nothing:** select the rig in Studio first.
- **Publish says Studio doesn't let plugins upload:** turn on **Allow Local Plugins To Create Assets** in Studio's settings.
- **The plugin isn't in Studio:** plugins load when Studio starts, so restart it.

## Build it yourself

- **Add-on:** zip the `rig_kit` folder, with the folder itself at the top of the zip.
- **Plugin:** `python studio_plugin/build.py` writes `studio_plugin/build/Mastery.rbxmx`. Add `--install` to copy it to your Plugins folder too.

The code still says `rig_kit` and `RigKit`, Mastery's first name, so that older files keep working.

## Credits

Mastery is made by **zter**, and it's built on other people's work. Thank you!

- **[Motion Path Pro 3.2.0](https://x.com/HamdiAmer16/)** by Hamdi Amer
- **RBXMonkey 3.0.1** by Cautioned
- **[Blender rig exporter / animation importer](https://devforum.roblox.com/t/blender-rig-exporteranimation-importer/34729)** by Den_S
- **[Dynamic Parent 2.1](https://github.com/romanvolodin/dynamic_parent)** by Roman Volodin
- **Roblox Blender Link 1.0.0** by Draco
- **Pose, Check and Keys > Section** by Josh
- **[Roblox FBX Exporter 2.0.0](https://discord.gg/U64fzRyHF8)** by JOLLYShiginiii, with help from Boof
- **[Eclipse Animator](https://www.roblox.com/communities/116752232/Seventh-Eclipse)** by riftkuro
- **[Camera Shakify 0.5.1](https://extensions.blender.org/add-ons/camera-shakify/)** by Ian Hubert and Nathan Vegdahl
- **[Bezier Curve Editor](https://extensions.blender.org/add-ons/bezier-curve-editor/)** by IcedDog
- **[puff, from zlib](https://github.com/madler/zlib/tree/master/contrib/puff)** by Mark Adler

More detail is in [CREDITS.md](CREDITS.md). Please keep that file with Mastery when you pass it on.

## Licence

The Blender add-on is GPL-3.0-or-later: see [LICENSE](LICENSE). Roblox Blender Link's code is used with Draco's permission. Who made what, and under which licence, is in the credits.
