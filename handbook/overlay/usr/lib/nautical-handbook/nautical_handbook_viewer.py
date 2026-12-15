"""Security-hardened core logic for the Nautical OS native offline handbook viewer.

Pure Python 3 standard library — no GTK/WebKit imports here so all path,
symlink, scheme, MIME, size, and browser-handoff logic can be unit-tested
offline on any host.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
from urllib.parse import unquote, urlsplit

SCHEME = "nautical-handbook"
HOST = "local"
TRUSTED_ROOT = Path("/usr/share/nautical/handbook")
MAX_ASSET_BYTES = 1024 * 1024  # 1 MiB cap per local handbook asset

ALLOWED_MIME_BY_SUFFIX: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}

ALLOWED_RESPONSE_MIMES: frozenset[str] = frozenset(
    mime.split(";", 1)[0].strip().lower() for mime in ALLOWED_MIME_BY_SUFFIX.values()
)

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_ANCHOR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_THEME_ACTIVE_RE = re.compile(r'^\s*active\s*=\s*"(light|twilight)"\s*$', re.MULTILINE)


class AssetError(ValueError):
    """Raised when a URI or local asset fails strict allowlist checks."""


@dataclass(frozen=True)
class ParsedHandbookUri:
    rel_path: str
    anchor: str


def normalize_page_name(page: str | None) -> str:
    """Validate and normalize a handbook chapter page name (e.g. 'index.html')."""
    raw = (page or "index.html").strip()
    if not raw:
        raw = "index.html"
    if not raw.endswith(".html"):
        raw = f"{raw}.html"
    if "/" in raw or "\\" in raw or ".." in raw or not _SAFE_SEGMENT_RE.fullmatch(raw):
        raise AssetError(f"Invalid handbook page name: {raw!r}")
    return raw


def normalize_anchor(anchor: str | None) -> str:
    """Validate an optional fragment anchor."""
    raw = (anchor or "").strip().lstrip("#")
    if not raw:
        return ""
    if not _SAFE_ANCHOR_RE.fullmatch(raw):
        raise AssetError(f"Invalid handbook anchor: {raw!r}")
    return raw


def build_handbook_uri(page: str | None = "index.html", anchor: str | None = "") -> str:
    """Construct a canonical nautical-handbook://local/<page>[#<anchor>] URI."""
    clean_page = normalize_page_name(page)
    clean_anchor = normalize_anchor(anchor)
    uri = f"{SCHEME}://{HOST}/{clean_page}"
    if clean_anchor:
        uri = f"{uri}#{clean_anchor}"
    return uri


def parse_handbook_uri(uri: str) -> ParsedHandbookUri:
    """Strictly parse and validate a nautical-handbook://local/<rel_path>[#<anchor>] URI."""
    if not isinstance(uri, str) or not uri or len(uri) > 512:
        raise AssetError("Empty or overly long URI.")
    if "\x00" in uri or "\\" in uri or any(ord(ch) < 0x20 for ch in uri):
        raise AssetError("Control characters or backslashes are forbidden in URI.")

    parts = urlsplit(uri)
    if parts.scheme.lower() != SCHEME:
        raise AssetError(f"Blocked untrusted URI scheme: {parts.scheme!r}")
    if parts.netloc.lower() != HOST:
        raise AssetError(f"Blocked untrusted URI host: {parts.netloc!r}")
    if parts.query:
        raise AssetError("Query strings are not permitted on local handbook URIs.")

    decoded_path = unquote(parts.path or "")
    if not decoded_path.startswith("/"):
        raise AssetError("URI path must start with '/'.")
    rel_raw = decoded_path[1:]
    if not rel_raw:
        rel_raw = "index.html"
    if rel_raw.endswith("/") or "//" in rel_raw or "\\" in rel_raw or "\x00" in rel_raw:
        raise AssetError("Ambiguous or malformed asset path.")

    segments = rel_raw.split("/")
    if len(segments) > 6:
        raise AssetError("Asset path exceeds maximum depth.")
    for seg in segments:
        if seg in ("", ".", "..") or not _SAFE_SEGMENT_RE.fullmatch(seg):
            raise AssetError(f"Unsafe path segment: {seg!r}")

    suffix = Path(segments[-1]).suffix.lower()
    if suffix not in ALLOWED_MIME_BY_SUFFIX:
        raise AssetError(f"File type {suffix!r} is not allowlisted.")

    anchor = normalize_anchor(unquote(parts.fragment)) if parts.fragment else ""
    return ParsedHandbookUri(rel_path="/".join(segments), anchor=anchor)


