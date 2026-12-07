"""Sand pile experiment for Rhino 8 / Grasshopper Python 3.

In a Grasshopper Python 3 component (``cut_geos``: Tree Access, optional;
``sand_heights``, ``sand_colors``: List Access; ``ghenv=ghenv`` sets these
accesses automatically)::

    from cdf import assignment_03 as sand
    out = sand.experiment(
        layout, param_1, param_2, cut_geos, hole_size, seed, length, width,
        height, wall_height, angle, time, diameter, sand_heights,
        method=method, resolution=resolution, crater=crater, rounding=rounding,
        wall_color=wall_color, floor_color=floor_color, sand_colors=sand_colors,
        steps=steps, step=step, distance=distance, align=align, update=update,
        cache_id=str(ghenv.Component.InstanceGuid), ghenv=ghenv,
    )
    ghenv.Component.Hidden = True

The lower floor is at z=0, the perforated plate at z=height. Custom cuts
within 0.1 m of the plate or World XY are projected onto the cutting plane.
Use the "Rendered" display mode for transparent walls.

``method`` selects how the sand is shown: "Mesh" (exact preview meshes),
"Brep" (solids) or "SubD" (smooth closed SubDs, see ``_sand_subd``).
``experiment`` prints and returns a report for ``out``: the last run time of
every method, kept between solutions (also when a solution fails), so the
three methods can be compared.
``update`` (Boolean Toggle, optional): True (or unconnected) rebuilds the
geometry on every change of the other inputs; False leaves the geometry in
the Rhino document untouched until it is set to True again, which then
builds it from the current inputs.
``layout="none"`` disables layout holes; ``cut_geos`` supplement any layout.
Branch N of ``cut_geos`` holds the cuts of step N. Closed circles are cut
exactly as drawn, ignoring ``diameter`` and ``hole_size``; other curves
become slots and points become holes.
``sand_heights`` lists the initial height of the sand block in the upper box
per step (a shorter list repeats its last height).
``wall_color``, ``floor_color`` and ``sand_colors`` (one colour per step,
e.g. Colour Swatches, optional) set the layer and material colour of walls,
floors and sand.
Layers below CDF_SandPile: Lower_Box::Walls, ::Floor and ::Sand_k (the sand
of step k in the lower box) and, per step k, Step_k::Walls_k, ::Floor_k
(upper box and perforated plate) and ::Sand_k (the sand in its upper box).
Hole outlines are not drawn; empty layers of earlier versions or removed
steps are deleted.
``align="horizontal"`` (default): ``steps`` upper boxes stand in a row along
Y (spacing width + ``distance``); ``step`` selects the box above the lower
box; ``step = steps + 1`` moves all upper boxes past it.
``align="vertical"``: the upper boxes 1 to ``step`` are stacked above the
lower box, each one ``distance`` higher than the box below, box ``step``
on top; later boxes are not shown. Each step pours its own sand layer onto the layers of
the previous steps. All methods use the same height field: Brep mode
builds smooth single-valued NURBS height surfaces trimmed at their floor
(the Brep of a later layer also encloses the sand below it, no Booleans;
the upper relief is negative, funnels below the fill plane), meshes and
SubDs are exact layers.
``resolution`` (0-10) raises the grid from 64 to 256 base intervals along
the longer side and also sets the control net density of these Breps and of
the SubDs.
Extra grid lines through hole centers and rim points are left out where a
line already lies within ``sand_tools.LINE_GAP`` (10 %) of the cell width.
Independent Breps and SubDs are built in parallel threads (``PARALLEL_BREPS``).
``crater`` (0-10) controls the lower craters; at 0 the peaks are slightly
rounded. ``rounding`` (0-10, default 3) controls the upper funnel tips and
the lower peaks at ``crater=0``.
``geometry`` and ``cache`` remain available for a single sand pile.

``angle`` is the angle of repose to the horizontal in degrees. ``diameter``,
``height`` and ``sand_heights`` are in model units; ``volume`` of
``geometry``/``cache`` is in cubic model units.
``diameter`` widens the crater without changing its depth below the upper
circle. Additional fall height widens and deepens the crater.
"""

import math
import os
from functools import partial, wraps
from itertools import chain, compress, count, repeat
from operator import add, floordiv, gt, mod
from time import perf_counter, strftime

