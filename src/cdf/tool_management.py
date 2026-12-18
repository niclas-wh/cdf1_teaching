"""Cutting tools and toolpaths for the clay box (Rhino 8 / Grasshopper Python 3).

Block "tool" (Grasshopper Python 3 component, no input needs a Type Hint,
all inputs Item Access; output ``tool``)::

    from cdf import tool_management as tm
    tool = tm.tool(num, tool_geo, tcp, axis, color, volume, ghenv)

Block "toolpath" (no Type Hints, all inputs Item Access; output ``toolpath``)::

    from cdf import tool_management as tm
    toolpath = tm.toolpath(
        tool_num, path_geo, lead_start, lead_end, tilt_start, tilt_end,
        spin_start, spin_end, ghenv,
    )

Inputs: ``num`` / ``tool_num`` whole number >= 0 (e.g. a Panel), ``tool_geo``
one closed planar curve or one closed solid Brep, ``path_geo`` one curve or
one point,
``tcp`` (tool center point) one point, ``axis``
one vector from the tcp along the tool axis (unconnected: +Y, half the
size of the profile or solid), ``color`` a Colour Swatch, its alpha included
(unconnected: opaque dark grey), ``volume`` a Boolean Toggle (unconnected:
False; see below),
angles in degrees (unconnected = 0). Curves, points and vectors may be
Grasshopper geometry, referenced Rhino objects or (tcp, axis) "x,y,z" text.

Data format: the first item of an output is a Python data object (``Tool``
or ``Toolpath``), which Grasshopper passes on by reference, without copying
or converting it; the other items are geometry for the Grasshopper preview:

* ``tool``: [Tool, profile curve or solid Brep, tcp Point3d, axis Line]
* ``toolpath``: [Toolpath, path curve or point]

The data objects are not iterable, so Grasshopper keeps each as one item.
``read_tools`` / ``read_toolpaths`` pick them out of the (merged) lists at
the ``tools`` / ``toolpaths`` inputs of ``assignment_04`` (recognized by
their ``cdf_type``, which also works across module reloads) and ignore the
preview items. Caching in Rhino and the tools at the ends of
the toolpaths are handled by ``assignment_04``.

Reference position of a tool: draw the profile in the Top view (XY plane);
it moves along -Z, ``axis`` points along the tool (handle); a part of the
axis along Z is ignored, an axis along Z is not allowed. On the path the
tool frame has -Z along the path tangent, the tool axis Y up (World Z,
World Y for a vertical tangent) and X to the right of the path. Then, about
the rotated axes: ``lead`` rotates about X (positive: the handle trails
against the feed), ``tilt`` about the path tangent and ``spin`` about the
tool axis Y.

For a curve input, ``volume`` True turns the tool into a solid: the profile
spun about the axis line through the tcp (in the plane of the profile). A
profile that crosses the axis sweeps the union of itself and its mirror image;
this union is the silhouette of the solid.
A solid Brep input is used directly, without revolving a curve; the
``volume`` toggle only applies to curve inputs. Its geometry is defined in
the tool's drawn position relative to ``tcp`` and ``axis``.
Along a toolpath, copies at the sampled tool positions are unioned to make
the cutter; increase ``path_resolution`` if the copies do not overlap.

``cutter`` builds the bodies a tool sweeps along a toolpath (or along its
first ``fraction`` of the length): a loft through the tool placed at the
start, the end and ``between`` positions in between (equal arc lengths,
angles linear from start to end values; a straight path with constant
angles needs only start and end), capped at both ends (a closed path gives
a closed loft without caps). A volume tool lofts its silhouette and closes
the loft with half solids behind the start and ahead of the end position
(one joined Brep; if joining fails, the capped loft plus the whole solids
at both ends). This is exact for an axis across the path and an
approximation for a strong lead. For a direct solid input, the positioned
solids are unioned; they must overlap into one closed Brep.
For a point input, the tool stays at that point in the default XY tool
orientation (with the toolpath angles applied); cutting requires a volume tool.
"""

import math

