"""Stage 10: Spotter in the loop with Sofar's stack (system test). Not written yet.

Needs a Bristlemouth stack on the Pi (bm_core supports lwIP + FreeRTOS only; open question with Nick).
At minimum the node publishes data that reaches the Spotter; at best stage 9's camera flow runs over
the real bus.
"""

from ..runner import StageSkip

ID = "10"
NAME = "Spotter in the loop (system test)"


def run(ctx):
    raise StageSkip("not written yet: waits on a Linux Bristlemouth stack")
