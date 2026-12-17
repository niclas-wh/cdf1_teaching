"""Shared helpers of the material process blocks (Rhino 8 / Grasshopper Python 3).

Input conversion (numbers, colours, flags and geometry from inputs without
Type Hint), Grasshopper component handling and cleanup of layers. Used by
``assignment_03``, ``assignment_04`` and ``tool_management``.
"""

import math

import Rhino
import Rhino.Geometry as rg
from System import Guid


# =============================================================================
# Numbers, colours and flags
# =============================================================================

def number(value, name):
    """Finite float of a number, numeric text (Panel) or Grasshopper goo."""
    value = float(getattr(value, "Value", value))
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    return value


def integer(value, name, minimum=None):
    """Whole number of a number or numeric text, optionally >= ``minimum``."""
    value = number(value, name)
    if value != int(value) or (minimum is not None and value < minimum):
        raise ValueError(f"{name} must be a whole number"
                         + ("" if minimum is None else f" >= {minimum}") + ".")
    return int(value)


def _argb(value, name):
    """(a, r, g, b) of a colour, Grasshopper goo, tuple or text; None if empty.

    Three values are opaque RGB, four values ARGB.
    """
    if value is None:
        return None
    value = getattr(value, "Value", value)
    if value is None:
        return None
    if all(hasattr(value, key) for key in ("R", "G", "B")):
        if getattr(value, "IsEmpty", False):
            return None
        argb = (getattr(value, "A", 255), value.R, value.G, value.B)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        argb = tuple(int(part) for part in text.replace(";", ",").split(","))
    else:
        argb = tuple(value)
    if len(argb) == 3:
        argb = (255, *argb)
    argb = tuple(int(c) for c in argb)
    if len(argb) != 4 or not all(0 <= c <= 255 for c in argb):
        raise ValueError(f"{name} must be a colour (e.g. a Colour Swatch).")
    return argb


def color(value, name, default):
    """Return an (r, g, b) tuple from a colour, Grasshopper goo or tuple."""
    argb = _argb(value, name)
    return default if argb is None else argb[1:]


def color_alpha(value, name, default, alpha=1.0):
    """((r, g, b), alpha 0-1) of a colour; the alpha (transparency) of a
    Colour Swatch is kept. Empty values give (``default``, ``alpha``)."""
    argb = _argb(value, name)
    return (default, alpha) if argb is None else (argb[1:], argb[0] / 255)


def flag(value, default=True):
    """State of a Boolean Toggle; unconnected (None) gives ``default``."""
    value = getattr(value, "Value", value)
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("false", "0", "no", "off", "")
    return bool(value)


# =============================================================================
# Geometry from inputs without Type Hint
# =============================================================================

# Values that are passed on as one item, although some are iterable.
_ATOMS = (rg.GeometryBase, rg.Point3d, rg.Vector3d, rg.Plane, rg.Line, rg.Circle,
          rg.Arc, rg.Polyline, rg.Rectangle3d, rg.Ellipse, Guid, str, bytes)

# Curve-like RhinoCommon types and their conversion to a Curve.
_CURVES = (
    (rg.Curve, lambda curve: curve),
    (rg.Line, rg.LineCurve),
    ((rg.Circle, rg.Arc), rg.ArcCurve),
    (rg.Polyline, rg.PolylineCurve),
    ((rg.Rectangle3d, rg.Ellipse), lambda shape: shape.ToNurbsCurve()),
)


def unwrap(value):
    """Value of Grasshopper goo; other values are returned unchanged."""
    if not hasattr(value, "ScriptVariable"):
        return value
    unwrapped = value.ScriptVariable()
    if unwrapped is None or unwrapped is value or type(unwrapped) is type(value):
        unwrapped = getattr(value, "Value", None)
    if unwrapped is None or unwrapped is value or type(unwrapped) is type(value):
        raise ValueError(f"Could not read the Grasshopper value {value}.")
    return unwrapped


def flatten(value):
    """Items of lists, nested lists and trees; goo is unwrapped."""
    if value is None:
        return
    value = unwrap(value)
    if hasattr(value, "Branches"):  # DataTree
        for branch in value.Branches:
            yield from flatten(branch)
    elif isinstance(value, _ATOMS) or not hasattr(value, "__iter__"):
        yield value
    else:
        for item in value:
            yield from flatten(item)


def find_geometry(guid, doc=None, name="geometry"):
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
        find = getattr(objects, "FindGeometry", None)
        if find is not None:
            geometry = find(guid)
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
        raise ValueError(f"{name} refers to a Rhino object that was not found.")
    return geometry


