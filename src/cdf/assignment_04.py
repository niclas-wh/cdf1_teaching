"""Clay modelling box for Rhino 8 / Grasshopper Python 3.

Grasshopper Python 3 component; no input needs a Type Hint. ``tools`` and
``toolpaths``: List Access (``ghenv`` sets it automatically), all other
inputs Item Access. Outputs: ``out`` (report) and ``geo`` (preview)::

    from cdf import assignment_04 as clay
    out, geo = clay.experiment(
        length, width, wall_height, clay_height, clay_geo, tools, toolpaths,
        show_tools, show_tool_vol, show_paths, show_path_tools, cut, show_cut,
        path_resolution, time, wall_color, floor_color, clay_color, cut_color,
        update, cache, ghenv, carving_rests,
    )

The box starts with a corner at 0,0,0 and extends in positive X, Y and Z:
``length`` along X, ``width`` along Y, walls ``wall_height`` high (0: no
walls). ``clay_height`` (>= 0, it may exceed the walls) fills the box from
(0, 0, 0) to (length, width, clay_height) with a closed Brep block of clay.
Floor and walls stand a tiny clearance outside it (against flickering
render faces), so the clay keeps the exact box coordinates.
``clay_geo`` (optional): external clay, closed Breps or meshes (also
extrusions or referenced Rhino objects). Then no box is drawn and the box
inputs are ignored; with any mesh all clay is cut as meshes.
``tools`` takes the outputs of tool blocks (a closed curve, optionally
revolved into a solid, or a closed solid Brep used directly), ``toolpaths``
those of toolpath blocks (see ``tool_management``); ``path_geo`` may be a
curve or a point for a stationary tool placement. Point toolpaths need a
volume tool to cut. Every toolpath needs a tool with its ``tool_num``.
Boolean Toggles (unconnected = True):
``show_tools`` shows profiles and tool frames, ``show_tool_vol`` shows
generated or directly supplied solids, ``show_paths`` shows toolpaths and
``show_path_tools`` shows the tool at each path end and, while it cuts, at
its current position, each in its plane (with the plane as a cross of arrows).
Tools, their toolpaths and path tools get the colour of the tool, the tcp
is black.
``cut`` (Boolean Toggle, unconnected = False): every toolpath with a
connected tool cuts its cutter (``tool_management.cutter``: a loft through
the tool along the path, or a union of positioned copies for a directly
supplied solid) out of the
clay by a Boolean difference; clay faces on a cutter form the cut faces.
``path_resolution`` (whole number >= 0, unconnected = 23) is the number of
tool positions between start and end of every cutter; 0: start and end
only (a straight path with constant angles uses just those two positions
for profile tools). Copies of a directly supplied solid must overlap into
one closed cutter, so increase the resolution if needed. A closed path,
whose start and end coincide, needs at least 2 and is skipped with a warning
otherwise.
``time`` (0-1 in steps of 0.01, unconnected = 1): the toolpaths cut one
after the other in input order at constant speed (shares of time
proportional to their lengths); 0: no cut yet, 1: all cuts done. Complete
cutters and the clay after complete toolpaths are kept between solutions,
so moving ``time`` only repeats the cut of the current toolpath. Point
placements have zero duration and are applied when the timeline reaches them.
``show_cut`` (Boolean Toggle, unconnected = False) shows the cutters (up
to ``time``), transparent in the colour of their tool.
``carving_rests`` (Boolean Toggle, unconnected = False) shows all pieces
of carved clay when True. When False, only the largest-volume piece and its
cut faces are kept.
``wall_color``, ``floor_color``, ``clay_color`` and ``cut_color`` (e.g.
Colour Swatches, optional) set the layer and material colour of walls,
floor, clay and cut faces. The alpha of every colour (also of the tools)
sets the material transparency (Rendered mode; curves have no material
transparency). Unconnected walls are 82 % transparent, everything else
opaque; cutters are 60 % more transparent than their tool.
``update`` (Boolean Toggle, optional): True (or unconnected) rebuilds the
geometry on every change of the other inputs; False leaves the Rhino
document and the outputs as they are until it is set to True again.
``cache`` (Boolean Toggle, optional): True (or unconnected) caches all
shown geometry in the Rhino document and hides the Grasshopper preview;
False removes the cached objects and shows only the Grasshopper preview of
``geo``. Layers below CDF_Clay: Box::Walls, Box::Floor, Clay::Body,
Clay::Cut, Tools::Tool_n::Profile, ::Volume, ::TCP, ::Axis,
Toolpaths::Tool_n::Paths, ::Path_Tools, ::Cutters and Toolpaths::Axes::X,
::Y, ::Z (tool planes).
Use the "Rendered" display mode for transparent walls.
"""

