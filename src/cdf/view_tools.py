"""Model-viewport persistence and PNG export for Rhino / Grasshopper.

In a Grasshopper Python 3 component (inputs ``s_view``, ``r_view``,
``c_export``: Buttons; ``c_path``, ``c_back``, ``c_color``, ``c_res``,
``c_border``, ``c_cut``, ``c_size``: Item Access; output ``out``)::

    from cdf import view_tools

    if s_view:
        out = view_tools.getview()

    if r_view:
        view_tools.setview()

    if c_export:
        out = view_tools.caputreview(
            c_path=c_path,
            c_back=c_back,
            c_color=c_color,
            c_res=c_res,
            c_border=c_border,
            c_cut=c_cut,
            c_size=c_size,
        )

``s_view`` saves the current view (getview), ``r_view`` restores it
(setview), ``c_export`` exports a PNG (caputreview). ``c_cut`` (Boolean
Toggle, optional): True (or unconnected) crops to the content plus
``c_border``; False exports exactly the current viewport framing with the
viewport's aspect ratio. ``c_size`` (Number, optional): final image width in
cm; together with ``c_res`` (dpi) it sets the pixel width. Unconnected, the
image keeps the viewport's pixel scale.
"""

import ctypes
import math
from contextlib import ExitStack, contextmanager
from pathlib import Path

# Largest rendered or exported image, in pixels.
MAX_PIXELS = 64000000

# Rhino renders captures larger than the viewport in internal tiles. Shading
# stays consistent across them, but screen-space effects leave thin seams:
# light lines crossing the image to its edges. Larger images are therefore
# captured three times with differently placed frames, so the seams of each
# capture lie elsewhere in the scene, and combined by a per-pixel median,
# which keeps the two seam-free values. SEAM_SHIFT is the size of the frame
# offsets as a fraction of the longer image side (at least 256 pixels).
SEAM_SHIFT = 0.08


def _active_view():
    import Rhino

    doc = Rhino.RhinoDoc.ActiveDoc
    view = None if doc is None else doc.Views.ActiveView
    if view is None or isinstance(view, Rhino.Display.RhinoPageView):
        raise RuntimeError("Activate a Rhino model viewport, not a layout page.")
    return view


