# ArtSuite Build Phases

Build in order, one phase at a time. Project-wide rules are in `CLAUDE.md`. No phase relies on a later one.

Each phase lists what it needs from me before it starts, what "done" means, and what I should try by hand. A phase is done when its "Done when" list holds, `pytest` passes and `python main.py` launches cleanly. Then update the status below, tell me what to try, and commit if the project is under git.

| Phase | Status |
|---|---|
| 1. Setup and app shell | Done |
| 2. Projects and prompts | Done |
| 3. Background removal | Done |
| 4. Basic export | Done |
| 5. Resize and sharpen | Done |
| 6. Sheet slicer and batch processing | Done |
| 7. 9-slice frames | Done |
| 8. Handoff package | Built, needs a try with a fresh Claude |
| 8b. Buttons and bars | Built, needs a try with real bar art |
| 8c. Pixel art checkbox | Built, needs a try with real Gemini pixel art |
| 9. Seamless tiles | Done |
| 9b. Platform pieces | Done. Versions of each piece need a try by hand |
| 10. Character animations | The Animate tab and the player are built. The export waits for a test with simple creatures |

## Decisions that span phases

**Saved steps.** Each asset stores its source image and the settings of every tool applied to it, saved with the project. The result is always recomputed from the untouched original. Undo, reset, re-export and batch processing all use these saved steps. Built in phase 3; later tools add their settings to the same record.

**Processing order.** Tools always run in this order, whatever order I use them in:

1. Background removal
2. Split into cells (sheets)
3. Straighten (frames)
4. Trim
5. Resize
6. Sharpen
7. Coloured border
8. Pixel art: hard edges, then the palette. Last, so that the border is included and sharpening can't introduce stray colours

Tile seam blending (phase 9) runs before resizing, so also before the palette step, for the same reason. Tiles ignore the coloured border and empty margin, which would show at every join.

**Manifest layout.** Designed once, in phase 4, with a version number and room for frame and tile data. After phase 8 a game may be reading it, so ask before changing it.

## Phase 1: Setup and app shell

- `venv`, `requirements.txt`, the folder layout from `CLAUDE.md`, and a first passing test
- Offer to set up git, with a `.gitignore`, so each finished phase can be rolled back
- App window with dockable tool panels
- Open images from a menu or by drag-and-drop
- Canvas: checkerboard with light and dark background options, cursor-centred wheel zoom, middle-click or space-drag pan

Needs from you:
- Python 3.11 or newer installed
- One Gemini image of any kind

Done when:
- A 1024x1024 image opens both ways, and zooms and pans smoothly
- A file that isn't a readable image shows a plain message instead of crashing

Try by hand:
- Drag an image in, zoom into a corner, pan around, and switch the background between checkerboard, light and dark

## Phase 2: Projects and prompts

- Create, open and edit projects, with presets such as "Pixel 16", "Pixel 32" and "Painted 64"
- All settings listed under "Project settings" in `CLAUDE.md`, including the optional palette
- Opening an image copies it into the project's `input/` folder; the original is never changed
- Gemini prompt panel as described in `CLAUDE.md`: pick an asset type, type a subject, see the assembled prompt, edit the saved parts, restore the suggested wording, copy to clipboard
- The requested background colour is saved for phase 3 to use

Needs from you:
- The name, art style and base unit of one real game project

Done when:
- Settings and edited prompt text persist after closing and reopening a project
- Changing a setting offers new suggested wording without overwriting my edits

Try by hand:
- Create a project, reword the style text, copy a prompt into Gemini, then restart the app and check the wording is still there

## Phase 3: Background removal

- Click to sample the background, starting from the colour the prompt asked for
- Sample more than one colour, for painted-on fake checkerboards
- Tolerance, edge softening and colour spill removal
- Choose between all matching pixels or only those connected to the border
- Click an enclosed hole, such as the inside of a ring, to remove it as well
- Saved steps, undo, reset and before/after view, built so later tools can share them

