"""Sand pile experiment for Rhino 8 / Grasshopper Python 3.

In a Grasshopper Python 3 component (``cut_geo_N``: List Access, optional;
further inputs ``cut_geo_2``, ``sand_color_2``, ... are optional)::

    from cdf import assignment_03 as sand
    ids, transferred = sand.experiment(
        layout, param_1, param_2, cut_geo_1, hole_size, seed, length, width,
        height, wall_height, angle, time, diameter, volume,
        mesh=mesh, mesh_size=mesh_size, crater=crater, rounding=rounding,
        wall_color=wall_color, floor_color=floor_color, sand_color_1=sand_color_1,
        steps=steps, step=step, distance=distance,
        **sand.step_inputs(globals()),
        cache_id=str(ghenv.Component.InstanceGuid),
    )
    ghenv.Component.Hidden = True

The lower floor is at z=0, the perforated plate at z=height. Custom cuts
within 0.1 m of the plate or World XY are projected onto the cutting plane.
Use the "Rendered" display mode for transparent walls.

``mesh`` switches between preview meshes (True) and solids (False).
``layout="none"`` disables layout holes; ``cut_geo_N`` supplements any layout.
Closed circles in ``cut_geo_N`` are cut exactly as drawn, ignoring ``diameter``
and ``hole_size``; other curves become slots and points become holes.
``wall_color``, ``floor_color`` and ``sand_color_N`` (e.g. Colour Swatches,
optional) set the layer and material colour of walls, floors and sand.
``steps`` upper boxes stand in a row along Y (spacing width + ``distance``);
``step`` selects the box above the lower box. Each step pours its own sand
layer onto the layers of the previous steps. With ``steps`` > 1 Brep mode
always uses smooth height-field Breps.
In Brep mode with spline cuts, both chambers are smooth single-valued NURBS
height surfaces trimmed at their floor; the upper relief is negative
(funnels below the fill plane).
``mesh_size`` (0-10) raises the resolution from 64 to 256 base intervals
along the longer side and also sets the control net density of these Breps.
``crater`` (0-10) controls the lower craters; at 0 the peaks are slightly
rounded. ``rounding`` (0-10, default 3) controls the upper funnel tips, the
lower peaks at ``crater=0`` and, in Brep mode, the funnel mouths.
``geometry`` and ``cache`` remain available for a single sand pile.

``angle`` is the angle of repose to the horizontal in degrees. ``diameter``
and ``height`` are in model units, ``volume`` in cubic model units.
``diameter`` widens the crater without changing its depth below the upper
circle. Additional fall height widens and deepens the crater.
"""

import math
import re

import Rhino
import Rhino.Geometry as rg
from System import Array


def _number(value, name):
    value = float(getattr(value, "Value", value))
    if not math.isfinite(value):
        raise ValueError(f"{name} muss eine endliche Zahl sein.")
    return value


def _color(value, name, default):
    """Return an (r, g, b) tuple from a colour, Grasshopper goo or tuple."""
    if value is None:
        return default
    value = getattr(value, "Value", value)
    if value is None:
        return default
    if all(hasattr(value, key) for key in ("R", "G", "B")):
        if getattr(value, "IsEmpty", False):
            return default
        rgb = (value.R, value.G, value.B)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        rgb = tuple(int(part) for part in text.replace(";", ",").split(","))
    else:
        rgb = tuple(value)
    if len(rgb) == 4:
        rgb = rgb[1:]
    rgb = tuple(int(c) for c in rgb)
    if len(rgb) != 3 or not all(0 <= c <= 255 for c in rgb):
        raise ValueError(f"{name} muss eine Farbe (z. B. Colour Swatch) sein.")
    return rgb


def _circle(radius, z):
    return rg.Circle(rg.Point3d(0, 0, z), radius).ToNurbsCurve()


