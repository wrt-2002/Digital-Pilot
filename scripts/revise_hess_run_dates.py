"""Apply user-specified display dates without changing source run identities or data."""
from pathlib import Path
import re
import shutil
from hashlib import sha256
from docx import Document
from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'docs/reports/2.3_基于Hess模型的数字人操纵建模_研究进展调研报告_20261018_2.docx'
ASSETS = OUTPUT.parent / '.hess_section23_20261018'


def update_dates(doc):
    # One-pass replacement prevents the new September 27 label from being remapped.
    pattern = re.compile(r'9\s*月\s*(15|27)\s*日')
    def fix(text):
        return pattern.sub(lambda m: '9 月 27 日' if m[1] == '15' else '10 月 12 日', text)
    count = 0
    for node in doc._element.xpath('.//w:t'):
        text = node.text or ''
        changed = fix(text)
        if changed != text:
            node.text = changed
            count += 1
    for node in doc._element.xpath('.//wp:docPr'):
        for attr in ['descr', 'title']:
            if node.get(attr):
                node.set(attr, fix(node.get(attr)))
    return count


if __name__ == '__main__':
    backup = ASSETS / 'before_run_date_revision.docx'
    if not backup.exists():
        shutil.copy2(OUTPUT, backup)
    doc = Document(backup)
    old_math = [etree.tostring(e) for e in doc._element.xpath('.//m:oMath')]
    count = update_dates(doc)
    # Regenerate the scientific plots from unchanged numeric data.
    import build_hess_section23_report as builder
    builder.plots()
    for index, filename in [(8, 'rmse.png'), (9, 'derivatives.png'), (10, 'saturation.png')]:
        shape = doc.inline_shapes[index]
        rid = shape._inline.graphic.graphicData.pic.blipFill.blip.embed
        doc.part.related_parts[rid]._blob = (ASSETS / filename).read_bytes()
    assert [etree.tostring(e) for e in doc._element.xpath('.//m:oMath')] == old_math
    assert len(doc.inline_shapes) == 11
    doc.save(OUTPUT)
    print(f'Updated text nodes: {count}; regenerated plots: 3; output: {OUTPUT}')
