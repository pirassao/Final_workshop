"""Genera PDF sintetici con solo testo digitale, per prove di ingestion."""
from pathlib import Path
from textwrap import wrap

import pymupdf

OUT = Path(__file__).resolve().parent / "documents" / 'native_text'


def title(page, value):
    page.insert_text((48, 54), value, fontsize=17, fontname='hebo')
    page.insert_text((48, 75), 'Synthetic guidance for ingestion testing only.', fontsize=9)


def paragraph(page, text, y, x=48, width=88, size=10, leading=15):
    for line in wrap(text, width=width, break_long_words=False, break_on_hyphens=False):
        page.insert_text((x, y), line, fontsize=size)
        y += leading
    return y


def save(doc, filename):
    doc.save(OUT / filename, garbage=4, deflate=True)
    doc.close()


def main():
    OUT.mkdir(exist_ok=True)
    doc = pymupdf.open(); page = doc.new_page(); title(page, 'Reporting a repair - lists')
    page.insert_text((48, 112), 'Before creating a repair report:', fontsize=12, fontname='hebo')
    points = ['Confirm the location of the damage.', 'Ask when the issue started.',
              'Record any immediate safety concerns.', 'Do not promise an appointment date.']
    for i, item in enumerate(points):
        page.insert_text((60, 145 + i * 27), chr(183), fontsize=13)
        page.insert_text((78, 145 + i * 27), item, fontsize=11)
    page.insert_text((48, 290), 'Steps for the front desk:', fontsize=12, fontname='hebo')
    for i, item in enumerate(['Write a clear title and report.', 'Show the proposed report to the colleague.',
                              'Save only after the colleague confirms.', 'Share the assigned case reference.'], 1):
        page.insert_text((60, 320 + (i - 1) * 27), f'{i}. {item}', fontsize=11)
    page.insert_text((48, 460), 'Exception: an inspection alone does not mean that work is complete.', fontsize=10)
    save(doc, '02_elenchi_puntati_e_numerati.pdf')

    doc = pymupdf.open()
    themes = [('Reporting and registration', 'A resident reports a repair and staff record the location, the observed issue and any access information.'),
              ('Inspection and assessment', 'An inspection records what the inspector observed and whether further assessment by the repairs team is required.'),
              ('Follow-up and communication', 'A follow-up note records a request for the repairs team and does not by itself schedule an appointment or notify a resident.')]
    for n, (heading, sentence) in enumerate(themes, 1):
        page = doc.new_page(); title(page, f'Repairs guidance - {heading} ({n}/3)')
        y = 110
        for i in range(8):
            page.insert_text((48, y), f'Section {n}.{i + 1} - Case handling', fontsize=11, fontname='hebo'); y += 20
            paragraph_text = (f'{sentence} Staff must check the case record before giving an update. '
                              'The presence of an inspection must not be interpreted as proof that a repair has been completed. '
                              f'This is synthetic example paragraph {n}.{i + 1}, included to test page boundaries and long document chunking.')
            y = paragraph(page, paragraph_text, y, width=94, size=9, leading=13) + 10
        page.insert_text((48, 808), f'Synthetic guidance - page {n} of 3', fontsize=9)
    save(doc, '03_testo_lungo_multipagina.pdf')

    doc = pymupdf.open(); page = doc.new_page(); title(page, 'Important values and conditions')
    lines = [
        'A report with reference CASE-0100 was registered on 04/12/2026 at 09:05.',
        'The sample telephone number is 020 5550 0182; the leading zero must be retained.',
        'An urgent repair target is 10 days, not 10 hours.',
        'The maximum charge in this example is GBP 100.50, not GBP 10.50.',
        'Do not describe a case as completed when the status is repair_pending.',
        'A visit is required only if the repair team explicitly confirms an appointment.',
        'If a resident cannot provide an address, staff should record this as unknown.',
        'No follow-up note is saved until the proposed note is confirmed.',
    ]
    for i, line in enumerate(lines):
        page.insert_text((48, 122 + i * 34), line, fontsize=10)
    save(doc, '04_numeri_date_negazioni.pdf')

    doc = pymupdf.open(); page = doc.new_page(); title(page, 'Two-column guidance')
    page.insert_text((48, 115), 'LEFT COLUMN - FIRST', fontsize=12, fontname='hebo')
    page.insert_text((310, 115), 'RIGHT COLUMN - SECOND', fontsize=12, fontname='hebo')
    left = ['LEFT 1: Register the resident report.', 'LEFT 2: Record the exact location.',
            'LEFT 3: Ask about immediate hazards.', 'LEFT 4: Save only after confirmation.',
            'LEFT 5: Keep the case reference.']
    right = ['RIGHT 1: Review existing observations.', 'RIGHT 2: Check if a visit is an inspection.',
             'RIGHT 3: Do not assume work is complete.', 'RIGHT 4: Record a follow-up if needed.',
             'RIGHT 5: Do not promise a target date.']
    for i in range(5):
        page.insert_text((48, 155 + i * 35), left[i], fontsize=9)
        page.insert_text((310, 155 + i * 35), right[i], fontsize=9)
    page.insert_text((48, 390), 'Expected reading order: all LEFT items, then all RIGHT items.', fontsize=10)
    save(doc, '05_testo_due_colonne.pdf')

    doc = pymupdf.open(); page = doc.new_page(); title(page, 'Conditions and exceptions')
    sections = [
        ('General rule', 'The Directorate maintains the communal entrance and shared external doors.'),
        ('Exception', 'This rule does not apply to a private internal door within a resident-owned home.'),
        ('Before a visit', 'A recorded repair report does not automatically book an inspection or repair.'),
        ('After a visit', 'An inspection is not confirmation that the repair work has been completed.'),
        ('If information is missing', 'Do not invent a completion date. Ask the repairs team to check the case record.'),
    ]
    y = 115
    for heading, body in sections:
        page.insert_text((48, y), heading, fontsize=12, fontname='hebo'); y += 22
        y = paragraph(page, body, y, width=90, size=10) + 25
    save(doc, '06_titoli_paragrafi_eccezioni.pdf')

    doc = pymupdf.open()
    page = doc.new_page(); title(page, 'Short report')
    page.insert_text((48, 125), 'A resident reports a damaged gate hinge.', fontsize=11)
    page = doc.new_page(); title(page, 'Follow-up on a separate page')
    page.insert_text((48, 125), 'Ask the repairs team whether a target date has been confirmed.', fontsize=11)
    save(doc, '07_pagine_con_testo_breve.pdf')


if __name__ == '__main__':
    main()
