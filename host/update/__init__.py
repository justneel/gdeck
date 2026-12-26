"""Updating gDeck from its GitHub releases (docs/releases.md). Standard library only, no GTK.

    releases.py   what a release looks like, and fetching one: the manifest and the package
    install.py    the files on disk: check and unpack a package, swap it in, go back
    updater.py    what Setup > Updates uses: check, download, install, go back, first-start result

An installed gDeck is one folder (GDECK below) that holds ui/, comm/ and host/. An update replaces
those three and nothing else next to them. Its own files are in GDECK/.update/ (install.py).
"""
