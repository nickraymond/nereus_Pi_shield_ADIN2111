# N6 power characterization (2026-12-06), run with `mpremote run`; prints "#P" markers the Pi time-stamps.
# Modes: idle (camera off) -> video (1280x800 RGB565 @30 fps, frames overwritten, nothing stored)
#        -> video + YOLOv8n-192 person detection on every frame -> deep sleep (one long sleep).
import csi, machine, time, gc, ml
from ml.postprocessing.ultralytics import YoloV8

WARM_S, RUN_S, SLEEP_MS = 20, 240, 300000

def mark(s):
    print("#P", time.ticks_ms(), s)

def idle(seconds):
    t_end = time.ticks_add(time.ticks_ms(), seconds * 1000)
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:
        time.sleep_ms(100)

def capture(cam, seconds, model=None, tag=""):
    frames = infs = dets = 0
    t0 = time.ticks_ms(); t_rep = t0; f_rep = 0
    t_end = time.ticks_add(t0, seconds * 1000)
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:
        img = cam.snapshot()          # the driver reuses its frame buffers; nothing is kept
        frames += 1
        if model is not None:
            boxes = model.predict([img], callback=YoloV8(threshold=0.4))
            infs += 1
            dets += sum(len(b) for b in boxes) if boxes else 0
        now = time.ticks_ms()
        if time.ticks_diff(now, t_rep) >= 10000:
            print("#S", now, tag, "fps %.2f" % ((frames - f_rep) * 1000 / time.ticks_diff(now, t_rep)))
            t_rep = now; f_rep = frames
        gc.collect() if frames % 300 == 0 else None
    dt = time.ticks_diff(time.ticks_ms(), t0) / 1000
    print("#R", time.ticks_ms(), tag, "frames", frames, "infs", infs, "dets", dets, "s %.2f" % dt,
          "fps %.2f" % (frames / dt), "inf_per_s %.2f" % (infs / dt))

for c in ("LED_RED", "LED_GREEN", "LED_BLUE"):
    try: machine.LED(c).off()
    except Exception: pass

rtc = machine.RTC()
if rtc.datetime()[0] < 2026:
    rtc.datetime((2026, 12, 6, 7, 12, 0, 0, 0))  # the RTC must run for the deepsleep wake

cam = csi.CSI()
cam.reset()
cam.shutdown(True)
mark("idle_warm"); idle(WARM_S)
mark("idle"); idle(RUN_S)

cam = csi.CSI()
cam.reset()
cam.pixformat(csi.RGB565)
cam.framesize(csi.HD)  # 1280x800, the PAG7936's full frame
cam.framerate(30)
print("#I cam %dx%d framerate %d" % (cam.width(), cam.height(), cam.framerate()))
mark("video_warm"); capture(cam, WARM_S, tag="video_warm")
mark("video"); capture(cam, RUN_S, tag="video")

model = ml.Model("/rom/yolov8n_192.tflite")
print("#I model", model)
mark("infer_warm"); capture(cam, WARM_S, model, tag="infer_warm")
mark("infer"); capture(cam, RUN_S, model, tag="infer")

cam.shutdown(True)
mark("deepsleep")
time.sleep_ms(300)
machine.deepsleep(SLEEP_MS)
