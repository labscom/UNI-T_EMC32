#!/usr/bin/env python3
"""Connect to a VISA/SCPI instrument using address.txt and check SCPI commands.

Supports PyVISA if installed, and automatically falls back to calling
NI-VISA / IVI-VISA (visa64.dll / visa32.dll) directly via ctypes on Windows.

Usage examples:
    python scpi_connect.py
    python scpi_connect.py "*IDN?"
    python scpi_connect.py ":CHANnel1:BASE:FREQuency?" ":CHANnel1:LOAD?"
    python scpi_connect.py -e ":CHANnel1:LOAD 50" ":CHANnel1:LOAD?"
"""

from __future__ import annotations

import argparse
import ctypes
import os
import struct
import sys
from pathlib import Path
from typing import Protocol


DEFAULT_ADDRESS_FILE = Path(__file__).resolve().parent / "address.txt"

# Standard IVI-VISA constants
VI_NULL = 0
VI_NO_LOCK = 0
VI_TRUE = 1
VI_SUCCESS = 0
VI_SUCCESS_TERM_CHAR = 0x3FFF0005
VI_SUCCESS_MAX_CNT = 0x3FFF0006
VI_ATTR_SEND_END_EN = 0x3FFF0016
VI_ATTR_TERMCHAR = 0x3FFF0018
VI_ATTR_TMO_VALUE = 0x3FFF001A
VI_ATTR_TERMCHAR_EN = 0x3FFF0038


class InstrumentError(RuntimeError):
    """Raised when opening or communicating with the instrument fails."""


class ScpiClient(Protocol):
    backend_name: str

    def write(self, command: str) -> None: ...
    def read(self) -> str: ...
    def query(self, command: str) -> str: ...
    def close(self) -> None: ...


class PyVisaClient:
    """SCPI client backed by PyVISA."""

    def __init__(self, resource: str, timeout_ms: int = 5000) -> None:
        import pyvisa  # type: ignore

        self._rm = pyvisa.ResourceManager()
        try:
            self._inst = self._rm.open_resource(resource)
            self._inst.timeout = timeout_ms
            self._inst.read_termination = "\n"
            self._inst.write_termination = "\n"
        except Exception:
            self._rm.close()
            raise
        self.backend_name = f"pyvisa ({self._rm.visalib})"

    def write(self, command: str) -> None:
        self._inst.write(command.rstrip("\r\n"))

    def read(self) -> str:
        return self._inst.read().rstrip("\r\n")

    def query(self, command: str) -> str:
        return self._inst.query(command.rstrip("\r\n")).rstrip("\r\n")

    def close(self) -> None:
        try:
            self._inst.close()
        finally:
            self._rm.close()


