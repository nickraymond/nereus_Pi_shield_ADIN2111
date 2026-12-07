# N6 + PS5520: urchin models (m2 YOLOX-Nano detector, m3 yoloxproto-nano instance segmenter; urchin_detector_pipeline,
# MILESTONE_1) on full camera frames, cut into 256-px tiles at native resolution. Run with `mpremote run`.
# Each frame: snapshot, then every tile through the model (raw predict, no box/mask decode). The grid covers the whole
# frame with no gaps: ceil(W/256) x ceil(H/256) tiles, the last row/column flush with the edge (small overlap).
import csi, machine, time, gc, ml

WARM_S, RUN_S = 20, 240
M = {"m2": "/rom/rc1-yolox-nano-relu6-conv-256-c1.tflite", "m3": "/rom/rc1m3-yoloxproto-nano-conv-256-c1.tflite"}

def mark(s):
    print("#P", time.ticks_ms(), s)

def grid(w, h, t=256):
    def axis(n):
        k = -(-n // t)
        return [0] if k == 1 else [round(i * (n - t) / (k - 1)) for i in range(k)]
    return [(x, y, t, t) for y in axis(h) for x in axis(w)]

def run(cam, model, norms, seconds, tag):
    frames = infs = errs = 0
    t0 = time.ticks_ms(); t_rep = t0; f_rep = 0; inf_ms = 0
    t_end = time.ticks_add(t0, seconds * 1000)
    while time.ticks_diff(t_end, time.ticks_ms()) > 0:
        try:
            img = cam.snapshot()
        except RuntimeError as e:
            print("#E", time.ticks_ms(), tag, repr(e)); errs += 1
            if errs > 20: break
            continue
        frames += 1
        ti = time.ticks_us()
        for n in norms:
            model.predict([n(img)])
            infs += 1
        inf_ms += time.ticks_diff(time.ticks_us(), ti) / 1000
        now = time.ticks_ms()
        if time.ticks_diff(now, t_rep) >= 10000:
            print("#S", now, tag, "fps %.3f" % ((frames - f_rep) * 1000 / time.ticks_diff(now, t_rep)))
            t_rep = now; f_rep = frames
        if frames % 20 == 0: gc.collect()
    dt = time.ticks_diff(time.ticks_ms(), t0) / 1000
    print("#R", time.ticks_ms(), tag, "frames", frames, "infs", infs, "dets 0 s %.2f" % dt,
          "fps %.3f" % (frames / dt), "inf_per_s %.2f" % (infs / dt), "ms_per_tile %.2f" % (inf_ms / max(infs, 1)))

for c in ("LED_RED", "LED_GREEN", "LED_BLUE"):
    try: machine.LED(c).off()
    except Exception: pass

cam = csi.CSI(); cam.reset(); cam.shutdown(True)
mark("idle_warm"); time.sleep_ms(10000)
mark("idle"); time.sleep_ms(60000)

models = {k: ml.Model(p) for k, p in M.items()}
for size, name in ((csi.HD, "hd720"), (csi.FHD, "fhd1080"), (csi.WQXGA2, "max2592")):
    cam = csi.CSI(); cam.reset(); cam.pixformat(csi.RGB565); cam.framesize(size); cam.framerate(30)
    g = grid(cam.width(), cam.height())
    # the model's input is int8 with scale 1, zero point -128: raw 0..255 pixels, as the bench's tile_input
    norms = [ml.preprocessing.Normalization(scale=(0, 255), roi=r) for r in g]
    print("#I cam %s %dx%d tiles %d" % (name, cam.width(), cam.height(), len(g)))
    for k in ("m2", "m3"):
        tag = "%s_%s" % (name, k)
        mark(tag + "_warm"); run(cam, models[k], norms, WARM_S, tag + "_warm")
        mark(tag); run(cam, models[k], norms, RUN_S, tag)
    cam.shutdown(True)
mark("end")
