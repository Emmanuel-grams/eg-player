# Written by tools/release_key.py new: the public halves of Lyrelight's release keys (safe to share; see signing.py).
# Lyrelight installs an update only when one of these signed it. Never change them by hand.
KEYS: dict[str, str] = {
    "main": "aD/Qfh3645R5enXPZ6PYC3zl1SF/yel0K5KEDdr/klKnh6ZMl//4KmPnvles+aWbOch1GnAk0z/PsPunI0BFxw==",
    "emergency": "sBsMcBaKSVLCpv8Wl7FeQr2sBSzG7QBt87H6S958zBFYnY9rjVCIQq1uznLYlUHQO4V/ihsUqvQrWGMjWEfdkg==",
}
