"""SVG and texture artwork loading for Nautical Live (GTK4)."""

from __future__ import annotations

import os
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

SYSTEM_WALLPAPER_SVG = Path("/usr/share/nautical/wallpapers/nautical-light.svg")
SYSTEM_STAR_SVG = Path("/usr/share/nautical/brand/nautical-star.svg")
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
FALLBACK_WALLPAPER_SVG = ASSETS_DIR / "horizon-fallback.svg"
FALLBACK_STAR_SVG = ASSETS_DIR / "star-fallback.svg"


def resolve_wallpaper_path() -> Path | None:
    """Return the preferred wallpaper SVG path, falling back to bundled artwork."""
    override = os.environ.get("NAUTICAL_WALLPAPER_SVG", "").strip()
    candidates = [
        Path(override) if override else None,
        SYSTEM_WALLPAPER_SVG,
        FALLBACK_WALLPAPER_SVG,
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def resolve_star_path() -> Path | None:
    """Return the preferred Nautical brand star SVG path, falling back to bundled mark."""
    override = os.environ.get("NAUTICAL_STAR_SVG", "").strip()
    candidates = [
        Path(override) if override else None,
        SYSTEM_STAR_SVG,
        FALLBACK_STAR_SVG,
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def load_svg_texture(
    path: Path | None,
    *,
    width: int,
    height: int,
    scale_factor: int = 1,
    preserve_aspect_ratio: bool = True,
) -> Gdk.Texture | None:
    """Load an SVG or raster image into a crisp HiDPI Gdk.Texture."""
    if path is None or not path.is_file():
        return None

    pixel_w = max(1, int(width) * max(1, int(scale_factor)))
    pixel_h = max(1, int(height) * max(1, int(scale_factor)))

    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(path),
            pixel_w,
            pixel_h,
            preserve_aspect_ratio,
        )
        if pixbuf is not None:
            return Gdk.Texture.new_for_pixbuf(pixbuf)
    except GLib.Error:
        pass

    try:
        return Gdk.Texture.new_from_file(Gio.File.new_for_path(str(path)))
    except GLib.Error:
        return None


def _draw_fallback_horizon(
    _area: Gtk.DrawingArea,
    cr,
    width: int,
    height: int,
) -> None:
    """Procedural twilight horizon fallback when SVG decoding is unavailable."""
    try:
        import cairo
    except ImportError:
        return

    sky = cairo.LinearGradient(0, 0, 0, height)
    sky.add_color_stop_rgb(0.0, 0.05, 0.14, 0.27)
    sky.add_color_stop_rgb(0.45, 0.16, 0.34, 0.56)
    sky.add_color_stop_rgb(0.68, 0.65, 0.77, 0.88)
    sky.add_color_stop_rgb(0.72, 0.91, 0.87, 0.82)
    sky.add_color_stop_rgb(0.725, 0.10, 0.23, 0.39)
    sky.add_color_stop_rgb(1.0, 0.04, 0.11, 0.21)
    cr.set_source(sky)
    cr.rectangle(0, 0, width, height)
    cr.fill()

    horizon_y = height * 0.72
    cr.set_source_rgba(1.0, 0.96, 0.90, 0.55)
    cr.set_line_width(1.2)
    cr.move_to(0, horizon_y)
    cr.line_to(width, horizon_y)
    cr.stroke()


def _draw_fallback_star(
    _area: Gtk.DrawingArea,
    cr,
    width: int,
    height: int,
) -> None:
    """Draw a monochrome Echo when SVG decoding is unavailable."""
    side = min(width, height)
    cr.save()
    cr.translate((width - side) / 2, (height - side) / 2)
    cr.scale(side / 256, side / 256)
    cr.translate(128, 128)
    cr.set_source_rgba(0.95, 0.98, 1.0, 0.95)
    cr.new_path()
    # Reverse the inner contour to leave the gap transparent.
    for tip, waist in ((114, 27), (-70, -15), (38, 9)):
        cr.move_to(0, -abs(tip))
        cr.line_to(waist, -abs(waist))
        cr.line_to(tip, 0)
        cr.line_to(waist, abs(waist))
        cr.line_to(0, abs(tip))
        cr.line_to(-waist, abs(waist))
        cr.line_to(-tip, 0)
        cr.line_to(-waist, -abs(waist))
        cr.close_path()
    cr.fill()
    cr.restore()


def create_brand_mark(size: int = 24, *, scale_factor: int = 2) -> Gtk.Widget:
    """Create a crisp brand star widget backed by nautical-star.svg."""
    texture = load_svg_texture(
        resolve_star_path(),
        width=size,
        height=size,
        scale_factor=scale_factor,
        preserve_aspect_ratio=True,
    )
    if texture is not None:
        picture = Gtk.Picture.new_for_paintable(texture)
        picture.set_size_request(size, size)
        picture.set_can_shrink(True)
        picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        picture.set_halign(Gtk.Align.CENTER)
        picture.set_valign(Gtk.Align.CENTER)
        return picture

    area = Gtk.DrawingArea()
    area.set_content_width(size)
    area.set_content_height(size)
    area.set_draw_func(_draw_fallback_star)
    return area


def create_horizon_artwork(
    *,
    width: int = 268,
    height: int = 410,
    scale_factor: int = 1,
) -> Gtk.Widget:
    """Create the signature Nautical horizon/twilight artwork widget."""
    # Bound decode dimensions so 3840x2160 SVGs stay fast under X11 software rendering.
    decode_scale = max(1, min(int(scale_factor), 2))
    decode_w = min(max(width, 320), 640)
    decode_h = min(max(height, 360), 480)
    texture = load_svg_texture(
        resolve_wallpaper_path(),
        width=decode_w,
        height=decode_h,
        scale_factor=decode_scale,
        preserve_aspect_ratio=True,
    )
    if texture is not None:
        picture = Gtk.Picture.new_for_paintable(texture)
        picture.set_hexpand(True)
        picture.set_vexpand(True)
        picture.set_can_shrink(True)
        picture.set_content_fit(Gtk.ContentFit.COVER)
        return picture

    area = Gtk.DrawingArea()
    area.set_hexpand(True)
    area.set_vexpand(True)
    area.set_draw_func(_draw_fallback_horizon)
    return area
