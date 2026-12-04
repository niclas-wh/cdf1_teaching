"""Sand pile experiment for Rhino 8 / Grasshopper Python 3.

In a Grasshopper Python 3 component (``cut_geos``: Tree Access, optional;
``sand_heights``, ``sand_colors``: List Access; ``ghenv=ghenv`` sets these
accesses automatically)::

    from cdf import assignment_03 as sand
    sand.experiment(
        layout, param_1, param_2, cut_geos, hole_size, seed, length, width,
        height, wall_height, angle, time, diameter, sand_heights,
        mesh=mesh, mesh_size=mesh_size, crater=crater, rounding=rounding,
        wall_color=wall_color, floor_color=floor_color, sand_colors=sand_colors,
        steps=steps, step=step, distance=distance,
        cache_id=str(ghenv.Component.InstanceGuid), ghenv=ghenv,
    )
    ghenv.Component.Hidden = True

The lower floor is at z=0, the perforated plate at z=height. Custom cuts
within 0.1 m of the plate or World XY are projected onto the cutting plane.
Use the "Rendered" display mode for transparent walls.

``mesh`` switches between preview meshes (True) and solids (False).
``layout="none"`` disables layout holes; ``cut_geos`` supplement any layout.
Branch N of ``cut_geos`` holds the cuts of step N. Closed circles are cut
exactly as drawn, ignoring ``diameter`` and ``hole_size``; other curves
become slots and points become holes.
``sand_heights`` lists the initial height of the sand block in the upper box
per step (a shorter list repeats its last height).
``wall_color``, ``floor_color`` and ``sand_colors`` (one colour per step,
e.g. Colour Swatches, optional) set the layer and material colour of walls,
floors and sand.
``steps`` upper boxes stand in a row along Y (spacing width + ``distance``);
``step`` selects the box above the lower box; ``step = steps + 1`` moves all
upper boxes past it. Each step pours its own sand layer onto the layers of
the previous steps. With ``steps`` > 1 Brep mode
always uses smooth height-field Breps; the Brep of a later layer also
encloses the sand below it (no Booleans), meshes are exact layers.
In Brep mode with spline cuts, both chambers are smooth single-valued NURBS
height surfaces trimmed at their floor; the upper relief is negative
(funnels below the fill plane).
``mesh_size`` (0-10) raises the resolution from 64 to 256 base intervals
along the longer side and also sets the control net density of these Breps.
Extra grid lines through hole centers and rim points are left out where a
line already lies within ``sand_tools.LINE_GAP`` (10 %) of the cell width.
Independent Breps are built in parallel threads (``PARALLEL_BREPS``).
``crater`` (0-10) controls the lower craters; at 0 the peaks are slightly
rounded. ``rounding`` (0-10, default 3) controls the upper funnel tips, the
lower peaks at ``crater=0`` and, in Brep mode, the funnel mouths.
``geometry`` and ``cache`` remain available for a single sand pile.

``angle`` is the angle of repose to the horizontal in degrees. ``diameter``,
``height`` and ``sand_heights`` are in model units; ``volume`` of
``geometry``/``cache`` is in cubic model units.
``diameter`` widens the crater without changing its depth below the upper
circle. Additional fall height widens and deepens the crater.
"""

import math
import os
from functools import partial
from itertools import chain, compress, count, repeat
from operator import add, floordiv, gt, mod

import Rhino
import Rhino.Geometry as rg
from System import Array, Guid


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


_BITS = bytes.maketrans(bytes((0, 1)), b"01")
_FLAGS = bytes.maketrans(b"01", bytes((0, 1)))


def _row_bits(values):
    """Integer with bit i set where values[i] is truthy (has sand)."""
    return int(bytes(map(bool, values))[::-1].translate(_BITS) or b"0", 2)


def _flags(bits, count):
    """Bytes of 0/1 for bits 0 .. count - 1 of an integer."""
    return format(bits, "0{}b".format(count))[::-1].encode().translate(_FLAGS)


def _set_bits(bits):
    while bits:
        low = bits & -bits
        yield low.bit_length() - 1
        bits ^= low


