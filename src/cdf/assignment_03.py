"""Sandhaufen für Rhino 8 / Grasshopper Python 3.

Im Grasshopper-Python-3-Block (``cut_geo``: List Access, optional)::

    from cdf import assignment_03 as sand
    ids, transferred = sand.experiment(
        layout, param_1, param_2, cut_geo, hole_size, seed, length, width,
        height, wall_height, angle, time, diameter, volume,
        mesh=mesh, mesh_size=mesh_size, crater=crater, rounding=rounding,
        cache_id=str(ghenv.Component.InstanceGuid),
    )
    ghenv.Component.Hidden = True

Der untere Boden liegt bei z=0, die Lochplatte bei z=height. Eigene
Ausschnitte innerhalb von 0,1 m um die Lochplatte oder Welt-XY werden
senkrecht auf die Schnittebene projiziert.
Für transparente Wände den Rhino-Anzeigemodus „Gerendert“ verwenden.
``mesh`` wählt zwischen Vorschau-Meshes (True) und Volumenkörpern (False).
``layout="none"`` deaktiviert Layout-Löcher. ``cut_geo`` ergänzt jedes Layout.
Im Brep-Modus entstehen die Sandkörper als geschlossene Breps. Bei
Spline-Ausschnitten werden beide Kammern als glatte, einwertige NURBS-
Höhenflächen über dem Höhenfeld aufgebaut und an der jeweiligen
Bodenebene beschnitten; oben ist das Relief negativ (Trichter unter der
Füllebene), analog zum unteren Sand nur mit umgekehrtem Vorzeichen. Die
Flächen nähern das Höhenfeld an; sie enthalten keine Mesh-Facetten und
keine selbstüberschneidenden Schnitt-Lofts.
``mesh_size`` steuert auch die Dichte des Kontrollnetzes dieser Breps.
``rounding`` (0–10, Standard 3) steuert die oberen Trichterspitzen und bei
``crater=0`` die unteren Haufenspitzen. Im Brep-Modus steuert es zusätzlich
die Trichtermündungen. Die unteren Haufenfüße bleiben scharf.
``mesh_size`` (0–10) erhöht die Mesh-Auflösung von 64 auf 256 Grundintervalle
entlang der längeren Seite. ``crater`` (0–10) steuert die unteren Mulden;
bei 0 sind die Spitzen leicht abgerundet.
``geometry`` und ``cache`` bleiben für den einzelnen Sandhaufen verfügbar.

``angle`` ist der Böschungswinkel zur Horizontalen in Grad. ``diameter``
und ``height`` sind in Modelleinheiten, ``volume`` in Kubik-Modelleinheiten.
``diameter`` verbreitert die Mulde, ohne ihre Tiefe unter dem oberen Kreis
zu ändern. Zusätzliche Fallhöhe verbreitert und vertieft die Mulde.
"""

import math

import Rhino
import Rhino.Geometry as rg
from System import Array


def _number(value, name):
    value = float(getattr(value, "Value", value))
    if not math.isfinite(value):
        raise ValueError(f"{name} muss eine endliche Zahl sein.")
    return value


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

    # Die Bézier-Griffe ergeben dz/dr = 0 an der Achse und -slope am Rand.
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
    """Gibt (Lochkreis bzw. Punkt bei diameter=0, geschlossener Sand-Brep) zurück."""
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
    # Weiche Obergrenze: Auch bei großem Loch bleibt die Mulde über dem Boden.
    room = 0.65 * cone_radius - fall_radius
    rim_radius = fall_radius + room * (hole_radius / (room + hole_radius))
    if rim_radius == 0:
        apex = rg.Point3d(0, 0, cone_height)
        plane = rg.Plane(apex, rg.Vector3d(0, 0, -1))
        pile = rg.Cone(plane, cone_height, cone_radius).ToBrep(True)
    else:
        depth = cone_height * (0.05 + 0.20 * fall)
        # Das Integral des Rotationsprofils liefert das fehlende Kegelvolumen / pi.
        deficit = 7 / 30 * slope * rim_radius ** 3 + 3 / 10 * depth * rim_radius ** 2
        radius = (cone_radius ** 3 + 3 * deficit / slope) ** (1 / 3)
        pile = _crater_pile(radius, rim_radius, depth, slope, tolerance)

    if pile is None or not pile.IsValid or not pile.IsSolid:
        raise RuntimeError("Der Sandhaufen ist kein gültiger geschlossener Brep.")
    if pile.SolidOrientation == rg.BrepSolidOrientation.Inward:
        pile.Flip()
    return hole, pile


