"""
Remove the metadata from an image file without touching its pictures.

For the files that would lose something if Pillow wrote them again: animations, and
AVIF. The pictures, their times, the loop and the colour profile are copied as they
are; of the EXIF data only the orientation is kept. Each format has a list of the
parts to keep, so what is not known is removed.

The functions raise an exception, of any type, for a file that they do not
understand. The caller has to read the result again: see ``apps.core.images``.
"""

import re
import struct
import zlib

from PIL import ExifTags, Image

# More pictures than this are not an image for a web page, and reading them is slow
# even if they are small.
MAX_PICTURES = 1000


class TooManyPictures(ValueError):
    pass


def strip_metadata(data, fmt):
    """Return the bytes of a PNG, WEBP, GIF or AVIF file without its metadata."""
    return _STRIP[fmt](data)


def _orientation_only(data):
    """Return new EXIF data with the orientation of the file, or None."""
    exif = Image.Exif()
    try:
        exif.load(data)
        orientation = exif.get(ExifTags.Base.Orientation, 1)
    except Exception:  # damaged data raise many different errors
        return None
    if orientation not in range(2, 9):
        return None
    exif = Image.Exif()
    exif[ExifTags.Base.Orientation] = orientation
    return exif.tobytes().removeprefix(b"Exif\0\0")


# ---------------------------------------------------------------------------
# PNG
# ---------------------------------------------------------------------------

