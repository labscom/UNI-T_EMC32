"""Interactive LAN/VISA level-unit demonstration for a UNI-T UTG2062X.

The program uses the Windows VISA runtime directly (visa32.dll); no third-party
Python packages are required. It supports 50 ohm and high-resistance CH1 loads.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import POINTER, byref, c_char_p, c_uint32
from dataclasses import dataclass
from math import log10, sqrt
from pathlib import Path
import sys


DEFAULT_RESOURCE = "TCPIP0::192.168.32.219::inst0::INSTR"
VI_ATTR_TMO_VALUE = 0x3FFF001A
VI_NULL = 0


class VisaError(RuntimeError):
    """An error returned by the VISA runtime."""


class VisaSession:
    """Minimal wrapper around the Windows VISA C API."""

    def __init__(self, resource: str, timeout_ms: int = 5_000) -> None:
        if sys.platform != "win32":
            raise RuntimeError("This program requires Windows VISA (visa32.dll).")

        try:
            self._visa = ctypes.WinDLL("visa32.dll")
        except OSError as error:
            raise RuntimeError(
                "VISA was not found. Install NI-VISA or another Windows VISA implementation."
            ) from error

        self._configure_functions()
        self.resource_manager = c_uint32()
        self.session = c_uint32()
        self._check(self._visa.viOpenDefaultRM(byref(self.resource_manager)), "viOpenDefaultRM")
        try:
            self._check(
                self._visa.viOpen(
                    self.resource_manager,
                    resource.encode("ascii"),
                    VI_NULL,
                    timeout_ms,
                    byref(self.session),
                ),
                f"viOpen({resource})",
            )
            self._check(
                self._visa.viSetAttribute(self.session, VI_ATTR_TMO_VALUE, timeout_ms),
                "viSetAttribute(timeout)",
            )
        except Exception:
            self.close()
            raise

    def _configure_functions(self) -> None:
        self._visa.viOpenDefaultRM.argtypes = [POINTER(c_uint32)]
        self._visa.viOpenDefaultRM.restype = ctypes.c_int32
        self._visa.viOpen.argtypes = [c_uint32, c_char_p, c_uint32, c_uint32, POINTER(c_uint32)]
        self._visa.viOpen.restype = ctypes.c_int32
        self._visa.viSetAttribute.argtypes = [c_uint32, c_uint32, c_uint32]
        self._visa.viSetAttribute.restype = ctypes.c_int32
        self._visa.viWrite.argtypes = [c_uint32, c_char_p, c_uint32, POINTER(c_uint32)]
        self._visa.viWrite.restype = ctypes.c_int32
        self._visa.viRead.argtypes = [c_uint32, c_char_p, c_uint32, POINTER(c_uint32)]
        self._visa.viRead.restype = ctypes.c_int32
        self._visa.viClose.argtypes = [c_uint32]
        self._visa.viClose.restype = ctypes.c_int32

    @staticmethod
    def _check(status: int, operation: str) -> None:
        if status < 0:
            raise VisaError(f"{operation} failed (VISA status {status}).")

    def write(self, command: str) -> None:
        message = (command + "\n").encode("ascii")
        written = c_uint32()
        self._check(
            self._visa.viWrite(self.session, message, len(message), byref(written)),
            f"write {command!r}",
        )
        if written.value != len(message):
            raise VisaError(f"Only {written.value} of {len(message)} bytes were written.")

    def query(self, command: str) -> str:
        self.write(command)
        buffer = ctypes.create_string_buffer(4096)
        received = c_uint32()
        self._check(
            self._visa.viRead(self.session, buffer, len(buffer), byref(received)),
            f"read {command!r}",
        )
        return buffer.raw[: received.value].decode("ascii").strip()

    def close(self) -> None:
        if getattr(self, "session", None) and self.session.value:
            self._visa.viClose(self.session)
            self.session = c_uint32()
        if getattr(self, "resource_manager", None) and self.resource_manager.value:
            self._visa.viClose(self.resource_manager)
            self.resource_manager = c_uint32()

    def __enter__(self) -> "VisaSession":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


@dataclass(frozen=True)
class LevelStep:
    unit: str
    requested_level: float
    display_unit: str
    dbm_requires_50_ohm: bool = False


@dataclass(frozen=True)
class LoadProfile:
    name: str
    scpi_value: int
    display_name: str
    minimum_vpp: float
    maximum_vpp: float


# UTG2062X CH1 limits at 22 MHz, derived from the 60 MHz specifications.
LOAD_PROFILES = {
    "50": LoadProfile("50", 50, "50 ohm", 0.001, 5.0),
    "hires": LoadProfile("hires", 1_000_000, "high resistance (1 Mohm)", 0.002, 10.0),
}

STEPS = (
    LevelStep("VPP", 1.0, "Vpp"),
    LevelStep("VRMS", 1.0, "Vrms"),
    LevelStep("DBM", -10.0, "dBm", dbm_requires_50_ohm=True),
)


def wait_for_space() -> None:
    """Wait specifically for Space on Windows; Ctrl+C remains available to cancel."""
    import msvcrt

    print("Press SPACE to continue.")
    while True:
        if msvcrt.getwch() == " ":
            return


def resource_from_file(path: Path) -> str:
    if not path.is_file():
        return DEFAULT_RESOURCE
    value = path.read_text(encoding="ascii").strip()
    return value or DEFAULT_RESOURCE


def limits_for(unit: str, load_ohm: float, profile: LoadProfile) -> tuple[float, float]:
    """Return the 22 MHz limits in the requested amplitude unit."""
    minimum_vpp, maximum_vpp = profile.minimum_vpp, profile.maximum_vpp
    if unit == "VPP":
        return minimum_vpp, maximum_vpp
    if unit == "VRMS":
        scale = 2 * sqrt(2)
        return minimum_vpp / scale, maximum_vpp / scale
    if unit == "DBM":
        def vpp_to_dbm(vpp: float) -> float:
            vrms = vpp / (2 * sqrt(2))
            return 10 * log10((vrms * vrms / load_ohm) / 0.001)

        return vpp_to_dbm(minimum_vpp), vpp_to_dbm(maximum_vpp)
    raise ValueError(f"Unsupported amplitude unit: {unit}")


def run_profile(generator: VisaSession, profile: LoadProfile) -> None:
    print(f"\n=== {profile.display_name} ===")
    generator.write(
        f":CHANnel1:LOAD {profile.scpi_value};:CHANnel1:MODE CONTinue;:CHANnel1:BASE:WAVe SINe"
    )

    for step in STEPS:
        # DBM is specified for a 50 ohm system. Select it explicitly instead
        # of relying on the UTG2062X to change a high-resistance load itself.
        selected_load = 50 if step.dbm_requires_50_ohm else profile.scpi_value
        generator.write(f":CHANnel1:LOAD {selected_load}")
        generator.write(f":CHANnel1:AMPLitude:UNIT {step.unit}")
        actual_load = float(generator.query(":CHANnel1:LOAD?"))
        generator.write(":CHANnel1:BASE:FREQuency 22000000")
        generator.write(f":CHANnel1:BASE:AMPLitude {step.requested_level}")

        active_profile = (
            LOAD_PROFILES["50"] if actual_load == 50 else profile
        )
        minimum, maximum = limits_for(step.unit, actual_load, active_profile)
        print(f"Level unit: {step.display_unit}")
        print(f"  Requested load: {profile.display_name}")
        print(f"  Active load: {actual_load:g} ohm")
        if step.dbm_requires_50_ohm and profile.scpi_value != 50:
            print("  Note: DBM is evaluated with a 50 ohm load.")
        print(f"  Minimum: {minimum:.6g} {step.display_unit}")
        print(f"  Maximum: {maximum:.6g} {step.display_unit}")
        print("  Requested frequency: 22 MHz")
        print(f"  Requested level: {step.requested_level:g} {step.display_unit}")
        print(f"  Instrument unit: {generator.query(':CHANnel1:AMPLitude:UNIT?')}")
        print(f"  Instrument frequency: {generator.query(':CHANnel1:BASE:FREQuency?')} Hz")
        print(f"  Instrument level: {generator.query(':CHANnel1:BASE:AMPLitude?')} {step.display_unit}\n")
        wait_for_space()


def run(resource: str, load_selection: str) -> None:
    with VisaSession(resource) as generator:
        print(f"Connected: {generator.query('*IDN?')}")
        print("CH1 output state is not changed by this program.\n")
        profiles = LOAD_PROFILES.values() if load_selection == "both" else (LOAD_PROFILES[load_selection],)
        for profile in profiles:
            run_profile(generator, profile)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--resource",
        help="VISA resource string. Defaults to address.txt, then the known UTG2062X address.",
    )
    parser.add_argument(
        "--load",
        choices=("50", "hires", "both"),
        default="both",
        help="Load profile to test; default: both.",
    )
    args = parser.parse_args()
    resource = args.resource or resource_from_file(Path(__file__).with_name("address.txt"))

    try:
        run(resource, args.load)
    except (OSError, RuntimeError, VisaError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130

    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
