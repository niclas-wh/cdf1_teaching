# Computational Design and Fabrication 1 (CDF1)

A teaching and design project exploring parametric geometry with **Python 3 in Rhino 8 / Grasshopper**. The assignments combine architectural composition, organic surfaces, rule-based tile patterns and a simulated material process with sand.

| [01 · Modular Metropolis](#assignment-01--modular-metropolis) | [02.1 · Sarcophyton](#assignment-021--sarcophyton) | [02.2 · Truchet tiles](#assignment-022--truchet-tiles) | [03 · Material Sand](#assignment-03--material-sand) |
| --- | --- | --- | --- |
| ![Modular Metropolis](assignments/01/renders/modular_metropolis.png) | ![Sarcophyton coral](assignments/02/renders/Coral_Tall.png) | ![Truchet tile field](assignments/02/renders/Tiles.png) | ![Sand piles below a perforated plate](assignments/03/renders/Step_1.png) |

## Contents

- [Project overview](#project-overview)
- [Getting started](#getting-started)
- [Assignment 01 · Modular Metropolis](#assignment-01--modular-metropolis)
- [Assignment 02.1 · Sarcophyton](#assignment-021--sarcophyton)
- [Assignment 02.2 · Truchet tiles](#assignment-022--truchet-tiles)
- [Assignment 03 · Material Sand](#assignment-03--material-sand)
- [Shared GH block: view](#shared-gh-block-view)
- [Additional resources](#additional-resources)

## Project overview

| Assignment | Topic | Grasshopper file | Python module | Rhino root layer |
| --- | --- | --- | --- | --- |
| 01 | Modular Metropolis – parametric architecture | [assignment-01.gh](assignments/01/assignment-01.gh) | [assignment_01.py](src/cdf/assignment_01.py) | `CDF_Composition` |
| 02.1 | Sarcophyton – folded leather coral | [assignment-02-1.gh](assignments/02/assignment-02-1.gh) | [assignment_02_1.py](src/cdf/assignment_02_1.py) | `CDF_Sarcophyton` |
| 02.2 | Truchet tiles – variable line patterns | [assignment-02-2.gh](assignments/02/assignment-02-2.gh) | [assignment_02_2.py](src/cdf/assignment_02_2.py) | `CDF_Tiles` |
| 03 | Material Sand – sand draining through perforated plates | [assignment-03.gh](assignments/03/assignment-03.gh) | [assignment_03.py](src/cdf/assignment_03.py), [sand_tools.py](src/cdf/sand_tools.py) | `CDF_SandPile` |

Every GH file contains a **code import** block, the assignment's **geometry** block and the shared [view block](#shared-gh-block-view). Render images are stored in each assignment's `renders` folder.

## Getting started

1. Clone or download the repository and open **Rhino 8** with Grasshopper.
2. Open the desired GH file and set the **File Path** connected to `src_path` of the *code import* block to your local `src` folder, e.g. `C:\Projects\cdf1_teaching\src`. The block puts this folder first on the Python module search path, watches `src/cdf` and reloads the modules and recomputes the Python components whenever a `.py` file is saved.
3. All script blocks use **Python 3 Script**. Input names are case-sensitive; use **Item Access** for numbers and toggles unless noted otherwise.
4. Adjust the sliders and view the geometry in the Rhino model viewport. Use **Rendered** or **Raytraced** to display materials (Assignment 03 needs **Rendered** for transparent walls).
5. Set `c_path` in the view block to your own export folder.

The geometry functions synchronize their objects to Rhino layers. Disable GH preview for these blocks and any downstream geometry to avoid duplicate displays. For custom components, use a unique `cache_id=str(ghenv.Component.InstanceGuid)`. Unchanged inputs preserve manual object edits; `force=True` forces a rebuild of the associated objects.

---

## Assignment 01 · Modular Metropolis

![Modular Metropolis: architectural composition with colored volumes, arched facades and a sphere tower](assignments/01/renders/modular_metropolis.png)

A Bauhaus-inspired composition of arched facades, a sphere tower, fins and colored volumes. Six controls adjust proportions and repetition; **setting all values to 0** produces the reference form.

### GH block: geometry

All six inputs range from **−10 to 10**.

| Input | Effect |
| --- | --- |
| `u` | Right-wing length and window count: 1 / 3 / 7 per row at −10 / 0 / 10. |
| `v` | Diameters of the sphere tower's shaft, sphere, collars and tip. |
| `w` | Sphere-tower height; nominal factor from 0.6 to 1.4. |
| `x` | Central facade height and storey count: 2 / 5 / 9 storeys. |
| `y` | Size of the colored boxes and yellow foot cylinder; connections stay aligned. |
| `z` | Left wing: 1 / 5 / 13 fins and the size of the half-cylinders. |

**Output:** `a` contains a flat list of Breps; `out` displays messages. Editable Rhino objects are also created on five material layers under `CDF_Composition`.

Optional module settings: `scale=1.0` for overall scale, `origin=(0, 0, 0)` for translation and `seed=100` for reproducible size variations of `v` and `y`.

---

## Assignment 02.1 · Sarcophyton

| Low rosette | Tall stalk |
| --- | --- |
| ![Sarcophyton with a low, spreading crown](assignments/02/renders/Coral_Flat.png) | ![Sarcophyton with a tall stalk and folded crown](assignments/02/renders/Coral_Tall.png) |

Spatial spline profiles are lofted into a stalk and folded crown with a curled rim. Use `form` to vary the silhouette and `stage` to inspect the curves that build the final surfaces.

### GH block: geometry

The table maps the script inputs to `assignment_02_1.geometry(...)`. Defaults are from the Python API; numeric controls range from **0 to 10** unless noted.

| GH input | Parameter | Default | Effect |
| --- | --- | --- | --- |
| `a` | `seed` | 1 | Reproducible asymmetry; −1,000,000 to 1,000,000, including fractional values. |
| `b` | `form` | 5 | 0 = low rosette, 5 = compact coral, 10 = tall, narrow stalk. |
| `c` | `radius` | 5 | Crown reach without changing neck or stalk thickness; 5 is neutral. |
| `d` | `stem` | 0 | Lower-stalk fullness; 0 retains the baseline form. |
| `e` | `edges` | 5 | Foot rounding and width of the shoulder transition. |
| `f` | `height` | 5 | Crown elevation, not total model height. |
| `g` | `width` | 5 | Scaling along world X; 5 is neutral. |
| `h` | `depth` | 5 | Scaling along world Y; 5 is neutral. |
| `i` | `bulb` | 5 | Fullness of the central attachment region. |
| `j` | `lobe_density` | 5 | Maps 0–10 to 4–20 primary lobes. |
| `k` | `lobe_strength` | 6 | Strength of the primary folds. |
| `l` | `growth_shape` | 6 | Controls how the folds develop toward the rim. |
| `m` | `saddle_amp` | 4 | Strength of the broad saddle shape and crown inclination. |
| `n` | `z_gravity` | 3 | Vertical bending from −10 to 10; positive bends down, negative up. |
| `o` | `tilt` | 1 | Stalk and crown inclination. |
| `p` | `curl` | 6 | How far the outer margins curl back. |
| `q` | `thickness` | 4 | Tissue thickness; remains positive even at 0. |
| `r` | `stage` | 9 | Integer 1–9; selects construction curves or final lofts. |
| `s` | `color` | Built-in palette | Color swatch for the crown; the other parts use lighter or darker shades. |

### Construction stages

| Stage | Shows |
| --- | --- |
| 1 | Crown core rings |
| 2 | Crown core rings and crown guides |
| 3 | Crown guides with full crown sections |
| 4 | Crown sections only |
| 5 | Crown sections and stem guides |
| 6 | Crown sections, stem guides and stem sections |
| 7 | Crown and stem sections only |
| 8 | Loft profiles |
| 9 | Lofted surfaces only (final form) |

| Stage 1 | Stage 2 | Stage 3 |
| --- | --- | --- |
| ![Stage 1: crown core rings](assignments/02/renders/Coral_Stage_1.png) | ![Stage 2: crown core rings and guides](assignments/02/renders/Coral_Stage_2.png) | ![Stage 3: crown guides and full crown sections](assignments/02/renders/Coral_Stage_3.png) |
| **Stage 5** | **Stage 8** | |
| ![Stage 5: crown sections and stem guides](assignments/02/renders/Coral_Stage_5.png) | ![Stage 8: loft profiles of crown and stem](assignments/02/renders/Coral_Stage_8.png) | |

**Output:** Rhino objects are synchronized under `CDF_Sarcophyton`. The final surface has an open base, and extreme folds can self-intersect.

---

## Assignment 02.2 · Truchet tiles

| Tile field | Tile pattern variant |
| --- | --- |
| ![Truchet tile field](assignments/02/renders/Tiles.png) | ![Truchet pattern variant](assignments/02/renders/Tiles_Pattern.png) |

Two tile orientations connect edge midpoints with quarter circles or deformed curves on a square grid in the XY plane. Ten layout algorithms arrange the orientations, and optional fills color individual tiles or connected motif regions.

### GH block: tiles

Input names below match the labels on the connected Grasshopper sliders, color swatches and toggles. Defaults are from the Python API.

| GH input | Default | Effect |
| --- | --- | --- |
| `size` | 1 | Grid size, 1–20 tiles along each side. |
| `tile_size` | 1 | Tile size: 1–10 corresponds to 5–50 model units per side. |
| `tile_linewidth` | 1 | Grid print width in mm: positive input divided by 10. |
| `line_linewidth` | 1 | Motif print width in mm: positive input divided by 10. |
| `line_curve` | 0 | Curve deformation, 0–10; 0 gives exact quarter circles. |
| `seed` | 0 | Reproducible curve variation, 0–10; also seeds random runs and region shades. |
| `algorithm` | 1 | Layout algorithm, 1–10 (see below). |
| `tile_line` | Black | Grid line color swatch. |
| `line` | Black | Motif line color swatch. |
| `background` | Light gray | Color swatch for background fills. |
| `background` | `False` | Toggle to enable background fills. |
| `fill_patterns` | `False` | Shade connected motif regions instead of whole tiles. Requires the `background` toggle on and `pattern_distinction` off. |
| `pattern_distinction` | `False` | Use a black grid and blue/red motifs. If fills are enabled, fill whole tiles by orientation and ignore `fill_patterns`. |
| `contrast` | 4 | Fill contrast, 0–10: increases shade variation with `fill_patterns` or darkens fills with `pattern_distinction`. |
| `transparency` | 0 | Fill transparency, 0–10: 0 is opaque, 10 omits fills. Lines are unaffected. |

| Algorithm | Layout |
| --- | --- |
| 1 | Checkerboard |
| 2 | Vertical stripes |
| 3 | Horizontal stripes |
| 4 | Diagonal bands |
| 5 | Square rings |
| 6 | Single blue tiles alternating with growing red runs |
| 7 | Alternating blue/red runs of paired lengths |
| 8 | Alternating runs of increasing length |
| 9 | Alternating runs with Fibonacci lengths |
| 10 | Alternating runs with seeded random lengths |

Run-based layouts (6–10) continue across row breaks. With `fill_patterns` active, connected motifs are filled across tile boundaries rather than being cut by the grid.

**Output:** Grid lines, motif curves and optional solid hatches are synchronized under `CDF_Tiles`. Print-width display is enabled automatically; line widths are print settings, not geometric thicknesses.

---

## Assignment 03 · Material Sand

| Step 1 – first layer drained | Step 2 – second layer poured on top |
| --- | --- |
| ![Step 1: upper box with perforated plate and funnels above a lower box with a field of sand piles](assignments/03/renders/Step_1.png) | ![Step 2: second, magenta sand layer drained through another plate onto the first layer](assignments/03/renders/Step_2.png) |

![Side view: white sand piles of step 1 with the magenta layer of step 2 filling the valleys between them](assignments/03/renders/Side_view.png)

Sand drains from an upper box through a perforated plate into a lower box. In the upper box it forms funnels above the openings; below each opening it builds a pile at the **angle of repose**, with an optional crater at the top. Several **steps** pour successive sand layers – each with its own plate, sand height and colour – onto the layers before them, so the lower box records the sequence of experiments (side view above).

The lower floor is at `z = 0`, the perforated plate at `z = height`. Upper boxes stand in a row along Y; the box of the current `step` sits above the lower box, earlier boxes have moved on to −Y, later ones wait at +Y.

### GH block: geometry

The block calls `assignment_03.experiment(...)`. Ranges in the table are those of the connected GH sliders and value lists; lengths are in model units.

**Openings**

| GH input | Range / values | Effect |
| --- | --- | --- |
| `layout` | `none` / `single` / `grid` / `random` | Arrangement of the openings; `none` uses only `cut_geos`. |
| `param_1`, `param_2` | −1 to 1 | `single`: X/Y position of the hole. `grid`: 1–5 holes along X/Y. `random`: `param_1` sets 1–24 holes, `param_2` is ignored. |
| `diameter` | 0–5 | Nominal hole diameter; widens the crater without changing its depth. |
| `hole_size` | `uniform` / `random` | `random`: each opening gets 50–100 % of `diameter`. |
| `seed` | 1–20 | Reproducible random placement and hole sizes. |
| `cut_geos` | Geometry, optional (Tree Access) | Custom cuts in addition to the layout; branch N holds the cuts of step N. Closed circles are cut as drawn, other curves become slots, points become holes. Cuts must lie within 0.1 m of the plate or World XY. |

**Box and sand**

| GH input | Range / values | Effect |
| --- | --- | --- |
| `length`, `width` | 1–100 | Box footprint along X and Y. |
| `height` | 1–20 | Height of each box; also the plate height above the lower floor. |
| `wall_height` | 0–20 | Height of the transparent walls (capped at `height`; 0 = no walls). |
| `angle` | 1–45 | Angle of repose in degrees. |
| `time` | 0–1 | Drain progress of the current step: 0 = all sand above, 1 = fully drained. |
| `sand_heights` | 0 to `height`, one per step (List Access) | Initial sand height in each upper box; a shorter list repeats its last value. The sum must fit into the lower box. |

**Steps**

| GH input | Range / values | Effect |
| --- | --- | --- |
| `steps` | ≥ 1 | Number of upper boxes / sand layers. |
| `step` | 1 to `steps` + 1 | Box above the lower box. Earlier steps are drained, later ones still full. `steps + 1` moves all boxes past; `time` then runs through all steps in turn. |
| `distance` | 1–40 | Gap between neighbouring upper boxes along Y. |

**Display and performance**

| GH input | Range / values | Effect |
| --- | --- | --- |
| `method` | `Mesh` / `Brep` / `SubD` | Sand as exact preview meshes, smooth NURBS solids or smooth closed SubDs. All use the same height field. |
| `resolution` | 0–10 | Grid density from 64 to 256 base intervals along the longer side; also the control-net density of Breps and SubDs. |
| `crater` | 0–10 | Strength of the craters on the lower piles; at 0 the peaks are slightly rounded. |
| `rounding` | 0–10 (default 3) | Rounding of the upper funnel tips and of the lower peaks at `crater = 0`. The GH slider reaches 20; values above 10 are clamped. |
| `wall_color`, `floor_color` | Colour swatch | Layer and material colour of walls and floors / plates. |
| `sand_colors` | Colour swatches, one per step (List Access) | Colour of each sand layer; missing entries keep the default sand colour. |
| `update` | Toggle, optional | `False` pauses the block and leaves the Rhino document untouched; `True` (or unconnected) rebuilds on every change. |

With `ghenv=ghenv` the block switches `cut_geos` to Tree Access and `sand_colors` / `sand_heights` to List Access automatically and restarts the solution once.

**Output:** `out` reports the last run time of each `method`, so Mesh, Brep and SubD can be compared. Rhino objects are synchronized under `CDF_SandPile`:

| Layer | Content |
| --- | --- |
| `Lower_Box::Walls`, `Lower_Box::Floor` | Shared lower box |
| `Lower_Box::Sand_k` | Sand layer of step k in the lower box |
| `Step_k::Walls_k`, `Step_k::Floor_k` | Upper box k and its perforated plate |
| `Step_k::Sand_k` | Remaining sand in upper box k |

Empty layers of earlier versions or removed steps are deleted. `geometry(...)` and `cache(...)` remain available for a single sand pile.

---

## Shared GH block: view

[view_tools.py](src/cdf/view_tools.py) saves and restores the camera and exports the visible scene as a PNG. The block can be used independently of any assignment.

| Input | Meaning |
| --- | --- |
| `s_view` | Button: save the current view (`getview()`). |
| `r_view` | Button: restore the saved view (`setview()`). |
| `c_path` | Absolute export folder on your computer. |
| `c_export` | Button: export a PNG (`caputreview(...)`). |
| `c_back` | `True`: transparent background; `False`: use the background color. |
| `c_color` | GH background color when `c_back=False`. |
| `c_res` | Positive print resolution in dpi, default 300; sets the pixel width together with `c_size`. |
| `c_border` | Border around the cropped image, 0–10,000 whole pixels; ignored when `c_cut=False`. |
| `c_cut` | Optional, default `True`: fit and crop to the content plus `c_border`; `False`: export exactly the current viewport framing with the viewport's aspect ratio. |
| `c_size` | Optional final image width in cm (including `c_border`); pixel width = `c_size` / 2.54 × `c_res`. Unconnected: viewport pixel scale. |

**Output:** `out` displays file paths and messages. Camera data is saved as `view.json` beside the module by default; save a view before restoring it for the first time.

Export uses a **Rhino model viewport, not a layout**, fits the visible scene and crops the image with the requested border (with `c_cut=False`, the current framing is exported uncropped instead). Hidden objects remain hidden; GH preview is included where it provides extents. Without `c_size`, capture uses the viewport's pixel dimensions. With `c_size` and an image larger than the viewport, the view is captured three times with differently placed frames and combined by a per-pixel median, which removes the seams of Rhino's internal render tiles; shading stays consistent and line widths scale with the image. Cropped exports exclude ground-plane shadows. The camera and ground-plane state are restored afterward. Files are named `ViewCapture_YYMMDD_HHMMSS.png`; existing files are not overwritten.

## Additional resources

- [assignments/](assignments/): GH assignments and render images in their respective `renders` subfolders.
- [src/cdf/](src/cdf/): Geometry, layer, sand, utility and viewport modules.
- [exercises/](exercises/): Exercises covering Python, geometry, algorithmic design and material processes.
- [sessions-slides/](sessions-slides/): Lecture and course slides.
- [docs/](docs/): Instructions for forking and submitting via GitHub.
