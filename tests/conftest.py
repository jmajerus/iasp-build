"""Keep the suite off the network: builds use the saved match table unless a test serves one."""

import os

os.environ["PROVENANCE_BASE"] = "off"
