# OvisOCR3 on a DGX Spark (documents read on the GPU, beside the lane that serves)

ATH-MaaS's `OvisOCR3` (0.8B parameters, built on Qwen3.5, Apache-2.0) reads a page as Markdown: its text in reading order,
its tables, its formulas in LaTeX, each block placed on the page, and the values of fields named in advance. It is served by
SGLang 1.0.0 on the GPU, behind this repo's front (`ocr-server.py`) on a port of its own (30032) and on 127.0.0.1 alone,
answering Mistral's `/v1/ocr`; the proxy on :30001 relays it with the box's key, and the cockpit's OCR view reads documents
dropped in it. It is a lane beside the others: its Load stops nothing, and its share of the memory is fixed by its unit
([ocr-lane.md](../ocr-lane.md)).

## One command

```bash
./install.sh --with-ocr
```

It is installed by default and prepared at its first Load: the cockpit's Load pulls SGLang's image (@@OCR_PULL@@), fetches the
model (1.7 GB) and the PDF reader (4 MB), then enables the lane at boot and starts it, while whatever serves goes on serving.
`--no-ocr` leaves it out of the run that passes it. A 64 GB DGX Spark refuses it, as every lane never run on one.

## What the box measured

@@OCR_MEASURED@@

## What it is good at

Turning PDFs, scans and photos of documents into text an agent can read: reports, invoices, forms, articles with formulas and
tables. Its card says what it may get wrong: small, blurred or skewed text, dense layouts, complex formulas and long tables.

## In the repo

- [docs/ocr-lane.md](../ocr-lane.md), the lane's page: the OCR view, the requests, how a document's pages are drawn apart
- `install-ocr.sh`, its installer and its pins; `ocr-server.py`, `ocr_models.py` and `ocr_pages.py`, its front