def _mesh_lists(xs, ys, values, z, base=None):
    """Vertices (flat x, y, z) and faces (flat a, b, c, d; d = c for a
    triangle) of the closed sand mesh of thickness ``values`` on ``base``.

    Every triangle of ``sand_tools.triangles`` with sand gets a top and a
    bottom face; open edges get vertical side faces. Dry points (values <= 0)
    use their bottom vertex on top as well. Rows are handled as bit masks
    (bit i = cell i), so the work per grid point runs in C.
    """
    nx, ny, n = len(xs), len(ys), len(values)
    cells = nx - 1
    full = (1 << cells) - 1
    # Cells with (i + j) odd in rows with j even / odd.
    odd = [sum(1 << i for i in range(1 - p, cells, 2)) for p in (0, 1)]
    # Corners of the triangles of a row in the order of triangles():
    # odd cell (a, b, d), (b, c, d); even cell (a, b, c), (a, c, d).
    pattern = []
    for p in (0, 1):
        corners = []
        for i in range(cells):
            a, b, c, d = i, i + 1, i + nx + 1, i + nx
            corners += ((a, b, d), (b, c, d)) if (i + p) % 2 else ((a, b, c), (a, c, d))
        pattern.append(tuple(zip(*corners)))
    first, second, third = [], [], []
    rows = [_row_bits(values[j * nx:(j + 1) * nx]) for j in range(ny)]
    lower_t0, lower_t1 = [], []  # per row: triangles T0 / T1 with sand
    for j in range(ny - 1):
        a, d = rows[j], rows[j + 1]
        b, c = a >> 1, d >> 1
        o = odd[j % 2]
        e = full & ~o
        t0 = ((a | b | d) & o | (a | b | c) & e) & full
        t1 = ((b | c | d) & o | (a | c | d) & e) & full
        lower_t0.append(t0)
        lower_t1.append(t1)
        if not (t0 or t1):
            continue
        chosen = bytearray(2 * cells)
        chosen[0::2], chosen[1::2] = _flags(t0, cells), _flags(t1, cells)
        row = j * nx
        for target, relative in zip((first, second, third), pattern[j % 2]):
            target.extend(map(add, compress(relative, chosen), repeat(row)))

    nodes = sorted(set(first).union(second, third))
    bottom = dict(zip(nodes, count()))
    wet = list(compress(nodes, map(gt, map(values.__getitem__, nodes), repeat(0))))
    top = dict(bottom)
    top.update(zip(wet, count(len(nodes))))
    columns = list(map(mod, nodes, repeat(nx))) + list(map(mod, wet, repeat(nx)))
    lines = list(map(floordiv, nodes, repeat(nx))) + list(map(floordiv, wet, repeat(nx)))
    if base is None:
        floors = [z + 0.0] * len(nodes)
        tops = [z + 0.0 + values[node] for node in wet]
    else:
        floors = list(map(add, repeat(z), map(base.__getitem__, nodes)))
        tops = list(map(add, map(add, repeat(z), map(base.__getitem__, wet)),
                        map(values.__getitem__, wet)))
        floors = list(map(add, floors, repeat(0.0)))
    coordinates = [0.0] * (3 * len(columns))
    coordinates[0::3] = list(map(xs.__getitem__, columns))
    coordinates[1::3] = list(map(ys.__getitem__, lines))
    coordinates[2::3] = floors + tops

    # Top face (a, b, c) and bottom face (c, b, a) of every triangle.
    faces = [0] * (8 * len(first))
    faces[0::8] = list(map(top.__getitem__, first))
    faces[1::8] = list(map(top.__getitem__, second))
    faces[2::8] = faces[3::8] = list(map(top.__getitem__, third))
    faces[4::8] = list(map(bottom.__getitem__, third))
    faces[5::8] = list(map(bottom.__getitem__, second))
    faces[6::8] = faces[7::8] = list(map(bottom.__getitem__, first))

    # Open edges u -> v, directed as in their triangle with sand.
    edges = []
    for j in range(ny):
        if j < ny - 1:
            t0, t1, o = lower_t0[j], lower_t1[j], odd[j % 2]
            row, up = j * nx, (j + 1) * nx
            # Diagonals: odd cell T0 b -> d, T1 d -> b; even T0 c -> a, T1 a -> c.
            for i in _set_bits((t0 ^ t1) & t0):
                edges.append((row + i + 1, up + i) if o >> i & 1 else (up + i + 1, row + i))
            for i in _set_bits((t0 ^ t1) & t1):
                edges.append((up + i, row + i + 1) if o >> i & 1 else (row + i, up + i + 1))
            # Vertical line i: right-edge triangle of cell i - 1 (b -> c),
            # left-edge triangle of cell i (d -> a).
            left_edge = t0 & o | t1 & ~o
            right_edge = (t0 & ~o | t1 & o) << 1
            for i in _set_bits(right_edge & ~left_edge):
                edges.append((row + i, up + i))
            for i in _set_bits(left_edge & ~right_edge):
                edges.append((up + i, row + i))
        # Horizontal line j: T0 of row j above (a -> b), T1 of row j - 1 below (c -> d).
        above = lower_t0[j] if j < ny - 1 else 0
        below = lower_t1[j - 1] if j else 0
        row = j * nx
        for i in _set_bits(above & ~below):
            edges.append((row + i, row + i + 1))
        for i in _set_bits(below & ~above):
            edges.append((row + i + 1, row + i))
    for u, v in edges:
        face = list(dict.fromkeys((top[v], top[u], bottom[u], bottom[v])))
        if len(face) == 4:
            faces += face
        elif len(face) == 3:
            faces += (*face, face[2])
    return coordinates, faces


