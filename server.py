from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from clipping import apply_clips
from svg2fcm.builder import build_fcm
from svg2fcm.fcm.constants import PATH_OPEN, TOOL_CUT
from svg2fcm.fcm.writer import encode_fcm
from svg2fcm.svg.loader import load_svg_from_string
from svg2fcm.thumbnail import render_thumbnail


INK = '{http://www.inkscape.org/namespaces/inkscape}'


def prepare_cut_layers(root, page_index):
    pages = root.findall(f'.//{INK}page')
    if len(pages) > 1:
        if not 0 <= page_index < len(pages):
            raise ValueError('Choose a valid SVG page.')
        page = pages[page_index]
        name = page.get(INK + 'label', page.get('label'))
        layers = [child for child in root if child.get(INK + 'groupmode') == 'layer']
        matches = [layer for layer in layers if name and layer.get(INK + 'label') == name]
        if len(matches) != 1:
            raise ValueError('For multi-page export, give each page and its artwork layer the same name.')
        for layer in layers:
            if layer is not matches[0]:
                root.remove(layer)
        root.set('viewBox', ' '.join(page.get(key, '0') for key in ('x', 'y', 'width', 'height')))

    for parent in root.iter():
        for child in list(parent):
            name = child.get(INK + 'label', child.get('id', '')).strip().lower()
            if child.tag.split('}')[-1] == 'g' and name in {'fills', 'markers'}:
                parent.remove(child)

def convert(data, page_index=0):
    root = ET.fromstring(data)
    if root.tag.split('}')[-1] != 'svg':
        raise ValueError('Choose an SVG document.')
    prepare_cut_layers(root, page_index)
    for element in root.iter():
        if element.tag.split('}')[-1] in {'text', 'image', 'foreignObject', 'mask'}:
            raise ValueError('Convert text, images, and masks to vector paths first.')
    # SVG pixels use 96 dpi. Supply a physical viewport to the FCM writer.
    viewbox = root.get('viewBox', '').replace(',', ' ').split()
    if len(viewbox) != 4:
        viewbox = []
    sizes = []
    for index, attr in enumerate(('width', 'height')):
        default = viewbox[index + 2] if viewbox else ('300', '150')[index]
        value = root.get(attr, default).strip()
        match = re.fullmatch(r'([+\-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?)(px|mm|cm|in|pt|pc)?', value)
        if not match:
            raise ValueError('Use explicit SVG dimensions in pixels or physical units.')
        units = {None: 1, 'px': 1, 'in': 96, 'mm': 96 / 25.4,
                 'cm': 96 / 2.54, 'pt': 96 / 72, 'pc': 16}
        pixels = float(match[1]) * units[match[2]]
        if pixels <= 0:
            raise ValueError('SVG dimensions must be positive.')
        sizes.append(pixels)
        root.set(attr, f'{pixels * 25.4 / 96}mm')
    if not viewbox:
        root.set('viewBox', f'0 0 {sizes[0]} {sizes[1]}')
    root = apply_clips(root)
    shapes = load_svg_from_string(ET.tostring(root, encoding='unicode'))
    if not shapes:
        raise ValueError('The SVG contains no convertible paths.')
    project = build_fcm(shapes, render_thumbnail(shapes))
    for _, piece in project.pieces:
        # CanvasWorkspace adds the 3 mm drawable-area origin to FCM positions.
        a, b, c, d, x, y = piece.transform
        piece.transform = (a, b, c, d, x - 300, y - 300)
        for path in piece.paths:
            path.tool = TOOL_CUT | (path.tool & PATH_OPEN)
    return encode_fcm(project)


class Handler(SimpleHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/convert':
            self.send_error(404)
            return
        if self.headers.get_content_type() != 'image/svg+xml':
            self.send_error(415)
            return
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 16 * 1024 * 1024:
                raise ValueError('Choose an SVG up to 16 MB.')
            result = convert(self.rfile.read(size), int(self.headers.get("X-SVG-Page", "0")))
        except Exception as error:
            message = str(error) if isinstance(error, ValueError) else 'Could not convert this SVG. Check its vector paths.'
            self.send_response(422)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.end_headers()
            self.wfile.write(message.encode())
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Content-Length', str(len(result)))
        self.send_header('Content-Disposition', 'attachment; filename="design.fcm"')
        self.end_headers()
        self.wfile.write(result)


if __name__ == '__main__':
    handler = partial(Handler, directory=Path(__file__).parent / 'public')
    ThreadingHTTPServer(('127.0.0.1', 8787), handler).serve_forever()
