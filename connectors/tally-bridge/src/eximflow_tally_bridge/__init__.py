"""EximFlow Tally bridge.

Runs on the Windows machine where Tally Prime runs. It pulls sync jobs from EximFlow over HTTPS
with a per-workspace bridge key, turns each job item into Tally's XML, posts it to Tally's local
XML/HTTP server (port 9000 by default) and reports what Tally answered. It keeps nothing but a small
local job log (item ids and outcomes), so a job is never posted to Tally twice.
"""

__version__ = "0.1.0"
