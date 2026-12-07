"""Resolve local SVG clip references into cut geometry in millimetres."""
from io import StringIO
import re
from xml.etree import ElementTree as ET

import cssselect2
import tinycss2
from shapely.geometry import LineString, Point
from shapely.ops import polygonize, unary_union
from svgelements import Matrix, Move, Path, Shape, SVG, Viewbox


def tag(node):
    return node.tag.split('}')[-1]


def cascade(root):
    matcher = cssselect2.Matcher()
    for node in root.iter():
        if tag(node) == 'style':
            for rule in tinycss2.parse_stylesheet(node.text or ''):
                if rule.type == 'qualified-rule':
                    for selector in cssselect2.compile_selector_list(rule.prelude):
                        matcher.add_selector(selector, rule.content)
    styles = {}
    for item in cssselect2.ElementWrapper.from_xml_root(root).iter_subtree():
        node = item.etree_element
        attrs = dict(node.attrib)
        important = {}
        blocks = [payload for _, _, pseudo, payload in matcher.match(item) if pseudo is None]
        for block in blocks + [attrs.pop('style', '')]:
            for decl in tinycss2.parse_declaration_list(block):
                if decl.type == 'declaration':
                    dest = important if decl.important else attrs
                    dest[decl.lower_name] = tinycss2.serialize(decl.value).strip()
        styles[node] = attrs | important
    return styles


def points(segment, start=0, end=1, depth=0):
    def at(t):
        p = segment.point(t)
        return p.x, p.y
    chord = LineString([at(start), at(end)])
    step = end - start
    if depth < 16 and any(chord.distance(Point(at(start + f * step))) > .005
                          for f in (.25, .5, .75)):
        mid = (start + end) / 2
        yield from points(segment, start, mid, depth + 1)
        yield from points(segment, mid, end, depth + 1)
    else:
        yield at(end)


def region(rings, rule):
    def winding(point):
        x, y = point.x, point.y
        count = 0
        for ring in rings:
            for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                cross = (bx-ax)*(y-ay) - (x-ax)*(by-ay)
                if ay <= y < by and cross > 0:
                    count += 1
                elif by <= y < ay and cross < 0:
                    count -= 1
        return count % 2 if rule == 'evenodd' else count
    edges = unary_union([LineString(ring) for ring in rings])
    return unary_union([face for face in polygonize(edges) if winding(face.representative_point())])


