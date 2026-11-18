"""Read the cached cell values of a named sheet in the supplied XLSX archives."""
from xml.etree import ElementTree
from zipfile import ZipFile


def sheet_rows(path, sheet_name):
    with ZipFile(path) as z:
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            strings = [''.join(si.itertext()) for si in ElementTree.fromstring(z.read('xl/sharedStrings.xml'))]
        workbook = ElementTree.fromstring(z.read('xl/workbook.xml'))
        sheet = next(s for s in workbook.findall('.//{*}sheet') if s.get('name') == sheet_name)
        rid = next(v for k,v in sheet.attrib.items() if k.endswith('}id'))
        rels = ElementTree.fromstring(z.read('xl/_rels/workbook.xml.rels'))
        target = next(r.get('Target') for r in rels if r.get('Id') == rid)
        member = target.lstrip('/') if target.startswith('/') else 'xl/' + target
        with z.open(member) as stream:
            for _, row in ElementTree.iterparse(stream):
                if not row.tag.endswith('}row'):
                    continue
                cells = {}
                for c in row.findall('{*}c'):
                    value = c.findtext('{*}v')
                    if c.get('t') == 'inlineStr':
                        value = ''.join(c.find('{*}is').itertext())
                    elif value is not None and c.get('t') == 's':
                        value = strings[int(value)]
                    if value is not None:
                        cells[c.get('r').rstrip('0123456789')] = value
                yield cells
                row.clear()
