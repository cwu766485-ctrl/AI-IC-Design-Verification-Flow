"""Group repeated records by diagnostic origin and type."""
def signature(event):
    kind = event["event_type"]
    tag = event["tag"]
    # Tagged records share an originating checker. Untagged failures retain
    # distinct messages so unrelated failures at the same location survive.
    identity = tag or (event["message"] if kind in {"FAILURE", "SCOREBOARD_MISMATCH",
                                                    "ASSERTION_FAILURE", "WARNING"} else "")
    return (kind, event["severity"], event["source"], event["line"], identity)
