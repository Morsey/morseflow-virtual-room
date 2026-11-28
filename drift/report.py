"""Compares a scan with what was recorded as supported, and describes it."""

LISTS = (
    ("settings", "Config settings and keys"),
    ("commands", "cmd/ topics"),
    ("events", "Event types"),
    ("modes", "Port mode values"),
    ("imports", "Imports"),
    ("folders", "Firmware folders"),
)
MAPS = (("boards", "Board configs"), ("files", "Firmware files (check behaviour)"))


def compare(supported, found, uncovered, problems):
    """[(heading, [lines])], empty if nothing has drifted."""
    sections = []
    if problems:
        sections.append(("Files that could not be read", list(problems)))
    if uncovered:
        sections.append(("Not covered by the fakes", list(uncovered)))
    for key, heading in LISTS:
        before, now = set(supported.get(key, [])), set(found[key])
        lines = ["new: {}".format(x) for x in sorted(now - before)]
        lines += ["removed: {}".format(x) for x in sorted(before - now)]
        if lines:
            sections.append((heading, lines))
    for key, heading in MAPS:
        before, now = supported.get(key, {}), found[key]
        lines = ["new: {}".format(x) for x in sorted(set(now) - set(before))]
        lines += ["removed: {}".format(x) for x in sorted(set(before) - set(now))]
        lines += ["changed: {}".format(x) for x in sorted(set(now) & set(before))
                  if now[x] != before[x]]
        if lines:
            sections.append((heading, lines))
    return sections


def describe(supported, found, sections):
    short = lambda commit: (commit or "unknown")[:7]
    text = ["Supported firmware: {}   Now: {}".format(
        short(supported.get("commit")), short(found["commit"]))]
    if not sections:
        return "\n".join(text + ["No drift: nothing the virtual room depends on "
                                 "has changed."])
    for heading, lines in sections:
        text += ["", heading] + ["  " + line for line in lines]
    return "\n".join(text + [
        "",
        "Drift found. Paste this report to Claude to update the virtual room.",
        "When that is done and tested, record it: python -m drift --accept",
    ])
