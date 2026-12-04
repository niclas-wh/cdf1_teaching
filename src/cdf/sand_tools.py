"""RhinoCommon geometry and height-field computations for sand experiments (Rhino 7+).

Provides:
- Box and separator geometry creation
- Opening layout and cutting logic
- Height-field modeling for sand distribution
- Analytic sand solid (Brep) generation

All geometry is document-independent: the caller owns colors and materials.
"""

import math
import random
from array import array
from bisect import bisect_left, bisect_right
from functools import lru_cache
from operator import mul

import Rhino
import Rhino.Geometry as rg
from System import Array, Guid


_MAX_SLOT_SEGMENTS = 512


# =============================================================================
# Box and Opening Geometry
# =============================================================================

class _GeometryError(RuntimeError):
    """Base exception for geometry creation failures."""
    pass


def _positive(value, name, minimum=0.0):
    """Validate that a value is finite and positive."""
    value = float(value)
    if not math.isfinite(value) or value <= minimum:
        raise ValueError("{} must be finite and greater than {}".format(name, minimum))
    return value


def _control(value):
    """Clamp a control parameter to [-1, 1]."""
    value = 0.0 if value is None else float(value)
    if not math.isfinite(value):
        raise ValueError("Layout controls must be finite")
    return max(-1.0, min(1.0, value))


def _point(x, y, z=0.0):
    return rg.Point3d(x, y, z)


def _corners(a, b, z):
    """Create four corner points for a rectangle."""
    return [_point(-a, -b, z), _point(a, -b, z),
            _point(a, b, z), _point(-a, b, z)]


def _face(points, tol):
    """Create a Brep face from corner points."""
    brep = rg.Brep.CreateFromCornerPoints(*points, tol)
    if brep is None or not brep.IsValid:
        raise RuntimeError("Could not create a box face")
    return brep


def boxes(length, width, height, wall_height, tolerance, *, clearance=0):
    """Return ([lower floor Brep], [four lower and four upper wall Breps]).

    The centered footprint is length along X and width along Y. Lower walls
    start at z=0, upper walls at z=height. There are no top faces or
    separator here. Walls at or below tolerance are omitted.
    """
    tol = _positive(tolerance, "tolerance")
    a = _positive(length, "length", tol) / 2
    b = _positive(width, "width", tol) / 2
    height = _positive(height, "height", tol)
    wall_height = float(wall_height)
    if not math.isfinite(wall_height) or wall_height < 0:
        raise ValueError("wall_height must be finite and nonnegative")
    bottom = _corners(a + clearance, b + clearance, 0)
    walls = []
    levels = (0, height) if wall_height > tol else ()
    for z in levels:
        low = _corners(a + clearance, b + clearance, z)
        high = _corners(a + clearance, b + clearance, z + wall_height)
        for i in range(4):
            j = (i + 1) % 4
            walls.append(_face([low[i], low[j], high[j], high[i]], tol))
    return [_face(bottom, tol)], walls


def _layout_points(layout, param_1, param_2, rng, a, b, radius, tol):
    """Generate layout points based on the specified layout mode."""
    layout = "single" if layout is None else str(layout).strip().lower()
    p1 = _control(param_1)
    x, y = max(0, a - radius - tol), max(0, b - radius - tol)
    if layout in ("0", "single"):
        return [_point(p1 * x, _control(param_2) * y)]
    if layout in ("1", "grid"):
        nx = 1 + int(2 * (p1 + 1) + 0.5)
        ny = 1 + int(2 * (_control(param_2) + 1) + 0.5)
        dx, dy = 2 * a / nx, 2 * b / ny
        if min(dx, dy) < 2 * (radius + tol):
            raise ValueError("Grid openings do not fit with clearance")
        return [_point(-a + (i + 0.5) * dx, -b + (j + 0.5) * dy)
                for j in range(ny) for i in range(nx)]
    if layout in ("2", "random"):
        count = 1 + int(11.5 * (p1 + 1) + 0.5)
        if min(a, b) < radius + tol:
            raise ValueError("Random openings do not fit with clearance")
        separation = 2 * radius + tol
        points = []
        for _ in range(100 * count):
            if len(points) == count:
                break
            p = _point(rng.uniform(-x, x), rng.uniform(-y, y))
            if all(p.DistanceTo(q) >= separation for q in points):
                points.append(p)
        return points
    raise ValueError("Unknown layout: {!r}".format(layout))


def _find_geometry(guid, doc=None):
    """Geometry of a Guid from the Rhino document or the Grasshopper ghdoc."""
    docs = [doc, Rhino.RhinoDoc.ActiveDoc]
    try:
        import scriptcontext
        docs.append(scriptcontext.doc)
    except ImportError:
        pass
    for source in docs:
        objects = getattr(source, "Objects", None)
        if objects is None:
            continue
        # The Grasshopper document proxy (ghdoc) offers FindGeometry.
        find_geometry = getattr(objects, "FindGeometry", None)
        if find_geometry is not None:
            geometry = find_geometry(guid)
            if geometry is not None:
                return geometry
        find_id = getattr(objects, "FindId", None)
        if find_id is not None:
            obj = find_id(guid)
            if obj is not None:
                return obj.Geometry
    try:
        import rhinoscriptsyntax as rs
        geometry = rs.coercegeometry(guid)
    except Exception:
        geometry = None
    if geometry is None:
        raise ValueError("cut_geo verweist auf ein nicht gefundenes Rhino-Objekt.")
    return geometry


def _custom_items(value, doc=None):
    """Flatten common collections and unwrap Rhino objects / Grasshopper goo."""
    if value is None:
        return
    if isinstance(value, (rg.Point3d, rg.Curve)):
        yield value
    elif isinstance(value, rg.Line):
        yield rg.LineCurve(value)
    elif isinstance(value, (rg.Circle, rg.Arc)):
        yield rg.ArcCurve(value)
    elif isinstance(value, rg.Polyline):
        yield rg.PolylineCurve(value)
    elif isinstance(value, (rg.Rectangle3d, rg.Ellipse)):
        yield value.ToNurbsCurve()
    elif isinstance(value, rg.Point):
        yield value.Location
    elif isinstance(value, Guid):
        yield from _custom_items(_find_geometry(value, doc), doc)
    elif hasattr(value, "ScriptVariable"):
        unwrapped = value.ScriptVariable()
        if unwrapped is None or unwrapped is value or type(unwrapped) is type(value):
            unwrapped = getattr(value, "Value", None)
        if unwrapped is None or unwrapped is value or type(unwrapped) is type(value):
            raise ValueError("cut_geo konnte nicht als Rhino-Punkt oder -Kurve gelesen werden.")
        yield from _custom_items(unwrapped, doc)
    elif hasattr(value, "Geometry"):
        geometry = value.Geometry
        yield from _custom_items(geometry() if callable(geometry) else geometry, doc)
    elif hasattr(value, "Branches"):
        yield from _custom_items(value.Branches, doc)
    elif not isinstance(value, (str, bytes)):
        try:
            iterator = iter(value)
        except TypeError:
            raise ValueError("cut_geo erwartet Rhino-Punkte oder -Kurven.") from None
        for item in iterator:
            yield from _custom_items(item, doc)
        return
    else:
        raise ValueError("cut_geo erwartet Rhino-Punkte oder -Kurven.")


def _inside(p, a, b, tol=0.0):
    """Check if a point is inside the rectangle defined by +/- a, +/- b."""
    return p.IsValid and abs(p.X) <= a + tol and abs(p.Y) <= b + tol