def cache(diameter, height, angle, volume, *, cache_id="assignment03", doc=None, force=False):
    """Synchronisiert Loch und Sandhaufen mit den Ebenen im Rhino-Dokument."""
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


def _sand_mesh(xs, ys, values, z, *, crease=True):
    from .sand_tools import triangles

    if not any(values):
        return None
    if min(values) == max(values):
        xs, ys, values = (xs[0], xs[-1]), (ys[0], ys[-1]), (values[0],) * 4
    mesh = rg.Mesh()
    mesh.Vertices.UseDoublePrecisionVertices = True
    top, bottom, boundary = {}, {}, {}

    def vertex(node, upper):
        indices = top if upper and values[node] > 0 else bottom
        if node not in indices:
            x, y = xs[node % len(xs)], ys[node // len(xs)]
            thickness = values[node] if indices is top else 0.0
            indices[node] = mesh.Vertices.Add(x, y, z + thickness)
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
    base = z - 2 * margin
    # A non-rational control net stays inside its height bounds and cannot
    # fold back in XY. Lower dry controls below the floor for a clean trim.
    # CreateFromPoints expects the flat grid u-fastest: index i + j * len(xs).
    nx = len(xs)
    points = Array[rg.Point3d]([
        rg.Point3d(x, y, z + value - margin * (1 - value / fill))
        for j, y in enumerate(ys)
        for i, x in enumerate(xs)
        for value in (values[i + j * nx],)
    ])
    surface = rg.NurbsSurface.CreateFromPoints(
        points, nx, len(ys), min(3, nx - 1), min(3, len(ys) - 1),
    )
    if surface is None or not surface.IsValid:
        raise RuntimeError("Die glatte obere Sandfläche konnte nicht erzeugt werden.")
    top = surface.ToBrep()
    faces = [top]
    projection = rg.Transform.PlanarProjection(
        rg.Plane(rg.Point3d(0, 0, base), rg.Vector3d.ZAxis),
    )
    for edge in top.DuplicateEdgeCurves(True):
        bottom = edge.DuplicateCurve()
        bottom.Transform(projection)
        side = rg.NurbsSurface.CreateRuledSurface(edge, bottom)
        if side is None:
            raise RuntimeError("Die Seitenfläche des oberen Sandes konnte nicht erzeugt werden.")
        faces.append(side.ToBrep())
    joined = rg.Brep.JoinBreps(Array[rg.Brep](faces), tolerance)
    if joined is None or len(joined) != 1:
        raise RuntimeError("Die glatte obere Sandhülle konnte nicht verbunden werden.")
    solid = joined[0].CapPlanarHoles(tolerance)
    if solid is None or not solid.IsValid or not solid.IsSolid:
        raise RuntimeError("Die glatte obere Sandhülle konnte nicht geschlossen werden.")
    if solid.SolidOrientation == rg.BrepSolidOrientation.Inward:
        solid.Flip()
    if not needs_trim:
        return [solid]

    # Plane trimming keeps the side opposite the normal: retain sand above z.
    parts = solid.Trim(rg.Plane(rg.Point3d(0, 0, z), rg.Vector3d(0, 0, -1)), tolerance)
    if parts is None or len(parts) == 0:
        raise RuntimeError("Die obere Sandhülle konnte nicht am Boden beschnitten werden.")
    result = []
    for part in parts:
        capped = part.CapPlanarHoles(tolerance)
        if capped is None or not capped.IsValid or not capped.IsSolid:
            raise RuntimeError("Der beschnittene obere Sand ist kein geschlossener Brep.")
        if capped.SolidOrientation == rg.BrepSolidOrientation.Inward:
            capped.Flip()
        result.append(capped)
    return result


def _smooth_upper(xs, ys, values, z, limit, tolerance):
    """Glatte obere Sandhülle als geschlossenes Brep (negatives Relief).

    ``values`` ist die Restschichtdicke über der Trennebene ``z``: Die
    Fläche fällt an den Ausschnitten bis auf ``z`` ab (Trichter unter der
    Füllebene) und wird dort verschlossen — analog zum unteren Sandkörper,
    nur mit umgekehrtem Vorzeichen des Reliefs.
    """
    return _smooth_solid(xs, ys, values, z, limit, tolerance)


def experiment(layout, param_1, param_2, cut_geo, hole_size, seed, length, width,
               height, wall_height, angle, time, diameter, volume, *,
               mesh=True, mesh_size=0, crater=10, rounding=3,
               cache_id="assignment03", doc=None, force=False):
    """Cache the two chambers and return (Rhino object IDs, transferred volume).

    The separator is at z=height, chambers run from z=0 to z=2*height.
    Custom apertures supplement the layout. Time is a nonnegative model parameter,
    not calibrated in seconds. Walls can be shorter than the sand envelope.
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
    if min(length, width, height) <= tolerance or not 0 < angle < 90:
        raise ValueError("Boxmaße müssen größer als die Rhino-Toleranz sein; 0 < angle < 90°.")
    if min(wall_height, time, diameter, volume) < 0 or volume > length * width * height:
        raise ValueError("Negative Werte sind nicht erlaubt; volume muss in die obere Box passen.")
    param_1 = max(-1, min(1, _number(param_1, "param_1")))
    param_2 = max(-1, min(1, _number(param_2, "param_2")))
    seed = int(_number(seed, "seed"))
    sources, outlines, separator = openings(
        layout, param_1, param_2, cut_geo, hole_size, seed,
        length, width, height, diameter, tolerance, doc=doc,
    )
    mesh = getattr(mesh, "Value", mesh)
    if not isinstance(mesh, bool):
        raise ValueError("mesh muss ein Boolean Toggle sein; Auflösung über mesh_size einstellen.")
    mesh_size = max(0, min(10, _number(mesh_size, "mesh_size")))
    crater = max(0, min(10, _number(crater, "crater")))
    rounding = max(0, min(10, _number(rounding, "rounding")))
    # Separate coincident render faces without changing the solved sand volumes.
    clearance = min(0.01 * min(length, width, height),
                    max(2 * tolerance, 1e-4 * max(length, width, height)))
    floor, walls = boxes(length, width, height, min(wall_height, height), tolerance,
                         clearance=clearance)
    slope = math.tan(math.radians(angle))
    has_slots = any(len(source) > 3 for source in sources)
    profiles = {}
    fill = volume / (length * width)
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
        sand_shapes = [m for m in (_sand_mesh(xs, ys, lower, clearance),
                                  _sand_mesh(xs, ys, upper, height + clearance))
                       if m is not None]
    elif has_slots:
        # Spline apertures cannot be cut analytically, so both chambers are
        # built as smooth height-field Breps: a single-valued non-rational
        # NURBS graph cannot fold or self-intersect, and capping at the
        # chamber floor closes it into one solid. The upper field is the
        # negative crater relief under the fill plane, mirroring the lower
        # piles.
        sand_shapes = [
            *_smooth_solid(xs, ys, lower, clearance, height, tolerance),
            *_smooth_upper(xs, ys, upper, height + clearance, fill, tolerance),
        ]
    else:
        from .sand_tools import sand_solids
        sand_shapes, transferred = sand_solids(
            length, width, height, clearance, slope, fill,
            sources, profiles.get('peaks', []), profiles.get('lower_peaks', []),
            profiles.get('rims', ()), profiles.get('crowns', []),
            crater / 10, tolerance,
        )
    palette = {
        "hole": ("01_Loch", (0, 0, 0), 0, 0),
        "sand": ("05_Sand_Matt", (201, 169, 118), 0, 0),
        "floor": ("03_Boeden", (132, 135, 132), 20, 0),
        "walls": ("04_Waende", (174, 193, 192), 70, 0.08),
    }
    ids = layer.cache_geometry(
        {"hole": outlines, "sand": sand_shapes,
         "floor": [*floor, *separator], "walls": walls},
        cache_id, doc=doc, force=force, palette=palette, root="CDF_Sandhaufen",
        transparencies={"walls": 0.82}, shadowless=("walls",),
    )
    return ids, transferred
