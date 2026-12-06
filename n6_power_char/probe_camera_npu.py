import csi, time, ml, os
cam = csi.CSI()
cam.reset()
print("cid", hex(cam.cid()))
for name in ("SXGA", "WXGA", "HD"):
    try:
        cam.pixformat(csi.RGB565); cam.framesize(getattr(csi, name)); print(name, cam.width(), cam.height())
    except Exception as e: print(name, "ERR", e)
cam.framesize(csi.HD)
try:
    cam.framerate(30); print("framerate set", cam.framerate())
except Exception as e: print("framerate ERR", e)
cam.snapshot(time=1000)
n=0; t0=time.ticks_ms()
while n < 90: cam.snapshot(); n+=1
print("fps@30cap %.1f" % (n*1000/time.ticks_diff(time.ticks_ms(), t0)))
print(os.listdir("/rom/lib") if "lib" in os.listdir("/rom") else "")
for mod in ("ml.postprocessing", "ml.postprocessing.ultralytics", "ml.utils"):
    try:
        m = __import__(mod); print(mod, "ok")
    except Exception as e: print(mod, "ERR", e)
try:
    from ml.postprocessing.ultralytics import YoloV8; print("YoloV8 ok")
except Exception as e: print("YoloV8 ERR", e)
print(dir(ml))
t0=time.ticks_ms(); m = ml.Model("/rom/yolov8n_192.tflite"); print("load ms", time.ticks_diff(time.ticks_ms(), t0)); print(m)
img = cam.snapshot()
t0=time.ticks_ms()
for i in range(30): out = m.predict([img])
print("predict ms avg", time.ticks_diff(time.ticks_ms(), t0)/30, [o.shape if hasattr(o,'shape') else type(o) for o in out])
