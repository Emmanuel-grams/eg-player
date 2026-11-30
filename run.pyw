"""Launch EG Player without a console window (pythonw run.pyw [file])."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if "--scan-worker" in sys.argv[1:2]:  # the media browser's scanner process (egplayer/scanner.py)
    from egplayer.scanner import worker_main

    sys.exit(worker_main())

from egplayer.app import main  # noqa: E402

sys.exit(main())
