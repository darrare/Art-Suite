# ArtSuite

A local desktop app that turns Gemini-generated images into game-ready 2D assets for Godot 4.8. It serves several game projects, each with its own settings, and hands each one a package of assets plus instructions that another Claude session reads to use them.

The build plan lives in `PHASES.md`. Read it when asked to work on a phase. Build only the phase or task requested; if something from a later phase seems necessary, say so and ask.

## Who this is for

I'm not an artist and I don't know all the features I'll want. So:

- Label controls in plain language ("Soften edges", not "Gaussian sigma") with a tooltip saying what each does and when to use it.
- Every tool starts with defaults from the project settings that give a usable result untouched.
- Make experimenting safe: live preview, before/after, undo, reset.
- When you see a missing feature or a better approach, suggest it in a sentence or two. Don't build it unasked.
- Explain choices to me in terms of what I'll see in the game.

## Stack

- Windows 11, Python 3.11+, `venv`, dependencies in `requirements.txt`
- PySide6 for the GUI (`QGraphicsView` for the canvas)
- Pillow, numpy, opencv-python-headless, scipy for image processing
- pytest for `core/`
- Runs fully offline, with no AI or web API calls

## Layout

This folder is the project root.

- `main.py`: single entry point
- `core/`: image processing, project settings and export. No Qt imports.
- `ui/`: widgets and canvas. No pixel math; call into `core/`.
- `tests/`: pytest tests for `core/`
- `projects/<name>/project.json`: settings for one game
- `projects/<name>/input/`: raw Gemini images. Never modify or delete these.
- `projects/<name>/output/`: the handoff package

## Project settings

Nothing about a particular game is hardcoded. `project.json` holds at least:

- **Art style:** pixel art or smooth (painted / high-resolution)
- **Base unit:** the pixel size everything is built around, such as 16 or 64
- **Asset sizes:** default output size per asset type (icon, tile, frame, sprite), usually multiples of the base unit
- **Game resolution**, default 1920x1080
- **Palette** (optional): colour limit or fixed colours, to keep assets consistent
- **Godot project folder** (optional)

Sizes are defaults that can be overridden per asset.

## Gemini prompts

The suite suggests what to type into Gemini, so a project's images stay consistent. I copy the prompt and paste it into Gemini myself.

A suggested prompt is assembled from:

- **Project style:** art style, mood, palette, lighting, outline and viewing angle, shared by every asset in the project
- **Asset type:** composition rules for icons, tiles, frames, sprites, sheets and characters
- **Action** (character animations only): every pose spelled out, from `core/actions.py`. This prompt goes with an attached picture of the character
- **Subject:** what I want this time, such as "a copper ore chunk"

Rules:

- The style and asset type text are editable and saved in `project.json`, with a way to restore the suggested wording. Never overwrite my edits when settings or app defaults change; offer the new suggestion instead.
- Defaults should ask for images that are easy to process: a flat, solid background in a colour absent from the subject, the whole subject visible with a margin, no cast shadow, text or watermark, and straight, symmetrical frames and grids.
- The requested background colour also seeds the background removal tool.
- For small targets, ask for bold shapes and little fine detail, since detail is lost at 16 or 64 px.

These are separate from `PROMPTS.md`, which holds prompts for the game's Claude.

## Input images

Gemini mostly produces 1024x1024 images, sometimes 1152x864 (such as sheets of poses), and they are not clean source art. Expect:

- No real alpha channel: backgrounds are flat colour, noisy near-flat, or a painted-on fake checkerboard
- Anti-aliased edges tinted by the background colour
- Frames and grids that are crooked, asymmetric or unevenly spaced
- "Pixel art" whose pixels are uneven, blurry and not aligned to any grid
- JPEG artifacts, whatever the file extension says

Tools need adjustable tolerances and manual overrides. Don't assume exact colours or geometry.

## Image processing rules

- Work in RGBA `uint8` at module boundaries.
- Resize, blur and sharpen with premultiplied alpha, so transparent pixels don't bleed fringes into edges.
- Smooth style: Lanczos downscaling, then optional sharpening.
- Pixel style: never smooth-resample. Reduce each block of source pixels to one representative colour, keep alpha fully on or off, and apply the palette. Plain nearest-neighbour on Gemini output looks noisy.
- Sharpening runs after resizing and must not create halos along transparent edges.
- The same input and settings must produce the same output.
- Preview and export use the same `core/` function, so what is on screen is what gets saved.

## Handoff package

This is what a game project receives. The Claude reading it knows nothing about ArtSuite or our conversations, so it must stand on its own.

```text
output/
├── assets/           # PNGs, plus .tres files where useful, in a folder per type
│   ├── icons/  tiles/  platforms/  frames/  buttons/  bars/  sprites/
│   └── characters/<name>/
├── ui_manifest.json  # exact data for every asset
├── ASSETS.md         # how to use these assets in Godot
└── PROMPTS.md        # example prompts I can paste to that Claude
```

- Asset IDs are `snake_case` with a type prefix (`icon_copper_ore`, `ui_frame_wood`) and are used as the filename.
- Each manifest entry has ID, type, file, pixel size and, for frames, 9-slice margins in pixels of the exported image and stretch or tile mode.
- `ASSETS.md` covers where to put the files, the style and base unit, required Godot settings (such as Nearest texture filtering for pixel art), what each asset is for, and which node to use it with.
- `PROMPTS.md` uses the real asset IDs from this export.
- Both `.md` files are generated from the manifest and project settings, so they can't drift from the files. Re-exporting updates them without dropping other assets.
- Never overwrite the game project's own `CLAUDE.md`.
- An asset goes to the Recycle Bin when the input picture it was made from is gone.
- A published zip also holds a project file (`<name>.artsuite`, see `core/project_file.py`): the untouched input pictures and all settings, so the project can be opened again. It may come from somebody else, so trust nothing in it. "Send to game" leaves it out.
- Ask before changing the manifest schema once a game reads it.

## UI

- Stay responsive on 1024x1024 images: debounce sliders (about 50 ms) and run slow filters off the UI thread. Discard stale results so an old job can't overwrite a newer preview.
- Show results at true in-game size as well as zoomed in.
- Checkerboard behind transparency, with light and dark background options to reveal fringes.

## Checking your work

- After each ordinary change run only the basic set: `pytest -m "not slow"`, plus the window checks of the area that changed. Run the full set (`pytest` and every window check) only after a major change: a finished phase or feature, a change to code that many tools share, or before a commit.
- Test with small synthetic images where the correct pixels are known.
- Confirm `python main.py` launches without errors before calling a task done.
- Tests can't judge how something looks. Save a sample result and look at it, and tell me what to try by hand.

## Style

Type hints throughout, docstrings on public `core/` functions, PEP 8.
