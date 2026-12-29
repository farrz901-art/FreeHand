"""Recompute energy and coincident peak from supplied duty-bin evidence in SI units."""

from __future__ import annotations

import json
import math
import sys


def nonnegative(value, name):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0):
        raise ValueError(f"{name} must be a finite nonnegative number")
    return value


def check_value(actual, expected, tolerance, unit):
    expected = nonnegative(expected, "Reported value")
    tolerance = nonnegative(tolerance, "Absolute tolerance")
    delta = actual - expected
    return {"recomputed": actual, "reported": expected, "difference": delta,
            "absolute_tolerance": tolerance, "unit": unit, "consistent": abs(delta) <= tolerance}


def verify_energy(witness):
    hours = witness["hours"]
    components = witness["components_kw"]
    reported = witness["reported_kwh"]
    if not isinstance(hours, list) or not 1 <= len(hours) <= 100_000:
        raise ValueError("Expected 1 to 100000 duty-bin durations")
    if not isinstance(components, dict) or not 1 <= len(components) <= 32 or "total" in components:
        raise ValueError("Expected 1 to 32 named power series without a reserved total series")
    if not isinstance(reported, dict) or reported.keys() != components.keys() | {"total"}:
        raise ValueError("Reported energy must cover each component and total")
    duration = [nonnegative(value, "Duration in hours") for value in hours]
    total_hours = math.fsum(duration)
    if total_hours <= 0:
        raise ValueError("At least one duty bin must have a positive duration")
    for name, series in components.items():
        if not isinstance(series, list) or len(series) != len(duration):
            raise ValueError(f"Power series {name} must align with every duty bin")
        for value in series:
            nonnegative(value, f"Power in kW for {name}")
    energies = {name: math.fsum(h * power for h, power in zip(duration, series, strict=True))
                for name, series in components.items()}
    energies["total"] = math.fsum(energies.values())
    peak = max(math.fsum(powers) for hours_in_bin, *powers in zip(duration, *components.values(), strict=True)
               if hours_in_bin > 0)
    if not all(math.isfinite(value) for value in (total_hours, peak, *energies.values())):
        raise ValueError("Duty-bin integration exceeds numeric limits")
    tolerances = witness["absolute_tolerance"]
    checks = {"hours": check_value(total_hours, witness["expected_hours"], tolerances["hours"], "h"),
              "coincident_peak": check_value(peak, witness["reported_peak_kw"], tolerances["kw"], "kW")}
    checks.update({f"energy_{name}": check_value(value, reported[name], tolerances["kwh"], "kWh")
                   for name, value in energies.items()})
    if "water_used" in witness or "water_limit" in witness:
        used,limit=witness["water_used"],witness["water_limit"]
        for n in (used,limit):nonnegative(n,"water")
        checks["allocation"]={"margin":limit-used,"consistent":used<=limit,"units":"same supplied basis"}
    return {"scope": "power-duration-consistency", "bins": len(duration), "checks": checks,
            "status": "consistent" if all(check["consistent"] for check in checks.values()) else "inconsistent",
            "equipment_feasibility": "unknown"}


def main():
    try:
        print(json.dumps(verify_energy(json.load(sys.stdin)), ensure_ascii=False, allow_nan=False))
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        print(json.dumps({"scope": "power-duration-consistency", "status": "invalid_evidence", "reason": str(exc)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