_PNG_CHUNKS = {
    *(b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS"),
    *(b"acTL", b"fcTL", b"fdAT"),  # animation
    *(b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"cICP", b"mDCV", b"cLLI"),  # colours
    *(b"sBIT", b"bKGD", b"pHYs"),
}


def _strip_png(data):
    out, pos, pictures = [data[:8]], 8, 0
    while True:
        length, name = struct.unpack_from(">I4s", data, pos)
        content, end = data[pos + 8 : pos + 8 + length], pos + 12 + length
        if end > len(data):
            raise ValueError("Truncated PNG")
        if name in _PNG_CHUNKS:
            out.append(data[pos:end])
        elif name == b"eXIf" and (exif := _orientation_only(content)):
            checksum = zlib.crc32(b"eXIf" + exif)
            out.append(struct.pack(">I4s", len(exif), b"eXIf") + exif)
            out.append(struct.pack(">I", checksum))
        pictures += name == b"fcTL"
        if pictures > MAX_PICTURES:
            raise TooManyPictures
        if name == b"IEND":
            return b"".join(out)
        pos = end


# ---------------------------------------------------------------------------
# WebP
# ---------------------------------------------------------------------------

_WEBP_PICTURE = {b"ALPH", b"VP8 ", b"VP8L"}
_WEBP_CHUNKS = {b"VP8X", b"ICCP", b"ANIM", b"ANMF", *_WEBP_PICTURE}
_WEBP_EXIF, _WEBP_XMP = 0x08, 0x04  # flags in the VP8X chunk
_WEBP_ANMF_HEADER = 16


def _webp_chunks(data):
    pos = 0
    while pos < len(data):
        name, length = struct.unpack_from("<4sI", data, pos)
        content = data[pos + 8 : pos + 8 + length]
        if len(content) != length:
            raise ValueError("Truncated WebP")
        yield name, content
        pos += 8 + length + length % 2


def _webp_chunk(name, content):
    padding = bytes(len(content) % 2)
    return struct.pack("<4sI", name, len(content)) + content + padding


def _strip_webp(data):
    size = struct.unpack_from("<I", data, 4)[0]
    chunks, exif, pictures = [], None, 0
    for name, content in _webp_chunks(data[12 : 8 + size]):
        if name == b"EXIF":
            exif = _orientation_only(content)
        elif name == b"ANMF":
            pictures += 1
            if pictures > MAX_PICTURES:
                raise TooManyPictures
            parts = _webp_chunks(content[_WEBP_ANMF_HEADER:])
            content = content[:_WEBP_ANMF_HEADER] + b"".join(
                _webp_chunk(*part) for part in parts if part[0] in _WEBP_PICTURE
            )
        if name in _WEBP_CHUNKS:
            chunks.append((name, content))
    name, header = chunks[0]
    if name != b"VP8X":
        raise ValueError("Not an animated WebP")
    flags = header[0] & ~(_WEBP_EXIF | _WEBP_XMP) | (_WEBP_EXIF if exif else 0)
    chunks[0] = (name, bytes([flags]) + header[1:])
    if exif:
        chunks.append((b"EXIF", exif))
    body = b"WEBP" + b"".join(_webp_chunk(*chunk) for chunk in chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


# ---------------------------------------------------------------------------
# GIF
# ---------------------------------------------------------------------------

_GIF_PICTURE, _GIF_EXTENSION, _GIF_END = 0x2C, 0x21, 0x3B
_GIF_TIME, _GIF_APPLICATION = 0xF9, 0xFF
_GIF_LOOPS = {b"\x0bNETSCAPE2.0\x03\x01", b"\x0bANIMEXTS1.0\x03\x01"}


def _strip_gif(data):
    def colours(flags):
        return 3 * 2 ** ((flags & 7) + 1) if flags & 0x80 else 0

    def after_blocks(pos):
        while data[pos]:
            pos += data[pos] + 1
        return pos + 1

    pos = 13 + colours(data[10])
    out, pictures = [data[:pos]], 0
    # Some programs forget the end mark, and every browser shows their files.
    while pos < len(data) and data[pos] != _GIF_END:
        start, kind = pos, data[pos]
        if kind == _GIF_PICTURE:
            # The header, the colours, one byte, then the blocks of the picture.
            pos = after_blocks(pos + 10 + colours(data[pos + 9]) + 1)
            out.append(data[start:pos])
            pictures += 1
            if pictures > MAX_PICTURES:
                raise TooManyPictures
        elif kind == _GIF_EXTENSION:
            pos = after_blocks(pos + 2)
            if data[start + 1] == _GIF_TIME:
                out.append(data[start : start + 7] + b"\0")
            elif (
                data[start + 1] == _GIF_APPLICATION
                and data[start + 2 : start + 16] in _GIF_LOOPS
            ):
                out.append(data[start : start + 18] + b"\0")
        else:
            raise ValueError("Unknown block in a GIF")
    return b"".join(out) + bytes([_GIF_END])


# ---------------------------------------------------------------------------
# AVIF
# ---------------------------------------------------------------------------

# Boxes with other boxes inside.
_AVIF_CONTAINERS = {b"moov", b"trak", b"edts", b"mdia", b"minf", b"dinf", b"stbl"}
# Boxes that say where the pictures are and how to show them.
_AVIF_BOXES = {
    *(b"ftyp", b"mdat", b"pitm", b"iloc", b"iinf", b"iref", b"iprp", b"idat"),
    *(b"grpl", b"elst", b"tref", b"vmhd", b"nmhd", b"dref", b"stsd", b"stts"),
    *(b"ctts", b"cslg", b"stsc", b"stsz", b"stz2", b"stco", b"co64", b"stss"),
    *(b"sdtp", b"sgpd", b"sbgp"),
}
_AVIF_DATED = {b"mvhd", b"tkhd", b"mdhd"}  # begin with two dates
_AVIF_ITEMS = {b"av01", b"grid", b"iovl", b"tmap"}  # kinds of pictures
_AVIF_PROPERTIES = {
    *(b"ispe", b"pixi", b"av1C", b"colr", b"pasp", b"irot", b"imir", b"clap"),
    *(b"auxC", b"a1op", b"a1lx", b"lsel", b"clli", b"mdcv", b"cclv", b"amve"),
}


def _strip_avif(data):
    """
    Write zeros over the metadata, and leave every other byte where it is.

    The file says at which byte each picture starts: with nothing moved, all these
    numbers stay right.
    """
    data = bytearray(data)
    _clean_boxes(data, 0, len(data))
    # An editor can leave old metadata among the pictures, where no box names them.
    if re.search(rb"GPSLatitude|adobe:ns:meta|Exif\0\0", data):
        raise ValueError("Metadata in an unknown part of an AVIF")
    return bytes(data)


def _avif_boxes(data, start, end):
    """Yield the name of each box, and where it, its content and its end are."""
    while start < end:
        size, name = struct.unpack_from(">I4s", data, start)
        content = start + 8
        if size == 1:
            size = struct.unpack_from(">Q", data, content)[0]
            content += 8
        elif size == 0:
            size = end - start
        if size < content - start or start + size > end:
            raise ValueError("Damaged AVIF")
        yield name, start, content, start + size
        start += size


def _erase(data, start, end):
    data[start:end] = bytes(end - start)


def _erase_box(data, start, content, end):
    data[start + 4 : start + 8] = b"free"
    _erase(data, content, end)


def _clean_boxes(data, start, end):
    for name, box, content, box_end in _avif_boxes(data, start, end):
        if name in _AVIF_CONTAINERS:
            _clean_boxes(data, content, box_end)
        elif name == b"meta":
            _clean_items(data, content + 4, box_end)
            _clean_boxes(data, content + 4, box_end)
        elif name == b"hdlr":
            # A track of the animation with something else than pictures.
            if bytes(data[content + 8 : content + 12]) not in (b"pict", b"auxv"):
                raise ValueError("Unknown content in an AVIF")
            _erase(data, content + 24, box_end)  # a free text
        elif name == b"iprp":
            for inner, _box, inner_content, inner_end in _avif_boxes(data, content, box_end):
                if inner == b"ipco":
                    for prop, *places in _avif_boxes(data, inner_content, inner_end):
                        if prop not in _AVIF_PROPERTIES:
                            _erase_box(data, *places)
        elif name in _AVIF_DATED:
            _erase(data, content + 4, content + (20 if data[content] else 12))
        elif name not in _AVIF_BOXES:
            _erase_box(data, box, content, box_end)


def _clean_items(data, start, end):
    """Erase the items of a ``meta`` box that are not pictures, such as EXIF and XMP."""
    boxes = {name: (content, end) for name, _box, content, end in _avif_boxes(data, start, end)}
    if b"iinf" not in boxes:
        return
    content, end = boxes[b"iinf"]
    erased = set()
    first = content + (8 if data[content] else 6)  # after the number of items
    for name, _box, content, end in _avif_boxes(data, first, end):
        version = data[content]
        if name != b"infe" or version not in (2, 3):
            raise ValueError("Unknown list of items in an AVIF")
        item = struct.unpack_from(">H" if version == 2 else ">I", data, content + 4)[0]
        kind = content + (8 if version == 2 else 10)
        if bytes(data[kind : kind + 4]) not in _AVIF_ITEMS:
            erased.add(item)
            data[kind : kind + 4] = b"free"
        _erase(data, kind + 4, end)  # the name, a free text
    if erased:
        _erase_items(data, *boxes[b"iloc"], boxes.get(b"idat"), erased)


def _erase_items(data, pos, end, idat, erased):
    """Read the places of the items in an ``iloc`` box, and erase some of them."""

    def number(size):
        nonlocal pos
        pos += size
        if pos > end:
            raise ValueError("Damaged AVIF")
        return int.from_bytes(data[pos - size : pos])

    version = number(4) >> 24
    if version > 2:
        raise ValueError("Unknown version in an AVIF")
    sizes = number(2)
    offset_size, length_size, base_size, index_size = (
        sizes >> shift & 15 for shift in (12, 8, 4, 0)
    )
    for _item in range(number(4 if version == 2 else 2)):
        item = number(4 if version == 2 else 2)
        method = number(2) & 15 if version else 0
        in_other_file = number(2)
        base = number(base_size)
        for _extent in range(number(2)):
            if version:
                number(index_size)
            offset, length = base + number(offset_size), number(length_size)
            if item not in erased:
                continue
            first, last = (0, len(data)) if method == 0 else idat if idat else (0, 0)
            if in_other_file or method > 1 or not length or first + offset + length > last:
                raise ValueError("Unknown place of an item in an AVIF")
            _erase(data, first + offset, first + offset + length)


_STRIP = {
    "PNG": _strip_png,
    "WEBP": _strip_webp,
    "GIF": _strip_gif,
    "AVIF": _strip_avif,
}