def _portions(curve, boundary, a, b, tol):
    """Yield portions of a curve that are inside the rectangle."""
    if not curve.IsValid:
        return
    bounds = curve.GetBoundingBox(True)
    if (_inside(bounds.Min, a, b) and _inside(bounds.Max, a, b)):
        if curve.GetLength() > tol:
            yield curve
        return
    start, end = curve.Domain.T0, curve.Domain.T1
    cuts = {start, end}
    events = rg.Intersect.Intersection.CurveCurve(curve, boundary, tol, tol)
    if events is not None:
        for event in events:
            if event.IsOverlap:
                cuts.update((event.OverlapA.T0, event.OverlapA.T1))
            else:
                cuts.add(event.ParameterA)
    cuts = sorted(t for t in cuts if start <= t <= end)
    runs = []
    for lo, hi in zip(cuts, cuts[1:]):
        if not _inside(curve.PointAt(lo + (hi - lo) / 2), a, b, tol):
            continue
        if runs and runs[-1][1] == lo:
            runs[-1] = (runs[-1][0], hi)
        else:
            runs.append((lo, hi))
    if curve.IsClosed and len(runs) > 1 and runs[0][0] == start and runs[-1][1] == end:
        # Merge the first and last run across the seam of a closed curve.
        runs = [(runs[-1][0], runs[0][1])] + runs[1:-1]
    for lo, hi in runs:
        piece = curve if lo == start and hi == end else curve.Trim(lo, hi)
        if piece is not None and piece.IsValid and piece.GetLength() > tol:
            yield piece


def _disk(p, radius):
    """Create a circular disk curve."""
    return rg.Circle(p, radius).ToNurbsCurve()


def _capsule(p, q, radius):
    """Create a capsule-shaped curve (rounded rectangle between two points)."""
    dx, dy = q.X - p.X, q.Y - p.Y
    scale = radius / math.hypot(dx, dy)
    tangent = rg.Vector3d(dx * scale, dy * scale, 0)
    normal = rg.Vector3d(-tangent.Y, tangent.X, 0)
    slot = rg.PolyCurve()
    segments = (rg.Line(p - normal, q - normal),
                rg.Arc(q - normal, q + tangent, q + normal),
                rg.Line(q + normal, p + normal),
                rg.Arc(p + normal, p - tangent, p - normal))
    if not all(slot.Append(segment) for segment in segments):
        raise RuntimeError("Could not construct a rounded slot segment")
    return slot


def _checked(result, operation):
    """Validate a list of Breps."""
    breps = list(result) if result is not None else []
    if not breps or any(not brep.IsValid for brep in breps):
        raise RuntimeError("RhinoCommon could not " + operation)
    return breps


def _planar(curve, tol):
    """Create planar Breps from a curve."""
    return _checked(rg.Brep.CreatePlanarBreps(curve, tol), "build a planar region")


def _union(breps, tol, context):
    """Union a list of Breps."""
    if len(breps) <= 1:
        return breps
    result = rg.Brep.CreatePlanarUnion(Array[rg.Brep](breps), rg.Plane.WorldXY, tol)
    if result is not None and len(result) and all(part.IsValid for part in result):
        return list(result)

    # Use closed outlines when the planar Brep Boolean fails.
    if all(part.Faces.Count == 1 and part.Loops.Count == 1 for part in breps):
        curves = [part.Loops[0].To3dCurve() for part in breps]
        if all(curve is not None and curve.IsValid and curve.IsClosed for curve in curves):
            outlines = rg.Curve.CreateBooleanUnion(Array[rg.Curve](curves), tol)
            if outlines is not None and len(outlines) and all(
                curve.IsValid and curve.IsClosed for curve in outlines
            ):
                result = rg.Brep.CreatePlanarBreps(Array[rg.Curve](outlines), tol)
                if result is not None and len(result) and all(part.IsValid for part in result):
                    return list(result)
    raise RuntimeError(f"Rhino konnte {context} nicht vereinigen ({len(breps)} Teilflächen).")


def _slot(curve, radius, tol, budget):
    """Create a slot Brep from a curve."""
    ok, polyline = curve.TryGetPolyline()
    if not ok:
        fitted = curve.ToPolyline(max(tol * 0.5, radius / 64), math.pi / 12, 0.0, 0.0)
        if fitted is None:
            raise RuntimeError("Could not approximate a custom centerline")
        ok, polyline = fitted.TryGetPolyline()
    if not ok:
        raise RuntimeError("Could not get custom centerline segments")
    if polyline.Count - 1 > budget:
        raise ValueError("Eine Kurve in cut_geo hat mehr als {} Segmente.".format(_MAX_SLOT_SEGMENTS))
    capsules = []
    start = polyline[0]
    points = [start]
    for i in range(1, polyline.Count):
        end = polyline[i]
        if start.DistanceTo(end) > tol:
            capsules.extend(_planar(_capsule(start, end, radius), tol))
            points.append(end)
            start = end
    if not capsules:
        capsules = _planar(_disk(start, radius), tol)
    path = tuple((p.X, p.Y) for p in points)
    return _union(capsules, tol, "die Segmente des Kurvenschlitzes"), polyline.Count - 1, path


def _area(breps):
    """Calculate the total area of a list of Breps."""
    total = 0.0
    for brep in breps:
        props = rg.AreaMassProperties.Compute(brep)
        if props is None:
            raise RuntimeError("Could not measure the opening or separator area")
        try:
            total += props.Area
        finally:
            props.Dispose()
    return total


def _clip(regions, plate, a, b, tol):
    """Clip regions to the plate boundary."""
    clipped = []
    for region in regions:
        bounds = region.GetBoundingBox(True)
        if _inside(bounds.Min, a, b) and _inside(bounds.Max, a, b):
            clipped.append(region)
        else:
            result = rg.Brep.CreatePlanarIntersection(plate, region, rg.Plane.WorldXY, tol)
            clipped.extend(_checked(result, "clip an opening to the separator"))
    return clipped


def _sources(pieces, total_area, a, b):
    """Convert pieces to source tuples."""
    area_scale = total_area / sum(piece[1] for piece in pieces)
    sources = []
    for point, area, radius, path in pieces:
        flow_radius = math.sqrt(area_scale * area / math.pi)
        if path:
            x, y = path[0]
            sources.append((x, y, radius, path, flow_radius))
        else:
            sources.append((max(-a, min(a, point.X)), max(-b, min(b, point.Y)), flow_radius))
    return sources


def _as_circle(curve, tol):
    """Return the circle of a closed, circular XY curve, else None."""
    if not curve.IsClosed:
        return None
    ok, circle = curve.TryGetCircle(tol)
    if not ok or not circle.IsValid or circle.Radius <= 2 * tol:
        return None
    if abs(abs(circle.Normal.Z) - 1) > 1e-6:
        return None
    return circle


def _circle_region(circle, plate, a, b, tol):
    """Planar disk of a circle, clipped to the plate; [] if outside."""
    region = _planar(circle.ToNurbsCurve(), tol)
    bounds = region[0].GetBoundingBox(True)
    if _inside(bounds.Min, a, b) and _inside(bounds.Max, a, b):
        return region
    if (bounds.Min.X >= a or bounds.Max.X <= -a
            or bounds.Min.Y >= b or bounds.Max.Y <= -b):
        return []
    result = rg.Brep.CreatePlanarIntersection(plate, region[0], rg.Plane.WorldXY, tol)
    parts = [part for part in (result or []) if part is not None]
    if any(not part.IsValid for part in parts):
        raise RuntimeError("RhinoCommon could not clip a circular opening to the separator")
    return parts


