"""Fail-closed identity and read-cycle checks shared by hardware paths."""
from collections import Counter
import logging

log = logging.getLogger(__name__)


class HardwareFault(RuntimeError):
    pass


def require_serial(actual, expected):
    if not isinstance(expected, str) or not expected.strip() or actual != expected:
        raise HardwareFault(f"Camera serial mismatch: expected {expected!r}, observed {actual!r}")


def bind_cameras(devices, count, configured=()):
    """Bind slots to unique physical serials; never silently reduce camera count."""
    devices = list(devices)
    if count < 1 or len(devices) < count:
        raise HardwareFault(f"Required {count} cameras; detected {len(devices)}")
    serials = [d.serial for d in devices]
    if any(not isinstance(s, str) or not s.strip() for s in serials) or len(set(serials)) != len(serials):
        raise HardwareFault("Camera discovery returned missing or duplicate serials")
    if configured:
        if len(configured) != count or len(set(configured)) != count:
            raise HardwareFault("Configured camera serial count or uniqueness is invalid")
        by_serial = {d.serial: d for d in devices}
        if any(s not in by_serial for s in configured):
            raise HardwareFault("A configured camera serial is missing")
        return [by_serial[s] for s in configured]
    return devices[:count]


def validated_values(tags, responses):
    """Accept exactly one successful, non-null response per requested tag."""
    tags = list(tags)
    if not tags or any(not isinstance(t, str) or not t.strip() for t in tags) or len(set(tags)) != len(tags):
        raise HardwareFault("PLC requested tags must be nonempty and unique")
    if not isinstance(responses, (list, tuple)):
        responses = [responses]
    names = [getattr(r, 'TagName', None) for r in responses]
    if Counter(names) != Counter(tags):
        raise HardwareFault("PLC batch has missing, duplicate or unexpected tags")
    values = {}
    for response in responses:
        if getattr(response, 'Status', None) != 'Success' or getattr(response, 'Value', None) is None:
            raise HardwareFault(f"PLC tag {response.TagName} failed or returned no value")
        values[response.TagName] = response.Value
    return values


def reconnect_manual(connect, cancelled, wait, attempts=3):
    """Bounded retries only inside an operator-requested connection action.

    Never starts capture or reading; cancellation is checked before each attempt.
    """
    for i in range(attempts):
        if cancelled():
            return False
        if connect():
            return not cancelled()
        if i + 1 < attempts:
            log.warning("Hardware reconnect attempt %d failed", i + 1)
            if wait(min(2 ** i, 4)):
                return False
    return False