def getview(path=None):
    """Save the active model viewport's camera, projection and framing to JSON.

    Default destination: view.json beside this module. Saved viewports use
    absolute model coordinates, not coordinates relative to scale/origin.
    Colors and the display mode are not saved. Return the file path.
    """
    import json

    import Rhino

    if path is None:
        path = Path(__file__).resolve().with_name("view.json")
    view = _active_view()
    info = Rhino.DocObjects.ViewportInfo(view.ActiveViewport)
    try:
        data = {
            "version": 1,
            "kind": "viewport",
            "viewport": json.loads(info.ToJSON(Rhino.FileIO.SerializationOptions())),
        }
    finally:
        info.Dispose()
    destination = Path(path)
    # Finish writing the new view before atomically replacing the previous file.
    from tempfile import NamedTemporaryFile
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=str(destination.parent),
                                suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, indent=2, allow_nan=False)
            stream.write("\n")
        temporary.replace(destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return str(destination)


def setview(path=None, scale=None, origin=None):
    """Restore a saved viewport, or fit a reference-format view to scale/origin.

    Defaults: view.json beside this module and assignment_01.scale/origin.
    A viewport written by getview() restores its absolute camera and framing
    without another zoom-to-extents. A reference-format file instead transforms
    its stored target, offset and bounds using scale/origin and fits those bounds.
    """
    import json

    import Rhino
    import Rhino.Geometry as rg

    if path is None:
        path = Path(__file__).resolve().with_name("view.json")
    if scale is None or origin is None:
        from . import assignment_01
        if scale is None:
            scale = assignment_01.scale
        if origin is None:
            origin = assignment_01.origin
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("version") != 1 or data.get("kind") not in ("reference", "viewport"):
        raise ValueError("Unsupported view JSON version or kind.")
    view = _active_view()
    viewport = view.ActiveViewport
    if data["kind"] == "viewport":
        info = Rhino.Runtime.CommonObject.FromJSON(json.dumps(data["viewport"]))
        if not isinstance(info, Rhino.DocObjects.ViewportInfo):
            if info is not None:
                info.Dispose()
            raise ValueError("The view JSON does not contain a valid Rhino viewport.")
        try:
            if not viewport.SetViewProjection(info, True):
                raise RuntimeError("Could not restore the saved viewport.")
        finally:
            info.Dispose()
    else:
        def point(values):
            return rg.Point3d(*(origin[i] + values[i] * scale for i in range(3)))

        target = point(data["target"])
        camera = target + rg.Vector3d(*(v * scale for v in data["camera_offset"]))
        viewport.ChangeToParallelProjection(True)
        viewport.SetCameraLocations(target, camera)
        viewport.CameraUp = rg.Vector3d(*data["up"])
        bounds = rg.BoundingBox(point(data["bounds_min"]), point(data["bounds_max"]))
        if not viewport.ZoomBoundingBox(bounds):
            raise RuntimeError("Could not fit the reference view to its bounds.")
    view.Redraw()
    return True


def caputreview(c_path: str, c_back: bool = False, c_color=None,
                c_border: int = 0, c_res: float = 300, c_cut: bool = True,
                c_size: float = None):
    """Export a PNG on every call; gate with c_export in the GH view block.

    c_path is an absolute output folder. c_back accepts 1/True for transparency
    or 0/False for an opaque c_color from GH/System.Drawing. c_res sets the
    print resolution in dpi (default: 300).
    c_cut 1/True (default, also None = unconnected GH input): fit the visible
    scene using Rhino ZoomExtents, temporarily disable the ground plane, crop
    to the content and add c_border final image pixels on each side; the
    original view is restored afterward.
    c_cut 0/False: export exactly the current viewport framing with the
    viewport's aspect ratio; no zoom, no cropping, c_border is ignored.
    c_size (optional, cm): final image width including c_border; the pixel
    width is c_size / 2.54 * c_res. None/unconnected keeps the viewport's
    pixel scale. Larger images are combined from three captures without seams.
    No assignment function needs to have run before exporting.
    """
    return _capture_view(
        c_path, c_back, c_color, c_border, resolution=c_res,
        cut=True if c_cut is None else c_cut, size=c_size,
    )


def _capture_view(path: str, transparent_background: bool, background_color,
                  border: int, resolution: float = 300, cut: bool = True,
                  size: float = None):
    """Export a PNG: tightly cropped with a pixel border, or the exact viewport.

    cut: 1/True (default) fits, crops and adds border as described below.
        0/False captures the current viewport framing unchanged with the
        viewport's aspect ratio; no ZoomExtents, no cropping, border is
        ignored and the ground plane is left as is.
    size: None (default) keeps the viewport's pixel scale. A positive number
        is the final image width in cm (border included); the image is then
        rendered at width = size / 2.54 * resolution pixels. If that is larger
        than the viewport, the view is captured three times with shifted,
        enlarged frames and combined by a per-pixel median, which removes the
        seams of Rhino's internal tiles (see SEAM_SHIFT). Line widths and point
        sizes scale with the image. With cut, the whole view is rendered at
        that scale and the cropped content is resampled to the exact width.

    path: absolute output folder. Filename: ViewCapture_YYMMDD_HHMMSS.png.
    transparent_background: 1/True keeps transparency; 0/False fills an opaque
        background_color (System.Drawing.Color or a wrapped GH color).
        The supplied color's alpha is ignored for an opaque background.
    border: whole pixels from 0 to 10000 in the final image.
    Let document objects/GH preview update first; preferably trigger export with
    a button in a separate GH component. Rhino ZoomExtents fits the entire visible
    scene, not a particular assignment or selection. Hidden objects/layers remain
    hidden. Preview geometry participates if its display conduit supplies extents.
    With cut, the ground plane is temporarily disabled, so its shadows are not
    captured. View direction and display mode are retained; the original
    viewport and ground-plane state are restored after capture.
    The alpha silhouette is cropped to visible pixels, then border is added.
    resolution: positive, finite print resolution in dpi (default: 300); it is
    stored in the PNG and, with size, sets the pixel width.
    Rendered and final images are limited to 64 megapixels.
    Every call exports; gate calls in GH if needed. Existing files are not replaced.
    Return the absolute output file path.
    """
    # --- Validate all inputs before touching the view. ---
    if not _is_number(resolution) or resolution <= 0:
        raise ValueError("resolution must be a positive, finite number in dpi.")
    if not _is_flag(transparent_background):
        raise ValueError("transparent_background must be 0/False or 1/True.")
    if not _is_flag(cut):
        raise ValueError("cut must be 0/False or 1/True.")
    if not _is_number(border) or not 0 <= border <= 10000 or int(border) != border:
        raise ValueError("border must be a whole number of pixels between 0 and 10000.")
    border = int(border) if cut else 0
    target_width = None
    if size is not None:
        if not _is_number(size) or size <= 0:
            raise ValueError("size must be a positive, finite width in cm.")
        target_width = int(round(size / 2.54 * resolution))
        if target_width <= 2 * border:
            raise ValueError("size is too small for border at this resolution; "
                             "increase size or resolution, or reduce border.")
    fill_color = _fill_color(transparent_background, background_color)
    destination = _destination(path)

    import Rhino

    view = _active_view()
    viewport = view.ActiveViewport
    ground = view.Document.GroundPlane
    saved_ground = ground.Enabled
    saved_view = Rhino.DocObjects.ViewportInfo(viewport)
    image = None
    try:
        if cut:
            ground.Enabled = False
            if not viewport.ZoomExtents():
                raise RuntimeError("Could not fit the visible Rhino scene in the viewport.")
            view.Redraw()
        image, crop, content_size = _render(view, cut, border, target_width)
        _save_png(image, crop, content_size, border, fill_color, resolution, destination)
    finally:
        if image is not None:
            image.Dispose()
        ground.Enabled = saved_ground
        viewport.SetViewProjection(saved_view, True)
        saved_view.Dispose()
        view.Redraw()
    return str(destination)


def _is_number(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def _is_flag(value):
    return isinstance(value, (bool, int)) and value in (0, 1)


def _fill_color(transparent_background, background_color):
    """Return the opaque background color, or Color.Transparent."""
    from System.Drawing import Color

    if transparent_background:
        return Color.Transparent
    color = getattr(background_color, "Value", background_color)
    if not isinstance(color, Color):
        raise ValueError("background_color must be a System.Drawing.Color or a wrapped GH color.")
    return Color.FromArgb(255, color.R, color.G, color.B)


def _destination(path):
    """Return the timestamped PNG path inside the absolute folder path."""
    from datetime import datetime

    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be an absolute folder path.")
    folder = Path(path).expanduser()
    if not folder.is_absolute():
        raise ValueError("path must be an absolute folder path.")
    if folder.exists() and not folder.is_dir():
        raise ValueError("path must refer to a folder, not a file.")
    destination = folder / datetime.now().strftime("ViewCapture_%y%m%d_%H%M%S.png")
    if destination.exists():
        raise FileExistsError("The capture already exists; trigger export again: "
                              + str(destination))
    return destination


def _render(view, cut, border, target_width):
    """Capture the prepared view; return (bitmap, crop, content size).

    crop is (left, top, width, height) in the bitmap; the content size is the
    size the crop is drawn at (it differs only when cut is scaled to size).
    """
    viewport = view.ActiveViewport
    view_width = max(1, viewport.Size.Width)
    view_height = max(1, viewport.Size.Height)

    if target_width is None or cut:
        # One pass at the viewport's size: the whole image, or the preview
        # that locates the content before scaling.
        image = _capture(view, view_width, view_height)
        try:
            bounds = _content_bounds(image, check_edges=True) if cut else None
        except Exception:
            image.Dispose()
            raise
        if target_width is None:
            crop = bounds or (0, 0, view_width, view_height)
            return image, crop, crop[2:]
        image.Dispose()
        scale = (target_width - 2 * border) / bounds[2]
    else:
        scale = target_width / view_width

    image = _render_scaled(view, max(1, int(round(view_width * scale))),
                           max(1, int(round(view_height * scale))))
    if not cut:
        return image, (0, 0, image.Width, image.Height), (image.Width, image.Height)
    try:
        crop = _content_bounds(image)
    except Exception:
        image.Dispose()
        raise
    width = target_width - 2 * border
    return image, crop, (width, max(1, int(round(crop[3] * width / crop[2]))))


def _save_png(image, crop, content_size, border, fill_color, resolution, destination):
    """Draw the crop of image at content_size on the background with border; save."""
    from System.Drawing import Bitmap, Graphics, GraphicsUnit, Rectangle
    from System.Drawing.Drawing2D import InterpolationMode, PixelOffsetMode
    from System.Drawing.Imaging import ImageFormat, PixelFormat

    content_width, content_height = content_size
    out_width, out_height = content_width + 2 * border, content_height + 2 * border
    if out_width * out_height > MAX_PIXELS:
        raise ValueError("Image exceeds the 64-megapixel limit; reduce size, border or viewport size.")
    output = Bitmap(out_width, out_height, PixelFormat.Format32bppArgb)
    try:
        output.SetResolution(float(resolution), float(resolution))
        graphics = Graphics.FromImage(output)
        try:
            graphics.Clear(fill_color)
            if tuple(content_size) != tuple(crop[2:]):
                graphics.InterpolationMode = InterpolationMode.HighQualityBicubic
                graphics.PixelOffsetMode = PixelOffsetMode.HighQuality
            graphics.DrawImage(image, Rectangle(border, border, content_width, content_height),
                               *crop, GraphicsUnit.Pixel)
        finally:
            graphics.Dispose()
        destination.parent.mkdir(parents=True, exist_ok=True)
        output.Save(str(destination), ImageFormat.Png)
    finally:
        output.Dispose()


def _capture(view, width, height):
    """Capture the view at width x height, transparent, without grid or axes."""
    import Rhino

    settings = Rhino.Display.ViewCapture()
    settings.Width = width
    settings.Height = height
    settings.ScaleScreenItems = True
    settings.DrawAxes = False
    settings.DrawGrid = False
    settings.DrawGridAxes = False
    settings.TransparentBackground = True
    bitmap = settings.CaptureToBitmap(view)
    if bitmap is None:
        raise RuntimeError("Could not capture the Rhino viewport.")
    if bitmap.Width != width or bitmap.Height != height:
        bitmap.Dispose()
        raise RuntimeError("Rhino returned a capture of unexpected size.")
    return bitmap


def _render_scaled(view, frame_width, frame_height):
    """Capture the current view at frame_width x frame_height without seams.

    Up to the viewport's size, one capture suffices. Larger frames are
    captured three times: the frame itself (A) and two enlarged windows of
    the same aspect ratio, B shifted by the full offset and C by a tenth of
    it towards the top left, both still covering A. Rhino's internal tile
    seams lie at different scene positions in each capture (also when Rhino
    splits a capture evenly), so the per-pixel median of A, B and C is free
    of them. The view's projection is left changed; the caller restores it.
    """
    viewport = view.ActiveViewport
    if (frame_width <= viewport.Size.Width
            and frame_height <= viewport.Size.Height):
        return _capture(view, frame_width, frame_height)

    found, left, right, bottom, top, near, far = viewport.GetFrustum()
    if not found:
        raise RuntimeError("Could not read the viewport frustum.")
    perspective = viewport.IsPerspectiveProjection
    shift_x = max(256, int(round(SEAM_SHIFT * max(frame_width, frame_height))))
    shift_y = max(1, int(round(shift_x * frame_height / frame_width)))
    window_width, window_height = frame_width + shift_x, frame_height + shift_y
    if window_width * window_height > MAX_PIXELS:
        raise ValueError("Image exceeds the 64-megapixel limit; reduce size or resolution.")
    # Frustum units per image pixel.
    unit_x = (right - left) / frame_width
    unit_y = (top - bottom) / frame_height
    offsets = ((shift_x, shift_y),
               (int(round(shift_x / 10)), int(round(shift_y / 10))))

    captures = []
    try:
        captures.append(_capture(view, frame_width, frame_height))
        for offset_x, offset_y in offsets:
            frustum = (left - offset_x * unit_x,
                       left + (window_width - offset_x) * unit_x,
                       top - (window_height - offset_y) * unit_y,
                       top + offset_y * unit_y)
            _set_frustum(view, frustum, near, far, perspective, unit_x)
            captures.append(_capture(view, window_width, window_height))
        return _median_image(captures, ((0, 0),) + offsets,
                             frame_width, frame_height)
    finally:
        for bitmap in captures:
            bitmap.Dispose()


def _set_frustum(view, frustum, near, far, perspective, tolerance):
    """Apply an (asymmetric) frustum to the view and verify that Rhino kept it.

    tolerance is in frustum units at the original near distance.
    """
    import Rhino

    viewport = view.ActiveViewport
    left, right, bottom, top = frustum
    info = Rhino.DocObjects.ViewportInfo(viewport)
    try:
        unlock = getattr(info, "UnlockFrustumSymmetry", None)
        if unlock is not None:
            unlock()
        if (not info.SetFrustum(left, right, bottom, top, near, far)
                or not viewport.SetViewProjection(info, False)):
            raise RuntimeError("Could not set the frustum of a capture window.")
    finally:
        info.Dispose()
    view.Redraw()
    # Rhino may move the clipping planes; a perspective frustum then scales
    # with the near distance, which leaves the image unchanged.
    found, *actual, actual_near, _ = viewport.GetFrustum()
    factor = actual_near / near if perspective else 1.0
    if not found or any(abs(a - e * factor) > tolerance * factor
                        for a, e in zip(actual, frustum)):
        raise RuntimeError("Rhino did not keep the shifted frustum of a capture "
                           "window; seam-free scaling is not possible in this viewport.")


@contextmanager
def _locked(bitmap, write=False):
    """Lock a bitmap as 32-bit BGRA; yield (address, stride) of its pixels."""
    from System.Drawing import Rectangle
    from System.Drawing.Imaging import ImageLockMode, PixelFormat

    mode = ImageLockMode.WriteOnly if write else ImageLockMode.ReadOnly
    data = bitmap.LockBits(Rectangle(0, 0, bitmap.Width, bitmap.Height), mode,
                           PixelFormat.Format32bppArgb)
    try:
        if data.Stride <= 0:
            raise RuntimeError("Unexpected bottom-up bitmap layout.")
        yield data.Scan0.ToInt64(), data.Stride
    finally:
        bitmap.UnlockBits(data)


def _median_image(bitmaps, offsets, width, height):
    """Per-channel median of three bitmaps; offsets place the frame in each.

    Pixels are read and written in place in the locked bitmaps. NumPy is used
    when installed; otherwise rows and 64-pixel chunks that agree in two
    bitmaps are copied directly and only the rest is computed per byte.
    """
    from System.Drawing import Bitmap
    from System.Drawing.Imaging import PixelFormat

    row_bytes = width * 4
    result = Bitmap(width, height, PixelFormat.Format32bppArgb)
    try:
        with ExitStack() as stack:
            sources = [stack.enter_context(_locked(bitmap)) for bitmap in bitmaps]
            target = stack.enter_context(_locked(result, write=True))
            # Address of the frame's first row in each source.
            starts = [(address + offset_y * stride + offset_x * 4, stride)
                      for (address, stride), (offset_x, offset_y) in zip(sources, offsets)]
            try:
                import numpy
            except ImportError:
                numpy = None
            if numpy is not None:
                def array(address, stride):
                    size = stride * (height - 1) + row_bytes
                    buffer = (ctypes.c_uint8 * size).from_address(address)
                    return numpy.lib.stride_tricks.as_strided(
                        numpy.frombuffer(buffer, numpy.uint8),
                        (height, row_bytes), (stride, 1))

                a, b, c = (array(*start) for start in starts)
                low, high = numpy.minimum(a, b), numpy.maximum(a, b)
                numpy.minimum(high, c, out=high)
                numpy.maximum(low, high, out=array(*target))
            else:
                target_address, target_stride = target
                for y in range(height):
                    a, b, c = (ctypes.string_at(address + y * stride, row_bytes)
                               for address, stride in starts)
                    ctypes.memmove(target_address + y * target_stride,
                                   _median_bytes(a, b, c), row_bytes)
    except Exception:
        result.Dispose()
        raise
    return result


def _median_bytes(a, b, c, chunk=256):
    """Per-byte median of three equally long byte strings.

    Where two of them agree (the usual case away from seams), that part is
    copied; whole rows and 256-byte chunks are compared at C speed first.
    """
    if a == b or a == c:
        return a
    if b == c:
        return b
    parts = []
    for i in range(0, len(a), chunk):
        x, y, z = a[i:i + chunk], b[i:i + chunk], c[i:i + chunk]
        if x == y or x == z:
            parts.append(x)
        elif y == z:
            parts.append(y)
        else:
            parts.append(bytes(map(max, map(min, x, y), map(min, map(max, x, y), z))))
    return b"".join(parts)


def _content_bounds(bitmap, check_edges=False):
    """Return (left, top, width, height) of the nontransparent pixels.

    The alpha channel is read once directly from the bitmap's memory; rows
    are then scanned with C-speed byte operations. check_edges rejects
    content that touches the image border (the scene did not fit).
    """
    width, height = bitmap.Width, bitmap.Height
    with _locked(bitmap) as (address, stride):
        alpha = ctypes.string_at(address, stride * height)[3::4]
    row_pixels = stride // 4
    first = len(alpha) - len(alpha.lstrip(b"\x00"))
    if first == len(alpha):
        raise RuntimeError("No visible geometry captured; check Rhino object visibility and GH preview.")
    top = first // row_pixels
    bottom = (len(alpha.rstrip(b"\x00")) - 1) // row_pixels
    left, right = width, -1
    for y in range(top, bottom + 1):
        row = alpha[y * row_pixels:y * row_pixels + width]
        start = len(row) - len(row.lstrip(b"\x00"))
        if start < width:
            left = min(left, start)
            right = max(right, len(row.rstrip(b"\x00")) - 1)
    if check_edges and (left == 0 or top == 0 or right == width - 1
                        or bottom == height - 1):
        raise RuntimeError("Geometry touches the capture border; check scene extents and GH preview bounds.")
    return left, top, right - left + 1, bottom - top + 1