import Rhino.Geometry as rg
from System import Array, Double
from System.Collections.Generic import IEnumerable, List

from . import material_tools as mt

ROOT = "CDF_Clay"
TOOL_COLOR = (45, 45, 45)

# Default number of tool positions between start and end of a cutter.
PATH_RESOLUTION = 23

_ANGLES = ("lead_start", "lead_end", "tilt_start", "tilt_end", "spin_start", "spin_end")


# =============================================================================
# Data format
# =============================================================================

class Tool:
    """Data of a tool block: number, profile curve or direct solid, tcp, axis
    vector, colour (r, g, b), alpha (0 transparent - 1 opaque), volume flag,
    the closed curves a cutter lofts (``sections``: the profile or the
    silhouette) and the solids of a volume tool, all in the drawn position."""

    cdf_type = "tool"
    __slots__ = ("num", "profile", "tcp", "axis", "color", "alpha", "volume",
                 "sections", "solids", "caps", "direct_solid")

    def __init__(self, num, profile, tcp, axis, color, alpha=1.0, volume=False,
                 sections=None, solids=(), caps=((), ()), direct_solid=False):
        self.num, self.profile, self.tcp, self.axis = num, profile, tcp, axis
        self.color, self.alpha, self.volume = color, alpha, volume
        self.sections = [profile] if sections is None else sections
        self.solids = list(solids)
        # (front, back): half solids of revolution ahead of / behind the tool.
        self.caps = caps
        self.direct_solid = direct_solid

    def __repr__(self):
        return f"Tool {self.num}"


class Toolpath:
    """Data of a toolpath block: path curve or point, tool number and the
    (start, end) angles lead, tilt and spin in degrees."""

    cdf_type = "toolpath"
    __slots__ = ("path", "tool_num", "lead", "tilt", "spin")

    def __init__(self, path, tool_num, lead, tilt, spin):
        self.path, self.tool_num = path, tool_num
        self.lead, self.tilt, self.spin = lead, tilt, spin

    def __repr__(self):
        return f"Toolpath (tool {self.tool_num})"


def _data(value, kind, name):
    """Data objects of the type ``kind`` in an input; preview items are skipped."""
    found, other = [], set()
    for item in mt.flatten(value):
        if getattr(item, "cdf_type", None) == kind:
            found.append(item)
        else:
            other.add(type(item).__name__)
    if other and not found:
        raise ValueError(f"{name} expects outputs of the {kind} block "
                         f"(got {', '.join(sorted(other))}).")
    return found


def read_tools(value, name="tools"):
    """Tools of ``tool`` outputs by their number: {num: Tool}."""
    tools = {}
    for tool in _data(value, "tool", name):
        if tool.num in tools:
            raise ValueError(f"{name} contains tool {tool.num} more than once.")
        tools[tool.num] = tool
    return tools


def read_toolpaths(value, name="toolpaths"):
    """Toolpaths of ``toolpath`` outputs, in input order."""
    return _data(value, "toolpath", name)


# =============================================================================
# Geometry
# =============================================================================

def reference_plane(tcp, axis):
    """Plane of a tool as drawn: origin tcp, Y along the axis, normal against
    the feed (-Z), i.e. World Z without its part along the axis."""
    y = axis / axis.Length
    z = rg.Vector3d.ZAxis - y * rg.Vector3d.Multiply(rg.Vector3d.ZAxis, y)
    z = z / z.Length
    return rg.Plane(tcp, rg.Vector3d.CrossProduct(y, z), y)


def frame(path, t, lead=0.0, tilt=0.0, spin=0.0):
    """Tool plane at parameter ``t`` of ``path``; angles in degrees.

    X to the right of the path, Y up (tool axis), normal Z against the feed.
    lead, tilt and spin then rotate about the current X, Z and Y axes.
    """
    feed = path.TangentAt(t)
    up = rg.Vector3d.ZAxis
    if abs(rg.Vector3d.Multiply(feed, up)) > 1 - 1e-9:
        up = rg.Vector3d.YAxis
    axis = up - feed * rg.Vector3d.Multiply(up, feed)
    axis = axis / axis.Length
    back = -feed
    x, y, z = rg.Vector3d.CrossProduct(axis, back), axis, back
    for angle, index in ((lead, 0), (tilt, 2), (spin, 1)):
        if angle:
            rotation = rg.Transform.Rotation(math.radians(angle), (x, y, z)[index],
                                             rg.Point3d.Origin)
            x, y, z = rotation * x, rotation * y, rotation * z
    return rg.Plane(path.PointAt(t), x, y)


