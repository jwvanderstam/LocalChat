"""Loading each kind of document, from real files."""

from pathlib import Path
from unittest.mock import patch

import pytest

from src.rag.loaders import Loader


@pytest.fixture
def real_docx(tmp_path) -> Path:
    """An actual .docx with two paragraphs and a table, since the loader reads both."""
    from docx import Document as DocxDocument

    path = tmp_path / "sample.docx"
    document = DocxDocument()
    document.add_paragraph("Paragraph 1 content")
    document.add_paragraph("Paragraph 2 content")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Region"
    table.cell(0, 1).text = "Benelux"
    document.save(str(path))
    return path

import pytest


class TestTextFileLoading:
    """Test plain text file loading."""

    def test_load_text_file_returns_content(self, tmp_path):
        """Test successful text file loading."""

        # Create test file
        test_file = tmp_path / "test.txt"
        test_content = "This is test content.\\nMultiple lines.\\n"
        test_file.write_text(test_content, encoding='utf-8')

        success, content = Loader().load_text_file(str(test_file))

        assert success is True
        assert content == test_content
        assert len(content) > 0

    def test_load_text_file_handles_encoding(self, tmp_path):
        """Test text file with UTF-8 encoding."""

        test_file = tmp_path / "unicode.txt"
        test_content = "Unicode: special characters test"
        test_file.write_text(test_content, encoding='utf-8')

        success, content = Loader().load_text_file(str(test_file))

        assert success is True
        assert "special" in content

    def test_load_text_file_handles_missing_file(self):
        """Test loading non-existent file."""

        success, error = Loader().load_text_file("nonexistent.txt")

        assert success is False
        assert "No such file" in error


class TestDOCXLoading:
    """Test DOCX file loading."""

    def test_load_docx_returns_every_paragraph(self, real_docx):

        success, content = Loader().load_docx_file(str(real_docx))

        assert success is True
        assert "Paragraph 1 content" in content
        assert "Paragraph 2 content" in content

    def test_load_docx_also_returns_table_cells(self, real_docx):
        """The docstring promises tables as well as paragraphs, and the mocked
        version set `tables = []` — so the half that reads tables was asserted
        by nothing."""

        success, content = Loader().load_docx_file(str(real_docx))

        assert success is True
        assert "Benelux" in content

    def test_load_docx_handles_missing_file(self):
        """Test handling of missing DOCX file."""

        success, error = Loader().load_docx_file("missing.docx")

        assert success is False
        assert "not found" in error.lower()


class TestImageFileLoading:
    """Test image file loading via vision model."""

    def test_load_image_file_fails_without_vision_model(self, tmp_path):
        """No vision model should return a clear error without reading the file."""

        img_file = tmp_path / "photo.jpg"
        img_file.write_bytes(b"\xff\xd8\xff" + b"\x00" * 10)

        with patch('src.rag.loaders.ollama_client') as mock_client:
            mock_client.get_vision_model.return_value = None
            success, error = Loader().load_image_file(str(img_file))

        assert success is False
        assert "vision model" in error.lower()
        mock_client.get_vision_model.assert_called_once()

    def test_load_image_file_skips_file_read_when_no_vision_model(self, tmp_path):
        """Vision model check must happen before reading the file into memory."""

        img_file = tmp_path / "large.png"
        img_file.write_bytes(b"\x89PNG" + b"\x00" * 100)

        with patch('src.rag.loaders.ollama_client') as mock_client:
            mock_client.get_vision_model.return_value = None
            with patch('builtins.open', side_effect=AssertionError("file was read")) as mock_open:
                success, error = Loader().load_image_file(str(img_file))
                # open() must not have been called for the image data read
                mock_open.assert_not_called()

        assert success is False

    def test_load_image_file_describes_image_with_vision_model(self, tmp_path):
        """When a vision model is present, the description is returned."""

        img_file = tmp_path / "cat.jpg"
        img_file.write_bytes(b"\xff\xd8\xff" + b"\x00" * 10)

        with patch('src.rag.loaders.ollama_client') as mock_client:
            mock_client.get_vision_model.return_value = 'llava'
            mock_client.describe_image.return_value = (True, "A photo of a cat.")
            success, content = Loader().load_image_file(str(img_file))

        assert success is True
        assert "cat.jpg" in content
        assert "A photo of a cat." in content


# ---------------------------------------------------------------------------
# Excel loading
# ---------------------------------------------------------------------------