Needs from you:
- Gemini images with a flat background, a fake checkerboard, and an enclosed hole

Done when:
- A green or grey background can be removed while same-coloured details inside the sprite survive
- A fake checkerboard can be removed
- No visible fringe on edges over light or dark backgrounds
- Tool settings persist after closing and reopening a project

Try by hand:
- Remove a background, check the edges over light and dark, then undo, redo and reset

## Phase 4: Basic export

- Name the asset with a type prefix, checked against the ID rules in `CLAUDE.md`
- Save the PNG to `output/assets/` and write its entry in `ui_manifest.json`
- Manifest layout as described in "Decisions that span phases"
- Warn before replacing an asset that has the same ID

Needs from you:
- Nothing new

Done when:
- The saved PNG matches the canvas pixel for pixel, including transparency
- Exporting or re-exporting one asset leaves every other file and manifest entry intact

Try by hand:
- Export two assets, change one and export it again, then open both PNGs

## Phase 5: Resize and sharpen

- Trim to visible content, then resize to the project's size for the chosen asset type, or a custom size
- Keep aspect ratio, with padding and alignment (centre or bottom)
- Smooth and pixel downscaling as described in `CLAUDE.md`, with grid size and offset adjustment for pixel art
- Palette for pixel art: either a colour limit, or the project's fixed colours so that assets match each other
- Sharpen with a strength slider
- Preview at true in-game size beside the zoomed view

Needs from you:
- One pixel-style and one painted-style Gemini image, both meant to be icons

Done when:
- A 1024x1024 image becomes a clean 16x16 and a clean 64x64 asset
- Pixel art output has only fully solid or fully clear pixels, and only palette colours when a fixed palette is set
- Sharpening adds no halos around transparent edges

Try by hand:
- Make the same subject at 16 and at 64, and judge both in the true-size preview

## Phase 6: Sheet slicer and batch processing

- Grid overlay with adjustable rows, columns, offset and cell inset, starting from the grid the image seems to have
- Run each cell through background removal, resize and sharpen
- Name cells automatically by number, such as `icon_ore_chunks_01` to `icon_ore_chunks_16`. Cells keep their number when others are empty.
- Apply one image's saved steps to many images at once
- Skip empty cells; warn before writing if artwork crosses a grid line or an asset would be replaced
- Coloured border of adjustable thickness around the subject
- Remember the settings last used to save each asset type, and start new images from them
- Review the output as thumbnails, delete unwanted assets, and offer to remove an image's older version when it is saved under different names

Needs from you:
- A sheet of icons from Gemini

Done when:
- A 1024x1024 4x4 sheet exports 16 numbered, centred icons in one action
- All 16 appear in the manifest, and earlier assets are still there
- A border never gets cut off by the edge of a resized asset

Try by hand:
- Slice a sheet, add a black border, and save. Then move the grid until it cuts through an icon and check that you are warned.

## Phase 7: 9-slice frames

Checked against real Godot 4.8 renders, using a computer-made crooked frame and two real Gemini frames.

For panels, buttons and borders that must stretch without smearing wood grain or cracks.

- Small rotate and straighten control, for frames that come out crooked
- Four draggable, pixel-snapped guides, with a suggested starting position
- Rail modes: stretch a clean 1px slice, or tile a clean segment
- Optional transparent centre
- Resizable stretch-test preview with wide, tall and square presets
- Choose the output size, applying resize before margins are finalised
- Write the margins and rail mode to the manifest

Needs from you:
- One or two Gemini frames, ideally one that is slightly crooked

Done when:
- Corners are never distorted at any preview size
- The preview matches a real `NinePatchRect` render of the exported PNG and margins, made with the installed Godot 4.8, at the wide, tall and square presets. Godot's `--headless` mode doesn't draw, so this check opens a window briefly.

Try by hand:
- Drag the preview very wide and very tall, watching the corners and the wood grain

## Phase 8: Handoff package

