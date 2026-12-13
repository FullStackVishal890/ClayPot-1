import ctypes
import os
from typing import Any, Optional

PYADS_AVAILABLE = False
PYADS_IMPORT_ERROR: Optional[Exception] = None


class _MockADSConnection:
    """In-memory PLC connection used only when BELLONE_MOCK_PLC=1 on a dev laptop."""

    def __init__(self, ams_net_id: str, port: int) -> None:
        self.ams_net_id = ams_net_id
        self.port = port
        self._is_open = False

    def open(self) -> None:
        self._is_open = True

    def close(self) -> None:
        self._is_open = False

    def read_by_name(self, plc_var_name: str, plc_data_type: Any) -> Any:
        if plc_var_name == "GVL.controller_available":
            return True
        if plc_data_type is ctypes.c_float:
            return 50.0
        if plc_data_type in (ctypes.c_int16, ctypes.c_int32):
            return 50
        return False

    def write_by_name(self, plc_var_name: str, value: Any, plc_data_type: Any) -> None:
        return None


class _UnavailableADSConnection:
    """Clear error raised if PLC Connection is used without TwinCAT ADS installed."""

    def __init__(self, ams_net_id: str, port: int) -> None:
        raise RuntimeError(
            "Beckhoff TwinCAT ADS ('TcAdsDll.dll') is not installed on this machine "
            f"(original error: {PYADS_IMPORT_ERROR}). Install TwinCAT ADS for live PLC access, "
            "or set BELLONE_MOCK_PLC=1 to simulate PLC reads locally on your laptop."
        )


class _FallbackPyADS:
    PLCTYPE_BOOL = ctypes.c_bool
    PLCTYPE_INT = ctypes.c_int16
    PLCTYPE_DINT = ctypes.c_int32
    PLCTYPE_REAL = ctypes.c_float
    ADSError = Exception

    @property
    def Connection(self) -> Any:
        if os.environ.get("BELLONE_MOCK_PLC") == "1":
            return _MockADSConnection
        return _UnavailableADSConnection


if os.environ.get("BELLONE_MOCK_PLC") == "1":
    pyads: Any = _FallbackPyADS()
else:
    try:
        import pyads as _real_pyads

        pyads = _real_pyads
        PYADS_AVAILABLE = True
    except (ImportError, OSError) as exc:
        PYADS_IMPORT_ERROR = exc
        pyads = _FallbackPyADS()
