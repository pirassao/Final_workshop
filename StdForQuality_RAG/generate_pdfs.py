"""Genera tre PDF sintetici per verificare l'ingestion."""
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = Path(__file__).resolve().parent / "documents"


def font(size):
    for path in ('/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def image_pdf_page(document, image):
    out = BytesIO()
    image.convert('RGB').save(out, format='JPEG', quality=88)
    page = document.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=out.getvalue())


def create():
    (HERE / 'native_tables').mkdir(exist_ok=True)
    (HERE / 'native_text').mkdir(exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((55, 75), 'Housing repairs - resident guidance', fontsize=20)
    lines = [
        'This synthetic document is only for ingestion testing.',
        'The Housing Directorate is responsible for repairing communal water pipes.',
        'Residents are responsible for reporting leaks as soon as possible.',
        'An inspection does not mean that the repair has been completed.',
        'Staff should check the case record before giving a completion date.',
        'For urgent leaks, contact the repairs team on 020 5550 0182.',
    ]
    for i, line in enumerate(lines):
        page.insert_text((55, 125 + i * 32), line, fontsize=11)
    doc.save(HERE / 'native_text' / '01_testo_digitale.pdf')
    doc.close()

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((55, 75), 'Repair response times - digital table', fontsize=18)
    rows = [('Priority', 'Example', 'Target'), ('Emergency', 'Major water leak', '4 hours'),
            ('Urgent', 'Heating failure', '3 days'), ('Routine', 'Damaged gate', '20 days')]
    xs = [55, 185, 415, 540]
    top, height = 115, 38
    for x in xs:
        page.draw_line((x, top), (x, top + len(rows) * height), width=0.8)
    for i in range(len(rows) + 1):
        page.draw_line((xs[0], top + i * height), (xs[-1], top + i * height), width=0.8)
    for row_index, row in enumerate(rows):
        for col, value in enumerate(row):
            page.insert_text((xs[col] + 8, top + row_index * height + 24), value, fontsize=11)
    page.insert_text((55, 310), 'Synthetic example: response targets are not real policy.', fontsize=10)
    doc.save(HERE / 'native_tables' / '02_tabella_digitale.pdf')
    doc.close()

    doc = pymupdf.open()
    img = Image.new('RGB', (1190, 1684), '#f8f7f2')
    draw = ImageDraw.Draw(img)
    draw.text((105, 150), 'INSPECTION RECORD', font=font(43), fill='#222222')
    for i, line in enumerate(['Case reference: SAMPLE-1042', 'Visit: 12 March 2026',
                              'The inspector found a loose gate hinge.',
                              'The repair has not yet been completed.',
                              'The repairs team should check the target date.']):
        draw.text((105, 260 + 85 * i), line, font=font(30), fill='#303030')
    image_pdf_page(doc, img)
    # Simulazione fotografica: immagine raster inclinata, non fotografia reale.
    paper = Image.new('RGB', (1000, 1050), '#f3efe3')
    draw = ImageDraw.Draw(paper)
    draw.text((70, 70), 'REPAIRS TEAM - PARTS LIST', font=font(34), fill='#292929')
    xs = [70, 470, 710, 930]
    for x in xs:
        draw.line((x, 165, x, 525), fill='#353535', width=3)
    for i in range(5):
        draw.line((70, 165 + i * 90, 930, 165 + i * 90), fill='#353535', width=3)
    for i, row in enumerate([('Item', 'Quantity', 'Status'), ('Gate hinge', '2', 'Ordered'),
                             ('Bolts', '12', 'In stock'), ('Sealant', '1', 'Pending')]):
        for j, value in enumerate(row):
            draw.text((xs[j] + 15, 190 + i * 90), value, font=font(26), fill='#222222')
    paper = paper.rotate(3, resample=Image.Resampling.BICUBIC, expand=True, fillcolor='#b9b5aa').filter(ImageFilter.GaussianBlur(0.35))
    background = Image.new('RGB', (1190, 1684), '#b9b5aa')
    background.paste(paper, ((1190 - paper.width) // 2, 200))
    image_pdf_page(doc, background)
    doc.save(HERE / 'native_tables' / '03_scansione_e_tabella_foto_simulata.pdf')
    doc.close()


if __name__ == '__main__':
    create()
