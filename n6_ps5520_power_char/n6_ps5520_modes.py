# N6 + PS5520 (5 MP) power characterization (2026-12-06), run with `mpremote run`; "#P" markers time-stamped on the Pi.
# Same method as ../n6_power_char and ../ae3_power_char. The PS5520 holds ~29.3 fps in RGB565 at every size (probe.txt),
# so: idle -> 1280x720 video, + YOLOv8n -> 1920x1080 video, + YOLOv8n -> 2592x1944 video, + YOLOv8n -> deep sleep.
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
    frames = infs = dets = errs = 0
    t0 = time.ticks_ms(); t_rep = t0; f_rep = 0
    t_end = time.ticks_add(t0, seconds * 1000)
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:
        try:
            img = cam.snapshot()      # the driver reuses its frame buffers; nothing is kept
        except RuntimeError as e:
            print("#E", time.ticks_ms(), tag, repr(e)); errs += 1
            if errs > 20: break
            continue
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

def video_modes(size, fps, name, model):
    cam = csi.CSI()
    cam.reset()
    cam.pixformat(csi.RGB565)
    cam.framesize(size)
    cam.framerate(fps)
    print("#I cam %s %dx%d framerate %d" % (name, cam.width(), cam.height(), cam.framerate()))
    mark(name + "_warm"); capture(cam, WARM_S, tag=name + "_warm")
    mark(name); capture(cam, RUN_S, tag=name)
    mark(name + "_inf_warm"); capture(cam, WARM_S, model, tag=name + "_inf_warm")
    mark(name + "_inf"); capture(cam, RUN_S, model, tag=name + "_inf")
    return cam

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

model = ml.Model("/rom/yolov8n_192.tflite")
print("#I model", model)
for size, name in ((csi.HD, "hd720"), (csi.FHD, "fhd1080"), (csi.WQXGA2, "max2592")):
    cam = video_modes(size, 30, name, model)
    cam.shutdown(True)

mark("deepsleep")
time.sleep_ms(300)
machine.deepsleep(SLEEP_MS)