**Built.** Every code sample in `ASSETS.md` runs in a blank Godot 4.8 project and matches the preview. Still to do: the test with a fresh Claude session.

- Generate `ASSETS.md` and `PROMPTS.md` as described in `CLAUDE.md`
- Build the text per asset type, so phase 9 can extend it
- Cover numbered sets from sheets. The game's Claude can't tell what `icon_ore_chunks_07` shows from its name, so each asset needs a short description that I can edit.
- Optional `StyleBoxTexture` `.tres` for frames
- "Publish" button in the output review window: zip the package, ready to hand over
- "Send to game" button: copy the package into the Godot project folder with correct `res://` paths, showing what will be overwritten first

Needs from you:
- A Godot 4.8 project to test with; a blank one is fine

Done when:
- A fresh Claude session, given only the package, can add an icon and a stretchable panel to a Godot 4.8 scene correctly
- Sending to a game never touches that project's own `CLAUDE.md`

Try by hand:
- Send the package to the test project, paste a prompt from `PROMPTS.md` into a new Claude session there, and run the scene

## Phase 8b: Buttons and bars

**Built.** Elements made of several pictures share one mechanism, in `core/ui_kit.py`. Another element, such as an inventory slot, is an entry in `KINDS` plus its default size, prompt and `ASSETS.md` section. Checked against real Godot 4.8 with my buttons and a computer-made health bar.

- **Button:** normal, hover, pressed and disabled pictures share size, guides and settings, and are saved together
- **Bar:** a frame and a fill, saved separately, so one frame can serve several bars. The frame records where its fill goes
- Type, name and part are read from file names such as `btn_primary_hover` or `bar_health_fill`, and can be changed in the Save tab
- Stretchable art is never enlarged to reach the default size, because that only blurs it
- **3-slice:** frames, buttons and bar frames can stretch both ways, only sideways, or only up and down (not bars, which fill from left to right). `ASSETS.md` says to keep the other size fixed
- **Project images** lists images under To do and Done. Done ones whose settings, type, part or name changed after saving are marked
- An asset's description starts as the name typed in the Save tab
- Manifest additions: `set`, `part`, `frame.stretches` and, for bar frames, `fill_area`

Try by hand:
- Save a button and test it in the stretch test
- Make a bar frame and a fill in Gemini with the new prompts, and move the "How full" slider in the stretch test

## Phase 8c: Pixel art checkbox

**Built.** "Make it pixel art" in the Resize tab works in any project, for each image. On a sheet it applies to every cell. It is either on or off: one pixel of the asset is always one pixel of the art.

- **Painted images:** resized, sharpened and given their border as usual, then made crisp with hard edges and at most 24 colours. Finishing the painting first looks clearly better than shrinking it square by square
- **Images Gemini drew as pixel art:** their uneven, drifting squares are found and each becomes one true pixel (`core/pixels.py`, based on an idea from Sprite Fusion Pixel Snapper, MIT). This is automatic, and also applies in pixel art projects. The panel says what size it was drawn at, and warns if that doesn't fit
- Pictures of a matched set, such as a button's states, don't use the drawn squares, because each might be measured differently and they would no longer line up
- Manifest addition: `filter`, `nearest` or `linear`, for every asset. `ASSETS.md` lists the assets that need a different filter from the rest

Try by hand:
- Tick the box on a painted icon that has a border, and compare it at in-game size
- Ask Gemini for one or two pixel art icons, and check that the size the panel reports looks right

## Phase 9: Seamless tiles

- Select a source region, then resize to the project's tile size
- Offset and blend the seams, with strength control
- Live 3x3 preview
- Add tile guidance to `ASSETS.md` and `PROMPTS.md`, including which Godot node to use

**Built.** In the Tile tab, with the work in `core/tile.py`. Checked against real Godot 4.8 (`TextureRect` and `TileMapLayer`).

