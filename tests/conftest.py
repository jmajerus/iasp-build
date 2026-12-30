"""Keep the suite off the network: builds use the built-in rules unless a test serves an answer."""

import os

os.environ["PROVENANCE_BASE"] = "off"