def _ensure_no_symlink_components(base: Path, rel_segments: list[str]) -> Path:
    """Walk base and each relative component via lstat, rejecting any symlink."""
    try:
        base_st = os.lstat(base)
    except OSError as exc:
        raise AssetError("Trusted handbook directory is unavailable.") from exc
    if stat.S_ISLNK(base_st.st_mode) or not stat.S_ISDIR(base_st.st_mode):
        raise AssetError("Trusted handbook root must be a real directory, not a symlink.")

    current = base
    for idx, seg in enumerate(rel_segments):
        current = current / seg
        try:
            st = os.lstat(current)
        except FileNotFoundError as exc:
            raise AssetError(f"Handbook asset not found: {'/'.join(rel_segments)}") from exc
        except OSError as exc:
            raise AssetError("Could not inspect handbook asset.") from exc

        if stat.S_ISLNK(st.st_mode):
            raise AssetError(f"Symlink refused in handbook path: {seg}")

        is_last = idx == len(rel_segments) - 1
        if is_last:
            if not stat.S_ISREG(st.st_mode):
                raise AssetError("Handbook asset must be a regular file.")
            if st.st_size > MAX_ASSET_BYTES:
                raise AssetError("Handbook asset exceeds maximum allowed size.")
        else:
            if not stat.S_ISDIR(st.st_mode):
                raise AssetError("Expected directory component in handbook path.")

    return current


def resolve_trusted_asset(uri: str, *, root: Path = TRUSTED_ROOT) -> tuple[Path, str, str]:
    """Resolve a handbook URI to (verified_path, mime_type, anchor) inside root."""
    parsed = parse_handbook_uri(uri)
    segments = parsed.rel_path.split("/")
    target = _ensure_no_symlink_components(root, segments)

    try:
        resolved_root = root.resolve(strict=True)
        resolved_target = target.resolve(strict=True)
        resolved_target.relative_to(resolved_root)
    except (OSError, ValueError) as exc:
        raise AssetError("Resolved asset escapes trusted handbook root.") from exc

    mime = ALLOWED_MIME_BY_SUFFIX[target.suffix.lower()]
    return target, mime, parsed.anchor


def load_trusted_asset(uri: str, *, root: Path = TRUSTED_ROOT) -> tuple[bytes, str]:
    """Read an allowlisted handbook asset safely without following symlinks."""
    target, mime, _anchor = resolve_trusted_asset(uri, root=root)

    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC

    try:
        fd = os.open(target, flags)
    except OSError as exc:
        raise AssetError("Unable to open trusted handbook asset.") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AssetError("Opened handbook asset is not a regular file.")
        if st.st_size > MAX_ASSET_BYTES:
            raise AssetError("Handbook asset exceeds maximum allowed size.")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(MAX_ASSET_BYTES + 1)
    finally:
        if fd != -1:
            os.close(fd)

    if len(data) > MAX_ASSET_BYTES:
        raise AssetError("Handbook asset exceeded size limit during read.")
    return data, mime


def is_navigation_allowed(uri: str, *, root: Path = TRUSTED_ROOT) -> bool:
    """Allow navigation strictly to allowlisted local .html pages inside root."""
    try:
        target, _mime, _anchor = resolve_trusted_asset(uri, root=root)
    except AssetError:
        return False
    return target.suffix.lower() == ".html"


def is_response_allowed(uri: str, mime_type: str | None, *, root: Path = TRUSTED_ROOT) -> bool:
    """Allow WebKit responses strictly for allowlisted local URIs and MIME types."""
    clean_mime = (mime_type or "").split(";", 1)[0].strip().lower()
    if clean_mime not in ALLOWED_RESPONSE_MIMES:
        return False
    try:
        resolve_trusted_asset(uri, root=root)
    except AssetError:
        return False
    return True


def resolve_browser_target(uri: str, *, root: Path = TRUSTED_ROOT) -> str:
    """Convert a verified handbook URI into a local file path or file:// URI for xdg-open.

    Only verified .html chapters inside root are permitted.
    """
    target, _mime, anchor = resolve_trusted_asset(uri, root=root)
    if target.suffix.lower() != ".html":
        raise AssetError("Only HTML handbook chapters can be opened in a browser.")
    if anchor:
        return f"{target.as_uri()}#{anchor}"
    return str(target)


def clamp_zoom(level: float) -> float:
    """Clamp WebView zoom level to a comfortable readable range."""
    return max(0.5, min(2.5, round(level, 2)))


def read_nautical_theme(config_home: Path | None = None) -> str:
    """Read active Nautical theme ('light' or 'twilight') from theme.toml."""
    if config_home is None:
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        config_home = Path(xdg) if xdg else (Path.home() / ".config")
    theme_file = config_home / "nautical" / "theme.toml"
    try:
        if theme_file.is_symlink() or not theme_file.is_file():
            return "light"
        content = theme_file.read_text(encoding="utf-8", errors="ignore")[:4096]
    except OSError:
        return "light"
    match = _THEME_ACTIVE_RE.search(content)
    return match.group(1) if match else "light"
