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

It is installed by default and prepared at its first Load: the cockpit's Load pulls SGLang's image (16.8 GB to download, 38.5 GB on the disk, nothing on a box that has the 27B lane's image, the same digest), fetches the
model (1.7 GB) and the PDF reader (4 MB), then enables the lane at boot and starts it, while whatever serves goes on serving.
`--no-ocr` leaves it out of the run that passes it. A 64 GB DGX Spark refuses it, as every lane never run on one.

## What the box measured

On the reference box on 2026-12-02, beside the 27B with its unit's own flags (1M window, nothing else running): 10.7 GiB once ready (11.3 alone) and 12.4 GiB at its peak, eight pages read at once, while the box kept 9.9 GiB available at its lowest; ready in 150 s beside the 27B and 77 s alone; 0.42 pages a second eight at a time beside the 27B, a stream of the 27B decoding at about half its speed while it read (4.3 pieces a second, 9.4 before); a 27B loaded after the lane got a KV pool of 746,927 tokens instead of 892,045. Alone on the bench of 40 pages (30 clean, 10 degraded scans), the GPU clock capped at 2,000 MHz: 0.13, 0.67 and 1.10 pages a second at 1, 8 and 32 pages at a time, a character error rate of 0.0001 on clean text and 0.0002 on scans, every number and every table cell exact, formulas at 0.9535 ([the lane's page](../ocr-lane.md) has the table beside the 27B).

## What it is good at

Turning PDFs, scans and photos of documents into text an agent can read: reports, invoices, forms, articles with formulas and
tables. Its card says what it may get wrong: small, blurred or skewed text, dense layouts, complex formulas and long tables.

## In the repo

- [docs/ocr-lane.md](../ocr-lane.md), the lane's page: the OCR view, the requests, how a document's pages are drawn apart
- `install-ocr.sh`, its installer and its pins; `ocr-server.py`, `ocr_models.py` and `ocr_pages.py`, its front
