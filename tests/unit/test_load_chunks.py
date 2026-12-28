"""Every supported type goes from a real file to chunks, and a refusal says why."""

from collections.abc import Callable
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

import pytest

from src import config
from src.rag.doc_type import CannotIngest, DocType, load_chunks

pytestmark = [pytest.mark.unit, pytest.mark.rag]

_TEXT = "The notice period is ninety days."


def _pdf(path: Path) -> None:
    from reportlab.pdfgen import canvas

    pdf = canvas.Canvas(str(path))
    pdf.drawString(72, 720, _TEXT)
    pdf.save()


def _docx(path: Path) -> None:
    from docx import Document

    document = Document()
    document.add_paragraph(_TEXT)
    document.save(str(path))


def _pptx(path: Path) -> None:
    from pptx import Presentation

    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = _TEXT
    deck.save(str(path))


def _xlsx(path: Path) -> None:
    from openpyxl import Workbook

    book = Workbook()
    book.active.append([_TEXT])
    book.save(str(path))


def _eml(path: Path) -> None:
    mail = EmailMessage()
    mail["Subject"], mail["From"] = "Contract", "a@example.com"
    mail.set_content(_TEXT)
    path.write_bytes(bytes(mail))


def _text(content: str) -> Callable[[Path], None]:
    return lambda path: path.write_text(content, encoding="utf-8")  # type: ignore[return-value]


# has_text: whether the type has one text, which the language and the preview are read from.
@pytest.mark.parametrize(("extension", "write", "doc_type", "version", "has_text"), [
    (".pdf", _pdf, DocType.PDF, "pdf-v1", False),
    (".docx", _docx, DocType.DOCX, "docx-v1", True),
    (".txt", _text(_TEXT), DocType.TXT, "text-v1", True),
    (".MD", _text(_TEXT), DocType.MD, "text-v1", True),
    (".pptx", _pptx, DocType.PPTX, "pptx-v1", False),
    (".xlsx", _xlsx, DocType.EXCEL, "excel-v1", True),
    (".eml", _eml, DocType.EMAIL, "email-v1", True),
    (".py", _text(f'def f():\n    """{_TEXT}"""\n'), DocType.CODE_PYTHON, "code-py-v1", True),
    (".js", _text(f"function f() {{ return '{_TEXT}'; }}\n"), DocType.CODE_JS, "code-js-v1", True),
    (".ts", _text(f"function f() {{ return '{_TEXT}'; }}\n"), DocType.CODE_TS, "code-ts-v1", True),
])
def test_a_document_of_each_type_becomes_chunks(tmp_path, extension, write, doc_type, version, has_text):
    path = tmp_path / f"contract{extension}"
    write(path)

    document = load_chunks(str(path))

    assert (document.doc_type, document.chunker_version) == (doc_type, version)
    assert [_TEXT in c["text"] for c in document.chunks].count(True) == 1
    assert (_TEXT in document.text) if has_text else (document.text is None)


def test_an_image_is_chunked_as_the_description_the_vision_model_gives(tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(b"image")
    with patch("src.rag.loaders.ollama_client") as client:
        client.get_vision_model.return_value = "llava"
        client.describe_image.return_value = (True, _TEXT)
        document = load_chunks(str(path))

    assert (document.doc_type, document.chunker_version) == (DocType.IMAGE, "image-v1")
    assert _TEXT in document.chunks[0]["text"]


def test_no_type_the_application_accepts_is_without_a_recipe(tmp_path):
    refused = []
    for extension in config.SUPPORTED_EXTENSIONS:
        try:
            load_chunks(str(tmp_path / f"missing{extension}"))
        except CannotIngest as e:
            refused += [extension] if "Unsupported" in str(e) else []
    assert refused == []


@pytest.mark.parametrize(("name", "content", "reason"), [
    ("notes.exe", _TEXT, "Unsupported file type: .exe"),
    ("notes.txt", " 123456789 ", "Document notes.txt has insufficient content (11 chars)"),
    ("empty.py", "", "No chunks generated from empty.py"),
])
def test_a_refusal_says_why(tmp_path, name, content, reason):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    with pytest.raises(CannotIngest) as refusal:
        load_chunks(str(path))
    assert str(refusal.value) == reason


def test_ten_characters_are_enough(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("1234567890", encoding="utf-8")
    assert [c["text"] for c in load_chunks(str(path)).chunks] == ["1234567890"]


@pytest.mark.parametrize("name", ["missing.pdf", "missing.docx"])
def test_a_missing_file_is_named(name):
    with pytest.raises(CannotIngest, match=f"Failed to load {name}: .*{name}"):
        load_chunks(name)


def test_a_pdf_without_text_is_refused(tmp_path):
    from reportlab.pdfgen import canvas

    path = tmp_path / "blank.pdf"
    pdf = canvas.Canvas(str(path))
    pdf.showPage()
    pdf.save()
    with pytest.raises(CannotIngest, match="No pages with text extracted from PDF"):
        load_chunks(str(path))


def test_progress_names_both_steps(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text(_TEXT, encoding="utf-8")
    steps: list[str] = []
    load_chunks(str(path), steps.append)
    assert steps == ["Loading notes.txt...", "Chunking notes.txt..."]
