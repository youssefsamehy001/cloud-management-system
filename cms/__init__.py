"""Cloud Management System.

A management layer over QEMU (virtual machines) and Docker (images and
containers). The package is split into:

- ``runner``          : executes external commands and keeps a command history
- ``validators``      : input validation shared by the web UI, CLI and tests
- ``vm_manager``      : QEMU virtual machine operations
- ``docker_manager``  : Docker operations (Dockerfiles, images, containers, Hub)
"""

__version__ = "1.0.0"
