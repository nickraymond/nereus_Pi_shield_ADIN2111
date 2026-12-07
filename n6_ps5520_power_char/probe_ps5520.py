import csi, time, gc, os, machine, binascii, ml
from ml.postprocessing.ultralytics import YoloV8
print(os.uname().version, binascii.hexlify(machine.unique_id()))
cam = csi.CSI(); cam.reset(); print("cid", hex(cam.cid()), csi.devices())
def fps(n=40):
    for i in range(8): cam.snapshot()
    t0 = time.ticks_ms()
    for i in range(n): cam.snapshot()
    return n * 1000 / time.ticks_diff(time.ticks_ms(), t0)
m = ml.Model("/rom/yolov8n_192.tflite")
for fmt in ("RGB565", "YUV422", "JPEG"):
    for name in ("HD", "SXGAM", "FHD", "QHD", "WQXGA2"):
        try:
            cam.reset(); cam.pixformat(getattr(csi, fmt)); cam.framesize(getattr(csi, name)); cam.framerate(30)
            line = "%s %s %dx%d fps %.1f" % (fmt, name, cam.width(), cam.height(), fps())
            if fmt != "JPEG":
                img = cam.snapshot(); t0 = time.ticks_ms()
                for i in range(10): m.predict([img], callback=YoloV8(threshold=0.4))
                line += " predict_ms %.1f" % (time.ticks_diff(time.ticks_ms(), t0) / 10)
                n = 0; t0 = time.ticks_ms()
                while n < 30: img = cam.snapshot(); m.predict([img], callback=YoloV8(threshold=0.4)); n += 1
                line += " loop_fps %.1f" % (n * 1000 / time.ticks_diff(time.ticks_ms(), t0))
            print(line)
        except Exception as e:
            print(fmt, name, "ERR", repr(e))
        gc.collect()
cam.shutdown(True)