def _geometry(item, name, doc):
    """Geometry of a Guid, RhinoObject or ObjRef; other items unchanged."""
    if isinstance(item, Guid):
        return unwrap(find_geometry(item, doc, name))
    if not isinstance(item, _ATOMS) and hasattr(item, "Geometry"):
        geometry = item.Geometry
        return geometry() if callable(geometry) else geometry
    return item


def geometry(value, name, doc=None):
    """The one geometry of an input, including Grasshopper goo and Rhino objects."""
    found = list(flatten(value))
    if len(found) != 1:
        raise ValueError(f"{name} expects exactly one geometry (got {len(found)}).")
    return _geometry(found[0], name, doc)


def curves(value, name, doc=None):
    """Curves of an input: curves of any kind, Guids, goo, lists and trees."""
    for item in flatten(value):
        item = _geometry(item, name, doc)
        for kind, convert in _CURVES:
            if isinstance(item, kind):
                yield convert(item)
                break
        else:
            raise ValueError(f"{name} expects curves (got {type(item).__name__}).")


def curve(value, name, doc=None):
    """The one valid curve of an input."""
    found = list(curves(value, name, doc))
    if len(found) != 1:
        raise ValueError(f"{name} expects exactly one curve (got {len(found)}).")
    if not found[0].IsValid:
        raise ValueError(f"{name} is not a valid curve.")
    return found[0]


def point(value, name, doc=None):
    """The one point of an input: Point3d, point object, Guid or "x,y,z" text."""
    found = list(flatten(value))
    if len(found) != 1:
        raise ValueError(f"{name} expects exactly one point (got {len(found)}).")
    item = _geometry(found[0], name, doc)
    if isinstance(item, rg.Point):
        return item.Location
    if isinstance(item, rg.Point3d):
        return item
    if isinstance(item, str):
        parts = item.strip().strip("{}()[]").replace(";", ",").split(",")
        if len(parts) in (2, 3):
            return rg.Point3d(*(number(part, name) for part in parts), *([0.0] * (3 - len(parts))))
    raise ValueError(f"{name} expects a point (got {type(item).__name__}).")


def vector(value, name, doc=None):
    """The one vector of an input: Vector3d, line, curve (start to end),
    point or "x,y,z" text (as a vector from the origin)."""
    found = list(flatten(value))
    if len(found) != 1:
        raise ValueError(f"{name} expects exactly one vector (got {len(found)}).")
    item = _geometry(found[0], name, doc)
    if isinstance(item, rg.Vector3d):
        return item
    if isinstance(item, rg.Line):
        return item.Direction
    if isinstance(item, rg.Curve):
        return item.PointAtEnd - item.PointAtStart
    if isinstance(item, (rg.Point3d, rg.Point, str)):
        return rg.Vector3d(point(item, name, doc))
    raise ValueError(f"{name} expects a vector (got {type(item).__name__}).")


def solids(value, name, doc=None):
    """Breps and meshes of an input (extrusions and surfaces become Breps)."""
    found = []
    for item in flatten(value):
        item = _geometry(item, name, doc)
        if isinstance(item, (rg.Extrusion, rg.Surface)):
            item = item.ToBrep()
        if not isinstance(item, (rg.Brep, rg.Mesh)) or not item.IsValid:
            raise ValueError(f"{name} expects valid Breps or meshes (got {type(item).__name__}).")
        found.append(item)
    return found


# =============================================================================
# Grasshopper components
# =============================================================================

def component_id(ghenv, default):
    """Cache id of a component (its InstanceGuid), ``default`` outside Grasshopper."""
    return default if ghenv is None else str(ghenv.Component.InstanceGuid)


def show_preview(ghenv, show):
    """Show or hide the Grasshopper preview of the component."""
    if ghenv is not None and ghenv.Component.Hidden == bool(show):
        ghenv.Component.Hidden = not show


def warn(ghenv, message):
    """Orange runtime message on the component (printed outside Grasshopper)."""
    if ghenv is None:
        print("Warning: " + message)
        return
    import Grasshopper
    ghenv.Component.AddRuntimeMessage(
        Grasshopper.Kernel.GH_RuntimeMessageLevel.Warning, message)


def set_access(ghenv, accesses):
    """Set the access ("item", "list", "tree") of the inputs named in
    ``accesses`` and re-solve the component if one had to change."""
    if ghenv is None:
        return
    import Grasshopper

    access = Grasshopper.Kernel.GH_ParamAccess
    component = ghenv.Component
    changed = []
    for param in component.Params.Input:
        wanted = accesses.get(param.NickName or "")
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


# =============================================================================
# Layers
# =============================================================================

def remove_unused_layers(doc, root, names):
    """Delete empty layers below ``root`` that ``names`` no longer use.

    ``names`` are paths below ``root`` ("A::B"). Layers with objects or
    sublayers are kept (Rhino refuses to delete a layer with objects or the
    current layer), so the user's own geometry is never removed.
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
