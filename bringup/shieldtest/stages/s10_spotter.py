"""Stage 10: Spotter in the loop with Sofar's stack (system test). Not written yet.

Will run the Bristlemouth stack from bm/ (Sofar's bm_sbc over the ADIN netdevs) on the DUT.
At minimum the node publishes data that reaches the Spotter; at best stage 9's camera flow runs over
the real bus.
"""

from ..runner import StageSkip

ID = "10"
NAME = "Spotter in the loop (system test)"


def run(ctx):
    raise StageSkip("not written yet: will use bm/ (bm_sbc over the ADIN netdevs)")
