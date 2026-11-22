"""Stage-run state machine (the brief, Part 5):

    PENDING -> RUNNING -> VALIDATING -> PASSED -> WAITING_FOR_USER -> APPROVED
    RUNNING / VALIDATING -> FAILED -> RETRY_REQUIRED
    PENDING -> BLOCKED
    WAITING_FOR_USER -> REJECTED

A run is never marked done because a request was submitted: RUNNING lasts until the provider's output exists, and only measured
validation moves it on. RETRY_REQUIRED, APPROVED and REJECTED are final; a retry is a new run that points at the old one. A run
that only reports on its input (Inspect) makes nothing to approve and ends at PASSED.
"""

PENDING, RUNNING, VALIDATING, PASSED = "PENDING", "RUNNING", "VALIDATING", "PASSED"
WAITING, APPROVED, REJECTED = "WAITING_FOR_USER", "APPROVED", "REJECTED"
FAILED, RETRY, BLOCKED = "FAILED", "RETRY_REQUIRED", "BLOCKED"

ALLOWED = {
    PENDING: {RUNNING, BLOCKED},
    RUNNING: {VALIDATING, FAILED},
    VALIDATING: {PASSED, FAILED},
    PASSED: {WAITING},
    WAITING: {APPROVED, REJECTED},
    FAILED: {RETRY},
    BLOCKED: set(), RETRY: set(), APPROVED: set(), REJECTED: set(),
}
FINAL = {BLOCKED, RETRY, APPROVED, REJECTED}
ACTIVE = {PENDING, RUNNING, VALIDATING}
LABELS = {PENDING: "Ready", RUNNING: "Running", VALIDATING: "Validating", PASSED: "Passed", WAITING: "Waiting for approval",
          APPROVED: "Approved", REJECTED: "Rejected", FAILED: "Failed", RETRY: "Failed, retry required", BLOCKED: "Blocked"}


class TransitionError(ValueError):
    pass


def check(current: str, new: str):
    if new not in ALLOWED.get(current, set()):
        raise TransitionError(f"a stage run cannot go from {current} to {new}")