def _difference(floor, cutters, tol):
    """Subtract planar cutters from planar Breps, one 2D Boolean each."""
    for cutter in cutters:
        cut_box = cutter.GetBoundingBox(True)
        next_floor = []
        for material in floor:
            box = material.GetBoundingBox(True)
            if (cut_box.Min.X >= box.Max.X or cut_box.Max.X <= box.Min.X
                    or cut_box.Min.Y >= box.Max.Y or cut_box.Max.Y <= box.Min.Y):
                next_floor.append(material)
                continue
            # Planar (2D) Boolean: an empty result means the piece is fully removed.
            result = rg.Brep.CreatePlanarDifference(material, cutter, rg.Plane.WorldXY, tol)
            if result is None:
                overlap = rg.Brep.CreatePlanarIntersection(
                    material, cutter, rg.Plane.WorldXY, tol)
                if overlap is None or len(overlap) == 0:
                    next_floor.append(material)  # bounding boxes overlap, regions do not
                    continue
                raise RuntimeError("RhinoCommon could not subtract an opening")
            parts = [part for part in result if part is not None]
            if any(not part.IsValid for part in parts):
                raise RuntimeError("RhinoCommon could not subtract an opening")
            next_floor.extend(parts)
        floor = next_floor
    return floor


def _perforate(plate, removed, a, b, tol):
    """Plate minus disjoint openings, or None if Rhino cannot build it so.

    Openings strictly inside the plate become holes (and their islands) of
    planar Breps built in one call from all outlines, instead of one Boolean
    per opening on an ever more perforated plate. Openings at the plate edge
    are subtracted afterwards. The caller checks the areas.
    """
    inner, edge = [], []
    for region in removed:
        box = region.GetBoundingBox(True)
        inside = (box.Min.X > -a + tol and box.Max.X < a - tol
                  and box.Min.Y > -b + tol and box.Max.Y < b - tol)
        (inner if inside else edge).append(region)
    floor = [plate]
    if inner:
        curves = [rg.Rectangle3d(rg.Plane.WorldXY, _point(-a, -b), _point(a, b)).ToNurbsCurve()]
        curves += [loop.To3dCurve() for region in inner for loop in region.Loops]
        if any(curve is None or not curve.IsValid for curve in curves):
            return None
        built = rg.Brep.CreatePlanarBreps(Array[rg.Curve](curves), tol)
        if built is None or len(built) == 0 or any(not part.IsValid for part in built):
            return None
        floor = list(built)
    return _difference(floor, edge, tol)


def _openings_xy(layout, param_1, param_2, cut_geo, hole_size, seed,
             length, width, height, diameter, tolerance):
    """Return ([(x, y, radius), ...], [outline curves], [separator Breps]).

    Layout controls are clamped to [-1, 1] (None means 0). 'Single' (0)
    uses X/Y offsets, 'grid' (1) maps them to 1-5 cells along X/Y, and
    'random' (2) maps param_1 to 1-24 requested circles and ignores param_2.
    Random placement uses a local integer seed (None means 0) and may
    return fewer circles after 100 attempts per opening. Grid and random
    reserve clearance for the nominal diameter.

    Custom apertures are added to the layout; none disables layout holes.
    Closed circles in cut_geo are cut as drawn: diameter and hole_size do not
    change them, and they also work with diameter=0.
    Slots are rounded strokes of tessellated in-footprint centerline runs,
    clipped again at the plate edge. A slot is a single continuous source
    per clipped centerline run. Any number of points, curves and circles can
    be combined; a single curve may have at most 512 segments.
    """
    tol = _positive(tolerance, "tolerance")
    a = _positive(length, "length", tol) / 2
    b = _positive(width, "width", tol) / 2
    _positive(height, "height", tol)
    mode = str(hole_size).strip().lower()
    random_size = mode == "random"
    size = float(diameter if hole_size is None or mode in ("uniform", "random") else hole_size)
    if not math.isfinite(size) or size < 0 or 0 < size <= 2 * tol:
        raise ValueError("Opening size must be zero or greater than twice tolerance")
    radius = size / 2
    seed = 0 if seed is None else int(seed)
    placement_rng = random.Random(seed)
    size_rng = random.Random(seed ^ 0xA5A5A5A5)
    corners = _corners(a, b, 0)
    plate = _face(corners, tol)
    custom = list(_custom_items(cut_geo))
    circles = [item for item in custom
               if isinstance(item, rg.Curve) and _as_circle(item, tol) is not None]
    if not radius and not circles:
        return [], [], [plate]
    items = list(custom)
    if layout != "none" and radius:
        items.extend(_layout_points(layout, param_1, param_2, placement_rng, a, b, radius, tol))
    boundary = None
    if any(isinstance(item, rg.Curve) for item in custom):
        boundary = rg.Rectangle3d(rg.Plane.WorldXY, corners[0], corners[2]).ToNurbsCurve()
    cutters, pieces = [], []
    for item in items:
        circle = _as_circle(item, tol) if isinstance(item, rg.Curve) else None
        if circle is not None:
            # Circles are used as drawn, independent of diameter / hole_size.
            regions = _circle_region(circle, plate, a, b, tol)
            if not regions:
                continue
            area = _area(regions)
            if not math.isfinite(area) or area <= 0:
                raise RuntimeError("Opening area is not positive and finite")
            cutters.extend(regions)
            pieces.append((_point(circle.Center.X, circle.Center.Y), area, circle.Radius, ()))
            continue
        if not radius:
            continue
        if isinstance(item, rg.Curve):
            candidates = _portions(item, boundary, a, b, tol)
        elif _inside(item, a, b) and abs(item.Z) <= tol:
            candidates = [_point(item.X, item.Y)]
        else:
            continue
        cut_radius = None
        for piece in candidates:
            if cut_radius is None:
                cut_radius = (size_rng.uniform(max(radius * 0.5, min(radius, 1.01 * tol)), radius)
                              if random_size else radius)
            if isinstance(piece, rg.Curve):
                regions, _, path = _slot(piece, cut_radius, tol, _MAX_SLOT_SEGMENTS)
            else:
                regions = _planar(_disk(piece, cut_radius), tol)
                path = ()
            regions = _clip(regions, plate, a, b, tol)
            area = _area(regions)
            if not math.isfinite(area) or area <= 0:
                raise RuntimeError("Opening area is not positive and finite")
            cutters.extend(regions)
            pieces.append((piece, area, cut_radius, path))
    if not cutters:
        if custom:
            raise ValueError("cut_geo hat keinen schneidbaren Abschnitt innerhalb der Lochplatte.")
        return [], [], [plate]
    # Grid/random cuts are already separated. Custom cuts can overlap or nest.
    removed = _union(cutters, tol, "die benutzerdefinierten Öffnungen") if custom else cutters
    removed_area = _area(removed)
    full_area = 4 * a * b
    # Area integration of trimmed planar Breps is only accurate to ~1e-6 relative.
    area_epsilon = max(tol * tol, 1e-6 * full_area)
    if full_area - removed_area <= area_epsilon:
        floor = []
    else:
        try:
            floor = _perforate(plate, removed, a, b, tol)
        except RuntimeError:
            floor = None
        if floor is None or abs(_area(floor) + removed_area - full_area) > area_epsilon:
            floor = _difference([plate], removed, tol)
    floor_area = _area(floor)
    if abs(floor_area + removed_area - full_area) > area_epsilon:
        raise RuntimeError(
            "Separator and opening areas do not add up to the footprint "
            f"(Platte {floor_area:.6g} + Öffnungen {removed_area:.6g} ≠ {full_area:.6g})"
        )
    outlines = [loop.To3dCurve() for brep in removed for loop in brep.Loops]
    if not outlines or any(c is None or not c.IsValid or not c.IsClosed for c in outlines):
        raise RuntimeError("Could not extract the opening outlines")
    return _sources(pieces, removed_area, a, b), outlines, floor