import Rhino
import Rhino.Geometry as rg
from System import Array, Guid


def _number(value, name):
    value = float(getattr(value, "Value", value))
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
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
        raise ValueError(f"{name} must be a colour (e.g. a Colour Swatch).")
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
        raise RuntimeError("Could not create the truncated cone.")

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
        raise RuntimeError("Could not create the surface of revolution of the crater.")

    bowl = rg.Brep.CreateFromRevSurface(surface, False, False)
    if bowl is None:
        raise RuntimeError("Could not create the crater as a Brep.")
    joined = rg.Brep.JoinBreps(Array[rg.Brep]([loft[0], bowl]), tolerance)
    if joined is None or len(joined) != 1:
        raise RuntimeError("Could not join the crater and the truncated cone.")
    return joined[0].CapPlanarHoles(tolerance)


def geometry(diameter, height, angle, volume):
    """Return (hole circle, or point if diameter=0, closed sand Brep)."""
    diameter = _number(diameter, "diameter")
    height = _number(height, "height")
    angle = _number(angle, "angle")
    volume = _number(volume, "volume")
    if diameter < 0 or height < 0 or volume <= 0 or not 0 < angle < 90:
        raise ValueError("diameter and height >= 0, volume > 0, 0 < angle < 90°.")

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
        raise RuntimeError("The sand pile is not a valid closed Brep.")
    if pile.SolidOrientation == rg.BrepSolidOrientation.Inward:
        pile.Flip()
    return hole, pile


_ROOT = "CDF_SandPile"
_OLD_ROOT = "CDF_Sandhaufen"  # German layer name of earlier versions


def _english_root(doc):
    """Rename the root layer of earlier versions in place.

    Its old child layers are deleted once empty (``_remove_unused_layers``).
    """
    old = doc.Layers.FindByFullPath(_OLD_ROOT, -1)
    if old >= 0 and doc.Layers.FindByFullPath(_ROOT, -1) < 0:
        doc.Layers[old].Name = _ROOT


