import csi, time, ml, gc
M = {"m2": "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite", "m3": "/rom/rc1m3-yoloxproto-nano-conv-256-c1.tflite"}
models = {}
for k, p in M.items():
    models[k] = ml.Model(p); print(k, models[k])
cam = csi.CSI(); cam.reset(); cam.pixformat(csi.RGB565); cam.framesize(csi.HD); cam.framerate(30)
for i in range(10): img = cam.snapshot()
print("frame", img.width(), img.height())
for k, m in models.items():
    t = img.crop(roi=(512, 232, 256, 256), copy=True)
    out = m.predict([t]); print(k, "crop out", [o.shape for o in out])
    t0 = time.ticks_us()
    for i in range(30): m.predict([t])
    print(k, "predict on 256 crop ms %.2f" % (time.ticks_diff(time.ticks_us(), t0) / 30000))
    t0 = time.ticks_us()
    for i in range(30): m.predict([img.crop(roi=(512, 232, 256, 256), copy=True)])
    print(k, "crop+predict ms %.2f" % (time.ticks_diff(time.ticks_us(), t0) / 30000))
    try:
        n = ml.preprocessing.Normalization(roi=(512, 232, 256, 256))
        t0 = time.ticks_us()
        for i in range(30): m.predict([n(img)])
        print(k, "roi-norm+predict ms %.2f" % (time.ticks_diff(time.ticks_us(), t0) / 30000))
    except Exception as e: print(k, "roi norm ERR", repr(e))
    gc.collect()
cam.shutdown(True)