def openings(layout, param_1, param_2, cut_geo, hole_size, seed,
             length, width, height, diameter, tolerance, *, doc=None):
    """Build the plate at z=height from cuts within 0.1 m of it or World XY."""
    units = doc.ModelUnitSystem if doc is not None else Rhino.UnitSystem.Meters
    z_tolerance = 0.1 * Rhino.RhinoMath.UnitScale(Rhino.UnitSystem.Meters, units)
    local = []
    for item in _custom_items(cut_geo, doc):
        if not item.IsValid:
            raise ValueError("cut_geo enthält ungültige Geometrie.")
        if isinstance(item, rg.Curve):
            bounds = item.GetBoundingBox(True)
            z_min, z_max = bounds.Min.Z, bounds.Max.Z
        else:
            z_min = z_max = item.Z
        if not any(z - z_tolerance <= z_min <= z_max <= z + z_tolerance for z in (height, 0)):
            raise ValueError(
                f"cut_geo muss innerhalb von 0,1 m um z={height:g} oder z=0 liegen "
                f"(gemessen: z={z_min:g} bis {z_max:g})."
            )
        if isinstance(item, rg.Curve):
            item = rg.Curve.ProjectToPlane(item, rg.Plane.WorldXY)
            if item is None or not item.IsValid:
                raise RuntimeError("cut_geo konnte nicht auf die Schnittebene projiziert werden.")
        else:
            item = _point(item.X, item.Y)
        local.append(item)
    key = (layout, param_1, param_2, hole_size, seed, length, width, height,
           diameter, tolerance, tuple(map(_item_key, local)))
    if key not in _OPENINGS:
        if len(_OPENINGS) >= 16:
            del _OPENINGS[next(iter(_OPENINGS))]
        _OPENINGS[key] = _openings_xy(
            layout, param_1, param_2, local, hole_size, seed,
            length, width, height, diameter, tolerance,
        )
    sources, outlines, floor = _OPENINGS[key]
    sources = list(sources)
    # The caller moves the shapes: hand out copies of the cached ones.
    outlines = [curve.DuplicateCurve() for curve in outlines]
    floor = [brep.DuplicateBrep() for brep in floor]
    for shape in (*outlines, *floor):
        if not shape.Translate(0, 0, height):
            raise RuntimeError("Could not move the perforated plate")
    return sources, outlines, floor


# Plates of recent inputs: Booleans of many cuts are slow, and a new solution
# (e.g. another time) often keeps the cuts. Keys describe the projected cuts.
_OPENINGS = {}


def _item_key(item):
    """Hashable description of a projected cut (point or curve)."""
    if isinstance(item, rg.Point3d):
        return ("point", item.X, item.Y)
    box = item.GetBoundingBox(True)
    return ("curve", type(item).__name__, item.DataCRC(0), item.GetLength(),
            box.Min.X, box.Min.Y, box.Max.X, box.Max.Y)


# =============================================================================
# Height Field Modeling
# =============================================================================

# Extra lattice lines closer than this share of the regular cell width to a
# line that already exists are not created.
LINE_GAP = 0.3


def lattice(length, width, sources, mesh=0):
    """Grid lattice for the height field: (x coordinates, y coordinates).

    The regular lines (64 to 256 cells along the longer side) come first.
    Each source then asks for lines through its center and its cardinal rim
    points (center, center - radius, center + radius), one after the other
    in the order the sources were drawn. A requested line is only created if
    no existing line - regular or created before - lies within LINE_GAP of
    the regular cell width of that axis; otherwise it is left out.
    """
    step = max(length, width) / round(64 + 1.92 * mesh ** 2)
    nx = max(12, math.ceil(length / step))
    ny = max(12, math.ceil(width / step))

    def axis(size, count, coordinate):
        half = size / 2
        lines = [-half + size * i / count for i in range(count)] + [half]
        gap = LINE_GAP * size / count
        for source in sources:
            center, radius = source[coordinate], source[2]
            for position in (center, center - radius, center + radius):
                if not -half <= position <= half:
                    continue
                # Sorted lines: only the two neighbours can be within the gap.
                k = bisect_left(lines, position)
                if ((k == len(lines) or lines[k] - position > gap)
                        and (k == 0 or position - lines[k - 1] > gap)):
                    lines.insert(k, position)
        return lines

    return axis(length, nx, 0), axis(width, ny, 1)


def triangles(xs, ys):
    """Generate triangle indices for a grid.
    
    Yields (a, b, c) index tuples for each triangle.
    """
    nx = len(xs)
    for j in range(len(ys) - 1):
        for i in range(nx - 1):
            a = i + j * nx
            b, c, d = a + 1, a + nx + 1, a + nx
            if (i + j) % 2:
                yield a, b, d
                yield b, c, d
            else:
                yield a, b, c
                yield a, c, d


def _weights(xs, ys):
    """Integration weight of each grid point (index i + j * len(xs)).

    Every triangle of ``triangles`` covers half a cell, dx * dy / 2, and gives
    a third of it to each corner. The shares are added in triangle order.
    """
    nx = len(xs)
    weights = [0.0] * (nx * len(ys))
    widths = [u - x for x, u in zip(xs, xs[1:])]
    for j in range(len(ys) - 1):
        dy = ys[j + 1] - ys[j]
        row = j * nx
        for i, dx in enumerate(widths):
            share = dx * dy / 6
            a = row + i
            b, c, d = a + 1, a + nx + 1, a + nx
            if (i + j) % 2:
                weights[a] += share
                weights[b] += share
                weights[d] += share
                weights[b] += share
                weights[c] += share
                weights[d] += share
            else:
                weights[a] += share
                weights[b] += share
                weights[c] += share
                weights[a] += share
                weights[c] += share
                weights[d] += share
    return weights


@lru_cache(maxsize=8)
def _grid(length, width, sources, mesh):
    """Lattice and integration weights; shared by all steps on one grid."""
    xs, ys = lattice(length, width, sources, mesh)
    return xs, ys, _weights(xs, ys)


def _segments(path):
    """Segments (x, y, dx, dy, 1 / length^2) of a path of (x, y) tuples."""
    segments = []
    for (x, y), (u, v) in zip(path, path[1:]):
        dx, dy = u - x, v - y
        if norm := dx * dx + dy * dy:
            segments.append((x, y, dx, dy, 1 / norm))
    return segments


def _path_distance(px, py, segments):
    """Distance from (px, py) to a polyline given by ``_segments``."""
    best = math.inf
    for x, y, dx, dy, inv in segments:
        a, b = px - x, py - y
        t = max(0.0, min(1.0, (a * dx + b * dy) * inv))
        a, b = a - t * dx, b - t * dy
        best = min(best, a * a + b * b)
    return math.sqrt(best)


