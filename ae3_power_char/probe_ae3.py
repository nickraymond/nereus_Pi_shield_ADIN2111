import csi, time, ml, gc
cam = csi.CSI()
cam.reset()
print("cid", hex(cam.cid()))
def fps(n=60):
    cam.snapshot(time=800)
    t0 = time.ticks_ms()
    for i in range(n): cam.snapshot()
    return n * 1000 / time.ticks_diff(time.ticks_ms(), t0)
for name in ("FHD", "HD", "WXGA", "SVGA", "VGA", "QVGA"):
    for fr in (None, 30, 15):
        try:
            cam.reset(); cam.pixformat(csi.RGB565); cam.framesize(getattr(csi, name))
            if fr: cam.framerate(fr)
            print(name, cam.width(), cam.height(), "fr", fr, "fps %.1f" % fps())
        except Exception as e:
            print(name, "fr", fr, "ERR", repr(e)); break
        gc.collect()
m = ml.Model("/rom/yolov8n_192.tflite"); print(m)
from ml.postprocessing.ultralytics import YoloV8
for name in ("HD", "VGA", "QVGA"):
    try:
        cam.reset(); cam.pixformat(csi.RGB565); cam.framesize(getattr(csi, name)); img = cam.snapshot(time=500)
        t0 = time.ticks_ms()
        for i in range(20): m.predict([img], callback=YoloV8(threshold=0.4))
        print("predict", name, "ms %.1f" % (time.ticks_diff(time.ticks_ms(), t0) / 20))
    except Exception as e: print("predict", name, "ERR", repr(e))
