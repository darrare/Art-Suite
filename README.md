# ArtSuite

**Turn Gemini's pictures into game-ready 2D art for Godot.**

AI image generators make lovely pictures that a game can't use as they are: the background is painted on, sheets need cutting up, frames are crooked, textures don't repeat, and "pixel art" isn't on a pixel grid. ArtSuite is a desktop app that fixes all of that with live previews, and exports a folder that a Godot project, and an AI assistant working on it, can use right away.

It is made for people who aren't artists. Every tool starts with settings that give a usable result, every control says in plain words what it does, and the original picture is never changed.

![A sheet of 16 ore icons, cut out and split automatically](docs/images/sheet.png)

## What it does

| You have | You get |
|---|---|
| A picture on a flat, noisy or fake checkerboard background | A clean cut-out without a coloured fringe |
| A sheet of icons | Separate images, found and numbered automatically |
| A crooked menu border | A straightened frame that stretches to any size (9-slice or 3-slice) |
| Buttons and health bars | Normal, hover, pressed and disabled states that line up, and bars that fill |
| A ground texture | A seamless tile |
| Nine loose platform pieces | A full 47-piece Godot terrain set with collision and random variations |
| Blurry "pixel art" | Real pixels on a real grid, with an optional palette |
| Pictures whose colours don't go together | Colours matched to a picture you like |
| Sheets with the poses of a creature | An animated character that stands still where it should, ready to play in Godot |

Everything runs on your own computer. ArtSuite never goes online and makes no AI calls itself: it suggests prompts, and you paste them into Gemini.

### Frames that stretch

ArtSuite straightens the frame, finds where its corners end, and cleans up the sides so that they repeat without a visible seam. The stretch test shows any size the game might need.

![A wooden frame in the stretch test](docs/images/stretch.png)

### Platforms from nine pieces

Give it a picture of the nine basic pieces of a platform. ArtSuite blends the joins and builds the pieces that are missing, such as inside corners, thin ledges and pillars. You can draw a test level with them before exporting. Add more pictures of the same platform, and Godot picks between the versions at random.

![A test level drawn with generated platform pieces](docs/images/level.png)

### Colours that go together

Two pictures from the same prompt rarely have quite the same colours. Pick one as the example and the other follows. Black outlines stay black, and grey metal stays grey.

![Platform pieces before matching, after matching, and the example](docs/images/match.png)

### Creatures that move

Gemini draws every sheet of poses a little differently: larger, smaller, or off to one side. ArtSuite finds the poses, brings all actions of a creature to one size, and lines them up on the ground, so nothing jumps when the game switches from standing to walking.

![The poses of a hopping blob in the Animate tab](docs/images/animate.png)

Drag poses into another order, leave out or repeat some, move one that is off, or let ArtSuite calculate poses in between. The player shows the result at its real size in the game, and saving gives one Godot file with every action, its speed and whether it repeats.

![The player, with a pose above the ground line](docs/images/player.png)

### Prompts for Gemini

Each project remembers its art style, mood, light and sizes. ArtSuite turns those into a prompt that asks for pictures that are easy to process, and you only type the subject. The wording can be edited.

For creatures, such as a slime, a zombie, a wolf or a bat, one prompt has Gemini draw the creature and then its animations, one picture at a time, with up to 16 poses for each action. There is also a prompt for a single action, to try one again. For people it asks for one simple picture first, with no more detail than the character's size in the game can show. Then it describes each action, such as walking or attacking, pose by pose.

![The prompt panel next to a sheet of finished rings](docs/images/prompt.png)

## Getting started