class TestExcelFileLoading:
    """Tests for load_excel_file via openpyxl."""

    def test_load_excel_returns_sheet_content(self, tmp_path):
        """Happy path: single sheet with data is returned as pipe-delimited text."""
        import openpyxl

        path = tmp_path / "data.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Sales"
        ws.append(["Product", "Q1", "Q2"])
        ws.append(["Widget", 100, 200])
        wb.save(str(path))

        success, content = Loader().load_excel_file(str(path))

        assert success is True
        assert "Sales" in content
        assert "Product" in content
        assert "Widget" in content

    def test_load_excel_multiple_sheets(self, tmp_path):
        """Multiple sheets are all included in the output."""
        import openpyxl

        path = tmp_path / "multi.xlsx"
        wb = openpyxl.Workbook()
        ws1 = wb.active
        ws1.title = "Sheet1"
        ws1.append(["A", "B"])
        ws2 = wb.create_sheet("Sheet2")
        ws2.append(["X", "Y"])
        wb.save(str(path))

        success, content = Loader().load_excel_file(str(path))

        assert success is True
        assert "Sheet1" in content
        assert "Sheet2" in content

    def test_load_excel_empty_workbook_fails(self, tmp_path):
        """A workbook with no data returns failure."""
        import openpyxl

        path = tmp_path / "empty.xlsx"
        wb = openpyxl.Workbook()
        wb.active.title = "Empty"
        wb.save(str(path))

        success, content = Loader().load_excel_file(str(path))

        assert success is False
        assert "no extractable data" in content.lower()

    def test_load_excel_unavailable_returns_error(self, tmp_path):
        """When openpyxl is not installed the loader returns a clear error."""
        from unittest.mock import patch

        path = tmp_path / "x.xlsx"
        path.write_bytes(b"PK\x03\x04")  # not a real xlsx, but loader won't reach it

        with patch("src.rag.loaders.XLSX_AVAILABLE", False):
            success, error = Loader().load_excel_file(str(path))

        assert success is False
        assert "openpyxl" in error.lower()


@pytest.mark.unit
class TestPPTXLoading:
    """Real decks, built with python-pptx and read back through the loader.

    Every existing PPTX test mocked `_process_pptx_slide` out, so the function
    itself was never executed and a defect in it could not be seen: the title
    guard called `hasattr(shape, 'placeholder_format')`, whose getter raises
    ValueError on an ordinary shape — and hasattr swallows only AttributeError.
    Real decks lead with a plain textbox, so this raised on slide 1 and the
    broad `except Exception` turned it into "Error loading PPTX" for the whole
    file. Found 2026-08-31 by the DEL-2 corpus run: 5 of 5 real decks failed.
    """

    def _deck(self, tmp_path, with_title_placeholder: bool):
        from pptx import Presentation
        from pptx.util import Inches

        prs = Presentation()
        # Layout 6 is blank — no placeholders at all, which is what a deck built
        # from a corporate template looks like by the time it reaches us.
        layout = prs.slide_layouts[0 if with_title_placeholder else 6]
        slide = prs.slides.add_slide(layout)
        if with_title_placeholder:
            slide.shapes.title.text = "Quarterly Review"
        box = slide.shapes.add_textbox(Inches(1), Inches(3), Inches(4), Inches(1))
        box.text_frame.text = "Revenue grew by twelve percent"
        path = tmp_path / ("titled.pptx" if with_title_placeholder else "plain.pptx")
        prs.save(str(path))
        return path

    def test_a_deck_whose_shapes_are_not_placeholders_still_loads(self, tmp_path):

        success, slides = Loader().load_pptx_file(str(self._deck(tmp_path, False)))

        assert success is True
        assert len(slides) == 1
        assert "Revenue grew by twelve percent" in slides[0]["text"]

    def test_a_deck_with_no_title_placeholder_reports_no_title(self, tmp_path):

        _success, slides = Loader().load_pptx_file(str(self._deck(tmp_path, False)))

        assert slides[0]["title"] is None

    def test_the_title_placeholder_is_still_picked_up_when_there_is_one(self, tmp_path):
        # The over-correction guard: the fix must not stop finding real titles.

        _success, slides = Loader().load_pptx_file(str(self._deck(tmp_path, True)))

        assert slides[0]["title"] == "Quarterly Review"

    def test_slide_numbers_accumulate_across_a_multi_slide_deck(self, tmp_path):
        from pptx import Presentation
        from pptx.util import Inches

        prs = Presentation()
        for text in ("First slide body", "Second slide body"):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
            box.text_frame.text = text
        path = tmp_path / "two.pptx"
        prs.save(str(path))

        success, slides = Loader().load_pptx_file(str(path))

        assert success is True
        assert [s["slide_number"] for s in slides] == [1, 2]
        assert "First slide body" in slides[0]["text"]
        assert "Second slide body" in slides[1]["text"]

    def test_table_content_reaches_the_slide_text(self, tmp_path):
        """A slide whose substance is a table must not ingest as an empty title.

        Found by the same DEL-2 run: a table is a GraphicFrame, so the
        has_text_frame test skipped it. The deck still "loaded successfully"
        because its title shape produced text — the analysis was just gone.
        """
        from pptx import Presentation
        from pptx.util import Inches

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        table = slide.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(6), Inches(2)).table
        table.cell(0, 0).text = "Observation"
        table.cell(0, 1).text = "Conclusion"
        table.cell(1, 0).text = "Approver assigned after submission"
        table.cell(1, 1).text = "Management focus on eradicating this"
        path = tmp_path / "tabular.pptx"
        prs.save(str(path))

        success, slides = Loader().load_pptx_file(str(path))

        assert success is True
        assert "Approver assigned after submission" in slides[0]["text"]
        assert "Management focus on eradicating this" in slides[0]["text"]

    def test_a_table_row_keeps_its_cells_together(self, tmp_path):
        from pptx import Presentation
        from pptx.util import Inches

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        table = slide.shapes.add_table(1, 3, Inches(1), Inches(1), Inches(6), Inches(1)).table
        for col, value in enumerate(("Issue RFP", "December", "CIO decides")):
            table.cell(0, col).text = value
        path = tmp_path / "row.pptx"
        prs.save(str(path))

        _success, slides = Loader().load_pptx_file(str(path))

        assert "Issue RFP | December | CIO decides" in slides[0]["text"]
