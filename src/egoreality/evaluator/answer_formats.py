"""Fixed answer shapes whose cached judgments omit the format digest.

Keep these shapes stable so saved judgments remain replayable. Other shapes
include their format digest, so a changed answer schema triggers a new judgment.
"""

ANSWER_FORMATS_BEFORE_KEYING = frozenset(
    {
        "1ac510648d10cfe0",
        "4a4a0a24dda2c480",
        "acc9a17363870f73",
        "d532e3c1b5a74aca",
    }
)