from time import perf_counter

import Rhino.Geometry as rg
from System import Array, Int32

from . import material_tools as mt
from . import tool_management as tm

_ROOT = tm.ROOT
_WALL_COLOR = (174, 193, 192)
_FLOOR_COLOR = (132, 135, 132)
_CLAY_COLOR = (178, 116, 84)
_CUT_COLOR = (205, 150, 115)
_TCP_COLOR = (0, 0, 0)
_PATH_COLOR = (235, 125, 35)  # toolpaths without a connected tool
_WALL_TRANSPARENCY = 0.82  # walls without wall_color
_CUTTER_TRANSPARENCY = 0.6  # of cutters of an opaque tool
_AXIS_COLORS = {"x": (220, 50, 50), "y": (60, 170, 60), "z": (50, 90, 220)}

# Inputs whose access ``ghenv`` sets automatically.
_ACCESS = {"tools": "list", "toolpaths": "list"}

_LAST = {}  # last outputs per component, returned while update is False
_MEMO = {}  # complete cutters and cut clay per component, see _memo

# Interior sample points of a face (u, v in eighths), nearest to the middle first.
_GRID = sorted(((i, j) for i in range(1, 8) for j in range(1, 8)),
               key=lambda p: (p[0] - 4) ** 2 + (p[1] - 4) ** 2)


# =============================================================================
# Box and clay
# =============================================================================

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


def _to_mesh(brep):
    """One render-quality mesh of a Brep."""
    mesh = rg.Mesh()
    for part in rg.Mesh.CreateFromBrep(brep, rg.MeshingParameters.QualityRenderMesh) or []:
        mesh.Append(part)
    return mesh


def _external_clay(items, ghenv):
    """Clay of ``clay_geo``: all Breps, or all meshes if there is any mesh."""
    if any(isinstance(item, rg.Mesh) for item in items):
        items = [item if isinstance(item, rg.Mesh) else _to_mesh(item) for item in items]
        closed = all(item.IsClosed for item in items)
    else:
        closed = all(item.IsSolid for item in items)
    if not closed:
        mt.warn(ghenv, "clay_geo is not closed; the Boolean difference may fail.")
    return items


# =============================================================================
# Cutting
# =============================================================================

class _Cutter:
    """A cutter Brep with its bounding box and (made once, on demand) mesh."""

    __slots__ = ("brep", "box", "_mesh")

    def __init__(self, brep):
        self.brep, self.box, self._mesh = brep, brep.GetBoundingBox(True), None

    def mesh(self):
        if self._mesh is None:
            self._mesh = _to_mesh(self.brep)
        return self._mesh


def _overlap(a, b, margin=0.0):
    """Whether two bounding boxes overlap (``b`` grown by ``margin``)."""
    return (a.Min.X <= b.Max.X + margin and b.Min.X - margin <= a.Max.X
            and a.Min.Y <= b.Max.Y + margin and b.Min.Y - margin <= a.Max.Y
            and a.Min.Z <= b.Max.Z + margin and b.Min.Z - margin <= a.Max.Z)


def _difference(clay, cutters, tolerance):
    """(clay minus the cutters that reach it, success); one Boolean difference."""
    boxes = [item.GetBoundingBox(True) for item in clay]
    hits = [c for c in cutters if any(_overlap(box, c.box) for box in boxes)]
    if not clay or not hits:
        return clay, True
    if isinstance(clay[0], rg.Mesh):
        result = rg.Mesh.CreateBooleanDifference(Array[rg.Mesh](clay),
                                                 Array[rg.Mesh]([c.mesh() for c in hits]))
    else:
        result = rg.Brep.CreateBooleanDifference(Array[rg.Brep](clay),
                                                 Array[rg.Brep]([c.brep for c in hits]),
                                                 tolerance)
    if result is None or len(result) == 0:
        if len(hits) == 1:
            return clay, False
        # Fallback: one cutter after the other, failing cutters are skipped.
        ok = True
        for cutter in hits:
            clay, done = _difference(clay, [cutter], tolerance)
            ok = ok and done
        return clay, ok
    return list(result), True