def _struct_array(kind, values, item, width):
    """.NET array of the blittable struct ``kind`` filled from a flat list."""
    import clr
    from System.Runtime.InteropServices import GCHandle, GCHandleType, Marshal

    clr_type = clr.GetClrType(kind)
    if Marshal.SizeOf(clr_type) != width * Marshal.SizeOf(clr.GetClrType(item)):
        raise TypeError("Unexpected struct layout")
    target = Array.CreateInstance(clr_type, len(values) // width)
    source = Array[item](values)
    handle = GCHandle.Alloc(target, GCHandleType.Pinned)
    try:
        Marshal.Copy(source, 0, handle.AddrOfPinnedObject(), len(values))
    finally:
        handle.Free()
    return target


def _filled_mesh(coordinates, faces):
    """Mesh from flat vertex and face lists.

    Copies both lists in bulk (two .NET calls instead of one per vertex and
    face); if that is unavailable or the result does not match, the mesh is
    built item by item.
    """
    from System import Double, Int32

    count, face_count = len(coordinates) // 3, len(faces) // 4
    mesh = rg.Mesh()
    mesh.Vertices.UseDoublePrecisionVertices = True
    try:
        mesh.Vertices.AddVertices(_struct_array(rg.Point3d, coordinates, Double, 3))
        mesh.Faces.AddFaces(_struct_array(rg.MeshFace, faces, Int32, 4))
        ok = mesh.Vertices.Count == count and mesh.Faces.Count == face_count
        for k in {0, count // 2, count - 1} if ok and count else ():
            p = mesh.Vertices.Point3dAt(k)
            ok = ok and (p.X, p.Y, p.Z) == tuple(coordinates[3 * k:3 * k + 3])
        for k in {0, face_count // 2, face_count - 1} if ok and face_count else ():
            f = mesh.Faces[k]
            ok = ok and (f.A, f.B, f.C, f.D) == tuple(faces[4 * k:4 * k + 4])
    except Exception:
        ok = False
    if ok:
        return mesh
    mesh = rg.Mesh()
    mesh.Vertices.UseDoublePrecisionVertices = True
    for k in range(0, len(coordinates), 3):
        mesh.Vertices.Add(coordinates[k], coordinates[k + 1], coordinates[k + 2])
    for k in range(0, len(faces), 4):
        a, b, c, d = faces[k:k + 4]
        if c == d:
            mesh.Faces.AddFace(a, b, c)
        else:
            mesh.Faces.AddFace(a, b, c, d)
    return mesh


def _sand_mesh(xs, ys, values, z, *, crease=True, base=None):
    """Closed sand mesh of thickness ``values`` on top of ``base`` (default 0)."""
    if not any(values):
        return None
    if min(values) == max(values) and (base is None or min(base) == max(base)):
        floor = None if base is None else (base[0],) * 4
        xs, ys, values, base = (xs[0], xs[-1]), (ys[0], ys[-1]), (values[0],) * 4, floor
    mesh = _filled_mesh(*_mesh_lists(xs, ys, values, z, base))
    # Do not average the vertical side normals into the sand surface.
    if crease:
        mesh.Unweld(math.radians(55), True)
    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh


def _net(xs, ys, heights, u_inner):
    """Flat x, y, z of the control net, u (along X) inner or v (along Y) inner."""
    nx, ny = len(xs), len(ys)
    if u_inner:  # the order of heights: index i + j * nx
        us = list(xs) * ny
        vs = list(chain.from_iterable(map(repeat, ys, repeat(nx))))
        zs = heights
    else:
        us = list(chain.from_iterable(map(repeat, xs, repeat(ny))))
        vs = list(ys) * nx
        zs = list(chain.from_iterable(heights[i::nx] for i in range(nx)))
    flat = [0.0] * (3 * nx * ny)
    flat[0::3], flat[1::3], flat[2::3] = us, vs, zs
    return flat


def _height_surface(xs, ys, heights):
    """NURBS surface whose control net has the absolute z ``heights``.

    The net goes to Rhino in one bulk call. CreateFromPoints only supplies
    clamped knots; its point order is checked at sample control points, so
    a different order is detected. If neither order fits, every control
    point is set by (u, v) as before.
    """
    from System import Double

    nx, ny = len(xs), len(ys)
    heights = list(heights)
    degrees = min(3, nx - 1), min(3, ny - 1)
    samples = {(0, 0), (nx - 1, 0), (0, ny - 1), (nx - 1, ny - 1), (1, 0), (0, 1),
               (nx // 3, ny // 2), (2 * nx // 3, ny // 5), (nx // 2, 2 * ny // 3)}

    def control(i, j):
        return rg.Point3d(xs[i], ys[j], heights[i + j * nx])

    def matches(surface):
        if surface is None or surface.Points.CountU != nx or surface.Points.CountV != ny:
            return False
        for i, j in samples:
            p = surface.Points.GetControlPoint(i, j).Location
            if (p.X, p.Y, p.Z) != (xs[i], ys[j], heights[i + j * nx]):
                return False
        return True

    surface = None
    for u_inner in (False, True):
        try:
            points = _struct_array(rg.Point3d, _net(xs, ys, heights, u_inner), Double, 3)
            candidate = rg.NurbsSurface.CreateFromPoints(points, nx, ny, *degrees)
        except Exception:
            break
        if matches(candidate):
            surface = candidate
            break
    if surface is None:
        points = Array[rg.Point3d]([control(i, j) for i in range(nx) for j in range(ny)])
        surface = rg.NurbsSurface.CreateFromPoints(points, nx, ny, *degrees)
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


def _cap(part, tolerance):
    """Closed Brep of a trimmed piece, or None if its holes cannot be capped."""
    # Every piece still carries the whole control net: keep only the spans
    # inside its trim (same shape), which makes capping and display lighter.
    shrunk = part.DuplicateBrep()
    shrunk.Faces.ShrinkFaces()
    for candidate in (shrunk, part):
        capped = candidate.CapPlanarHoles(tolerance)
        if capped is not None and capped.IsValid and capped.IsSolid:
            if capped.SolidOrientation == rg.BrepSolidOrientation.Inward:
                capped.Flip()
            return capped
    return None


# Lifts of the trim plane (in tolerances) tried one after the other.
_TRIM_LIFTS = (0, 3, 9, 27)


def _trim_floor(solid, z, tolerance):
    """Keep the closed parts of ``solid`` above the plane at ``z``.

    Where the sand surface only touches the plane (saddles between funnels,
    tops of almost dry spots), the trim curves pinch and a piece cannot be
    capped. Then the plane is lifted by a few tolerances and the trim is
    repeated. Pieces that still fail but are thinner than ``_SLIVER``
    tolerances are invisible slivers and are left out.
    """
    message = "Die Sandhülle konnte nicht am Boden beschnitten werden."
    for lift in _TRIM_LIFTS:
        level = z + lift * tolerance
        # Plane trimming keeps the side opposite the normal: retain sand above.
        parts = solid.Trim(rg.Plane(rg.Point3d(0, 0, level), rg.Vector3d(0, 0, -1)),
                           tolerance)
        if parts is None or len(parts) == 0:
            continue
        result = []
        for part in parts:
            capped = _cap(part, tolerance)
            if capped is not None:
                result.append(capped)
            elif part.GetBoundingBox(True).Max.Z - level > _SLIVER * tolerance:
                message = "Der beschnittene Sand ist kein geschlossener Brep."
                break
        else:
            return result
    raise RuntimeError(f"{message} (Ebene z={z:g}, auch um bis zu "
                       f"{_TRIM_LIFTS[-1]} Toleranzen angehoben)")


_SLIVER = 20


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


def _layer_solid(xs, ys, base, top, z, limit, tolerance, index):
    """Closed Breps for the sand layer of step ``index`` between ``base`` and ``top``.

    Both are heights above the floor ``z`` on the same grid. Booleans between
    dense NURBS height fields with many piles are unreliable, so the layer is
    built as the smooth surface of all sand up to this step, closed at the
    floor. Where this layer is dry its surface is lowered by index * 8 * tol,
    so the older layers stay visible there and newer layers lie below older
    ones. The Brep therefore contains the older sand beneath it as well.
    """
    delta = [t - b for t, b in zip(top, base)]
    if not delta or max(delta) <= tolerance:
        return []
    if index == 1:
        return _smooth_solid(xs, ys, top, z, limit, tolerance)
    margin = 8 * tolerance * index
    peak = max(delta)
    heights = [z + t - margin * (1 - max(0.0, d) / peak) for t, d in zip(top, delta)]
    surface = _height_surface(xs, ys, heights)
    if min(heights) > z + 2 * tolerance:
        return [_close_down(surface, z, tolerance)]
    solid = _close_down(surface, min(min(heights), z) - 16 * tolerance, tolerance)
    return _trim_floor(solid, z, tolerance)


def _smooth_upper(xs, ys, values, z, limit, tolerance):
    """Smooth upper sand shell as a closed Brep (negative relief).

    ``values`` is the remaining thickness above the separator ``z``. The
    surface drops to ``z`` at the cuts (funnels below the fill plane) and is
    closed there, like the lower sand with the relief sign reversed.
    """
    return _smooth_solid(xs, ys, values, z, limit, tolerance)


def _build_all(jobs, *, parallel):
    """Results of argument-free jobs, in order.

    With ``parallel`` the jobs run in threads. RhinoCommon releases the GIL in
    its native geometry calls, so independent Brep builds (surface, trim,
    cap) overlap on several cores. Set PARALLEL_BREPS = False to build them
    one after the other.
    """
    if not (parallel and PARALLEL_BREPS) or len(jobs) < 2:
        return [job() for job in jobs]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(len(jobs), os.cpu_count() or 1)) as pool:
        return list(pool.map(lambda job: job(), jobs))


PARALLEL_BREPS = True


_SAND_COLOR = (201, 169, 118)

# Access of the per-step inputs: one branch of cut_geos per step, one list
# item of sand_colors / sand_heights per step.
_STEP_ACCESS = {"cut_geos": "tree", "sand_colors": "list", "sand_heights": "list"}

# Single cut geometries, which must not be split into one step per element
# (a Polyline, for example, is iterable).
_CUT_ITEMS = (rg.GeometryBase, rg.Point3d, rg.Line, rg.Circle, rg.Arc,
              rg.Polyline, rg.Rectangle3d, rg.Ellipse)


def _step_access(ghenv):
    """Set the access of cut_geos, sand_colors and sand_heights and re-solve."""
    if ghenv is None:
        return
    import Grasshopper

    access = Grasshopper.Kernel.GH_ParamAccess
    component = ghenv.Component
    changed = []
    for param in component.Params.Input:
        wanted = _STEP_ACCESS.get(param.NickName or "")
        if wanted is not None and param.Access != getattr(access, wanted):
            param.Access = getattr(access, wanted)
            changed.append(f"{param.NickName} → {wanted.capitalize()} Access")
    if not changed:
        return
    document = component.OnPingDocument()
    if document is not None:
        document.ScheduleSolution(
            1, Grasshopper.Kernel.GH_Document.GH_ScheduleDelegate(
                lambda _: component.ExpireSolution(False)),
        )
    raise ValueError(f"Zugriff umgestellt ({', '.join(changed)}); "
                     "die Berechnung startet neu.")


def _unwrap(value):
    return getattr(value, "Value", value) if hasattr(value, "ScriptVariable") else value


def _per_step(value):
    """Entries of a list input as a Python list; a single value is one entry."""
    if value is None:
        return []
    value = _unwrap(value)
    if hasattr(value, "AllData"):
        return list(value.AllData())
    if isinstance(value, (str, bytes)) or not hasattr(value, "__iter__"):
        return [value]
    return list(value)


def _step_cuts(value):
    """Cut geometry per step: tree branches, list items or a single geometry."""
    if value is None:
        return []
    if hasattr(value, "Branches"):
        return [list(branch) for branch in value.Branches]
    if (isinstance(value, (_CUT_ITEMS, Guid, str, bytes))
            or hasattr(value, "ScriptVariable") or not hasattr(value, "__iter__")):
        return [value]
    return list(value)


def _step_colors(value):
    """Colours per step; a single colour (also an RGB tuple) is one entry."""
    value = _unwrap(value)
    if isinstance(value, (tuple, list)) and value and all(
            isinstance(c, (int, float)) for c in value):
        return [value]
    if value is not None and all(hasattr(value, key) for key in ("R", "G", "B")):
        return [value]
    return _per_step(value)


def _step_heights(value, steps, height):
    """Initial sand height in the upper box per step; the last one repeats."""
    entries = _per_step(value)
    if not entries:
        raise ValueError("sand_heights braucht mindestens eine Höhe.")
    if any(_unwrap(entry) is None for entry in entries):
        raise ValueError("sand_heights enthält leere Einträge.")
    heights = [_number(entry, "sand_heights") for entry in entries]
    heights += heights[-1:] * (steps - len(heights))
    heights = heights[:steps]
    if min(heights) < 0 or max(heights) > height:
        raise ValueError(f"sand_heights müssen zwischen 0 und height ({height:g}) liegen.")
    if math.fsum(heights) > height:
        raise ValueError(f"Der Sand aller steps (Summe der sand_heights = "
                         f"{math.fsum(heights):g}) muss in die untere Box "
                         f"(height = {height:g}) passen.")
    return heights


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


def experiment(layout, param_1, param_2, cut_geos, hole_size, seed, length, width,
               height, wall_height, angle, time, diameter, sand_heights, *,
               mesh=True, mesh_size=0, crater=10, rounding=3,
               wall_color=None, floor_color=None, sand_colors=None,
               steps=1, step=1, distance=0,
               cache_id="assignment03", doc=None, force=False, ghenv=None):
    """Cache the chambers in the Rhino document; nothing is returned.

    The separator is at z=height, chambers run from z=0 to z=2*height.
    Custom apertures supplement the layout. ``time`` is normalized and clamped
    to 0-1: at 0 all sand of the current step is in its upper box, at 1 it has
    fully drained. Walls can be shorter than the sand envelope.
    ``wall_color``, ``floor_color`` and ``sand_colors`` set layer and
    material colours; empty inputs keep the defaults.

    ``steps`` upper boxes stand in a row along Y, spaced by width + distance.
    Box ``step`` is above the lower box, earlier boxes have moved on to -Y,
    later ones wait at +Y. The lower box holds the layers of steps 1 to
    ``step``; earlier steps are fully drained, later ones are still full.
    ``step = steps + 1`` moves all boxes past the lower box (all drained, the
    lower box is free).

    Per step N (entries beyond ``steps`` are ignored):

    * ``cut_geos``: branch N of a tree (or item N of a list of lists) holds
      the cuts of box N, drawn above the lower box; they supplement the
      layout. Missing branches: layout only. A single geometry or a tree with
      one branch belongs to step 1.
    * ``sand_heights``: height of the sand block in box N at time 0, in model
      units (0 to ``height``). A shorter list repeats its last height; the sum
      must fit into the lower box.
    * ``sand_colors``: colour of sand layer N; missing entries keep the
      default colour.

    With ``ghenv`` the component's inputs are switched to the access they
    need (``cut_geos`` Tree, ``sand_colors``/``sand_heights`` List Access).
    """
    from . import layer
    from .sand_tools import boxes, openings, buried_sand

    _step_access(ghenv)
    doc = layer._document(doc)
    tolerance = doc.ModelAbsoluteTolerance
    layout = str(getattr(layout, "Value", layout)).strip().lower()
    hole_size = str(getattr(hole_size, "Value", hole_size)).strip().lower()
    if layout not in ("single", "grid", "random", "none") or hole_size not in ("uniform", "random"):
        raise ValueError("layout: single/grid/random/none; hole_size: uniform/random.")
    length, width, height, wall_height, angle, time, diameter = (
        _number(value, name) for name, value in zip(
            "length width height wall_height angle time diameter".split(),
            (length, width, height, wall_height, angle, time, diameter),
        )
    )
    steps = 1 if steps is None else int(round(_number(steps, "steps")))
    step = 1 if step is None else int(round(_number(step, "step")))
    distance = 0.0 if distance is None else _number(distance, "distance")
    if steps < 1:
        raise ValueError("steps muss mindestens 1 sein.")
    # step = steps + 1 moves every upper box past the lower box.
    step = max(1, min(steps + 1, step))
    if min(length, width, height) <= tolerance or not 0 < angle < 90:
        raise ValueError("Boxmaße müssen größer als die Rhino-Toleranz sein; 0 < angle < 90°.")
    if min(wall_height, time, diameter, distance) < 0:
        raise ValueError("Negative Werte sind nicht erlaubt.")
    heights = _step_heights(sand_heights, steps, height)
    volumes = [h * length * width for h in heights]
    time = max(0.0, min(1.0, time))
    param_1 = max(-1, min(1, _number(param_1, "param_1")))
    param_2 = max(-1, min(1, _number(param_2, "param_2")))
    seed = int(_number(seed, "seed"))

    raw_colors = _step_colors(sand_colors)
    colors = {k: _color(raw_colors[k - 1] if k <= len(raw_colors) else None,
                        f"sand_colors[{k - 1}]", _SAND_COLOR)
              for k in range(1, steps + 1)}
    cuts = _step_cuts(cut_geos)

    plates = []
    for k in range(1, steps + 1):
        try:
            plates.append(openings(
                layout, param_1, param_2, cuts[k - 1] if k <= len(cuts) else None,
                hole_size, seed, length, width, height, diameter, tolerance, doc=doc,
            ))
        except ValueError as error:
            raise ValueError(f"cut_geos (step {k}): {error}") from error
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
    offsets = {k: (k - step) * (width + distance) for k in range(1, steps + 1)}
    sand = {k: [] for k in range(1, steps + 1)}

    if steps == 1 and step == 1:
        volume, fill = volumes[0], heights[0]
        sources = plates[0][0]
        has_slots = any(len(source) > 3 for source in sources)
        profiles = {}
        if mesh or not has_slots:
            xs, ys, lower, upper, _ = buried_sand(
                length, width, height, slope, volume, time, sources,
                mesh_size=mesh_size if mesh else 0, crater=crater, rounding=rounding,
                profiles=None if mesh else profiles,
            )
        else:
            xs, ys, lower, upper, _ = buried_sand(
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
            lower_solids, upper_solids = _build_all([
                partial(_smooth_solid, xs, ys, lower, clearance, height, tolerance),
                partial(_smooth_upper, xs, ys, upper, height + clearance, fill, tolerance),
            ], parallel=True)
            sand[1] = [*lower_solids, *upper_solids]
        else:
            from .sand_tools import sand_solids
            sand[1], _ = sand_solids(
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
        # (step, Y offset, job): the fields are solved in order, the shapes of
        # all layers and boxes are built afterwards (Breps at the same time).
        jobs = []
        for k, (sources, _, _) in enumerate(plates, 1):
            t = 1.0 if k < step else time if k == step else 0.0
            xs, ys, top, upper, _ = buried_sand(
                length, width, height, slope, volumes[k - 1], t, sources,
                mesh_size=mesh_size, crater=crater, rounding=rounding,
                base=cumulative, grid_sources=grid,
            )
            if k <= step:
                base = cumulative if cumulative is not None else [0.0] * len(top)
                if mesh:
                    layer_job = partial(_sand_mesh, xs, ys,
                                        [max(0.0, a - b) for a, b in zip(top, base)],
                                        clearance, base=base)
                else:
                    layer_job = partial(_layer_solid, xs, ys, base, top, clearance,
                                        height, tolerance, k)
                jobs.append((k, 0, layer_job))
                cumulative = top
            if mesh:
                upper_job = partial(_sand_mesh, xs, ys, upper, height + clearance)
            else:
                upper_job = partial(_smooth_upper, xs, ys, upper, height + clearance,
                                    heights[k - 1], tolerance)
            jobs.append((k, offsets[k], upper_job))
        results = _build_all([job for _, _, job in jobs], parallel=not mesh)
        for (k, dy, _), shapes in zip(jobs, results):
            if not isinstance(shapes, list):
                shapes = [] if shapes is None else [shapes]
            sand[k].extend(_shift(shapes, dy))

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
    layer.cache_geometry(
        groups, cache_id, doc=doc, force=force, palette=palette, root="CDF_Sandhaufen",
        transparencies={"walls": 0.82}, shadowless=("walls",),
    )
