"""Document drafting ("Document drafting"): pure building blocks of the compose service.

`formatting` prints master-data values one canonical way; `context` builds the typed data context
from a master-data snapshot; `rendering` runs Jinja2 in a sandbox; `agreement` reads the shared
fields back from the rendered HTML and compares them with master data; `matrix` turns both into the
field matrix the document check runs on; `exports` writes DOCX/XLSX. None of them does I/O.
"""
