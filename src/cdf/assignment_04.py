"""Clay modelling box for Rhino 8 / Grasshopper Python 3.

Grasshopper Python 3 component; no input needs a Type Hint. ``tools`` and
``toolpaths``: List Access (``ghenv`` sets it automatically), all other
inputs Item Access. Outputs: ``out`` (report) and ``geo`` (preview)::

    from cdf import assignment_04 as clay
    out, geo = clay.experiment(
        length, width, wall_height, clay_height, tools, toolpaths,
        show_tools, show_paths, show_path_tools, cut, show_cut, path_resolution,
        time, seed, method,
        wall_color, floor_color, clay_color, update, cache, ghenv,
    )

The box starts with a corner at 0,0,0 and extends in positive X, Y and Z:
``length`` along X, ``width`` along Y, walls ``wall_height`` high (0: no
walls). ``clay_height`` (>= 0, it may exceed the walls) fills the box from
(0, 0, 0) to (length, width, clay_height) with a closed Brep block of clay.
Floor and walls stand a tiny clearance outside it (against flickering
render faces), so the clay keeps the exact box coordinates.
``tools`` takes the outputs of tool blocks, ``toolpaths`` those of toolpath
blocks (see ``tool_management``); every toolpath needs a tool with its
``tool_num``. Boolean Toggles (unconnected = True): ``show_tools`` shows
the tools (profile, tcp, axis), ``show_paths`` the toolpaths and
``show_path_tools`` the tool at the start and the end of every toolpath in
its plane (with the plane as a cross of arrows). Tools, their toolpaths and
path tools get the colour of the tool, the tcp is black.
``cut`` (Boolean Toggle, unconnected = False): every toolpath with a
connected tool cuts its cutter (``tool_management.cutter``: a loft through
the tool along the path) out of the clay by a Boolean difference.
``path_resolution`` (whole number >= 0, unconnected = 23) is the number of
tool positions between start and end of every cutter; 0: start and end
only (a straight path with constant angles always uses start and end only;
a closed path, whose start and end coincide, needs at least 2 and is
skipped with a warning otherwise).
``show_cut`` (Boolean Toggle, unconnected = False) shows the cutters,
transparent in the colour of their tool.
``wall_color``, ``floor_color`` and ``clay_color`` (e.g. Colour Swatches,
optional) set the layer and material colour of walls, floor and clay. The
alpha of every colour (also of the tools) sets the material transparency
(Rendered mode; curves have no material transparency). Unconnected walls
are 82 % transparent, everything else opaque; cutters are 60 % more
transparent than their tool.
``update`` (Boolean Toggle, optional): True (or unconnected) rebuilds the
geometry on every change of the other inputs; False leaves the Rhino
document and the outputs as they are until it is set to True again.
``cache`` (Boolean Toggle, optional): True (or unconnected) caches all
shown geometry in the Rhino document and hides the Grasshopper preview;
False removes the cached objects and shows only the Grasshopper preview of
``geo``. Layers below CDF_Clay: Box::Walls, Box::Floor, Clay,
Tools::Tool_n::Profile, ::TCP, ::Axis, Toolpaths::Tool_n::Paths,
::Path_Tools, ::Cutters and Toolpaths::Axes::X, ::Y, ::Z (start and end
planes).
``time``, ``seed`` and ``method`` are accepted but have no function yet.
Use the "Rendered" display mode for transparent walls.
"""

from time import perf_counter

import Rhino.Geometry as rg
from System import Array

from . import material_tools as mt
from . import tool_management as tm

_ROOT = tm.ROOT
_WALL_COLOR = (174, 193, 192)
_FLOOR_COLOR = (132, 135, 132)
_CLAY_COLOR = (178, 116, 84)
_TCP_COLOR = (0, 0, 0)
_PATH_COLOR = (235, 125, 35)  # toolpaths without a connected tool
_WALL_TRANSPARENCY = 0.82  # walls without wall_color
_CUTTER_TRANSPARENCY = 0.6  # of cutters of an opaque tool
_AXIS_COLORS = {"x": (220, 50, 50), "y": (60, 170, 60), "z": (50, 90, 220)}

# Inputs whose access ``ghenv`` sets automatically.
_ACCESS = {"tools": "list", "toolpaths": "list"}

_LAST = {}  # last outputs per component, returned while update is False


def _box(length, width, wall_height, clearance, tolerance):
    """([floor Brep], [wall Breps]) of the box from 0,0,0 to (length, width,
    wall_height), widened by ``clearance`` on all sides. No walls at or
    below the tolerance."""
    corners = [rg.Point3d(x, y, 0) for x, y in (
        (-clearance, -clearance), (length + clearance, -clearance),
        (length + clearance, width + clearance), (-clearance, width + clearance))]
    floor = [rg.Brep.CreateFromCornerPoints(*corners, tolerance)]
    walls = []
    if wall_height > tolerance:
        lift = rg.Vector3d(0, 0, wall_height)
        for i in range(4):
            low, high = corners[i], corners[(i + 1) % 4]
            walls.append(rg.Brep.CreateFromCornerPoints(
                low, high, high + lift, low + lift, tolerance))
    if not all(face is not None and face.IsValid for face in floor + walls):
        raise RuntimeError("Could not create the box faces.")
    return floor, walls


