import os
import time
from typing import Any
import gvl
from plc_ads import PYADS_AVAILABLE, PYADS_IMPORT_ERROR, pyads

plc_in: Any = ''
plc_out: Any = ''


def check_controller_availability():
    """Verify all configured Bellone PLC controllers are reachable and available."""
    global plc_in, plc_out

    if os.environ.get("BELLONE_SKIP_STARTUP_PLC_CHECK") == "1":
        print("⚠️ BELLONE_SKIP_STARTUP_PLC_CHECK=1 set; skipping startup PLC availability gate.")
        return

    if not PYADS_AVAILABLE and os.environ.get("BELLONE_MOCK_PLC") != "1":
        raise RuntimeError(
            "Beckhoff TwinCAT ADS ('TcAdsDll.dll' / 'adslib') is not available on this machine "
            f"(original error: {PYADS_IMPORT_ERROR}). Install TwinCAT ADS for live PLC access, "
            "or set BELLONE_MOCK_PLC=1 to simulate PLC reads."
        )

    is_controller_available = False
    while not is_controller_available:
        all_available = True
        for controller in gvl.parameter_list[0]["controllers"]:
            net_id = controller["controller_net_id"]
            print(
                f"Trying to connect to bellona electric panel room controller "
                f"({controller['controller_name']}) on {net_id}, port:{gvl.controller_port}"
            )
            conn_in = None
            try:
                conn_in = pyads.Connection(net_id, gvl.controller_port)
                conn_in.open()
                available = conn_in.read_by_name('GVL.controller_available', pyads.PLCTYPE_BOOL)
                print(f"Controller {net_id} available: {available}")
                if not available:
                    all_available = False
                    break
            except Exception as e:
                print(f"...unable to connect to controller {net_id}: {e}")
                all_available = False
                break
            finally:
                if conn_in is not None:
                    try:
                        conn_in.close()
                    except Exception:
                        pass

        if all_available:
            is_controller_available = True
        else:
            time.sleep(10)


def setLightingAuto(x):
    plc_out.write_by_name('GVL.lightingOctopusAuto', x, pyads.PLCTYPE_BOOL)


def startLightGroup(num):
    plc_out.write_by_name('GVL.light_group_' + str(num) + '_command', False, pyads.PLCTYPE_BOOL)
    print("starting Light group " + str(num))


def stopLightGroup(num):
    plc_out.write_by_name('GVL.light_group_' + str(num) + '_command', True, pyads.PLCTYPE_BOOL)
    print("stopping Light Group " + str(num))
