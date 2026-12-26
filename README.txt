YouTube Chat Overlay
====================

Double-click "Start Chat Overlay.bat". That's it.

- First run installs Python (if missing) and the libraries it needs. Takes a few minutes, once.
- It finds the live stream on the channel in config.json (channel_id) by itself.
  Not live yet? It waits and connects as soon as the stream starts.
- It updates itself: on start, and every 2 minutes while running.
  "CHAT OVERLAY UPDATING" shows in chat, then it reopens with the new version.

OBS: add a Browser Source with URL  http://localhost:8765
     (use http://localhost:8765/?sound=1 if OBS doesn't capture your desktop audio)

On your screen the chat shows top right over your game. If a game is in exclusive
Fullscreen it can hide it: set the game to Borderless.

Unlisted streams can't be found automatically. For those, run in a terminal here:
   python chat_overlay.py --video YOUR_STREAM_LINK

Add words to hide in blocklist.txt.
