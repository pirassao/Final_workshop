"""Genera PDF sintetici raster per prove di scansioni e tabelle fotografate."""
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent / "documents"
SIZE = (1190, 1684)


def font(size):
    for path in ('/System/Library/Fonts/Supplemental/Arial.ttf',
                 '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    raise RuntimeError('Installare Arial o DejaVu Sans per generare gli esempi.')


def save_pdf(image, path):
    buffer = BytesIO()
    image.save(buffer, format='PNG')
    with pymupdf.open() as doc:
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=buffer.getvalue())
        doc.save(path)


def scan(title, lines):
    image = Image.new('RGB', SIZE, '#f8f8f5')
    draw = ImageDraw.Draw(image)
    draw.text((100, 120), title, font=font(43), fill='#222222')
    for i, line in enumerate(lines):
        draw.text((105, 235 + i * 65), line, font=font(29), fill='#303030')
    return image


def table(title, columns, rows, angle=0):
    paper = Image.new('RGB', (1060, 1000), '#faf8f1')
    draw = ImageDraw.Draw(paper)
    draw.text((55, 65), title, font=font(37), fill='#252525')
    left, top, width, row_height = 55, 150, 950, 95
    edges = [left + round(width * i / len(columns)) for i in range(len(columns) + 1)]
    for x in edges:
        draw.line((x, top, x, top + row_height * (len(rows) + 1)), fill='#333333', width=3)
    for i in range(len(rows) + 2):
        y = top + row_height * i
        draw.line((left, y, left + width, y), fill='#333333', width=3)
    for i, row in enumerate([columns, *rows]):
        for j, value in enumerate(row):
            draw.text((edges[j] + 12, top + i * row_height + 27), value, font=font(27), fill='#222222')
    if angle:
        paper = paper.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor='#c4c0b7')
    background = Image.new('RGB', SIZE, '#c4c0b7')
    background.paste(paper, ((SIZE[0] - paper.width) // 2, 180))
    return background


def main():
    scans = HERE / 'scanner_text'
    photos = HERE / 'table_foto'
    scans.mkdir(exist_ok=True)
    photos.mkdir(exist_ok=True)
    examples = [
        ('01_testo_semplice.pdf', 'AVVISO AI RESIDENTI', [
            'La biblioteca comunale riapre dopo i lavori.',
            'Gli spazi di lettura sono disponibili al pubblico.',
            'Il personale può aiutare nella ricerca dei libri.',
            'Questo documento contiene informazioni inventate.']),
        ('02_elenchi.pdf', 'ISTRUZIONI PER LA RICHIESTA', [
            'Prima di inviare la richiesta preparare:',
            '- un documento di identità valido;',
            '- il modulo compilato e firmato;',
            '- un recapito telefonico aggiornato.',
            '1. Compilare il modulo.',
            '2. Allegare i documenti richiesti.',
            '3. Conservare la ricevuta di invio.']),
        ('03_date_numeri_negazioni.pdf', 'PROMEMORIA DI PAGAMENTO', [
            'Numero pratica: 004217.',
            'Data di emissione: 12 marzo 2026.',
            'Importo dovuto: 125,50 euro.',
            'La scadenza è il 30 aprile 2026.',
            'Il pagamento non è richiesto prima della scadenza.',
            'Telefono di esempio: 02 0012 0345.']),
    ]
    for name, title, lines in examples:
        save_pdf(scan(title, lines), scans / name)
    tables = [
        ('01_orari.pdf', 'ORARI DELLO SPORTELLO', ('Giorno', 'Apertura', 'Chiusura'),
         [('Lunedì', '09:00', '12:30'), ('Martedì', '10:00', '16:00'), ('Venerdì', '09:00', '13:00')], 0),
        ('02_materiali.pdf', 'REGISTRO MATERIALI', ('Materiale', 'Quantità', 'Stato'),
         [('Carta', '120', 'Disponibile'), ('Cartelle', '45', 'Ordinato'), ('Penne', '80', 'Disponibile')], 0),
        ('03_spese.pdf', 'RIEPILOGO SPESE', ('Voce', 'Importo', 'Scadenza'),
         [('Manutenzione', '120,50 euro', '15/04/2026'), ('Pulizia', '85,00 euro', '30/04/2026'),
          ('Forniture', '42,75 euro', '10/05/2026')], 0),
        ('04_tabella_inclinata.pdf', 'INTERVENTI PROGRAMMATI', ('Zona', 'Intervento', 'Giorno'),
         [('Nord', 'Illuminazione', 'Lunedì'), ('Centro', 'Segnaletica', 'Mercoledì'),
          ('Sud', 'Verde pubblico', 'Venerdì')], 3),
    ]
    for name, title, columns, rows, angle in tables:
        save_pdf(table(title, columns, rows, angle), photos / name)


if __name__ == '__main__':
    main()