def cache(diameter, height, angle, volume, *, cache_id="assignment03", doc=None, force=False):
    """Sync the sand pile with the layer Pile::Sand in the Rhino document."""
    from . import layer

    doc = layer._document(doc)
    _english_root(doc)
    _, pile = geometry(diameter, height, angle, volume)
    palette = {"sand": ("Pile::Sand", (207, 177, 126), 0, 0)}
    return layer.cache_geometry(
        {"sand": [pile]}, cache_id, doc=doc, force=force, palette=palette, root=_ROOT,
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


def _subd_lists(xs, ys, values, z, thin, base=None):
    """Vertices (flat x, y, z) and quads (flat a, b, c, d) of the control net
    of a closed sand SubD of thickness ``values`` on ``base``.

    Every grid cell with a wet corner (value > 0) gets a top and a bottom
    quad; a regular quad grid gives bicubic patches without extraordinary
    vertices. All nodes of these cells are at least ``thin`` thick, so top
    and bottom never touch and the net is a manifold; cells that meet only
    at a corner are joined by a neighbouring cell for the same reason.
    Open cell edges get vertical side quads. The sides use their own vertex
    copies at the same location, one set per box wall and one for the free
    edges: these double edges become creases (rim of the top and of the
    bottom, box corners), top and bottom stay smooth. Rows are handled as
    bit masks (bit i = cell i) as in ``_mesh_lists``.
    """
    nx, ny = len(xs), len(ys)
    cx, cy = nx - 1, ny - 1
    full = (1 << cx) - 1
    rows = [_row_bits(values[j * nx:(j + 1) * nx]) for j in range(ny)]
    cells = [(rows[j] | rows[j] >> 1 | rows[j + 1] | rows[j + 1] >> 1) & full
             for j in range(cy)]
    # Node i of row j: NE = cells[j] bit i, NW = bit i - 1, SE / SW likewise
    # in cells[j - 1]. Fill NW (resp. NE) where only NE + SW (NW + SE) have
    # sand; filled cells can create new such nodes, so repeat until none.
    changed = True
    while changed:
        changed = False
        for j in range(1, cy):
            above, below = cells[j], cells[j - 1]
            ne_sw = above & below << 1 & ~(above << 1) & ~below & full
            nw_se = above << 1 & below & ~above & ~(below << 1) & full
            if ne_sw or nw_se:
                cells[j] = above | ne_sw >> 1 | nw_se
                changed = True

    used, cell_nodes = [], []
    for j in range(ny):
        above = cells[j] if j < cy else 0
        below = cells[j - 1] if j else 0
        nodes = above | above << 1 | below | below << 1
        if nodes:
            used.extend(compress(range(j * nx, (j + 1) * nx), _flags(nodes, nx)))
        if above:
            cell_nodes.extend(compress(range(j * nx, j * nx + cx), _flags(above, cx)))
    m = len(used)
    slot = dict(zip(used, count()))
    floors = (list(map(add, repeat(z), map(base.__getitem__, used))) if base is not None
              else [z + 0.0] * m)
    tops = list(map(add, floors, map(max, map(values.__getitem__, used), repeat(thin))))
    px = list(map(xs.__getitem__, map(mod, used, repeat(nx))))
    py = list(map(ys.__getitem__, map(floordiv, used, repeat(nx))))

    # Top quad (a, b, c, d) counter-clockwise from above, bottom reversed.
    corners = [list(map(slot.__getitem__, map(add, cell_nodes, repeat(offset))))
               for offset in (0, 1, nx + 1, nx)]
    faces = [0] * (8 * len(cell_nodes))
    for k, corner in enumerate(corners):
        faces[k::8] = corner
        faces[7 - k::8] = list(map(add, corner, repeat(m)))

    # Open edges u -> v with the sand on the left (seen from above), keyed by
    # wall: 0 / 1 front / back, 2 / 3 left / right, 4 free edges in the box.
    edges = []
    for j in range(ny):
        above = cells[j] if j < cy else 0
        below = cells[j - 1] if j else 0
        wall, row = 0 if j == 0 else 1 if j == cy else 4, j * nx
        edges.extend((row + i, row + i + 1, wall) for i in _set_bits(above & ~below))
        edges.extend((row + i + 1, row + i, wall) for i in _set_bits(below & ~above))
    for j, right in enumerate(cells):
        left, row, up = right << 1, j * nx, (j + 1) * nx
        edges.extend((up + i, row + i, 2 if i == 0 else 4) for i in _set_bits(right & ~left))
        edges.extend((row + i, up + i, 3 if i == cx else 4) for i in _set_bits(left & ~right))

    coordinates = [0.0] * (6 * m)
    coordinates[0::3] = px + px
    coordinates[1::3] = py + py
    coordinates[2::3] = tops + floors
    sides = {}
    for u, v, wall in edges:
        quad = []
        for node in (u, v):
            key = (node, wall)
            if key not in sides:
                k = slot[node]
                sides[key] = 2 * (m + len(sides))
                coordinates += (px[k], py[k], tops[k], px[k], py[k], floors[k])
            quad.append(sides[key])
        (top_u, top_v), bottom_u, bottom_v = quad, quad[0] + 1, quad[1] + 1
        # Outward side quad: bottom u -> bottom v -> top v -> top u.
        faces += (bottom_u, bottom_v, top_v, top_u)
    return coordinates, faces


def _sand_subd(xs, ys, values, z, thin, *, base=None):
    """Closed sand SubD of thickness ``values`` on top of ``base`` (default 0).

    The control net of ``_subd_lists`` (one quad per grid cell) is turned
    into a SubD in one native call; its double edges become creases. The
    limit surface smooths the height field (peaks and funnel tips are
    rounded) and, by the convex hull property, stays at least about
    ``thin`` above its bottom, so a layer cannot pierce its base.
    """
    cutoff = 1e-6 * thin
    values = [v if v > cutoff else 0.0 for v in values]
    if not any(values):
        return None
    if min(values) == max(values) and (base is None or min(base) == max(base)):
        # A flat block: one cell, every edge creased, i.e. an exact box.
        floor = None if base is None else (base[0],) * 4
        xs, ys, values, base = (xs[0], xs[-1]), (ys[0], ys[-1]), (values[0],) * 4, floor
    mesh = _filled_mesh(*_subd_lists(xs, ys, values, z, thin, base))
    subd = rg.SubD.CreateFromMesh(mesh, rg.SubDCreationOptions.InteriorCreases)
    if subd is None or not subd.IsValid:
        raise RuntimeError("Could not create the sand as a SubD.")
    return subd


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
            raise RuntimeError("Could not create the smooth sand surface.")
        for i in range(nx):
            for j in range(ny):
                surface.Points.SetPoint(i, j, control(i, j))
    if not surface.IsValid:
        raise RuntimeError("Could not create the smooth sand surface.")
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
            raise RuntimeError("Could not create a side face of the sand.")
        faces.append(side.ToBrep())
    joined = rg.Brep.JoinBreps(Array[rg.Brep](faces), tolerance)
    if joined is None or len(joined) != 1:
        raise RuntimeError("Could not join the smooth sand shell.")
    solid = joined[0].CapPlanarHoles(tolerance)
    if solid is None or not solid.IsValid or not solid.IsSolid:
        raise RuntimeError("Could not close the smooth sand shell.")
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
    message = "Could not trim the sand shell at the floor."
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
                message = "The trimmed sand is not a closed Brep."
                break
        else:
            return result
    raise RuntimeError(f"{message} (plane z={z:g}, also lifted by up to "
                       f"{_TRIM_LIFTS[-1]} tolerances)")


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


def _inset(coordinates, amount):
    """Grid coordinates with both outer lines moved inward by ``amount``."""
    coordinates = list(coordinates)
    coordinates[0] += amount
    coordinates[-1] -= amount
    return coordinates


def _layer_solid(xs, ys, base, top, z, limit, tolerance, index, inset=0.0, drop=0.0):
    """Closed Breps for the sand layer of step ``index`` between ``base`` and ``top``.

    Both are heights above the floor ``z`` on the same grid. Booleans between
    dense NURBS height fields with many piles are unreliable, so the layer is
    built as the smooth surface of all sand up to this step, closed at the
    floor. Where this layer is dry its surface is lowered by index * 8 * tol + drop,
    so the older layers stay visible there and newer layers lie below older
    ones. The Brep therefore contains the older sand beneath it as well.

    Its sides would lie on the sides of the older layers (same walls, from
    the floor up) and flicker against them. So the outer grid lines of a
    later layer are moved ``inset`` inward: at the walls the older layers
    cover the lower part, the new layer only shows above them. The control
    net keeps its size, so this costs no time.

    In the same way ``drop`` lowers the dry parts further: 8 * tol alone is
    too close to the older surface for the depth buffer, so the new layer
    would shimmer through there. ``drop`` also covers the rise of the
    surface next to the walls caused by the inset.
    """
    delta = [t - b for t, b in zip(top, base)]
    if not delta or max(delta) <= tolerance:
        return []
    if index == 1:
        return _smooth_solid(xs, ys, top, z, limit, tolerance)
    if inset:
        xs, ys = _inset(xs, inset), _inset(ys, inset)
    margin = 8 * tolerance * index + drop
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

# Brep layers: dry parts of a later layer sink this many clearances per
# layer below the older sand (raise it if the newer layer still shimmers).
LAYER_DROP = 33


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
            changed.append(f"{param.NickName} -> {wanted.capitalize()} Access")
    if not changed:
        return
    document = component.OnPingDocument()
    if document is not None:
        document.ScheduleSolution(
            1, Grasshopper.Kernel.GH_Document.GH_ScheduleDelegate(
                lambda _: component.ExpireSolution(False)),
        )
    raise ValueError(f"Input access changed ({', '.join(changed)}); "
                     "the solution restarts.")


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
        raise ValueError("sand_heights needs at least one height.")
    if any(_unwrap(entry) is None for entry in entries):
        raise ValueError("sand_heights contains empty entries.")
    heights = [_number(entry, "sand_heights") for entry in entries]
    heights += heights[-1:] * (steps - len(heights))
    heights = heights[:steps]
    if min(heights) < 0 or max(heights) > height:
        raise ValueError(f"sand_heights must lie between 0 and height ({height:g}).")
    if math.fsum(heights) > height:
        raise ValueError(f"The sand of all steps (sum of sand_heights = "
                         f"{math.fsum(heights):g}) must fit into the lower box "
                         f"(height = {height:g}).")
    return heights


def _add_layer(groups, palette, key, name, shapes, color, shine=0, reflection=0):
    """Add the layer ``name`` (path below the root) with its shapes."""
    groups[key] = shapes
    palette[key] = (name, color, shine, reflection)


def _remove_unused_layers(doc, root, names):
    """Delete empty layers below ``root`` that ``names`` no longer use.

    These are the layers of earlier versions (01_Hole, 03_Floors, ...) and
    of steps that no longer exist. Layers with objects or sublayers are kept
    (Rhino refuses to delete a layer with objects or the current layer), so
    the user's own geometry is never removed.
    """
    keep = set()
    for name in names:
        parts = name.split("::")
        keep.update("::".join((root, *parts[:i])) for i in range(1, len(parts) + 1))
    prefix = root + "::"
    unused = [item for item in doc.Layers
              if not item.IsDeleted and item.FullPath.startswith(prefix)
              and item.FullPath not in keep]
    # Deepest first, so a parent is empty once its sublayers are gone.
    for item in sorted(unused, key=lambda item: item.FullPath.count("::"), reverse=True):
        children = item.GetChildren()
        if children and any(not child.IsDeleted for child in children):
            continue
        doc.Layers.Delete(item.Index, True)


def _shift(shapes, offset):
    """Move shapes by the (x, y, z) ``offset`` in place and return them."""
    if any(offset):
        for shape in shapes:
            if not shape.Translate(rg.Vector3d(*offset)):
                raise RuntimeError("Could not move an upper box.")
    return shapes


def _align(value):
    """Arrangement "horizontal" or "vertical" of the ``align`` input."""
    value = getattr(value, "Value", value)
    if value is None or not str(value).strip():
        return "horizontal"
    align = str(value).strip().lower()
    if align not in ("horizontal", "vertical"):
        raise ValueError(f'align must be "horizontal" or "vertical" (got {value!r}).')
    return align


def _mode(value):
    """Display method "mesh", "brep" or "subd" of the ``method`` input."""
    value = getattr(value, "Value", value)
    if isinstance(value, bool):  # older definitions with a Boolean Toggle
        return "mesh" if value else "brep"
    mode = str(value).strip().lower()
    if mode not in ("mesh", "brep", "subd"):
        raise ValueError(f'method must be "Mesh", "Brep" or "SubD" (got {value!r}).')
    return mode


def _experiment(layout, param_1, param_2, cut_geos, hole_size, seed, length, width,
               height, wall_height, angle, time, diameter, sand_heights, *,
               method="Mesh", resolution=0, crater=10, rounding=3,
               wall_color=None, floor_color=None, sand_colors=None,
               steps=1, step=1, distance=0, align="horizontal",
               cache_id="assignment03", doc=None, force=False, ghenv=None, update=True):
    """Cache the chambers in the Rhino document; print and return a report.

    The run time is measured from the checked inputs to the synchronized
    Rhino document (sand field, geometry of the chosen ``method`` and
    document update). The report (see ``_report``) shows it together with
    the last time of each method; it is kept per ``cache_id`` in
    ``scriptcontext.sticky`` and printed again if a later solution fails.

    The separator is at z=height, chambers run from z=0 to z=2*height.
    Custom apertures supplement the layout. ``time`` is normalized and clamped
    to 0-1: at 0 all sand of the current step is in its upper box, at 1 it has
    fully drained. Walls can be shorter than the sand envelope.
    ``wall_color``, ``floor_color`` and ``sand_colors`` set layer and
    material colours; empty inputs keep the defaults. ``method`` is "Mesh",
    "Brep" or "SubD" (case is ignored; a Boolean Toggle still selects Mesh
    for True and Brep for False), ``resolution`` (0-10) the grid density.

    The lower box holds the layers of steps 1 to ``step``; earlier steps are
    fully drained, later ones are still full. ``align`` arranges the
    ``steps`` upper boxes:

    * "horizontal" (default): the boxes stand in a row along Y, spaced by
      width + distance. Box ``step`` is above the lower box, earlier boxes
      have moved on to -Y, later ones wait at +Y. ``step = steps + 1`` moves
      all boxes past the lower box, which is then free; ``time`` (0-1) then
      runs through all steps in turn, e.g. with two steps 0-0.5 drains box 1
      and 0.5-1 box 2, so time=1 is the final state.
    * "vertical": boxes 1 to ``step`` are stacked above the lower box,
      each one ``distance`` higher than the box below, box 1 at the
      bottom and box ``step`` on top; later boxes are not shown (their layers stay empty). ``step`` is
      limited to ``steps``.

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

    ``update`` is handled by ``experiment``: with False nothing is solved
    and the document is left as it is until ``update`` is True again.
    """
    from . import layer
    from .sand_tools import boxes, openings, buried_sand

    _step_access(ghenv)
    start = perf_counter()
    doc = layer._document(doc)
    _english_root(doc)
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
        raise ValueError("steps must be at least 1.")
    align = _align(align)
    # Horizontal: step = steps + 1 moves every upper box past the lower box.
    step = max(1, min(steps + (align == "horizontal"), step))
    if min(length, width, height) <= tolerance or not 0 < angle < 90:
        raise ValueError("Box dimensions must exceed the Rhino tolerance; 0 < angle < 90°.")
    if min(wall_height, time, diameter, distance) < 0:
        raise ValueError("Negative values are not allowed.")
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
    mode = _mode(method)
    resolution = max(0, min(10, _number(resolution, "resolution")))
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
    # Offset (x, y, z) of upper box k and its sand from the place above the
    # lower box; vertical: boxes after step are not shown.
    if align == "vertical":
        offsets = {k: (0.0, 0.0, (k - 1) * distance) for k in range(1, steps + 1)}
        shown = range(1, step + 1)
    else:
        offsets = {k: (0.0, (k - step) * (width + distance), 0.0) for k in range(1, steps + 1)}
        shown = range(1, steps + 1)
    # Sand per step in the lower box (no offset) and in its upper box.
    lower_sand = {k: [] for k in range(1, steps + 1)}
    upper_sand = {k: [] for k in range(1, steps + 1)}

    # All steps share one lattice so that each layer lies exactly on the
    # sand of the previous steps.
    grid = tuple(source for sources, _, _ in plates for source in sources)
    cumulative = None
    # (step, offset, target, job): the fields are solved in order, the shapes of
    # all layers and boxes are built afterwards (Breps at the same time).
    jobs = []
    for k, (sources, _, _) in enumerate(plates, 1):
        if k not in shown:
            break
        if step > steps:
            # time runs through all steps in turn: step k drains during
            # [(k - 1) / steps, k / steps].
            t = max(0.0, min(1.0, time * steps - (k - 1)))
        else:
            t = 1.0 if k < step else time if k == step else 0.0
        xs, ys, top, upper, _ = buried_sand(
            length, width, height, slope, volumes[k - 1], t, sources,
            resolution=resolution, crater=crater, rounding=rounding,
            base=cumulative, grid_sources=grid,
        )
        if k <= step:
            base = cumulative if cumulative is not None else [0.0] * len(top)
            if mode == "mesh":
                layer_job = partial(_sand_mesh, xs, ys,
                                    [max(0.0, a - b) for a, b in zip(top, base)],
                                    clearance, base=base)
            elif mode == "subd":
                # Later layers get thinner minimum films: where a layer
                # runs dry, the layer below stays visible.
                layer_job = partial(_sand_subd, xs, ys,
                                    [max(0.0, a - b) for a, b in zip(top, base)],
                                    clearance, clearance / k, base=base)
            else:
                # Each later layer steps back from the walls by one more
                # inset (at most half the outer grid cell over all steps).
                gap = min(xs[1] - xs[0], xs[-1] - xs[-2], ys[1] - ys[0], ys[-1] - ys[-2])
                inset = min(clearance, 0.5 * gap / steps)
                # Dry parts sink LAYER_DROP clearances per layer plus the
                # rise from the inset at twice the slope, so older layers
                # cover them without shimmering.
                drop = (k - 1) * (LAYER_DROP * clearance + 2 * slope * inset)
                layer_job = partial(_layer_solid, xs, ys, base, top, clearance,
                                    height, tolerance, k, (k - 1) * inset, drop)
            jobs.append((k, (0, 0, 0), lower_sand, layer_job))
            cumulative = top
        if mode == "mesh":
            upper_job = partial(_sand_mesh, xs, ys, upper, height + clearance)
        elif mode == "subd":
            upper_job = partial(_sand_subd, xs, ys, upper, height + clearance, clearance)
        else:
            upper_job = partial(_smooth_upper, xs, ys, upper, height + clearance,
                                heights[k - 1], tolerance)
        jobs.append((k, offsets[k], upper_sand, upper_job))
    results = _build_all([job for *_, job in jobs], parallel=mode != "mesh")
    for (k, offset, target, _), shapes in zip(jobs, results):
        if not isinstance(shapes, list):
            shapes = [] if shapes is None else [shapes]
        target[k].extend(_shift(shapes, offset))

    # Layers: Lower_Box::{Walls, Floor, Sand_k} for the shared lower box and
    # the sand layer of every step in it; Step_k::{Walls_k, Floor_k, Sand_k}
    # for upper box k, its perforated plate and its sand. Hole outlines are
    # not drawn.
    palette, groups = {}, {}
    _add_layer(groups, palette, "lower_walls", "Lower_Box::Walls", list(lower_walls),
               wall_color, 70, 0.08)
    _add_layer(groups, palette, "lower_floor", "Lower_Box::Floor", list(floor), floor_color, 20)
    for k in range(1, steps + 1):
        _add_layer(groups, palette, f"lower_sand_{k}", f"Lower_Box::Sand_{k}",
                   lower_sand[k], colors[k])
    for k, (_, _, plate) in enumerate(plates, 1):
        if k not in shown:
            copies, plate = [], []
        elif any(offsets[k]):
            copies = [w.DuplicateBrep() for w in upper_walls]
        else:
            copies = upper_walls
        _add_layer(groups, palette, f"step_{k}_walls", f"Step_{k}::Walls_{k}",
                   _shift(copies, offsets[k]), wall_color, 70, 0.08)
        _add_layer(groups, palette, f"step_{k}_floor", f"Step_{k}::Floor_{k}",
                   _shift(plate, offsets[k]), floor_color, 20)
        _add_layer(groups, palette, f"step_{k}_sand", f"Step_{k}::Sand_{k}",
                   upper_sand[k], colors[k])
    walls = [key for key in palette if key.endswith("_walls")]
    layer.cache_geometry(
        groups, cache_id, doc=doc, force=force, palette=palette, root=_ROOT,
        transparencies=dict.fromkeys(walls, 0.82), shadowless=walls,
    )
    _remove_unused_layers(doc, _ROOT, [name for name, *_ in palette.values()])
    return mode, perf_counter() - start


_METHOD_NAMES = {"mesh": "Mesh", "brep": "Brep", "subd": "SubD"}
_TIMES = {}  # fallback outside Rhino


def _times(cache_id):
    """Run times of one component, kept across solutions and module reloads."""
    try:
        import scriptcontext
        store = scriptcontext.sticky
    except ImportError:
        store = _TIMES
    key = f"cdf_assignment03_times_{cache_id}"
    if key not in store:
        store[key] = {"last": None, "methods": {}}
    return store[key]


def _report(times):
    """Text for ``out``: the last time of each method."""
    if times["last"] is None:
        return "No solution computed yet."
    lines = ["Last run time per method:"]
    for key, name in _METHOD_NAMES.items():
        entry = times["methods"].get(key)
        lines.append(f"  {name:<5} " + (f"{entry[0]:8.3f} s  ({entry[1]})" if entry else "       -"))
    return "\n".join(lines)


def _update(value):
    """State of the ``update`` input; unconnected (None) means True."""
    value = getattr(value, "Value", value)
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


@wraps(_experiment)
def experiment(*args, **kwargs):
    times = _times(kwargs.get("cache_id", "assignment03"))
    if not _update(kwargs.pop("update", True)):
        # Paused: neither solve nor touch the document; setting update to
        # True again re-solves the component with the current inputs.
        report = "Update paused (update = False).\n" + _report(times)
        print(report)
        return report
    try:
        method, seconds = _experiment(*args, **kwargs)
    except Exception:
        if times["last"] is not None:
            print("This solution failed; last result:\n" + _report(times))
        raise
    stamp = strftime("%Y-%m-%d %H:%M:%S")
    times["last"] = (method, seconds, stamp)
    times["methods"][method] = (seconds, stamp)
    report = _report(times)
    print(report)
    return report