- Broad colours fade gradually across a join, while details change along a path where both sides look alike, so blades and stones aren't doubled or cut
- If a picture already repeats inside itself, as Gemini's often do, one copy of the pattern is used
- Repeats in every direction, side by side only (ground seen from the side), or stacked only. A picture with sky above it is recognised and starts as side by side, with the sky removed
- Manifest addition: `tile.repeats`

Needs from you:
- One or two Gemini textures, such as grass or stone

Done when:
- No seam line is visible in the 3x3 preview
- The average colour jump across the seam is no larger than between neighbouring pixels inside the tile
- Pixel art tiles still use only palette colours after blending

Try by hand:
- Compare the 3x3 preview at true size with blending off and on

## Phase 9b: Platform pieces

Goal: turn one Gemini picture of nine separate pieces into ground that forms a platform of any shape.

- New asset type, Platform pieces (`terrain_`), with its own prompt wording and default tile size
- Find the nine pieces, in three rows of three. Rows with more or fewer pieces, such as spare platforms, are ignored
- Blend the joins, and make the pieces Gemini doesn't draw: ledges one tile high, pillars one tile wide, single blocks, and inside corners. That gives 47, saved as one picture of 8 x 6 tiles
- "Try it in a level": a small level to draw in, with the same pieces the game would pick
- Export a Godot `TileSet` that picks the pieces by itself and knows which part is solid
- Manifest addition: `terrain` and `tileset`

Done when: a platform drawn in Godot has the right corners and edges, and a character stands on the grass.

**Built.** In the Tile tab, with the work in `core/terrain.py`. Real Godot 4.8 picked the same piece as ArtSuite for every tile of a test level, and a falling box landed on the surface.

Added after the first try: several versions of each piece, from which Godot picks at random, so large areas don't look like a grid. Each picture gives 1 to 6 (3 by default), by sliding and mirroring the art inside each piece while keeping its edges. Up to 11 other pictures of the same platform can be added for new details, with at most 24 versions in all. The Tile tab copies a Gemini prompt for one. Manifest addition: `terrain.versions`.

Not included: slopes, and one kind of ground blending into another.

## Usability review

**Built**, after all phases were done:

- One **Type** choice, at the top right. It decides which tabs are offered, and the tab that matters most opens by itself
- Pictures of nine platform pieces are recognised, unless the user already picked a type
- Ctrl+V adds a copied picture to the project, after asking for a name
- The window and its panels stay where they were left. Panels > "Put everything back in place" undoes that
- The Gemini prompt folds into a strip at the left edge (Ctrl+G)
- The project images scroll to the open one, and the prompt wording is folded away

## Colour adjustment and matching

**Built.** In the Colour tab, with the work in `core/colour.py`:

- Sliders for brightness, contrast, warmth and colour strength. Black outlines and white glints keep their colour
- "Match another picture" copies that picture's overall colours, with a slider for how much. Grey parts such as iron stay grey
- The pictures of one button change together, so hovering still looks brighter. All versions of platform pieces change together, so they still join
- The changes belong to one picture. New images don't start with them, but "Use these settings on other images" does copy them

## Phase 10: Character animations

Goal: turn Gemini's sheets of poses into a character that moves in the game: always the same size, feet steady on the ground, and playing by itself in Godot.

**The prompts are already built** (`core/actions.py`, `core/prompts.py`, and "Person: first picture" and "Person: one action" in the prompt panel). First one picture of the character, then one sheet per action with that picture attached. `core/actions.py` also knows each action's grid, pose count and whether it loops. Use that as the starting settings instead of guessing again.

Needs from you:
- One character made with the "Person: first picture" prompt, and sheets for at least Stand still, Walk and Attack, in a project's input folder
- The older `warrior_walk`, `warrior_swing`, `warrior_die` and `image_969be11d` in Avendia are too detailed for the game, but fine for testing. Work on copies, as always