def _crater_pile(radius, rim_radius, depth, slope, tolerance):
    rim_z = slope * (radius - rim_radius)
    loft = rg.Brep.CreateFromLoft(
        Array[rg.Curve]([_circle(radius, 0), _circle(rim_radius, rim_z)]),
        rg.Point3d.Unset, rg.Point3d.Unset, rg.LoftType.Straight, False,
    )
    if loft is None or len(loft) != 1:
        raise RuntimeError("Der Kegelstumpf konnte nicht erzeugt werden.")

    # Bezier handles give dz/dr = 0 at the axis and -slope at the rim.
    step = rim_radius / 3
    center_z = rim_z - depth
    controls = Array[rg.Point3d]([
        rg.Point3d(0, 0, center_z),
        rg.Point3d(step, 0, center_z),
        rg.Point3d(2 * step, 0, rim_z + slope * step),
        rg.Point3d(rim_radius, 0, rim_z),
    ])
    profile = rg.NurbsCurve.Create(False, 3, controls)
    axis = rg.Line(rg.Point3d.Origin, rg.Point3d(0, 0, 1))
    surface = rg.RevSurface.Create(profile, axis, 0, math.tau)
    if surface is None:
        raise RuntimeError("Die Rotationsfläche der Mulde konnte nicht erzeugt werden.")

    bowl = rg.Brep.CreateFromRevSurface(surface, False, False)
    if bowl is None:
        raise RuntimeError("Die Mulde konnte nicht als Brep erzeugt werden.")
    joined = rg.Brep.JoinBreps(Array[rg.Brep]([loft[0], bowl]), tolerance)
    if joined is None or len(joined) != 1:
        raise RuntimeError("Mulde und Kegelstumpf konnten nicht verbunden werden.")
    return joined[0].CapPlanarHoles(tolerance)


def geometry(diameter, height, angle, volume):
    """Return (hole circle, or point if diameter=0, closed sand Brep)."""
    diameter = _number(diameter, "diameter")
    height = _number(height, "height")
    angle = _number(angle, "angle")
    volume = _number(volume, "volume")
    if diameter < 0 or height < 0 or volume <= 0 or not 0 < angle < 90:
        raise ValueError("diameter und height >= 0, volume > 0, 0 < angle < 90°.")

    hole_radius = diameter / 2
    hole = _circle(hole_radius, height) if diameter else rg.Point3d(0, 0, height)
    slope = math.tan(math.radians(angle))
    cone_radius = (3 * volume / (math.pi * slope)) ** (1 / 3)
    cone_height = slope * cone_radius
    doc = Rhino.RhinoDoc.ActiveDoc
    tolerance = doc.ModelAbsoluteTolerance if doc is not None else 0.001

    fall = max(0, (height - cone_height) / height) if height else 0.0
    fall_radius = 0.5 * cone_radius * fall
    
    # Soft upper bound: the crater stays above the floor even for large holes.
    room = 0.65 * cone_radius - fall_radius
    rim_radius = fall_radius + room * (hole_radius / (room + hole_radius))
    if rim_radius == 0:
        apex = rg.Point3d(0, 0, cone_height)
        plane = rg.Plane(apex, rg.Vector3d(0, 0, -1))
        pile = rg.Cone(plane, cone_height, cone_radius).ToBrep(True)
    else:
        depth = cone_height * (0.05 + 0.20 * fall)

        # Integral of the revolved profile gives the missing cone volume / pi.
        deficit = 7 / 30 * slope * rim_radius ** 3 + 3 / 10 * depth * rim_radius ** 2
        radius = (cone_radius ** 3 + 3 * deficit / slope) ** (1 / 3)
        pile = _crater_pile(radius, rim_radius, depth, slope, tolerance)

    if pile is None or not pile.IsValid or not pile.IsSolid:
        raise RuntimeError("Der Sandhaufen ist kein gültiger geschlossener Brep.")
    if pile.SolidOrientation == rg.BrepSolidOrientation.Inward:
        pile.Flip()
    return hole, pile


def cache(diameter, height, angle, volume, *, cache_id="assignment03", doc=None, force=False):
    """Sync the hole and sand pile with the layers in the Rhino document."""
    from . import layer

    doc = layer._document(doc)
    hole, pile = geometry(diameter, height, angle, volume)
    if isinstance(hole, rg.Point3d):
        hole = rg.Point(hole)
    palette = {
        "hole": ("01_Loch", (0, 0, 0), 0, 0),
        "sand": ("05_Sand_Matt", (207, 177, 126), 0, 0),
    }
    return layer.cache_geometry(
        {"hole": [hole], "sand": [pile]}, cache_id, doc=doc, force=force,
        palette=palette, root="CDF_Sandhaufen",
    )


