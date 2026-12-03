# Vendored fonts for generated documents

Arabic documents (`doc.lang == "ar"`) embed these fonts as base64 `@font-face` data URIs so the
PDF renders the same on every machine (ticket #141). The renderer's fetcher allows only
`data:font/ttf;base64,` and `data:font/woff2;base64,` fonts, never a file or network URL.
English documents carry none of them.

| File | Family | Version | Source |
|---|---|---|---|
| `Amiri-Regular.woff2`, `Amiri-Bold.woff2` | Amiri | 1.003 | https://github.com/aliftype/amiri/releases/tag/1.003 (`Amiri-1.003.zip`, fetched 2026-12-03) |
| `NotoSans-Regular.woff2`, `NotoSans-Bold.woff2` | Noto Sans (Latin subset) | 2.015 | https://github.com/notofonts/notofonts.github.io/tree/main/fonts/NotoSans/hinted/ttf (fetched 2026-12-03; upstream https://github.com/notofonts/latin-greek-cyrillic) |

Licence: SIL Open Font License 1.1 for all four; the licence texts are `OFL-Amiri.txt` and
`OFL-NotoSans.txt` (copied from the upstream releases). The OFL allows bundling and embedding in
documents. Neither font declares a Reserved Font Name that the subsetting would breach.

Why Amiri and not Noto Naskh Arabic: with the Noto Naskh Arabic and Noto Sans Arabic builds (hinted
and unhinted, 2.021) WeasyPrint 70 writes a PDF whose text cannot be read back (pypdfium2 returns
control characters instead of the letters), so Arabic invoices could not be searched, copied or
checked. Amiri extracts exactly. Do not swap the font without running
`tests/integration/compose/test_arabic_render.py`.

Subsetting (fontTools `pyftsubset`, layout features kept, names kept, then `--flavor=woff2`):
- Amiri: `--unicodes=U+0020,U+00A0,U+0600-06FF,U+200C-200F,U+FB50-FDFF,U+FE70-FEFF --no-hinting
  --desubroutinize` (Arabic, its presentation forms and the space). Latin letters, digits and ASCII
  punctuation come from Noto Sans, so a code like INV-26-0042 stays in one font.
- Noto Sans: Basic Latin, Latin-1, Latin Extended-A/B, general punctuation, currency signs and a few
  arrows (`--unicodes=U+0020-024F,U+2000-206F,U+20A0-20CF,U+2190-2193,U+2212,U+2022,U+2026`).

The four files inline to about 0.4 million characters, so an Arabic document with a logo and a
letterhead image (up to 512 KiB each) stays under the compose renderer's 2,000,000-character cap.
Greek, Cyrillic, Chinese and Thai fonts are a follow-up.