def end_frames(toolpath):
    """Tool planes at the start and the end of a Toolpath."""
    if isinstance(toolpath.path, rg.Point):
        return [frame_at(toolpath, 1.0)]
    domain = toolpath.path.Domain
    return [frame(toolpath.path, t, toolpath.lead[i], toolpath.tilt[i], toolpath.spin[i])
            for i, t in enumerate((domain.T0, domain.T1))]


def path_length(toolpath):
    """Length of a curve path; a point path has zero length."""
    return 0.0 if isinstance(toolpath.path, rg.Point) else toolpath.path.GetLength()


def frame_at(toolpath, f):
    """Tool plane at the length fraction ``f`` (0-1) of a Toolpath, angles
    linear between their start and end values."""
    if isinstance(toolpath.path, rg.Point):
        x, y, z = rg.Vector3d.XAxis, rg.Vector3d.YAxis, rg.Vector3d.ZAxis
        angles = (a + (b - a) * f for a, b in
                  (toolpath.lead, toolpath.tilt, toolpath.spin))
        for angle, index in zip(angles, (0, 2, 1)):
            if angle:
                rotation = rg.Transform.Rotation(math.radians(angle), (x, y, z)[index],
                                                 rg.Point3d.Origin)
                x, y, z = rotation * x, rotation * y, rotation * z
        return rg.Plane(toolpath.path.Location, x, y)
    ok, t = toolpath.path.NormalizedLengthParameter(f)
    if not ok:
        raise RuntimeError(f"Could not divide the toolpath of tool {toolpath.tool_num}.")
    return frame(toolpath.path, t,
                 *(a + (b - a) * f for a, b in (toolpath.lead, toolpath.tilt, toolpath.spin)))


def _placement(tool, plane):
    return rg.Transform.PlaneToPlane(reference_plane(tool.tcp, tool.axis), plane)


def place_tool(tool, plane):
    """Copy of a Tool's profile or solid with its tcp and axis on ``plane``."""
    xform = _placement(tool, plane)
    if getattr(tool, "direct_solid", False):
        copy = tool.solids[0].DuplicateBrep()
        if not copy.Transform(xform):
            raise RuntimeError(f"Could not place solid tool {tool.num}.")
        return copy
    copy = tool.profile.DuplicateCurve()
    copy.Transform(xform)
    return copy


def _closed_solid(brep, tolerance, message):
    """``brep`` as an outward oriented closed Brep (planar holes capped)."""
    if brep is not None and not brep.IsSolid:
        brep = brep.CapPlanarHoles(tolerance)
    if brep is None or not brep.IsValid or not brep.IsSolid:
        raise RuntimeError(message)
    if brep.SolidOrientation == rg.BrepSolidOrientation.Inward:
        brep.Flip()
    return brep