You need Windows and [Python](https://www.python.org/downloads/). ArtSuite is developed and tested with Python 3.15 on Windows 11.

1. Download or clone this repository.
2. Double-click `setup.bat`. This downloads what ArtSuite needs, and only has to run once.
3. Double-click `ArtSuite.bat`.

Or from a terminal:

```bat
git clone https://github.com/darrare/Art-Suite.git
cd Art-Suite
.\setup.bat
.\ArtSuite.bat
```

### Your first asset

1. Choose **Project > New project** and pick an art style and a base size, such as 64 pixels.
2. Type a subject in the **Gemini prompt** panel, press **Copy prompt**, and paste it into Gemini.
3. In Gemini, right-click the picture and choose **Copy image**. Press **Ctrl+V** in ArtSuite. You can also drop files on the window.
4. Check the **Type** at the top right. It decides which tools you see.
5. Adjust anything you like in the tabs, and press **Ctrl+S** to save the asset.
6. Press **Ctrl+R** to review everything, then send it to your Godot project or publish it as a zip.

For a creature, choose **Animation** in the prompt panel. Name its pictures after the creature and the action, such as `SlimeIdle` and `SlimeWalk`, and ArtSuite puts them together. **Save the whole character** then saves every action at once.

| Shortcut | Does |
|---|---|
| Ctrl+V | Paste a picture |
| Ctrl+S | Save the asset |
| Ctrl+R | Review the output |
| Ctrl+B | Compare with the original |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Ctrl+U | Use your usual settings on this picture |
| Ctrl+Shift+S | Use these settings on other pictures |
| Ctrl+G | Show or fold away the Gemini prompt |

## What your game receives

```text
output/
├── assets/           # PNGs, plus Godot .tres styles, tile sets and animations
│   ├── icons/  tiles/  platforms/  frames/  buttons/  bars/  sprites/
│   └── characters/<name>/
├── ui_manifest.json  # exact data for every asset
├── ASSETS.md         # how to use these assets in Godot
└── PROMPTS.md        # example requests for the game's AI assistant
```

The folder explains itself, so an AI coding assistant such as Claude can use the art without having seen ArtSuite. `ASSETS.md` lists every asset with its size, the node to use it with and the Godot settings it needs. Both `.md` files are written from the same data as the pictures, so they always agree with them. The exports are made for Godot 4.8.

The output follows your pictures: when you delete one from the project, what was saved from it goes to the Recycle Bin too.

A published zip also holds a project file, such as `My_Game.artsuite`, with the original pictures and every setting. To keep a project or give it to a friend, use **Project > Save as project file**. **Project > Open project file**, or dropping the file on the window, adds it as a new project and never replaces one you have.

## How it is built

| Folder | Contents |
|---|---|
| `core/` | All image processing, project settings and export. Doesn't know about the window. |
| `ui/` | The window, panels and previews, made with PySide6. Contains no pixel math. |
| `tests/` | Tests for `core/`, using small made-up pictures whose right answer is known. |
| `projects/` | Your games: settings, the untouched input pictures, and the output. They stay on your computer: git ignores them. |

Some choices that shape it:

- **Nothing is ever edited in place.** Each picture stores the settings of every tool, and the result is always computed again from the original. That is what makes undo, reset and copying settings to other pictures reliable.
- **What you see is what gets saved.** The preview and the export run the same code.
- **The window stays responsive.** Slow work runs in the background, and outdated results are thrown away.
- **Transparent edges stay clean.** Resizing and sharpening take transparency into account, so hidden colours don't bleed into the edges.

[`PHASES.md`](PHASES.md) has the full build plan and what was decided along the way. [`CLAUDE.md`](CLAUDE.md) holds the rules that Claude Code followed while building it.

### Running the tests

```bat
venv\Scripts\python.exe -m pytest
```

Add `-m "not slow"` for a quick run that skips the slowest ones.

## Known limits

- Only tested on Windows.
- The prompts and defaults are tuned for the pictures Gemini makes: 1024x1024, and 1152x864 for sheets of poses. Others work too, but may need more adjusting.
- Character animations work well for a slime, the one creature tried so far. The other creature prompts are new. People are experimental: Gemini draws too few clean steps for a smooth walk.
- Sloped platforms aren't supported.
- Health bars fill from left to right only.

## Credits

- Finding the grid in uneven pixel art builds on an idea from [Sprite Fusion Pixel Snapper](https://github.com/Hugo-Dz/spritefusion-pixel-snapper) by Hugo Duprez (MIT License).
- Made with [PySide6](https://doc.qt.io/qtforpython-6/), [Pillow](https://python-pillow.org/), [NumPy](https://numpy.org/), [OpenCV](https://opencv.org/) and [SciPy](https://scipy.org/).
- Written with [Claude Code](https://claude.com/claude-code).

## Licence

[MIT](LICENSE). You may use, change and share ArtSuite, as long as you keep the licence notice.
