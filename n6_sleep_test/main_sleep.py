# N6 deep-sleep cycle test (2026-12-06): wake, one QVGA RGB565 frame, deepsleep 5 s; 30 cycles.
import machine, os, time, csi

rtc = machine.RTC()
if rtc.datetime()[0] < 2026:
    rtc.datetime((2026, 12, 6, 7, 10, 0, 0, 0))  # the RTC must run for the deepsleep wake
try:
    n = int(open('/flash/count.txt').read())
except Exception:
    n = 0
if n < 30:
    cam = csi.CSI()
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize(csi.QVGA)
    cam.snapshot(time=300)
    img = cam.snapshot()
    n += 1
    with open('/flash/count.txt', 'w') as f:
        f.write(str(n))
    os.sync()
    cam.shutdown(True)
    machine.deepsleep(5000)
# after 30 cycles: stay awake idle so it can be reflashed