def _largest_piece(clay):
    """Keep the one clay piece with the greatest enclosed volume."""
    if len(clay) < 2:
        return clay
    largest, largest_volume = None, float("-inf")
    for item in clay:
        properties = rg.VolumeMassProperties.Compute(item)
        if properties is None:
            raise RuntimeError("Could not compute the volume of a carved clay piece.")
        try:
            volume = properties.Volume
        finally:
            properties.Dispose()
        if volume > largest_volume:
            largest, largest_volume = item, volume
    return [largest]


def _touches(point, cutters, mesh, limit):
    """Whether ``point`` lies within ``limit`` of one of the cutters."""
    for cutter in cutters:
        box = cutter.box
        if (box.Min.X - limit <= point.X <= box.Max.X + limit
                and box.Min.Y - limit <= point.Y <= box.Max.Y + limit
                and box.Min.Z - limit <= point.Z <= box.Max.Z + limit):
            target = cutter.mesh() if mesh else cutter.brep
            if point.DistanceTo(target.ClosestPoint(point)) <= limit:
                return True
    return False


def _face_point(face):
    """A point inside a trimmed Brep face, None for a sliver. A grid on the
    surface finds it fast; a face trimmed to a narrow strip of its surface
    (e.g. a cut face of a loft) is meshed instead."""
    u, v = face.Domain(0), face.Domain(1)
    for i, j in _GRID:
        a, b = u.ParameterAt(i / 8), v.ParameterAt(j / 8)
        if face.IsPointOnFace(a, b) == rg.PointFaceRelation.Interior:
            return face.PointAt(a, b)
    meshes = rg.Mesh.CreateFromBrep(face.DuplicateFace(False),
                                    rg.MeshingParameters.FastRenderMesh)
    for mesh in meshes or ():
        if mesh.Faces.Count:
            # The centre of a mesh face, pulled back onto the surface.
            found, a, b = face.ClosestPoint(mesh.Faces.GetFaceCenter(0))
            if found:
                return face.PointAt(a, b)
    return None


def _mesh_part(mesh, faces):
    """Copy of ``mesh`` with only the faces with the indices ``faces``."""
    part = mesh.DuplicateMesh()
    drop = sorted(set(range(mesh.Faces.Count)).difference(faces))
    if drop:
        part.Faces.DeleteFaces(Array[Int32](drop), True)
    return part


def _split(clay, cutters, tolerance):
    """(body, cut faces) of cut clay: faces lying on a cutter are cut faces."""
    body, cut = [], []
    limit = 10 * tolerance
    for item in clay:
        box = item.GetBoundingBox(True)
        near = [c for c in cutters if _overlap(box, c.box, limit)]
        mesh = isinstance(item, rg.Mesh)
        if not near:
            on = []
        elif mesh:
            on = [i for i in range(item.Faces.Count)
                  if _touches(item.Faces.GetFaceCenter(i), near, True, limit)]
        else:
            on = []
            for face in item.Faces:
                point = _face_point(face)
                if point is not None and _touches(point, near, False, limit):
                    on.append(face.FaceIndex)
        count = item.Faces.Count
        if not on:
            body.append(item)
            continue
        off = sorted(set(range(count)).difference(on))
        if mesh:
            cut.append(_mesh_part(item, on))
            if off:
                body.append(_mesh_part(item, off))
        else:
            cut.append(item.DuplicateSubBrep(Array[Int32](on)))
            if off:
                body.append(item.DuplicateSubBrep(Array[Int32](off)))
    return body, cut


def _fractions(lengths, time, instantaneous=None):
    """Cut fraction (0-1) of every toolpath at ``time``, constant speed."""
    if time >= 1:
        return [1.0] * len(lengths)
    if instantaneous is None:
        instantaneous = [False] * len(lengths)
    progress, fractions = time * sum(lengths), []
    for length, instant in zip(lengths, instantaneous):
        if length <= 0:
            fractions.append(1.0 if instant and time > 0 and progress >= 0 else 0.0)
        else:
            fractions.append(min(1.0, max(0.0, progress / length)))
        progress -= length
    return fractions


def _tool_key(tool):
    profile_key = (("profile", tool.profile.DataCRC(0)) if tool.profile is not None
                   else ("solid", tuple(solid.DataCRC(0) for solid in tool.solids)))
    return (profile_key, tool.tcp.X, tool.tcp.Y, tool.tcp.Z,
            tool.axis.X, tool.axis.Y, tool.axis.Z, getattr(tool, "volume", False))


