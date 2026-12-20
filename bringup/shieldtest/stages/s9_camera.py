"""Stage 9: camera node (system test on 2-3 boards). Not written yet.

Plan: the topside (NS-REF + its Pi, driven from the Pi 5) sends a command over the T1L link, the node
takes a still with rpicam-still and returns it (size, time, checksum), then streams H.264 with rpicam-vid
(720p30 ~2 Mbit/s, then 1080p30 ~5 Mbit/s) for 5 minutes; the topside logs frames, gaps and latency.
"""

from ..runner import StageSkip

ID = "9"
NAME = "Camera node (system test)"


def run(ctx):
    raise StageSkip("not written yet: system test, after stages 0-8 pass on the first boards")