def _sand_mesh(xs, ys, values, z, *, crease=True, base=None):
    """Closed sand mesh of thickness ``values`` on top of ``base`` (default 0)."""
    from .sand_tools import triangles

    if not any(values):
        return None
    if min(values) == max(values) and (base is None or min(base) == max(base)):
        floor = None if base is None else (base[0],) * 4
        xs, ys, values, base = (xs[0], xs[-1]), (ys[0], ys[-1]), (values[0],) * 4, floor
    mesh = rg.Mesh()
    mesh.Vertices.UseDoublePrecisionVertices = True
    top, bottom, boundary = {}, {}, {}

    def vertex(node, upper):
        indices = top if upper and values[node] > 0 else bottom
        if node not in indices:
            x, y = xs[node % len(xs)], ys[node // len(xs)]
            thickness = values[node] if indices is top else 0.0
            level = base[node] if base is not None else 0.0
            indices[node] = mesh.Vertices.Add(x, y, z + level + thickness)
        return indices[node]

    for a, b, c in triangles(xs, ys):
        if not (values[a] or values[b] or values[c]):
            continue
        mesh.Faces.AddFace(*(vertex(i, True) for i in (a, b, c)))
        mesh.Faces.AddFace(*(vertex(i, False) for i in (c, b, a)))
        for u, v in ((a, b), (b, c), (c, a)):
            if (v, u) in boundary:
                del boundary[v, u]
            else:
                boundary[u, v] = None
    for a, b in boundary:
        face = list(dict.fromkeys((vertex(b, True), vertex(a, True),
                                    vertex(a, False), vertex(b, False))))
        if len(face) >= 3:
            mesh.Faces.AddFace(*face)
    # Do not average the vertical side normals into the sand surface.
    if crease:
        mesh.Unweld(math.radians(55), True)
    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh


def _height_surface(xs, ys, heights):
    """NURBS surface whose control net has the absolute z ``heights``."""
    nx, ny = len(xs), len(ys)

    def control(i, j):
        return rg.Point3d(xs[i], ys[j], heights[i + j * nx])

    # CreateFromPoints only supplies clamped knots; its point order is ambiguous
    # for non-square grids, so every control point is set by (u, v) below.
    points = Array[rg.Point3d]([control(i, j) for i in range(nx) for j in range(ny)])
    surface = rg.NurbsSurface.CreateFromPoints(
        points, nx, ny, min(3, nx - 1), min(3, ny - 1),
    )
    if surface is None or surface.Points.CountU != nx or surface.Points.CountV != ny:
        raise RuntimeError("Die glatte Sandfläche konnte nicht erzeugt werden.")
    for i in range(nx):
        for j in range(ny):
            surface.Points.SetPoint(i, j, control(i, j))
    if not surface.IsValid:
        raise RuntimeError("Die glatte Sandfläche konnte nicht erzeugt werden.")
    return surface


def _close_down(surface, bottom, tolerance):
    """Close a height surface with vertical sides and a flat base at ``bottom``."""
    top = surface.ToBrep()
    faces = [top]
    projection = rg.Transform.PlanarProjection(
        rg.Plane(rg.Point3d(0, 0, bottom), rg.Vector3d.ZAxis),
    )
    for edge in top.DuplicateEdgeCurves(True):
        lower = edge.DuplicateCurve()
        lower.Transform(projection)
        side = rg.NurbsSurface.CreateRuledSurface(edge, lower)
        if side is None:
            raise RuntimeError("Die Seitenfläche des Sandes konnte nicht erzeugt werden.")
        faces.append(side.ToBrep())
    joined = rg.Brep.JoinBreps(Array[rg.Brep](faces), tolerance)
    if joined is None or len(joined) != 1:
        raise RuntimeError("Die glatte Sandhülle konnte nicht verbunden werden.")
    solid = joined[0].CapPlanarHoles(tolerance)
    if solid is None or not solid.IsValid or not solid.IsSolid:
        raise RuntimeError("Die glatte Sandhülle konnte nicht geschlossen werden.")
    if solid.SolidOrientation == rg.BrepSolidOrientation.Inward:
        solid.Flip()
    return solid


def _trim_floor(solid, z, tolerance):
    """Keep the closed parts of ``solid`` above the plane at ``z``."""
    # Plane trimming keeps the side opposite the normal: retain sand above z.
    parts = solid.Trim(rg.Plane(rg.Point3d(0, 0, z), rg.Vector3d(0, 0, -1)), tolerance)
    if parts is None or len(parts) == 0:
        raise RuntimeError("Die Sandhülle konnte nicht am Boden beschnitten werden.")
    result = []
    for part in parts:
        capped = part.CapPlanarHoles(tolerance)
        if capped is None or not capped.IsValid or not capped.IsSolid:
            raise RuntimeError("Der beschnittene Sand ist kein geschlossener Brep.")
        if capped.SolidOrientation == rg.BrepSolidOrientation.Inward:
            capped.Flip()
        result.append(capped)
    return result


def _smooth_solid(xs, ys, values, z, limit, tolerance):
    """Build a smooth, single-valued sand surface and cap it at the floor."""
    if not values or max(values) <= tolerance:
        return []
    low, high = min(values), max(values)
    fill = min(high, limit)
    if low >= limit or low == high:
        return [rg.BoundingBox(rg.Point3d(xs[0], ys[0], z),
                               rg.Point3d(xs[-1], ys[-1], z + fill)).ToBrep()]

    needs_trim = low <= tolerance
    margin = 8 * tolerance if needs_trim else 0.0
    # A non-rational net stays within its height bounds and cannot fold in XY.
    # Dry controls are lowered below the floor for a clean trim.
    heights = [z + value - margin * (1 - value / fill) for value in values]
    solid = _close_down(_height_surface(xs, ys, heights), z - 2 * margin, tolerance)
    return _trim_floor(solid, z, tolerance) if needs_trim else [solid]


def _layer_solid(xs, ys, base, top, z, limit, tolerance):
    """Closed Breps of the sand between the surfaces ``base`` and ``top``.

    Both are heights above the floor ``z`` on the same grid. The upper face
    is a smooth height surface; the lower face is the smooth surface of the
    sand below, obtained by a Boolean difference with that sand.
    """
    delta = [t - b for t, b in zip(top, base)]
    if not delta or max(delta) <= tolerance:
        return []
    if max(base) <= tolerance:
        return _smooth_solid(xs, ys, top, z, limit, tolerance)

    margin = 8 * tolerance
    peak = max(delta)
    # Where this layer is dry, its surface lies below the sand underneath, so
    # both surfaces cross instead of coinciding.
    heights = [z + t - margin * (1 - max(0.0, d) / peak) for t, d in zip(top, delta)]
    bottom = min(min(heights), z) - 2 * margin
    # No floor trim: the cutter below reaches under the floor and removes
    # everything beneath this layer, which avoids grazing cuts at thin edges.
    parts = [_close_down(_height_surface(xs, ys, heights), bottom, tolerance)]

    # The cutter is the sand below, slightly lowered and extended past the
    # walls so that none of its faces coincide with the layer's faces.
    cutter = _height_surface(xs, ys, [z + b - margin / 2 for b in base])
    cell = max(max(b - a for a, b in zip(xs, xs[1:])), max(b - a for a, b in zip(ys, ys[1:])))
    for side in (rg.IsoStatus.West, rg.IsoStatus.East, rg.IsoStatus.South, rg.IsoStatus.North):
        extended = cutter.Extend(side, cell, False)
        if extended is None:
            raise RuntimeError("Die Fläche des darunterliegenden Sandes konnte nicht verlängert werden.")
        cutter = extended
    cutter = _close_down(cutter, bottom - limit - 4 * cell, tolerance)

    result = []
    for part in parts:
        curves = rg.Intersect.Intersection.BrepBrep(part, cutter, tolerance)
        if curves is None or not curves[0] or len(curves[1]) == 0:
            # Disjoint parts (e.g. a pile beside the older sand) make the Boolean
            # fail: keep them whole, drop parts that lie within the older sand.
            box = part.GetBoundingBox(True)
            probe = part.ClosestPoint(box.Center)
            if not cutter.IsPointInside(probe, tolerance, False):
                result.append(part)
            continue
        pieces = rg.Brep.CreateBooleanDifference(part, cutter, tolerance)
        if pieces is None or len(pieces) == 0:
            raise RuntimeError("Die Sandschicht konnte nicht vom darunterliegenden Sand getrennt werden.")
        for piece in pieces:
            if piece is None or not piece.IsValid:
                raise RuntimeError("Die Sandschicht ist kein gültiger Brep.")
            if piece.IsSolid and piece.SolidOrientation == rg.BrepSolidOrientation.Inward:
                piece.Flip()
            result.append(piece)
    return result


def _smooth_upper(xs, ys, values, z, limit, tolerance):
    """Smooth upper sand shell as a closed Brep (negative relief).

    ``values`` is the remaining thickness above the separator ``z``. The
    surface drops to ``z`` at the cuts (funnels below the fill plane) and is
    closed there, like the lower sand with the relief sign reversed.
    """
    return _smooth_solid(xs, ys, values, z, limit, tolerance)


_STEP_INPUT = re.compile(r"(cut_geo|sand_color)_([0-9]+)")
_SAND_COLOR = (201, 169, 118)


def step_inputs(namespace):
    """Collect the optional inputs cut_geo_N and sand_color_N for N >= 2.

    In Grasshopper pass ``**sand.step_inputs(globals())`` to ``experiment``;
    unconnected inputs (None) are skipped. Inputs named cut_geo_N are switched
    to List Access, otherwise Grasshopper would run the script once per item.
    """
    _list_access(namespace.get("ghenv"))
    result = {}
    for name, value in dict(namespace).items():
        match = _STEP_INPUT.fullmatch(name)
        if match and int(match.group(2)) >= 2 and value is not None:
            result[name] = value
    return result


def _list_access(ghenv):
    """Switch cut_geo_N inputs to List Access and schedule a new solution."""
    if ghenv is None:
        return
    import Grasshopper

    component = ghenv.Component
    changed = False
    for param in component.Params.Input:
        if (_STEP_INPUT.fullmatch(param.NickName or "")
                and param.NickName.startswith("cut_geo_")
                and param.Access != Grasshopper.Kernel.GH_ParamAccess.list):
            param.Access = Grasshopper.Kernel.GH_ParamAccess.list
            changed = True
    if not changed:
        return
    document = component.OnPingDocument()
    if document is not None:
        document.ScheduleSolution(
            1, Grasshopper.Kernel.GH_Document.GH_ScheduleDelegate(
                lambda _: component.ExpireSolution(False)),
        )
    raise ValueError("cut_geo_N stand auf Item Access und wurde auf List Access "
                     "umgestellt; die Berechnung startet neu.")


def _sand_key(k):
    return "sand" if k == 1 else f"sand_{k}"


def _sand_layer(k):
    # Child layers are matched by their 3-character prefix: keep them unique.
    return "05_Sand_Matt" if k == 1 else f"{4 + k:02d}_Sand_Matt_{k}"


def _shift(shapes, dy):
    """Move shapes along Y in place and return them."""
    if dy:
        for shape in shapes:
            if not shape.Translate(rg.Vector3d(0, dy, 0)):
                raise RuntimeError("Eine obere Box konnte nicht verschoben werden.")
    return shapes


def experiment(layout, param_1, param_2, cut_geo_1, hole_size, seed, length, width,
               height, wall_height, angle, time, diameter, volume, *,
               mesh=True, mesh_size=0, crater=10, rounding=3,
               wall_color=None, floor_color=None, sand_color_1=None,
               steps=1, step=1, distance=0,
               cache_id="assignment03", doc=None, force=False, **step_inputs):
    """Cache the chambers and return (Rhino object IDs, transferred volume).

    The separator is at z=height, chambers run from z=0 to z=2*height.
    Custom apertures supplement the layout. ``time`` is normalized and clamped
    to 0-1: at 0 all sand of the current step is in its upper box, at 1 it has
    fully drained. Walls can be shorter than the sand envelope.
    ``wall_color``, ``floor_color`` and ``sand_color_N`` set layer and
    material colours; empty inputs keep the defaults.

    ``steps`` upper boxes stand in a row along Y, spaced by width + distance.
    Box ``step`` is above the lower box, earlier boxes have moved on to -Y,
    later ones wait at +Y. Box N is cut by ``cut_geo_N`` (drawn above the
    lower box like ``cut_geo_1``) plus the layout. The lower box holds the
    layers of steps 1 to ``step``; earlier steps are fully drained, later ones
    are still full. The returned volume is that of the current step.
    Further ``cut_geo_N`` and ``sand_color_N`` (N >= 2) are keyword
    arguments, see ``step_inputs``.
    """
    from . import layer
    from .sand_tools import boxes, openings, buried_sand

    doc = layer._document(doc)
    tolerance = doc.ModelAbsoluteTolerance
    layout = str(getattr(layout, "Value", layout)).strip().lower()
    hole_size = str(getattr(hole_size, "Value", hole_size)).strip().lower()
    if layout not in ("single", "grid", "random", "none") or hole_size not in ("uniform", "random"):
        raise ValueError("layout: single/grid/random/none; hole_size: uniform/random.")
    length, width, height, wall_height, angle, time, diameter, volume = (
        _number(value, name) for name, value in zip(
            "length width height wall_height angle time diameter volume".split(),
            (length, width, height, wall_height, angle, time, diameter, volume),
        )
    )
    steps = 1 if steps is None else int(round(_number(steps, "steps")))
    step = 1 if step is None else int(round(_number(step, "step")))
    distance = 0.0 if distance is None else _number(distance, "distance")
    if steps < 1:
        raise ValueError("steps muss mindestens 1 sein.")
    step = max(1, min(steps, step))
    if min(length, width, height) <= tolerance or not 0 < angle < 90:
        raise ValueError("Boxmaße müssen größer als die Rhino-Toleranz sein; 0 < angle < 90°.")
    if min(wall_height, time, diameter, volume, distance) < 0 or volume > length * width * height:
        raise ValueError("Negative Werte sind nicht erlaubt; volume muss in die obere Box passen.")
    if steps * volume > length * width * height:
        raise ValueError("Der Sand aller steps (steps * volume) muss in die untere Box passen.")
    time = max(0.0, min(1.0, time))
    param_1 = max(-1, min(1, _number(param_1, "param_1")))
    param_2 = max(-1, min(1, _number(param_2, "param_2")))
    seed = int(_number(seed, "seed"))

    cut_geos, raw_colors = {1: cut_geo_1}, {1: sand_color_1}
    for name, value in step_inputs.items():
        match = _STEP_INPUT.fullmatch(name)
        if match is None or int(match.group(2)) < 2:
            raise TypeError(f"Unbekannter Parameter: {name}")
        target = cut_geos if match.group(1) == "cut_geo" else raw_colors
        target[int(match.group(2))] = value
    colors = {k: _color(raw_colors.get(k), f"sand_color_{k}", _SAND_COLOR)
              for k in range(1, steps + 1)}

    plates = []
    for k in range(1, steps + 1):
        try:
            plates.append(openings(
                layout, param_1, param_2, cut_geos.get(k), hole_size, seed,
                length, width, height, diameter, tolerance, doc=doc,
            ))
        except ValueError as error:
            raise ValueError(f"cut_geo_{k}: {error}") from error
    mesh = getattr(mesh, "Value", mesh)
    if not isinstance(mesh, bool):
        raise ValueError("mesh muss ein Boolean Toggle sein; Auflösung über mesh_size einstellen.")
    mesh_size = max(0, min(10, _number(mesh_size, "mesh_size")))
    crater = max(0, min(10, _number(crater, "crater")))
    rounding = max(0, min(10, _number(rounding, "rounding")))
    wall_color = _color(wall_color, "wall_color", (174, 193, 192))
    floor_color = _color(floor_color, "floor_color", (132, 135, 132))

    # Separate coincident render faces without changing the solved sand volumes.
    clearance = min(0.01 * min(length, width, height),
                    max(2 * tolerance, 1e-4 * max(length, width, height)))
    floor, walls = boxes(length, width, height, min(wall_height, height), tolerance,
                         clearance=clearance)
    lower_walls, upper_walls = walls[:len(walls) // 2], walls[len(walls) // 2:]
    slope = math.tan(math.radians(angle))
    fill = volume / (length * width)
    offsets = {k: (k - step) * (width + distance) for k in range(1, steps + 1)}
    sand = {k: [] for k in range(1, steps + 1)}

    if steps == 1:
        sources = plates[0][0]
        has_slots = any(len(source) > 3 for source in sources)
        profiles = {}
        if mesh or not has_slots:
            xs, ys, lower, upper, transferred = buried_sand(
                length, width, height, slope, volume, time, sources,
                mesh_size=mesh_size if mesh else 0, crater=crater, rounding=rounding,
                profiles=None if mesh else profiles,
            )
        else:
            xs, ys, lower, upper, transferred = buried_sand(
                length, width, height, slope, volume, time, sources,
                mesh_size=mesh_size, crater=crater, rounding=rounding,
            )
        if mesh:
            sand[1] = [m for m in (_sand_mesh(xs, ys, lower, clearance),
                                   _sand_mesh(xs, ys, upper, height + clearance))
                       if m is not None]
        elif has_slots:
            # Spline cuts cannot be cut analytically: build both chambers as smooth
            # height-field Breps, which cannot fold or self-intersect.
            sand[1] = [
                *_smooth_solid(xs, ys, lower, clearance, height, tolerance),
                *_smooth_upper(xs, ys, upper, height + clearance, fill, tolerance),
            ]
        else:
            from .sand_tools import sand_solids
            sand[1], transferred = sand_solids(
                length, width, height, clearance, slope, fill,
                sources, profiles.get('peaks', []), profiles.get('lower_peaks', []),
                profiles.get('rims', ()), profiles.get('crowns', []),
                crater / 10, tolerance,
            )
    else:
        # All steps share one lattice so that each layer lies exactly on the
        # sand of the previous steps.
        grid = tuple(source for sources, _, _ in plates for source in sources)
        cumulative = None
        transferred = 0.0
        for k, (sources, _, _) in enumerate(plates, 1):
            t = 1.0 if k < step else time if k == step else 0.0
            xs, ys, top, upper, moved = buried_sand(
                length, width, height, slope, volume, t, sources,
                mesh_size=mesh_size, crater=crater, rounding=rounding,
                base=cumulative, grid_sources=grid,
            )
            if k == step:
                transferred = moved
            if k <= step:
                base = cumulative if cumulative is not None else [0.0] * len(top)
                if mesh:
                    layer_mesh = _sand_mesh(
                        xs, ys, [max(0.0, a - b) for a, b in zip(top, base)],
                        clearance, base=base,
                    )
                    sand[k].extend([layer_mesh] if layer_mesh is not None else [])
                else:
                    sand[k].extend(_layer_solid(xs, ys, base, top, clearance, height, tolerance))
                cumulative = top
            if mesh:
                upper_mesh = _sand_mesh(xs, ys, upper, height + clearance)
                shapes = [upper_mesh] if upper_mesh is not None else []
            else:
                shapes = _smooth_upper(xs, ys, upper, height + clearance, fill, tolerance)
            sand[k].extend(_shift(shapes, offsets[k]))

    outlines, separators, box_walls = [], [], list(lower_walls)
    for k, (_, holes, plate) in enumerate(plates, 1):
        outlines.extend(_shift(holes, offsets[k]))
        separators.extend(_shift(plate, offsets[k]))
        copies = upper_walls if not offsets[k] else [w.DuplicateBrep() for w in upper_walls]
        box_walls.extend(_shift(copies, offsets[k]))

    palette = {"hole": ("01_Loch", (0, 0, 0), 0, 0)}
    groups = {"hole": outlines}
    for k in range(1, steps + 1):
        palette[_sand_key(k)] = (_sand_layer(k), colors[k], 0, 0)
        groups[_sand_key(k)] = sand[k]
    palette["floor"] = ("03_Boeden", floor_color, 20, 0)
    palette["walls"] = ("04_Waende", wall_color, 70, 0.08)
    groups["floor"] = [*floor, *separators]
    groups["walls"] = box_walls
    ids = layer.cache_geometry(
        groups, cache_id, doc=doc, force=force, palette=palette, root="CDF_Sandhaufen",
        transparencies={"walls": 0.82}, shadowless=("walls",),
    )
    return ids, transferred
