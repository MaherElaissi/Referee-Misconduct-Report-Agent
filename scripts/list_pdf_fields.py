"""List the form fields of a fillable PDF (task T06).

Usage: python scripts/list_pdf_fields.py forms/asa_misconduct_2023.pdf
"""

import sys

from pypdf import PdfReader


def main(path: str) -> None:
    fields = PdfReader(path).get_fields() or {}
    print(f"{len(fields)} fields\n")
    print("| Name | Type | Value | Options / export values |")
    print("| --- | --- | --- | --- |")
    for name, f in fields.items():
        options = f.get("/_States_", "") or f.get("/Opt", "")
        print(f"| {name} | {f.get('/FT', '')} | {f.get('/V', '')} | {options} |")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python scripts/list_pdf_fields.py <form.pdf>")
    main(sys.argv[1])