def _revolve(profile, tcp, axis, tolerance):
    """(silhouette curves, solid Breps, (front caps, back caps)) of
    ``profile`` spun about the axis line through ``tcp`` (projected into the
    plane of the profile).

    The halves of the silhouette on one side of the axis are spun by 360°
    (solids) and by 180° ahead of and behind the tool (caps, open surfaces).
    A silhouette curve is a half joined with its copy turned by 180°, so its
    loft along a path meets the caps edge to edge and joins with them into
    one closed cutter without tangent Boolean cases.
    """
    ok, plane = profile.TryGetPlane(tolerance)
    if not ok:
        raise ValueError("tool_geo must be a planar curve.")
    normal = plane.Normal
    direction = axis - normal * rg.Vector3d.Multiply(axis, normal)
    if direction.Length <= 1e-9:
        raise ValueError("For volume, axis must not be perpendicular to the profile.")
    direction = direction / direction.Length
    origin = plane.ClosestPoint(tcp)
    side = rg.Vector3d.CrossProduct(direction, normal)  # in the plane, across the axis
    turn = rg.Transform.Rotation(math.pi, direction, origin)  # = mirror in the plane
    mirrored = profile.DuplicateCurve()
    mirrored.Transform(turn)
    box = profile.GetBoundingBox(True)
    reach = 2 * (box.Diagonal.Length + origin.DistanceTo(box.Center))
    line = rg.Line(origin - direction * reach, origin + direction * reach)
    events = rg.Intersect.Intersection.CurveLine(profile, line, tolerance, tolerance)
    if events is None or events.Count == 0:
        # A ring: the profile lies on one side of the axis.
        halves = [profile]
    else:
        union = rg.Curve.CreateBooleanUnion(Array[rg.Curve]([profile, mirrored]), tolerance)
        if not union:
            raise RuntimeError("Could not build the silhouette of the volume tool.")
        pieces = []
        for outline in union:
            hits = rg.Intersect.Intersection.CurveLine(outline, line, tolerance, tolerance)
            params = sorted({value for event in (hits or []) for value in (
                (event.OverlapA.T0, event.OverlapA.T1) if event.IsOverlap
                else (event.ParameterA,))})
            # Pick the overload explicitly: pythonnet would choose Split(double).
            parts = (outline.Split.Overloads[IEnumerable[Double]](List[Double](params))
                     if params else None)
            for part in parts or [outline]:
                middle = part.PointAt(part.Domain.Mid)
                if rg.Vector3d.Multiply(middle - origin, side) > tolerance:
                    pieces.append(part)
        halves = list(rg.Curve.JoinCurves(Array[rg.Curve](pieces), tolerance) or [])
    if not halves:
        raise RuntimeError("Could not spin the volume tool.")

    def spin(curve, start, end):
        surface = rg.RevSurface.Create(curve, line, start, end)
        brep = None if surface is None else rg.Brep.CreateFromRevSurface(surface, False, False)
        if brep is None:
            raise RuntimeError("Could not spin the volume tool.")
        return brep

    feed = -reference_plane(tcp, axis).ZAxis
    silhouette, solids, front, back = [], [], [], []
    for half in halves:
        turned = half.DuplicateCurve()
        turned.Transform(turn)
        if half.IsClosed:  # ring: the half and its turned copy stay apart
            silhouette += [half, turned]
        else:
            silhouette += list(rg.Curve.JoinCurves(Array[rg.Curve]([half, turned]), tolerance))
        solids.append(_closed_solid(spin(half, 0, 2 * math.pi), tolerance,
                                    "Could not spin the volume tool."))
        first, second = spin(half, 0, math.pi), spin(half, math.pi, 2 * math.pi)
        ahead = rg.Vector3d.Multiply(first.GetBoundingBox(True).Center - origin, feed) > 0
        front.append(first if ahead else second)
        back.append(second if ahead else first)
    return silhouette, solids, (front, back)


_VOLUME_PARTS = {}  # volume parts of tools made by earlier module versions


def _volume_parts(tool, tolerance):
    """(sections, solids, (front caps, back caps)) of a tool. Tools that a
    tool block made before the caps existed (the block has not run again
    since the module was reloaded) get them here, once per tool."""
    caps = getattr(tool, "caps", ((), ()))
    if not getattr(tool, "volume", False) or caps[0]:
        return getattr(tool, "sections", [tool.profile]), getattr(tool, "solids", ()), caps
    key = id(tool)
    if key not in _VOLUME_PARTS or _VOLUME_PARTS[key][0] is not tool:
        if len(_VOLUME_PARTS) > 32:
            _VOLUME_PARTS.clear()
        parts = _revolve(tool.profile, tool.tcp, tool.axis, tolerance)
        _VOLUME_PARTS[key] = (tool, parts)
    return _VOLUME_PARTS[key][1]