def _overlap(a, b):
    """Whether two bounding boxes overlap."""
    return (a.Min.X <= b.Max.X and b.Min.X <= a.Max.X and a.Min.Y <= b.Max.Y
            and b.Min.Y <= a.Max.Y and a.Min.Z <= b.Max.Z and b.Min.Z <= a.Max.Z)


def _cut(clay, cutters, tolerance, ghenv):
    """Clay Breps minus the cutters that reach it (one Boolean difference)."""
    box = clay[0].GetBoundingBox(True)
    hits = [cutter for cutter in cutters if _overlap(box, cutter.GetBoundingBox(True))]
    if not hits:
        return clay
    result = rg.Brep.CreateBooleanDifference(Array[rg.Brep](clay), Array[rg.Brep](hits),
                                             tolerance)
    if result is None or len(result) == 0:
        mt.warn(ghenv, "The Boolean difference gave no clay (it failed or everything "
                "was cut away); the clay is shown uncut.")
        return clay
    return list(result)


def _tool_layers(tool_set, paths, cutters, show_tools, show_paths, show_path_tools, cache):
    """(groups, palette, preview, transparencies) of tools, toolpaths, path tools and the
    ``cutters`` ({tool num: [Brep]}, empty unless shown).

    Tool axes and the axes of the end planes are lines; the cache draws them
    with an arrowhead at their end.

    Groups and palette entries exist only for non-empty layers; axis crosses
    of the end planes are only built for the cache (the preview shows the
    planes themselves).
    """
    groups, palette, preview, clear = {}, {}, [], {}

    def add(key, name, shapes, rgb, transparency=0.0):
        if shapes:
            groups[key] = shapes
            palette[key] = (name, rgb, 0, 0)
            preview.extend(shapes)
            if transparency > 0:
                clear[key] = transparency

    if show_tools:
        for num, tool in tool_set.items():
            base = f"Tools::Tool_{num}::"
            clear_tool = 1 - _alpha(tool)
            add(f"tool_{num}_profile", base + "Profile", [tool.profile], tool.color, clear_tool)
            add(f"tool_{num}_tcp", base + "TCP", [rg.Point(tool.tcp)], _TCP_COLOR)
            add(f"tool_{num}_axis", base + "Axis",
                [rg.LineCurve(tool.tcp, tool.tcp + tool.axis)], tool.color, clear_tool)

    by_tool = {}
    for path in paths:
        by_tool.setdefault(path.tool_num, []).append(path)
    axes = {key: [] for key in _AXIS_COLORS}
    for num, group in by_tool.items():
        tool = tool_set.get(num)
        rgb = _PATH_COLOR if tool is None else tool.color
        alpha = 1.0 if tool is None else _alpha(tool)
        base = f"Toolpaths::Tool_{num}::"
        if show_paths:
            add(f"paths_{num}", base + "Paths", [path.path for path in group], rgb, 1 - alpha)
        if show_path_tools and tool is not None:
            size = 0.5 * tool.profile.GetBoundingBox(True).Diagonal.Length or 1.0
            copies = []
            for path in group:
                for plane in tm.end_frames(path):
                    copies.append(tm.place_tool(tool, plane))
                    if cache:
                        for key in axes:
                            direction = getattr(plane, key.upper() + "Axis") * size
                            axes[key].append(rg.LineCurve(plane.Origin, plane.Origin + direction))
                    else:
                        preview.append(plane)
            add(f"path_tools_{num}", base + "Path_Tools", copies, rgb, 1 - alpha)
        add(f"cutters_{num}", base + "Cutters", cutters.get(num), rgb,
            1 - (1 - _CUTTER_TRANSPARENCY) * alpha)
    for key, rgb in _AXIS_COLORS.items():
        add(f"axes_{key}", f"Toolpaths::Axes::{key.upper()}", axes[key], rgb)
    return groups, palette, preview, clear


def _alpha(tool):
    """Alpha of a tool (tools of earlier module versions are opaque)."""
    return getattr(tool, "alpha", 1.0)