What the first sheets showed (December 2026):
- Gemini kept the face, clothes, colours and size the same within a sheet and between sheets, so whole poses can be used. Moving separate body parts in Godot isn't needed
- The sheets were 1152x864, not 1024x1024, with real transparency. See-through pixels hide leftover colours, so never look at colour without alpha
- Poses sat within about 10 pixels of the middle of their cell sideways, but some swords reached far to one side. So the cell is a good anchor, and the middle of the visible pixels is not
- The feet in one row of standing poses differed by up to 9 pixels of 432, which would show as bobbing. In the die sheet the lowest pixel is sometimes the sword
- The same standing character measured 370 to 376 pixels in all three warrior sheets. A raised sword made one pose 392 high, so the height of the visible pixels isn't the height of the character
- A dropped sword is a separate piece that belongs to the pose of its cell
- Gemini repeated half of the walk, and painted sword trails. The new prompts ask for neither, but expect to need "leave this pose out"

Build:
- New asset type, Character (`character_`), with its own default size: the standing height in the game, at first the project's sprite height. Each picture is one action of a character, such as `character_warrior_walk`. Reuse the way buttons are made of parts (`core/ui_kit.py`). Point the prompts at the new size
- An Animate tab, offered only for this type. Sheet, Frame and Tile are not
- Cut the poses out by cell, and keep loose pieces with their own cell
- **One scale for the whole character.** Take it from a standing pose, which every action that doesn't loop begins with, and use it for all of its sheets. Never fit each pose to the size, or the character would grow when it crouches. Offer a slider for a sheet that Gemini drew larger or smaller
- **Line up the poses.** Sideways by cell. Up and down by a ground line per row, leaving poses in the air where they are. Let me nudge one pose by hand
- Leave poses out, repeat them, and change their order
- One canvas size for all of a character's poses, large enough for the widest, with the feet at the same spot in all of them
- The existing tools still apply: background, colour, sharpen, border and pixel art. All poses of a character share one palette
- **Player:** plays the action at true game size and enlarged, with speed, pause, step, a ground line, a faint previous pose, and left or right. It must stay smooth, so finish the poses in the background first
- Export one PNG per action, and one Godot `SpriteFrames` `.tres` per character with every action, its speed and whether it loops
- Handoff: an `ASSETS.md` section on using it with `AnimatedSprite2D`: placing it by the feet, `flip_h` to face left, and starting an action. Add an example to `PROMPTS.md`
- Manifest addition: `animation`, with character, action, pose size and count, speed, loop and where the feet are. It only adds to entries of the new type. Tell me before changing anything that exists

**Built so far** (`core/character.py`, `ui/animate_panel.py`, `ui/player_window.py`): everything above up to and including the player. What the first real character (Mage) taught:
- The standing height isn't the same in every sheet (372 and 378 pixels), though the head is. So sheets are compared by the head, and only corrected if they differ by more than 4%. A turned head can't be compared, and the Animate tab says so
- Gemini draws whole sheets off to one side: Run was 6% of the character's height off compared with Idle. So each sheet is placed by the middle of what is visible in its standing pose, or on average for a loop. Within a sheet the cells keep the poses in place
- The arrangement is read from the picture, because Gemini doesn't always draw the one asked for (Attack came as 2 x 2)
- All actions of a character are finished together and share size, sharpening, border, colours and palette. Every canvas is as wide to the left as to the right, so that `flip_h` doesn't move the character
- Gemini drew the same step twice in Run, as it can't tell two equal legs apart. The prompts now ask for a darker far arm and leg, also in the first picture, and say where each leg points. Walk has 6 poses instead of 8. These need a try with new sheets
- Poses are put in another order by dragging them
- A slime is all head, so its squashed poses looked like a larger drawing and it was enlarged to 147%. If the poses of a sheet don't agree on a size, their area is compared instead. That found the first real slime's Jump, drawn at 79%
- A slime's flat underside passed for planted feet and shifted it sideways. Feet now only count as planted if they are as wide as before
- “Cast a spell (quick)” is an action, with the user's own six poses: the big wind-up of Attack is too slow for a fast game
- Gemini ignored “the far side is darker” in the first picture, so the prompt now names the side, sleeve, skin and boot. Still to be tried with Run
- Gemini draws the same stance up to 11 px (3%) to the side, which looks like sliding. Poses that stand like the first one or the one before are now held in place by their feet; real steps are left alone

