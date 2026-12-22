#!/usr/bin/env python3
"""Print local PPTX notes and text anchors in presentation order. No Canva access."""
import argparse
import json
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


def paragraphs(shapes):
    for obj in shapes:
        if obj.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from paragraphs(obj.shapes)
        elif obj.has_text_frame and obj.text.strip():
            yield ' '.join(obj.text.split())
        elif obj.has_table:
            for row in obj.table.rows:
                yield ' | '.join(cell.text.strip() for cell in row.cells)


def extract(filename):
    for num, page in enumerate(Presentation(filename).slides, 1):
        frame = page.notes_slide.notes_text_frame if page.has_notes_slide else None
        yield {'page':num,'anchors':list(paragraphs(page.shapes)),
               'notes':frame.text.strip() if frame is not None else ''}


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('pptx')
    options=ap.parse_args()
    print(json.dumps(list(extract(options.pptx)), ensure_ascii=False, indent=2))
