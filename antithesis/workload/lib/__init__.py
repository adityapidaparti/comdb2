"""Comdb2 workload library shipped to /opt/antithesis/catalog/.

This package holds the helpers shared between the bank and register parallel
drivers. Each test command (`first_*`, `parallel_driver_*`, `eventually_*`) is
a thin script that imports from here and calls into the antithesis SDK.

Antithesis catalog discovery walks this directory at run time to register
every assertion message — the call sites must be reachable from a `.py` file
under /opt/antithesis/catalog/. The symlink set up in the Dockerfile
(`/opt/antithesis/catalog -> /opt/bb/python/comdb2_workload`) puts both this
package's `.py` files and the test command scripts in the catalog tree.
"""

__version__ = "0.1.0"