class _Near:
    """Grid points around one source with their distances, grown on demand.

    A source only reaches the grid points closer than its relief allows.
    Sorted lattice axes give that window by bisection, so the work per source
    scales with its reach instead of the whole grid. The window is a square
    of distances (row-major ``array``); ``reach`` cuts each row to the circle.
    Every point is returned once and the callers keep their exact per-point
    tests, so the results are the same as with the whole grid.
    """

    __slots__ = ("xs", "ys", "slope", "bounds", "x", "y", "segments", "span",
                 "radius", "box", "lower")

    def __init__(self, xs, ys, slope, x, y, path):
        self.xs, self.ys, self.slope = xs, ys, slope
        self.x, self.y = (x, y) if not path else path[0]
        self.segments = _segments(path) if path else ()
        if self.segments:
            us, vs = [p[0] for p in path], [p[1] for p in path]
            self.bounds = (min(us), min(vs), max(us), max(vs))
        else:
            self.bounds = (self.x, self.y, self.x, self.y)
        self.span = max(xs[-1] - xs[0], ys[-1] - ys[0])
        self.radius = -1.0
        self.box = (0, 0, 0, 0)
        self.lower = array("d")

    def _pad(self, radius):
        # Pad against rounding: a larger window never changes a result.
        return max(0.0, radius) * (1 + 1e-9) + 1e-9 * self.span

    def window(self, radius):
        """(radius, box, distances): the square (i0, i1, j0, j1) of grid
        points around the source that holds every point within ``radius``,
        with their distances in row-major order."""
        xs, ys = self.xs, self.ys
        padded = self._pad(radius)
        u0, v0, u1, v1 = self.bounds
        i0, i1 = bisect_left(xs, u0 - padded), bisect_right(xs, u1 + padded)
        j0, j1 = bisect_left(ys, v0 - padded), bisect_right(ys, v1 + padded)
        distances = []
        columns = xs[i0:i1]
        segments, x, y = self.segments, self.x, self.y
        for j in range(j0, j1):
            py = ys[j]
            if segments:
                distances.extend([_path_distance(px, py, segments) for px in columns])
            else:
                distances.extend([math.hypot(px - x, py - y) for px in columns])
        return max(0.0, radius), (i0, i1, j0, j1), distances

    def seed(self, radius, box, distances):
        """Keep a window for the lower field (heights: slope * distance)."""
        slope = self.slope
        self.radius, self.box = radius, box
        self.lower = array("d", [slope * d for d in distances])

    def reach(self, limit):
        """(indices, slope * distances) of all grid points with
        slope * distance <= limit, and possibly a few more."""
        radius = limit / self.slope
        if radius > self.radius:
            # Grow generously so a doubling search recomputes rarely.
            self.seed(*self.window(max(radius, 1.5 * self.radius)))
        xs, ys, nx, pad = self.xs, self.ys, len(self.xs), 1e-9 * self.span
        i0, i1, j0, j1 = self.box
        lower, size = self.lower, i1 - i0
        radius = self._pad(radius)
        u0, v0, u1, v1 = self.bounds
        x, y, square = self.x, self.y, radius * radius
        lo, hi = bisect_left(xs, u0 - radius, i0, i1), bisect_right(xs, u1 + radius, i0, i1)
        indices, distances = [], array("d")
        for j in range(bisect_left(ys, v0 - radius, j0, j1), bisect_right(ys, v1 + radius, j0, j1)):
            if not self.segments:
                # Cut the row to the circle; polylines keep the whole row.
                dy = ys[j] - y
                if (rest := square - dy * dy) < 0:
                    continue
                half = math.sqrt(rest) * (1 + 1e-9) + pad
                lo, hi = bisect_left(xs, x - half, i0, i1), bisect_right(xs, x + half, i0, i1)
            if lo < hi:
                row, offset = j * nx, (j - j0) * size - i0
                indices.extend(range(row + lo, row + hi))
                distances.extend(lower[offset + lo:offset + hi])
        return indices, distances


@lru_cache(maxsize=16)
def _prepare(length, width, height, slope, fill, sources, mesh, rounding=3, grid=None):
    """Prepare height field computation parameters.

    Returns (xs, ys, weights, kernels) for use in buried_sand. ``grid``
    optionally supplies the sources that define a lattice shared by several
    steps; the kernels always use ``sources``. Each kernel holds only the grid
    points within reach of its source (see ``_Near``); the upper relief is a
    pair of lists (indices, reliefs).
    """
    xs, ys, weights = _grid(length, width, sources if grid is None else grid, mesh)
    kernels = []
    if fill:
        grid_diagonal = math.hypot(max(b - a for a, b in zip(xs, xs[1:])),
                                   max(b - a for a, b in zip(ys, ys[1:])))
        for source in sources:
            x, y, radius = source[:3]
            rim = slope * radius
            crown = min(0.03 * fill / slope, radius * 0.20) * (rounding / 3)
            path, flow_radius = source[3:] if len(source) > 3 else ((), radius)
            # Leave a one-cell margin so no triangle bridges the slit at full drain.
            padding = grid_diagonal if path else 0.0
            stop = fill + slope * (radius + padding - crown / 2)
            speed = (3 * slope * slope * flow_radius * flow_radius * math.sqrt(height)) ** (1 / 3)
            near = _Near(xs, ys, slope, x, y, path)
            # The upper relief grows with the distance and reaches stop at
            # stop / slope + crown / 2: no point beyond can be cut.
            window = near.window(max(crown, stop / slope + crown / 2))
            _, (i0, i1, j0, j1), distances = window
            indices = (j * len(xs) + i for j in range(j0, j1) for i in range(i0, i1))
            cut_at, reliefs = [], []
            for i, d in zip(indices, distances):
                if (relief := slope * (d * d / (2 * crown) if d < crown
                                       else d - crown / 2)) < stop:
                    cut_at.append(i)
                    reliefs.append(relief)
            near.seed(*window)
            kernels.append((stop, speed, rim, near, (cut_at, reliefs),
                            slope * crown, slope * padding))
    return xs, ys, weights, kernels


def _pinches(delta, nx, ny):
    """Dry points where two triangles of ``triangles`` with one wet corner each
    share their dry edge (a pinch of the mesh).

    Only cells with wet and dry corners can hold such triangles; uniform rows
    are skipped in C. Triangles are visited in the order of ``triangles``.
    """
    wet = bytes(map(bool, delta))  # delta >= 0: wet means delta > 0
    edges, pinches = set(), set()
    for j in range(ny - 1):
        row = j * nx
        top, bottom = wet[row:row + nx], wet[row + nx:row + 2 * nx]
        if (0 not in top and 0 not in bottom) or (1 not in top and 1 not in bottom):
            continue
        for i in range(nx - 1):
            if top[i] + top[i + 1] + bottom[i] + bottom[i + 1] in (0, 4):
                continue
            a = row + i
            b, c, d = a + 1, a + nx + 1, a + nx
            for face in (((a, b, d), (b, c, d)) if (i + j) % 2 else ((a, b, c), (a, c, d))):
                if wet[face[0]] + wet[face[1]] + wet[face[2]] != 1:
                    continue
                edge = tuple(sorted(k for k in face if not wet[k]))
                if edge in edges:
                    pinches.add(edge[0])
                edges.add(edge)
    return pinches