class VisaDllClient:
    """Zero-dependency SCPI client backed by visa64.dll / visa32.dll via ctypes."""

    def __init__(self, resource: str, timeout_ms: int = 5000) -> None:
        dll_name = "visa64.dll" if struct.calcsize("P") == 8 else "visa32.dll"
        self._visa, loaded_from = self._load_visa_dll(dll_name)
        self._configure_signatures()
        self.backend_name = f"ctypes ({loaded_from})"

        self._rm = ctypes.c_uint32(VI_NULL)
        self._vi = ctypes.c_uint32(VI_NULL)

        status = self._visa.viOpenDefaultRM(ctypes.byref(self._rm))
        self._check(status, VI_NULL, "viOpenDefaultRM")

        try:
            status = self._visa.viOpen(
                self._rm,
                resource.encode("ascii"),
                VI_NO_LOCK,
                timeout_ms,
                ctypes.byref(self._vi),
            )
            self._check(status, self._rm.value, f"viOpen({resource})")

            self._set_attr(VI_ATTR_TMO_VALUE, timeout_ms)
            self._set_attr(VI_ATTR_TERMCHAR, ord("\n"))
            self._set_attr(VI_ATTR_TERMCHAR_EN, VI_TRUE)
            self._set_attr(VI_ATTR_SEND_END_EN, VI_TRUE)
        except Exception:
            self.close()
            raise

    @staticmethod
    def _load_visa_dll(dll_name: str) -> tuple[ctypes.WinDLL, str]:
        candidates = [
            dll_name,
            os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", dll_name),
            rf"C:\Program Files\IVI Foundation\VISA\Win64\Bin\{dll_name}",
            rf"C:\Program Files (x86)\IVI Foundation\VISA\WinNT\Bin\{dll_name}",
        ]
        last_err: OSError | None = None
        for candidate in candidates:
            try:
                return ctypes.WinDLL(candidate), candidate
            except OSError as exc:
                last_err = exc
        raise InstrumentError(
            f"Could not load {dll_name}. Install PyVISA or NI-VISA. ({last_err})"
        )

    def _configure_signatures(self) -> None:
        v = self._visa
        v.viOpenDefaultRM.argtypes = [ctypes.POINTER(ctypes.c_uint32)]
        v.viOpenDefaultRM.restype = ctypes.c_int32

        v.viOpen.argtypes = [
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        v.viOpen.restype = ctypes.c_int32

        v.viSetAttribute.argtypes = [
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_size_t,
        ]
        v.viSetAttribute.restype = ctypes.c_int32

        v.viWrite.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        v.viWrite.restype = ctypes.c_int32

        v.viRead.argtypes = [
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        v.viRead.restype = ctypes.c_int32

        v.viClose.argtypes = [ctypes.c_uint32]
        v.viClose.restype = ctypes.c_int32

        v.viStatusDesc.argtypes = [ctypes.c_uint32, ctypes.c_int32, ctypes.c_char_p]
        v.viStatusDesc.restype = ctypes.c_int32

    def _status_desc(self, vi_handle: int, status: int) -> str:
        buf = ctypes.create_string_buffer(256)
        self._visa.viStatusDesc(vi_handle, status, buf)
        return buf.value.decode("utf-8", errors="replace").strip()

    def _check(self, status: int, vi_handle: int, action: str) -> None:
        if status < VI_SUCCESS:
            desc = self._status_desc(vi_handle, status)
            raise InstrumentError(
                f"{action} failed (0x{status & 0xFFFFFFFF:08X}): {desc}"
            )

    def _set_attr(self, attr: int, value: int) -> None:
        status = self._visa.viSetAttribute(self._vi, attr, value)
        self._check(status, self._vi.value, f"viSetAttribute(0x{attr:08X})")

    def write(self, command: str) -> None:
        payload = (command.rstrip("\r\n") + "\n").encode("ascii")
        written = ctypes.c_uint32(0)
        status = self._visa.viWrite(
            self._vi, payload, len(payload), ctypes.byref(written)
        )
        self._check(status, self._vi.value, f"viWrite({command!r})")

    def read(self) -> str:
        chunks: list[bytes] = []
        buf_size = 4096
        buf = ctypes.create_string_buffer(buf_size)
        ret_count = ctypes.c_uint32(0)

        while True:
            status = self._visa.viRead(
                self._vi, buf, buf_size, ctypes.byref(ret_count)
            )
            self._check(status, self._vi.value, "viRead")
            chunks.append(buf.raw[: ret_count.value])
            if status != VI_SUCCESS_MAX_CNT:
                break

        return b"".join(chunks).decode("utf-8", errors="replace").rstrip("\r\n")

    def query(self, command: str) -> str:
        self.write(command)
        return self.read()

    def close(self) -> None:
        if self._vi.value:
            self._visa.viClose(self._vi)
            self._vi = ctypes.c_uint32(VI_NULL)
        if self._rm.value:
            self._visa.viClose(self._rm)
            self._rm = ctypes.c_uint32(VI_NULL)


def load_address(address_file: Path) -> str:
    """Return the first non-empty, non-comment VISA address from address_file."""
    if not address_file.is_file():
        raise FileNotFoundError(f"Address file not found: {address_file}")

    for raw_line in address_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#"):
            return line
    raise ValueError(f"No VISA address found in {address_file}")


def connect(resource: str, timeout_ms: int = 5000, backend: str = "auto") -> ScpiClient:
    """Open a SCPI session using PyVISA or the native VISA DLL."""
    if backend == "pyvisa":
        return PyVisaClient(resource, timeout_ms=timeout_ms)
    if backend == "visa-dll":
        return VisaDllClient(resource, timeout_ms=timeout_ms)

    try:
        import pyvisa  # type: ignore
    except ImportError:
        return VisaDllClient(resource, timeout_ms=timeout_ms)

    try:
        rm = pyvisa.ResourceManager()
    except Exception:
        return VisaDllClient(resource, timeout_ms=timeout_ms)
    rm.close()
    return PyVisaClient(resource, timeout_ms=timeout_ms)


def is_query(command: str) -> bool:
    """Return True if any semicolon-separated SCPI command header ends with '?'."""
    for segment in command.split(";"):
        tokens = segment.strip().split()
        if tokens and tokens[0].endswith("?"):
            return True
    return False


def execute_scpi(
    client: ScpiClient,
    command: str,
    check_error: bool = False,
    force_mode: str | None = None,
) -> None:
    """Execute one SCPI command (query or write) and print the result."""
    mode = force_mode or ("query" if is_query(command) else "write")
    if mode == "query":
        response = client.query(command)
        print(response)
    else:
        client.write(command)
        print("OK")
        if check_error:
            err = client.query("SYSTem:ERRor?")
            print(f"SYSTem:ERRor? -> {err}")


def run_repl(client: ScpiClient, check_error: bool, query_idn: bool) -> None:
    """Interactive prompt for testing arbitrary SCPI commands."""
    if query_idn:
        try:
            print(f"*IDN? -> {client.query('*IDN?')}")
        except Exception as exc:
            print(f"Warning: *IDN? failed: {exc}", file=sys.stderr)

    print("Interactive SCPI shell. Type a SCPI command, or 'help' / 'exit'.")
    auto_err = check_error

    while True:
        try:
            line = input("scpi> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not line:
            continue

        lower = line.lower()
        if lower in {"exit", "quit", "q"}:
            break
        if lower in {"help", ":help"}:
            print(
                "Commands:\n"
                "  <SCPI>         Auto-detect query ('?') vs write\n"
                "  ? <SCPI>       Force query (write + read)\n"
                "  ! <SCPI>       Force write only\n"
                "  idn            Query *IDN?\n"
                "  err            Query SYSTem:ERRor?\n"
                "  autoerr        Toggle SYSTem:ERRor? check after writes\n"
                "  exit / quit    Close connection and exit"
            )
            continue
        if lower == "idn":
            line = "*IDN?"
        elif lower == "err":
            line = "SYSTem:ERRor?"
        elif lower == "autoerr":
            auto_err = not auto_err
            print(f"autoerr is now {'ON' if auto_err else 'OFF'}")
            continue

        force_mode: str | None = None
        if line.startswith("? "):
            force_mode = "query"
            line = line[2:].strip()
        elif line.startswith("! "):
            force_mode = "write"
            line = line[2:].strip()

        if not line:
            continue

        try:
            execute_scpi(client, line, check_error=auto_err, force_mode=force_mode)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Connect to a SCPI instrument from address.txt and test commands."
    )
    parser.add_argument(
        "commands",
        nargs="*",
        help="Optional SCPI command(s) to run and exit. Omit for interactive mode.",
    )
    parser.add_argument(
        "-a",
        "--address",
        help="VISA resource string (overrides address.txt).",
    )
    parser.add_argument(
        "-f",
        "--address-file",
        type=Path,
        default=DEFAULT_ADDRESS_FILE,
        help=f"Path to address file (default: {DEFAULT_ADDRESS_FILE.name}).",
    )
    parser.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=5000,
        help="VISA timeout in milliseconds (default: 5000).",
    )
    parser.add_argument(
        "-e",
        "--check-err",
        action="store_true",
        help="Query SYSTem:ERRor? after each non-query command.",
    )
    parser.add_argument(
        "--no-idn",
        action="store_true",
        help="Skip initial *IDN? query in interactive mode.",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "pyvisa", "visa-dll"),
        default="auto",
        help="VISA backend to use (default: auto).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)

    try:
        resource = args.address or load_address(args.address_file)
    except Exception as exc:
        print(f"Failed to load VISA address: {exc}", file=sys.stderr)
        return 1

    print(f"Connecting to {resource} ...")
    try:
        client = connect(resource, timeout_ms=args.timeout, backend=args.backend)
    except Exception as exc:
        print(f"Connection failed: {exc}", file=sys.stderr)
        return 1

    print(f"Connected via {client.backend_name}")
    try:
        if args.commands:
            for cmd in args.commands:
                print(f"> {cmd}")
                execute_scpi(client, cmd, check_error=args.check_err)
        else:
            run_repl(client, check_error=args.check_err, query_idn=not args.no_idn)
    finally:
        client.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
