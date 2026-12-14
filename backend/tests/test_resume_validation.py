import io
import unittest
from pypdf import PdfWriter
from fastapi import HTTPException

def validate_pdf_structure(pdf_bytes: bytes, max_pages: int = 10):
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
    if len(pdf_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Resume PDF exceeds maximum size of 5MB.")
    if not pdf_bytes.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")
    
    import sys, resource
    if sys.platform != "win32":
        try:
            resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
        except (ValueError, OSError):
            pass

    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        if reader.is_encrypted:
            raise HTTPException(status_code=400, detail="Encrypted PDF files are not accepted.")
        page_count = len(reader.pages)
        if page_count > max_pages:
            raise HTTPException(status_code=400, detail=f"PDF contains {page_count} pages, exceeding the limit of {max_pages}.")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"PDF validation failed: {e}")
    return True

def create_sample_pdf(page_count: int = 1, password: str | None = None) -> bytes:
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=72, height=72)
    if password:
        writer.encrypt(password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()

class TestResumeValidation(unittest.TestCase):
    def test_valid_pdf(self):
        pdf = create_sample_pdf(page_count=2)
        self.assertTrue(validate_pdf_structure(pdf))

    def test_empty_file(self):
        with self.assertRaises(HTTPException) as ctx:
            validate_pdf_structure(b"")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("empty", ctx.exception.detail.lower())

    def test_invalid_magic_bytes(self):
        with self.assertRaises(HTTPException) as ctx:
            validate_pdf_structure(b"NOT_A_PDF_CONTENT")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("not a valid pdf", ctx.exception.detail.lower())

    def test_oversized_pdf(self):
        oversized = b"%PDF-" + b"0" * (5 * 1024 * 1024 + 1)
        with self.assertRaises(HTTPException) as ctx:
            validate_pdf_structure(oversized)
        self.assertEqual(ctx.exception.status_code, 413)

    def test_encrypted_pdf(self):
        pdf = create_sample_pdf(page_count=1, password="secret_password")
        with self.assertRaises(HTTPException) as ctx:
            validate_pdf_structure(pdf)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("encrypted", ctx.exception.detail.lower())

    def test_page_bomb_exceeds_10_pages(self):
        pdf = create_sample_pdf(page_count=25)
        with self.assertRaises(HTTPException) as ctx:
            validate_pdf_structure(pdf, max_pages=10)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("exceeding the limit of 10", ctx.exception.detail.lower())

if __name__ == "__main__":
    unittest.main()
