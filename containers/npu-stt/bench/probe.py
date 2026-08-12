"""Report which OpenVINO devices are visible, with NPU detail if present."""
import openvino as ov

core = ov.Core()
devices = core.available_devices
print("openvino    :", ov.__version__)
print("devices     :", devices)

for d in devices:
    try:
        name = core.get_property(d, "FULL_DEVICE_NAME")
    except Exception as exc:  # property is not universal across plugins
        name = f"<unavailable: {exc}>"
    print(f"  {d:<6}: {name}")

if "NPU" not in devices:
    print("\nRESULT: NPU NOT VISIBLE")
    raise SystemExit(1)

print("\nNPU properties:")
for prop in ("NPU_DEVICE_ALLOC_MEM_SIZE", "NPU_DRIVER_VERSION", "DEVICE_ARCHITECTURE"):
    try:
        print(f"  {prop} = {core.get_property('NPU', prop)}")
    except Exception:
        pass

print("\nRESULT: NPU VISIBLE")
