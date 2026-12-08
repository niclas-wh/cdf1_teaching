"""Cutting tools and toolpaths for the clay box (Rhino 8 / Grasshopper Python 3).

Block "tool" (Grasshopper Python 3 component, no input needs a Type Hint,
all inputs Item Access; output ``tool``)::

    from cdf import tool_management as tm
    tool = tm.tool(num, tool_geo, tcp, axis, color, ghenv)

Block "toolpath" (no Type Hints, all inputs Item Access; output ``toolpath``)::

    from cdf import tool_management as tm
    toolpath = tm.toolpath(
        tool_num, path_geo, lead_start, lead_end, tilt_start, tilt_end,
        spin_start, spin_end, ghenv,
    )

Inputs: ``num`` / ``tool_num`` whole number >= 0 (e.g. a Panel), ``tool_geo``
and ``path_geo`` one curve (``tool_geo`` closed and planar; an almost
closed curve is closed within the Rhino tolerance), ``tcp`` (tool center point) one point, ``axis``
one vector from the tcp along the tool axis (unconnected: +Y, half the
size of the profile), ``color`` a Colour Swatch, its alpha included
(unconnected: opaque dark grey),
angles in degrees (unconnected = 0). Curves, points and vectors may be
Grasshopper geometry, referenced Rhino objects or (tcp, axis) "x,y,z" text.

Data format: the first item of an output is a Python data object (``Tool``
or ``Toolpath``), which Grasshopper passes on by reference, without copying
or converting it; the other items are geometry for the Grasshopper preview:

* ``tool``: [Tool, profile curve, tcp Point3d, axis Line]
* ``toolpath``: [Toolpath, path curve]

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

``cutter`` builds the body a tool sweeps along a toolpath: a loft through
the tool placed at the start, the end and ``between`` positions in
between (equal arc lengths, angles linear from start to end values; a
straight path with constant angles needs only start and end), capped at
both ends (a closed path gives a closed loft without caps).
"""

import math

import Rhino.Geometry as rg
from System import Array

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
    """Data of a tool block: number, profile curve, tcp, axis vector,
    colour (r, g, b) and alpha (0 transparent - 1 opaque)."""

    cdf_type = "tool"
    __slots__ = ("num", "profile", "tcp", "axis", "color", "alpha")

    def __init__(self, num, profile, tcp, axis, color, alpha=1.0):
        self.num, self.profile, self.tcp, self.axis = num, profile, tcp, axis
        self.color, self.alpha = color, alpha

    def __repr__(self):
        return f"Tool {self.num}"


class Toolpath:
    """Data of a toolpath block: path curve, tool number and the (start, end)
    angles lead, tilt and spin in degrees."""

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
    domain = toolpath.path.Domain
    return [frame(toolpath.path, t, toolpath.lead[i], toolpath.tilt[i], toolpath.spin[i])
            for i, t in enumerate((domain.T0, domain.T1))]


def place_tool(tool, plane):
    """Copy of the profile of a Tool with its tcp and axis on ``plane``."""
    copy = tool.profile.DuplicateCurve()
    copy.Transform(rg.Transform.PlaneToPlane(reference_plane(tool.tcp, tool.axis), plane))
    return copy


def cutter(toolpath, tool, tolerance, between=PATH_RESOLUTION):
    """Closed Brep the tool sweeps along the toolpath (see module docstring)."""
    path = toolpath.path
    closed = path.IsClosed
    constant = all(a == b for a, b in (toolpath.lead, toolpath.tilt, toolpath.spin))
    if constant and not closed and path.IsLinear(tolerance):
        count = 1  # intermediate positions would not change the body
    else:
        count = between + 1
    if closed and count < 3:
        # Start and end coincide: a closed loft needs 3 different positions.
        raise ValueError(f"A closed toolpath of tool {tool.num} needs "
                         "path_resolution >= 2; it does not cut.")
    sections = []
    for i in range(count if closed else count + 1):
        f = i / count
        ok, t = path.NormalizedLengthParameter(f)
        if not ok:
            raise RuntimeError(f"Could not divide the toolpath of tool {tool.num}.")
        angles = (a + (b - a) * f for a, b in (toolpath.lead, toolpath.tilt, toolpath.spin))
        sections.append(place_tool(tool, frame(path, t, *angles)))
    loft = rg.Brep.CreateFromLoft(Array[rg.Curve](sections), rg.Point3d.Unset,
                                  rg.Point3d.Unset, rg.LoftType.Normal, closed)
    if loft is None or len(loft) != 1:
        raise RuntimeError(f"Could not loft the cutter of a toolpath of tool {tool.num}.")
    body = loft[0] if closed else loft[0].CapPlanarHoles(tolerance)
    if body is None or not body.IsValid or not body.IsSolid:
        raise RuntimeError(f"The cutter of a toolpath of tool {tool.num} is not a closed Brep.")
    if body.SolidOrientation == rg.BrepSolidOrientation.Inward:
        body.Flip()
    return body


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

def tool(num, tool_geo, tcp, axis=None, color=None, ghenv=None, *, doc=None):
    """Output of the tool block: [Tool, profile curve, tcp, axis line]."""
    from . import layer

    _clear_old_cache(ghenv)
    tolerance = layer._document(doc).ModelAbsoluteTolerance
    num = mt.integer(num, "num", 0)
    profile = mt.curve(tool_geo, "tool_geo", doc).DuplicateCurve()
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
    data = Tool(num, profile, center, direction, *mt.color_alpha(color, "color", TOOL_COLOR))
    return [data, profile, center, rg.Line(center, center + direction)]


def toolpath(tool_num, path_geo, lead_start=None, lead_end=None, tilt_start=None,
             tilt_end=None, spin_start=None, spin_end=None, ghenv=None, *, doc=None):
    """Output of the toolpath block: [Toolpath, path curve]."""
    _clear_old_cache(ghenv)
    num = mt.integer(tool_num, "tool_num", 0)
    angles = {key: 0.0 if value is None else mt.number(value, key)
              for key, value in zip(_ANGLES, (lead_start, lead_end, tilt_start,
                                               tilt_end, spin_start, spin_end))}
    path = mt.curve(path_geo, "path_geo", doc).DuplicateCurve()
    data = Toolpath(path, num, *((angles[f"{name}_start"], angles[f"{name}_end"])
                                 for name in ("lead", "tilt", "spin")))
    return [data, path]
