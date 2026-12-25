#!/usr/bin/env python3
"""解析导出平台导出的 xlsx（dimension 有 bug，openpyxl 读不全），转 TSV。
用法: python3 xlsx2tsv.py <file.xlsx> > out.tsv
"""
import sys, zipfile, xml.etree.ElementTree as ET

NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}

def parse(path):
    z = zipfile.ZipFile(path)
    root = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
    rows = []
    for row in root.findall('.//m:sheetData/m:row', NS):
        cells = {}
        for c in row.findall('m:c', NS):
            ref = c.get('r')
            col = ''.join(ch for ch in ref if ch.isalpha())
            v = c.find('m:is/m:t', NS)
            cells[col] = (v.text or '') if v is not None else ''
        rows.append(cells)
    return rows

def main():
    rows = parse(sys.argv[1])
    if not rows:
        return
    header = rows[0]
    cols = sorted(header.keys(), key=lambda x: (len(x), x))
    print('\t'.join(header[c] for c in cols))
    for r in rows[1:]:
        vals = []
        for c in cols:
            v = r.get(c, '')
            v = v.replace('\t', ' ').replace('\n', '\\n').replace('\r', '')
            vals.append(v)
        print('\t'.join(vals))

if __name__ == '__main__':
    main()
