"""Genera PDF con tabelle digitali sintetiche, senza alterare gli upload."""
from pathlib import Path
import pymupdf

HERE = Path(__file__).resolve().parent / "documents" / "native_tables"


def title(page, value, subtitle='Synthetic data for ingestion testing.'):
    page.insert_text((45, 54), value, fontsize=17, fontname='hebo')
    page.insert_text((45, 76), subtitle, fontsize=10)


def grid(page, xs, top, rows, height=32, vertical=True, omit_segments=()):
    bottom = top + height * len(rows)
    for i in range(len(rows) + 1):
        page.draw_line((xs[0], top + i * height), (xs[-1], top + i * height), color=(0.4, 0.45, 0.5), width=0.6)
    if vertical:
        for col, x in enumerate(xs):
            for i in range(len(rows)):
                if (i, col) not in omit_segments:
                    page.draw_line((x, top + i * height), (x, top + (i + 1) * height), color=(0.4, 0.45, 0.5), width=0.6)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            if value:
                page.insert_text((xs[c] + 6, top + r * height + 20), str(value), fontsize=9, fontname='hebo' if r == 0 else 'helv')


def save(doc, name):
    doc.save(HERE / name, garbage=4, deflate=True)
    doc.close()


def main():
    HERE.mkdir(exist_ok=True)
    doc = pymupdf.open(); page = doc.new_page()
    title(page, '01 - Repair priorities')
    grid(page, [45, 170, 380, 550], 112, [
        ['Priority', 'Example', 'Target'], ['Emergency', 'Major water leak', '4 hours'],
        ['Urgent', 'Heating failure', '3 days'], ['Routine', 'Damaged gate', '20 days']])
    page.insert_text((45, 270), 'Note: Times start when the report is registered.', fontsize=10)
    save(doc, '04_tabella_breve_con_nota.pdf')

    doc = pymupdf.open(); page = doc.new_page()
    title(page, '02 - Service contacts', 'Four columns and horizontal lines only.')
    grid(page, [45, 165, 295, 430, 550], 112, [
        ['Service', 'Channel', 'Availability', 'Reference'], ['Repairs', 'Phone', 'Mon-Fri', 'REP-01'],
        ['Housing', 'Email', 'Mon-Fri', 'HOU-02'], ['Emergency', 'Phone', 'Every day', 'EME-03'],
        ['Access', 'Web form', 'Every day', 'ACC-04'], ['Complaints', 'Letter', 'Mon-Fri', 'COM-05']], vertical=False)
    save(doc, '05_tabella_senza_bordi_verticali.pdf')

    doc = pymupdf.open(); page = doc.new_page()
    title(page, '03 - Inspection records', 'Some cells are intentionally blank.')
    grid(page, [45, 170, 320, 455, 550], 112, [
        ['Case', 'Location', 'Appointment', 'Status'], ['CASE-101', 'North block', '15 June', 'Pending'],
        ['CASE-102', 'South block', '', 'Reported'], ['CASE-103', '', '18 June', 'Pending'],
        ['CASE-104', 'East block', '20 June', 'Completed']])
    page.insert_text((45, 320), 'Blank cells indicate that information has not been supplied.', fontsize=10)
    save(doc, '06_tabella_celle_vuote.pdf')

    doc = pymupdf.open(); page = doc.new_page()
    title(page, '04 - Repairs and follow-ups', 'Two separate tables on the same page.')
    grid(page, [45, 190, 385, 550], 112, [
        ['Case', 'Repair', 'Status'], ['CASE-201', 'Gate hinge', 'Pending'], ['CASE-202', 'Water pipe', 'Completed']])
    page.insert_text((45, 270), 'The following table concerns separate follow-up notes.', fontsize=10)
    grid(page, [45, 190, 390, 550], 300, [
        ['Case', 'Follow-up', 'Owner'], ['CASE-201', 'Check target date', 'Repairs team'],
        ['CASE-203', 'Check access', 'Housing team']])
    save(doc, '07_due_tabelle_con_testo.pdf')

    doc = pymupdf.open()
    all_rows = [[f'REP-{i:03d}', f'Block {(i - 1) // 10 + 1}', f'Repair task {i:02d}', f'{i % 20 + 1} days'] for i in range(1, 61)]
    for part in range(3):
        page = doc.new_page()
        title(page, f'05 - Repair register (page {part + 1} of 3)', 'A single register continued across three PDF pages.')
        rows = [['Reference', 'Location', 'Description', 'Target']] + all_rows[part * 20:(part + 1) * 20]
        grid(page, [45, 155, 275, 430, 550], 100, rows, height=30)
        page.insert_text((45, 760), 'Continued on next page.' if part < 2 else 'End of register.', fontsize=10)
    save(doc, '08_tabella_lunga_multipagina.pdf')


if __name__ == '__main__':
    main()