def cutter(toolpath, tool, tolerance, between=PATH_RESOLUTION, fraction=1.0):
    """Closed Breps the tool sweeps along the toolpath or along its first
    ``fraction`` of the length (see module docstring); [] while the cut is
    still shorter than 10 tolerances."""
    path = toolpath.path
    if isinstance(path, rg.Point):
        if fraction <= 0:
            return []
        if not getattr(tool, "volume", False) or not tool.solids:
            raise ValueError("A point toolpath needs a volume tool.")
        xform = _placement(tool, frame_at(toolpath, fraction))
        copies = [solid.DuplicateBrep() for solid in tool.solids]
        for copy in copies:
            if not copy.Transform(xform):
                raise RuntimeError(f"Could not place tool {tool.num} at its point toolpath.")
        if any(not copy.IsValid or not copy.IsSolid for copy in copies):
            raise RuntimeError(f"Could not build the point cutter of tool {tool.num}.")
        return copies
    if fraction * path.GetLength() <= 10 * tolerance:
        return []
    closed = path.IsClosed and fraction >= 1
    direct_solid = getattr(tool, "direct_solid", False)
    constant = all(a == b for a, b in (toolpath.lead, toolpath.tilt, toolpath.spin))
    if (not direct_solid and constant and not path.IsClosed
            and path.IsLinear(tolerance)):
        count = 1  # intermediate positions would not change the body
    else:
        count = between + 1
    if fraction < 1:
        count = max(1, math.ceil(count * fraction))
    if closed and count < 3:
        # Start and end coincide: a closed loft needs 3 different positions.
        raise ValueError(f"A closed toolpath of tool {tool.num} needs "
                         "path_resolution >= 2; it does not cut.")
    xforms = [_placement(tool, frame_at(toolpath, fraction * i / count))
              for i in range(count if closed else count + 1)]
    if direct_solid:
        copies = []
        for xform in xforms:
            solid = tool.solids[0].DuplicateBrep()
            if not solid.Transform(xform):
                raise RuntimeError(f"Could not place solid tool {tool.num} along its toolpath.")
            copies.append(solid)
        result = rg.Brep.CreateBooleanUnion(Array[rg.Brep](copies), tolerance)
        if (not result or len(result) != 1
                or any(not item.IsValid or not item.IsSolid for item in result)):
            raise RuntimeError(
                f"Could not union the positioned solid tool {tool.num}; "
                "check the solid and increase path_resolution."
            )
        return list(result)

    sections, solids, (front, back) = _volume_parts(tool, tolerance)
    lofts = []
    for section in sections:
        curves = []
        for xform in xforms:
            curve = section.DuplicateCurve()
            curve.Transform(xform)
            curves.append(curve)
        loft = rg.Brep.CreateFromLoft(Array[rg.Curve](curves), rg.Point3d.Unset,
                                      rg.Point3d.Unset, rg.LoftType.Normal, closed)
        if loft is None or len(loft) != 1:
            raise RuntimeError(f"Could not loft the cutter of a toolpath of tool {tool.num}.")
        lofts.append(loft[0])
    message = f"The cutter of a toolpath of tool {tool.num} is not a closed Brep."
    if closed or not front:
        return [_closed_solid(loft, tolerance, message) for loft in lofts]

    def placed(breps, xform):
        copies = [brep.DuplicateBrep() for brep in breps]
        for copy in copies:
            copy.Transform(xform)
        return copies

    # Volume tool: lofts and half solids behind the start / ahead of the end
    # join into one closed cutter.
    joined = rg.Brep.JoinBreps(Array[rg.Brep](
        lofts + placed(back, xforms[0]) + placed(front, xforms[-1])), tolerance)
    if joined is not None and len(joined) == 1 and joined[0].IsSolid:
        return [_closed_solid(joined[0], tolerance, message)]
    # Fallback: capped lofts plus the whole solids at both ends.
    return ([_closed_solid(loft, tolerance, message) for loft in lofts]
            + placed(solids, xforms[0]) + placed(solids, xforms[-1]))