def _memo(cache_id, key):
    """Kept results of a component; reset when clay, toolpaths or tools change.

    "cutters": toolpath index -> [_Cutter] of the complete cut,
    "clay": number of complete toolpaths -> (cut clay, success).
    """
    memo = _MEMO.get(cache_id)
    if memo is None or memo["key"] != key:
        memo = _MEMO[cache_id] = {"key": key, "cutters": {}, "clay": {}}
    return memo


# =============================================================================
# Layers
# =============================================================================

def _tool_layers(tool_set, paths, cutters, current, show_tools, show_tool_vol, show_paths,
                 show_path_tools, cache):
    """(groups, palette, preview, transparencies) of tools, toolpaths, path
    tools, the ``cutters`` ({tool num: [Brep]}, empty unless shown) and the
    tools at their ``current`` positions ({tool num: [Plane]}).

    Tool axes and the axes of the tool planes are lines; the cache draws them
    with an arrowhead at their end. Groups and palette entries exist only for
    non-empty layers; axis crosses are only built for the cache (the preview
    shows the planes themselves).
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
            if tool.profile is not None:
                add(f"tool_{num}_profile", base + "Profile", [tool.profile], tool.color, clear_tool)
            if show_tool_vol:
                add(f"tool_{num}_volume", base + "Volume", list(getattr(tool, "solids", ())),
                    tool.color, clear_tool)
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
            geometry = tool.profile if tool.profile is not None else tool.solids[0]
            size = 0.5 * geometry.GetBoundingBox(True).Diagonal.Length or 1.0
            planes = [plane for path in group for plane in tm.end_frames(path)]
            planes += current.get(num, [])
            copies = [tm.place_tool(tool, plane) for plane in planes]
            if cache:
                for plane in planes:
                    for key in axes:
                        direction = getattr(plane, key.upper() + "Axis") * size
                        axes[key].append(rg.LineCurve(plane.Origin, plane.Origin + direction))
            else:
                preview.extend(planes)
            add(f"path_tools_{num}", base + "Path_Tools", copies, rgb, 1 - alpha)
        add(f"cutters_{num}", base + "Cutters", cutters.get(num), rgb,
            1 - (1 - _CUTTER_TRANSPARENCY) * alpha)
    for key, rgb in _AXIS_COLORS.items():
        add(f"axes_{key}", f"Toolpaths::Axes::{key.upper()}", axes[key], rgb)
    return groups, palette, preview, clear


def _alpha(tool):
    """Alpha of a tool (tools of earlier module versions are opaque)."""
    return getattr(tool, "alpha", 1.0)


# =============================================================================
# Block
# =============================================================================

def experiment(length, width, wall_height, clay_height, clay_geo=None, tools=None,
               toolpaths=None, show_tools=True, show_tool_vol=True, show_paths=True,
               show_path_tools=True, cut=False, show_cut=False, path_resolution=None,
               time=None, wall_color=None, floor_color=None, clay_color=None,
               cut_color=None, update=True, cache=True, ghenv=None,
               carving_rests=False, *, doc=None, force=False):
    """Build box or clay, cut it along the toolpaths up to ``time``, cache or
    preview everything; return (report, geometry)."""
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

    external = mt.solids(clay_geo, "clay_geo", doc)
    if external:
        floor, walls = [], []
        clay = _external_clay(external, ghenv)
        clay_key = ("geo",) + tuple(item.DataCRC(0) for item in clay)
        summary = f"clay_geo: {len(clay)} {'mesh(es)' if isinstance(clay[0], rg.Mesh) else 'Brep(s)'}"
    else:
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
        clay_key = ("box", length, width, clay_height)
        summary = (f"Clay box {length:g} x {width:g} x {wall_height:g}, "
                   f"clay height {clay_height:g}")

    tool_set = tm.read_tools(tools)
    paths = tm.read_toolpaths(toolpaths)
    missing = sorted({path.tool_num for path in paths} - set(tool_set))
    if missing:
        mt.warn(ghenv, "toolpaths use tools that are not connected to tools: "
                + ", ".join(map(str, missing)))

    # Progress of the toolpaths with a tool, in input order.
    time = 1.0 if time is None else round(min(1.0, max(0.0, mt.number(time, "time"))), 2)
    active = [(path, tool_set[path.tool_num]) for path in paths if path.tool_num in tool_set]
    fractions = _fractions(
        [tm.path_length(path) for path, _ in active],
        time,
        [isinstance(path.path, rg.Point) for path, _ in active],
    )
    current = {}  # tool num -> planes of the tools that are cutting now
    if mt.flag(show_path_tools):
        for (path, _), f in zip(active, fractions):
            if 0 < f < 1:
                current.setdefault(path.tool_num, []).append(tm.frame_at(path, f))

    cut, show_cut = mt.flag(cut, False), mt.flag(show_cut, False)
    applied = []  # (tool num, [_Cutter]) up to ``time``
    memo = None
    if cut or show_cut:
        between = (tm.PATH_RESOLUTION if path_resolution is None
                   else mt.integer(path_resolution, "path_resolution", 0))
        memo = _memo(cache_id, (clay_key, tolerance, between, tuple(
            (path.path.DataCRC(0), path.lead, path.tilt, path.spin, _tool_key(tool))
            for path, tool in active)))
        for index, ((path, tool), f) in enumerate(zip(active, fractions)):
            if f <= 0:
                break
            bodies = memo["cutters"].get(index) if f >= 1 else None
            if bodies is None:
                try:
                    bodies = [_Cutter(b) for b in tm.cutter(path, tool, tolerance, between, f)]
                except ValueError as error:
                    mt.warn(ghenv, str(error))
                    bodies = []
                if f >= 1:
                    memo["cutters"][index] = bodies
            applied.append((path.tool_num, bodies))

    body, cut_faces = clay, []
    if cut and clay and applied:
        complete = sum(1 for f in fractions if f >= 1)
        done = memo["clay"].get(complete)
        if done is None:
            done = memo["clay"][complete] = _difference(
                clay, [c for _, bodies in applied[:complete] for c in bodies], tolerance)
        cut_clay, ok = done
        if len(applied) > complete:  # the toolpath that is cutting now
            cut_clay, ok_now = _difference(cut_clay, applied[complete][1], tolerance)
            ok = ok and ok_now
        if not mt.flag(carving_rests, False):
            cut_clay = _largest_piece(cut_clay)
        if not ok:
            mt.warn(ghenv, "A Boolean difference gave no clay (it failed or everything "
                    "was cut away); that cut is left out.")
        body, cut_faces = _split(cut_clay, [c for _, bodies in applied for c in bodies],
                                 tolerance)

    shown_cutters = {}
    if show_cut:
        for num, bodies in applied:
            shown_cutters.setdefault(num, []).extend(c.brep for c in bodies)

    cache = mt.flag(cache)
    groups, palette, preview, transparencies = _tool_layers(
        tool_set, paths, shown_cutters, current, mt.flag(show_tools),
        mt.flag(show_tool_vol), mt.flag(show_paths), mt.flag(show_path_tools), cache)
    surfaces = {  # key: (layer, shapes, input, name, default rgb, default alpha, shine, reflection)
        "walls": ("Box::Walls", walls, wall_color, "wall_color", _WALL_COLOR,
                  1 - _WALL_TRANSPARENCY, 70, 0.08),
        "floor": ("Box::Floor", floor, floor_color, "floor_color", _FLOOR_COLOR, 1.0, 20, 0),
        "clay": ("Clay::Body", body, clay_color, "clay_color", _CLAY_COLOR, 1.0, 30, 0.02),
        "clay_cut": ("Clay::Cut", cut_faces, cut_color, "cut_color", _CUT_COLOR, 1.0, 30, 0.02),
    }
    geometry = []
    for key, (name, shapes, value, label, default, alpha, shine, reflection) in surfaces.items():
        if not shapes:
            continue
        geometry.extend(shapes)
        if cache:
            rgb, alpha = mt.color_alpha(value, label, default, alpha)
            groups[key] = shapes
            palette[key] = (name, rgb, shine, reflection)
            if alpha < 1:
                transparencies[key] = 1 - alpha
    if cache:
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

    report = (f"{summary}, {len(tool_set)} tool(s), {len(paths)} toolpath(s), "
              f"time {time:.2f}, {sum(len(b) for _, b in applied) if cut else 0} cutter(s), "
              f"{'cached' if cache else 'preview only'}: {perf_counter() - start:.3f} s")
    geometry += preview
    _LAST[cache_id] = (report, geometry)
    print(report)
    return report, geometry