**In-between poses** (`core/between.py`, a choice of none, 1 or 3 in the Animate tab): calculates poses between Gemini's, as asking Gemini for 8 to 16 would make each too small and less consistent. The action keeps its length. Good for the slime, usable for small movements of a person, and thin things such as a staff bend a little. Off for pixel art. The export saves `Animation.played` at `Animation.frame_rate`

**16 poses on a sheet work** (tried with the slime's Walk and Attack): the same creature in all 32 poses, and sharp enough at 256 pixels although the sheets were 1152x864. Much better than calculated poses where the shape or face changes a lot. The creature prompts offer 4, 8 or 16, with 16 to begin with. Idle keeps 4 plus calculated ones. A sheet with more poses plays faster, so an action takes as long

**Timing belongs in the prompt.** “Evenly spaced” poses made the slime's hop look linear. The prompts with 8 or 16 poses now say what happens in how many of them (`Creature.timing`): few for the quick jump and landing, many for floating at the top. Still to be tried in Gemini

**Don't ask Gemini to redraw a sheet in the same chat.** After a redraw, the slime's Attack and Die came out in another style: darker, with other eyes, a near-black outline and bubbles. The creature prompts now have a “Pictures” choice: all five in one chat, or only one action, for a new chat with the design attached. That prompt leaves the project's style out and says to copy the picture. Still to be tried in Gemini

**The export is built** (22 December 2026). “Save the whole character” saves every action together, as they share their size: one PNG per action and one `SpriteFrames` file. The manifest has `animation` and `spriteframes`, for characters only; entries of other types are unchanged. In real Godot 4.8 all 52 frames of the slime matched ArtSuite's, also mirrored, with its feet on the floor. Still to do: try it on a platform set, and with the game's Claude

**Order in the output** (22 December 2026): each type has its own folder and each character its own inside `characters`. The files keep their IDs as names. Packages from before are sorted the next time something is saved or reviewed. Assets leave with their input picture, and a project can be kept or shared as one `.artsuite` file

**The creature test decides what happens next** (December 2026). People look too choppy with so few painted poses, so the export waited for this test. `core/creatures.py` has four simpler kinds, chosen because no legs have to take turns: bouncer, two-legged walker (always drags the same leg), four-legged walker (bounds, with its legs in pairs) and flyer. One prompt per kind makes Gemini draw five pictures in one chat, and ask before each: the design, Idle, Walk, Attack and Die. All have 4 poses, and the same action names for every kind
- **The bouncer passed** (22 December 2026): I'd use the slime in the game once it is fine-tuned
- A kind passes if I'd put it in the game next to the other art, after at most two tries per sheet
- If any kind passes: keep the tools for it, build the export, and mark people as experimental
- If none pass: move the work to a local branch, take the Animate tab, the player and the Animation prompts out of `main`, and check that it still opens projects that mention characters. Try again when Gemini gets a major update

Suggested order: cut, scale and line up in `core/` with tests; then the tab and player; then export and handoff. Show me the player before starting on the export.

Done when:
- Made-up test sheets with known offsets and sizes line up exactly
- Walk and Attack play without the character bobbing, sliding or changing size
- Switching between two actions doesn't make the character jump
- In real Godot 4.8 the exported character plays every action, faces both ways and stands on the ground of a platform set

Try by hand:
- Play Walk at true size for a while, and watch the feet and the head
- Leave out one pose, and nudge another
- Paste the new example from `PROMPTS.md` to the game's Claude

Not included: top-down characters seen from the front and back, separate effects such as sword trails, and hit areas.

## Ideas for later

Not planned. Ask before building any of these.

- Slopes for platform pieces
- Drop shadows
- Typing or pasting a separate name for each cell of a sheet
- Manual pixel touch-up (eraser, pencil)
