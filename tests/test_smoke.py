"""Проверка, что окружение собрано: пакет импортируется, зависимости на месте."""

from importlib.metadata import version

import btf


def test_version() -> None:
    assert btf.__version__


def test_dependencies_importable() -> None:
    import docx  # python-docx
    import ebooklib  # epub
    import jsonschema
    import lxml.etree
    import pydantic
    import pymupdf  # импортируем не устаревший fitz

    assert pydantic.VERSION.startswith("2.")
    assert version("jsonschema")
    assert jsonschema.Draft202012Validator is not None
    assert pymupdf.__doc__ is not None
    assert docx.__name__ == "docx"
    assert ebooklib.VERSION
    assert lxml.etree.LXML_VERSION
