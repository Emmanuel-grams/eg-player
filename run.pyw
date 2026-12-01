"""Launch Lyrelight without a console window (pythonw run.pyw [file])."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if "--scan-worker" in sys.argv[1:2]:  # the media browser's scanner process (egplayer/scanner.py)
    from egplayer.scanner import worker_main

    sys.exit(worker_main())

if "--music-scan" in sys.argv[1:2]:  # the music library's (egplayer/music/scan.py)
    from egplayer.music.scan import worker_main

    sys.exit(worker_main())

if "--disc-check" in sys.argv[1:2] and len(sys.argv) == 4:  # tries a disc in a process of its own (egplayer/discs.py)
    from egplayer.discs import check_main

    sys.exit(check_main(sys.argv[2], sys.argv[3]))

from egplayer.app import main  # noqa: E402

sys.exit(main())
