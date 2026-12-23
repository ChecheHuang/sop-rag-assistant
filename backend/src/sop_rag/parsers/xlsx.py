import io

from openpyxl import load_workbook

from sop_rag.domain.chunking import Section, table_sections


def parse_xlsx(data: bytes) -> list[Section]:
    # data_only=True 讀公式算好的值，而不是公式本身
    workbook = load_workbook(io.BytesIO(data), data_only=True)
    return [
        section
        for sheet in workbook.worksheets
        for section in table_sections(
            sheet=sheet.title,
            rows=[(row[0].row, [cell.value for cell in row]) for row in sheet.iter_rows()],
        )
    ]