def _clear_old_cache(ghenv):
    """Remove objects that earlier versions of these blocks cached themselves
    and show the preview these versions had hidden (only once)."""
    if ghenv is not None:
        from . import layer
        if layer.clear_cache(mt.component_id(ghenv, ""), root=ROOT):
            mt.show_preview(ghenv, True)


# =============================================================================
# Blocks
# =============================================================================

def tool(num, tool_geo, tcp, axis=None, color=None, volume=None, ghenv=None, *, doc=None):
    """Output of the tool block: [Tool, profile curve or solid, tcp, axis line]."""
    from . import layer

    _clear_old_cache(ghenv)
    tolerance = layer._document(doc).ModelAbsoluteTolerance
    num = mt.integer(num, "num", 0)
    geometry = mt.geometry(tool_geo, "tool_geo", doc)
    curve_types = (rg.Curve, rg.Line, rg.Circle, rg.Arc, rg.Polyline,
                   rg.Rectangle3d, rg.Ellipse)
    if not isinstance(geometry, curve_types):
        bodies = mt.solids(geometry, "tool_geo", doc)
        if len(bodies) != 1:
            raise ValueError(f"tool_geo expects exactly one solid Brep (got {len(bodies)}).")
        solid = bodies[0]
        if not isinstance(solid, rg.Brep) or not solid.IsSolid:
            raise ValueError("tool_geo expects a closed solid Brep.")
        solid = solid.DuplicateBrep()
        center = mt.point(tcp, "tcp", doc)
        direction = (rg.Vector3d(0, 1, 0) if axis is None
                     else mt.vector(axis, "axis", doc))
        if direction.Length <= 1e-9:
            raise ValueError("axis must not be a zero vector.")
        if abs(direction.Z) > (1 - 1e-6) * direction.Length:
            raise ValueError("axis must not point along Z (the feed direction).")
        rgb, alpha = mt.color_alpha(color, "color", TOOL_COLOR)
        data = Tool(num, None, center, direction, rgb, alpha, True, (), (solid,),
                    ((), ()), direct_solid=True)
        return [data, solid, center, rg.Line(center, center + direction)]

    profile = mt.curve(geometry, "tool_geo", doc).DuplicateCurve()
    if not profile.IsClosed and not (profile.MakeClosed(tolerance) and profile.IsClosed):
        raise ValueError("tool_geo must be a closed curve.")
    if not profile.IsPlanar(tolerance):
        raise ValueError("tool_geo must be a planar curve.")
    center = mt.point(tcp, "tcp", doc)
    if axis is None:
        size = 0.5 * profile.GetBoundingBox(True).Diagonal.Length or 1.0
        direction = rg.Vector3d(0, size, 0)
    else:
        direction = mt.vector(axis, "axis", doc)
    if direction.Length <= 1e-9:
        raise ValueError("axis must not be a zero vector.")
    if abs(direction.Z) > (1 - 1e-6) * direction.Length:
        raise ValueError("axis must not point along Z (the feed direction).")
    rgb, alpha = mt.color_alpha(color, "color", TOOL_COLOR)
    line = rg.Line(center, center + direction)
    if mt.flag(volume, False):
        sections, solids, caps = _revolve(profile, center, direction, tolerance)
        data = Tool(num, profile, center, direction, rgb, alpha, True, sections, solids, caps)
        return [data, *solids, center, line]
    return [Tool(num, profile, center, direction, rgb, alpha), profile, center, line]


def toolpath(tool_num, path_geo, lead_start=None, lead_end=None, tilt_start=None,
             tilt_end=None, spin_start=None, spin_end=None, ghenv=None, *, doc=None):
    """Output of the toolpath block: [Toolpath, path curve or point]."""
    _clear_old_cache(ghenv)
    num = mt.integer(tool_num, "tool_num", 0)
    angles = {key: 0.0 if value is None else mt.number(value, key)
              for key, value in zip(_ANGLES, (lead_start, lead_end, tilt_start,
                                               tilt_end, spin_start, spin_end))}
    geometry = mt.geometry(path_geo, "path_geo", doc)
    if isinstance(geometry, (rg.Point, rg.Point3d, str)):
        path = rg.Point(mt.point(geometry, "path_geo", doc))
    else:
        path = mt.curve(geometry, "path_geo", doc).DuplicateCurve()
    data = Toolpath(path, num, *((angles[f"{name}_start"], angles[f"{name}_end"])
                                 for name in ("lead", "tilt", "spin")))
    return [data, path]


