YouTube Chat Overlay
====================

1. Nothing to install: the .bat installs Python by itself if it is missing.
2. Open config.json and change "channel_id" to YOUR YouTube handle, e.g. "@yourname".
3. Double-click "Start Chat Overlay.bat".
   The first time it downloads the libraries it needs (a few minutes).
4. In OBS add a Browser Source with URL:  http://localhost:8765
   (use http://localhost:8765/?sound=1 if OBS doesn't capture your desktop audio)

It waits until you go live and connects by itself.
Streaming UNLISTED? Auto-detect can't see unlisted streams; run this in a terminal in this folder instead:
   python chat_overlay.py --video YOUR_STREAM_LINK

Chat also shows on your screen (top right) over your game. Games in exclusive fullscreen
can hide it: use borderless windowed mode if you don't see it.
Add words to hide in blocklist.txt.