def buried_sand(length, width, height, slope, volume, time, sources, *, mesh_size=0,
                crater=10, rounding=3, profiles=None, base=None, grid_sources=None):
    """Return (xs, ys, lower thicknesses, upper thicknesses, transferred volume).
    
    Compute the sand distribution in both chambers using a height field model.
    
    Args:
        length: X-dimension of the chamber footprint
        width: Y-dimension of the chamber footprint
        height: Z-distance between separator and fill plane
        slope: Tangent of the repose angle (tan(angle))
        volume: Initial sand volume in the upper chamber
        time: Normalized drain time, 0 (all sand above) to 1 (fully drained)
        sources: List of source tuples (x, y, radius, [path], [flow_radius])
        mesh_size: Mesh resolution parameter (0-10)
        crater: Crater strength parameter (0-10)
        rounding: Rounding parameter for peaks (0-10)
        profiles: Optional dict to receive profile information
        base: Optional lower sand surface (heights above the floor per grid
            point) that the new sand is poured onto; requires grid_sources
        grid_sources: Sources defining a lattice shared by several steps
        
    Returns:
        xs: X-coordinates of the grid
        ys: Y-coordinates of the grid
        lower: Lower chamber sand heights at each grid point (including base)
        upper: Upper chamber sand thicknesses at each grid point
        transferred: Volume of sand transferred to the lower chamber
    """
    fill = volume / (length * width)
    xs, ys, weights, kernels = _prepare(
        length, width, height, slope, fill, tuple(sources), mesh_size, rounding,
        None if grid_sources is None else tuple(grid_sources),
    )
    strength = crater / 10
    floor = [0.0] * len(weights) if base is None else [float(v) for v in base]
    if len(floor) != len(weights):
        raise ValueError("Der vorhandene Sand passt nicht zum Berechnungsraster.")
    lower = list(floor)
    if not kernels or not time:
        if profiles is not None:
            profiles.update(peaks=(), lower_peaks=(), rims=(), crowns=())
        return xs, ys, lower, [fill] * len(weights), 0.0

    # Normalize time: 1 is the moment the slowest aperture has fully drained.
    time = max(0.0, min(1.0, time))
    root_time = time ** (1 / 3) * max(stop / speed for stop, speed, *_ in kernels)
    peaks = [min(stop, root_time * speed) for stop, speed, *_ in kernels]
    cut = [0.0] * len(weights)
    for peak, (_, _, _, _, (cut_at, reliefs), _, _) in zip(peaks, kernels):
        for i, relief in zip(cut_at, reliefs):
            if (amount := peak - relief) > cut[i]:
                cut[i] = min(fill, amount)

    def integrate(values):
        return math.fsum(map(mul, weights, values))

    transferred = integrate(cut)
    floor_volume = integrate(floor)
    if transferred:
        # Values never drop below the floor, so a source cannot raise any point
        # with slope * distance >= peak - lowest + spread: its window suffices.
        lowest = min(floor)
        blend = (1 + strength) / 2

        def lower_field(factor):
            values = list(floor)
            for amplitude, (_, _, rim, near, _, crown, padding) in zip(peaks, kernels):
                peak = amplitude * factor
                r = min(rim, 0.5 * peak) if strength else 0.0
                c = min(crown, 0.5 * peak)
                # Keep a connected footprint even before the ridge is a cell wide.
                spread = max(0.0, padding - peak / 2)
                # Farther points satisfy peak - relief <= lowest <= values[i];
                # the margin covers rounding.
                limit = peak - lowest + spread
                limit += 1e-9 * (abs(peak) + abs(lowest) + spread) + 1e-300
                indices, distances = near.reach(limit)
                if not spread and not r:
                    # Round holes without rim: the common case, kept lean.
                    for i, relief in zip(indices, distances):
                        value = values[i]
                        if peak - relief <= value:
                            continue
                        if relief < c:
                            relief = 0.5 * (c + relief * (relief / c))
                        if (amount := peak - relief) > value:
                            # Same as min(height, amount), without the call.
                            values[i] = amount if amount < height else height
                    continue
                for i, distance in zip(indices, distances):
                    relief = max(0.0, distance - spread) if spread else distance
                    if peak - relief <= values[i]:
                        continue
                    if relief < r:
                        t = relief / r
                        u = 1 - t
                        bowl = 1 + 0.5 * u * u * (1 + 2 * t) - u * t * t
                        relief = r * ((1 - blend) * 0.5 * (1 + t * t) + blend * bowl)
                    elif not r and relief < c:
                        relief = 0.5 * (c + relief * (relief / c))
                    if (amount := peak - relief) > values[i]:
                        values[i] = min(height, amount)
            return values

        left, right = 0.0, 1.0
        low, lv = lower, 0.0
        high = lower_field(right)
        hv = integrate(high) - floor_volume
        doublings = 0
        while hv < transferred and not math.isclose(hv, transferred, rel_tol=1e-14):
            doublings += 1
            if doublings > 64:
                raise RuntimeError("Der Sand passt nicht mehr in die untere Box.")
            left, low, lv = right, high, hv
            right *= 2
            high = lower_field(right)
            hv = integrate(high) - floor_volume
        for _ in range(11):
            mid = (left + right) / 2
            values = lower_field(mid)
            amount = integrate(values) - floor_volume
            if amount < transferred:
                left, low, lv = mid, values, amount
            else:
                right, high, hv = mid, values, amount
        fraction = (transferred - lv) / (hv - lv) if hv > lv else 1.0
        fraction = max(0.0, min(1.0, fraction))
        lower = [a + fraction * (b - a) for a, b in zip(low, high)]
        factor = left + fraction * (right - left)
    else:
        factor = 0.0
    if profiles is not None:
        lower_peaks = [peak * factor for peak in peaks]
        profiles.update(
            peaks=peaks, lower_peaks=lower_peaks,
            rims=[min(k[2], 0.5 * p) if strength else 0.0
                  for k, p in zip(kernels, lower_peaks)],
            crowns=[k[5] for k in kernels],
        )
    # Open a minute clearance in the mesh at grid edges at exactly zero.
    if transferred:
        # Work on the new layer only; with base=None this is the whole pile.
        delta = [max(0.0, v - f) for v, f in zip(lower, floor)]
        while True:
            pinches = _pinches(delta, len(xs), len(ys))
            if not pinches:
                break
            for i in pinches:
                delta[i] = height * 1e-7
        correction = transferred / integrate(delta)
        lower = [f + v * correction for f, v in zip(floor, delta)]
    return xs, ys, lower, [fill - d for d in cut], transferred


# =============================================================================
# Analytic Sand Solids
# =============================================================================

def _solids(result, operation):
    """Validate and return solid Breps from a Rhino operation."""
    if result is None:
        raise _GeometryError("Rhino failed to {} sand solids.".format(operation))
    parts = list(result)
    for part in parts:
        if not part.IsValid or not part.IsSolid:
            raise _GeometryError("Rhino returned an invalid or open Brep: {}.".format(operation))
        if part.SolidOrientation == rg.BrepSolidOrientation.Inward:
            part.Flip()
    return parts


def _revolve(x, y, spans, tolerance):
    """Revolve exact line/Bezier spans, capping only the outermost ring."""
    origin = rg.Point3d(x, y, spans[0][0][1])
    axis = rg.Line(origin, rg.Point3d(x, y, origin.Z + 1.0))
    faces = []
    for index, span in enumerate(spans):
        is_arc = span[0] == "arc"
        points = [rg.Point3d(x + d, y, z) for d, z in (span[1:] if is_arc else span)]
        if is_arc:
            curve = rg.ArcCurve(rg.Arc(*points))
        elif len(points) == 2:
            curve = rg.LineCurve(*points)
        else:
            curve = rg.BezierCurve(points).ToNurbsCurve()
        surface = rg.RevSurface.Create(curve, axis)
        face = (None if surface is None else
                rg.Brep.CreateFromRevSurface(surface, False, index == len(spans) - 1))
        if face is None:
            raise _GeometryError("Rhino failed to revolve a sand profile.")
        faces.append(face)
    result = faces if len(faces) == 1 else rg.Brep.JoinBreps(faces, tolerance)
    parts = _solids(result, "close the revolved profile")
    if len(parts) != 1:
        raise _GeometryError("Expected one closed Brep per revolved sand profile.")
    return parts[0]


