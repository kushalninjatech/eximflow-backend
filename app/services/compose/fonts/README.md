# Vendored fonts for generated documents

Arabic documents (`doc.lang == "ar"`) embed these fonts as base64 `@font-face` data URIs so the
PDF renders the same on every machine (ticket #141). The renderer's fetcher allows only
`data:font/ttf;base64,` and `data:font/woff2;base64,` fonts, never a file or network URL.
English documents carry none of them.

| File | Family | Version | Source |
|---|---|---|---|
| `NotoNaskhArabic-Regular.ttf`, `NotoNaskhArabic-Bold.ttf` | Noto Naskh Arabic | 2.021 | https://github.com/notofonts/notofonts.github.io/tree/main/fonts/NotoNaskhArabic/hinted/ttf (fetched 2026-12-03; upstream https://github.com/notofonts/arabic) |
| `NotoSans-Regular.ttf`, `NotoSans-Bold.ttf` | Noto Sans (Latin subset) | 2.015 | https://github.com/notofonts/notofonts.github.io/tree/main/fonts/NotoSans/hinted/ttf (fetched 2026-12-03; upstream https://github.com/notofonts/latin-greek-cyrillic) |

Licence: SIL Open Font License 1.1 for all four; the licence texts are `OFL-NotoNaskhArabic.txt`
and `OFL-NotoSans.txt` (copied from the upstream repositories). The OFL allows bundling and
embedding in documents; neither copyright notice declares a Reserved Font Name.

Noto Sans is subset to Basic Latin, Latin-1, Latin Extended-A/B, general punctuation, currency
signs and a few arrows (`pyftsubset --unicodes=U+0020-024F,U+2000-206F,U+20A0-20CF,U+2190-2193,
U+2212,U+2022,U+2026 --layout-features='*'`) so the four fonts inline to about 1 MB instead of
2.4 MB (the compose renderer caps a document's HTML at 2,000,000 characters). Font names and
tables are otherwise unchanged. Noto Naskh Arabic is unmodified. Greek, Cyrillic, Chinese, Thai
fonts are a follow-up.
