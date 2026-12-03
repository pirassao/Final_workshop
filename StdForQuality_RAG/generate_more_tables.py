"""Genera tre ulteriori documenti sintetici con tabelle native."""
from pathlib import Path
import pymupdf
from generate_table_examples import grid

OUT = Path(__file__).resolve().parent / "documents" / 'native_tables'


def main():
    OUT.mkdir(exist_ok=True)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((45, 54), 'Resident repair guidance and service targets', fontsize=17, fontname='hebo')
    paragraphs = [
        'Residents can report damage to shared areas through the housing service.',
        'Staff should record the location and a clear description of the problem.',
        'An inspection establishes what work may be necessary. It is not a completed repair.',
        'After an inspection, staff should check the case record before giving an update.',
        'The repairs team reviews the observations and decides whether work is needed.',
        'A target date is not a confirmed appointment unless the case record says so.',
        'Residents should report urgent water leaks as soon as possible.',
        'Staff can leave a follow-up note asking the team to check the next step.',
        'A recorded note does not book a visit and does not contact the resident.',
        'The following synthetic table illustrates incomplete case information.',
        'Blank cells mean the example does not supply a value for that field.',
        'Always verify the source document before explaining a policy to a resident.',
    ]
    for i, line in enumerate(paragraphs):
        page.insert_text((45, 85 + 30 * i), line, fontsize=9.6)
    grid(page, [45, 175, 300, 430, 550], 480, [
        ['Case', 'Location', 'Appointment', 'Status'],
        ['SAMPLE-11', 'North block', '', 'Pending'],
        ['SAMPLE-12', '', '18 June', 'Reported'],
        ['SAMPLE-13', 'East block', '21 June', 'Completed'],
    ])
    doc.save(OUT / '09_testo_nativo_e_tabella_celle_vuote.pdf', garbage=4, deflate=True)
    doc.close()

    doc = pymupdf.open(); page = doc.new_page()
    page.insert_text((45, 54), 'Materials order - sample invoice', fontsize=17, fontname='hebo')
    page.insert_text((45, 80), 'Synthetic figures; no real supplier or payment details.', fontsize=10)
    grid(page, [45, 235, 315, 395, 470, 550], 120, [
        ['Description', 'Quantity', 'Unit', 'Price', 'Total'],
        ['Gate hinge', '2', 'each', '12.00', '24.00'],
        ['Steel bolts', '20', 'each', '0.50', '10.00'],
        ['Pipe sealant', '3', 'tubes', '6.00', '18.00'],
        ['Safety gloves', '4', 'pairs', '4.00', '16.00'],
        ['Delivery', '1', 'trip', '8.00', '8.00'],
    ], height=37)
    page.insert_text((390, 410), 'Total: 76.00', fontsize=12, fontname='hebo')
    doc.save(OUT / '10_tabella_fattura_griglia.pdf', garbage=4, deflate=True); doc.close()

    doc = pymupdf.open(); page = doc.new_page()
    page.insert_text((45, 54), 'Repair responsibility matrix', fontsize=17, fontname='hebo')
    page.insert_text((45, 80), 'Synthetic responsibilities for testing.', fontsize=10)
    rows = [
        ['Repair', 'Directorate', 'Resident', 'Contractor'],
        ['Communal pipes', 'Yes', 'No', 'When assigned'],
        ['Internal taps', 'No', 'Yes', 'No'],
        ['Main entrance', 'Yes', 'No', 'When assigned'],
        ['Window cleaning', 'No', 'Yes', 'No'],
        ['Safety checks', 'Yes', 'No', 'When assigned'],
    ]
    xs = [45, 220, 330, 425, 550]; top = 120; height = 37
    for i, row in enumerate(rows):
        if i % 2 == 0:
            page.draw_rect(pymupdf.Rect(xs[0], top + i * height, xs[-1], top + (i + 1) * height), color=None, fill=(.9, .93, .95))
        for col, value in enumerate(row):
            page.insert_text((xs[col] + 6, top + i * height + 23), value, fontsize=9, fontname='hebo' if i == 0 else 'helv')
    doc.save(OUT / '11_tabella_matrice_senza_bordi.pdf', garbage=4, deflate=True); doc.close()


if __name__ == '__main__':
    main()