def _rounded_spans(z, sign, rise, slope, crown, offset):
    """Build z + sign * relief out to the plane z + sign * rise."""
    if not crown:
        return [((0.0, z), (rise / slope, z + sign * rise))]
    q = min(crown, math.sqrt(2 * crown * (rise - offset)))
    d = q / slope
    start = z + sign * offset
    end = z + sign * (offset + 0.5 * q * (q / crown))
    spans = [((0.0, start), (d / 2, start), (d, end))]
    if q == crown and rise > offset + crown / 2:
        spans.append(((d, end), ((rise + crown / 2 - offset) / slope, z + sign * rise)))
    return spans


def _lower_spans(z, base, slope, rim, crown, strength):
    """Build lower profile spans with optional rim blending."""
    if not rim:
        return _rounded_spans(z, -1, z - base, slope, crown, crown / 2)
    d = rim / slope
    blend = (1 + strength) / 2
    center, edge = z - (0.5 + blend) * rim, z - rim
    return [((0.0, center), (d / 3, center), (2 * d / 3, edge + rim / 3), (d, edge)),
            ((d, edge), ((z - base) / slope, base))]


def _mouth_arc(plane, slope, sharp_radius, radius):
    """Circular section tangent to the top plane and the funnel flank."""
    angle = math.atan(slope)
    center_r = sharp_radius + radius * math.tan(angle / 2)
    center_z = plane - radius

    def point(a):
        return center_r - radius * math.sin(a), center_z + radius * math.cos(a)

    return ("arc", point(angle), point(angle / 2), (center_r, plane))


def _mouth_spans(top, peak, slope, crown, margin, tolerance):
    """Build upper mouth profile spans."""
    drop_per_radius = 2 * math.sin(math.atan(slope) / 2) ** 2
    radius = min(crown / slope ** 2, 0.9 * max(0, peak - crown / 2) / drop_per_radius)
    if radius <= tolerance or radius * drop_per_radius <= tolerance:
        return _rounded_spans(top - peak, 1, peak + margin, slope, crown, 0.0)
    # Lift the lip slightly above the fill plane so the arc crosses it at
    # angle / 3 instead of touching it: a tangent circle on the top face makes
    # the Boolean fail once it reaches a wall or a neighbouring funnel.
    lift = radius * (1 - math.cos(math.atan(slope) / 3))
    sharp = (peak + crown / 2 + lift) / slope
    arc = _mouth_arc(top + lift, slope, sharp, radius)
    spans = _rounded_spans(top - peak, 1, arc[1][1] - (top - peak), slope, crown, 0.0)
    spans[-1] = (*spans[-1][:-1], arc[1])
    return [*spans, arc, (arc[-1], (arc[-1][0], top + lift + margin))]


def _box(length, width, bottom, top):
    """Create a bounding box Brep."""
    return rg.BoundingBox(rg.Point3d(-length / 2, -width / 2, bottom),
                          rg.Point3d(length / 2, width / 2, top)).ToBrep()


def _volume(parts):
    """Calculate the total volume of a list of Breps."""
    volumes = []
    for part in parts:
        props = rg.VolumeMassProperties.Compute(part)
        if props is None:
            raise _GeometryError("Rhino failed to measure a sand solid.")
        try:
            volumes.append(props.Volume)
        finally:
            props.Dispose()
    return math.fsum(volumes)


def _fit_lower(build, target, allowance, *, steps=12):
    """Fit a shared scale on lower peaks, reevaluating the rim/crown clamps.

    Every trial unites all piles with Booleans, so trials are expensive.
    Pile volumes grow about like scale ** 3 (cones), less where piles merge
    or reach the walls: each trial scale follows a power law through the last
    two trials (a secant on logarithmic scales, exponent 0.5-6), kept inside
    the bracket of scales known to give too little / too much sand. Returns
    the first build within ``allowance``, otherwise the best one (at most
    6 + steps trials, as before).
    """
    best = build(1.0)
    amount = _volume(best)
    error = abs(amount - target)
    if error <= allowance:
        return best

    low = (1.0, amount) if amount < target else (0.0, 0.0)
    high = (1.0, amount) if amount > target else None
    scale, previous, power = 1.0, None, 3.0
    try:
        for _ in range(6 + steps):
            if previous is not None and min(amount, previous[1]) > 0 and amount != previous[1]:
                estimate = math.log(amount / previous[1]) / math.log(scale / previous[0])
                if math.isfinite(estimate) and estimate > 0:
                    power = min(6.0, max(0.5, estimate))
            if amount > 0:
                trial = scale * (target / amount) ** (1 / power)
            else:
                trial = 2 * scale
            if high is None:
                trial = min(max(trial, 1.05 * low[0]), 4 * max(scale, low[0]))
            elif not low[0] < trial < high[0]:
                fraction = min(0.8, max(0.2, (target - low[1]) / (high[1] - low[1])))
                trial = low[0] + (high[0] - low[0]) * fraction
            parts = build(trial)
            value = _volume(parts)
            if abs(value - target) < error:
                best, error = parts, abs(value - target)
            if error <= allowance:
                return best
            if value < target:
                if value == low[1] and value > 0 and high is None:
                    return best  # Saturated lower chamber.
                low = max(low, (trial, value))
            elif high is None or trial < high[0]:
                high = (trial, value)
            previous, scale, amount = (scale, amount), trial, value
    except _GeometryError:
        # A trial can hit a near-tangent Boolean; retain the best valid geometry.
        pass
    return best


def slot_profiles(sources, height, slope, fill, time, rounding):
    """Generate profile information for slot sources.
    
    Returns a dict with peaks, lower_peaks, rims, and crowns.
    """
    stops, speeds, crowns = [], [], []
    for source in sources:
        radius = source[2]
        flow = source[4] if len(source) > 3 else radius
        crown = min(0.03 * fill, 0.20 * radius * slope) * (rounding / 3)
        stops.append(fill + slope * radius - crown / 2)
        speeds.append((3 * slope ** 2 * flow ** 2 * math.sqrt(height)) ** (1 / 3))
        crowns.append(crown)
    # Normalized time: 1 is the moment the slowest aperture has fully drained.
    end = max((stop / speed for stop, speed in zip(stops, speeds)), default=0.0)
    root_time = max(0.0, min(1.0, time)) ** (1 / 3) * end
    peaks = [min(stop, root_time * speed) for stop, speed in zip(stops, speeds)]
    return dict(peaks=peaks, lower_peaks=peaks, rims=(), crowns=crowns)


