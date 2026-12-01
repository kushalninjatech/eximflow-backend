"""PyInstaller entry point: the same command line as `python -m eximflow_tally_bridge`."""

from eximflow_tally_bridge.__main__ import main

raise SystemExit(main())