def experiment(length, width, wall_height, clay_height, tools=None, toolpaths=None,
               show_tools=True, show_paths=True, show_path_tools=True, cut=False,
               show_cut=False, path_resolution=None, time=None,
               seed=None, method=None, wall_color=None, floor_color=None,
               clay_color=None, update=True, cache=True, ghenv=None, *, doc=None,
               force=False):
    """Build box, clay, tools and toolpaths, cache or preview them;
    return (report, geometry).

    ``time``, ``seed`` and ``method`` have no function yet.
    """
    cache_id = mt.component_id(ghenv, "assignment04")
    if not mt.flag(update):
        # Paused: neither solve nor touch the document; setting update to
        # True again re-solves the component with the current inputs.
        report, geometry = _LAST.get(cache_id, ("", []))
        report = "Update paused (update = False).\n" + report
        print(report)
        return report, geometry

    from . import layer

    mt.set_access(ghenv, _ACCESS)
    start = perf_counter()
    doc = layer._document(doc)
    tolerance = doc.ModelAbsoluteTolerance
    length, width, wall_height, clay_height = (
        mt.number(value, name) for name, value in zip(
            "length width wall_height clay_height".split(),
            (length, width, wall_height, clay_height),
        )
    )
    if min(length, width) <= tolerance:
        raise ValueError("Box dimensions must exceed the Rhino tolerance.")
    if min(wall_height, clay_height) < 0:
        raise ValueError("wall_height and clay_height must not be negative.")

    tool_set = tm.read_tools(tools)
    paths = tm.read_toolpaths(toolpaths)
    missing = sorted({path.tool_num for path in paths} - set(tool_set))
    if missing:
        mt.warn(ghenv, "toolpaths use tools that are not connected to tools: "
                + ", ".join(map(str, missing)))

    # Walls and floor stand a small clearance outside the clay, so their
    # render faces do not coincide with the clay faces.
    clearance = min(0.01 * min(length, width),
                    max(2 * tolerance, 1e-4 * max(length, width)))
    floor, walls = _box(length, width, wall_height, clearance, tolerance)
    clay = []
    if clay_height > tolerance:
        bottom = min(clearance, 0.5 * clay_height)
        clay.append(rg.BoundingBox(rg.Point3d(0, 0, bottom),
                                   rg.Point3d(length, width, clay_height)).ToBrep())

    cut, show_cut = mt.flag(cut, False), mt.flag(show_cut, False)
    cutters = {}
    if cut or show_cut:
        between = (tm.PATH_RESOLUTION if path_resolution is None
                   else mt.integer(path_resolution, "path_resolution", 0))
        for path in paths:
            tool = tool_set.get(path.tool_num)
            if tool is None:
                continue
            try:
                body = tm.cutter(path, tool, tolerance, between)
            except ValueError as error:
                mt.warn(ghenv, str(error))
                continue
            cutters.setdefault(path.tool_num, []).append(body)
    if cut and clay and cutters:
        clay = _cut(clay, [c for group in cutters.values() for c in group], tolerance, ghenv)

    cache = mt.flag(cache)
    groups, palette, tool_preview, transparencies = _tool_layers(
        tool_set, paths, cutters if show_cut else {}, mt.flag(show_tools),
        mt.flag(show_paths), mt.flag(show_path_tools), cache)
    if cache:
        groups.update(walls=walls, floor=floor, clay=clay)
        box_colors = {  # key: (layer, input, name, default rgb, default alpha, shine, reflection)
            "walls": ("Box::Walls", wall_color, "wall_color", _WALL_COLOR,
                      1 - _WALL_TRANSPARENCY, 70, 0.08),
            "floor": ("Box::Floor", floor_color, "floor_color", _FLOOR_COLOR, 1.0, 20, 0),
            "clay": ("Clay", clay_color, "clay_color", _CLAY_COLOR, 1.0, 30, 0.02),
        }
        for key, (name, value, label, default, alpha, shine, reflection) in box_colors.items():
            rgb, alpha = mt.color_alpha(value, label, default, alpha)
            palette[key] = (name, rgb, shine, reflection)
            if alpha < 1:
                transparencies[key] = 1 - alpha
        layer.cache_geometry(
            groups, cache_id, doc=doc, force=force, palette=palette, root=_ROOT,
            transparencies=transparencies,
            shadowless=[key for key in groups if key == "walls" or key.startswith("cutters_")],
            arrows=[key for key in groups if key.endswith("_axis") or key.startswith("axes_")],
        )
        names = [name for name, *_ in palette.values()]
    else:
        layer.clear_cache(cache_id, doc, root=_ROOT)
        names = []
    # Layers of removed tools or hidden groups.
    mt.remove_unused_layers(doc, _ROOT, names)
    mt.show_preview(ghenv, not cache)

    report = (f"Clay box {length:g} x {width:g} x {wall_height:g}, clay height "
              f"{clay_height:g}, {len(tool_set)} tool(s), {len(paths)} toolpath(s), "
              f"{sum(map(len, cutters.values())) if cut else 0} cut(s), "
              f"{'cached' if cache else 'preview only'}: {perf_counter() - start:.3f} s")
    geometry = walls + floor + clay + tool_preview
    _LAST[cache_id] = (report, geometry)
    print(report)
    return report, geometry