def _half_ellipsoid(place, direction):
    """Half of a unit sphere on the side of ``direction`` (+Z or -Z),
    transformed by ``place`` to half of an ellipsoid (open surface)."""
    origin = rg.Point3d.Origin
    arc = rg.ArcCurve(rg.Arc(rg.Plane(origin, rg.Vector3d.XAxis, direction), 1.0, 0.5 * math.pi))
    surface = rg.RevSurface.Create(arc, rg.Line(origin, origin + rg.Vector3d.ZAxis))
    brep = rg.Brep.CreateFromRevSurface(surface, False, False)
    brep.MakeDeformable()
    brep.Transform(place)
    return brep


def impact_tool(num, tool_geo, tcp, color=None, ghenv=None, *, doc=None):
    """Output of the impact tool block: [Tool, ellipsoid, tcp].

    ``tool_geo`` is an ellipsoid with its radii along X, Y and Z (equal
    radii: a sphere), ``tcp`` its lowest point. The tool moves along its
    toolpath with the tcp ahead: ``cutter`` lofts the equator and closes the
    loft with the lower half ahead and the upper half behind.
    """
    from . import layer

    tolerance = layer._document(doc).ModelAbsoluteTolerance
    num = mt.integer(num, "num", 0)
    tip = mt.point(tcp, "tcp", doc)
    rgb, alpha = mt.color_alpha(color, "color", TOOL_COLOR)

    # Centre and radii of the ellipsoid drawn with Grasshopper components.
    bodies = mt.solids(tool_geo, "tool_geo", doc)
    if len(bodies) != 1:
        raise ValueError(f"tool_geo expects exactly one ellipsoid (got {len(bodies)}).")
    box = bodies[0].GetBoundingBox(True)
    center = box.Center
    rx, ry, rz = 0.5 * box.Diagonal.X, 0.5 * box.Diagonal.Y, 0.5 * box.Diagonal.Z
    if min(rx, ry, rz) <= 10 * tolerance:
        raise ValueError("The radii of the ellipsoid are too small.")
    mass = rg.VolumeMassProperties.Compute(bodies[0])
    expected = 4 / 3 * math.pi * rx * ry * rz
    if mass is None or abs(abs(mass.Volume) - expected) > 0.01 * expected:
        raise ValueError("tool_geo must be an ellipsoid with its radii along X, Y and Z.")
    if tip.DistanceTo(rg.Point3d(center.X, center.Y, box.Min.Z)) > 10 * tolerance:
        mt.warn(ghenv, "tcp is not the lowest point of the ellipsoid; "
                       "the impact depth will be wrong.")

    # The same ellipsoid from two halves that meet at the equator.
    place = (rg.Transform.Translation(rg.Vector3d(center))
             * rg.Transform.Scale(rg.Plane.WorldXY, rx, ry, rz))
    front = _half_ellipsoid(place, -rg.Vector3d.ZAxis)
    back = _half_ellipsoid(place, rg.Vector3d.ZAxis)
    message = "The ellipsoid is not a closed Brep."
    joined = rg.Brep.JoinBreps(Array[rg.Brep]([front, back]), tolerance)
    if joined is None or len(joined) != 1:
        raise RuntimeError(message)
    solid = _closed_solid(joined[0], tolerance, message)
    equator = rg.Circle(rg.Plane.WorldXY, 1.0).ToNurbsCurve()
    equator.Transform(place)

    # The axis (+Y) only fixes how the ellipsoid is turned about the feed.
    data = Tool(num, equator, tip, rg.Vector3d(0, ry, 0), rgb, alpha, True,
                [equator], [solid], ([front], [back]))
    return [data, solid, tip]

