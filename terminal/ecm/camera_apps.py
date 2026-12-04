"""Select one camera application family; never rediscover it via PATH."""

# Preserve the inventory's established family/location preference. Prefer a
# complete same-directory pair over a leftover single application.
PAIRS = tuple({"hello": directory + family + "-hello",
               "still": directory + family + "-still"}
              for family in ("libcamera", "rpicam")
              for directory in ("/usr/local/bin/", "/usr/bin/"))


def select_applications(exists):
    available = [{role: path if exists(path) else None for role, path in pair.items()}
                 for pair in PAIRS]
    return next((pair for pair in available if all(pair.values())),
                next((pair for pair in available if any(pair.values())),
                     {"hello": None, "still": None}))


def reported_applications(snapshot):
    """Reuse the scanned absolute paths, including a usable partial pair."""
    selected = snapshot.get("actual", {}).get("applications", {})
    if not isinstance(selected, dict):
        raise RuntimeError("Invalid camera application selection in environment report")
    result = {role: selected.get(role) for role in ("hello", "still")}
    if not any(all(result[role] in (None, pair[role]) for role in result) for pair in PAIRS):
        raise RuntimeError("Camera applications in environment report are not one pair")
    return result