def _section_ridge(rail, width, crest, rise, tolerance):
    """Loft matching sections in planes normal to the open spline rail."""
    stations = rail.DivideByCount(12, True)
    if not stations or rail.IsClosed:
        raise _GeometryError("section loft needs an open rail")
    sections = []
    for t in stations:
        p, tangent = rail.PointAt(t), rail.TangentAt(t)
        normal = rg.Vector3d(-tangent.Y, tangent.X, 0)
        if not normal.Unitize():
            raise _GeometryError("invalid rail tangent")
        lift = rg.Vector3d(0, 0, rise)
        sections.append((p - normal * width, p + normal * width,
                         p + normal * crest + lift, p - normal * crest + lift))
    # Uniform knots give all four rails the same parameter at each station.
    rails = [rg.Curve.CreateInterpolatedCurve(
        Array[rg.Point3d]([section[i] for section in sections]),
        3, rg.CurveKnotStyle.Uniform,
    ) for i in range(4)]
    if any(rail is None or not rail.IsValid for rail in rails):
        raise _GeometryError("could not interpolate section rails")
    parts = []
    for i in range(4):
        surface = rg.NurbsSurface.CreateRuledSurface(rails[i], rails[(i + 1) % 4])
        face = surface.ToBrep() if surface is not None else None
        if face is None or not face.IsValid:
            raise _GeometryError(f"ruled surface failed on side {i + 1}")
        parts.append(face)
    for section in (sections[0], sections[-1]):
        cap = rg.Brep.CreateFromCornerPoints(*section, tolerance)
        if cap is None or not cap.IsValid:
            raise _GeometryError("section end cap failed")
        parts.append(cap)
    result = _solids(rg.Brep.JoinBreps(Array[rg.Brep](parts), tolerance), "join section ridge")
    if len(result) != 1:
        raise _GeometryError("section ridge did not join into one solid")
    return result


def _ridge(path, z, rise, half_width, tolerance, inverted=False):
    """Create a ridge or trough along a path."""
    points = [rg.Point3d(x, y, 0) for x, y in path]
    if len(points) == 1:
        x, y = path[0]
        spans = _rounded_spans(z + (-rise if inverted else rise),
                               1 if inverted else -1, rise, rise / half_width, 0, 0)
        return [_revolve(x, y, spans, tolerance)]
    rail = (rg.LineCurve(*points) if len(points) == 2 else
            rg.Curve.CreateInterpolatedCurve(points, min(3, len(points) - 1)))
    if rail is None or not rail.IsValid:
        raise _GeometryError("Rhino could not construct the spline ridge rail.")
    crest = min(half_width / 4, max(2 * tolerance, half_width / 100))
    try:
        parts = _section_ridge(rail, half_width, crest, rise, tolerance)
    except _GeometryError as exc:
        role = "upper trough" if inverted else "lower ridge"
        raise _GeometryError(f"Could not build the {role}: {exc}") from exc
    for part in parts:
        if inverted:
            part.Transform(rg.Transform.Mirror(rg.Point3d.Origin, rg.Vector3d.ZAxis))
        part.Translate(0, 0, z)
    return _solids(parts, "position the spline ridge")


def _subtract_all(parts, cutters, tolerance):
    """``parts`` minus all ``cutters``.

    One Boolean with every cutter at once avoids re-intersecting an ever more
    perforated solid for each cutter. If Rhino cannot do it in one call,
    the cutters are subtracted one after the other as before.
    """
    if len(cutters) > 1:
        try:
            result = _solids(rg.Brep.CreateBooleanDifference(
                Array[rg.Brep](parts), Array[rg.Brep](cutters), tolerance), "cut the upper fill")
            if result:
                return result
        except _GeometryError:
            pass
    for cutter in cutters:
        parts = [piece for part in parts for piece in _solids(
            rg.Brep.CreateBooleanDifference(part, cutter, tolerance), "cut the upper fill")]
        if not parts:
            break
    return parts


def sand_solids(length, width, height, clearance, slope, fill, sources, peaks,
                lower_peaks, rims, crowns, strength, tolerance, *, upper_parts=None):
    """Return (closed Breps, actual upper cut volume), lower chamber first.

    ``fill`` is the initial thickness above the separator. Peaks and crowns
    are heights, not distances. ``rims`` is retained for caller compatibility;
    the blended lower rim is recomputed from each hole radius and trial peak.
    The returned volume is measured from the upper Breps; reconciliation with
    the lower chamber is approximate and limited by capacity and Rhino Booleans.
    ``upper_parts`` supplies a prebuilt upper field Brep for spline apertures,
    bypassing the upper Boolean cuts while retaining the analytic lower piles.
    Initial construction failures raise rather than returning mesh substitutes.
    """
    if min(length, width, height, slope, tolerance) <= 0 or fill < 0 or clearance < 0:
        raise ValueError("Expected positive dimensions, slope and tolerance, and nonnegative fill and clearance.")
    if not 0 <= strength <= 1:
        raise ValueError("Expected strength between zero and one.")
    if fill <= tolerance:
        return [], 0.0

    floor = height + clearance
    top = floor + fill
    margin = 8 * tolerance
    upper = _solids([_box(length, width, floor, top)] if upper_parts is None else upper_parts,
                    "build the upper fill")
    peaks = tuple(peaks)
    if not peaks:
        return upper, 0.0
    sources, lower_peaks, crowns = map(tuple, (sources, lower_peaks, crowns))
    if any(len(values) != len(sources) for values in (peaks, lower_peaks, crowns)):
        raise ValueError("Expected one upper peak, lower peak and crown per source.")
    seen = set()
    cutters = []
    for source, peak, crown in zip(sources if upper_parts is None else (), peaks, crowns):
        x, y, _ = source[:3]
        key = (source, peak, crown)
        if peak <= tolerance or key in seen:
            continue
        seen.add(key)
        if len(source) > 3:
            cutters.extend(_ridge(source[3], top + margin, peak + margin,
                                  (peak + margin) / slope, tolerance, inverted=True))
        else:
            spans = _mouth_spans(top, peak, slope, crown, margin, tolerance)
            cutters.append(_revolve(x, y, spans, tolerance))
    if cutters:
        upper = _subtract_all(upper, cutters, tolerance)
    if not seen and upper_parts is None:
        return upper, 0.0

    area = length * width
    target = min(area * fill, max(0.0, area * fill - _volume(upper)))
    if not target or not any(peak > 0 for peak in lower_peaks):
        return upper, target

    clip = _box(length, width, clearance, floor)

    def build(scale):
        piles = []
        seen_profiles = set()
        for index, (source, peak, tip_crown) in enumerate(zip(sources, lower_peaks, crowns)):
            x, y, radius = source[:3]
            peak *= scale
            if peak <= tolerance:
                continue
            if len(source) > 3:
                base = clearance - margin * (index + 1)
                rise = clearance + peak - base
                piles.extend(_ridge(source[3], base, rise, rise / slope, tolerance))
                continue
            rim = min(slope * radius, peak / 2) if strength else 0.0
            crown = 0.0 if strength else min(tip_crown, peak / 2)
            key = (x, y, peak, rim, crown)
            if key in seen_profiles:
                continue
            seen_profiles.add(key)
            farthest = math.hypot(length / 2 + abs(x), width / 2 + abs(y))
            if peak - max(slope * farthest, 1.5 * rim, crown) > height + margin:
                return [_box(length, width, clearance, floor)]
            z = clearance + peak
            base = clearance - margin * (index + 1)
            spans = _lower_spans(z, base, slope, rim, crown, strength)
            piles.append(_revolve(x, y, spans, tolerance))
        if not piles:
            return []
        if len(piles) > 1:
            piles = _solids(rg.Brep.CreateBooleanUnion(piles, tolerance), "unite the lower piles")
        return [piece for pile in piles for piece in _solids(
            rg.Brep.CreateBooleanIntersection(pile, clip, tolerance), "clip the lower piles")]

    has_slots = any(len(source) > 3 for source in sources)
    lower = _fit_lower(build, target, max(target * 0.001, tolerance ** 3),
                       steps=4 if has_slots else 12)
    return lower + upper, target