def commands(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == 'Polygon':
        yield from commands(geometry.exterior)
        for hole in geometry.interiors:
            yield from commands(hole)
    elif geometry.geom_type in ('LineString', 'LinearRing'):
        yield 'M' + ' L'.join(f'{x:.6f},{y:.6f}' for x,y in geometry.coords) + (' Z' if geometry.is_closed else '')
    elif hasattr(geometry, 'geoms'):
        for child in geometry.geoms:
            yield from commands(child)


def apply_clips(root):
    if not any('clip-path' in n.attrib or 'clip-path' in n.get('style','').lower()
               or tag(n) == 'style' and 'clip-path' in (n.text or '').lower() for n in root.iter()):
        for parent in root.iter():
            for child in list(parent):
                if tag(child) == 'clipPath':
                    parent.remove(child)
        return root

    styles = cascade(root)
    ids = {n.get('id'): n for n in root.iter() if n.get('id')}
    width, height = [float(root.get(k)[:-2]) for k in ('width','height')]
    vb = [float(s) for s in root.get('viewBox').replace(',', ' ').split()]
    viewport = Matrix(Viewbox.viewbox_transform(0,0,width,height,*vb,root.get('preserveAspectRatio')))
    output = ET.Element('svg', width=f'{width}mm', height=f'{height}mm', viewBox=f'0 0 {width} {height}')

    def resolve(identifier):
        if identifier not in ids:
            raise ValueError(f'Missing SVG reference #{identifier}.')
        return ids[identifier]

    def walk(node, parent, inherited, stack, mode='art', boundary=None, local=False, dimensions=None):
        if node in stack:
            raise ValueError('Circular SVG clip or shape reference.')
        attrs = styles[node]
        kind = tag(node)
        dimensions = dimensions or vb[2:]
        if attrs.get('display') == 'none':
            return
        state = inherited | {k:v for k,v in attrs.items() if k in ('fill-rule','clip-rule','visibility','fill')}
        matrix = parent if local else Matrix(attrs.get('transform','')) * parent
        clip = attrs.get('clip-path','none')
        if clip != 'none' and mode != 'bounds':
            match = re.fullmatch(r"""url\(\s*['"]?#([^'")\s]+)['"]?\s*\)""",clip)
            if not match:
                raise ValueError('Only local SVG clipPath references are supported.')
            definition = resolve(match[1])
            if tag(definition) != 'clipPath':
                raise ValueError(f'#{match[1]} is not a clipPath.')
            mapping = matrix
            clip_dimensions = dimensions
            if definition.get('clipPathUnits') == 'objectBoundingBox':
                boxes = list(walk(node, Matrix(), inherited, stack, 'bounds', local=True, dimensions=dimensions))
                if not boxes:
                    return
                x,y = min(b[0] for b in boxes), min(b[1] for b in boxes)
                w,h = max(b[2] for b in boxes)-x, max(b[3] for b in boxes)-y
                mapping = Matrix(w,0,0,h,x,y) * matrix
                clip_dimensions = (1,1)
            mask = unary_union(list(walk(definition, mapping, {}, stack+(node,), 'clip', dimensions=clip_dimensions)))
            boundary = mask if boundary is None else boundary.intersection(mask)
        stack = stack+(node,)
        if kind == 'use':
            href = attrs.get('href',attrs.get('{http://www.w3.org/1999/xlink}href',''))
            shift = Matrix.translate(float(attrs.get('x',0)),float(attrs.get('y',0)))
            yield from walk(resolve(href.removeprefix('#')),shift * matrix,state,stack,mode,boundary,dimensions=dimensions)
        elif kind in ('g','svg','clipPath','a','symbol'):
            if kind == 'svg' and node is not root or kind == 'symbol' and 'viewBox' in attrs:
                raise ValueError('Flatten nested SVG viewports before applying clips.')
            for child in node:
                if tag(child) not in ('defs','clipPath','symbol','style','metadata','namedview'):
                    yield from walk(child,matrix,state,stack,mode,boundary,dimensions=dimensions)
        elif kind in ('path','rect','circle','ellipse','line','polygon','polyline'):
            if state.get('visibility') in ('hidden','collapse'):
                return
            doc = ET.Element('svg',width=str(dimensions[0]),height=str(dimensions[1]))
            ET.SubElement(doc,kind,{k:v for k,v in attrs.items() if k in
                ('d','x','y','width','height','cx','cy','r','rx','ry','x1','x2','y1','y2','points')})
            svg = SVG.parse(StringIO(ET.tostring(doc,encoding='unicode')))
            for shape in svg.elements():
                if not isinstance(shape,Shape):
                    continue
                path = abs(Path(shape) * matrix)
                box = path.bbox()
                if box is None:
                    continue
                if mode == 'bounds':
                    yield box
                    continue
                if mode == 'art' and boundary is None:
                    yield path.d()
                    continue
                rings = []
                lines = []
                for sub in path.as_subpaths():
                    coords = []
                    for seg in sub:
                        if isinstance(seg, Move):
                            coords.append((seg.end.x,seg.end.y))
                        else:
                            coords.extend(points(seg))
                    if len(coords) < 2:
                        continue
                    if mode == 'clip' or coords[0] == coords[-1] and state.get('fill') != 'none':
                        rings.append(coords if coords[0]==coords[-1] else coords+[coords[0]])
                    else:
                        lines.append(LineString(coords))
                if rings:
                    lines.append(region(rings,state.get('clip-rule' if mode=='clip' else 'fill-rule')))
                for geometry in lines:
                    result = geometry if boundary is None else geometry.intersection(boundary)
                    if mode == 'clip':
                        yield result
                    elif geometry.geom_type not in ('Polygon','MultiPolygon') or result.area:
                        yield from commands(result)

    for d in walk(root,viewport,{},()):
        ET.SubElement(output,'path',d=d)
    return output
