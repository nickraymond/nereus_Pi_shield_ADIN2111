import csi, time, ml
from ml.postprocessing.ultralytics import YoloV8
m = ml.Model("/rom/yolov8n_192.tflite")
cam = csi.CSI()
for name, fr in (("HD", 15), ("VGA", 30)):
    cam.reset(); cam.pixformat(csi.RGB565); cam.framesize(getattr(csi, name)); cam.framerate(fr)
    for i in range(10): img = cam.snapshot()
    t0 = time.ticks_ms()
    for i in range(20): m.predict([img], callback=YoloV8(threshold=0.4))
    print("predict", name, "ms %.1f" % (time.ticks_diff(time.ticks_ms(), t0) / 20))
    n = 0; t0 = time.ticks_ms()
    while n < 45:
        img = cam.snapshot(); m.predict([img], callback=YoloV8(threshold=0.4)); n += 1
    print("loop", name, "fps %.1f" % (n * 1000 / time.ticks_diff(time.ticks_ms(), t0)))
cam.shutdown(True)
