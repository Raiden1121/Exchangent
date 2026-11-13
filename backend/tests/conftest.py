import pytest


@pytest.fixture
def make_pdf():
    def create_pdf(page_count: int = 1) -> bytes:
        page_ids = list(range(3, page_count + 3))
        kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode(),
            *[
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>"
                for _ in page_ids
            ],
        ]
        pdf = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for object_id, body in enumerate(objects, start=1):
            offsets.append(len(pdf))
            pdf.extend(f"{object_id} 0 obj\n".encode())
            pdf.extend(body)
            pdf.extend(b"\nendobj\n")

        xref_offset = len(pdf)
        pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode())
        pdf.extend(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            pdf.extend(f"{offset:010d} 00000 n \n".encode())
        pdf.extend(
            (
                f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF\n"
            ).encode()
        )
        return bytes(pdf)

    return create_pdf
